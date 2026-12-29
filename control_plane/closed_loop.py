"""PC-4：可配置单件制造闭环、故障恢复、异步事件去重与单件履历追溯。

该服务只编排既有 PC-1/PC-3 边界：
- 外部读取与写入统一经 ``IntegrationService``（连接器 → 数据集 → 映射 → 只读候选 → 经校验正式对象/动作）；
- 业务动作统一经 ``BusinessActionService``（角色授权、幂等、事务与审计）；
- 外部写操作只有在权威系统确认后才推进本地正式事实；超时/中断进入待处理或需对账；
- 每次运行、步骤、物料消耗与异步事件保留可追溯凭据。
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from typing import Any, Callable
import uuid

import httpx

from adapters.network_policy import resolve_trust_env
from adapters.simulator_rest import SimulatorRestConnector
from control_plane.credentials import CredentialError
from core.report import ValidationReport
from ledger.audit import write_audit_record
from ledger.store import utc_now_rfc3339


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _canonical(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha(data: Any) -> str:
    return hashlib.sha256(_canonical(data).encode("utf-8")).hexdigest()


class ClosedLoopService:
    """单件制造闭环编排、源修订隔离、异步事件处理与制造履历查询。"""

    STEP_SEQUENCE = [
        "read_work_order",
        "read_bop_route",
        "read_operation_definitions",
        "read_material_lot",
        "attach_process",
        "adopt_work_order",
        "confirm_product",
        "read_product",
        "start_operation",
        "record_parameters",
        "consume_material",
        "request_inspection",
        "release_quality_gate",
        "build_traceability",
    ]

    def __init__(
        self,
        service: Any,
        *,
        simulator_base_url: str | None = None,
        simulator_api_key: str | None = None,
        simulator_client: httpx.Client | None = None,
        credential_vault: Any | None = None,
        credential_ref: str | None = None,
    ) -> None:
        self.service = service
        self.ledger = service.ledger
        cfg = self._config()
        sim_cfg = cfg.get("simulator", {}) if isinstance(cfg, dict) else {}
        self.base_url = simulator_base_url or str(sim_cfg.get("baseUrl") or "http://localhost:8080")
        self.api_key = simulator_api_key or str(sim_cfg.get("apiKey") or "sim-dev-key")
        self._credential_vault = credential_vault
        self.credential_ref = credential_ref
        self._external_client = simulator_client
        self._owns_client = simulator_client is None

    def _resolve_default_connector_credential(self) -> str:
        """若配置了 credentialRef，则在建立连接器前从加密保险库解析 API Key。"""
        if not self.credential_ref:
            return self.api_key
        vault = self._credential_vault or getattr(self.service, "credentials", None)
        if vault is None:
            raise CredentialError("E_CREDENTIAL_MISSING", "未配置连接器凭据保险库")
        secret = vault.resolve_credential(self.credential_ref)
        api_key = secret.get("apiKey") or secret.get("api_key") or secret.get("token")
        if not api_key:
            raise CredentialError("E_CREDENTIAL_MISSING", "连接器凭据缺少 apiKey 字段")
        return str(api_key)

    # ------------------------------------------------------------------
    # 配置与连接器/映射准备
    # ------------------------------------------------------------------
    def _config(self) -> dict[str, Any]:
        scenario = self.service.scenario if isinstance(self.service.scenario, dict) else {}
        cfg = scenario.get("closedLoop")
        if not isinstance(cfg, dict):
            raise ValueError("当前场景未配置 closedLoop，无法执行单件制造闭环")
        return cfg

    def config_summary(self) -> dict[str, Any]:
        cfg = self._config()
        return {
            "scenarioId": self.service.scenario.get("scenarioId"),
            "loopId": cfg.get("loopId"),
            "version": cfg.get("version"),
            "simulator": cfg.get("simulator"),
            "connectors": list((cfg.get("mappings") or {}).keys()),
            "steps": list(self.STEP_SEQUENCE),
            "identifiers": cfg.get("identifiers", {}),
        }

    def _client(self) -> httpx.Client:
        if self._external_client is None:
            self._external_client = httpx.Client(
                base_url=self.base_url,
                timeout=15.0,
                trust_env=resolve_trust_env(self.base_url),
            )
            self._owns_client = True
        return self._external_client

    def close(self) -> None:
        if self._owns_client and self._external_client is not None:
            self._external_client.close()
            self._external_client = None

    def _ensure_connectors(self) -> dict[str, str]:
        cfg = self._config()
        sim_cfg = cfg.get("simulator", {})
        connector_ids = {
            "ERP": str(sim_cfg.get("connectorIds", {}).get("ERP") or "sim-erp"),
            "MES": str(sim_cfg.get("connectorIds", {}).get("MES") or "sim-mes"),
            "PLM": str(sim_cfg.get("connectorIds", {}).get("PLM") or "sim-plm"),
            "QMS": str(sim_cfg.get("connectorIds", {}).get("QMS") or "sim-qms"),
            "WMS": str(sim_cfg.get("connectorIds", {}).get("WMS") or "sim-wms"),
        }
        integration = self.service.integrations
        effective_api_key = self._resolve_default_connector_credential()
        for system_kind, connector_id in connector_ids.items():
            plugin = SimulatorRestConnector(
                base_url=self.base_url,
                api_key=effective_api_key,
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

    def _ensure_mappings(self) -> dict[str, list[dict[str, Any]]]:
        cfg = self._config()
        integration = self.service.integrations
        steward = str(cfg.get("actors", {}).get("steward") or "data-steward")
        confirmed: dict[str, list[dict[str, Any]]] = {}
        for connector_id, definitions in (cfg.get("mappings") or {}).items():
            existing = integration.list_mappings(connector_id=connector_id, mapping_version="v1")
            selected: list[dict[str, Any]] = []
            for definition in definitions:
                transform = definition.get("transform") or {}
                enum_map = definition.get("enumMap") or definition.get("enum_map") or {}
                match = next(
                    (
                        item for item in existing
                        if item["sourcePath"] == definition["sourcePath"]
                        and item["targetKind"] == definition["targetKind"]
                        and item["targetField"] == definition["targetField"]
                        and (item.get("transform") or {}) == transform
                        and (item.get("enumMap") or {}) == enum_map
                    ),
                    None,
                )
                if match is None:
                    saved = integration.save_mapping(
                        connector_id=connector_id,
                        mapping_version="v1",
                        source_path=definition["sourcePath"],
                        target_kind=definition["targetKind"],
                        target_field=definition["targetField"],
                        transform=transform,
                        enum_map=enum_map,
                        actor=steward,
                    )
                    match = saved
                if match["status"] != "CONFIRMED":
                    match = integration.confirm_mapping(match["mappingId"], actor=steward)
                selected.append(match)
            confirmed[connector_id] = selected
        return confirmed

    # ------------------------------------------------------------------
    # 运行与步骤持久化
    # ------------------------------------------------------------------
    def _get_run_by_key(self, key: str) -> dict[str, Any] | None:
        row = self.ledger.conn.execute("SELECT * FROM closed_loop_runs WHERE idempotency_key = ?", (key,)).fetchone()
        return self._row_to_run(dict(row)) if row else None

    def _get_run(self, run_id: str) -> dict[str, Any]:
        row = self.ledger.conn.execute("SELECT * FROM closed_loop_runs WHERE run_id = ?", (run_id,)).fetchone()
        if not row:
            raise KeyError(f"闭环运行不存在: {run_id}")
        return self._row_to_run(dict(row))

    def _row_to_run(self, row: dict[str, Any]) -> dict[str, Any]:
        result = json.loads(row.get("result_json") or "{}")
        steps = [
            self._row_to_step(dict(item))
            for item in self.ledger.conn.execute(
                "SELECT * FROM closed_loop_steps WHERE run_id = ? ORDER BY sequence_no ASC", (row["run_id"],)
            ).fetchall()
        ]
        return {
            "runId": row["run_id"],
            "idempotencyKey": row["idempotency_key"],
            "scenarioId": row["scenario_id"],
            "environment": row["environment"],
            "workOrderId": row.get("work_order_id"),
            "productSnId": row.get("product_sn_id"),
            "status": row["status"],
            "createdAt": row["created_at"],
            "updatedAt": row["updated_at"],
            "steps": steps,
            "result": result,
        }

    def list_runs(self, *, limit: int = 20) -> list[dict[str, Any]]:
        rows = self.ledger.conn.execute(
            "SELECT * FROM closed_loop_runs ORDER BY created_at DESC, rowid DESC LIMIT ?",
            (int(limit),),
        ).fetchall()
        summaries: list[dict[str, Any]] = []
        for row in rows:
            full = self._row_to_run(dict(row))
            steps = full.get("steps") or []
            current_step = next(
                (step.get("stepName") for step in steps if step.get("status") != "COMPLETED"),
                None,
            )
            summaries.append({
                "runId": full["runId"],
                "idempotencyKey": full["idempotencyKey"],
                "scenarioId": full["scenarioId"],
                "environment": full["environment"],
                "workOrderId": full.get("workOrderId"),
                "productSnId": full.get("productSnId"),
                "status": full["status"],
                "createdAt": full["createdAt"],
                "updatedAt": full["updatedAt"],
                "stepCount": len(steps),
                "completedStepCount": sum(1 for step in steps if step.get("status") == "COMPLETED"),
                "failedStepCount": sum(1 for step in steps if step.get("status") == "FAILED"),
                "currentStep": current_step,
            })
        return summaries

    def _row_to_step(self, row: dict[str, Any]) -> dict[str, Any]:
        return {
            "stepId": row["step_id"],
            "runId": row["run_id"],
            "stepName": row["step_name"],
            "sequenceNo": int(row["sequence_no"]),
            "idempotencyKey": row["idempotency_key"],
            "status": row["status"],
            "externalCallId": row.get("external_call_id"),
            "actionId": row.get("action_id"),
            "result": json.loads(row.get("result_json") or "{}"),
            "errorCode": row.get("error_code"),
            "errorCategory": row.get("error_category"),
            "createdAt": row["created_at"],
            "updatedAt": row["updated_at"],
        }

    def _save_run(self, run_id: str, *, status: str, work_order_id: str | None,
                  product_sn_id: str | None, result: dict[str, Any]) -> None:
        now = _now()
        with self.ledger.conn:
            self.ledger.conn.execute(
                """UPDATE closed_loop_runs
                   SET status = ?, work_order_id = ?, product_sn_id = ?, result_json = ?, updated_at = ?
                   WHERE run_id = ?""",
                (status, work_order_id, product_sn_id, _canonical(result), now, run_id),
            )

    def _save_step(self, run_id: str, sequence_no: int, step_name: str, key: str, status: str,
                   *, external_call_id: str | None = None, action_id: str | None = None,
                   result: dict[str, Any] | None = None, error_code: str | None = None,
                   error_category: str | None = None) -> dict[str, Any]:
        now = _now()
        step_id = f"cls-{hashlib.sha256(key.encode('utf-8')).hexdigest()[:12]}"
        existing = self.ledger.conn.execute(
            "SELECT step_id FROM closed_loop_steps WHERE run_id = ? AND step_name = ?", (run_id, step_name)
        ).fetchone()
        result_json = _canonical(result or {})
        with self.ledger.conn:
            if existing:
                self.ledger.conn.execute(
                    """UPDATE closed_loop_steps
                       SET status = ?, external_call_id = ?, action_id = ?, result_json = ?,
                           error_code = ?, error_category = ?, updated_at = ?
                       WHERE run_id = ? AND step_name = ?""",
                    (status, external_call_id, action_id, result_json, error_code, error_category, now, run_id, step_name),
                )
            else:
                self.ledger.conn.execute(
                    """INSERT INTO closed_loop_steps (
                           step_id, run_id, step_name, sequence_no, idempotency_key, status,
                           external_call_id, action_id, result_json, error_code, error_category,
                           created_at, updated_at
                       ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (step_id, run_id, step_name, sequence_no, key, status,
                     external_call_id, action_id, result_json, error_code, error_category, now, now),
                )
        row = self.ledger.conn.execute(
            "SELECT * FROM closed_loop_steps WHERE run_id = ? AND step_name = ?", (run_id, step_name)
        ).fetchone()
        return self._row_to_step(dict(row))

    def _existing_step(self, run_id: str, step_name: str) -> dict[str, Any] | None:
        row = self.ledger.conn.execute(
            "SELECT * FROM closed_loop_steps WHERE run_id = ? AND step_name = ?", (run_id, step_name)
        ).fetchone()
        return self._row_to_step(dict(row)) if row else None

    # ------------------------------------------------------------------
    # 外部调用与本地动作辅助
    # ------------------------------------------------------------------
    @staticmethod
    def _call_result_from_dict(data: dict[str, Any]) -> dict[str, Any]:
        return {
            "status": data.get("status") or "FAILED",
            "callId": data.get("callId"),
            "response": data.get("response"),
            "errorCode": data.get("errorCode"),
            "errorCategory": data.get("errorCategory"),
            "retryable": bool(data.get("retryable")),
            "errorMessage": data.get("errorMessage"),
            "retryHistory": data.get("retryHistory") or [],
            "reconciliationStatus": data.get("reconciliationStatus"),
            "attempts": data.get("attempts"),
            "replayed": bool(data.get("replayed")),
        }

    @staticmethod
    def _read_payload(call_outcome: dict[str, Any]) -> dict[str, Any]:
        response = call_outcome.get("response")
        return response if isinstance(response, dict) else {}

    @staticmethod
    def _write_payload(call_outcome: dict[str, Any]) -> dict[str, Any]:
        response = call_outcome.get("response")
        if isinstance(response, dict) and isinstance(response.get("data"), dict):
            return response["data"]
        return response if isinstance(response, dict) else {}

    def _external_call(self, connector_id: str, operation: str, payload: dict[str, Any], *,
                       actor: str, key: str, resume: bool = False) -> dict[str, Any]:
        integration = self.service.integrations
        try:
            existing = integration.get_call(idempotency_key=key)
        except KeyError:
            existing = None
        if existing is not None:
            status = existing.get("status")
            if status == "SUCCEEDED":
                return self._call_result_from_dict(existing)
            if resume and status in ("PENDING", "NEEDS_RECONCILIATION", "FAILED"):
                updated = integration.resume_call(existing["callId"], actor=actor, note="closed-loop resume")
                return self._call_result_from_dict(updated)
            return self._call_result_from_dict(existing)
        result = integration.invoke(
            connector_id,
            operation,
            payload,
            actor=actor,
            idempotency_key=key,
        )
        return {
            "status": result.status,
            "callId": result.call_id,
            "response": result.response,
            "errorCode": result.error_code,
            "errorCategory": result.error_category,
            "retryable": result.retryable,
            "errorMessage": result.error_message,
            "retryHistory": result.retry_history,
            "reconciliationStatus": result.reconciliation_status,
            "attempts": result.attempts,
            "replayed": result.replayed,
        }

    def _service_action(self, fn: Callable[[], Any]) -> dict[str, Any]:
        """调用已自带业务动作边界的 ControlPlaneService 方法并统一结果结构。"""
        try:
            result = fn()
        except Exception as exc:  # noqa: BLE001
            return {"status": "FAILED", "actionId": None, "business": None, "error": str(exc),
                    "errorCode": "E_ACTION_FAILED", "replayed": False}
        payload = result.result if isinstance(result.result, dict) else {}
        report = payload.get("report") if isinstance(payload, dict) else None
        business = payload.get("business") if isinstance(payload, dict) else None
        if result.status != "SUCCEEDED":
            code = "E_ACTION_FAILED"
            if isinstance(report, dict) and report.get("issues"):
                code = report["issues"][0].get("code") or code
            return {"status": result.status, "actionId": result.action_id, "business": business,
                    "error": result.result, "errorCode": code, "replayed": result.replayed}
        return {"status": "SUCCEEDED", "actionId": result.action_id, "business": business,
                "error": None, "errorCode": None, "replayed": result.replayed}

    def _local_action(self, action: str, *, actor: str, role: str | None, key: str,
                      request: dict[str, Any], operation: Callable[[], Any]) -> dict[str, Any]:
        try:
            result = self.service.business_actions.execute(
                action, actor=actor, idempotency_key=key, request=request, operation=operation, role=role
            )
        except Exception as exc:  # noqa: BLE001
            return {"status": "FAILED", "actionId": None, "business": None, "error": str(exc),
                    "errorCode": "E_ACTION_FAILED"}
        payload = result.result if isinstance(result.result, dict) else {}
        report = payload.get("report") if isinstance(payload, dict) else None
        business = payload.get("business") if isinstance(payload, dict) else None
        if result.status != "SUCCEEDED":
            code = "E_ACTION_FAILED"
            if isinstance(report, dict) and report.get("issues"):
                code = report["issues"][0].get("code") or code
            return {"status": result.status, "actionId": result.action_id, "business": business,
                    "error": result.result, "errorCode": code, "replayed": result.replayed}
        return {"status": "SUCCEEDED", "actionId": result.action_id, "business": business,
                "error": None, "errorCode": None, "replayed": result.replayed}

    # ------------------------------------------------------------------
    # 主流程
    # ------------------------------------------------------------------
    def run(self, *, idempotency_key: str | None = None, work_order_id: str | None = None,
            product_sn_id: str | None = None) -> dict[str, Any]:
        cfg = self._config()
        ident = cfg.get("identifiers", {})
        wo_id = work_order_id or str(ident.get("workOrderId"))
        product_id = product_sn_id or str(ident.get("productSnId"))
        key = (idempotency_key or f"closed-loop:{cfg.get('loopId')}:{wo_id}:{product_id}").strip()
        existing = self._get_run_by_key(key)
        if existing is not None:
            existing["replayed"] = True
            return existing
        run_id = f"clr-{hashlib.sha256(key.encode('utf-8')).hexdigest()[:14]}"
        request = {"scenarioId": self.service.scenario.get("scenarioId"), "loopId": cfg.get("loopId"),
                   "workOrderId": wo_id, "productSnId": product_id}
        now = _now()
        with self.ledger.conn:
            self.ledger.conn.execute(
                """INSERT INTO closed_loop_runs (
                       run_id, idempotency_key, request_sha256, scenario_id, environment,
                       work_order_id, product_sn_id, status, result_json, created_at, updated_at
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, 'RUNNING', '{}', ?, ?)""",
                (run_id, key, _sha(request), str(self.service.scenario.get("scenarioId") or "pilot-tightening-helium"),
                 self.service.current_env, wo_id, product_id, now, now),
            )
        return self._execute(run_id, key, wo_id=wo_id, product_id=product_id, resume=False)

    def resume(self, run_id: str, *, actor: str = "workbench-operator") -> dict[str, Any]:
        run = self._get_run(run_id)
        return self._execute(
            run_id, run["idempotencyKey"],
            wo_id=run["workOrderId"] or str(self._config().get("identifiers", {}).get("workOrderId")),
            product_id=run["productSnId"] or str(self._config().get("identifiers", {}).get("productSnId")),
            resume=True,
        )

    def _skip_or_reuse(self, run_id: str, step_name: str) -> dict[str, Any] | None:
        step = self._existing_step(run_id, step_name)
        if step and step["status"] == "SUCCEEDED":
            return step
        return None

    def _fail_step(self, run_id: str, seq: int, name: str, key: str, outcome: dict[str, Any]) -> dict[str, Any]:
        return self._save_step(
            run_id, seq, name, key, outcome.get("status") or "FAILED",
            external_call_id=outcome.get("callId") or outcome.get("externalCallId"),
            action_id=outcome.get("actionId"),
            result=outcome,
            error_code=outcome.get("errorCode"),
            error_category=outcome.get("errorCategory"),
        )

    def _execute(self, run_id: str, run_key: str, *, wo_id: str, product_id: str, resume: bool) -> dict[str, Any]:
        cfg = self._config()
        ident = cfg.get("identifiers", {})
        actors = cfg.get("actors", {})
        operator_actor = str(actors.get("operator", {}).get("actor") or "workbench-operator")
        operator_role = str(actors.get("operator", {}).get("role") or "operator")
        qa_actor = str(actors.get("quality", {}).get("actor") or "qa-engineer")
        qa_role = str(actors.get("quality", {}).get("role") or "quality-engineer")
        eq_actor = str(actors.get("equipment", {}).get("actor") or "equipment-sim")
        eq_role = str(actors.get("equipment", {}).get("role") or "equipment-engineer")
        steward = str(actors.get("steward") or "data-steward")
        route_id = str(ident.get("routeId") or "bop-sim-thruster-01")
        op_ids = [str(x) for x in (ident.get("operationDefIds") or ["op-torque-seal-10", "op-helium-leak-20"])]
        primary_op = str(ident.get("primaryOperationDefId") or op_ids[0])
        lot_id = str(ident.get("materialLotId") or "lot-sim-bolt-001")
        execution_code = str(ident.get("executionCode") or "exec-sim-2026-001")
        inspection_id = str(ident.get("inspectionId") or "insp-sim-2026-001")
        gate_code = str(ident.get("gateCode") or "GATE-SIM-LOOP-001")
        inspector_id = str(ident.get("inspectorId") or "qa-sim-001")
        publisher_id = str(ident.get("publisherId") or "qms_publisher")
        quantity = float(ident.get("materialQuantity") or 2)
        uom = str(ident.get("unitOfMeasure") or "EA")

        integration = self.service.integrations
        result_state: dict[str, Any] = {
            "runId": run_id,
            "loopId": cfg.get("loopId"),
            "scenarioId": self.service.scenario.get("scenarioId"),
            "workOrderId": wo_id,
            "productSnId": product_id,
            "steps": [],
        }
        current_status = "COMPLETED"
        failed_step = None
        seq = 0

        def step_key(name: str) -> str:
            return f"{run_key}:{name}"

        def record_step(name: str, status: str, **kwargs: Any) -> dict[str, Any]:
            nonlocal seq
            seq += 1
            step = self._save_step(run_id, seq, name, step_key(name), status, **kwargs)
            result_state["steps"].append({
                "step": name, "status": status, "externalCallId": step.get("externalCallId"),
                "actionId": step.get("actionId"), "errorCode": step.get("errorCode"),
                "errorCategory": step.get("errorCategory"),
            })
            return step

        def halt(name: str, outcome: dict[str, Any]) -> None:
            nonlocal current_status, failed_step, seq
            current_status = outcome.get("status") or "FAILED"
            step = self._fail_step(run_id, seq + 1, name, step_key(name), outcome)
            seq += 1
            result_state["steps"].append({
                "step": name, "status": step["status"], "externalCallId": step.get("externalCallId"),
                "actionId": step.get("actionId"), "errorCode": step.get("errorCode"),
                "errorCategory": step.get("errorCategory"),
                "error": outcome.get("errorMessage") or outcome.get("error"),
            })
            failed_step = name

        try:
            connectors = self._ensure_connectors()
            mappings_summary = self._ensure_mappings()
            result_state["mappingCounts"] = {cid: len(items) for cid, items in mappings_summary.items()}
        except Exception as exc:  # noqa: BLE001
            error_code = exc.code if isinstance(exc, CredentialError) else "E_LOOP_SETUP"
            halt("setup", {"status": "FAILED", "errorCode": error_code, "errorMessage": str(exc)})
            self._save_run(run_id, status=current_status, work_order_id=wo_id, product_sn_id=product_id, result=result_state)
            return self._get_run(run_id)

        # 1. 工单读取 → 数据集 → 映射 → 只读候选 → 经校验正式工单
        step = self._skip_or_reuse(run_id, "read_work_order")
        if step is not None:
            seq += 1
        else:
            calls = self._external_call(
                connectors["ERP"], "read-work-orders", {"page": 1, "page_size": 20},
                actor=operator_actor, key=step_key("read_work_order"), resume=resume,
            )
            if calls["status"] != "SUCCEEDED":
                halt("read_work_order", calls)
            else:
                items = (calls.get("response") or {}).get("items") or []
                work_order = next((item for item in items if item.get("workOrderId") == wo_id), None)
                if work_order is None:
                    halt("read_work_order", {"status": "REJECTED", "callId": calls.get("callId"),
                                             "errorCode": "E_WORK_ORDER_NOT_FOUND", "errorMessage": f"模拟器未返回工单 {wo_id}"})
                else:
                    try:
                        payload = {**work_order, "sourceVersion": str(work_order.get("sourceVersion") or "1")}
                        dataset = integration.ingest_dataset(
                            connector_id=connectors["ERP"], source_record_id=wo_id, payload=payload,
                            source_version=payload["sourceVersion"],
                        )
                        executed = integration.execute_mapping(
                            connectors["ERP"], mapping_version="v1", actor=steward, dataset_ids=[dataset["datasetId"]]
                        )
                        candidate = next(
                            (c for c in executed["candidates"]
                             if c["targetKind"] == "WorkOrder" and c["targetId"] == wo_id), None
                        )
                        if candidate is None:
                            raise RuntimeError(f"未生成工单候选: {executed.get('quarantined')}")
                        promoted = integration.promote_candidate(candidate["candidateId"], actor=steward)
                        promoted_object = promoted.get("object") or {}
                        record_step("read_work_order", "SUCCEEDED", external_call_id=calls.get("callId"),
                                    result={"datasetId": dataset["datasetId"], "candidateId": candidate["candidateId"],
                                            "officialRevision": promoted_object.get("revision") or promoted.get("officialRevision"),
                                            "assemblyOutcome": promoted.get("outcome"),
                                            "sourceVersion": payload["sourceVersion"],
                                            "quarantinedCount": len(executed["quarantined"]),
                                            "readSource": "ERP", "mappingConfirmed": True})
                    except Exception as exc:  # noqa: BLE001
                        halt("read_work_order", {"status": "FAILED", "callId": calls.get("callId"),
                                                 "errorCode": "E_WORK_ORDER_INGEST", "errorMessage": str(exc)})

        # 2. 工艺路线读取与映射确认
        if failed_step is None:
            step = self._skip_or_reuse(run_id, "read_bop_route")
            if step is not None:
                seq += 1
            else:
                calls = self._external_call(
                    connectors["PLM"], "read-bop-route", {"routeId": route_id},
                    actor=operator_actor, key=step_key("read_bop_route"), resume=resume,
                )
                if calls["status"] != "SUCCEEDED":
                    halt("read_bop_route", calls)
                else:
                    try:
                        route = self._read_payload(calls)
                        payload = {**route, "sourceVersion": str(route.get("sourceVersion") or "1")}
                        dataset = integration.ingest_dataset(
                            connector_id=connectors["PLM"], source_record_id=route_id, payload=payload,
                            source_version=payload["sourceVersion"],
                        )
                        executed = integration.execute_mapping(
                            connectors["PLM"], mapping_version="v1", actor=steward, dataset_ids=[dataset["datasetId"]]
                        )
                        candidate = next(
                            (c for c in executed["candidates"]
                             if c["targetKind"] == "BOPRoute" and c["datasetId"] == dataset["datasetId"]), None
                        )
                        if candidate is None:
                            raise RuntimeError(f"未生成工艺路线候选: {executed.get('quarantined')}")
                        promoted = integration.promote_candidate(candidate["candidateId"], actor=steward)
                        record_step("read_bop_route", "SUCCEEDED", external_call_id=calls.get("callId"),
                                    result={"datasetId": dataset["datasetId"], "candidateId": candidate["candidateId"],
                                            "officialRevision": promoted["object"]["revision"],
                                            "sourceVersion": payload["sourceVersion"],
                                            "quarantinedCount": len(executed["quarantined"]),
                                            "readSource": "PLM", "mappingConfirmed": True})
                    except Exception as exc:  # noqa: BLE001
                        halt("read_bop_route", {"status": "FAILED", "callId": calls.get("callId"),
                                                "errorCode": "E_BOP_ROUTE_INGEST", "errorMessage": str(exc)})

        # 3. 工序定义读取与映射确认
        if failed_step is None:
            step = self._skip_or_reuse(run_id, "read_operation_definitions")
            if step is not None:
                seq += 1
            else:
                call_ids: list[str] = []
                dataset_ids: list[str] = []
                try:
                    for op_id in op_ids:
                        calls = self._external_call(
                            connectors["PLM"], "read-operation-definition", {"operationDefId": op_id},
                            actor=operator_actor, key=f"{step_key('read_operation_definitions')}:{op_id}", resume=resume,
                        )
                        if calls["status"] != "SUCCEEDED":
                            raise RuntimeError(f"读取工序定义 {op_id} 失败: {calls.get('errorMessage')}")
                        call_ids.append(str(calls.get("callId") or ""))
                        op_payload = self._read_payload(calls)
                        payload = {**op_payload, "sourceVersion": str(op_payload.get("sourceVersion") or "1")}
                        dataset = integration.ingest_dataset(
                            connector_id=connectors["PLM"], source_record_id=op_id, payload=payload,
                            source_version=payload["sourceVersion"],
                        )
                        dataset_ids.append(dataset["datasetId"])
                    executed = integration.execute_mapping(
                        connectors["PLM"], mapping_version="v1", actor=steward, dataset_ids=dataset_ids
                    )
                    op_candidates = [
                        c for c in executed["candidates"]
                        if c["targetKind"] == "OperationDefinition" and c["datasetId"] in set(dataset_ids)
                    ]
                    if len(op_candidates) < len(op_ids):
                        raise RuntimeError(f"未生成完整工序定义候选: {executed.get('quarantined')}")
                    promoted_ops = []
                    for candidate in op_candidates:
                        promoted = integration.promote_candidate(candidate["candidateId"], actor=steward)
                        promoted_ops.append({"id": promoted["object"]["id"], "revision": promoted["object"]["revision"]})
                    record_step("read_operation_definitions", "SUCCEEDED",
                                external_call_id=call_ids[0] if call_ids else None,
                                result={"externalCallIds": call_ids, "datasetIds": dataset_ids,
                                        "candidateIds": [c["candidateId"] for c in op_candidates],
                                        "operations": promoted_ops,
                                        "quarantinedCount": len(executed["quarantined"]),
                                        "readSource": "PLM", "mappingConfirmed": True})
                except Exception as exc:  # noqa: BLE001
                    halt("read_operation_definitions", {"status": "FAILED", "callId": call_ids[0] if call_ids else None,
                                                        "errorCode": "E_OPERATION_INGEST", "errorMessage": str(exc)})

        # 4. 物料批次读取与映射确认
        if failed_step is None:
            step = self._skip_or_reuse(run_id, "read_material_lot")
            if step is not None:
                seq += 1
            else:
                calls = self._external_call(
                    connectors["WMS"], "read-material-lot", {"materialLotId": lot_id},
                    actor=operator_actor, key=step_key("read_material_lot"), resume=resume,
                )
                if calls["status"] != "SUCCEEDED":
                    halt("read_material_lot", calls)
                else:
                    try:
                        lot = self._read_payload(calls)
                        payload = {**lot, "sourceVersion": str(lot.get("sourceVersion") or "1")}
                        dataset = integration.ingest_dataset(
                            connector_id=connectors["WMS"], source_record_id=lot_id, payload=payload,
                            source_version=payload["sourceVersion"],
                        )
                        executed = integration.execute_mapping(
                            connectors["WMS"], mapping_version="v1", actor=steward, dataset_ids=[dataset["datasetId"]]
                        )
                        candidate = next(
                            (c for c in executed["candidates"]
                             if c["targetKind"] == "MaterialLot" and c["datasetId"] == dataset["datasetId"]), None
                        )
                        if candidate is None:
                            raise RuntimeError(f"未生成物料批次候选: {executed.get('quarantined')}")
                        promoted = integration.promote_candidate(candidate["candidateId"], actor=steward)
                        record_step("read_material_lot", "SUCCEEDED", external_call_id=calls.get("callId"),
                                    result={"datasetId": dataset["datasetId"], "candidateId": candidate["candidateId"],
                                            "officialRevision": promoted["object"]["revision"],
                                            "sourceVersion": payload["sourceVersion"],
                                            "quarantinedCount": len(executed["quarantined"]),
                                            "readSource": "WMS", "mappingConfirmed": True})
                    except Exception as exc:  # noqa: BLE001
                        halt("read_material_lot", {"status": "FAILED", "callId": calls.get("callId"),
                                                   "errorCode": "E_MATERIAL_LOT_INGEST", "errorMessage": str(exc)})

        # 5. 将 PLM 工艺路线/工序与冻结公差标准采用到工单（受控本地动作）
        if failed_step is None:
            step = self._skip_or_reuse(run_id, "attach_process")
            if step is not None:
                seq += 1
            else:
                try:
                    attached = self._attach_process_to_work_order(
                        wo_id, route_id, primary_op, op_ids, cfg.get("toleranceSpecs") or [], actor=steward
                    )
                    record_step("attach_process", "SUCCEEDED",
                                action_id=attached.get("actionId"),
                                result={"officialRevision": attached["object"]["revision"],
                                        "workOrderId": wo_id, "routeId": route_id,
                                        "primaryOperationDefId": primary_op, "formedAction": "ATTACH_WORK_ORDER_PROCESS"})
                except Exception as exc:  # noqa: BLE001
                    halt("attach_process", {"status": "FAILED", "errorCode": "E_ATTACH_PROCESS",
                                            "errorMessage": str(exc)})

        # 6. 工单接收：外部 MES 确认后才落本地正式动作
        if failed_step is None:
            step = self._skip_or_reuse(run_id, "adopt_work_order")
            if step is not None:
                seq += 1
            else:
                calls = self._external_call(
                    connectors["MES"], "adopt-work-order", {"workOrderId": wo_id, "actor": operator_actor},
                    actor=operator_actor, key=step_key("adopt_work_order"), resume=resume,
                )
                if calls["status"] != "SUCCEEDED":
                    halt("adopt_work_order", calls)
                else:
                    response_data = (calls.get("response") or {}).get("data") or {}
                    version = str(response_data.get("sourceVersion") or "2")
                    local = self._service_action(
                        lambda: self.service.adopt_work_order(
                            wo_id, actor=operator_actor, idempotency_key=step_key("adopt_work_order"),
                            role=operator_role, source_version=version, external_call_id=calls.get("callId"),
                        )
                    )
                    if local["status"] != "SUCCEEDED":
                        halt("adopt_work_order", {**calls, **local, "errorCategory": "LOCAL_ACTION"})
                    else:
                        record_step("adopt_work_order", "SUCCEEDED",
                                    external_call_id=calls.get("callId"), action_id=local.get("actionId"),
                                    result={"externalStatus": "SUCCEEDED", "business": local.get("business"),
                                            "sourceVersion": version, "confirmedByAuthority": True})

        # 7. 产品确认：外部 MES 确认后才落本地正式产品
        if failed_step is None:
            step = self._skip_or_reuse(run_id, "confirm_product")
            if step is not None:
                seq += 1
            else:
                calls = self._external_call(
                    connectors["MES"], "confirm-product",
                    {"productSnId": product_id, "workOrderId": wo_id, "actor": operator_actor},
                    actor=operator_actor, key=step_key("confirm_product"), resume=resume,
                )
                if calls["status"] != "SUCCEEDED":
                    halt("confirm_product", calls)
                else:
                    response_data = (calls.get("response") or {}).get("data") or {}
                    version = str(response_data.get("sourceVersion") or "1")
                    local = self._service_action(
                        lambda: self.service.confirm_product(
                            product_id, actor=operator_actor, idempotency_key=step_key("confirm_product"),
                            work_order_id=wo_id, role=operator_role, source_version=version,
                            external_call_id=calls.get("callId"),
                        )
                    )
                    if local["status"] != "SUCCEEDED":
                        halt("confirm_product", {**calls, **local, "errorCategory": "LOCAL_ACTION"})
                    else:
                        record_step("confirm_product", "SUCCEEDED",
                                    external_call_id=calls.get("callId"), action_id=local.get("actionId"),
                                    result={"externalStatus": "SUCCEEDED", "business": local.get("business"),
                                            "sourceVersion": version, "confirmedByAuthority": True})

        # 8. 产品读取回验（映射候选读取，不绕过本地正式产品）
        if failed_step is None:
            step = self._skip_or_reuse(run_id, "read_product")
            if step is not None:
                seq += 1
            else:
                calls = self._external_call(
                    connectors["MES"], "read-product", {"productSnId": product_id},
                    actor=operator_actor, key=step_key("read_product"), resume=resume,
                )
                if calls["status"] != "SUCCEEDED":
                    halt("read_product", calls)
                else:
                    product_data = self._read_payload(calls)
                    if product_data.get("productSnId") != product_id:
                        halt("read_product", {"status": "REJECTED", "callId": calls.get("callId"),
                                              "errorCode": "E_PRODUCT_READ_MISMATCH",
                                              "errorMessage": "产品读取结果与确认产品不一致"})
                    else:
                        record_step("read_product", "SUCCEEDED", external_call_id=calls.get("callId"),
                                    result={"productSnId": product_id,
                                            "simulatorState": product_data.get("lifecycleState"),
                                            "sourceVersion": str(product_data.get("sourceVersion") or "1"),
                                            "readSource": "MES"})

        # 9. 工序开始
        if failed_step is None:
            step = self._skip_or_reuse(run_id, "start_operation")
            if step is not None:
                seq += 1
            else:
                calls = self._external_call(
                    connectors["MES"], "start-operation",
                    {"executionCode": execution_code, "productSnId": product_id, "roleId": "role-tightening-03",
                     "operationDefId": primary_op, "actor": operator_actor},
                    actor=operator_actor, key=step_key("start_operation"), resume=resume,
                )
                if calls["status"] != "SUCCEEDED":
                    halt("start_operation", calls)
                else:
                    response_data = (calls.get("response") or {}).get("data") or {}
                    version = str(response_data.get("sourceVersion") or "1")
                    local = self._service_action(
                        lambda: self.service.start_operation(
                            execution_code, product_sn_id=product_id, actor=operator_actor,
                            idempotency_key=step_key("start_operation"), role_id="role-tightening-03",
                            operation_def_id=primary_op, role=operator_role,
                            source_version=version, external_call_id=calls.get("callId"),
                        )
                    )
                    if local["status"] != "SUCCEEDED":
                        halt("start_operation", {**calls, **local, "errorCategory": "LOCAL_ACTION"})
                    else:
                        record_step("start_operation", "SUCCEEDED",
                                    external_call_id=calls.get("callId"), action_id=local.get("actionId"),
                                    result={"externalStatus": "SUCCEEDED", "business": local.get("business"),
                                            "sourceVersion": version, "confirmedByAuthority": True})

        # 10. 过程参数证据（多测点，记录到产品/工序上下文）
        if failed_step is None:
            step = self._skip_or_reuse(run_id, "record_parameters")
            if step is not None:
                seq += 1
            else:
                try:
                    recorded = []
                    for sample in cfg.get("parameterSamples") or []:
                        point_id = str(sample["pointId"])
                        pkey = f"{step_key('record_parameters')}:{point_id}"
                        action_result = self.service.record_process_parameter(
                            product_sn_id=product_id, execution_code=execution_code, point_id=point_id,
                            value=float(sample["value"]), unit=str(sample.get("unit") or ""),
                            work_point_code=str(sample.get("workPointCode") or "WP-FLANGE-BOLT-01"),
                            actor=eq_actor, idempotency_key=pkey, role=eq_role,
                        )
                        payload = action_result.result if isinstance(action_result.result, dict) else {}
                        if action_result.status != "SUCCEEDED":
                            error_code = "E_PARAMETER_RECORD"
                            report = payload.get("report") if isinstance(payload, dict) else None
                            if isinstance(report, dict) and report.get("issues"):
                                error_code = report["issues"][0].get("code") or error_code
                            raise RuntimeError(f"记录参数 {point_id} 失败: {error_code}")
                        business = payload.get("business") if isinstance(payload, dict) else {}
                        recorded.append({"pointId": point_id,
                                         "recordId": (business or {}).get("recordId") or (business or {}).get("id"),
                                         "actionId": action_result.action_id})
                    record_step("record_parameters", "SUCCEEDED",
                                action_id=recorded[0]["actionId"] if recorded else None,
                                result={"parameters": recorded, "count": len(recorded)})
                except Exception as exc:  # noqa: BLE001
                    halt("record_parameters", {"status": "FAILED", "errorCode": "E_PARAMETER_RECORD",
                                               "errorMessage": str(exc)})

        # 11. 物料消耗
        if failed_step is None:
            step = self._skip_or_reuse(run_id, "consume_material")
            if step is not None:
                seq += 1
            else:
                calls = self._external_call(
                    connectors["MES"], "write-consume-material",
                    {"productSnId": product_id, "materialLotId": lot_id, "quantity": quantity,
                     "unitOfMeasure": uom, "workPointCode": "WP-FLANGE-BOLT-01", "actor": operator_actor},
                    actor=operator_actor, key=step_key("consume_material"), resume=resume,
                )
                if calls["status"] != "SUCCEEDED":
                    halt("consume_material", calls)
                else:
                    response_data = (calls.get("response") or {}).get("data") or {}
                    version = str(response_data.get("sourceVersion") or "1")
                    local = self._service_action(
                        lambda: self.service.consume_material(
                            product_sn_id=product_id, material_lot_id=lot_id, quantity=quantity,
                            work_point_code="WP-FLANGE-BOLT-01", actor=operator_actor,
                            idempotency_key=step_key("consume_material"), unit_of_measure=uom,
                            role=operator_role, source_version=version, external_call_id=calls.get("callId"),
                        )
                    )
                    if local["status"] != "SUCCEEDED":
                        halt("consume_material", {**calls, **local, "errorCategory": "LOCAL_ACTION"})
                    else:
                        record_step("consume_material", "SUCCEEDED",
                                    external_call_id=calls.get("callId"), action_id=local.get("actionId"),
                                    result={"externalStatus": "SUCCEEDED", "business": local.get("business"),
                                            "sourceVersion": version, "confirmedByAuthority": True})

        # 12. 检验请求与结果处理
        if failed_step is None:
            step = self._skip_or_reuse(run_id, "request_inspection")
            if step is not None:
                seq += 1
            else:
                calls = self._external_call(
                    connectors["QMS"], "request-inspection",
                    {"inspectionId": inspection_id, "executionId": execution_code, "productSnId": product_id,
                     "inspectionType": str(cfg.get("inspectionType") or "FINAL"),
                     "inspectorId": inspector_id, "inspectionResult": str(cfg.get("inspectionResult") or "PASS"),
                     "summaryNote": str(cfg.get("summaryNote") or ""), "actor": qa_actor},
                    actor=qa_actor, key=step_key("request_inspection"), resume=resume,
                )
                if calls["status"] != "SUCCEEDED":
                    halt("request_inspection", calls)
                else:
                    response_data = (calls.get("response") or {}).get("data") or {}
                    version = str(response_data.get("sourceVersion") or "1")
                    local = self._service_action(
                        lambda: self.service.request_inspection(
                            inspection_id=inspection_id, execution_id=execution_code, product_sn_id=product_id,
                            inspection_type=str(cfg.get("inspectionType") or "FINAL"), inspector_id=inspector_id,
                            result=str(cfg.get("inspectionResult") or "PASS"), actor=qa_actor,
                            idempotency_key=step_key("request_inspection"),
                            summary_note=str(cfg.get("summaryNote") or ""), role=qa_role,
                            source_version=version, external_call_id=calls.get("callId"),
                        )
                    )
                    if local["status"] != "SUCCEEDED":
                        halt("request_inspection", {**calls, **local, "errorCategory": "LOCAL_ACTION"})
                    else:
                        record_step("request_inspection", "SUCCEEDED",
                                    external_call_id=calls.get("callId"), action_id=local.get("actionId"),
                                    result={"externalStatus": "SUCCEEDED", "business": local.get("business"),
                                            "sourceVersion": version, "confirmedByAuthority": True})

        # 13. 质量放行与 AsBuiltRelation 锁定
        if failed_step is None:
            step = self._skip_or_reuse(run_id, "release_quality_gate")
            if step is not None:
                seq += 1
            else:
                calls = self._external_call(
                    connectors["QMS"], "write-quality-release",
                    {"gateCode": gate_code, "productSnId": product_id, "approverId": qa_actor,
                     "publisherId": publisher_id},
                    actor=qa_actor, key=step_key("release_quality_gate"), resume=resume,
                )
                if calls["status"] != "SUCCEEDED":
                    halt("release_quality_gate", calls)
                else:
                    response_data = (calls.get("response") or {}).get("data") or {}
                    gate_id = str(response_data.get("gateReleaseId") or f"qgr-{product_id}")
                    version = str(response_data.get("sourceVersion") or "1")
                    consumption_rows = self.ledger.conn.execute(
                        "SELECT * FROM material_consumptions WHERE product_sn_id = ? ORDER BY occurred_at, rowid",
                        (product_id,),
                    ).fetchall()
                    lots = []
                    for row in consumption_rows:
                        lot_ref = self._object_ref("MaterialLot", row["material_lot_id"])
                        lots.append({
                            "workPointCode": row["work_point_code"],
                            "materialLotRef": lot_ref,
                            "consumedQuantity": float(row["consumed_quantity"]),
                        })
                    local = self._local_action(
                        "RequestQualityRelease", actor=qa_actor, role=qa_role,
                        key=step_key("release_quality_gate"),
                        request={"productSnId": product_id, "gateCode": gate_code, "publisherId": publisher_id,
                                 "approverId": qa_actor},
                        operation=lambda: self.ledger.release_quality_gate_and_as_built(
                            product_sn_id=product_id, gate_code=gate_code, approver_id=qa_actor,
                            publisher_id=publisher_id, site_config=self.service.site_config,
                            relation_registry=self.service.relation_registry,
                            consumed_material_lots=lots, gate_release_id=gate_id,
                            source_version=version, external_call_id=calls.get("callId"),
                        ),
                    )
                    if local["status"] != "SUCCEEDED":
                        halt("release_quality_gate", {**calls, **local, "errorCategory": "LOCAL_ACTION"})
                    else:
                        record_step("release_quality_gate", "SUCCEEDED",
                                    external_call_id=calls.get("callId"), action_id=local.get("actionId"),
                                    result={"externalStatus": "SUCCEEDED", "business": local.get("business"),
                                            "sourceVersion": version, "gateReleaseId": gate_id,
                                            "confirmedByAuthority": True})

        # 14. 生成并返回单件履历摘要
        if failed_step is None:
            step = self._skip_or_reuse(run_id, "build_traceability")
            if step is not None:
                seq += 1
            else:
                try:
                    trace = self.product_history(product_id)
                    result_state["trace"] = {
                        "path": f"/api/v1/traceability/products/{product_id}",
                        "provenanceComplete": trace["provenanceComplete"],
                        "counts": trace["counts"],
                        "workOrderRevision": trace["workOrder"]["snapshot"].get("revision"),
                        "currentWorkOrderRevision": trace["workOrder"]["current"].get("revision"),
                        "sourceRevisionCount": len(trace["workOrder"]["sourceRevisionHistory"]),
                    }
                    record_step("build_traceability", "SUCCEEDED",
                                result={"productSnId": product_id, "provenanceComplete": trace["provenanceComplete"],
                                        "counts": trace["counts"],
                                        "workOrderRevision": trace["workOrder"]["snapshot"].get("revision")})
                except Exception as exc:  # noqa: BLE001
                    halt("build_traceability", {"status": "FAILED", "errorCode": "E_TRACEABILITY",
                                                "errorMessage": str(exc)})

        result_state["traceabilityUrl"] = f"/api/v1/traceability/products/{product_id}"
        result_state["externalConfirmations"] = self._external_confirmations_summary(run_key)
        self._save_run(run_id, status=current_status, work_order_id=wo_id, product_sn_id=product_id, result=result_state)
        return self._get_run(run_id)

    def _external_confirmations_summary(self, run_key: str) -> list[dict[str, Any]]:
        rows = self.ledger.conn.execute(
            "SELECT call_id, connector_id, operation, status, error_code, error_category, idempotency_key "
            "FROM integration_calls WHERE idempotency_key LIKE ? ORDER BY recorded_at, rowid",
            (f"{run_key}:%",),
        ).fetchall()
        return [
            {"callId": row["call_id"], "connectorId": row["connector_id"], "operation": row["operation"],
             "status": row["status"], "errorCode": row["error_code"], "errorCategory": row["error_category"],
             "idempotencyKey": row["idempotency_key"]}
            for row in rows
        ]

    # ------------------------------------------------------------------
    # 工艺采用 / 源修订隔离
    # ------------------------------------------------------------------
    def _object_ref(self, kind: str, object_id: str) -> dict[str, Any]:
        row = self.ledger.conn.execute(
            "SELECT latest_revision FROM current_object_revisions WHERE kind = ? AND id = ?", (kind, object_id)
        ).fetchone()
        return {"kind": kind, "id": object_id, "revision": row["latest_revision"] if row else "rev-001"}

    def _attach_process_to_work_order(self, work_order_id: str, route_id: str, primary_operation_id: str,
                                      operation_ids: list[str], tolerance_specs: list[dict[str, Any]],
                                      *, actor: str) -> dict[str, Any]:
        wo = self.service._current_object("WorkOrder", work_order_id)
        route = self.service._current_object("BOPRoute", route_id)
        if wo is None:
            assembly_state = self.service.integrations.get_assembly("WorkOrder", work_order_id).get("assembly") or {}
            if assembly_state.get("status") not in ("INCOMPLETE",):
                raise ValueError(f"未找到可补齐的暂存工单 {work_order_id}")
        if route is None:
            raise ValueError(f"未找到正式工艺路线 {route_id}")
        if wo and route.get("productCode") and wo.get("productCode") and route["productCode"] != wo["productCode"]:
            raise ValueError("工艺路线 productCode 与工单不一致")
        op_objs = []
        for op_id in operation_ids:
            op = self.service._current_object("OperationDefinition", op_id)
            if op is None:
                raise ValueError(f"未找到正式工序定义 {op_id}")
            op_objs.append(op)
        primary_op = next((op for op in op_objs if op.get("id") == primary_operation_id), None)
        if primary_op is None:
            raise ValueError(f"主工序定义 {primary_operation_id} 不在工序定义集合中")
        if primary_op.get("workPointCode") and primary_op["workPointCode"] not in (self.service._scenario_work_points() or [primary_op["workPointCode"]]):
            raise ValueError("主工序定义的工作点位不在场景配置中")
        connectors = self._ensure_connectors()
        integration = self.service.integrations
        plm_source_version = str(route.get("sourceVersion") or "1")
        assembly_info = integration.get_assembly("WorkOrder", work_order_id)
        existing_contributions = assembly_info.get("contributions") or []
        assembly_origin = str(existing_contributions[0].get("dataOrigin")) if existing_contributions else "synthetic_demo"
        payload = {
            "dataOrigin": assembly_origin,
            "kind": "WorkOrder",
            "objectKind": "WorkOrder",
            "workOrderId": work_order_id,
            "adoptedBopRouteRef": {"kind": "BOPRoute", "id": route_id, "revision": route.get("revision", "rev-001")},
            "adoptedOperationRef": {"kind": "OperationDefinition", "id": primary_operation_id,
                                    "revision": primary_op.get("revision", "rev-001")},
            "adoptedProcessStandards": [
                spec["standardRef"] for spec in tolerance_specs if isinstance(spec, dict) and spec.get("standardRef")
            ],
            "frozenToleranceSpecs": tolerance_specs,
            "sourceVersion": plm_source_version,
        }
        dataset = integration.ingest_dataset(
            connector_id=connectors["PLM"],
            source_record_id=f"{work_order_id}:plm-process",
            payload=payload,
            source_version=plm_source_version,
        )
        executed = integration.execute_mapping(
            connectors["PLM"], mapping_version="v1", actor=actor, dataset_ids=[dataset["datasetId"]]
        )
        candidate = next(
            (c for c in executed["candidates"] if c["targetKind"] == "WorkOrder" and c["targetId"] == work_order_id),
            None,
        )
        if candidate is None:
            raise ValueError(f"PLM 工艺片段未生成工单候选: {executed.get('quarantined')}")
        promoted = integration.promote_candidate(
            candidate["candidateId"], actor=actor,
            assembly_extra_fields={"formedByAction": "ATTACH_WORK_ORDER_PROCESS"},
        )
        if promoted.get("outcome") != "PROMOTED" or not promoted.get("object"):
            raise ValueError(f"工单拼装未晋升: outcome={promoted.get('outcome')}, assembly={promoted.get('assembly')}")
        return {"object": promoted["object"], "actionId": None}

    def apply_work_order_source_revision(self, work_order_id: str, payload: dict[str, Any], *,
                                         source_version: str, actor: str = "data-steward") -> dict[str, Any]:
        """源系统后续修订：经数据集/映射/候选校验后写入新账本修订，旧修订保持不可变。"""
        current = self.service._current_object("WorkOrder", work_order_id)
        if current is None:
            raise KeyError(f"工单不存在: {work_order_id}")
        connectors = self._ensure_connectors()
        self._ensure_mappings()
        integration = self.service.integrations
        dataset = integration.ingest_dataset(
            connector_id=connectors["ERP"], source_record_id=work_order_id,
            payload={**payload, "sourceVersion": str(source_version)}, source_version=str(source_version),
        )
        executed = integration.execute_mapping(
            connectors["ERP"], mapping_version="v1", actor=actor, dataset_ids=[dataset["datasetId"]]
        )
        candidate = next((c for c in executed["candidates"] if c["targetKind"] == "WorkOrder"), None)
        if candidate is None:
            raise ValueError(f"源修订未生成有效候选: {executed.get('quarantined')}")
        fields = candidate["candidate"]
        allowed_update_fields = ("workOrderCode", "productCode", "targetQuantity", "assignedRoleId")
        next_obj = dict(current)
        previous_revision = str(current.get("revision") or "rev-001")
        next_obj["revision"] = self.ledger._next_revision(previous_revision)
        changed_fields: list[str] = []
        for field_name in allowed_update_fields:
            if field_name in fields and fields[field_name] is not None and next_obj.get(field_name) != fields[field_name]:
                next_obj[field_name] = fields[field_name]
                changed_fields.append(field_name)
        now = utc_now_rfc3339()
        next_obj["sourceVersion"] = str(source_version)
        next_obj["recordedAt"] = now
        next_obj["formedByAction"] = "APPLY_SOURCE_REVISION"
        next_obj["sourceRevisionNote"] = {
            "previousRevision": previous_revision,
            "sourceVersion": str(source_version),
            "candidateId": candidate["candidateId"],
            "datasetId": dataset["datasetId"],
            "changedFields": changed_fields,
            "historicalSnapshotsUntouched": True,
        }
        rep = self.ledger.upsert_cdm_object_and_outbox(
            obj=next_obj, actor=actor, action="APPLY_SOURCE_REVISION",
            relation_registry=self.service.relation_registry, site_config=self.service.site_config,
        )
        if not rep.passed:
            raise ValueError("；".join(issue.message for issue in rep.issues))
        with self.ledger.conn:
            self.ledger.conn.execute(
                "UPDATE integration_candidates SET status = 'APPLIED_AS_SOURCE_REVISION' WHERE candidate_id = ?",
                (candidate["candidateId"],),
            )
        previous_row = self.ledger.conn.execute(
            "SELECT payload_json FROM cdm_objects WHERE kind = 'WorkOrder' AND id = ? AND revision = ?",
            (work_order_id, previous_revision),
        ).fetchone()
        return {
            "workOrderId": work_order_id,
            "previousRevision": previous_revision,
            "newRevision": next_obj["revision"],
            "changedFields": changed_fields,
            "sourceVersion": str(source_version),
            "candidateId": candidate["candidateId"],
            "datasetId": dataset["datasetId"],
            "previousSnapshot": json.loads(previous_row["payload_json"]) if previous_row else None,
            "object": next_obj,
            "historicalSnapshotsUntouched": True,
        }

    # ------------------------------------------------------------------
    # 异步事件路径：重复忽略、迟到隔离、冲突隔离
    # ------------------------------------------------------------------
    def handle_async_event(self, envelope: dict[str, Any], *, consumer_group: str = "closed-loop-qms",
                           topic: str | None = None) -> dict[str, Any]:
        event_id = str(envelope.get("id") or "").strip()
        if not event_id:
            raise ValueError("异步事件缺少 CloudEvent id")
        event_type = str(envelope.get("type") or "")
        data = envelope.get("data") if isinstance(envelope.get("data"), dict) else {}
        occurred_at = str(envelope.get("time") or data.get("occurredAt") or "")
        received_at = _now()
        source_system = str(data.get("sourceSystem") or envelope.get("source") or "QM-SIM")
        source_record_id = str(data.get("sourceRecordId") or data.get("inspectionId") or data.get("id") or event_id)
        source_version = str(data.get("sourceVersion") or "1")
        product_sn_id = str(data.get("productSnId") or (data.get("productSnRef") or {}).get("id") or "")
        existing = self.ledger.conn.execute(
            "SELECT * FROM closed_loop_async_events WHERE event_id = ?", (event_id,)
        ).fetchone()
        if existing:
            result = {"eventId": event_id, "status": "DUPLICATE_IGNORED", "applied": False,
                      "duplicate": True, "reason": "同一 CloudEvent id 已处理，重复消息忽略"}
            with self.ledger.conn:
                self.ledger.conn.execute(
                    "UPDATE closed_loop_async_events SET result_json = ? WHERE event_id = ?",
                    (_canonical({"lastDuplicateAt": received_at, **result}), event_id),
                )
            return result
        # 迟到/冲突判定：同来源记录已接受更新事件时，较旧的 occurredAt 或较低的 sourceVersion 不得改写当前状态
        latest = self.ledger.conn.execute(
            """SELECT * FROM closed_loop_async_events
               WHERE source_system = ? AND source_record_id = ? AND status = 'PROCESSED'
               ORDER BY recorded_at DESC, rowid DESC LIMIT 1""",
            (source_system, source_record_id),
        ).fetchone()
        status = "PROCESSED"
        applied = True
        reason = "异步事件已接收并按事件时间顺序登记"
        latency_quarantined = False
        if latest:
            prev_time = str(latest["occurred_at"] or "")
            try:
                from datetime import datetime as _dt
                new_dt = _dt.fromisoformat(occurred_at.replace("Z", "+00:00"))
                prev_dt = _dt.fromisoformat(prev_time.replace("Z", "+00:00"))
                is_late = new_dt < prev_dt
                same_time = new_dt == prev_dt
            except Exception:  # noqa: BLE001
                is_late = False
                same_time = False
            try:
                prev_ver = int(str(latest["source_version"] or "1"))
                new_ver = int(source_version)
                version_older = new_ver < prev_ver
            except ValueError:
                version_older = False
            if is_late or version_older:
                status = "LATE_QUARANTINED"
                applied = False
                latency_quarantined = True
                reason = "迟到事件不覆盖当前状态，已隔离保留原始时间与版本"
            elif same_time and _canonical(data) != _canonical(json.loads(latest["payload_json"] or "{}")):
                status = "CONFLICT_QUARANTINED"
                applied = False
                latency_quarantined = True
                reason = "同一发生时间出现不同事件载荷，已隔离待人工处理"
        result = {"eventId": event_id, "status": status, "applied": applied, "duplicate": False,
                  "reason": reason, "occurredAt": occurred_at, "sourceVersion": source_version,
                  "sourceSystem": source_system, "sourceRecordId": source_record_id,
                  "productSnId": product_sn_id}
        with self.ledger.conn:
            self.ledger.conn.execute(
                """INSERT INTO closed_loop_async_events (
                       event_id, consumer_group, event_type, topic, source_system, source_record_id,
                       source_version, product_sn_id, occurred_at, received_at, status, payload_json,
                       result_json, recorded_at
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (event_id, consumer_group, event_type, topic or "", source_system, source_record_id,
                 source_version, product_sn_id, occurred_at, received_at, status,
                 _canonical(data), _canonical(result), received_at),
            )
            if latency_quarantined:
                self.ledger.conn.execute(
                    """INSERT INTO issue_queue (
                           issue_id, test_rule_code, error_code, topic, event_id,
                           summary, payload_json, created_at
                       ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (f"iss-{uuid.uuid4().hex[:10]}",
                     "PC4_LATE_EVENT" if status == "LATE_QUARANTINED" else "PC4_EVENT_CONFLICT",
                     "E_LATE_EVENT" if status == "LATE_QUARANTINED" else "E_EVENT_CONFLICT",
                     topic or "", event_id, reason, _canonical(result), received_at),
                )
            write_audit_record(
                self.ledger.conn,
                tx_id=f"tx-async-{uuid.uuid4().hex[:16]}",
                action="CLOSED_LOOP_ASYNC_EVENT",
                actor=consumer_group,
                target_kind="ClosedLoopAsyncEvent",
                target_id=event_id,
                target_revision=source_version,
                before_state=None,
                after_state=result,
                recorded_at=received_at,
            )
        return result

    # ------------------------------------------------------------------
    # 单件制造履历与事实形成凭据
    # ------------------------------------------------------------------
    def _fetch_object(self, kind: str, object_id: str, revision: str | None = None) -> dict[str, Any] | None:
        if revision:
            row = self.ledger.conn.execute(
                "SELECT payload_json FROM cdm_objects WHERE kind = ? AND id = ? AND revision = ?",
                (kind, object_id, revision),
            ).fetchone()
        else:
            row = self.ledger.conn.execute(
                "SELECT c.payload_json FROM current_object_revisions r JOIN cdm_objects c "
                "ON c.kind = r.kind AND c.id = r.id AND c.revision = r.latest_revision "
                "WHERE r.kind = ? AND r.id = ?",
                (kind, object_id),
            ).fetchone()
        return json.loads(row["payload_json"]) if row else None

    def _audit_for(self, kind: str, object_id: str, revision: str | None = None) -> list[dict[str, Any]]:
        sql = "SELECT * FROM audit_log WHERE target_kind = ? AND target_id = ?"
        params: list[Any] = [kind, object_id]
        if revision:
            sql += " AND target_revision = ?"
            params.append(revision)
        sql += " ORDER BY audit_seq ASC"
        rows = self.ledger.conn.execute(sql, params).fetchall()
        return [
            {"auditId": r["audit_id"], "txId": r["tx_id"], "action": r["action"], "actor": r["actor"],
             "targetKind": r["target_kind"], "targetId": r["target_id"],
             "targetRevision": r["target_revision"], "recordedAt": r["recorded_at"],
             "recordSha256": r["record_sha256"]}
            for r in rows
        ]

    def _audit_for_action(self, action_id: str) -> list[dict[str, Any]]:
        rows = self.ledger.conn.execute(
            "SELECT * FROM audit_log WHERE target_kind = 'BusinessAction' AND target_id = ? ORDER BY audit_seq ASC",
            (action_id,),
        ).fetchall()
        return [
            {"auditId": r["audit_id"], "txId": r["tx_id"], "action": r["action"], "actor": r["actor"],
             "targetKind": r["target_kind"], "targetId": r["target_id"],
             "targetRevision": r["target_revision"], "recordedAt": r["recorded_at"],
             "recordSha256": r["record_sha256"]}
            for r in rows
        ]

    def _fact(self, obj: dict[str, Any] | None, *, formed_action: str | None = None,
              actor: str | None = None, audit: list[dict[str, Any]] | None = None,
              extra: dict[str, Any] | None = None) -> dict[str, Any]:
        obj = obj or {}
        audits = audit if audit is not None else self._audit_for(str(obj.get("kind") or ""), str(obj.get("id") or ""),
                                                               obj.get("revision"))
        first_audit = audits[0] if audits else {}
        source_version = obj.get("sourceVersion") or obj.get("externalVersion") or "1"
        action = formed_action or obj.get("formedByAction") or first_audit.get("action") or "UNKNOWN"
        responsible = actor or obj.get("receivedBy") or first_audit.get("actor") or "system"
        fact = {
            "kind": obj.get("kind"),
            "id": obj.get("id"),
            "revision": obj.get("revision"),
            "sourceSystem": obj.get("sourceSystem") or "UNKNOWN",
            "sourceRecordId": obj.get("sourceRecordId") or obj.get("id"),
            "sourceVersion": str(source_version),
            "occurredAt": obj.get("occurredAt"),
            "receivedAt": obj.get("receivedAt"),
            "recordedAt": obj.get("recordedAt"),
            "responsibleActor": responsible,
            "formedAction": action,
            "externalConfirmation": obj.get("externalConfirmation"),
            "auditEvidence": audits,
        }
        if obj:
            fact["object"] = obj
        if extra:
            fact.update(extra)
        fact["provenanceComplete"] = all(bool(fact.get(field)) for field in (
            "sourceSystem", "sourceVersion", "occurredAt", "receivedAt", "recordedAt",
            "responsibleActor", "formedAction", "auditEvidence",
        ))
        return fact

    def product_history(self, product_sn_id: str) -> dict[str, Any]:
        product = self._fetch_object("ProductSN", product_sn_id)
        if product is None:
            raise KeyError(f"产品单件不存在: {product_sn_id}")
        product_fact = self._fact(product)
        wo_ref = product.get("workOrderRef") or {}
        wo_id = str(wo_ref.get("id") or "")
        wo_rev = wo_ref.get("revision")
        wo_snapshot = self._fetch_object("WorkOrder", wo_id, str(wo_rev)) if wo_id and wo_rev else (
            self._fetch_object("WorkOrder", wo_id) if wo_id else None
        )
        wo_current = self._fetch_object("WorkOrder", wo_id) if wo_id else None
        wo_snapshot_fact = self._fact(wo_snapshot) if wo_snapshot else None
        wo_current_fact = self._fact(wo_current) if wo_current else None
        revision_rows = self.ledger.conn.execute(
            "SELECT payload_json, external_version, source_system, recorded_at FROM cdm_objects "
            "WHERE kind = 'WorkOrder' AND id = ? ORDER BY rowid ASC",
            (wo_id,),
        ).fetchall()
        source_revisions = []
        for row in revision_rows:
            rev_obj = json.loads(row["payload_json"])
            source_revisions.append({
                "revision": rev_obj.get("revision"),
                "sourceVersion": rev_obj.get("sourceVersion") or row["external_version"],
                "sourceSystem": rev_obj.get("sourceSystem") or row["source_system"],
                "formedAction": rev_obj.get("formedByAction") or "PROMOTE_INTEGRATION_CANDIDATE",
                "recordedAt": rev_obj.get("recordedAt") or row["recorded_at"],
                "usedByProduct": rev_obj.get("revision") == wo_rev,
                "latest": wo_current is not None and rev_obj.get("revision") == wo_current.get("revision"),
            })
        # 工艺路线与工序定义（采用时快照）
        route_ref = (wo_snapshot or {}).get("adoptedBopRouteRef") or {}
        route_obj = self._fetch_object("BOPRoute", str(route_ref.get("id")), str(route_ref.get("revision") or "")) if route_ref.get("id") else None
        route_fact = self._fact(route_obj) if route_obj else None
        operation_facts = []
        op_refs = ((wo_snapshot or {}).get("routingSource") or {}).get("operationRefs") or []
        if not op_refs and route_obj:
            for entry in route_obj.get("operations") or []:
                if isinstance(entry, dict) and entry.get("operationDefId"):
                    op_id = str(entry["operationDefId"])
                    op_current = self.service._current_object("OperationDefinition", op_id) if hasattr(self, "service") else None
                    # 工序采用时快照：取当前正式修订即可（BOP 路线在闭环前已冻结）
                    if op_current is None:
                        op_current = self._fetch_object("OperationDefinition", op_id)
                    if op_current:
                        op_refs.append({"kind": "OperationDefinition", "id": op_id, "revision": op_current.get("revision")})
                elif isinstance(entry, str):
                    op_current = self._fetch_object("OperationDefinition", entry)
                    if op_current:
                        op_refs.append({"kind": "OperationDefinition", "id": entry, "revision": op_current.get("revision")})
        if not op_refs and (wo_snapshot or {}).get("adoptedOperationRef"):
            op_refs = [(wo_snapshot or {}).get("adoptedOperationRef")]
        for op_ref in op_refs:
            op = self._fetch_object("OperationDefinition", str(op_ref.get("id")), str(op_ref.get("revision") or ""))
            if op:
                operation_facts.append(self._fact(op))
        # 工序执行、参数、检验、质量放行、AsBuilt
        executions = self._children("OperationExecution", product_sn_id, "productSnRef")
        parameters = self._children("ProcessParameterRecord", product_sn_id, "productSnRef")
        inspections = self._children("InspectionRecord", product_sn_id, "productSnRef")
        gates = self._children("QualityGateRelease", product_sn_id, "productSnRef")
        as_builts = self._children("AsBuiltRelation", product_sn_id, "productSnRef")
        # 物料消耗事实与业务动作审计关联（兼容仅执行工作台采数、尚未初始化业务动作表的只读库）
        existing_tables = {
            str(r[0])
            for r in self.ledger.conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name IN ('business_action_requests', 'material_consumptions')"
            ).fetchall()
        }
        action_rows = (
            self.ledger.conn.execute(
                "SELECT idempotency_key, action_id, action, result_json, occurred_at, actor FROM business_action_requests "
                "WHERE action = 'ConsumeMaterial' ORDER BY occurred_at ASC"
            ).fetchall()
            if "business_action_requests" in existing_tables
            else []
        )
        consumption_facts = []
        consumption_rows = (
            self.ledger.conn.execute(
                "SELECT * FROM material_consumptions WHERE product_sn_id = ? ORDER BY occurred_at ASC, rowid ASC",
                (product_sn_id,),
            ).fetchall()
            if "material_consumptions" in existing_tables
            else []
        )
        for row in consumption_rows:
            action_id = row["action_id"]
            if not action_id:
                for action_row in action_rows:
                    try:
                        parsed = json.loads(action_row["result_json"] or "{}")
                    except Exception:  # noqa: BLE001
                        continue
                    business = parsed.get("business") if isinstance(parsed, dict) else None
                    if isinstance(business, dict) and business.get("consumptionId") == row["consumption_id"]:
                        action_id = action_row["action_id"]
                        break
            audits = self._audit_for_action(action_id) if action_id else []
            consumption_facts.append({
                "kind": "MaterialConsumption",
                "id": row["consumption_id"],
                "revision": "rev-001",
                "sourceSystem": row["source_system"] or "MES",
                "sourceRecordId": row["source_record_id"] or row["consumption_id"],
                "sourceVersion": str(row["source_version"] or "1"),
                "occurredAt": row["occurred_at"],
                "receivedAt": row["occurred_at"],
                "recordedAt": row["recorded_at"] or row["occurred_at"],
                "responsibleActor": row["actor"],
                "formedAction": "CONSUME_MATERIAL",
                "externalCallId": row["external_call_id"],
                "actionId": action_id,
                "auditEvidence": audits,
                "businessRecord": {
                    "productSnId": row["product_sn_id"], "workOrderId": row["work_order_id"],
                    "materialLotId": row["material_lot_id"], "workPointCode": row["work_point_code"],
                    "consumedQuantity": float(row["consumed_quantity"]), "unitOfMeasure": row["unit_of_measure"],
                },
                "provenanceComplete": bool(row["source_system"] and row["source_version"] and row["actor"]
                                           and row["occurred_at"] and audits),
            })
        for item in parameters:
            item.update(self._parameter_provenance(item.get("object") or {}))
        known_ids = {product_sn_id}
        for fact_group in ([product_fact, wo_snapshot_fact, wo_current_fact, route_fact],
                           operation_facts, executions, parameters, inspections, gates, as_builts):
            for fact in fact_group:
                if fact and fact.get("id"):
                    known_ids.add(str(fact["id"]))
        # 规范关系边（仅含单件履历相关对象）
        relation_rows = []
        if known_ids:
            placeholders = ",".join("?" for _ in known_ids)
            params: list[Any] = [*sorted(known_ids), *sorted(known_ids)]
            relation_rows = self.ledger.conn.execute(
                f"SELECT * FROM canonical_relations WHERE source_id IN ({placeholders}) OR target_id IN ({placeholders}) "
                "ORDER BY recorded_at ASC, rowid ASC",
                params,
            ).fetchall()
        prov_rows = {}
        if relation_rows:
            edge_ids = [str(r["edge_id"]) for r in relation_rows]
            edge_placeholders = ",".join("?" for _ in edge_ids)
            prov_rows = {
                str(p["edge_id"]): p
                for p in self.ledger.conn.execute(
                    f"SELECT * FROM relation_provenance WHERE edge_id IN ({edge_placeholders})",
                    edge_ids,
                ).fetchall()
            }
        canonical_relations = [
            {"edgeId": r["edge_id"], "relationFamily": r["relation_family"],
             "sourceKind": r["source_kind"], "sourceId": r["source_id"],
             "sourceRevision": r["source_revision"], "targetKind": r["target_kind"], "targetId": r["target_id"],
             "targetRevision": r["target_revision"],
             "provenance": dict(prov_rows.get(str(r["edge_id"])) or {}),
             "provenanceComplete": str(r["edge_id"]) in prov_rows,
             "recordedAt": r["recorded_at"]}
            for r in relation_rows
        ]
        facts = [item for item in (
            [product_fact, wo_snapshot_fact, route_fact]
            + operation_facts + executions + consumption_facts + parameters + inspections + gates + as_builts
        ) if item]
        counts = {
            "facts": len(facts),
            "executions": len(executions),
            "materialConsumptions": len(consumption_facts),
            "parameters": len(parameters),
            "inspections": len(inspections),
            "qualityReleases": len(gates),
            "asBuiltRelations": len(as_builts),
            "operations": len(operation_facts),
            "canonicalRelations": len(canonical_relations),
        }
        return {
            "productSnId": product_sn_id,
            "generatedAt": _now(),
            "product": product_fact,
            "workOrder": {
                "snapshot": wo_snapshot_fact,
                "current": wo_current_fact,
                "snapshotRevision": wo_rev,
                "currentRevision": (wo_current or {}).get("revision"),
                "historicalSnapshotUnchanged": bool(wo_snapshot and wo_rev and (wo_current or {}).get("revision") != wo_rev),
                "sourceRevisionHistory": source_revisions,
            },
            "process": {"bopRoute": route_fact, "operations": operation_facts},
            "executions": executions,
            "materialConsumptions": consumption_facts,
            "parameters": parameters,
            "inspections": inspections,
            "qualityReleases": gates,
            "asBuiltRelations": as_builts,
            "canonicalRelations": canonical_relations,
            "counts": counts,
            "facts": facts,
            "provenanceComplete": all(item.get("provenanceComplete") for item in facts),
        }

    def _parameter_provenance(self, obj: dict[str, Any]) -> dict[str, Any]:
        audits = self._audit_for("ProcessParameterRecord", str(obj.get("id") or ""), obj.get("revision"))
        first_audit = audits[0] if audits else {}
        obj.setdefault("sourceVersion", "1")
        obj.setdefault("formedByAction", "RECORD_PROCESS_PARAMETER")
        return {
            "sourceSystem": obj.get("sourceSystem") or "EDGE_PIPELINE",
            "sourceRecordId": obj.get("sourceRecordId") or obj.get("id"),
            "sourceVersion": str(obj.get("sourceVersion")),
            "occurredAt": obj.get("occurredAt"),
            "receivedAt": obj.get("receivedAt"),
            "recordedAt": obj.get("recordedAt"),
            "responsibleActor": first_audit.get("actor") or obj.get("actor") or "equipment-pipeline",
            "formedAction": "RECORD_PROCESS_PARAMETER",
            "auditEvidence": audits,
            "object": obj,
            "provenanceComplete": bool(audits and obj.get("occurredAt") and obj.get("recordedAt")),
        }

    def _children(self, kind: str, product_sn_id: str, ref_field: str) -> list[dict[str, Any]]:
        rows = self.ledger.conn.execute(
            "SELECT c.payload_json FROM current_object_revisions r JOIN cdm_objects c "
            "ON c.kind = r.kind AND c.id = r.id AND c.revision = r.latest_revision WHERE r.kind = ?",
            (kind,),
        ).fetchall()
        matched = []
        for row in rows:
            obj = json.loads(row["payload_json"])
            ref = obj.get(ref_field) or {}
            if isinstance(ref, dict) and ref.get("id") == product_sn_id:
                matched.append(self._fact(obj))
            elif obj.get("productSnId") == product_sn_id and "productSnId" in obj:
                matched.append(self._fact(obj))
        return matched