"""PC-6：第二业务场景（物料批次影响分析）局部适配器。

边界（ADR 0003）：
- 复用核心 CDM 对象表、规范关系注册表、UnifiedLedgerStore、BusinessActionService 与
  ClosedLoopService.product_history 读模型，不复制核心对象模型/关系生成/业务动作/追溯实现；
- 场景差异只通过 ``data/scenarios/material-lot-impact.json`` 的 ``lotImpact`` 配置、
  字段/状态映射、本局部适配器和第二套模拟器样例实现；
- 批次状态机与影响评估状态保存在 PC-6 场景局部表（迁移 6），核心对象 schema 与首场景逻辑不变；
- 影响结果显式返回来源、版本、形成动作、责任主体、审计证据及 ``impactScopeComplete``/``gaps``，
  存在缺口时不得宣称全覆盖并禁止围堵/关闭。
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from typing import Any, Callable

import httpx

from adapters.simulator_rest import SimulatorRestConnector
from control_plane.authorization import authorize_action
from control_plane.closed_loop import ClosedLoopService
from control_plane.credentials import CredentialError
from core.report import ValidationReport
from ledger.audit import write_audit_record
from ledger.store import utc_now_rfc3339

SCENARIO_ID = "material-lot-impact"
ALLOWED_EXECUTION_STATES = {"READY", "RUNNING", "HOLD", "COMPLETED", "ABORTED"}
ALLOWED_PRODUCT_LIFECYCLE = {"IN_PROCESS", "HOLD", "RELEASED", "SCRAPPED"}
ALLOWED_WORK_ORDER_STATUS = {"PLANNED", "RELEASED", "IN_PROGRESS", "COMPLETED", "CANCELLED"}
ALLOWED_GATE_DECISIONS = {"RELEASED", "BLOCKED", "CONDITIONAL_RELEASE"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def _sha(value: Any) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def _ref_id(value: Any) -> str:
    if isinstance(value, dict):
        return str(value.get("id") or "")
    return str(value or "")


class LotImpactError(Exception):
    """局部适配器错误，携带稳定错误码与 HTTP 语义状态。"""

    def __init__(self, code: str, message: str, status_code: int = 409, *, details: Any = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details


def _report_error(code: str, message: str, path: str = "$") -> ValidationReport:
    report = ValidationReport()
    report.add_error(code, message, path=path)
    return report


def _first_issue(report: ValidationReport) -> tuple[str, str]:
    if report.issues:
        first = report.issues[0]
        return first.code, first.message
    return "E_LOT_IMPACT_ACTION_REJECTED", "批次影响分析动作被拒绝"


class LotImpactService:
    """物料批次影响分析场景局部适配器。"""

    def __init__(
        self,
        service: Any,
        *,
        simulator_base_url: str | None = None,
        simulator_api_key: str | None = None,
        simulator_client: httpx.Client | None = None,
        credential_ref: str | None = None,
    ) -> None:
        self.service = service
        self.ledger = service.ledger
        scenario = service.scenario if isinstance(service.scenario, dict) else {}
        cfg = scenario.get("lotImpact")
        if scenario.get("scenarioId") != SCENARIO_ID or not isinstance(cfg, dict):
            raise LotImpactError(
                "E_LOT_IMPACT_SCENARIO_NOT_ACTIVE",
                f"当前场景 {scenario.get('scenarioId')!r} 未启用 lotImpact 配置，无法运行物料批次影响分析",
                409,
            )
        self.config: dict[str, Any] = cfg
        sim_cfg = cfg.get("simulator", {}) if isinstance(cfg.get("simulator"), dict) else {}
        self.base_url = simulator_base_url or str(sim_cfg.get("baseUrl") or "http://localhost:8080")
        self.api_key = simulator_api_key or str(sim_cfg.get("apiKey") or "sim-dev-key")
        self.credential_ref = credential_ref
        self._external_client = simulator_client
        self._owns_client = simulator_client is None
        if credential_ref:
            self.api_key = self._resolve_credential(credential_ref)

    def _resolve_credential(self, credential_ref: str) -> str:
        vault = getattr(self.service, "credentials", None)
        if vault is None:
            raise LotImpactError("E_CREDENTIAL_MISSING", "未配置连接器凭据保险库", 503)
        try:
            secret = vault.resolve_credential(credential_ref)
        except CredentialError as exc:
            raise LotImpactError(exc.code, exc.message, exc.status_code) from exc
        api_key = secret.get("apiKey") or secret.get("api_key") or secret.get("token")
        if not api_key:
            raise LotImpactError("E_CREDENTIAL_MISSING", "连接器凭据缺少 apiKey 字段", 503)
        return str(api_key)

    def _client(self) -> httpx.Client:
        if self._external_client is None:
            self._external_client = httpx.Client(base_url=self.base_url, timeout=15.0)
            self._owns_client = True
        return self._external_client

    def close(self) -> None:
        if self._owns_client and self._external_client is not None:
            self._external_client.close()
            self._external_client = None

    # ------------------------------------------------------------------
    # 配置/连接器/基础工具
    # ------------------------------------------------------------------
    def _connector_ids(self) -> dict[str, str]:
        raw = (self.config.get("simulator", {}) or {}).get("connectorIds", {}) or {}
        return {
            "ERP": str(raw.get("ERP") or "sim-lot-erp"),
            "MES": str(raw.get("MES") or "sim-lot-mes"),
            "PLM": str(raw.get("PLM") or "sim-lot-plm"),
            "QMS": str(raw.get("QMS") or "sim-lot-qms"),
            "WMS": str(raw.get("WMS") or "sim-lot-wms"),
        }

    def _ensure_connectors(self) -> dict[str, str]:
        connector_ids = self._connector_ids()
        integration = self.service.integrations
        for system_kind, connector_id in connector_ids.items():
            plugin = SimulatorRestConnector(
                base_url=self.base_url,
                api_key=self.api_key,
                client=self._client(),
            )
            integration.register_plugin(
                connector_id,
                plugin,
                system_kind=system_kind,
                connector_type="rest",
                mapping_version="v1",
            )
        return connector_ids

    def _status_model(self) -> dict[str, Any]:
        return self.config.get("statusModel", {}) if isinstance(self.config.get("statusModel"), dict) else {}

    def _allowed_lot_statuses(self) -> list[str]:
        raw = self._status_model().get("lotStatuses") or list(
            ((self.config.get("statusMappings", {}) or {}).get("lotDisposition", {}) or {}).keys()
        )
        return [str(item) for item in raw]

    def _initial_lot_status(self) -> str:
        return str(self._status_model().get("initialLotStatus") or "AVAILABLE")

    def _map_lot_status(self, raw_status: Any, *, fallback: str | None = None) -> str:
        status = str(raw_status or "").strip().upper()
        mappings = (self.config.get("statusMappings", {}) or {}).get("lotDisposition", {}) or {}
        mapped = str(mappings.get(status) or status)
        if mapped in set(self._allowed_lot_statuses()):
            return mapped
        return fallback or self._initial_lot_status()

    def _allowed_transitions(self) -> dict[str, list[str]]:
        raw = self._status_model().get("allowedLotTransitions") or {}
        return {str(k): [str(v) for v in (values or [])] for k, values in raw.items()}

    def _default_work_point(self) -> str:
        points = (self.service.scenario.get("context") or {}).get("defaultWorkPointCodes") or []
        return str(points[0]) if points else "WP-LOT-ASSEMBLY-01"

    def _authorize(self, role: str | None, action: str, actor: str) -> None:
        report = authorize_action(role, action, actor=actor)
        if not report.passed:
            code, message = _first_issue(report)
            raise LotImpactError(code, message, 403)

    def _read(self, connector_id: str, operation: str, payload: dict[str, Any], *, actor: str,
              key: str) -> tuple[dict[str, Any], str]:
        integration = self.service.integrations
        result = integration.invoke(connector_id, operation, payload, actor=actor, idempotency_key=key)
        if result.status != "SUCCEEDED":
            code = result.error_code or "E_LOT_IMPACT_READ_FAILED"
            message = result.error_message or f"读取 {operation} 失败"
            if code == "E_NOT_FOUND":
                raise LotImpactError("E_LOT_NOT_FOUND", message, 404)
            if result.error_category == "VALIDATION":
                raise LotImpactError(code, message, 422)
            raise LotImpactError(code, message, 502)
        response = result.response if isinstance(result.response, dict) else {}
        return response, result.call_id

    def _read_optional(self, connector_id: str, operation: str, payload: dict[str, Any], *, actor: str,
                       key: str, lot_id: str, finding_code: str, entity_kind: str, entity_id: str,
                       message: str) -> dict[str, Any] | None:
        try:
            data, _call_id = self._read(connector_id, operation, payload, actor=actor, key=key)
            return data
        except LotImpactError as exc:
            if exc.code != "E_LOT_NOT_FOUND":
                raise
            self._record_finding(lot_id, finding_code, entity_kind, entity_id, message)
            return None

    def _current_ref_or_default(self, kind: str, object_id: str, fallback_revision: str = "rev-001") -> dict[str, Any]:
        obj = self.service._current_object(kind, object_id)
        return {"kind": kind, "id": object_id, "revision": (obj or {}).get("revision") or fallback_revision}

    @staticmethod
    def _obj_ref(obj: dict[str, Any]) -> dict[str, Any]:
        return {"kind": obj["kind"], "id": obj["id"], "revision": obj["revision"]}

    def _base_object(self, kind: str, object_id: str, revision: str, *, raw: dict[str, Any] | None,
                     actor: str, action: str, source_system: str | None = None,
                     source_record_id: str | None = None, source_version: str | None = None) -> dict[str, Any]:
        raw = raw or {}
        now = _now()
        return {
            "kind": kind,
            "id": object_id,
            "revision": revision,
            "dataOrigin": "simulation",
            "authorityStatus": "candidate_not_approved",
            "temporalGroup": "historical_current_state",
            "sourceSystem": source_system or raw.get("sourceSystem") or "SIMULATOR",
            "sourceRecordId": str(source_record_id or raw.get("sourceRecordId") or raw.get("id") or object_id),
            "sourceVersion": str(source_version if source_version is not None else (raw.get("sourceVersion") or "1")),
            "occurredAt": raw.get("occurredAt") or now,
            "receivedAt": raw.get("receivedAt") or now,
            "recordedAt": now,
            "formedByAction": action,
        }

    @staticmethod
    def _fact_signature(obj: dict[str, Any]) -> str:
        volatile = {"revision", "recordedAt", "receivedAt", "occurredAt", "formedByAction"}
        return _canonical({k: v for k, v in obj.items() if k not in volatile})

    def _upsert_fact(self, kind: str, object_id: str, fields: dict[str, Any], *, actor: str, action: str,
                     raw: dict[str, Any] | None = None,
                     edges_fn: Callable[[dict[str, Any]], list[dict[str, Any]]] | None = None,
                     source_system: str | None = None,
                     source_record_id: str | None = None,
                     source_version: str | None = None) -> tuple[dict[str, Any], bool]:
        raw = raw or {}
        existing = self.service._current_object(kind, object_id)
        if existing is not None:
            candidate = dict(self._base_object(
                kind, object_id, existing["revision"], raw=raw, actor=actor, action=action,
                source_system=source_system, source_record_id=source_record_id, source_version=source_version,
            ))
            candidate.update(fields)
            if self._fact_signature(candidate) == self._fact_signature(existing):
                return existing, False
            revision = self.ledger._next_revision(str(existing["revision"]))
        else:
            revision = "rev-001"
        obj = dict(self._base_object(
            kind, object_id, revision, raw=raw, actor=actor, action=action,
            source_system=source_system, source_record_id=source_record_id, source_version=source_version,
        ))
        obj.update(fields)
        edges = edges_fn(self._obj_ref(obj)) if edges_fn else None
        report = self.ledger.upsert_cdm_object_and_outbox(
            obj=obj,
            actor=actor,
            action=action,
            canonical_edges=edges,
            relation_registry=self.service.relation_registry,
            site_config=self.service.site_config,
        )
        if not report.passed:
            code, message = _first_issue(report)
            raise LotImpactError(
                "E_LOT_IMPACT_FACT_INVALID",
                f"写入 {kind}:{object_id} 失败：{code} {message}",
                422,
                details=report.to_dict(),
            )
        return obj, True

    # ------------------------------------------------------------------
    # 场景局部发现/评估/批次状态持久化
    # ------------------------------------------------------------------
    def _clear_findings(self, lot_id: str) -> None:
        with self.ledger.conn:
            self.ledger.conn.execute("DELETE FROM lot_impact_findings WHERE lot_id = ?", (lot_id,))

    def _record_finding(self, lot_id: str, code: str, entity_kind: str, entity_id: str, message: str,
                        details: dict[str, Any] | None = None) -> None:
        finding_id = f"lif-{_sha([lot_id, code, entity_kind, entity_id])[:12]}"
        now = _now()
        with self.ledger.conn:
            self.ledger.conn.execute(
                """INSERT OR REPLACE INTO lot_impact_findings
                   (finding_id, lot_id, finding_code, entity_kind, entity_id, message, details_json, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (finding_id, lot_id, code, entity_kind, entity_id, message,
                 json.dumps(details or {}, ensure_ascii=False), now),
            )

    def _get_lot_state_row(self, lot_id: str) -> dict[str, Any] | None:
        row = self.ledger.conn.execute(
            "SELECT * FROM lot_impact_lot_states WHERE lot_id = ?", (lot_id,)
        ).fetchone()
        return dict(row) if row else None

    def _seed_lot_state(self, lot_id: str, raw: dict[str, Any], actor: str) -> dict[str, Any]:
        existing = self._get_lot_state_row(lot_id)
        if existing is not None:
            return existing
        raw_status = raw.get("dispositionStatus") or raw.get("lotStatus")
        mapped = self._map_lot_status(raw_status)
        source_status = str(raw.get("lotStatus") or "").upper()
        source_map = (self.config.get("statusMappings", {}) or {}).get("sourceLotStatus", {}) or {}
        if raw.get("dispositionStatus") is None and mapped == self._initial_lot_status() and source_status in source_map:
            mapped = source_map[source_status]
        if mapped not in set(self._allowed_lot_statuses()):
            mapped = self._initial_lot_status()
        now = _now()
        with self.ledger.conn:
            self.ledger.conn.execute(
                """INSERT INTO lot_impact_lot_states
                   (lot_id, status, status_revision, source_system, source_record_id, source_version,
                    last_event_id, reason, updated_by, updated_at)
                   VALUES (?, ?, 1, ?, ?, ?, NULL, ?, ?, ?)""",
                (
                    lot_id, mapped, raw.get("sourceSystem") or "SIM-WMS",
                    raw.get("sourceRecordId") or lot_id, str(raw.get("sourceVersion") or "1"),
                    "initial sync seed", actor, now,
                ),
            )
            write_audit_record(
                self.ledger.conn,
                tx_id=f"tx-lot-{hashlib.sha1(lot_id.encode()).hexdigest()[:12]}",
                action="LOT_STATUS_INITIALIZED",
                actor=actor,
                target_kind="MaterialLot",
                target_id=lot_id,
                target_revision="1",
                before_state=None,
                after_state={"status": mapped, "sourceStatus": source_status, "rawDisposition": raw.get("dispositionStatus")},
                recorded_at=now,
            )
        return self._get_lot_state_row(lot_id) or {}

    def _latest_assessment_row(self, lot_id: str) -> dict[str, Any] | None:
        row = self.ledger.conn.execute(
            "SELECT * FROM lot_impact_assessments WHERE lot_id = ? ORDER BY revision DESC LIMIT 1",
            (lot_id,),
        ).fetchone()
        return dict(row) if row else None

    @staticmethod
    def _row_to_assessment(row: dict[str, Any]) -> dict[str, Any]:
        try:
            result = json.loads(row.get("result_json") or "{}")
        except Exception:  # noqa: BLE001
            result = {}
        if not isinstance(result, dict):
            result = {}
        try:
            gaps = json.loads(row.get("gaps_json") or "[]")
        except Exception:  # noqa: BLE001
            gaps = []
        view: dict[str, Any] = {
            "assessmentId": row["assessment_id"],
            "lotId": row["lot_id"],
            "revision": int(row["revision"]),
            "scenarioId": row["scenario_id"],
            "status": row["status"],
            "lotStatus": row.get("lot_status"),
            "sourceKey": row.get("source_key"),
            "triggerEventId": row.get("trigger_event_id"),
            "createdAt": row.get("created_at"),
            "updatedAt": row.get("updated_at"),
            "assessedAt": row.get("assessed_at"),
            "containedAt": row.get("contained_at"),
            "closedAt": row.get("closed_at"),
            "impactScopeComplete": bool(row.get("impact_scope_complete")),
            "gaps": gaps,
        }
        for key, value in result.items():
            if key not in ("impactScopeComplete", "gaps", "scenarioId", "lotId"):
                view[key] = value
        return view

    def _open_assessment(self, lot_id: str, *, source_key: str, trigger_event_id: str | None,
                         lot_status: str, actor: str, reason: str) -> dict[str, Any]:
        latest = self._latest_assessment_row(lot_id)
        if latest is not None and latest.get("source_key") == source_key:
            return latest
        revision = int(latest["revision"]) + 1 if latest else 1
        assessment_id = f"lia-{lot_id}-r{revision}"
        now = _now()
        initial_result = {
            "impactScopeComplete": False,
            "gaps": [],
            "affectedProducts": [],
            "affectedProductCount": 0,
            "quantityBalance": None,
            "generatedAt": None,
            "openReason": reason,
        }
        with self.ledger.conn:
            self.ledger.conn.execute(
                """INSERT INTO lot_impact_assessments
                   (assessment_id, lot_id, revision, scenario_id, status, source_key, trigger_event_id,
                    lot_status, impact_scope_complete, result_json, gaps_json, created_at, updated_at)
                   VALUES (?, ?, ?, ?, 'OPEN', ?, ?, ?, 0, ?, '[]', ?, ?)""",
                (assessment_id, lot_id, revision, SCENARIO_ID, source_key, trigger_event_id,
                 lot_status, json.dumps(initial_result, ensure_ascii=False), now, now),
            )
            write_audit_record(
                self.ledger.conn,
                tx_id=f"tx-lot-open-{hashlib.sha1(assessment_id.encode()).hexdigest()[:10]}",
                action="LOT_IMPACT_ASSESSMENT_OPENED",
                actor=actor,
                target_kind="LotImpactAssessment",
                target_id=assessment_id,
                target_revision=str(revision),
                before_state={"previousAssessmentId": latest.get("assessment_id") if latest else None,
                              "previousStatus": latest.get("status") if latest else None},
                after_state={"lotId": lot_id, "status": "OPEN", "sourceKey": source_key,
                             "triggerEventId": trigger_event_id, "lotStatus": lot_status, "reason": reason},
                recorded_at=now,
            )
        row = self.ledger.conn.execute(
            "SELECT * FROM lot_impact_assessments WHERE assessment_id = ?", (assessment_id,)
        ).fetchone()
        return dict(row)

    def _assessment_view_by_id(self, assessment_id: str) -> dict[str, Any]:
        row = self.ledger.conn.execute(
            "SELECT * FROM lot_impact_assessments WHERE assessment_id = ?", (assessment_id,)
        ).fetchone()
        if row is None:
            raise LotImpactError("E_LOT_IMPACT_ASSESSMENT_NOT_FOUND", f"未找到评估 {assessment_id}", 404)
        return self._row_to_assessment(dict(row))

    # ------------------------------------------------------------------
    # 同步读取：批次主数据、消耗、谱系、单件与工艺上下文
    # ------------------------------------------------------------------
    def _materialize_lot(self, raw: dict[str, Any], actor: str) -> dict[str, Any]:
        lot_id = str(raw.get("id") or raw.get("materialLotId") or raw.get("lotId") or "")
        if not lot_id:
            raise LotImpactError("E_LOT_IMPACT_LOT_ID_MISSING", "物料批次读取结果缺少 id", 422)
        field_map = ((self.config.get("fieldMappings", {}) or {}).get("MaterialLot") or {})
        fields: dict[str, Any] = {}
        for target_field, source_field in field_map.items():
            if source_field in raw:
                fields[target_field] = raw[source_field]
        fields.setdefault("lotNumber", raw.get("lotNumber") or lot_id)
        fields.setdefault("materialCode", raw.get("materialCode") or "UNKNOWN")
        fields.setdefault("quantity", float(raw.get("quantity") or 0))
        fields.setdefault("unitOfMeasure", raw.get("unitOfMeasure") or "EA")
        source_status = str(raw.get("lotStatus") or "AVAILABLE").upper()
        status_map = (self.config.get("statusMappings", {}) or {}).get("sourceLotStatus", {}) or {}
        mapped = str(status_map.get(source_status) or source_status)
        if mapped not in {"AVAILABLE", "ALLOCATED", "CONSUMED", "QUARANTINED"}:
            mapped = "AVAILABLE"
        fields["lotStatus"] = mapped
        if raw.get("supplierCode") is not None:
            fields["supplierCode"] = raw.get("supplierCode")
        if isinstance(raw.get("inventory"), dict):
            fields["inventory"] = raw.get("inventory")
        fields["dispositionStatus"] = self._map_lot_status(raw.get("dispositionStatus") or raw.get("lotStatus"))
        obj, _changed = self._upsert_fact(
            "MaterialLot", lot_id, fields, actor=actor, action="SYNC_LOT_IMPACT_FACT", raw=raw,
        )
        return obj

    def _sync_process(self, wo_id: str, wo_raw: dict[str, Any], connectors: dict[str, str], *,
                      actor: str, base: str, lot_id: str) -> dict[str, Any]:
        result: dict[str, Any] = {
            "wo_ref": None, "route_ref": None, "operation_refs": [], "primary_op_ref": None,
            "default_role_id": str(wo_raw.get("assignedRoleId") or "role-tightening-03"),
            "standard_refs": [],
        }
        specs = wo_raw.get("frozenToleranceSpecs") if isinstance(wo_raw.get("frozenToleranceSpecs"), list) else []
        route_raw_ref = wo_raw.get("adoptedBopRouteRef") or {}
        route_id = _ref_id(route_raw_ref)
        route_raw: dict[str, Any] | None = None
        if route_id:
            route_raw = self._read_optional(
                connectors["PLM"], "read-bop-route", {"routeId": route_id}, actor=actor,
                key=f"{base}:read-route:{route_id}", lot_id=lot_id, finding_code="MISSING_BOP_ROUTE",
                entity_kind="WorkOrder", entity_id=wo_id, message=f"工单 {wo_id} 缺少工艺路线 {route_id}",
            )
        op_entries: list[tuple[str, int]] = []
        if route_raw:
            for idx, op in enumerate(route_raw.get("operations") or []):
                if not isinstance(op, dict):
                    continue
                op_id = _ref_id(op.get("operationRef")) or str(op.get("operationDefId") or op.get("id") or "")
                if op_id:
                    seq = op.get("sequenceNo")
                    try:
                        seq_no = int(seq)
                    except (TypeError, ValueError):
                        seq_no = (idx + 1) * 10
                    op_entries.append((op_id, seq_no))
        if not op_entries:
            adopted_op_id = _ref_id(wo_raw.get("adoptedOperationRef")) or str(wo_raw.get("operationDefId") or "")
            if adopted_op_id:
                op_entries.append((adopted_op_id, 10))

        standard_refs: list[dict[str, Any]] = []
        op_refs: list[dict[str, Any]] = []
        for op_id, _seq_no in op_entries:
            op_raw = self._read_optional(
                connectors["PLM"], "read-operation-definition", {"operationDefId": op_id}, actor=actor,
                key=f"{base}:read-op:{op_id}", lot_id=lot_id, finding_code="MISSING_OPERATION_DEFINITION",
                entity_kind="OperationDefinition", entity_id=op_id, message=f"缺少工序定义 {op_id}",
            )
            if op_raw is None:
                continue
            raw_std_refs = op_raw.get("standardRefs") if isinstance(op_raw.get("standardRefs"), list) else []
            if not raw_std_refs:
                raw_std_refs = [s.get("standardRef") for s in specs if isinstance(s, dict) and s.get("standardRef")]
            local_std_refs: list[dict[str, Any]] = []
            for sref in raw_std_refs:
                if not isinstance(sref, dict) or not sref.get("id"):
                    continue
                std_id = str(sref["id"])
                std_rev = str(sref.get("revision") or "rev-001")
                spec = next(
                    (s for s in specs if isinstance(s, dict) and _ref_id(s.get("standardRef")) == std_id),
                    specs[0] if specs else {},
                )
                std_fields = {
                    "parameterName": str(spec.get("parameterName") or op_raw.get("operationName") or op_raw.get("displayName") or "工艺参数"),
                    "pointId": str(spec.get("pointId") or "pt-unknown"),
                    "engineeringUnit": str(spec.get("engineeringUnit") or "N/A"),
                    "lowerLimit": float(spec.get("lowerLimit", 0.0) or 0.0),
                    "upperLimit": float(spec.get("upperLimit", 0.0) or 0.0),
                }
                if spec.get("targetValue") is not None:
                    std_fields["targetValue"] = float(spec["targetValue"])
                std_raw = {
                    "sourceSystem": "SIM-PLM", "sourceRecordId": std_id, "sourceVersion": std_rev,
                    "occurredAt": op_raw.get("occurredAt") or wo_raw.get("occurredAt"),
                }
                std_obj, _ = self._upsert_fact(
                    "ProcessStandard", std_id, std_fields, actor=actor, action="SYNC_LOT_IMPACT_FACT",
                    raw=std_raw, source_system="SIM-PLM", source_record_id=std_id, source_version=std_rev,
                )
                local_std_refs.append(self._obj_ref(std_obj))
                if all(ref["id"] != std_obj["id"] for ref in standard_refs):
                    standard_refs.append(self._obj_ref(std_obj))
            op_fields = {
                "operationCode": str(op_raw.get("operationCode") or op_raw.get("operationDefId") or op_id),
                "operationName": str(op_raw.get("operationName") or op_raw.get("displayName") or op_id),
                "requiredRoleCapabilities": list(op_raw.get("requiredRoleCapabilities") or ["general"]),
                "standardRefs": local_std_refs or [self._current_ref_or_default("ProcessStandard", "std-unknown")],
                "workPointCode": str(op_raw.get("workPointCode") or self._default_work_point()),
                "requiredRoleId": str(op_raw.get("requiredRoleId") or result["default_role_id"]),
            }
            if not op_raw.get("sourceVersion"):
                self._record_finding(lot_id, "MISSING_SOURCE_VERSION", "OperationDefinition", op_id,
                                     f"工序定义 {op_id} 缺少 sourceVersion")
            op_obj, _ = self._upsert_fact(
                "OperationDefinition", op_id, op_fields, actor=actor, action="SYNC_LOT_IMPACT_FACT",
                raw=op_raw,
                edges_fn=lambda source_ref, refs=local_std_refs: [
                    {"relationFamily": "OPERATION_SPECIFIED_BY_STANDARD", "source": source_ref, "target": ref}
                    for ref in refs
                ],
            )
            op_refs.append(self._obj_ref(op_obj))

        route_ref: dict[str, Any] | None = None
        if route_raw and route_id:
            if not route_raw.get("sourceVersion"):
                self._record_finding(lot_id, "MISSING_SOURCE_VERSION", "BOPRoute", route_id,
                                     f"工艺路线 {route_id} 缺少 sourceVersion")
            op_ref_map = {ref["id"]: ref for ref in op_refs}
            normalized_ops: list[dict[str, Any]] = []
            for idx, op in enumerate(route_raw.get("operations") or []):
                if not isinstance(op, dict):
                    continue
                oid = _ref_id(op.get("operationRef")) or str(op.get("operationDefId") or op.get("id") or "")
                if not oid:
                    continue
                ref = op_ref_map.get(oid) or self._current_ref_or_default("OperationDefinition", oid)
                seq = op.get("sequenceNo")
                try:
                    seq_no = int(seq)
                except (TypeError, ValueError):
                    seq_no = (idx + 1) * 10
                normalized_ops.append({"sequenceNo": seq_no, "operationRef": ref})
            if normalized_ops:
                route_fields = {
                    "routeCode": str(route_raw.get("routeCode") or route_id),
                    "productCode": str(route_raw.get("productCode") or wo_raw.get("productCode") or "UNKNOWN"),
                    "operations": normalized_ops,
                }
                route_obj, _ = self._upsert_fact(
                    "BOPRoute", route_id, route_fields, actor=actor, action="SYNC_LOT_IMPACT_FACT",
                    raw=route_raw,
                    edges_fn=lambda source_ref, ops=normalized_ops: [
                        {"relationFamily": "BOP_CONTAINS_OPERATION", "source": source_ref,
                         "target": entry["operationRef"]}
                        for entry in ops
                    ],
                )
                route_ref = self._obj_ref(route_obj)

        if wo_id and wo_raw:
            if not wo_raw.get("sourceVersion"):
                self._record_finding(lot_id, "MISSING_SOURCE_VERSION", "WorkOrder", wo_id,
                                     f"工单 {wo_id} 缺少 sourceVersion")
            adopted_std_refs = standard_refs or [
                self._current_ref_or_default("ProcessStandard", _ref_id(ref) or "std-unknown")
                for ref in (wo_raw.get("adoptedProcessStandards") or [])
            ]
            route_ref_final = route_ref or (
                self._current_ref_or_default("BOPRoute", route_id) if route_id
                else {"kind": "BOPRoute", "id": f"missing-{wo_id}", "revision": "rev-001"}
            )
            primary_op_ref = op_refs[0] if op_refs else (
                self._current_ref_or_default("OperationDefinition", _ref_id(wo_raw.get("adoptedOperationRef")))
                if _ref_id(wo_raw.get("adoptedOperationRef"))
                else {"kind": "OperationDefinition", "id": f"missing-{wo_id}", "revision": "rev-001"}
            )
            normalized_specs: list[dict[str, Any]] = []
            for spec in specs:
                if not isinstance(spec, dict):
                    continue
                item = dict(spec)
                sref = item.get("standardRef") if isinstance(item.get("standardRef"), dict) else {}
                if not sref.get("id") and adopted_std_refs:
                    sref = adopted_std_refs[0]
                sref = dict(sref)
                sref.setdefault("kind", "ProcessStandard")
                sref["revision"] = str(sref.get("revision") or "rev-001")
                item["standardRef"] = sref
                item.setdefault("pointId", "pt-unknown")
                item.setdefault("workPointCode", self._default_work_point())
                item.setdefault("lowerLimit", 0.0)
                item.setdefault("upperLimit", 0.0)
                item.setdefault("engineeringUnit", "N/A")
                normalized_specs.append(item)
            order_status = str(wo_raw.get("orderStatus") or "COMPLETED").upper()
            if order_status not in ALLOWED_WORK_ORDER_STATUS:
                order_status = "COMPLETED"
            wo_fields = {
                "workOrderCode": str(wo_raw.get("workOrderCode") or wo_id),
                "productCode": str(wo_raw.get("productCode") or "UNKNOWN"),
                "targetQuantity": int(wo_raw.get("targetQuantity") or 1),
                "orderStatus": order_status,
                "assignedRoleId": str(wo_raw.get("assignedRoleId") or result["default_role_id"]),
                "adoptedBopRouteRef": route_ref_final,
                "adoptedOperationRef": primary_op_ref,
                "adoptedProcessStandards": adopted_std_refs or [self._current_ref_or_default("ProcessStandard", "std-unknown")],
                "frozenToleranceSpecs": normalized_specs,
                "routingSource": {"routeRef": route_ref_final, "operationRefs": op_refs},
            }
            wo_obj, _ = self._upsert_fact(
                "WorkOrder", wo_id, wo_fields, actor=actor, action="SYNC_LOT_IMPACT_FACT", raw=wo_raw,
                edges_fn=lambda source_ref, rr=route_ref_final, stds=adopted_std_refs: [
                    {"relationFamily": "WORK_ORDER_ADOPTS_BOP", "source": source_ref, "target": rr},
                    *[
                        {"relationFamily": "WORK_ORDER_USES_STANDARD", "source": source_ref, "target": std_ref}
                        for std_ref in stds
                    ],
                ],
            )
            result["wo_ref"] = self._obj_ref(wo_obj)

        result["route_ref"] = route_ref
        result["operation_refs"] = op_refs
        result["primary_op_ref"] = op_refs[0] if op_refs else None
        result["standard_refs"] = standard_refs
        return result

    def _ensure_execution(self, execution_id: str, product_raw: dict[str, Any], *, wo_ref: dict[str, Any],
                          product_ref: dict[str, Any], op_ref: dict[str, Any], role_ref: dict[str, Any],
                          work_point_code: str, execution_state: str, actor: str) -> dict[str, Any]:
        if execution_state not in ALLOWED_EXECUTION_STATES:
            execution_state = "COMPLETED"
        execution_raw = {
            "sourceSystem": "SIM-MES", "sourceRecordId": execution_id,
            "sourceVersion": product_raw.get("sourceVersion") or "1",
            "occurredAt": product_raw.get("occurredAt") or _now(),
            "receivedAt": product_raw.get("receivedAt"),
        }
        fields = {
            "executionCode": str(product_raw.get("executionCode") or execution_id),
            "workOrderRef": wo_ref,
            "productSnRef": product_ref,
            "operationDefRef": op_ref,
            "roleRef": role_ref,
            "workPointCode": work_point_code,
            "executionState": execution_state,
        }
        obj, _ = self._upsert_fact(
            "OperationExecution", execution_id, fields, actor=actor,
            action="SYNC_LOT_IMPACT_FACT", raw=execution_raw,
            edges_fn=lambda source_ref: [
                {"relationFamily": "EXECUTION_FOR_WORK_ORDER", "source": source_ref, "target": wo_ref},
                {"relationFamily": "EXECUTION_OF_PRODUCT_SN", "source": source_ref, "target": product_ref},
                {"relationFamily": "EXECUTION_AT_ROLE", "source": source_ref, "target": role_ref},
            ],
        )
        return obj

    def _set_execution_state(self, execution_id: str, state: str, actor: str, action: str) -> None:
        current = self.service._current_object("OperationExecution", execution_id)
        if current is None or current.get("executionState") == state:
            return
        obj = dict(current)
        obj["revision"] = self.ledger._next_revision(str(current["revision"]))
        obj["executionState"] = state
        obj["formedByAction"] = action
        obj["recordedAt"] = _now()
        obj["receivedAt"] = obj.get("receivedAt") or obj["recordedAt"]
        source_ref = self._obj_ref(obj)
        edges = [
            {"relationFamily": "EXECUTION_FOR_WORK_ORDER", "source": source_ref, "target": obj["workOrderRef"]},
            {"relationFamily": "EXECUTION_OF_PRODUCT_SN", "source": source_ref, "target": obj["productSnRef"]},
            {"relationFamily": "EXECUTION_AT_ROLE", "source": source_ref, "target": obj["roleRef"]},
        ]
        report = self.ledger.upsert_cdm_object_and_outbox(
            obj=obj, actor=actor, action=action, canonical_edges=edges,
            relation_registry=self.service.relation_registry, site_config=self.service.site_config,
        )
        if not report.passed:
            code, message = _first_issue(report)
            raise LotImpactError("E_LOT_IMPACT_EXECUTION_STATE", f"更新执行状态失败：{code} {message}", 422)

    def _sync_process_parameter(self, param_raw: dict[str, Any], *, wo_ref: dict[str, Any],
                                product_ref: dict[str, Any], exec_ref: dict[str, Any], actor: str,
                                lot_id: str) -> None:
        param_id = str(param_raw.get("id") or param_raw.get("recordId") or "")
        if not param_id:
            return
        if not param_raw.get("sourceVersion"):
            self._record_finding(lot_id, "MISSING_SOURCE_VERSION", "ProcessParameterRecord", param_id,
                                 f"过程参数记录 {param_id} 缺少 sourceVersion")
        std_id = str(param_raw.get("standardId") or _ref_id(param_raw.get("standardRef")) or "std-unknown")
        std_ref = self._current_ref_or_default("ProcessStandard", std_id)
        role_ref = {"kind": "ManufacturingRole", "id": str(param_raw.get("roleId") or "role-tightening-03"), "revision": "rev-001"}
        fields = {
            "workOrderRef": wo_ref,
            "productSnRef": product_ref,
            "executionRef": exec_ref,
            "standardRef": std_ref,
            "roleRef": role_ref,
            "pointId": str(param_raw.get("pointId") or "pt-unknown"),
            "workPointCode": str(param_raw.get("workPointCode") or self._default_work_point()),
            "measuredValue": float(param_raw.get("measuredValue")),
            "engineeringUnit": str(param_raw.get("engineeringUnit") or "N/A"),
            "resultCode": str(param_raw.get("resultCode") or "PASS"),
            "timeQualityStatus": str(param_raw.get("timeQualityStatus") or "OK"),
            "clockSkewMs": int(param_raw.get("clockSkewMs") or 0),
        }
        self._upsert_fact(
            "ProcessParameterRecord", param_id, fields, actor=actor, action="SYNC_LOT_IMPACT_FACT",
            raw=param_raw,
            edges_fn=lambda source_ref: [
                {"relationFamily": "PARAMETER_FOR_EXECUTION", "source": source_ref, "target": exec_ref},
                {"relationFamily": "PARAMETER_CHECKED_BY_STANDARD", "source": source_ref, "target": std_ref},
            ],
        )

    def _sync_inspection(self, insp_raw: dict[str, Any], *, product_ref: dict[str, Any],
                         exec_ref: dict[str, Any], actor: str, lot_id: str) -> None:
        insp_id = str(insp_raw.get("id") or insp_raw.get("inspectionId") or "")
        if not insp_id:
            return
        if not insp_raw.get("sourceVersion"):
            self._record_finding(lot_id, "MISSING_SOURCE_VERSION", "InspectionRecord", insp_id,
                                 f"检验记录 {insp_id} 缺少 sourceVersion")
        fields = {
            "inspectionType": str(insp_raw.get("inspectionType") or "FINAL"),
            "executionRef": exec_ref,
            "productSnRef": product_ref,
            "inspectorId": str(insp_raw.get("inspectorId") or "qa-sim"),
            "inspectionResult": str(insp_raw.get("inspectionResult") or "PASS"),
            "summaryNote": str(insp_raw.get("summaryNote") or ""),
        }
        self._upsert_fact(
            "InspectionRecord", insp_id, fields, actor=actor, action="SYNC_LOT_IMPACT_FACT",
            raw=insp_raw,
            edges_fn=lambda source_ref: [
                {"relationFamily": "INSPECTION_FOR_EXECUTION", "source": source_ref, "target": exec_ref},
            ],
        )

    def _sync_quality_gate(self, gate_raw: dict[str, Any], *, product_ref: dict[str, Any],
                           inspection_ref: dict[str, Any] | None, actor: str, lot_id: str) -> None:
        gate_id = str(gate_raw.get("id") or gate_raw.get("gateReleaseId") or "")
        if not gate_id:
            return
        if not gate_raw.get("sourceVersion"):
            self._record_finding(lot_id, "MISSING_SOURCE_VERSION", "QualityGateRelease", gate_id,
                                 f"质量放行记录 {gate_id} 缺少 sourceVersion")
        decision = str(gate_raw.get("decision") or "RELEASED").upper()
        if decision not in ALLOWED_GATE_DECISIONS:
            decision = "RELEASED"
        evidence_refs = gate_raw.get("evidenceRefs") if isinstance(gate_raw.get("evidenceRefs"), list) else []
        if not evidence_refs:
            evidence_refs = [inspection_ref or {"kind": "InspectionRecord", "id": "missing-inspection", "revision": "rev-001"}]
        fields = {
            "gateCode": str(gate_raw.get("gateCode") or gate_id),
            "productSnRef": product_ref,
            "decision": decision,
            "approverId": str(gate_raw.get("approverId") or "qa-lead-sim"),
            "evidenceRefs": evidence_refs,
        }
        if isinstance(gate_raw.get("closedNcrRefs"), list):
            fields["closedNcrRefs"] = gate_raw["closedNcrRefs"]
        self._upsert_fact(
            "QualityGateRelease", gate_id, fields, actor=actor, action="SYNC_LOT_IMPACT_FACT",
            raw=gate_raw,
            edges_fn=lambda source_ref: [
                {"relationFamily": "QUALITY_GATE_FOR_PRODUCT_SN", "source": source_ref, "target": product_ref},
            ],
        )

    def _sync_as_built(self, ab_raw: dict[str, Any], *, product_ref: dict[str, Any], wo_ref: dict[str, Any],
                       actor: str, lot_id: str) -> None:
        ab_id = str(ab_raw.get("id") or ab_raw.get("asBuiltRelationId") or "")
        if not ab_id:
            return
        if not ab_raw.get("sourceVersion"):
            self._record_finding(lot_id, "MISSING_SOURCE_VERSION", "AsBuiltRelation", ab_id,
                                 f"实装谱系 {ab_id} 缺少 sourceVersion")
        lots_norm: list[dict[str, Any]] = []
        for entry in ab_raw.get("consumedMaterialLots") or []:
            if not isinstance(entry, dict):
                continue
            entry_lot_id = str(entry.get("materialLotId") or _ref_id(entry.get("materialLotRef")) or "")
            qty = entry.get("consumedQuantity")
            try:
                qty_num = float(qty)
            except (TypeError, ValueError):
                qty_num = 0.0
            if not entry_lot_id or qty_num <= 0:
                continue
            lots_norm.append({
                "workPointCode": str(entry.get("workPointCode") or self._default_work_point()),
                "materialLotRef": self._current_ref_or_default("MaterialLot", entry_lot_id),
                "consumedQuantity": qty_num,
            })
        param_refs = [
            self._current_ref_or_default("ProcessParameterRecord", str(pid))
            for pid in (ab_raw.get("parameterRecordIds") or ab_raw.get("paramIds") or [])
            if str(pid).strip()
        ]
        gate_refs = [
            self._current_ref_or_default("QualityGateRelease", str(gid))
            for gid in (ab_raw.get("qualityGateIds") or ab_raw.get("gateIds") or [])
            if str(gid).strip()
        ]
        if not lots_norm or not param_refs or not gate_refs:
            self._record_finding(lot_id, "INCOMPLETE_AS_BUILT_EVIDENCE", "AsBuiltRelation", ab_id,
                                 f"实装谱系 {ab_id} 缺少批次消耗、参数或质量放行引用")
            return
        fields = {
            "productSnRef": product_ref,
            "workOrderRef": wo_ref,
            "consumedMaterialLots": lots_norm,
            "parameterRecordRefs": param_refs,
            "qualityGateRefs": gate_refs,
        }
        self._upsert_fact(
            "AsBuiltRelation", ab_id, fields, actor=actor, action="SYNC_LOT_IMPACT_FACT",
            raw=ab_raw,
            edges_fn=lambda source_ref: [
                {"relationFamily": "AS_BUILT_FOR_PRODUCT_SN", "source": source_ref, "target": product_ref},
                *[
                    {"relationFamily": "AS_BUILT_BACKED_BY_GATE", "source": source_ref, "target": gate_ref}
                    for gate_ref in gate_refs
                ],
                *[
                    {"relationFamily": "AS_BUILT_CONSUMES_LOT", "source": source_ref,
                     "target": entry["materialLotRef"]}
                    for entry in lots_norm
                ],
            ],
        )

    def _needs_consumption(self, base: str, consumption_id: str) -> bool:
        _ = self.service.business_actions
        key = f"{base}:consume:{consumption_id}"
        row = self.ledger.conn.execute(
            "SELECT 1 FROM business_action_requests WHERE idempotency_key = ?", (key,)
        ).fetchone()
        return row is None

    def _consume_item(self, item: dict[str, Any], *, lot_id: str, product_id: str, lot_status: str,
                      actor: str, base: str, external_call_id: str | None) -> None:
        consumption_id = str(item.get("consumptionId") or item.get("id") or "")
        if not consumption_id:
            return
        key = f"{base}:consume:{consumption_id}"
        if not self._needs_consumption(base, consumption_id):
            return
        if lot_status != "AVAILABLE":
            self._record_finding(
                lot_id, "CONSUMPTION_REJECTED", "MaterialConsumption", consumption_id,
                f"批次 {lot_id} 当前状态为 {lot_status}，禁止继续消耗（记录 {consumption_id} 未入账）",
                {"lotStatus": lot_status},
            )
            return
        quantity = item.get("consumedQuantity") if item.get("consumedQuantity") is not None else item.get("quantity")
        try:
            qty = float(quantity)
        except (TypeError, ValueError):
            qty = 0.0
        work_point_code = str(item.get("workPointCode") or self._default_work_point())
        action_actor = str(item.get("actor") or actor)
        result = self.service.consume_material(
            product_sn_id=product_id,
            material_lot_id=lot_id,
            quantity=qty,
            work_point_code=work_point_code,
            actor=action_actor,
            idempotency_key=key,
            unit_of_measure=item.get("unitOfMeasure"),
            role="lot-controller",
            source_version=str(item.get("sourceVersion") or "1"),
            external_call_id=external_call_id,
        )
        if result.status != "SUCCEEDED":
            payload = result.result if isinstance(result.result, dict) else {}
            report = payload.get("report") if isinstance(payload.get("report"), dict) else {}
            issues = report.get("issues") if isinstance(report.get("issues"), list) else []
            first = issues[0] if issues else {}
            code = str(first.get("code") or "E_LOT_CONSUMPTION_REJECTED")
            message = str(first.get("message") or "物料消耗入账被业务动作边界拒绝")
            self._record_finding(
                lot_id, "CONSUMPTION_REJECTED", "MaterialConsumption", consumption_id,
                f"消耗记录 {consumption_id} 未入账：{code} {message}",
                {"errorCode": code, "consumptionId": consumption_id},
            )

    def _sync_product(self, product_id: str, connectors: dict[str, str], *, actor: str, base: str,
                      lot_id: str, consumption_items: list[dict[str, Any]], asbuilt_items: list[dict[str, Any]],
                      consumption_call_id: str | None, lot_status: str) -> None:
        product_raw = self._read_optional(
            connectors["MES"], "read-product", {"productSnId": product_id}, actor=actor,
            key=f"{base}:read-product:{product_id}", lot_id=lot_id, finding_code="MISSING_PRODUCT_OBJECT",
            entity_kind="ProductSN", entity_id=product_id, message=f"缺少产品单件对象 {product_id}",
        )
        if product_raw is None:
            return
        if not product_raw.get("sourceVersion"):
            self._record_finding(lot_id, "MISSING_SOURCE_VERSION", "ProductSN", product_id,
                                 f"产品单件 {product_id} 缺少 sourceVersion")
        wo_id = str(product_raw.get("workOrderId") or _ref_id(product_raw.get("workOrderRef")) or "")
        wo_raw: dict[str, Any] | None = None
        if wo_id:
            wo_raw = self._read_optional(
                connectors["MES"], "read-work-order", {"workOrderId": wo_id}, actor=actor,
                key=f"{base}:read-workorder:{wo_id}", lot_id=lot_id, finding_code="MISSING_WORK_ORDER_OBJECT",
                entity_kind="WorkOrder", entity_id=wo_id, message=f"产品 {product_id} 缺少工单 {wo_id}",
            )
        else:
            self._record_finding(lot_id, "MISSING_WORK_ORDER_OBJECT", "ProductSN", product_id,
                                 f"产品 {product_id} 未关联工单")
        process = self._sync_process(wo_id, wo_raw or {}, connectors, actor=actor, base=base, lot_id=lot_id) if wo_id and wo_raw else {
            "wo_ref": None, "route_ref": None, "operation_refs": [], "primary_op_ref": None,
            "default_role_id": "role-tightening-03", "standard_refs": [],
        }
        wo_ref = process.get("wo_ref") or {
            "kind": "WorkOrder", "id": wo_id or f"missing-{product_id}", "revision": "rev-001",
        }
        existing_product = self.service._current_object("ProductSN", product_id)
        raw_lifecycle = str(product_raw.get("lifecycleState") or "RELEASED").upper()
        if raw_lifecycle not in ALLOWED_PRODUCT_LIFECYCLE:
            raw_lifecycle = "RELEASED"
        # 本地围堵已置 HOLD 的产品，不被后续重放同步覆盖回原生命周期状态
        if existing_product is not None and existing_product.get("lifecycleState") == "HOLD":
            raw_lifecycle = "HOLD"
        product_fields = {
            "productSn": str(product_raw.get("productSn") or product_id),
            "productCode": str(product_raw.get("productCode") or (wo_raw or {}).get("productCode") or "UNKNOWN"),
            "carrierType": str(product_raw.get("carrierType") or "FINAL_PRODUCT"),
            "workOrderRef": wo_ref,
            "lifecycleState": raw_lifecycle,
            "flowStage": str(product_raw.get("flowStage") or ""),
        }
        product_obj, _ = self._upsert_fact(
            "ProductSN", product_id, product_fields, actor=actor, action="SYNC_LOT_IMPACT_FACT",
            raw=product_raw,
        )
        product_ref = self._obj_ref(product_obj)

        op_id = str(product_raw.get("operationDefId") or _ref_id((wo_raw or {}).get("adoptedOperationRef")) or "")
        op_ref = process.get("primary_op_ref") or (
            self._current_ref_or_default("OperationDefinition", op_id) if op_id else None
        )
        if op_ref is None:
            self._record_finding(lot_id, "MISSING_OPERATION_DEFINITION", "ProductSN", product_id,
                                 f"产品 {product_id} 缺少工序定义上下文")
            op_ref = {"kind": "OperationDefinition", "id": f"missing-{product_id}", "revision": "rev-001"}
        role_id = str(product_raw.get("roleId") or process.get("default_role_id") or "role-tightening-03")
        role_ref = {"kind": "ManufacturingRole", "id": role_id, "revision": "rev-001"}
        work_point_code = str(product_raw.get("workPointCode") or self._default_work_point())
        exec_id = str(product_raw.get("executionId") or f"exec-{product_id}")
        raw_exec_state = str(product_raw.get("executionState") or "COMPLETED").upper()
        if raw_exec_state not in ALLOWED_EXECUTION_STATES:
            raw_exec_state = "COMPLETED"
        pending_consumptions = [
            item for item in consumption_items
            if self._needs_consumption(base, str(item.get("consumptionId") or item.get("id") or ""))
            and lot_status == "AVAILABLE"
        ]
        working_state = "RUNNING" if pending_consumptions else raw_exec_state
        exec_obj = self._ensure_execution(
            exec_id, product_raw, wo_ref=wo_ref, product_ref=product_ref, op_ref=op_ref,
            role_ref=role_ref, work_point_code=work_point_code, execution_state=working_state, actor=actor,
        )
        exec_ref = self._obj_ref(exec_obj)

        for param_id in product_raw.get("parameterIds") or []:
            param_raw = self._read_optional(
                connectors["MES"], "read-process-parameter-record", {"recordId": str(param_id)}, actor=actor,
                key=f"{base}:read-param:{param_id}", lot_id=lot_id,
                finding_code="MISSING_PROCESS_PARAMETER_RECORD", entity_kind="ProductSN", entity_id=product_id,
                message=f"产品 {product_id} 缺少过程参数记录 {param_id}",
            )
            if param_raw is not None:
                self._sync_process_parameter(
                    param_raw, wo_ref=wo_ref, product_ref=product_ref, exec_ref=exec_ref,
                    actor=actor, lot_id=lot_id,
                )

        inspection_ref: dict[str, Any] | None = None
        insp_id = str(product_raw.get("inspectionId") or "")
        if insp_id:
            insp_raw = self._read_optional(
                connectors["QMS"], "read-inspection", {"inspectionId": insp_id}, actor=actor,
                key=f"{base}:read-inspection:{insp_id}", lot_id=lot_id,
                finding_code="MISSING_INSPECTION_RECORD", entity_kind="ProductSN", entity_id=product_id,
                message=f"产品 {product_id} 缺少检验记录 {insp_id}",
            )
            if insp_raw is not None:
                self._sync_inspection(
                    insp_raw, product_ref=product_ref, exec_ref=exec_ref, actor=actor, lot_id=lot_id,
                )
                inspection_ref = self._current_ref_or_default("InspectionRecord", insp_id)
        else:
            self._record_finding(lot_id, "MISSING_INSPECTION_RECORD", "ProductSN", product_id,
                                 f"产品 {product_id} 未关联检验记录")

        gate_id = str(product_raw.get("qualityGateId") or "")
        if gate_id:
            gate_raw = self._read_optional(
                connectors["QMS"], "read-quality-release", {"gateReleaseId": gate_id}, actor=actor,
                key=f"{base}:read-gate:{gate_id}", lot_id=lot_id,
                finding_code="MISSING_QUALITY_GATE_RELEASE", entity_kind="ProductSN", entity_id=product_id,
                message=f"产品 {product_id} 缺少质量放行记录 {gate_id}",
            )
            if gate_raw is not None:
                self._sync_quality_gate(
                    gate_raw, product_ref=product_ref, inspection_ref=inspection_ref, actor=actor, lot_id=lot_id,
                )
        else:
            self._record_finding(lot_id, "MISSING_QUALITY_GATE_RELEASE", "ProductSN", product_id,
                                 f"产品 {product_id} 未关联质量放行记录")

        for ab_raw in asbuilt_items:
            ab_product_id = str(ab_raw.get("productSnId") or _ref_id(ab_raw.get("productSnRef")) or "")
            if ab_product_id not in ("", product_id):
                continue
            self._sync_as_built(
                ab_raw, product_ref=product_ref, wo_ref=wo_ref, actor=actor, lot_id=lot_id,
            )

        for item in consumption_items:
            self._consume_item(
                item, lot_id=lot_id, product_id=product_id, lot_status=lot_status,
                actor=actor, base=base, external_call_id=consumption_call_id,
            )

        if pending_consumptions:
            # 历史消耗入账完成后，恢复权威执行状态（如 COMPLETED），保留动作审计与修订轨迹
            self._ensure_execution(
                exec_id, product_raw, wo_ref=wo_ref, product_ref=product_ref, op_ref=op_ref,
                role_ref=role_ref, work_point_code=work_point_code, execution_state=raw_exec_state, actor=actor,
            )

    def sync_lot(self, lot_id: str | None = None, *, actor: str = "lot-controller-1",
                 role: str | None = "lot-controller", idempotency_key: str | None = None) -> dict[str, Any]:
        """读取批次主数据、消耗/谱系与受影响单件上下文并物化为规范事实，开启影响评估。"""
        self._authorize(role, "AssessLotImpact", actor)
        lot_id = str(lot_id or (self.config.get("identifiers", {}) or {}).get("lotId") or "").strip()
        if not lot_id:
            raise LotImpactError("E_LOT_IMPACT_LOT_ID_MISSING", "必须提供 lotId", 400)
        connectors = self._ensure_connectors()
        base = str(idempotency_key or f"pc6-sync:{lot_id}")
        self._clear_findings(lot_id)
        _ = self.service.business_actions
        lot_raw, _lot_call_id = self._read(
            connectors["WMS"], "read-material-lot", {"materialLotId": lot_id}, actor=actor,
            key=f"{base}:read-lot",
        )
        self._materialize_lot(lot_raw, actor)
        state_row = self._seed_lot_state(lot_id, lot_raw, actor)

        consumption_resp, consumption_call_id = self._read(
            connectors["MES"], "read-material-consumptions", {"materialLotId": lot_id}, actor=actor,
            key=f"{base}:read-consumptions",
        )
        asbuilt_resp, _asbuilt_call_id = self._read(
            connectors["MES"], "read-as-built-relations", {"materialLotId": lot_id}, actor=actor,
            key=f"{base}:read-asbuilt",
        )
        consumption_items = [item for item in (consumption_resp.get("items") or []) if isinstance(item, dict)]
        asbuilt_items = [item for item in (asbuilt_resp.get("items") or []) if isinstance(item, dict)]
        for item in consumption_items:
            cid = str(item.get("consumptionId") or item.get("id") or "unknown")
            if not item.get("sourceVersion"):
                self._record_finding(
                    lot_id, "MISSING_SOURCE_VERSION", "MaterialConsumption", cid,
                    f"消耗记录 {cid} 缺少源版本，无法完整确认来源修订",
                )
        for item in asbuilt_items:
            aid = str(item.get("id") or item.get("asBuiltRelationId") or "unknown")
            if not item.get("sourceVersion"):
                self._record_finding(
                    lot_id, "MISSING_SOURCE_VERSION", "AsBuiltRelation", aid,
                    f"实装谱系 {aid} 缺少源版本",
                )

        consumptions_by_product: dict[str, list[dict[str, Any]]] = {}
        for item in consumption_items:
            pid = str(item.get("productSnId") or _ref_id(item.get("productSnRef")) or "")
            if pid:
                consumptions_by_product.setdefault(pid, []).append(item)
        asbuilt_by_product: dict[str, list[dict[str, Any]]] = {}
        for item in asbuilt_items:
            pid = str(item.get("productSnId") or _ref_id(item.get("productSnRef")) or "")
            if pid:
                asbuilt_by_product.setdefault(pid, []).append(item)
        product_ids = sorted(set(consumptions_by_product) | set(asbuilt_by_product))
        for pid in product_ids:
            self._sync_product(
                pid, connectors, actor=actor, base=base, lot_id=lot_id,
                consumption_items=consumptions_by_product.get(pid, []),
                asbuilt_items=asbuilt_by_product.get(pid, []),
                consumption_call_id=consumption_call_id, lot_status=str(state_row.get("status") or "AVAILABLE"),
            )

        current_state = self._get_lot_state_row(lot_id) or state_row
        source_key = "sync:" + _sha({
            "lotId": lot_id,
            "lotVersion": lot_raw.get("sourceVersion"),
            "consumptions": sorted(
                [str(item.get("consumptionId") or item.get("id") or ""), str(item.get("sourceVersion") or "") ]
                for item in consumption_items
            ),
            "asBuilt": sorted(
                [str(item.get("id") or item.get("asBuiltRelationId") or ""), str(item.get("sourceVersion") or "")]
                for item in asbuilt_items
            ),
            "products": product_ids,
        })[:16]
        row = self._open_assessment(
            lot_id, source_key=source_key, trigger_event_id=None,
            lot_status=str(current_state.get("status") or "AVAILABLE"), actor=actor, reason="sync_lot",
        )
        return self._row_to_assessment(row)

    # ------------------------------------------------------------------
    # 影响范围计算与完整性判定
    # ------------------------------------------------------------------
    def _compute_scope(self, lot_id: str) -> dict[str, Any]:
        lot = self.service._current_object("MaterialLot", lot_id)
        if lot is None:
            raise LotImpactError("E_LOT_NOT_FOUND", f"未找到物料批次 {lot_id}，请先同步批次事实", 404)
        consumed_rows = self.ledger.conn.execute(
            "SELECT * FROM material_consumptions WHERE material_lot_id = ? ORDER BY occurred_at ASC, rowid ASC",
            (lot_id,),
        ).fetchall()
        consumption_rows = [dict(row) for row in consumed_rows]
        consumption_by_product: dict[str, list[dict[str, Any]]] = {}
        for row in consumption_rows:
            consumption_by_product.setdefault(str(row["product_sn_id"]), []).append(row)

        asbuilt_objects: list[dict[str, Any]] = []
        asbuilt_ids: set[str] = set()
        for obj in self.service._current_objects("AsBuiltRelation"):
            consumed_lots = obj.get("consumedMaterialLots") or []
            lot_ids = {str((entry.get("materialLotRef") or {}).get("id") or "") for entry in consumed_lots if isinstance(entry, dict)}
            if lot_id in lot_ids:
                asbuilt_objects.append(obj)
                asbuilt_ids.add(str(obj.get("id")))
        relation_rows = self.ledger.conn.execute(
            "SELECT source_id FROM canonical_relations WHERE relation_family = 'AS_BUILT_CONSUMES_LOT' AND target_id = ?",
            (lot_id,),
        ).fetchall()
        for row in relation_rows:
            ab_id = str(row["source_id"])
            if ab_id not in asbuilt_ids:
                obj = self.service._current_object("AsBuiltRelation", ab_id)
                if obj is not None:
                    asbuilt_objects.append(obj)
                    asbuilt_ids.add(ab_id)
        asbuilt_by_product: dict[str, list[dict[str, Any]]] = {}
        for obj in asbuilt_objects:
            pid = str(_ref_id(obj.get("productSnRef")) or "")
            if pid:
                asbuilt_by_product.setdefault(pid, []).append(obj)

        product_ids = sorted(set(consumption_by_product) | set(asbuilt_by_product))
        persisted_findings = [
            dict(row) for row in self.ledger.conn.execute(
                "SELECT * FROM lot_impact_findings WHERE lot_id = ? ORDER BY finding_code ASC, entity_kind ASC, entity_id ASC",
                (lot_id,),
            ).fetchall()
        ]
        gaps: list[dict[str, Any]] = []
        seen_gap_keys: set[tuple[str, str, str]] = set()

        def add_gap(code: str, entity_kind: str, entity_id: str, message: str,
                    details: dict[str, Any] | None = None) -> None:
            key = (code, entity_kind, entity_id)
            if key in seen_gap_keys:
                return
            seen_gap_keys.add(key)
            item: dict[str, Any] = {
                "code": code, "entityKind": entity_kind, "entityId": entity_id, "message": message,
            }
            if details:
                item["details"] = details
            gaps.append(item)

        for finding in persisted_findings:
            details = None
            if finding.get("details_json"):
                try:
                    details = json.loads(finding["details_json"])
                except Exception:  # noqa: BLE001
                    details = None
            add_gap(
                str(finding["finding_code"]), str(finding["entity_kind"]), str(finding["entity_id"]),
                str(finding["message"]), details,
            )

        # 确保业务动作表存在（product_history 读取 ConsumeMaterial 审计关联需要）
        _ = self.service.business_actions
        history_service = ClosedLoopService(self.service)
        executions = self.service._current_objects("OperationExecution")
        parameters = self.service._current_objects("ProcessParameterRecord")
        inspections = self.service._current_objects("InspectionRecord")
        gates = self.service._current_objects("QualityGateRelease")
        current_as_builts = self.service._current_objects("AsBuiltRelation")
        flow_counts: dict[str, int] = {"AT_SITE": 0, "IN_STOCK": 0, "IN_TRANSIT": 0, "SHIPPED": 0, "UNKNOWN": 0}

        def matches_product(obj: dict[str, Any], pid: str, field: str = "productSnRef") -> bool:
            return str(_ref_id(obj.get(field)) or obj.get("productSnId") or "") == pid

        action_id_by_consumption: dict[str, str] = {}
        for action_row in self.ledger.conn.execute(
            "SELECT action_id, result_json FROM business_action_requests WHERE action = 'ConsumeMaterial'"
        ).fetchall():
            try:
                parsed = json.loads(action_row["result_json"] or "{}")
            except Exception:  # noqa: BLE001
                continue
            business = parsed.get("business") if isinstance(parsed, dict) else None
            if isinstance(business, dict) and business.get("consumptionId"):
                action_id_by_consumption[str(business["consumptionId"])] = str(action_row["action_id"])
        affected_products: list[dict[str, Any]] = []
        for pid in product_ids:
            product = self.service._current_object("ProductSN", pid)
            if product is None:
                add_gap("MISSING_PRODUCT_OBJECT", "ProductSN", pid, f"缺少受影响产品单件 {pid}")
                affected_products.append({"productSnId": pid, "missing": True})
                flow_counts["UNKNOWN"] += 1
                continue
            flow_stage = str(product.get("flowStage") or "").strip().upper()
            if not flow_stage:
                add_gap("MISSING_PRODUCT_FLOW_STATE", "ProductSN", pid,
                        f"产品 {pid} 缺少在场/库存/流转状态，无法完成产品数量核对")
                flow_stage = "UNKNOWN"
            flow_counts[flow_stage] = flow_counts.get(flow_stage, 0) + 1
            if flow_stage not in flow_counts:
                flow_counts[flow_stage] = 1

            wo_id = str(_ref_id(product.get("workOrderRef")) or "")
            work_order = self.service._current_object("WorkOrder", wo_id) if wo_id else None
            if work_order is None:
                add_gap("MISSING_WORK_ORDER_OBJECT", "WorkOrder", wo_id or f"missing-{pid}",
                        f"产品 {pid} 缺少工单上下文 {wo_id}")
            product_executions = [obj for obj in executions if matches_product(obj, pid)]
            if not product_executions:
                add_gap("MISSING_OPERATION_EXECUTION", "ProductSN", pid, f"产品 {pid} 缺少工序执行记录")
            product_params = [obj for obj in parameters if matches_product(obj, pid)]
            if not product_params:
                add_gap("MISSING_PROCESS_PARAMETER_RECORD", "ProductSN", pid, f"产品 {pid} 缺少过程参数记录")
            product_inspections = [obj for obj in inspections if matches_product(obj, pid)]
            if not product_inspections:
                add_gap("MISSING_INSPECTION_RECORD", "ProductSN", pid, f"产品 {pid} 缺少检验记录")
            product_gates = [obj for obj in gates if matches_product(obj, pid)]
            if not product_gates:
                add_gap("MISSING_QUALITY_GATE_RELEASE", "ProductSN", pid, f"产品 {pid} 缺少质量放行记录")
            product_as_builts = [obj for obj in current_as_builts if matches_product(obj, pid)]
            if not product_as_builts:
                add_gap("MISSING_AS_BUILT_RELATION", "ProductSN", pid,
                        f"产品 {pid} 缺少实装谱系，无法确认批次全部去向与影响范围")
            product_consumptions = consumption_by_product.get(pid, [])
            if not product_consumptions:
                add_gap("MISSING_CONSUMPTION_RECORD", "ProductSN", pid,
                        f"产品 {pid} 缺少本批次物料消耗记录")

            traceability: dict[str, Any] | None = None
            try:
                history = history_service.product_history(pid)
                traceability = {
                    "productSnId": pid,
                    "provenanceComplete": bool(history.get("provenanceComplete")),
                    "counts": history.get("counts"),
                    "traceabilityUrl": f"/api/v1/traceability/products/{pid}",
                    "facts": history.get("facts", []),
                    "canonicalRelations": history.get("canonicalRelations", []),
                }
                if not history.get("provenanceComplete"):
                    add_gap("MISSING_FACT_PROVENANCE", "ProductSN", pid,
                            f"产品 {pid} 的履历事实存在不完整形成凭据（来源/版本/动作/审计证据）")
            except Exception as exc:  # noqa: BLE001
                add_gap("TRACEABILITY_UNAVAILABLE", "ProductSN", pid,
                        f"产品 {pid} 的 PC-4 制造履历读模型不可用：{exc}")
                traceability = None

            route_ref = (work_order or {}).get("adoptedBopRouteRef") or {}
            route = self.service._current_object("BOPRoute", _ref_id(route_ref)) if _ref_id(route_ref) else None
            operation_refs = []
            if work_order:
                operation_refs = ((work_order.get("routingSource") or {}).get("operationRefs")
                                  or ([work_order.get("adoptedOperationRef")] if work_order.get("adoptedOperationRef") else []))
            operations = []
            for op_ref in operation_refs:
                op = self.service._current_object("OperationDefinition", _ref_id(op_ref)) if _ref_id(op_ref) else None
                if op:
                    operations.append({
                        "id": op.get("id"), "revision": op.get("revision"),
                        "operationCode": op.get("operationCode"), "operationName": op.get("operationName"),
                        "workPointCode": op.get("workPointCode"), "requiredRoleId": op.get("requiredRoleId"),
                        "sourceSystem": op.get("sourceSystem"), "sourceVersion": op.get("sourceVersion"),
                    })

            affected_products.append({
                "productSnId": pid,
                "lifecycleState": product.get("lifecycleState"),
                "flowStage": flow_stage,
                "product": {
                    "id": product.get("id"), "revision": product.get("revision"),
                    "sourceSystem": product.get("sourceSystem"), "sourceRecordId": product.get("sourceRecordId"),
                    "sourceVersion": product.get("sourceVersion"), "formedByAction": product.get("formedByAction"),
                },
                "workOrder": ({
                    "id": work_order.get("id"), "revision": work_order.get("revision"),
                    "workOrderCode": work_order.get("workOrderCode"), "productCode": work_order.get("productCode"),
                    "orderStatus": work_order.get("orderStatus"),
                    "sourceSystem": work_order.get("sourceSystem"), "sourceVersion": work_order.get("sourceVersion"),
                } if work_order else None),
                "process": {
                    "route": ({
                        "id": route.get("id"), "revision": route.get("revision"),
                        "routeCode": route.get("routeCode"), "sourceVersion": route.get("sourceVersion"),
                    } if route else None),
                    "operations": operations,
                },
                "executions": [self._compact_fact(obj) for obj in product_executions],
                "parameters": [self._compact_fact(obj) for obj in product_params],
                "inspections": [self._compact_fact(obj) for obj in product_inspections],
                "qualityGates": [self._compact_fact(obj) for obj in product_gates],
                "asBuiltRelations": [self._compact_fact(obj) for obj in product_as_builts],
                "consumptions": [
                    {
                        "consumptionId": row["consumption_id"], "productSnId": row["product_sn_id"],
                        "workOrderId": row["work_order_id"], "materialLotId": row["material_lot_id"],
                        "workPointCode": row["work_point_code"], "consumedQuantity": float(row["consumed_quantity"]),
                        "unitOfMeasure": row["unit_of_measure"], "sourceSystem": row.get("source_system"),
                        "sourceRecordId": row.get("source_record_id"), "sourceVersion": row.get("source_version"),
                        "externalCallId": row.get("external_call_id"),
                        "actionId": row.get("action_id") or action_id_by_consumption.get(str(row["consumption_id"])),
                        "recordedAt": row.get("recorded_at"), "actor": row.get("actor"),
                    }
                    for row in product_consumptions
                ],
                "traceability": traceability,
            })

        total_quantity = float(lot.get("quantity") or 0.0)
        consumed_quantity = sum(float(row["consumed_quantity"]) for row in consumption_rows)
        remaining_quantity = total_quantity - consumed_quantity
        inventory = lot.get("inventory") if isinstance(lot.get("inventory"), dict) else None
        inventory_balance: dict[str, Any] | None = None
        quantity_balanced = False
        if inventory is None:
            add_gap("MISSING_INVENTORY_BREAKDOWN", "MaterialLot", lot_id,
                    f"批次 {lot_id} 缺少可用/已入库/在途/在场数量分解，无法完成数量平衡核对")
        else:
            try:
                at_site = float(inventory.get("atSite", inventory.get("onSite", 0.0)) or 0.0)
                stocked = float(inventory.get("stocked", 0.0) or 0.0)
                in_transit = float(inventory.get("inTransit", 0.0) or 0.0)
            except (TypeError, ValueError):
                at_site = stocked = in_transit = 0.0
            inv_total = at_site + stocked + in_transit
            inventory_balance = {
                "atSite": at_site, "stocked": stocked, "inTransit": in_transit, "total": inv_total,
            }
            quantity_balanced = abs(remaining_quantity - inv_total) <= 1e-6 and remaining_quantity >= -1e-6
            if not quantity_balanced:
                add_gap(
                    "QUANTITY_IMBALANCE", "MaterialLot", lot_id,
                    f"批次数量不平衡：批次总量 {total_quantity} - 已消耗 {consumed_quantity} = 剩余 {remaining_quantity}，"
                    f"库存分解合计 {inv_total}",
                    {"total": total_quantity, "consumed": consumed_quantity,
                     "remaining": remaining_quantity, "inventoryTotal": inv_total},
                )
        if remaining_quantity < -1e-6:
            add_gap("OVER_CONSUMED", "MaterialLot", lot_id,
                    f"批次 {lot_id} 已消耗数量 {consumed_quantity} 超过批次总量 {total_quantity}")

        gaps.sort(key=lambda item: (item["code"], item["entityKind"], item["entityId"]))
        quantity_balance = {
            "totalQuantity": total_quantity,
            "consumedQuantity": consumed_quantity,
            "remainingQuantity": remaining_quantity,
            "inventory": inventory_balance,
            "balanced": bool(quantity_balanced),
            "affectedProductCount": len(affected_products),
            "productsByFlowStage": flow_counts,
        }
        return {
            "scenarioId": SCENARIO_ID,
            "lotId": lot_id,
            "generatedAt": _now(),
            "direction": "reverse_many_to_many: MaterialLot -> MaterialConsumption/AsBuiltRelation -> ProductSN -> WorkOrder -> OperationExecution/InspectionRecord/QualityGateRelease",
            "authorityNote": "候选版辅助影响分析，不替代 WMS/ERP（批次/库存）、MES（消耗/谱系）、QMS（检验/处置）与 PLM（工序上下文）的权威结论。",
            "traceabilityReuse": "ClosedLoopService.product_history",
            "impactScopeComplete": len(gaps) == 0,
            "gapCount": len(gaps),
            "gaps": gaps,
            "quantityBalance": quantity_balance,
            "affectedProducts": affected_products,
            "affectedProductCount": len(affected_products),
        }

    @staticmethod
    def _compact_fact(obj: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": obj.get("id"), "revision": obj.get("revision"),
            "sourceSystem": obj.get("sourceSystem"), "sourceRecordId": obj.get("sourceRecordId"),
            "sourceVersion": obj.get("sourceVersion"), "occurredAt": obj.get("occurredAt"),
            "receivedAt": obj.get("receivedAt"), "recordedAt": obj.get("recordedAt"),
            "formedByAction": obj.get("formedByAction"),
        }

    def _assess_internal(self, lot_id: str, *, actor: str, trigger: str = "assess_lot") -> dict[str, Any]:
        latest = self._latest_assessment_row(lot_id)
        if latest is None:
            raise LotImpactError("E_LOT_IMPACT_ASSESSMENT_NOT_FOUND", f"批次 {lot_id} 尚无影响评估，请先同步或接收事件", 404)
        status = str(latest["status"])
        if status == "CLOSED":
            raise LotImpactError("E_LOT_IMPACT_CLOSED", f"批次 {lot_id} 的影响评估已关闭，不能重新评估", 409)
        if status == "CONTAINED":
            raise LotImpactError("E_LOT_ASSESSMENT_TRANSITION", f"批次 {lot_id} 的影响评估已处于 CONTAINED，不能回退为 ASSESSED", 409)
        state_row = self._get_lot_state_row(lot_id) or {}
        lot_status = str(state_row.get("status") or "AVAILABLE")
        result = self._compute_scope(lot_id)
        now = _now()
        gaps = result["gaps"]
        complete = bool(result["impactScopeComplete"])
        with self.ledger.conn:
            self.ledger.conn.execute(
                """UPDATE lot_impact_assessments
                   SET status = 'ASSESSED', lot_status = ?, impact_scope_complete = ?,
                       result_json = ?, gaps_json = ?, updated_at = ?, assessed_at = ?
                   WHERE assessment_id = ?""",
                (
                    lot_status, 1 if complete else 0,
                    json.dumps(result, ensure_ascii=False), json.dumps(gaps, ensure_ascii=False),
                    now, now, latest["assessment_id"],
                ),
            )
            write_audit_record(
                self.ledger.conn,
                tx_id=f"tx-lot-assess-{hashlib.sha1(latest['assessment_id'].encode()).hexdigest()[:10]}",
                action="LOT_IMPACT_ASSESSED",
                actor=actor,
                target_kind="LotImpactAssessment",
                target_id=latest["assessment_id"],
                target_revision=str(latest["revision"]),
                before_state={"status": status, "impactScopeComplete": bool(latest.get("impact_scope_complete"))},
                after_state={
                    "status": "ASSESSED", "lotStatus": lot_status, "impactScopeComplete": complete,
                    "gapCount": len(gaps), "affectedProductCount": result["affectedProductCount"],
                    "trigger": trigger,
                },
                recorded_at=now,
            )
        return self._assessment_view_by_id(latest["assessment_id"])

    def assess_lot(self, lot_id: str, *, actor: str = "lot-controller-1",
                   role: str | None = "lot-controller") -> dict[str, Any]:
        self._authorize(role, "AssessLotImpact", actor)
        return self._assess_internal(lot_id, actor=actor, trigger="assess_lot")

    # ------------------------------------------------------------------
    # 批次状态机与评估状态动作（统一经 BusinessActionService）
    # ------------------------------------------------------------------
    def _check_transition(self, lot_id: str, to_status: str) -> tuple[bool, str, str, dict[str, Any] | None]:
        if to_status not in set(self._allowed_lot_statuses()):
            return False, "E_LOT_STATUS_INVALID", f"非法批次状态 {to_status!r}", None
        row = self._get_lot_state_row(lot_id)
        if row is None:
            lot = self.service._current_object("MaterialLot", lot_id)
            if lot is None:
                return False, "E_LOT_NOT_FOUND", f"未找到物料批次 {lot_id}，请先同步批次事实", None
            row = self._seed_lot_state(lot_id, lot, "lot-controller-1")
        current = str(row.get("status") or self._initial_lot_status())
        allowed = self._allowed_transitions().get(current, [])
        if to_status not in allowed:
            return False, "E_LOT_STATUS_TRANSITION", f"物料批次状态不允许从 {current} 变更为 {to_status}", row
        return True, "", "", row

    def _apply_transition(self, lot_id: str, to_status: str, *, actor: str, reason: str,
                          source_event_id: str | None, source_version: str | None,
                          source_system: str = "SIM-QMS", action_label: str = "APPLY_LOT_DISPOSITION") -> tuple[dict[str, Any] | None, ValidationReport]:
        report = ValidationReport()
        ok, code, message, row = self._check_transition(lot_id, to_status)
        if not ok or row is None:
            report.add_error(code, message, path="$.toStatus")
            return None, report
        previous = dict(row)
        next_revision = int(row.get("status_revision") or 1) + 1
        now = _now()
        self.ledger.conn.execute(
            """UPDATE lot_impact_lot_states
               SET status = ?, status_revision = ?, source_system = ?, source_record_id = ?,
                   source_version = ?, last_event_id = ?, reason = ?, updated_by = ?, updated_at = ?
               WHERE lot_id = ?""",
            (
                to_status, next_revision, source_system,
                source_event_id or f"{action_label}:{lot_id}:{next_revision}",
                source_version or str(next_revision), source_event_id, reason, actor, now, lot_id,
            ),
        )
        business = {
            "lotId": lot_id,
            "previousStatus": previous.get("status"),
            "lotStatus": to_status,
            "statusRevision": next_revision,
            "reason": reason,
            "sourceSystem": source_system,
            "sourceEventId": source_event_id,
            "sourceVersion": source_version or str(next_revision),
            "updatedAt": now,
            "updatedBy": actor,
        }
        write_audit_record(
            self.ledger.conn,
            tx_id=f"tx-lot-state-{hashlib.sha1((lot_id + str(next_revision)).encode()).hexdigest()[:10]}",
            action="LOT_STATUS_CHANGED",
            actor=actor,
            target_kind="MaterialLot",
            target_id=lot_id,
            target_revision=str(next_revision),
            before_state={"status": previous.get("status"), "statusRevision": previous.get("status_revision")},
            after_state=business,
            recorded_at=now,
        )
        return business, report

    def _auto_action_key(self, prefix: str, lot_id: str, reason: str, extra: str = "") -> str:
        latest = self._latest_assessment_row(lot_id) or {}
        state = self._get_lot_state_row(lot_id) or {}
        return (
            f"pc6:{prefix}:{lot_id}:r{latest.get('revision', 0)}:{latest.get('status', '')}:"
            f"{state.get('status', '')}:{state.get('status_revision', 0)}:{extra}:{_sha(reason)[:8]}"
        )

    @staticmethod
    def _extract_action_payload(action_result: Any) -> Any:
        payload = action_result.result if isinstance(action_result.result, dict) else {}
        if isinstance(payload, dict) and "business" in payload:
            return payload.get("business")
        return payload

    @staticmethod
    def _raise_for_action_result(action_result: Any, default_code: str = "E_LOT_IMPACT_ACTION_REJECTED",
                                 default_status: int = 409) -> Any:
        if action_result.status == "SUCCEEDED":
            return LotImpactService._extract_action_payload(action_result)
        payload = action_result.result if isinstance(action_result.result, dict) else {}
        report = payload.get("report") if isinstance(payload.get("report"), dict) else {}
        issues = report.get("issues") if isinstance(report.get("issues"), list) else []
        if issues:
            code = str(issues[0].get("code") or default_code)
            message = str(issues[0].get("message") or "批次影响分析动作被拒绝")
        else:
            code = default_code
            message = str(payload.get("error") or "批次影响分析动作执行失败")
        status = 403 if code in ("E_AUTH_ROLE_FORBIDDEN", "E_AUTH_ROLE_UNKNOWN") else default_status
        if code in ("E_LOT_IMPACT_CLOSED", "E_LOT_STATUS_TRANSITION", "E_LOT_IMPACT_INCOMPLETE",
                    "E_LOT_NOT_DISPOSITIONED", "E_LOT_ASSESSMENT_TRANSITION", "E_LOT_STATUS_INVALID"):
            status = 409
        raise LotImpactError(code, message, status)

    def apply_disposition(self, lot_id: str, to_status: str, *, actor: str = "lot-controller-1",
                          role: str | None = "lot-controller", reason: str = "",
                          idempotency_key: str | None = None) -> dict[str, Any]:
        mapped = self._map_lot_status(to_status)
        if not to_status or mapped != str(to_status).strip().upper():
            # 保留非法状态原值，让状态机返回明确 E_LOT_STATUS_INVALID
            mapped = str(to_status or "").strip().upper()
        key = idempotency_key or self._auto_action_key("disposition", lot_id, reason, mapped)

        def operation() -> tuple[dict[str, Any] | None, ValidationReport]:
            return self._apply_transition(
                lot_id, mapped, actor=actor, reason=reason, source_event_id=None,
                source_version=None, source_system="SIM-QMS", action_label="APPLY_LOT_DISPOSITION",
            )

        result = self.service.business_actions.execute(
            "ApplyLotDisposition", actor=actor, idempotency_key=key,
            request={"lotId": lot_id, "toStatus": mapped, "reason": reason},
            operation=operation, role=role,
        )
        return self._raise_for_action_result(result, "E_LOT_STATUS_TRANSITION")

    def contain_lot(self, lot_id: str, *, actor: str = "lot-controller-1",
                    role: str | None = "lot-controller", reason: str = "",
                    idempotency_key: str | None = None) -> dict[str, Any]:
        key = idempotency_key or self._auto_action_key("contain", lot_id, reason)

        def operation() -> tuple[dict[str, Any] | None, ValidationReport]:
            latest = self._latest_assessment_row(lot_id)
            if latest is None:
                return None, _report_error("E_LOT_IMPACT_ASSESSMENT_NOT_FOUND", f"批次 {lot_id} 尚无影响评估")
            status = str(latest["status"])
            if status != "ASSESSED":
                code = "E_LOT_IMPACT_CLOSED" if status == "CLOSED" else "E_LOT_ASSESSMENT_TRANSITION"
                return None, _report_error(code, f"评估当前状态为 {status}，仅 ASSESSED 可执行围堵")
            if not bool(latest.get("impact_scope_complete")):
                return None, _report_error(
                    "E_LOT_IMPACT_INCOMPLETE",
                    f"批次 {lot_id} 影响范围不完整（impactScopeComplete=false），存在缺口时禁止围堵与宣称全覆盖",
                )
            state_row = self._get_lot_state_row(lot_id)
            lot_status = str((state_row or {}).get("status") or "AVAILABLE")
            if lot_status not in ("HOLD", "BLOCKED", "QUARANTINED"):
                return None, _report_error(
                    "E_LOT_NOT_DISPOSITIONED",
                    f"批次 {lot_id} 当前状态为 {lot_status}，需先隔离/阻塞/暂扣（HOLD/BLOCKED/QUARANTINED）后才能围堵受影响产品",
                )
            try:
                result = json.loads(latest.get("result_json") or "{}")
            except Exception:  # noqa: BLE001
                result = {}
            affected_ids = [str(item.get("productSnId")) for item in (result.get("affectedProducts") or [])
                            if isinstance(item, dict) and item.get("productSnId")]
            now = _now()
            placed: list[dict[str, Any]] = []
            for pid in affected_ids:
                product = self.service._current_object("ProductSN", pid)
                if product is None:
                    return None, _report_error("E_LOT_IMPACT_PRODUCT_MISSING", f"受影响产品 {pid} 不存在，无法围堵")
                if product.get("lifecycleState") == "HOLD":
                    placed.append({"productSnId": pid, "revision": product.get("revision"),
                                   "previousState": "HOLD", "newState": "HOLD", "changed": False})
                    continue
                previous_state = product.get("lifecycleState")
                previous_revision = product.get("revision")
                updated = dict(product)
                updated["revision"] = self.ledger._next_revision(str(previous_revision))
                updated["lifecycleState"] = "HOLD"
                updated["formedByAction"] = "CONTAIN_LOT_IMPACT"
                updated["recordedAt"] = now
                updated["receivedAt"] = product.get("receivedAt") or now
                updated["containment"] = {
                    "lotId": lot_id, "assessmentId": latest["assessment_id"],
                    "reason": reason or "批次影响围堵", "containedBy": actor, "containedAt": now,
                }
                rep = self.ledger.upsert_cdm_object_and_outbox(
                    obj=updated, actor=actor, action="CONTAIN_AFFECTED_PRODUCT",
                    relation_registry=self.service.relation_registry, site_config=self.service.site_config,
                )
                if not rep.passed:
                    return None, rep
                placed.append({"productSnId": pid, "revision": updated["revision"],
                               "previousRevision": previous_revision, "previousState": previous_state,
                               "newState": "HOLD", "changed": True})
            updated_result = dict(result)
            updated_result["containment"] = {
                "lotId": lot_id, "assessmentId": latest["assessment_id"],
                "lotStatus": lot_status, "containedProducts": placed,
                "containedBy": actor, "containedAt": now, "reason": reason,
            }
            self.ledger.conn.execute(
                """UPDATE lot_impact_assessments
                   SET status = 'CONTAINED', result_json = ?, updated_at = ?, contained_at = ?
                   WHERE assessment_id = ?""",
                (json.dumps(updated_result, ensure_ascii=False), now, now, latest["assessment_id"]),
            )
            write_audit_record(
                self.ledger.conn,
                tx_id=f"tx-lot-contain-{hashlib.sha1(latest['assessment_id'].encode()).hexdigest()[:10]}",
                action="LOT_IMPACT_CONTAINED",
                actor=actor,
                target_kind="LotImpactAssessment",
                target_id=latest["assessment_id"],
                target_revision=str(latest["revision"]),
                before_state={"status": status, "lotStatus": lot_status},
                after_state={
                    "status": "CONTAINED", "lotStatus": lot_status,
                    "containedProductIds": affected_ids,
                    "reason": reason,
                },
                recorded_at=now,
            )
            return {
                "assessmentId": latest["assessment_id"], "lotId": lot_id,
                "status": "CONTAINED", "lotStatus": lot_status, "containedProducts": placed,
                "containedAt": now,
            }, ValidationReport()

        result = self.service.business_actions.execute(
            "ContainLotImpact", actor=actor, idempotency_key=key,
            request={"lotId": lot_id, "reason": reason}, operation=operation, role=role,
        )
        business = self._raise_for_action_result(result, "E_LOT_IMPACT_CONTAIN_REJECTED")
        # 返回完整评估视图，同时保留围堵摘要
        view = self._assessment_view_by_id(str(business.get("assessmentId")))
        if isinstance(business.get("containedProducts"), list):
            view["containedProducts"] = business["containedProducts"]
        return view

    def close_lot(self, lot_id: str, *, actor: str = "lot-controller-1",
                  role: str | None = "lot-controller", reason: str = "",
                  idempotency_key: str | None = None) -> dict[str, Any]:
        key = idempotency_key or self._auto_action_key("close", lot_id, reason)

        def operation() -> tuple[dict[str, Any] | None, ValidationReport]:
            latest = self._latest_assessment_row(lot_id)
            if latest is None:
                return None, _report_error("E_LOT_IMPACT_ASSESSMENT_NOT_FOUND", f"批次 {lot_id} 尚无影响评估")
            status = str(latest["status"])
            if status != "CONTAINED":
                code = "E_LOT_IMPACT_CLOSED" if status == "CLOSED" else "E_LOT_ASSESSMENT_TRANSITION"
                return None, _report_error(code, f"评估当前状态为 {status}，仅 CONTAINED 可关闭")
            now = _now()
            try:
                result = json.loads(latest.get("result_json") or "{}")
            except Exception:  # noqa: BLE001
                result = {}
            updated_result = dict(result)
            updated_result["closure"] = {
                "lotId": lot_id, "assessmentId": latest["assessment_id"],
                "closedBy": actor, "closedAt": now, "reason": reason,
            }
            self.ledger.conn.execute(
                """UPDATE lot_impact_assessments
                   SET status = 'CLOSED', result_json = ?, updated_at = ?, closed_at = ?
                   WHERE assessment_id = ?""",
                (json.dumps(updated_result, ensure_ascii=False), now, now, latest["assessment_id"]),
            )
            write_audit_record(
                self.ledger.conn,
                tx_id=f"tx-lot-close-{hashlib.sha1(latest['assessment_id'].encode()).hexdigest()[:10]}",
                action="LOT_IMPACT_CLOSED",
                actor=actor,
                target_kind="LotImpactAssessment",
                target_id=latest["assessment_id"],
                target_revision=str(latest["revision"]),
                before_state={"status": status},
                after_state={"status": "CLOSED", "reason": reason, "closedAt": now},
                recorded_at=now,
            )
            return {
                "assessmentId": latest["assessment_id"], "lotId": lot_id, "status": "CLOSED",
                "closedAt": now,
            }, ValidationReport()

        result = self.service.business_actions.execute(
            "CloseLotImpact", actor=actor, idempotency_key=key,
            request={"lotId": lot_id, "reason": reason}, operation=operation, role=role,
        )
        business = self._raise_for_action_result(result, "E_LOT_IMPACT_CLOSE_REJECTED")
        return self._assessment_view_by_id(str(business.get("assessmentId")))

    def list_lots(self, *, limit: int = 50) -> list[dict[str, Any]]:
        """返回每个批次最新版本的评估摘要，用于批次列表与刷新后恢复选择。"""
        rows = self.ledger.conn.execute(
            """SELECT a.* FROM lot_impact_assessments a
               JOIN (SELECT lot_id, MAX(revision) AS max_revision
                     FROM lot_impact_assessments GROUP BY lot_id) latest
                 ON a.lot_id = latest.lot_id AND a.revision = latest.max_revision
               ORDER BY COALESCE(a.updated_at, a.created_at) DESC, a.lot_id ASC
               LIMIT ?""",
            (int(limit),),
        ).fetchall()
        return [self._row_to_assessment(dict(row)) for row in rows]

    def get_lot_impact(self, lot_id: str) -> dict[str, Any]:
        latest = self._latest_assessment_row(lot_id)
        if latest is None:
            raise LotImpactError("E_LOT_IMPACT_NOT_FOUND", f"未找到批次 {lot_id} 的影响评估", 404)
        return self._row_to_assessment(latest)

    # ------------------------------------------------------------------
    # 异步事件驱动：数据集幂等/冲突 -> 批次状态更新或消耗入账 -> 重算评估
    # ------------------------------------------------------------------
    @staticmethod
    def _event_payload(data: dict[str, Any], event_type: str) -> dict[str, Any]:
        key = "materialLotDisposition" if event_type == "MaterialLotDispositionChanged" else "materialConsumption"
        nested = data.get(key)
        if isinstance(nested, dict):
            merged = dict(data)
            merged.update(nested)
            return merged
        return data

    def handle_event(self, envelope: dict[str, Any], *, actor: str = "lot-controller-1",
                     role: str | None = "lot-controller") -> dict[str, Any]:
        self._authorize(role, "IngestLotImpactEvent", actor)
        if not isinstance(envelope, dict):
            raise LotImpactError("E_LOT_IMPACT_EVENT_INVALID", "事件必须是 JSON 对象", 400)
        event_id = str(envelope.get("id") or "").strip()
        if not event_id:
            raise LotImpactError("E_LOT_IMPACT_EVENT_INVALID", "缺少 CloudEvent id", 400)
        data = envelope.get("data") if isinstance(envelope.get("data"), dict) else {}
        event_type = str(data.get("eventType") or envelope.get("type") or "").strip()
        if "." in event_type:
            event_type = event_type.rsplit(".", 1)[-1]
        supported = set((self.config.get("events", {}) or {}).get("supported") or [
            "MaterialLotDispositionChanged", "MaterialConsumptionRecorded",
        ])
        if event_type not in supported:
            raise LotImpactError("E_LOT_IMPACT_EVENT_UNSUPPORTED", f"不支持的批次影响事件类型 {event_type!r}", 400)
        connectors = self._ensure_connectors()
        source_version = str(
            data.get("sourceVersion")
            or envelope.get("idempotencykey")
            or envelope.get("time")
            or "1"
        )
        connector_id = connectors["QMS"] if event_type == "MaterialLotDispositionChanged" else connectors["MES"]
        integration = self.service.integrations
        dataset = integration.ingest_dataset(
            connector_id=connector_id,
            source_record_id=event_id,
            payload=envelope,
            source_version=source_version,
        )
        if dataset.get("duplicate"):
            if dataset.get("payloadConflict"):
                raise LotImpactError(
                    "E_DATASET_VERSION_CONFLICT",
                    f"事件 {event_id} 在相同源版本 {source_version} 下载荷摘要冲突，已隔离且不覆盖既有事实",
                    409,
                    details={"datasetId": dataset.get("datasetId")},
                )
            latest = self._latest_assessment_row(self._event_lot_id(data, event_type))
            return {
                "status": "DUPLICATE_IGNORED", "duplicate": True, "eventId": event_id,
                "eventType": event_type, "assessment": self._row_to_assessment(latest) if latest else None,
            }

        payload = self._event_payload(data, event_type)
        lot_id = self._event_lot_id(data, event_type, payload)
        if not lot_id:
            raise LotImpactError("E_LOT_IMPACT_EVENT_INVALID", "事件缺少 lotId/materialLotId", 400)
        if self.service._current_object("MaterialLot", lot_id) is None:
            # 迟到事件先按受控同步补齐批次/单件事实，再应用事件
            self.sync_lot(lot_id, actor=actor, role=role,
                          idempotency_key=f"pc6-event-sync:{event_id}")
        token = hashlib.sha1(event_id.encode()).hexdigest()[:12]
        if event_type == "MaterialLotDispositionChanged":
            raw_to = payload.get("toStatus") or payload.get("lotStatus") or data.get("toStatus")
            to_status = self._map_lot_status(raw_to, fallback=str(raw_to or "").strip().upper())
            reason = str(payload.get("reason") or data.get("reason") or "事件驱动批次处置")
            # 在集成数据集幂等之后，再以业务动作边界落状态与审计
            with self.ledger.conn:
                business, report = self._apply_transition(
                    lot_id, to_status, actor=actor, reason=reason,
                    source_event_id=event_id, source_version=source_version,
                    source_system="SIM-QMS", action_label="INGEST_LOT_IMPACT_EVENT",
                )
                if not report.passed:
                    code, message = _first_issue(report)
                    raise LotImpactError(code, message, 409)
                assert business is not None
                new_state = str(business["lotStatus"])
                row = self._open_assessment_in_tx(
                    lot_id, source_key=f"event:{event_id}:{source_version}",
                    trigger_event_id=event_id, lot_status=new_state, actor=actor,
                    reason=f"event:{event_type}",
                )
                view = self._assess_internal_in_tx(lot_id, row=row, actor=actor, trigger=f"event:{event_id}")
                write_audit_record(
                    self.ledger.conn,
                    tx_id=f"tx-lot-event-{token}",
                    action="LOT_IMPACT_EVENT_INGESTED",
                    actor=actor,
                    target_kind="LotImpactEvent",
                    target_id=event_id,
                    target_revision=source_version,
                    before_state=None,
                    after_state={
                        "eventType": event_type, "lotId": lot_id, "status": "PROCESSED",
                        "assessmentId": view.get("assessmentId"), "lotStatus": new_state,
                        "sourceVersion": source_version,
                    },
                    recorded_at=_now(),
                )
            return {"status": "PROCESSED", "duplicate": False, "eventId": event_id,
                    "eventType": event_type, "lotId": lot_id, "assessment": view}

        # MaterialConsumptionRecorded：隔离状态下拒绝继续消耗，不写入 material_consumptions
        state_row = self._get_lot_state_row(lot_id)
        lot_status = str((state_row or {}).get("status") or "AVAILABLE")
        if lot_status != "AVAILABLE":
            with self.ledger.conn:
                write_audit_record(
                    self.ledger.conn,
                    tx_id=f"tx-lot-event-{token}",
                    action="LOT_IMPACT_EVENT_REJECTED",
                    actor=actor,
                    target_kind="LotImpactEvent",
                    target_id=event_id,
                    target_revision=source_version,
                    before_state=None,
                    after_state={
                        "eventType": event_type, "lotId": lot_id, "errorCode": "E_LOT_NOT_AVAILABLE",
                        "lotStatus": lot_status,
                    },
                    recorded_at=_now(),
                )
            raise LotImpactError(
                "E_LOT_NOT_AVAILABLE",
                f"物料批次 {lot_id} 当前状态为 {lot_status}，禁止继续消耗或接收消耗记录",
                409,
            )
        product_id = str(payload.get("productSnId") or data.get("productSnId") or _ref_id(payload.get("productSnRef")) or "")
        if not product_id or self.service._current_object("ProductSN", product_id) is None:
            raise LotImpactError("E_NOT_FOUND", f"事件缺少有效受影响产品 {product_id!r}", 404)
        product = self.service._current_object("ProductSN", product_id) or {}
        execution_id = str(product.get("executionId") or f"exec-{product_id}")
        # 找该产品当前执行；历史同步执行可能是 COMPLETED，事件消耗需要 RUNNING 上下文
        execution = None
        for obj in self.service._current_objects("OperationExecution"):
            if str(_ref_id(obj.get("productSnRef"))) == product_id:
                execution = obj
                break
        execution_id = str((execution or {}).get("id") or execution_id)
        original_state = str((execution or {}).get("executionState") or "COMPLETED")
        quantity_raw = payload.get("consumedQuantity") if payload.get("consumedQuantity") is not None else payload.get("quantity")
        try:
            qty = float(quantity_raw)
        except (TypeError, ValueError):
            raise LotImpactError("E_LOT_IMPACT_EVENT_INVALID", "消耗事件缺少有效数量", 400)
        consumption_id = str(payload.get("consumptionId") or payload.get("id") or data.get("sourceRecordId") or f"evt-{event_id}")
        work_point = str(payload.get("workPointCode") or data.get("workPointCode") or self._default_work_point())
        action_actor = str(payload.get("actor") or actor)
        if execution is not None and original_state != "RUNNING":
            self._set_execution_state(execution_id, "RUNNING", actor, "START_EVENT_CONSUMPTION_CONTEXT")
        try:
            action_result = self.service.consume_material(
                product_sn_id=product_id, material_lot_id=lot_id, quantity=qty,
                work_point_code=work_point, actor=action_actor,
                idempotency_key=f"pc6-event:{event_id}:consume", unit_of_measure=payload.get("unitOfMeasure"),
                role="lot-controller", source_version=source_version, external_call_id=dataset.get("datasetId"),
            )
            if action_result.status != "SUCCEEDED":
                payload_err = action_result.result if isinstance(action_result.result, dict) else {}
                report = payload_err.get("report") if isinstance(payload_err.get("report"), dict) else {}
                issues = report.get("issues") if isinstance(report.get("issues"), list) else []
                first = issues[0] if issues else {}
                code = str(first.get("code") or "E_LOT_CONSUMPTION_REJECTED")
                message = str(first.get("message") or "消耗事件入账被拒绝")
                status = 403 if code in ("E_AUTH_ROLE_FORBIDDEN", "E_AUTH_ROLE_UNKNOWN") else 409
                raise LotImpactError(code, message, status)
        finally:
            if execution is not None and original_state != "RUNNING":
                self._set_execution_state(execution_id, original_state, actor, "RESTORE_OPERATION_STATE_AFTER_CONSUMPTION")
        with self.ledger.conn:
            row = self._open_assessment_in_tx(
                lot_id, source_key=f"event:{event_id}:{source_version}",
                trigger_event_id=event_id, lot_status=lot_status, actor=actor,
                reason=f"event:{event_type}",
            )
            view = self._assess_internal_in_tx(lot_id, row=row, actor=actor, trigger=f"event:{event_id}")
            write_audit_record(
                self.ledger.conn,
                tx_id=f"tx-lot-event-{token}",
                action="LOT_IMPACT_EVENT_INGESTED",
                actor=actor,
                target_kind="LotImpactEvent",
                target_id=event_id,
                target_revision=source_version,
                before_state=None,
                after_state={
                    "eventType": event_type, "lotId": lot_id, "status": "PROCESSED",
                    "assessmentId": view.get("assessmentId"), "consumptionId": consumption_id,
                    "productSnId": product_id, "sourceVersion": source_version,
                },
                recorded_at=_now(),
            )
        return {"status": "PROCESSED", "duplicate": False, "eventId": event_id,
                "eventType": event_type, "lotId": lot_id, "assessment": view}

    def _event_lot_id(self, data: dict[str, Any], event_type: str,
                      payload: dict[str, Any] | None = None) -> str:
        payload = payload or self._event_payload(data, event_type)
        for key in ("lotId", "materialLotId"):
            value = payload.get(key) or data.get(key)
            if value:
                return str(value)
        return ""

    # 事务内版本（调用方已持有 self.ledger.conn 事务）
    def _open_assessment_in_tx(self, lot_id: str, *, source_key: str, trigger_event_id: str | None,
                               lot_status: str, actor: str, reason: str) -> dict[str, Any]:
        latest = self._latest_assessment_row(lot_id)
        if latest is not None and latest.get("source_key") == source_key:
            return latest
        revision = int(latest["revision"]) + 1 if latest else 1
        assessment_id = f"lia-{lot_id}-r{revision}"
        now = _now()
        initial_result = {
            "impactScopeComplete": False, "gaps": [], "affectedProducts": [],
            "affectedProductCount": 0, "quantityBalance": None, "generatedAt": None,
            "openReason": reason,
        }
        self.ledger.conn.execute(
            """INSERT INTO lot_impact_assessments
               (assessment_id, lot_id, revision, scenario_id, status, source_key, trigger_event_id,
                lot_status, impact_scope_complete, result_json, gaps_json, created_at, updated_at)
               VALUES (?, ?, ?, ?, 'OPEN', ?, ?, ?, 0, ?, '[]', ?, ?)""",
            (assessment_id, lot_id, revision, SCENARIO_ID, source_key, trigger_event_id,
             lot_status, json.dumps(initial_result, ensure_ascii=False), now, now),
        )
        write_audit_record(
            self.ledger.conn,
            tx_id=f"tx-lot-open-{hashlib.sha1(assessment_id.encode()).hexdigest()[:10]}",
            action="LOT_IMPACT_ASSESSMENT_OPENED",
            actor=actor,
            target_kind="LotImpactAssessment",
            target_id=assessment_id,
            target_revision=str(revision),
            before_state={"previousAssessmentId": latest.get("assessment_id") if latest else None,
                          "previousStatus": latest.get("status") if latest else None},
            after_state={"lotId": lot_id, "status": "OPEN", "sourceKey": source_key,
                         "triggerEventId": trigger_event_id, "lotStatus": lot_status, "reason": reason},
            recorded_at=now,
        )
        row = self.ledger.conn.execute(
            "SELECT * FROM lot_impact_assessments WHERE assessment_id = ?", (assessment_id,)
        ).fetchone()
        return dict(row)

    def _assess_internal_in_tx(self, lot_id: str, *, row: dict[str, Any], actor: str,
                               trigger: str) -> dict[str, Any]:
        status = str(row["status"])
        state_row = self._get_lot_state_row(lot_id) or {}
        lot_status = str(state_row.get("status") or "AVAILABLE")
        result = self._compute_scope(lot_id)
        gaps = result["gaps"]
        complete = bool(result["impactScopeComplete"])
        now = _now()
        self.ledger.conn.execute(
            """UPDATE lot_impact_assessments
               SET status = 'ASSESSED', lot_status = ?, impact_scope_complete = ?,
                   result_json = ?, gaps_json = ?, updated_at = ?, assessed_at = ?
               WHERE assessment_id = ?""",
            (
                lot_status, 1 if complete else 0,
                json.dumps(result, ensure_ascii=False), json.dumps(gaps, ensure_ascii=False),
                now, now, row["assessment_id"],
            ),
        )
        write_audit_record(
            self.ledger.conn,
            tx_id=f"tx-lot-assess-{hashlib.sha1(row['assessment_id'].encode()).hexdigest()[:10]}",
            action="LOT_IMPACT_ASSESSED",
            actor=actor,
            target_kind="LotImpactAssessment",
            target_id=row["assessment_id"],
            target_revision=str(row["revision"]),
            before_state={"status": status, "impactScopeComplete": bool(row.get("impact_scope_complete"))},
            after_state={
                "status": "ASSESSED", "lotStatus": lot_status, "impactScopeComplete": complete,
                "gapCount": len(gaps), "affectedProductCount": result["affectedProductCount"],
                "trigger": trigger,
            },
            recorded_at=now,
        )
        updated = self.ledger.conn.execute(
            "SELECT * FROM lot_impact_assessments WHERE assessment_id = ?", (row["assessment_id"],)
        ).fetchone()
        return self._row_to_assessment(dict(updated))