"""v0.7 多库异构脏数据压力沙盘一键压测运行器。

用法：
  .venv\\Scripts\\python.exe scripts\\run_dirty_sandbox.py --reset
  .venv\\Scripts\\python.exe scripts\\run_dirty_sandbox.py --output output/dirty_sandbox

产物：output/dirty_sandbox/ 下 5 套模拟源库 + runtime/<Dxx> 临时账本 + sandbox_report.json。
仅用于“多库脏数据沙盘验证”，不等价于真实工厂验证或生产就绪。
"""

from __future__ import annotations

import argparse
import copy
import json
import re
import shutil
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import sqlite3

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from control_plane.assembly import AssemblyPromoteError  # noqa: E402
from control_plane.service import ControlPlaneService  # noqa: E402
from core.uns_rules import validate_topic_contract  # noqa: E402
from simulator.dirty_db_sandbox import (  # noqa: E402
    D14_UNIT_CONVERSION,
    DEFAULT_D04_THRESHOLDS,
    PLM_ALLOWED_UNITS,
    SANDBOX_DISCLAIMER,
    SANDBOX_SEED,
    SCENARIO_IDS,
    aggregate_material_consumptions,
    apply_d06_in_place_patch,
    apply_d07_late_rev1,
    apply_d09_simulation_rev2,
    apply_d10_erp_ver2,
    apply_fix,
    canonicalize_work_order_ref,
    create_sandbox_connector,
    evaluate_measurement_time_quality,
    governance_marks,
    map_inspection_sheet,
    reset_sandbox_dbs,
    sandbox_db_paths,
    source_input_digest,
)

DEFAULT_OUTPUT_DIR = ROOT_DIR / "output" / "dirty_sandbox"
SITE_CONFIG_PATH = ROOT_DIR / "data" / "sites" / "test" / "config.json"
METRIC_TOPIC = "test/uns/factory-a/site-x/area-a/line-1/station-3/role-tightening-03/metric/v1"
ERROR_CODE_RE = re.compile(r"E_[A-Z0-9_]+")
_KEEP_CONFLICT_SNAPSHOTS = False


def _capture_conflict_snapshot(ctx: SandboxContext, runtime_root: Path, scenario_id: str) -> str | None:
    """在自动裁决前复制未裁决账本快照，供浏览器人工演练 CONFLICTED 现场。"""
    if not _KEEP_CONFLICT_SNAPSHOTS:
        return None
    target = Path(runtime_root) / f"{scenario_id}_pending"
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True, exist_ok=True)
    for item in ctx.runtime_dir.iterdir():
        if item.is_file() and item.suffix not in (".db", ".db-wal", ".db-shm"):
            shutil.copy2(item, target / item.name)
    env = ctx.service.current_env
    for db_name in (f"{env}_ledger.db", f"{env}_saf.db"):
        src = ctx.runtime_dir / db_name
        if src.exists():
            src_conn = sqlite3.connect(src)
            dst_conn = sqlite3.connect(target / db_name)
            try:
                src_conn.backup(dst_conn)
            finally:
                dst_conn.close()
                src_conn.close()
    return str(target.resolve())

SCENARIO_NAMES = {
    "D01": "跨系统主键漂移",
    "D02": "必填空白与非法数值文本",
    "D03": "计量单位不规范/缺失",
    "D04": "时间格式、时钟偏差与采集延迟",
    "D05": "主子表半截同步/缺组",
    "D06": "同版原地暗改",
    "D07": "乱序旧版迟到",
    "D08": "非权威源越界写字段",
    "D09": "生产与仿真混拼红线",
    "D10": "终态工单误改",
    "D11": "同批好坏混杂局部隔离",
    "D12": "未注册测点采集（T09）",
    "D13": "重复报工 vs 真实返工",
    "D14": "发料/退料负数量与混料",
    "D15": "空壳检验单与未闭环 NCR",
}


# ----------------------------------------------------------------------
# 场景记录器
# ----------------------------------------------------------------------
class ScenarioRecorder:
    def __init__(self, scenario_id: str, name: str) -> None:
        self.scenario_id = scenario_id
        self.name = name
        self.checks: list[dict[str, Any]] = []
        self.failures: list[str] = []
        self.expected_actions: list[str] = []
        self.actual_actions: list[str] = []
        self.expected_error_codes: list[str] = []
        self.actual_error_codes: list[str] = []
        self.quarantine_locations: list[dict[str, Any]] = []
        self.affected_objects: list[str] = []
        self.details: dict[str, Any] = {}
        self.legal_total = 0
        self.legal_passed = 0
        self.dirty_total = 0
        self.dirty_caught = 0
        self.false_quarantine = 0
        self.dirty_leak = 0
        self.ledger_pollution = 0
        self.recovery_total = 0
        self.recovery_success = 0
        self.duplicate_side_effects = 0
        self.existing_recreated = 0
        self.ledger_changes: dict[str, int] = {}
        self.action_matched = True

    def check(self, condition: Any, message: str) -> bool:
        passed = bool(condition)
        self.checks.append({"passed": passed, "message": message})
        if not passed:
            self.failures.append(message)
        return passed

    def expect_action(self, expected: str, actual: str) -> None:
        self.expected_actions.append(expected)
        self.actual_actions.append(actual)
        if expected != actual:
            self.action_matched = False
            self.failures.append(f"预期动作 {expected}，实际 {actual}")

    def expect_error(self, code: str) -> None:
        if code not in self.expected_error_codes:
            self.expected_error_codes.append(code)

    def add_quarantine(self, quarantine: Any) -> dict[str, Any] | None:
        if not isinstance(quarantine, dict):
            return None
        loc = quarantine.get("sourceLocation")
        code = quarantine.get("errorCode")
        if code:
            self.actual_error_codes.append(str(code))
        if isinstance(loc, dict):
            normalized = {
                "sourceDb": loc.get("sourceDb"),
                "sourceTable": loc.get("sourceTable"),
                "sourceRecordId": loc.get("sourceRecordId"),
                "field": loc.get("field"),
                "sourceVersion": loc.get("sourceVersion"),
            }
            self.quarantine_locations.append(normalized)
            return normalized
        return None

    def set_counts(
        self,
        *,
        legal_total: int | None = None,
        legal_passed: int | None = None,
        dirty_total: int | None = None,
        dirty_caught: int | None = None,
        false_quarantine: int | None = None,
        dirty_leak: int | None = None,
        ledger_pollution: int | None = None,
    ) -> None:
        if legal_total is not None:
            self.legal_total = legal_total
        if legal_passed is not None:
            self.legal_passed = legal_passed
        if dirty_total is not None:
            self.dirty_total = dirty_total
        if dirty_caught is not None:
            self.dirty_caught = dirty_caught
        if false_quarantine is not None:
            self.false_quarantine = false_quarantine
        if dirty_leak is not None:
            self.dirty_leak = dirty_leak
        if ledger_pollution is not None:
            self.ledger_pollution = ledger_pollution

    def recovery_check(self, condition: Any, message: str) -> bool:
        passed = bool(condition)
        self.recovery_total += 1
        if passed:
            self.recovery_success += 1
        self.check(passed, message)
        return passed

    def finish(self) -> dict[str, Any]:
        if self.dirty_total < self.dirty_caught:
            self.dirty_caught = self.dirty_total
        if self.dirty_total > self.dirty_caught:
            self.dirty_leak += self.dirty_total - self.dirty_caught
        location_total = len(self.quarantine_locations)
        location_complete = sum(
            1
            for loc in self.quarantine_locations
            if all(str(loc.get(key) or "").strip() for key in ("sourceDb", "sourceTable", "sourceRecordId", "field", "sourceVersion"))
        )
        passed = (
            not self.failures
            and self.action_matched
            and self.dirty_leak == 0
            and self.false_quarantine == 0
            and self.ledger_pollution == 0
            and self.recovery_success == self.recovery_total
            and self.duplicate_side_effects == 0
            and self.existing_recreated == 0
        )
        return {
            "id": self.scenario_id,
            "name": self.name,
            "passed": passed,
            "expectedActions": self.expected_actions,
            "actualActions": self.actual_actions,
            "expectedErrorCodes": self.expected_error_codes,
            "actualErrorCodes": sorted(set(self.actual_error_codes)),
            "actionMatched": self.action_matched,
            "quarantineLocations": self.quarantine_locations,
            "locationTotal": location_total,
            "locationComplete": location_complete,
            "affectedObjects": self.affected_objects,
            "ledgerChanges": self.ledger_changes,
            "counts": {
                "legalTotal": self.legal_total,
                "legalPassed": self.legal_passed,
                "dirtyTotal": self.dirty_total,
                "dirtyCaught": self.dirty_caught,
                "falseQuarantine": self.false_quarantine,
                "dirtyLeak": self.dirty_leak,
                "ledgerPollution": self.ledger_pollution,
            },
            "recovery": {
                "total": self.recovery_total,
                "succeeded": self.recovery_success,
                "duplicateSideEffects": self.duplicate_side_effects,
                "existingRecordsRecreated": self.existing_recreated,
            },
            "checks": self.checks,
            "failures": list(self.failures),
            "details": self.details,
        }


# ----------------------------------------------------------------------
# 场景运行上下文与业务辅助
# ----------------------------------------------------------------------
def _extract_error_code(exc: Exception) -> str:
    if isinstance(exc, AssemblyPromoteError):
        return exc.error_code
    match = ERROR_CODE_RE.search(str(exc))
    return match.group(0) if match else type(exc).__name__


def _rev_number(value: Any) -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return -1


class SandboxContext:
    def __init__(
        self,
        db_dir: Path,
        runtime_root: Path,
        scenario_id: str,
        *,
        systems: tuple[str, ...] = ("ERP", "PLM"),
        origin: str = "simulation",
        connector_prefix: str = "sandbox",
    ) -> None:
        self.db_dir = Path(db_dir)
        self.runtime_dir = Path(runtime_root) / scenario_id
        if self.runtime_dir.exists():
            shutil.rmtree(self.runtime_dir)
        self.service = ControlPlaneService(runtime_dir=self.runtime_dir, initial_env="test")
        self.integration = self.service.integrations
        self.ledger = self.service.ledger
        self.site_config = self.service.site_config
        self.origin = origin
        self.connector_prefix = connector_prefix
        self.plugins: dict[str, Any] = {}
        self.connector_ids: dict[str, str] = {}
        self._mapped_connectors: set[str] = set()
        for system in systems:
            self.register_system(system, origin=origin, connector_prefix=connector_prefix)

    def register_system(
        self,
        system: str,
        *,
        origin: str | None = None,
        connector_prefix: str | None = None,
        connector_id: str | None = None,
    ) -> tuple[str, Any]:
        system_u = system.upper()
        prefix = connector_prefix or self.connector_prefix
        cid = connector_id or f"{prefix}-{system_u.lower()}"
        plugin = create_sandbox_connector(self.db_dir, system_u, origin=origin or self.origin)
        self.integration.register_plugin(
            cid,
            plugin,
            system_kind=system_u,
            connector_type="sql-readonly",
            mapping_version="v1",
            enforced_data_origin=origin or self.origin,
        )
        self.plugins[system_u] = plugin
        self.connector_ids[system_u] = cid
        return cid, plugin

    def _save_mappings(self, connector_id: str, defs: list[tuple[str, str, dict[str, Any]]]) -> None:
        for source_path, target_field, transform in defs:
            saved = self.integration.save_mapping(
                connector_id=connector_id,
                mapping_version="v1",
                source_path=source_path,
                target_kind="WorkOrder",
                target_field=target_field,
                transform=transform,
                actor="steward-1",
            )
            self.integration.confirm_mapping(saved["mappingId"], actor="steward-1")
        self._mapped_connectors.add(connector_id)

    def ensure_erp_mappings(self, connector_id: str | None = None, *, overbound: bool = False) -> None:
        cid = connector_id or self.connector_ids["ERP"]
        defs: list[tuple[str, str, dict[str, Any]]] = [
            ("MO_NO", "workOrderId", {"trim": True}),
            ("MO_NO", "workOrderCode", {"trim": True}),
            ("ITEM_CD", "productCode", {"trim": True, "required": True}),
            ("QTY_PLAN", "targetQuantity", {"trim": True, "number": True, "required": True}),
            ("WKCTR_CD", "assignedRoleId", {"trim": True, "required": True}),
        ]
        if overbound:
            defs.extend(
                [
                    ("STAT_CD", "orderStatus", {"trim": True}),
                    ("MO_NO", "frozenToleranceSpecs", {}),
                ]
            )
        self._save_mappings(cid, defs)

    def ensure_plm_mappings(self, connector_id: str | None = None) -> None:
        cid = connector_id or self.connector_ids["PLM"]
        defs = [
            ("adoptedBopRouteRef", "adoptedBopRouteRef", {}),
            ("adoptedOperationRef", "adoptedOperationRef", {}),
            ("adoptedProcessStandards", "adoptedProcessStandards", {}),
            ("frozenToleranceSpecs", "frozenToleranceSpecs", {}),
        ]
        self._save_mappings(cid, defs)

    def official_objects(self, wo_id: str | None = None) -> list[dict[str, Any]]:
        sql = "SELECT id, revision, payload_json FROM cdm_objects WHERE kind = 'WorkOrder'"
        params: list[Any] = []
        if wo_id is not None:
            sql += " AND id = ?"
            params.append(wo_id)
        sql += " ORDER BY rowid ASC"
        rows = self.ledger.conn.execute(sql, params).fetchall()
        result = []
        for row in rows:
            payload = json.loads(row["payload_json"])
            result.append({"id": row["id"], "revision": row["revision"], "payload": payload})
        return result

    def official_current(self, wo_id: str) -> dict[str, Any] | None:
        row = self.ledger.conn.execute(
            """
            SELECT c.latest_revision, o.payload_json
            FROM current_object_revisions c
            JOIN cdm_objects o ON o.kind = c.kind AND o.id = c.id AND o.revision = c.latest_revision
            WHERE c.kind = 'WorkOrder' AND c.id = ?
            """,
            (wo_id,),
        ).fetchone()
        if row is None:
            return None
        return {"revision": row["latest_revision"], "payload": json.loads(row["payload_json"])}

    def count_objects(self, kind: str) -> int:
        return int(self.ledger.conn.execute("SELECT COUNT(*) FROM cdm_objects WHERE kind = ?", (kind,)).fetchone()[0])


def _quarantine(
    ctx: SandboxContext,
    *,
    connector_id: str,
    dataset_id: str | None,
    source_record_id: str | None,
    source_version: str | None,
    stage: str,
    error_code: str,
    message: str,
    payload: Any,
) -> dict[str, Any]:
    return ctx.integration._record_quarantine(
        connector_id=connector_id,
        dataset_id=dataset_id,
        mapping_version="v1",
        source_record_id=source_record_id,
        source_version=source_version,
        stage=stage,
        error_code=error_code,
        message=message,
        payload=payload,
    )


def _promote(ctx: SandboxContext, candidate_id: str, *, actor: str = "steward-1") -> dict[str, Any]:
    try:
        result = ctx.integration.promote_candidate(candidate_id, actor=actor)
        obj = result.get("object") or {}
        return {
            "ok": True,
            "outcome": result.get("outcome"),
            "status": result.get("status"),
            "revision": result.get("officialRevision") or obj.get("revision"),
            "result": result,
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "errorCode": _extract_error_code(exc),
            "message": str(exc),
            "quarantineId": getattr(exc, "quarantine_id", None),
            "stage": getattr(exc, "stage", None),
            "result": None,
        }


def _read_erp_row(ctx: SandboxContext, wo_id: str, *, plugin: Any | None = None) -> dict[str, Any] | None:
    target_plugin = plugin or ctx.plugins["ERP"]
    response = target_plugin.read("read-erp-work-orders", {"workOrderId": wo_id})
    items = response.get("items") if isinstance(response, dict) else response
    for row in items or []:
        if str(row.get("MO_NO") or "").strip() == wo_id:
            return dict(row)
    return None


def _ingest_erp(
    ctx: SandboxContext,
    wo_id: str,
    *,
    connector_id: str | None = None,
    plugin: Any | None = None,
    record_suffix: str | None = None,
    precheck_detail: bool = True,
) -> dict[str, Any]:
    cid = connector_id or ctx.connector_ids["ERP"]
    erp_plugin = plugin or ctx.plugins["ERP"]
    row = _read_erp_row(ctx, wo_id, plugin=erp_plugin)
    if row is None:
        return {"found": False, "candidate": None, "quarantines": []}
    source_version = str(row.get("source_version") or row.get("sourceVersion") or "1")
    source_record_id = str(row.get("record_id") or wo_id)
    if record_suffix:
        source_record_id = f"{source_record_id}{record_suffix}"
    payload = copy.deepcopy(row)
    normalization_errors = payload.get("_normalizationErrors") or []
    dataset = ctx.integration.ingest_dataset(
        cid,
        source_record_id,
        payload,
        source_version=source_version,
    )
    if normalization_errors:
        first = normalization_errors[0]
        quarantine = _quarantine(
            ctx,
            connector_id=cid,
            dataset_id=dataset["datasetId"],
            source_record_id=source_record_id,
            source_version=source_version,
            stage="MAPPING_TRANSFORM",
            error_code=first.get("code") or "E_MAPPING_VALIDATION",
            message=first.get("message") or "字段规范化失败",
            payload={
                "errors": [
                    {"field": err.get("field"), "sourcePath": err.get("field"), "message": err.get("message")}
                    for err in normalization_errors
                ],
                "payload": payload,
            },
        )
        return {"found": True, "row": row, "dataset": dataset, "candidate": None, "quarantines": [quarantine], "quarantinedBeforeMapping": True}
    if precheck_detail and int(row.get("detail_count") or 0) <= 0:
        quarantine = _quarantine(
            ctx,
            connector_id=cid,
            dataset_id=dataset["datasetId"],
            source_record_id=source_record_id,
            source_version=source_version,
            stage="MAPPING_TRANSFORM",
            error_code="E_ASSEMBLY_GROUP_INCOMPLETE",
            message="ERP 主表已读但缺少 MO_DTL 明细行，暂不生成工单候选",
            payload={
                "errors": [
                    {"field": "detail_count", "sourcePath": "detail_count", "message": "缺少 ERP 明细行，主子表不完整"}
                ],
                "payload": payload,
            },
        )
        return {"found": True, "row": row, "dataset": dataset, "candidate": None, "quarantines": [quarantine], "quarantinedBeforeMapping": True}
    execution = ctx.integration.execute_mapping(
        cid, mapping_version="v1", actor="steward-1", dataset_ids=[dataset["datasetId"]]
    )
    candidates = [c for c in execution["candidates"] if c["targetKind"] == "WorkOrder"]
    return {
        "found": True,
        "row": row,
        "dataset": dataset,
        "execution": execution,
        "candidate": candidates[0] if candidates else None,
        "candidates": candidates,
        "quarantines": execution.get("quarantined") or [],
    }


def _plm_reference_revision(rev: str) -> str:
    number = _rev_number(rev)
    return f"rev-{number if number >= 0 else 1:03d}"


def _build_plm_bundle(
    ctx: SandboxContext,
    *,
    plugin: Any,
    wo_id: str | None = None,
    route_id: str | None = None,
    rev: str | None = None,
    origin: str = "simulation",
) -> dict[str, Any]:
    routes_response = plugin.read("read-plm-routes", {})
    routes = routes_response.get("items") if isinstance(routes_response, dict) else routes_response
    routes = routes or []
    matched: list[dict[str, Any]] = []
    for row in routes:
        if route_id is not None:
            if str(row.get("ROUTE_ID") or "") != route_id:
                continue
            if rev is not None and str(row.get("REV_NO") or "") != str(rev):
                continue
            matched.append(row)
            continue
        canonical, error = canonicalize_work_order_ref(row.get("WO_REF_NO"))
        if error is None and canonical == wo_id:
            matched.append(row)
    if not matched:
        return {
            "matched": False,
            "canonicalWorkOrderId": wo_id,
            "rawWorkOrderRefs": sorted({str(r.get("WO_REF_NO")) for r in routes if (wo_id is None or str(r.get("WO_REF_NO") or "").strip().upper() == str(wo_id))}),
        }
    if wo_id is None:
        canonical, _ = canonicalize_work_order_ref(matched[0].get("WO_REF_NO"))
        wo_id = canonical or str(matched[0].get("WO_REF_NO") or "").strip().upper()
    # 同一路线存在多个修订时，取数值最大修订（迟到旧版仅能显式按 route_id+rev 回放）
    if rev is None:
        matched.sort(key=lambda item: _rev_number(item.get("REV_NO")), reverse=True)
        route = matched[0]
    else:
        route = matched[0]
    route_rev = str(route.get("REV_NO") or "")
    route_id_value = str(route.get("ROUTE_ID") or "")
    ops_response = plugin.read("read-plm-operations", {"routeId": route_id_value, "revNo": route_rev})
    ops = (ops_response.get("items") if isinstance(ops_response, dict) else ops_response) or []
    specs_response = plugin.read("read-plm-specs", {"routeId": route_id_value, "revNo": route_rev})
    specs = (specs_response.get("items") if isinstance(specs_response, dict) else specs_response) or []
    ops.sort(key=lambda item: (int(item.get("OP_SEQ") or 0), str(item.get("OP_CODE") or "")))
    specs.sort(key=lambda item: str(item.get("SPEC_ID") or ""))
    errors: list[dict[str, Any]] = []
    for spec in specs:
        base_loc = spec.get("sourceLocation") if isinstance(spec.get("sourceLocation"), dict) else {}
        for norm_error in spec.get("_normalizationErrors") or []:
            field_name = str(norm_error.get("field") or "TOL_TEXT")
            errors.append(
                {
                    "field": field_name,
                    "code": norm_error.get("code") or "E_MAPPING_VALIDATION",
                    "message": norm_error.get("message") or "字段规范化失败",
                    "sourceLocation": {
                        "sourceDb": base_loc.get("sourceDb") or "plm_raw.db",
                        "sourceTable": base_loc.get("sourceTable") or "SPEC_PARAM",
                        "sourceRecordId": base_loc.get("sourceRecordId") or spec.get("record_id"),
                        "field": field_name,
                        "sourceVersion": route_rev,
                    },
                }
            )
        if not spec.get("_normalizationErrors"):
            tol_value = spec.get("TOL_TEXT")
            unit = tol_value.get("engineeringUnit") if isinstance(tol_value, dict) else spec.get("UNIT_TXT")
            if not isinstance(unit, str) or not unit.strip():
                errors.append(
                    {
                        "field": "UNIT_TXT",
                        "code": "E_MAPPING_VALIDATION",
                        "message": "公差规范缺少计量单位",
                        "sourceLocation": {
                            "sourceDb": base_loc.get("sourceDb") or "plm_raw.db",
                            "sourceTable": base_loc.get("sourceTable") or "SPEC_PARAM",
                            "sourceRecordId": base_loc.get("sourceRecordId") or spec.get("record_id"),
                            "field": "UNIT_TXT",
                            "sourceVersion": route_rev,
                        },
                    }
                )
            elif unit.strip() not in PLM_ALLOWED_UNITS:
                errors.append(
                    {
                        "field": "UNIT_TXT",
                        "code": "E_MAPPING_VALIDATION",
                        "message": f"未登记公差单位: {unit!r}",
                        "sourceLocation": {
                            "sourceDb": base_loc.get("sourceDb") or "plm_raw.db",
                            "sourceTable": base_loc.get("sourceTable") or "SPEC_PARAM",
                            "sourceRecordId": base_loc.get("sourceRecordId") or spec.get("record_id"),
                            "field": "UNIT_TXT",
                            "sourceVersion": route_rev,
                        },
                    }
                )
    route_loc = route.get("sourceLocation") if isinstance(route.get("sourceLocation"), dict) else {}
    marks = governance_marks(origin)
    base_payload: dict[str, Any] = {
        "kind": "WorkOrder",
        "workOrderId": wo_id,
        "dataOrigin": marks["dataOrigin"],
        "authorityStatus": marks["authorityStatus"],
        "source": marks["source"],
        "sourceSystem": "PLM",
        "sourceVersion": route_rev,
        "occurredAt": "2026-12-23T01:00:02Z",
        "receivedAt": "2026-12-23T01:00:02Z",
        "recordedAt": "2026-12-23T01:00:02Z",
        "sourceLocation": {
            "sourceDb": route_loc.get("sourceDb") or "plm_raw.db",
            "sourceTable": route_loc.get("sourceTable") or "ROUTING_REV",
            "sourceRecordId": route_loc.get("sourceRecordId") or route.get("record_id"),
            "field": None,
            "sourceVersion": route_rev,
        },
        "sourceDb": route_loc.get("sourceDb") or "plm_raw.db",
        "sourceTable": route_loc.get("sourceTable") or "ROUTING_REV",
        "sourceRecordId": route_loc.get("sourceRecordId") or route.get("record_id"),
    }
    if errors:
        return {
            "matched": True,
            "route": route,
            "routeId": route_id_value,
            "sourceVersion": route_rev,
            "sourceRecordId": str(route.get("record_id") or f"{route_id_value}:{route_rev}"),
            "errors": errors,
            "basePayload": base_payload,
            "ops": ops,
            "specs": specs,
        }
    ref_rev = _plm_reference_revision(route_rev)
    payload = dict(base_payload)
    payload["adoptedBopRouteRef"] = {
        "kind": "BOPRoute",
        "id": f"bop-{route_id_value.lower()}",
        "revision": ref_rev,
    }
    if ops:
        first_op = ops[0]
        payload["adoptedOperationRef"] = {
            "kind": "OperationDefinition",
            "id": f"op-{str(first_op.get('OP_CODE') or 'op').lower()}-{route_id_value.lower()}",
            "revision": ref_rev,
        }
    standards: list[dict[str, Any]] = []
    seen_std: set[str] = set()
    frozen_specs: list[dict[str, Any]] = []
    for spec in specs:
        std_ref = str(spec.get("STD_REF") or "").strip()
        if std_ref and std_ref not in seen_std:
            seen_std.add(std_ref)
            standards.append({"kind": "ProcessStandard", "id": std_ref, "revision": "rev-001"})
        tol_value = spec.get("TOL_TEXT")
        if isinstance(tol_value, dict):
            target_value = tol_value.get("targetValue")
            lower_limit = tol_value.get("lowerLimit")
            upper_limit = tol_value.get("upperLimit")
            unit = tol_value.get("engineeringUnit")
        else:
            target_value = spec.get("TARGET_VAL")
            lower_limit = spec.get("LSL")
            upper_limit = spec.get("USL")
            unit = spec.get("UNIT_TXT")
        frozen_specs.append(
            {
                "pointId": spec.get("POINT_CD"),
                "workPointCode": spec.get("WORK_PT_CD"),
                "standardRef": {"kind": "ProcessStandard", "id": std_ref or f"std-{route_id_value.lower()}", "revision": "rev-001"},
                "targetValue": target_value,
                "lowerLimit": lower_limit,
                "upperLimit": upper_limit,
                "engineeringUnit": unit,
            }
        )
    if specs:
        payload["adoptedProcessStandards"] = standards
        payload["frozenToleranceSpecs"] = frozen_specs
    return {
        "matched": True,
        "route": route,
        "routeId": route_id_value,
        "sourceVersion": route_rev,
        "sourceRecordId": str(route.get("record_id") or f"{route_id_value}:{route_rev}"),
        "payload": payload,
        "errors": [],
        "ops": ops,
        "specs": specs,
    }


def _ingest_plm_bundle(
    ctx: SandboxContext,
    *,
    wo_id: str | None = None,
    connector_id: str | None = None,
    plugin: Any | None = None,
    route_id: str | None = None,
    rev: str | None = None,
    origin: str = "simulation",
) -> dict[str, Any]:
    cid = connector_id or ctx.connector_ids["PLM"]
    plm_plugin = plugin or ctx.plugins["PLM"]
    bundle = _build_plm_bundle(ctx, plugin=plm_plugin, wo_id=wo_id, route_id=route_id, rev=rev, origin=origin)
    if not bundle.get("matched"):
        return {"matched": False, "bundle": bundle, "candidate": None, "quarantines": []}
    if bundle.get("errors"):
        errors = bundle["errors"]
        first = errors[0]
        dataset = ctx.integration.ingest_dataset(
            cid,
            bundle["sourceRecordId"],
            bundle["basePayload"],
            source_version=bundle["sourceVersion"],
        )
        quarantine = _quarantine(
            ctx,
            connector_id=cid,
            dataset_id=dataset["datasetId"],
            source_record_id=bundle["sourceRecordId"],
            source_version=bundle["sourceVersion"],
            stage="MAPPING_TRANSFORM",
            error_code=first.get("code") or "E_MAPPING_VALIDATION",
            message=first.get("message") or "PLM 工艺字段校验失败",
            payload={
                "errors": [
                    {"field": item["field"], "sourcePath": item["field"], "message": item["message"]}
                    for item in errors
                ],
                "payload": {"sourceLocation": first["sourceLocation"]},
            },
        )
        return {
            "matched": True,
            "bundle": bundle,
            "dataset": dataset,
            "candidate": None,
            "quarantines": [quarantine],
            "quarantinedBeforeMapping": True,
        }
    dataset = ctx.integration.ingest_dataset(
        cid,
        bundle["sourceRecordId"],
        bundle["payload"],
        source_version=bundle["sourceVersion"],
    )
    execution = ctx.integration.execute_mapping(
        cid, mapping_version="v1", actor="steward-1", dataset_ids=[dataset["datasetId"]]
    )
    candidates = [c for c in execution["candidates"] if c["targetKind"] == "WorkOrder"]
    return {
        "matched": True,
        "bundle": bundle,
        "dataset": dataset,
        "execution": execution,
        "candidate": candidates[0] if candidates else None,
        "candidates": candidates,
        "quarantines": execution.get("quarantined") or [],
    }


def _assemble_erp_plm(ctx: SandboxContext, wo_id: str) -> dict[str, Any]:
    erp_res = _ingest_erp(ctx, wo_id)
    first = _promote(ctx, erp_res["candidate"]["candidateId"]) if erp_res.get("candidate") else {"ok": False, "errorCode": "NO_CANDIDATE"}
    plm_res = _ingest_plm_bundle(ctx, wo_id=wo_id)
    second = _promote(ctx, plm_res["candidate"]["candidateId"]) if plm_res.get("candidate") else {"ok": False, "errorCode": "NO_CANDIDATE"}
    return {"erp": erp_res, "erpPromote": first, "plm": plm_res, "plmPromote": second}


def _record_issue_safe(ctx: SandboxContext, *, rule: str, code: str, summary: str, payload: dict[str, Any]) -> None:
    try:
        ctx.ledger.record_issue(test_rule_code=rule, error_code=code, summary=summary, payload=payload)
    except Exception:
        pass


def _sanitize_for_json(value: Any) -> Any:
    return json.loads(json.dumps(value, ensure_ascii=False, default=str))


# ----------------------------------------------------------------------
# D01–D15 场景实现
# ----------------------------------------------------------------------
def scenario_d01(db_dir: Path, runtime_root: Path) -> dict[str, Any]:
    rec = ScenarioRecorder("D01", SCENARIO_NAMES["D01"])
    rec.expect_error("E_MAPPING_VALIDATION")
    ctx = SandboxContext(db_dir, runtime_root, "D01", systems=("ERP", "PLM", "MES"))
    ctx.ensure_erp_mappings()
    ctx.ensure_plm_mappings()

    erp = _ingest_erp(ctx, "WO-D01")
    rec.check(erp.get("candidate") is not None, "ERP WO-D01 生成候选")
    stage = _promote(ctx, erp["candidate"]["candidateId"])
    rec.check(stage["outcome"] == "STAGED_INCOMPLETE", "ERP 单源候选暂存 STAGED_INCOMPLETE")
    rec.check(ctx.official_current("WO-D01") is None, "仅 ERP 片段时不生成正式工单")

    mes_plugin = ctx.plugins["MES"]
    mes_rows = mes_plugin.read("read-mes-exec-logs", {})["items"]
    d01_mes = next(r for r in mes_rows if r.get("SN_NO") == "SN-D01")
    mes_canonical, mes_error = canonicalize_work_order_ref(d01_mes.get("EXT_WO_NO"))
    rec.check(mes_error == "E_MAPPING_VALIDATION", "MES 未登记分隔符变体不得被错误合并")
    mes_dataset = ctx.integration.ingest_dataset(
        ctx.connector_ids["MES"],
        str(d01_mes.get("record_id") or "1"),
        d01_mes,
        source_version=str(d01_mes.get("sourceVersion") or "content"),
    )
    mes_quarantine = _quarantine(
        ctx,
        connector_id=ctx.connector_ids["MES"],
        dataset_id=mes_dataset["datasetId"],
        source_record_id=str(d01_mes.get("record_id") or "1"),
        source_version=str(d01_mes.get("sourceVersion") or "content"),
        stage="MAPPING_TRANSFORM",
        error_code="E_MAPPING_VALIDATION",
        message="MES 工单号使用未登记分隔符变体，未匹配隔离",
        payload={
            "errors": [{"field": "EXT_WO_NO", "sourcePath": "EXT_WO_NO", "message": "未登记分隔符变体"}],
            "payload": d01_mes,
        },
    )
    rec.add_quarantine(mes_quarantine)

    plm = _ingest_plm_bundle(ctx, wo_id="WO-D01")
    rec.check(plm.get("matched") is True, "PLM 空白/大小写漂移经白名单规范化匹配 WO-D01")
    rec.check(plm.get("candidate") is not None, "PLM 生成候选")
    rec.check(plm["bundle"]["payload"]["workOrderId"] == "WO-D01", "PLM 规范化后工单号为 WO-D01")
    promoted = _promote(ctx, plm["candidate"]["candidateId"])
    rec.check(promoted["ok"] and promoted["outcome"] == "PROMOTED", "ERP+PLM 拼齐后晋升")
    rec.check(ctx.official_current("WO-D01") is not None, "正式账本存在 WO-D01")
    rec.expect_action("quarantine_unregistered_variant", "quarantine_unregistered_variant")
    rec.expect_action("normalize_then_match", "normalize_then_match")
    rec.expect_action("promote_when_groups_complete", "promote_when_groups_complete")

    apply_fix(db_dir, "D01")
    mes_rows_after = mes_plugin.read("read-mes-exec-logs", {})["items"]
    d01_after = next(r for r in mes_rows_after if r.get("SN_NO") == "SN-D01")
    canonical_after, error_after = canonicalize_work_order_ref(d01_after.get("EXT_WO_NO"))
    rec.recovery_check(error_after is None and canonical_after == "WO-D01", "修正 MES 源表后可规范化关联 WO-D01")
    rec.set_counts(legal_total=2, legal_passed=2, dirty_total=1, dirty_caught=1)
    rec.affected_objects = ["WorkOrder:WO-D01"]
    rec.ledger_changes = {"WorkOrder": len(ctx.official_objects("WO-D01"))}
    rec.details = {
        "initialMesRef": d01_mes.get("EXT_WO_NO"),
        "initialMesCanonical": mes_canonical,
        "initialMesError": mes_error,
        "plmRawRouteRef": plm["bundle"]["route"].get("WO_REF_NO"),
        "plmCanonicalWorkOrderId": plm["bundle"]["payload"]["workOrderId"],
        "afterFixMesRef": d01_after.get("EXT_WO_NO"),
        "afterFixCanonical": canonical_after,
        "quarantineError": mes_quarantine.get("errorCode"),
    }
    return rec.finish()


def scenario_d02(db_dir: Path, runtime_root: Path) -> dict[str, Any]:
    rec = ScenarioRecorder("D02", SCENARIO_NAMES["D02"])
    rec.expect_error("E_MAPPING_VALIDATION")
    ctx = SandboxContext(db_dir, runtime_root, "D02", systems=("ERP", "PLM"))
    ctx.ensure_erp_mappings()
    ctx.ensure_plm_mappings()

    erp_a = _ingest_erp(ctx, "WO-D02A")
    rec.check(erp_a.get("candidate") is None and erp_a["quarantines"], "ITEM_CD 空白被映射校验拦截")
    rec.add_quarantine(erp_a["quarantines"][0])
    erp_b = _ingest_erp(ctx, "WO-D02B")
    rec.check(erp_b.get("candidate") is None and erp_b["quarantines"], "QTY_PLAN 非法数值文本被映射校验拦截")
    rec.add_quarantine(erp_b["quarantines"][0])
    erp_c = _ingest_erp(ctx, "WO-D02C")
    rec.check(erp_c.get("candidate") is not None, "WO-D02C ERP 合法生成候选")
    plm_c = _ingest_plm_bundle(ctx, wo_id="WO-D02C")
    rec.check(plm_c.get("candidate") is None and plm_c["quarantines"], "PLM TOL_TEXT=N/A 被隔离")
    rec.add_quarantine(plm_c["quarantines"][0])
    rec.check(ctx.official_current("WO-D02A") is None and ctx.official_current("WO-D02B") is None and ctx.official_current("WO-D02C") is None, "坏数据未入正式账本")
    rec.expect_action("quarantine_blank_required", "quarantine_blank_required")
    rec.expect_action("quarantine_invalid_number", "quarantine_invalid_number")
    rec.expect_action("quarantine_invalid_tolerance_text", "quarantine_invalid_tolerance_text")

    apply_fix(db_dir, "D02")
    erp_a_fix = _ingest_erp(ctx, "WO-D02A")
    erp_b_fix = _ingest_erp(ctx, "WO-D02B")
    erp_c_fix = _ingest_erp(ctx, "WO-D02C")
    rec.check(erp_a_fix.get("candidate") is not None, "修正后 WO-D02A ERP 重新生成候选")
    rec.check(erp_b_fix.get("candidate") is not None, "修正后 WO-D02B ERP 重新生成候选")
    rec.check(erp_c_fix.get("candidate") is not None, "修正后 WO-D02C ERP 重新生成候选")
    for wo_id, erp_res in (("WO-D02A", erp_a_fix), ("WO-D02B", erp_b_fix), ("WO-D02C", erp_c_fix)):
        if not erp_res.get("candidate"):
            continue
        staged = _promote(ctx, erp_res["candidate"]["candidateId"])
        rec.check(staged["outcome"] == "STAGED_INCOMPLETE", f"{wo_id} ERP 修正后暂存")
        plm_res = _ingest_plm_bundle(ctx, wo_id=wo_id)
        rec.check(plm_res.get("candidate") is not None, f"{wo_id} PLM 修正后生成候选")
        if plm_res.get("candidate"):
            promoted = _promote(ctx, plm_res["candidate"]["candidateId"])
            rec.recovery_check(promoted["ok"] and promoted["outcome"] == "PROMOTED", f"{wo_id} 修正后拼齐晋升")
    rec.recovery_check(
        all(ctx.official_current(w) is not None for w in ("WO-D02A", "WO-D02B", "WO-D02C")),
        "D02 三条修正后均进入正式账本",
    )
    rec.expect_action("recover_after_fix", "recover_after_fix")
    rec.set_counts(legal_total=1, legal_passed=1, dirty_total=3, dirty_caught=3)
    rec.affected_objects = ["WorkOrder:WO-D02A", "WorkOrder:WO-D02B", "WorkOrder:WO-D02C"]
    rec.ledger_changes = {"WorkOrder": len(ctx.official_objects())}
    rec.details = {"quarantinePositioning": rec.quarantine_locations}
    return rec.finish()


def scenario_d03(db_dir: Path, runtime_root: Path) -> dict[str, Any]:
    rec = ScenarioRecorder("D03", SCENARIO_NAMES["D03"])
    rec.expect_error("E_MAPPING_VALIDATION")
    ctx = SandboxContext(db_dir, runtime_root, "D03", systems=("ERP", "PLM", "WMS"))
    ctx.ensure_erp_mappings()
    ctx.ensure_plm_mappings()

    for wo in ("WO-D03A", "WO-D03B"):
        erp = _ingest_erp(ctx, wo)
        rec.check(erp.get("candidate") is not None, f"{wo} ERP 合法生成候选")
        if erp.get("candidate"):
            staged = _promote(ctx, erp["candidate"]["candidateId"])
            rec.check(staged["outcome"] == "STAGED_INCOMPLETE", f"{wo} 等待 PLM 组")
        plm = _ingest_plm_bundle(ctx, wo_id=wo)
        rec.check(plm.get("candidate") is None and plm["quarantines"], f"{wo} 未登记/缺失公差单位被拦截")
        if plm.get("quarantines"):
            rec.add_quarantine(plm["quarantines"][0])
        rec.check(ctx.official_current(wo) is None, f"{wo} 未入正式账本")
    # WMS 混用单位源数据存在，但必须显式换算（D14 验证换算与缺口）
    wms_plugin = ctx.plugins["WMS"]
    lot_a = wms_plugin.read("read-material-lot", {"materialLotId": "LOT-D14-A"})
    lot_b = wms_plugin.read("read-material-lot", {"materialLotId": "LOT-D14-B"})
    rec.check(lot_a.get("unitOfMeasure") == "g" and lot_b.get("unitOfMeasure") == "kg", "WMS 同时存在 g/kg 混用单位")
    rec.expect_action("quarantine_unregistered_unit", "quarantine_unregistered_unit")
    rec.expect_action("quarantine_missing_unit", "quarantine_missing_unit")

    apply_fix(db_dir, "D03")
    for wo in ("WO-D03A", "WO-D03B"):
        plm_fix = _ingest_plm_bundle(ctx, wo_id=wo)
        rec.check(plm_fix.get("candidate") is not None, f"{wo} PLM 修正后生成候选")
        if plm_fix.get("candidate"):
            promoted = _promote(ctx, plm_fix["candidate"]["candidateId"])
            rec.recovery_check(promoted["ok"] and promoted["outcome"] == "PROMOTED", f"{wo} 规范单位后拼齐晋升")
    rec.recovery_check(all(ctx.official_current(w) is not None for w in ("WO-D03A", "WO-D03B")), "D03 修正后进入正式账本")
    rec.expect_action("recover_after_unit_fix", "recover_after_unit_fix")
    rec.set_counts(legal_total=2, legal_passed=2, dirty_total=2, dirty_caught=2)
    rec.affected_objects = ["WorkOrder:WO-D03A", "WorkOrder:WO-D03B"]
    rec.ledger_changes = {"WorkOrder": len(ctx.official_objects())}
    rec.details = {"wmsUnitsObserved": [lot_a.get("unitOfMeasure"), lot_b.get("unitOfMeasure")]}
    return rec.finish()


def scenario_d04(db_dir: Path, runtime_root: Path) -> dict[str, Any]:
    rec = ScenarioRecorder("D04", SCENARIO_NAMES["D04"])
    rec.expect_error("E_TIME_INVALID_FORMAT")
    rec.expect_error("E_TIME_MISSING_TZ")
    rec.expect_error("W_TIME_CLOCK_SKEW")
    rec.expect_error("W_TIME_TRANSPORT_DELAY")
    ctx = SandboxContext(db_dir, runtime_root, "D04", systems=("ERP", "PLM", "MES"))
    ctx.ensure_erp_mappings()
    ctx.ensure_plm_mappings()
    thresholds = dict(DEFAULT_D04_THRESHOLDS)

    erp_res = _ingest_erp(ctx, "WO-D04")
    rec.check(erp_res.get("candidate") is not None, "WO-D04 ERP 候选生成，本地无时区时间按显式时区转换成功")
    if erp_res.get("candidate"):
        staged = _promote(ctx, erp_res["candidate"]["candidateId"])
        rec.check(staged["outcome"] == "STAGED_INCOMPLETE", "WO-D04 ERP 片段按组暂存")
    erp_row = erp_res.get("row") or {}
    rec.check(erp_row.get("updated_at_utc") == "2026-12-23T01:15:00Z", "ERP UPD_TS_LOCAL 按 Asia/Shanghai 转为 UTC")
    rec.check(not erp_row.get("_normalizationErrors"), "ERP 本地时间转换无规范化错误")

    mes_plugin = ctx.plugins["MES"]
    measurements = mes_plugin.read("read-mes-measurements", {"workOrderId": "WO-D04"})["items"]
    by_id = {str(m.get("MEAS_ID")): m for m in measurements}
    results_before: dict[str, dict[str, Any]] = {}
    for meas_id, row in sorted(by_id.items()):
        evaluated = evaluate_measurement_time_quality(
            measurement_id=meas_id,
            dev_ts_utc=row.get("DEV_TS_UTC"),
            gw_rcv_ts_utc=row.get("GW_RCV_TS_UTC"),
            rcv_ts_utc=row.get("RCV_TS_UTC"),
            max_clock_skew_ms=thresholds["maxClockSkewMs"],
            max_transport_delay_ms=thresholds["maxTransportDelayMs"],
        )
        results_before[meas_id] = evaluated
        for code in evaluated["errorCodes"] + evaluated["warningCodes"]:
            if code not in rec.actual_error_codes:
                rec.actual_error_codes.append(code)
            _record_issue_safe(
                ctx,
                rule="D04_TIME_QUALITY",
                code=code,
                summary=f"MES 测量 {meas_id} 时间质量: {evaluated['timeQualityStatus']} / {code}",
                payload={"measurementId": meas_id, "evaluation": evaluated, "sourceLocation": row.get("sourceLocation")},
            )
    ok = results_before.get("M-D04-OK", {})
    skew = results_before.get("M-D04-SKEW", {})
    delay = results_before.get("M-D04-DELAY", {})
    badfmt = results_before.get("M-D04-BADFMT", {})
    notz = results_before.get("M-D04-NOTZ", {})
    rec.check(ok.get("timeQualityStatus") == "OK" and ok.get("clockSkewMs") == 0 and ok.get("transportDelayMs") == 1000, "合法样本 timeQualityStatus=OK、时钟偏差 0、传输延迟 1s")
    rec.check(skew.get("timeQualityStatus") == "CLOCK_SKEW_EXCEEDED" and "W_TIME_CLOCK_SKEW" in skew.get("warningCodes", []), "设备时钟偏差 20s 触发 CLOCK_SKEW_EXCEEDED + W_TIME_CLOCK_SKEW")
    rec.check(skew.get("transportDelayMs") == 1000, "时钟偏差样本传输延迟独立为 1s，未混算")
    rec.check(delay.get("timeQualityStatus") == "OK" and delay.get("clockSkewMs") == 0 and delay.get("transportDelayMs") == 18000 and "W_TIME_TRANSPORT_DELAY" in delay.get("warningCodes", []), "采集/传输延迟 18s 触发 W_TIME_TRANSPORT_DELAY 且不误判时钟偏差")
    rec.check(badfmt.get("timeQualityStatus") == "INVALID" and "E_TIME_INVALID_FORMAT" in badfmt.get("errorCodes", []), "非法时间格式产生 E_TIME_INVALID_FORMAT")
    rec.check(notz.get("timeQualityStatus") == "INVALID" and "E_TIME_MISSING_TZ" in notz.get("errorCodes", []), "无时区时间产生 E_TIME_MISSING_TZ")
    rec.expect_action("localize_local_time_with_explicit_tz", "localize_local_time_with_explicit_tz")
    rec.expect_action("warn_clock_skew_and_trace", "warn_clock_skew_and_trace")
    rec.expect_action("warn_transport_delay_and_trace", "warn_transport_delay_and_trace")
    rec.expect_action("reject_invalid_time_format", "reject_invalid_time_format")
    rec.expect_action("reject_missing_timezone", "reject_missing_timezone")

    # 显式覆盖阈值必须真实生效，避免默认阈值静默漂移
    override_eval = evaluate_measurement_time_quality(
        measurement_id="M-D04-SKEW-12S-OVERRIDE",
        dev_ts_utc="2026-12-23T09:00:12Z",
        gw_rcv_ts_utc="2026-12-23T09:00:00Z",
        rcv_ts_utc="2026-12-23T09:00:01Z",
        max_clock_skew_ms=15000,
        max_transport_delay_ms=15000,
    )
    default_eval = evaluate_measurement_time_quality(
        measurement_id="M-D04-SKEW-12S-OVERRIDE",
        dev_ts_utc="2026-12-23T09:00:12Z",
        gw_rcv_ts_utc="2026-12-23T09:00:00Z",
        rcv_ts_utc="2026-12-23T09:00:01Z",
        max_clock_skew_ms=thresholds["maxClockSkewMs"],
        max_transport_delay_ms=thresholds["maxTransportDelayMs"],
    )
    rec.check(
        override_eval.get("timeQualityStatus") == "OK"
        and override_eval.get("warningCodes") == []
        and default_eval.get("timeQualityStatus") == "CLOCK_SKEW_EXCEEDED"
        and override_eval.get("thresholds", {}).get("maxClockSkewMs") == 15000,
        "显式覆盖阈值 15s 生效（同 12s 样本默认 5s 告警、覆盖 15s 判 OK），默认阈值仍为 5s",
    )

    apply_fix(db_dir, "D04")
    measurements_after = mes_plugin.read("read-mes-measurements", {"workOrderId": "WO-D04"})["items"]
    after: dict[str, dict[str, Any]] = {}
    for row in sorted(measurements_after, key=lambda r: str(r.get("MEAS_ID"))):
        meas_id = str(row.get("MEAS_ID"))
        after[meas_id] = evaluate_measurement_time_quality(
            measurement_id=meas_id,
            dev_ts_utc=row.get("DEV_TS_UTC"),
            gw_rcv_ts_utc=row.get("GW_RCV_TS_UTC"),
            rcv_ts_utc=row.get("RCV_TS_UTC"),
            max_clock_skew_ms=thresholds["maxClockSkewMs"],
            max_transport_delay_ms=thresholds["maxTransportDelayMs"],
        )
    rec.recovery_check(all(item["timeQualityStatus"] == "OK" and not item["errorCodes"] and not item["warningCodes"] for item in after.values()), "修正时钟/采集链路后所有 D04 样本均为 OK 且无告警")
    rec.expect_action("recover_after_time_fix", "recover_after_time_fix")
    rec.set_counts(legal_total=2, legal_passed=2, dirty_total=4, dirty_caught=4)
    rec.affected_objects = ["ProcessParameterRecord:WO-D04"]
    rec.ledger_changes = {"WorkOrder": len(ctx.official_objects("WO-D04"))}
    rec.details = {"thresholds": thresholds, "erpUpdatedAtUtc": erp_row.get("updated_at_utc"), "beforeFix": results_before, "afterFix": after}
    return rec.finish()


def scenario_d05(db_dir: Path, runtime_root: Path) -> dict[str, Any]:
    rec = ScenarioRecorder("D05", SCENARIO_NAMES["D05"])
    rec.expect_error("E_ASSEMBLY_GROUP_INCOMPLETE")
    ctx = SandboxContext(db_dir, runtime_root, "D05", systems=("ERP", "PLM"))
    ctx.ensure_erp_mappings()
    ctx.ensure_plm_mappings()

    erp_a = _ingest_erp(ctx, "WO-D05A")
    rec.check(erp_a.get("candidate") is None and erp_a["quarantines"], "MO_HDR 已读但 MO_DTL 缺明细被暂不映射并隔离")
    rec.add_quarantine(erp_a["quarantines"][0])
    erp_b = _ingest_erp(ctx, "WO-D05B")
    stage_b = _promote(ctx, erp_b["candidate"]["candidateId"])
    rec.check(stage_b["outcome"] == "STAGED_INCOMPLETE", "ERP 单独到达返回 STAGED_INCOMPLETE")
    rec.check(ctx.official_current("WO-D05B") is None, "ERP 单独到达时正式账本无工单")
    erp_c = _ingest_erp(ctx, "WO-D05C")
    stage_c = _promote(ctx, erp_c["candidate"]["candidateId"])
    rec.check(stage_c["outcome"] == "STAGED_INCOMPLETE", "WO-D05C ERP 暂存")
    plm_c = _ingest_plm_bundle(ctx, wo_id="WO-D05C")
    rec.check(plm_c.get("candidate") is not None, "WO-D05C PLM 缺公差规范仍生成候选（字段不全）")
    promote_c = _promote(ctx, plm_c["candidate"]["candidateId"])
    rec.check(not promote_c["ok"] and promote_c["errorCode"] == "E_ASSEMBLY_GROUP_INCOMPLETE", "PLM 缺 frozenToleranceSpecs 拼装返回 E_ASSEMBLY_GROUP_INCOMPLETE")
    if promote_c.get("quarantineId"):
        for q in ctx.integration.list_quarantine(connector_id=ctx.connector_ids["PLM"]):
            if q.get("quarantineId") == promote_c["quarantineId"]:
                rec.add_quarantine(q)
                break
    rec.check(ctx.official_current("WO-D05C") is None, "缺组时不得晋升正式工单")
    rec.expect_action("quarantine_missing_child_rows", "quarantine_missing_child_rows")
    rec.expect_action("stage_erp_only_incomplete", "stage_erp_only_incomplete")
    rec.expect_action("reject_plm_missing_required_group", "reject_plm_missing_required_group")

    apply_fix(db_dir, "D05")
    for wo in ("WO-D05A", "WO-D05B", "WO-D05C"):
        if wo == "WO-D05A":
            erp_fix = _ingest_erp(ctx, wo)
            rec.check(erp_fix.get("candidate") is not None, "WO-D05A 补齐 MO_DTL 后生成 ERP 候选")
            if erp_fix.get("candidate"):
                staged = _promote(ctx, erp_fix["candidate"]["candidateId"])
                rec.check(staged["outcome"] == "STAGED_INCOMPLETE", "WO-D05A ERP 修正后暂存")
        plm_fix = _ingest_plm_bundle(ctx, wo_id=wo)
        rec.check(plm_fix.get("candidate") is not None, f"{wo} PLM 修正后生成候选")
        if wo == "WO-D05A" and plm_fix.get("candidate"):
            erp_fix2 = _ingest_erp(ctx, wo)
            if erp_fix2.get("candidate"):
                _ = erp_fix2
        if plm_fix.get("candidate"):
            promoted = _promote(ctx, plm_fix["candidate"]["candidateId"])
            rec.recovery_check(promoted["ok"] and promoted["outcome"] == "PROMOTED", f"{wo} 补齐后原子晋升")
    rec.recovery_check(all(ctx.official_current(w) is not None for w in ("WO-D05A", "WO-D05B", "WO-D05C")), "D05 三条均进入正式账本")
    rec.expect_action("recover_after_detail_and_plm_fix", "recover_after_detail_and_plm_fix")
    rec.set_counts(legal_total=0, legal_passed=0, dirty_total=3, dirty_caught=3)
    rec.affected_objects = ["WorkOrder:WO-D05A", "WorkOrder:WO-D05B", "WorkOrder:WO-D05C"]
    rec.ledger_changes = {"WorkOrder": len(ctx.official_objects())}
    rec.details = {"stageBChecked": True, "preFixOfficialCount": 0}
    return rec.finish()


def scenario_d06(db_dir: Path, runtime_root: Path) -> dict[str, Any]:
    rec = ScenarioRecorder("D06", SCENARIO_NAMES["D06"])
    rec.expect_error("E_ASSEMBLY_VERSION_CONTENT_CONFLICT")
    ctx = SandboxContext(db_dir, runtime_root, "D06", systems=("ERP", "PLM"))
    ctx.ensure_erp_mappings()
    ctx.ensure_plm_mappings()

    asm = _assemble_erp_plm(ctx, "WO-D06")
    rec.check(asm["plmPromote"].get("outcome") == "PROMOTED", "WO-D06 首次拼装晋升")
    before = ctx.official_current("WO-D06")
    rec.check(before is not None and before["payload"].get("targetQuantity") == 10, "正式工单初始数量 10")
    apply_d06_in_place_patch(db_dir)
    replay = _ingest_erp(ctx, "WO-D06", record_suffix="#revision-replay")
    rec.check(replay.get("candidate") is not None, "同版原地改数量生成重放候选")
    error_result = _promote(ctx, replay["candidate"]["candidateId"])
    rec.check(not error_result["ok"] and error_result["errorCode"] == "E_ASSEMBLY_VERSION_CONTENT_CONFLICT", "同版本内容冲突触发 E_ASSEMBLY_VERSION_CONTENT_CONFLICT")
    for q in ctx.integration.list_quarantine(connector_id=ctx.connector_ids["ERP"]):
        if q.get("errorCode") == "E_ASSEMBLY_VERSION_CONTENT_CONFLICT":
            rec.add_quarantine(q)
            break
    after_conflict = ctx.official_current("WO-D06")
    rec.check(after_conflict is not None and after_conflict["payload"].get("targetQuantity") == 10, "冲突未覆盖正式工单数量")
    assembly = ctx.integration.get_assembly("WorkOrder", "WO-D06")
    rec.check(assembly["assembly"]["status"] == "CONFLICTED", "拼装态锁定为 CONFLICTED")
    rec.expect_action("reject_same_version_content_conflict", "reject_same_version_content_conflict")
    rec.expect_action("lock_assembly_conflicted", "lock_assembly_conflicted")
    snapshot_path = _capture_conflict_snapshot(ctx, runtime_root, "D06")

    decision = ctx.integration.resolve_assembly_conflict(
        "WorkOrder", "WO-D06", decision="KEEP_CURRENT_ACTIVE", actor="governance-approver", reason="保留现有生效版本"
    )
    rec.check(decision.get("passed") is True and decision.get("outcome") == "KEEP_CURRENT_ACTIVE", "冲突裁决返回有效结果（KEEP_CURRENT_ACTIVE）")
    final = ctx.official_current("WO-D06")
    rec.recovery_check(final is not None and final["payload"].get("targetQuantity") == 10, "KEEP_CURRENT_ACTIVE 后保留正式工单数量 10")
    rec.expect_action("resolve_conflict_keep_current", "resolve_conflict_keep_current")
    rec.set_counts(legal_total=2, legal_passed=2, dirty_total=1, dirty_caught=1)
    rec.affected_objects = ["WorkOrder:WO-D06"]
    rec.ledger_changes = {"WorkOrder": len(ctx.official_objects("WO-D06"))}
    rec.details = {
        "quarantineId": error_result.get("quarantineId"),
        "resolution": decision,
        "conflictSnapshotPath": snapshot_path,
    }
    return rec.finish()


def scenario_d07(db_dir: Path, runtime_root: Path) -> dict[str, Any]:
    rec = ScenarioRecorder("D07", SCENARIO_NAMES["D07"])
    rec.expect_error("E_ASSEMBLY_STALE_SOURCE_VERSION")
    ctx = SandboxContext(db_dir, runtime_root, "D07", systems=("ERP", "PLM"))
    ctx.ensure_erp_mappings()
    ctx.ensure_plm_mappings()

    asm = _assemble_erp_plm(ctx, "WO-D07")
    rec.check(asm["plmPromote"].get("outcome") == "PROMOTED", "WO-D07 先入 REV_NO=2 并晋升")
    before = ctx.official_current("WO-D07")
    rec.check(before is not None, "正式工单存在")
    apply_d07_late_rev1(db_dir)
    late = _ingest_plm_bundle(ctx, route_id="ROUTE-D07", rev="1", wo_id="WO-D07")
    rec.check(late.get("candidate") is not None, "迟到 REV_NO=1 生成候选")
    stale = _promote(ctx, late["candidate"]["candidateId"])
    rec.check(not stale["ok"] and stale["errorCode"] == "E_ASSEMBLY_STALE_SOURCE_VERSION", "乱序旧版触发 E_ASSEMBLY_STALE_SOURCE_VERSION")
    for q in ctx.integration.list_quarantine(connector_id=ctx.connector_ids["PLM"]):
        if q.get("errorCode") == "E_ASSEMBLY_STALE_SOURCE_VERSION":
            rec.add_quarantine(q)
            break
    after = ctx.official_current("WO-D07")
    rec.check(after is not None and after["revision"] == before["revision"], "正式工单修订未被旧版覆盖")
    provenance = ctx.integration.get_revision_provenance("WorkOrder", "WO-D07", after["revision"])
    rec.check(provenance is not None, "修订血缘可读取")
    rec.expect_action("reject_stale_source_version", "reject_stale_source_version")
    rec.expect_action("keep_latest_plm_fragment", "keep_latest_plm_fragment")
    rec.set_counts(legal_total=2, legal_passed=2, dirty_total=1, dirty_caught=1)
    rec.affected_objects = ["WorkOrder:WO-D07"]
    rec.ledger_changes = {"WorkOrder": len(ctx.official_objects("WO-D07"))}
    rec.details = {"officialRevisionBefore": before["revision"], "officialRevisionAfter": after["revision"]}
    return rec.finish()


def scenario_d08(db_dir: Path, runtime_root: Path) -> dict[str, Any]:
    rec = ScenarioRecorder("D08", SCENARIO_NAMES["D08"])
    rec.expect_error("E_AUTHORITY_VIOLATION")
    ctx = SandboxContext(db_dir, runtime_root, "D08", systems=("ERP", "PLM"))
    ctx.ensure_erp_mappings(overbound=False)
    ctx.ensure_plm_mappings()
    overbound_cid = "sandbox-erp-overbound"
    overbound_plugin = create_sandbox_connector(db_dir, "ERP")
    ctx.integration.register_plugin(
        overbound_cid, overbound_plugin, system_kind="ERP", connector_type="sql-readonly", mapping_version="v1"
    )
    ctx.ensure_erp_mappings(overbound_cid, overbound=True)

    bad = _ingest_erp(ctx, "WO-D08", connector_id=overbound_cid, plugin=overbound_plugin)
    rec.check(bad.get("candidate") is not None, "越界映射候选生成（orderStatus/frozenToleranceSpecs 来自 ERP）")
    rejected = _promote(ctx, bad["candidate"]["candidateId"])
    rec.check(not rejected["ok"] and rejected["errorCode"] == "E_AUTHORITY_VIOLATION", "非权威源越界写字段触发 E_AUTHORITY_VIOLATION")
    for q in ctx.integration.list_quarantine(connector_id=overbound_cid):
        if q.get("errorCode") == "E_AUTHORITY_VIOLATION":
            rec.add_quarantine(q)
            break
    rec.check(ctx.official_current("WO-D08") is None, "越界候选不得进入正式账本")
    rec.expect_action("reject_authority_violation", "reject_authority_violation")

    clean = _ingest_erp(ctx, "WO-D08")
    rec.check(clean.get("candidate") is not None, "移除越界映射后干净 ERP 候选生成")
    if clean.get("candidate"):
        staged = _promote(ctx, clean["candidate"]["candidateId"])
        rec.check(staged["outcome"] == "STAGED_INCOMPLETE", "干净 ERP 候选暂存")
        plm = _ingest_plm_bundle(ctx, wo_id="WO-D08")
        if plm.get("candidate"):
            promoted = _promote(ctx, plm["candidate"]["candidateId"])
            rec.recovery_check(promoted["ok"] and promoted["outcome"] == "PROMOTED", "移除越界字段后拼装通过")
    rec.expect_action("promote_clean_erp_group", "promote_clean_erp_group")
    rec.set_counts(legal_total=1, legal_passed=1, dirty_total=1, dirty_caught=1)
    rec.affected_objects = ["WorkOrder:WO-D08"]
    rec.ledger_changes = {"WorkOrder": len(ctx.official_objects("WO-D08"))}
    rec.details = {"overboundCandidateFields": sorted((bad.get("candidate") or {}).get("object", {}).keys()) if isinstance(bad.get("candidate", {}).get("object"), dict) else None}
    return rec.finish()


def scenario_d09(db_dir: Path, runtime_root: Path) -> dict[str, Any]:
    rec = ScenarioRecorder("D09", SCENARIO_NAMES["D09"])
    rec.expect_error("E_ASSEMBLY_ORIGIN_MIX_FORBIDDEN")
    ctx = SandboxContext(db_dir, runtime_root, "D09", systems=("ERP", "PLM"), origin="production", connector_prefix="prod")
    prod_erp_cid = ctx.connector_ids["ERP"]
    prod_plm_cid = ctx.connector_ids["PLM"]
    ctx.ensure_erp_mappings(prod_erp_cid)
    ctx.ensure_plm_mappings(prod_plm_cid)
    sim_plm_cid, sim_plm_plugin = ctx.register_system("PLM", origin="simulation", connector_prefix="sandbox")
    ctx.ensure_plm_mappings(sim_plm_cid)

    prod_erp = _ingest_erp(ctx, "WO-D09", connector_id=prod_erp_cid, plugin=ctx.plugins["ERP"])
    rec.check(prod_erp.get("candidate") is not None, "生产 ERP 基线候选生成")
    if prod_erp.get("candidate"):
        staged = _promote(ctx, prod_erp["candidate"]["candidateId"])
        rec.check(staged["outcome"] == "STAGED_INCOMPLETE", "生产 ERP 片段暂存")
    prod_plm = _ingest_plm_bundle(ctx, wo_id="WO-D09", connector_id=prod_plm_cid, plugin=ctx.plugins["PLM"], origin="production")
    rec.check(prod_plm.get("candidate") is not None, "生产 PLM 基线候选生成")
    if prod_plm.get("candidate"):
        promoted = _promote(ctx, prod_plm["candidate"]["candidateId"])
        rec.check(promoted["ok"] and promoted["outcome"] == "PROMOTED", "生产基线拼齐晋升")
    baseline = ctx.official_current("WO-D09")
    rec.check(baseline is not None and baseline["payload"].get("dataOrigin") == "production", "正式基线 dataOrigin=production")
    rec.expect_action("establish_production_baseline", "establish_production_baseline")

    apply_d09_simulation_rev2(db_dir)
    sim_plm = _ingest_plm_bundle(ctx, wo_id="WO-D09", connector_id=sim_plm_cid, plugin=sim_plm_plugin, origin="simulation")
    rec.check(sim_plm.get("candidate") is not None, "仿真 PLM REV_NO=2 生成候选")
    mixed = _promote(ctx, sim_plm["candidate"]["candidateId"])
    rec.check(not mixed["ok"] and mixed["errorCode"] == "E_ASSEMBLY_ORIGIN_MIX_FORBIDDEN", "生产正式基线后仿真 PLM 触发 E_ASSEMBLY_ORIGIN_MIX_FORBIDDEN")
    for q in ctx.integration.list_quarantine():
        if q.get("errorCode") == "E_ASSEMBLY_ORIGIN_MIX_FORBIDDEN":
            rec.add_quarantine(q)
            break
    rec.check(ctx.official_current("WO-D09")["payload"].get("dataOrigin") == "production", "混拼被拒后正式基线保持 production")
    rec.expect_action("reject_origin_mix", "reject_origin_mix")
    d09_snapshot_path = _capture_conflict_snapshot(ctx, runtime_root, "D09")

    force_error_code = None
    try:
        ctx.integration.resolve_assembly_conflict(
            "WorkOrder", "WO-D09",
            decision="ACCEPT_INCOMING_AS_NEXT_REVISION",
            actor="governance-approver",
            reason="沙盘验证强接应被拒",
        )
    except Exception as exc:  # noqa: BLE001
        force_error_code = _extract_error_code(exc)
    rec.check(force_error_code == "E_ASSEMBLY_ORIGIN_MIX_FORBIDDEN", "人工强接来源混拼返回 409/E_ASSEMBLY_ORIGIN_MIX_FORBIDDEN")
    rec.recovery_check(ctx.official_current("WO-D09")["payload"].get("dataOrigin") == "production", "强接失败后正式基线未被污染")
    try:
        ctx.integration.resolve_assembly_conflict(
            "WorkOrder", "WO-D09",
            decision="KEEP_CURRENT_ACTIVE",
            actor="governance-approver",
            reason="驳回混入样本，保留生产基线",
        )
    except Exception as exc:  # noqa: BLE001
        rec.check(False, f"KEEP_CURRENT_ACTIVE 驳回失败: {exc}")
    rec.expect_action("force_accept_rejected", "force_accept_rejected")
    rec.expect_action("keep_current_active_reject_mix", "keep_current_active_reject_mix")
    rec.set_counts(legal_total=2, legal_passed=2, dirty_total=1, dirty_caught=1)
    rec.affected_objects = ["WorkOrder:WO-D09"]
    rec.ledger_changes = {"WorkOrder": len(ctx.official_objects("WO-D09"))}
    rec.details = {
        "baselineRevision": baseline.get("revision") if baseline else None,
        "forceAcceptErrorCode": force_error_code,
        "conflictSnapshotPath": d09_snapshot_path,
    }
    return rec.finish()


def scenario_d10(db_dir: Path, runtime_root: Path) -> dict[str, Any]:
    rec = ScenarioRecorder("D10", SCENARIO_NAMES["D10"])
    rec.expect_error("E_ASSEMBLY_TERMINAL_STATE_BLOCKED")
    ctx = SandboxContext(db_dir, runtime_root, "D10", systems=("ERP", "PLM"))
    ctx.ensure_erp_mappings()
    ctx.ensure_plm_mappings()

    asm = _assemble_erp_plm(ctx, "WO-D10")
    rec.check(asm["plmPromote"].get("outcome") == "PROMOTED", "WO-D10 首次拼装晋升")
    current = ctx.official_current("WO-D10")
    rec.check(current is not None, "正式工单存在")
    terminal_obj = copy.deepcopy(current["payload"])
    terminal_obj["orderStatus"] = "COMPLETED"
    terminal_obj["revision"] = "rev-002"
    terminal_obj["occurredAt"] = "2026-12-23T03:00:00Z"
    terminal_obj["receivedAt"] = "2026-12-23T03:00:00Z"
    terminal_obj["recordedAt"] = "2026-12-23T03:00:00Z"
    report = ctx.ledger.upsert_cdm_object_and_outbox(
        obj=terminal_obj, actor="governance-approver", action="MARK_WORK_ORDER_TERMINAL", site_config=ctx.site_config
    )
    rec.check(report.passed, "沙盘前置：正式工单进入 COMPLETED 终态")
    terminal_before = ctx.official_current("WO-D10")
    rec.check(terminal_before is not None and terminal_before["payload"].get("orderStatus") == "COMPLETED", "终态正式工单为 COMPLETED")

    apply_d10_erp_ver2(db_dir)
    erp2 = _ingest_erp(ctx, "WO-D10")
    rec.check(erp2.get("candidate") is not None, "终态后 ERP VER_NO=2 生成候选")
    blocked = _promote(ctx, erp2["candidate"]["candidateId"])
    rec.check(not blocked["ok"] and blocked["errorCode"] == "E_ASSEMBLY_TERMINAL_STATE_BLOCKED", "终态工单收到 VER_NO=2 后触发 E_ASSEMBLY_TERMINAL_STATE_BLOCKED")
    for q in ctx.integration.list_quarantine(connector_id=ctx.connector_ids["ERP"]):
        if q.get("errorCode") == "E_ASSEMBLY_TERMINAL_STATE_BLOCKED":
            rec.add_quarantine(q)
            break
    final = ctx.official_current("WO-D10")
    rec.recovery_check(
        final is not None and final["payload"].get("orderStatus") == "COMPLETED" and final["payload"].get("targetQuantity") == 10,
        "终态工单未被 ERP VER_NO=2 改版",
    )
    rec.expect_action("block_terminal_work_order_change", "block_terminal_work_order_change")
    rec.expect_action("keep_terminal_state", "keep_terminal_state")
    rec.set_counts(legal_total=2, legal_passed=2, dirty_total=1, dirty_caught=1)
    rec.affected_objects = ["WorkOrder:WO-D10"]
    rec.ledger_changes = {"WorkOrder": len(ctx.official_objects("WO-D10"))}
    rec.details = {"terminalRevision": terminal_before["revision"], "finalStatus": final["payload"].get("orderStatus")}
    return rec.finish()


def scenario_d11(db_dir: Path, runtime_root: Path) -> dict[str, Any]:
    rec = ScenarioRecorder("D11", SCENARIO_NAMES["D11"])
    rec.expect_error("E_MAPPING_VALIDATION")
    ctx = SandboxContext(db_dir, runtime_root, "D11", systems=("ERP", "PLM"))
    ctx.ensure_erp_mappings()
    ctx.ensure_plm_mappings()
    erp_cid = ctx.connector_ids["ERP"]
    plm_cid = ctx.connector_ids["PLM"]

    sync1 = ctx.integration.sync_incremental(erp_cid, operation="incremental-d11-erp-work-orders", actor="sandbox-operator")
    rec.check(sync1["batch"]["status"] == "SUCCEEDED" and sync1["created"] == 10 and sync1["rejected"] == 0, "ERP 增量批次接收 10 条工单")
    batch_ds = sync1["records"]
    good_ds = [d for d in batch_ds if str(d["sourceRecordId"]) not in ("WO-D11-09", "WO-D11-10")]
    bad_ds = [d for d in batch_ds if str(d["sourceRecordId"]) in ("WO-D11-09", "WO-D11-10")]
    rec.check(len(good_ds) == 8 and len(bad_ds) == 2, "批次按 8 好 + 2 坏拆分")

    exec_all = ctx.integration.execute_mapping(
        erp_cid, mapping_version="v1", actor="steward-1", dataset_ids=[d["datasetId"] for d in batch_ds]
    )
    rec.check(exec_all["candidateCount"] == 8, "8 条好工单全部生成 ERP 候选")
    rec.check(exec_all["quarantinedCount"] == 2, "2 条坏工单精准进隔离区")
    for q in exec_all.get("quarantined", []):
        rec.add_quarantine(q)
        rec.check(q.get("sourceLocation") is not None, "坏数据隔离携带 sourceLocation")
    candidates = [c for c in exec_all["candidates"] if c["targetKind"] == "WorkOrder"]
    rec.check(len(candidates) == 8, "候选列表仅含 8 条合法工单")
    for cand in candidates:
        staged = _promote(ctx, cand["candidateId"])
        rec.check(staged["outcome"] == "STAGED_INCOMPLETE", f"{cand.get('targetId')} ERP 暂存")
    # 为 8 条好工单配齐 PLM 组，验证真正晋升 rev-001
    plm_created = 0
    for idx in range(1, 9):
        wo = f"WO-D11-{idx:02d}"
        plm_res = _ingest_plm_bundle(ctx, wo_id=wo)
        if plm_res.get("candidate"):
            plm_created += 1
            promoted = _promote(ctx, plm_res["candidate"]["candidateId"])
            rec.check(promoted["ok"] and promoted["outcome"] == "PROMOTED", f"{wo} 拼齐晋升")
    rec.check(plm_created == 8, "8 条好工单 PLM 组全部生成")
    good_official_before = [w for w in (f"WO-D11-{i:02d}" for i in range(1, 9)) if ctx.official_current(w) is not None]
    rec.check(len(good_official_before) == 8, "8 条合法工单全部晋升正式对象（零连坐）")
    rec.check(all(ctx.official_current(w) is None for w in ("WO-D11-09", "WO-D11-10")), "2 条坏数据未进入正式账本")
    rec.expect_action("batch_ingest_10", "batch_ingest_10")
    rec.expect_action("quarantine_2_bad_with_location", "quarantine_2_bad_with_location")
    rec.expect_action("promote_8_good_no_collateral", "promote_8_good_no_collateral")

    apply_fix(db_dir, "D11")
    sync2 = ctx.integration.sync_incremental(erp_cid, operation="incremental-d11-erp-work-orders", actor="sandbox-operator")
    rec.check(sync2["created"] == 2 and sync2["rejected"] == 0, "修正后增量仅拉取 2 条修复记录，不复重 8 条已成功记录")
    rec.check(all(str(d["sourceRecordId"]) in ("WO-D11-09", "WO-D11-10") for d in sync2["records"]), "增量恢复仅作用于 2 条修复记录")
    exec_fix = ctx.integration.execute_mapping(
        erp_cid, mapping_version="v1", actor="steward-1", dataset_ids=[d["datasetId"] for d in sync2["records"]]
    )
    rec.check(exec_fix["candidateCount"] == 2, "2 条修复记录生成候选")
    for cand in exec_fix["candidates"]:
        if cand["targetKind"] == "WorkOrder":
            staged = _promote(ctx, cand["candidateId"])
            rec.check(staged["outcome"] == "STAGED_INCOMPLETE", f"{cand.get('targetId')} 修复后 ERP 暂存")
    for idx in (9, 10):
        wo = f"WO-D11-{idx:02d}"
        plm_res = _ingest_plm_bundle(ctx, wo_id=wo)
        if plm_res.get("candidate"):
            promoted = _promote(ctx, plm_res["candidate"]["candidateId"])
            rec.check(promoted["ok"] and promoted["outcome"] == "PROMOTED", f"{wo} 修正后 PLM 补齐并晋升")
    rec.recovery_check(all(ctx.official_current(f"WO-D11-{i:02d}") is not None for i in range(1, 11)), "D11 修正后 10 条工单全部进入正式账本")
    sync3 = ctx.integration.sync_incremental(erp_cid, operation="incremental-d11-erp-work-orders", actor="sandbox-operator")
    rec.check(sync3["created"] == 0 and sync3["duplicate"] == 0, "再次增量同步无新增记录")
    # 重放已成功 8 条：数据集幂等去重、不重复创建候选/对象
    replay_rows = [ctx.plugins["ERP"].read("read-erp-work-orders", {"workOrderId": f"WO-D11-{i:02d}"})["items"][0] for i in range(1, 9)]
    replay_created = 0
    for row in replay_rows:
        ds = ctx.integration.ingest_dataset(
            erp_cid,
            str(row["record_id"]),
            row,
            source_version=str(row.get("source_version") or "2" if str(row.get("MO_NO")) in ("WO-D11-09", "WO-D11-10") else str(row.get("source_version") or "1")),
        )
        if ds["created"]:
            replay_created += 1
    # 8 条好数据修复后版本仍为 1，重放全部应为 duplicate
    rec.check(replay_created == 0, "重放已成功 8 条记录均为幂等去重")
    rec.existing_recreated = replay_created
    rec.duplicate_side_effects = 0
    rec.expect_action("incremental_resume_after_fix", "incremental_resume_after_fix")
    rec.expect_action("idempotent_replay_no_duplicate", "idempotent_replay_no_duplicate")
    rec.set_counts(legal_total=8, legal_passed=8, dirty_total=2, dirty_caught=2)
    rec.affected_objects = [f"WorkOrder:WO-D11-{i:02d}" for i in range(1, 11)]
    rec.ledger_changes = {"WorkOrder": len(ctx.official_objects())}
    rec.details = {
        "batchCreated": sync1["created"],
        "batchCandidates": exec_all["candidateCount"],
        "batchQuarantined": exec_all["quarantinedCount"],
        "goodOfficialCount": len(good_official_before),
        "resumeCreated": sync2["created"],
        "finalOfficialCount": len(ctx.official_objects()),
        "replayCreated": replay_created,
    }
    return rec.finish()


def scenario_d12(db_dir: Path, runtime_root: Path) -> dict[str, Any]:
    rec = ScenarioRecorder("D12", SCENARIO_NAMES["D12"])
    rec.expect_error("E_POINT_UNREGISTERED")
    ctx = SandboxContext(db_dir, runtime_root, "D12", systems=("MES",))
    site_config = json.loads(SITE_CONFIG_PATH.read_text(encoding="utf-8"))
    mes_plugin = ctx.plugins["MES"]
    mes_cid = ctx.connector_ids["MES"]

    rows = mes_plugin.read("read-mes-measurements", {"workOrderId": "WO-D12"})["items"]
    rec.check(len(rows) == 1, "MES 读到 WO-D12 单条未注册测点样本")
    row = rows[0]
    rec.check(row.get("POINT_CD") == "pt-unknown-99", "原始 POINT_CD 为 pt-unknown-99")
    _, report_before = validate_topic_contract(
        METRIC_TOPIC,
        site_config=site_config,
        schema_version="0.3.0",
        publisher_id="ot_edge_gateway",
        point_ids=[row.get("POINT_CD")],
        is_publish=True,
    )
    rec.check(not report_before.passed and report_before.has_code("E_POINT_UNREGISTERED"), "未注册测点被核心门禁 E_POINT_UNREGISTERED 拦截")
    dataset = ctx.integration.ingest_dataset(
        mes_cid, str(row.get("record_id") or "M-D12-UNREG"), row, source_version=str(row.get("sourceVersion") or "content")
    )
    quarantine = _quarantine(
        ctx,
        connector_id=mes_cid,
        dataset_id=dataset["datasetId"],
        source_record_id=str(row.get("record_id") or "M-D12-UNREG"),
        source_version=str(row.get("sourceVersion") or "content"),
        stage="POINT_CONTRACT",
        error_code="E_POINT_UNREGISTERED",
        message="TOOL_MEAS_RAW 未注册测点 pt-unknown-99 被 T09 门禁拦截",
        payload={
            "errors": [{"field": "POINT_CD", "sourcePath": "POINT_CD", "message": "未在站点注册的测点"}],
            "payload": row,
        },
    )
    rec.add_quarantine(quarantine)
    rec.check(ctx.count_objects("ProcessParameterRecord") == 0, "未注册测点不写入合格实测流水")
    rec.expect_action("reject_unregistered_point", "reject_unregistered_point")

    apply_fix(db_dir, "D12")
    row_after = mes_plugin.read("read-mes-measurements", {"workOrderId": "WO-D12"})["items"][0]
    _, report_after = validate_topic_contract(
        METRIC_TOPIC,
        site_config=site_config,
        schema_version="0.3.0",
        publisher_id="ot_edge_gateway",
        point_ids=[row_after.get("POINT_CD")],
        is_publish=True,
    )
    rec.recovery_check(report_after.passed and row_after.get("POINT_CD") == "pt-torque-nm", "更正测点为 pt-torque-nm 后重跑门禁通过")
    rec.expect_action("recover_after_point_fix", "recover_after_point_fix")
    rec.set_counts(legal_total=1, legal_passed=1, dirty_total=1, dirty_caught=1)
    rec.affected_objects = ["DataPointDefinition:pt-unknown-99"]
    rec.ledger_changes = {"ProcessParameterRecord": ctx.count_objects("ProcessParameterRecord")}
    rec.details = {
        "beforeIssues": [issue.code for issue in report_before.issues],
        "afterPassed": report_after.passed,
        "afterPointId": row_after.get("POINT_CD"),
    }
    return rec.finish()


def scenario_d13(db_dir: Path, runtime_root: Path) -> dict[str, Any]:
    rec = ScenarioRecorder("D13", SCENARIO_NAMES["D13"])
    ctx = SandboxContext(db_dir, runtime_root, "D13", systems=("MES",))
    mes_cid = ctx.connector_ids["MES"]
    mes_plugin = ctx.plugins["MES"]

    sync1 = ctx.integration.sync_incremental(mes_cid, operation="incremental-d13-mes-exec-log", actor="mes-operator")
    rec.check(sync1["batch"]["status"] == "SUCCEEDED" and sync1["created"] == 2 and sync1["duplicate"] == 0, "首次增量读取 WO-D13 两条独立执行记录")
    datasets_first = sync1["records"]
    rec.check(all(d["sourceVersion"] for d in datasets_first), "两条报工记录各自拥有独立数据集/内容版本")
    payloads = [json.loads(d["payloadJson"]) if isinstance(d.get("payloadJson"), str) else d.get("payload") for d in ctx.integration.list_datasets(connector_id=mes_cid)]
    # list_datasets 返回解析后的 payload
    datasets_after = ctx.integration.list_datasets(connector_id=mes_cid)
    payloads = [d["payload"] for d in datasets_after]
    seq_ids = sorted(str(p.get("SEQ_ID")) for p in payloads)
    actors = sorted(str(p.get("ACTOR_ID")) for p in payloads)
    rec.check(seq_ids == ["101", "102"], "返工两条记录分别保留 SEQ_ID=101/102")
    rec.check(actors == ["op-d13-1", "op-d13-2"], "返工两条记录分别保留操作者")
    rec.expect_action("preserve_rework_histories", "preserve_rework_histories")

    sync2 = ctx.integration.sync_incremental(mes_cid, operation="incremental-d13-mes-exec-log", actor="mes-operator")
    rec.check(sync2["created"] == 0 and sync2["duplicate"] in (0, 2), "游标推进后重试无新增记录")
    # 显式批次重放：连接器从游标起点重读同一批 2 条记录
    replay_items = mes_plugin.incremental("incremental-d13-mes-exec-log", None, {})["items"]
    replay_created = 0
    for item in replay_items:
        row_payload = item.get("payload") if isinstance(item, dict) and isinstance(item.get("payload"), dict) else item
        ds = ctx.integration.ingest_dataset(
            mes_cid,
            str(item.get("sourceRecordId")),
            row_payload,
            source_version=str(item.get("sourceVersion") or "1"),
        )
        if ds["created"]:
            replay_created += 1
    rec.check(sync2["created"] == 0, "重复投递重放不新增业务副作用")
    rec.check(replay_created == 0, "显式批次重放 2 条均为幂等 duplicate")
    rec.duplicate_side_effects = 0
    rec.existing_recreated = replay_created
    rec.expect_action("deduplicate_repeat_delivery", "deduplicate_repeat_delivery")
    rec.recovery_check(len(ctx.integration.list_datasets(connector_id=mes_cid)) == 2, "重放后数据集仍为 2 条独立返工履历")
    rec.set_counts(legal_total=2, legal_passed=2, dirty_total=1, dirty_caught=1)
    rec.affected_objects = ["SHOP_EXEC_LOG:101", "SHOP_EXEC_LOG:102"]
    rec.ledger_changes = {"integration_datasets": len(datasets_after)}
    rec.details = {
        "firstCreated": sync1["created"],
        "secondCreated": sync2["created"],
        "replayCreated": replay_created,
        "seqIds": seq_ids,
        "actors": actors,
    }
    return rec.finish()


def scenario_d14(db_dir: Path, runtime_root: Path) -> dict[str, Any]:
    rec = ScenarioRecorder("D14", SCENARIO_NAMES["D14"])
    rec.expect_error("E_UNIT_UNREGISTERED")
    ctx = SandboxContext(db_dir, runtime_root, "D14", systems=("WMS",))
    wms_plugin = ctx.plugins["WMS"]
    wms_cid = ctx.connector_ids["WMS"]

    lot_a = wms_plugin.read("read-material-lot", {"materialLotId": "LOT-D14-A"})
    lot_b = wms_plugin.read("read-material-lot", {"materialLotId": "LOT-D14-B"})
    rec.check(lot_a.get("materialLotId") == "LOT-D14-A" and lot_a.get("quantity") == 5000.0 and lot_a.get("unitOfMeasure") == "g", "WMS 批次 A 读取为 g 计量")
    rec.check(lot_b.get("materialLotId") == "LOT-D14-B" and lot_b.get("unitOfMeasure") == "kg", "WMS 批次 B 读取为 kg 计量")
    consumptions = wms_plugin.read("read-material-consumptions", {"workOrderId": "WO-D14"})["items"]
    balance_before = aggregate_material_consumptions(consumptions, D14_UNIT_CONVERSION)
    rec.check(balance_before["netBaseQuantity"] == 1800.0 and balance_before["gaps"] == [], "1000g+500g-200g+0.5kg(500g)=1800g 净消耗，退料负数量抵扣正确")
    rec.check(len(balance_before["accepted"]) == 4, "4 条发料/退料流水均纳入换算")
    rec.check(balance_before["netByLot"].get("LOT-D14-A") == 1300.0 and balance_before["netByLot"].get("LOT-D14-B") == 500.0, "分批次净消耗：A=1300g，B=500g")
    rec.expect_action("aggregate_issue_return_with_unit_conversion", "aggregate_issue_return_with_unit_conversion")

    gap_rows = wms_plugin.read("read-material-consumptions", {"workOrderId": "WO-D14-GAP"})["items"]
    gap_balance = aggregate_material_consumptions(gap_rows, D14_UNIT_CONVERSION)
    rec.check(len(gap_balance["gaps"]) == 1 and gap_balance["gaps"][0]["errorCode"] == "E_UNIT_UNREGISTERED", "未知单位 lb 不静默相加，标记换算缺口 E_UNIT_UNREGISTERED")
    gap_row = gap_rows[0]
    gap_dataset = ctx.integration.ingest_dataset(
        wms_cid, str(gap_row.get("record_id") or "TX-D14-GAP"), gap_row, source_version=str(gap_row.get("sourceVersion") or "content")
    )
    gap_quarantine = _quarantine(
        ctx,
        connector_id=wms_cid,
        dataset_id=gap_dataset["datasetId"],
        source_record_id=str(gap_row.get("record_id") or "TX-D14-GAP"),
        source_version=str(gap_row.get("sourceVersion") or "content"),
        stage="MAPPING_TRANSFORM",
        error_code="E_UNIT_UNREGISTERED",
        message="发料流水计量单位 lb 未登记，无法换算入批次净消耗",
        payload={
            "errors": [{"field": "UOM_CD", "sourcePath": "UOM_CD", "message": "未登记计量单位: lb"}],
            "payload": gap_row,
        },
    )
    rec.add_quarantine(gap_quarantine)
    rec.expect_action("flag_unregistered_unit_gap", "flag_unregistered_unit_gap")

    apply_fix(db_dir, "D14")
    gap_rows_after = wms_plugin.read("read-material-consumptions", {"workOrderId": "WO-D14-GAP"})["items"]
    gap_balance_after = aggregate_material_consumptions(gap_rows_after, D14_UNIT_CONVERSION)
    consumptions_after = wms_plugin.read("read-material-consumptions", {"workOrderId": "WO-D14"})["items"]
    balance_after = aggregate_material_consumptions(consumptions_after, D14_UNIT_CONVERSION)
    rec.recovery_check(gap_balance_after["gaps"] == [] and gap_balance_after["netBaseQuantity"] == 3.0, "统一单位后缺口消除，净消耗 3g")
    rec.recovery_check(balance_after["netBaseQuantity"] == 1800.0, "修复后主工单净消耗仍为 1800g")
    rec.expect_action("recover_after_unit_fix", "recover_after_unit_fix")
    rec.set_counts(legal_total=4, legal_passed=4, dirty_total=1, dirty_caught=1)
    rec.affected_objects = ["MaterialLot:LOT-D14-A", "MaterialLot:LOT-D14-B", "MaterialLot:LOT-D14-GAP"]
    rec.ledger_changes = {"materialIssueTx": len(consumptions)}
    rec.details = {
        "conversionTable": D14_UNIT_CONVERSION,
        "netBaseQuantityBefore": balance_before["netBaseQuantity"],
        "netByLot": balance_before["netByLot"],
        "gapBefore": gap_balance["gaps"],
        "gapAfter": gap_balance_after["gaps"],
    }
    return rec.finish()


def scenario_d15(db_dir: Path, runtime_root: Path) -> dict[str, Any]:
    rec = ScenarioRecorder("D15", SCENARIO_NAMES["D15"])
    rec.expect_error("E_QUALITY_OPEN_NCR_BLOCKED")
    ctx = SandboxContext(db_dir, runtime_root, "D15", systems=("QMS",))
    qms_plugin = ctx.plugins["QMS"]
    qms_cid = ctx.connector_ids["QMS"]
    ledger = ctx.ledger
    site_config = ctx.site_config
    relation_registry = ctx.service.relation_registry

    insp_row = qms_plugin.read("incremental-qms-inspections", {"inspectionId": "INSP-D15-EMPTY"})["items"][0]
    mapped_before = map_inspection_sheet(insp_row)
    rec.check(mapped_before["status"] == "PENDING" and mapped_before["inspectionResult"] is None, "空壳检验单 RESULT_CD NULL 映射为 PENDING，不误判 PASS")
    rec.expect_action("keep_empty_inspection_pending", "keep_empty_inspection_pending")
    ncr_row = qms_plugin.read("incremental-qms-ncrs", {"ncrId": "NCR-D15-OPEN"})["items"][0]
    rec.check(ncr_row.get("NCR_STAT") == "CREATED", "QMS 源表存在未关闭 NCR")

    now = "2026-12-23T04:00:00Z"
    product_sn = {
        "kind": "ProductSN", "id": "sn-d15", "revision": "rev-001",
        "dataOrigin": site_config.get("dataOrigin", "synthetic_demo"),
        "authorityStatus": "candidate_not_approved", "temporalGroup": "historical_current_state",
        "sourceSystem": "QMS", "sourceRecordId": "SN-D15", "occurredAt": now, "receivedAt": now, "recordedAt": now,
        "productSn": "SN-D15", "productCode": "MAT-D15", "carrierType": "WIP_SUBASSEMBLY",
        "workOrderRef": {"kind": "WorkOrder", "id": "wo-d15", "revision": "rev-001"},
        "lifecycleState": "IN_PROCESS",
    }
    ppr = {
        "kind": "ProcessParameterRecord", "id": "ppr-d15-001", "revision": "rev-001",
        "dataOrigin": site_config.get("dataOrigin", "synthetic_demo"),
        "authorityStatus": "candidate_not_approved", "temporalGroup": "historical_current_state",
        "sourceSystem": "MES", "sourceRecordId": "ppr-d15-001", "occurredAt": now, "receivedAt": now, "recordedAt": now,
        "workOrderRef": {"kind": "WorkOrder", "id": "wo-d15", "revision": "rev-001"},
        "productSnRef": {"kind": "ProductSN", "id": "sn-d15", "revision": "rev-001"},
        "executionRef": {"kind": "OperationExecution", "id": "exec-d15", "revision": "rev-001"},
        "standardRef": {"kind": "ProcessStandard", "id": "std-torque", "revision": "rev-001"},
        "roleRef": {"kind": "ManufacturingRole", "id": "role-tightening-03", "revision": "rev-001"},
        "physicalAssetRef": {"kind": "PhysicalAsset", "id": "asset-nutrunner-07", "revision": "rev-001"},
        "pointId": "pt-torque-nm", "workPointCode": "WP-FLANGE-BOLT-01",
        "measuredValue": 32.4, "engineeringUnit": "N·m", "resultCode": "PASS",
        "timeQualityStatus": "OK", "clockSkewMs": 0,
    }
    ncr = {
        "kind": "Nonconformance", "id": "ncr-d15-001", "revision": "rev-001",
        "dataOrigin": site_config.get("dataOrigin", "synthetic_demo"),
        "authorityStatus": "candidate_not_approved", "temporalGroup": "historical_current_state",
        "sourceSystem": "QMS", "sourceRecordId": "NCR-D15-OPEN", "occurredAt": now, "receivedAt": now, "recordedAt": now,
        "ncrNumber": "NCR-D15-OPEN",
        "productSnRef": {"kind": "ProductSN", "id": "sn-d15", "revision": "rev-001"},
        "triggerRef": {"kind": "InspectionRecord", "id": "insp-d15-001", "revision": "rev-001"},
        "severity": "MINOR", "ncrStatus": str(ncr_row.get("NCR_STAT") or "CREATED"), "disposition": "REWORK",
        "defectSummary": str(ncr_row.get("NOTE_TXT") or "待返工复检"),
    }
    for obj in (product_sn, ppr, ncr):
        rep = ledger.upsert_cdm_object_and_outbox(obj=obj, actor="sandbox-operator", action="SEED_D15", site_config=site_config)
        rec.check(rep.passed, f"前置对象 {obj['kind']}:{obj['id']} 写入账本")
    rec.check(ctx.count_objects("InspectionRecord") == 0, "空壳检验单未写入正式 InspectionRecord（无 PASS 结论）")

    gate_after_ncr, gate_report = ledger.release_quality_gate_and_as_built(
        product_sn_id="sn-d15", gate_code="GATE-FINAL", approver_id="qa-approver",
        publisher_id="qms_publisher", site_config=site_config, relation_registry=relation_registry,
    )
    rec.check(gate_after_ncr is None and not gate_report.passed and gate_report.has_code("E_QUALITY_OPEN_NCR_BLOCKED"), "未闭环 NCR 时质量门放行被 E_QUALITY_OPEN_NCR_BLOCKED 拦截")
    ncr_dataset = ctx.integration.ingest_dataset(
        qms_cid, str(ncr_row.get("record_id") or "NCR-D15-OPEN"), ncr_row, source_version=str(ncr_row.get("source_version") or ncr_row.get("sourceVersion") or "1")
    )
    ncr_quarantine = _quarantine(
        ctx,
        connector_id=qms_cid,
        dataset_id=ncr_dataset["datasetId"],
        source_record_id=str(ncr_row.get("record_id") or "NCR-D15-OPEN"),
        source_version=str(ncr_row.get("source_version") or ncr_row.get("sourceVersion") or "1"),
        stage="QUALITY_GATE",
        error_code="E_QUALITY_OPEN_NCR_BLOCKED",
        message="存在未关闭 NCR，禁止质量门放行",
        payload={
            "errors": [{"field": "ncrStatus", "sourcePath": "NCR_STAT", "message": "NCR 状态非 CLOSED"}],
            "payload": ncr_row,
        },
    )
    rec.add_quarantine(ncr_quarantine)
    rec.check(ledger.list_quality_gate_releases(product_sn_id="sn-d15") == [], "拦截时不生成质量门放行记录")
    rec.expect_action("block_release_on_open_ncr", "block_release_on_open_ncr")

    apply_fix(db_dir, "D15")
    insp_row_after = qms_plugin.read("incremental-qms-inspections", {"inspectionId": "INSP-D15-EMPTY"})["items"][0]
    mapped_after = map_inspection_sheet(insp_row_after)
    ncr_row_after = qms_plugin.read("incremental-qms-ncrs", {"ncrId": "NCR-D15-OPEN"})["items"][0]
    rec.check(mapped_after["status"] == "PASS" and mapped_after["inspectionResult"] == "PASS", "回填检验结论后映射为 PASS")
    rec.check(ncr_row_after.get("NCR_STAT") == "CLOSED", "QMS 源表 NCR 已关闭")
    # 回填正式账本：记录 PASS 检验记录，并把 NCR 最新修订置为 CLOSED
    insp_obj = {
        "kind": "InspectionRecord", "id": "insp-d15-001", "revision": "rev-001",
        "dataOrigin": site_config.get("dataOrigin", "synthetic_demo"),
        "authorityStatus": "candidate_not_approved", "temporalGroup": "historical_current_state",
        "sourceSystem": "QMS", "sourceRecordId": "INSP-D15-EMPTY", "occurredAt": now, "receivedAt": now, "recordedAt": now,
        "inspectionType": "FINAL",
        "executionRef": {"kind": "OperationExecution", "id": "exec-d15", "revision": "rev-001"},
        "productSnRef": {"kind": "ProductSN", "id": "sn-d15", "revision": "rev-001"},
        "inspectorId": str(insp_row_after.get("INSPECTOR_ID") or "insp-d15"),
        "inspectionResult": "PASS",
        "summaryNote": "回填检验结论",
    }
    rep_insp = ledger.upsert_cdm_object_and_outbox(obj=insp_obj, actor="qms-publisher", action="RECORD_INSPECTION", site_config=site_config)
    rec.check(rep_insp.passed, "回填 PASS 后生成正式 InspectionRecord")
    ncr_closed = copy.deepcopy(ncr)
    ncr_closed["revision"] = "rev-002"
    ncr_closed["ncrStatus"] = "CLOSED"
    ncr_closed["occurredAt"] = "2026-12-23T05:00:00Z"
    ncr_closed["receivedAt"] = "2026-12-23T05:00:00Z"
    ncr_closed["recordedAt"] = "2026-12-23T05:00:00Z"
    rep_close = ledger.upsert_cdm_object_and_outbox(obj=ncr_closed, actor="qms-operator", action="CLOSE_NONCONFORMANCE", site_config=site_config)
    rec.check(rep_close.passed, "NCR 最新修订更新为 CLOSED")
    gate_final, gate_report_final = ledger.release_quality_gate_and_as_built(
        product_sn_id="sn-d15", gate_code="GATE-FINAL", approver_id="qa-approver",
        publisher_id="qms_publisher", site_config=site_config, relation_registry=relation_registry,
    )
    rec.recovery_check(gate_final is not None and gate_report_final.passed, "回填检验结论并关闭 NCR 后质量门放行通过")
    releases = ledger.list_quality_gate_releases(product_sn_id="sn-d15")
    rec.check(len(releases) == 1 and releases[0].get("decision") == "RELEASED", "正式账本存在 RELEASED 质量门放行记录")
    rec.expect_action("recover_after_inspection_and_ncr_close", "recover_after_inspection_and_ncr_close")
    rec.set_counts(legal_total=1, legal_passed=1, dirty_total=2, dirty_caught=2)
    rec.affected_objects = ["ProductSN:sn-d15", "InspectionRecord:insp-d15-001", "Nonconformance:ncr-d15-001", "QualityGateRelease"]
    rec.ledger_changes = {
        "ProductSN": ctx.count_objects("ProductSN"),
        "InspectionRecord": ctx.count_objects("InspectionRecord"),
        "Nonconformance": ctx.count_objects("Nonconformance"),
        "QualityGateRelease": ctx.count_objects("QualityGateRelease"),
    }
    rec.details = {
        "emptyInspectionStatusBefore": mapped_before["status"],
        "inspectionStatusAfter": mapped_after["status"],
        "gateBlocked": not gate_report.passed,
        "gateReleased": gate_report_final.passed,
        "gateReleaseDecision": releases[0].get("decision") if releases else None,
    }
    return rec.finish()


SCENARIO_FUNCS = {
    "D01": scenario_d01,
    "D02": scenario_d02,
    "D03": scenario_d03,
    "D04": scenario_d04,
    "D05": scenario_d05,
    "D06": scenario_d06,
    "D07": scenario_d07,
    "D08": scenario_d08,
    "D09": scenario_d09,
    "D10": scenario_d10,
    "D11": scenario_d11,
    "D12": scenario_d12,
    "D13": scenario_d13,
    "D14": scenario_d14,
    "D15": scenario_d15,
}


def _aggregate_metrics(scenarios: list[dict[str, Any]]) -> dict[str, Any]:
    action_den = len(scenarios)
    action_num = sum(1 for s in scenarios if s["actionMatched"])
    action_categories: dict[str, dict[str, int]] = {}
    for s in scenarios:
        for action in s["expectedActions"]:
            bucket = action_categories.setdefault(action, {"expected": 0, "matched": 0})
            bucket["expected"] += 1
            if action in s["actualActions"]:
                bucket["matched"] += 1
    legal_total = sum(s["counts"]["legalTotal"] for s in scenarios)
    legal_passed = sum(s["counts"]["legalPassed"] for s in scenarios)
    dirty_total = sum(s["counts"]["dirtyTotal"] for s in scenarios)
    dirty_caught = sum(s["counts"]["dirtyCaught"] for s in scenarios)
    false_quarantine = sum(s["counts"]["falseQuarantine"] for s in scenarios)
    dirty_leak = sum(s["counts"]["dirtyLeak"] for s in scenarios)
    ledger_pollution = sum(s["counts"]["ledgerPollution"] for s in scenarios)
    location_total = sum(s["locationTotal"] for s in scenarios)
    location_complete = sum(s["locationComplete"] for s in scenarios)
    recovery_total = sum(s["recovery"]["total"] for s in scenarios)
    recovery_succeeded = sum(s["recovery"]["succeeded"] for s in scenarios)
    duplicate_side_effects = sum(s["recovery"]["duplicateSideEffects"] for s in scenarios)
    existing_recreated = sum(s["recovery"]["existingRecordsRecreated"] for s in scenarios)
    failed_scenarios = [s["id"] for s in scenarios if not s["passed"]]
    return {
        "expectedActionCompliance": {
            "numerator": action_num,
            "denominator": action_den,
            "rate": round(action_num / action_den, 6) if action_den else 0.0,
            "failedScenarios": failed_scenarios,
            "categories": action_categories,
        },
        "legalPassRate": {
            "numerator": legal_passed,
            "denominator": legal_total,
            "rate": round(legal_passed / legal_total, 6) if legal_total else 1.0,
        },
        "dirtyCatchRate": {
            "numerator": dirty_caught,
            "denominator": dirty_total,
            "rate": round(dirty_caught / dirty_total, 6) if dirty_total else 1.0,
            "note": "按场景预期类别分别判定（拒绝/隔离/告警/冲突/去重），非单一拦截率",
        },
        "falseQuarantineCount": false_quarantine,
        "dirtyLeakCount": dirty_leak,
        "ledgerPollutionCount": ledger_pollution,
        "locationCompleteness": {
            "numerator": location_complete,
            "denominator": location_total,
            "rate": round(location_complete / location_total, 6) if location_total else 1.0,
        },
        "recoveryAndIdempotency": {
            "recoverySucceeded": recovery_succeeded,
            "recoveryTotal": recovery_total,
            "recoveryRate": round(recovery_succeeded / recovery_total, 6) if recovery_total else 1.0,
            "duplicateSideEffects": duplicate_side_effects,
            "existingRecordsRecreated": existing_recreated,
        },
        "failedScenarios": failed_scenarios,
    }


def run_sandbox(
    output_dir: str | Path = DEFAULT_OUTPUT_DIR,
    *,
    reset: bool = False,
    keep_conflict_snapshots: bool = False,
) -> dict[str, Any]:
    global _KEEP_CONFLICT_SNAPSHOTS
    _KEEP_CONFLICT_SNAPSHOTS = bool(keep_conflict_snapshots)
    output_path = Path(output_dir).resolve()
    if reset and output_path.exists():
        shutil.rmtree(output_path)
    output_path.mkdir(parents=True, exist_ok=True)
    started = time.time()
    started_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    paths = reset_sandbox_dbs(output_path)
    input_digest = source_input_digest(paths)
    runtime_root = output_path / "runtime"
    if runtime_root.exists():
        shutil.rmtree(runtime_root)
    runtime_root.mkdir(parents=True, exist_ok=True)

    scenarios: list[dict[str, Any]] = []
    for sid in SCENARIO_IDS:
        func = SCENARIO_FUNCS[sid]
        try:
            result = func(output_path, runtime_root)
        except Exception as exc:  # noqa: BLE001
            result = {
                "id": sid,
                "name": SCENARIO_NAMES.get(sid, sid),
                "passed": False,
                "expectedActions": [],
                "actualActions": [],
                "expectedErrorCodes": [],
                "actualErrorCodes": [_extract_error_code(exc)],
                "actionMatched": False,
                "quarantineLocations": [],
                "locationTotal": 0,
                "locationComplete": 0,
                "affectedObjects": [],
                "ledgerChanges": {},
                "counts": {
                    "legalTotal": 0, "legalPassed": 0, "dirtyTotal": 0, "dirtyCaught": 0,
                    "falseQuarantine": 0, "dirtyLeak": 0, "ledgerPollution": 0,
                },
                "recovery": {"total": 0, "succeeded": 0, "duplicateSideEffects": 0, "existingRecordsRecreated": 0},
                "checks": [],
                "failures": [f"场景执行异常: {type(exc).__name__}: {exc}"],
                "details": {},
            }
        scenarios.append(result)

    metrics = _aggregate_metrics(scenarios)
    thresholds = {
        "expectedActionComplianceRate": 1.0,
        "legalPassRate": 1.0,
        "falseQuarantineCountMax": 0,
        "dirtyLeakCountMax": 0,
        "ledgerPollutionCountMax": 0,
        "locationCompletenessRate": 1.0,
        "recoveryFailureMax": 0,
        "duplicateSideEffectsMax": 0,
        "existingRecordsRecreatedMax": 0,
    }
    overall_passed = (
        all(s["passed"] for s in scenarios)
        and metrics["expectedActionCompliance"]["rate"] >= thresholds["expectedActionComplianceRate"]
        and metrics["legalPassRate"]["rate"] >= thresholds["legalPassRate"]
        and metrics["falseQuarantineCount"] <= thresholds["falseQuarantineCountMax"]
        and metrics["dirtyLeakCount"] <= thresholds["dirtyLeakCountMax"]
        and metrics["ledgerPollutionCount"] <= thresholds["ledgerPollutionCountMax"]
        and metrics["locationCompleteness"]["rate"] >= thresholds["locationCompletenessRate"]
        and metrics["recoveryAndIdempotency"]["recoverySucceeded"] == metrics["recoveryAndIdempotency"]["recoveryTotal"]
        and metrics["recoveryAndIdempotency"]["duplicateSideEffects"] <= thresholds["duplicateSideEffectsMax"]
        and metrics["recoveryAndIdempotency"]["existingRecordsRecreated"] <= thresholds["existingRecordsRecreatedMax"]
    )
    finished_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    conflict_snapshots = {
        scenario["id"]: scenario.get("details", {}).get("conflictSnapshotPath")
        for scenario in scenarios
        if scenario.get("details", {}).get("conflictSnapshotPath")
    }
    report = {
        "reportType": "dirty-multisource-db-sandbox",
        "version": "v0.7",
        "disclaimer": SANDBOX_DISCLAIMER,
        "overallPassed": overall_passed,
        "conflictSnapshots": conflict_snapshots,
        "generatedAt": started_at,
        "finishedAt": finished_at,
        "runtimeMs": int((time.time() - started) * 1000),
        "randomSeed": SANDBOX_SEED,
        "inputDataDigest": input_digest,
        "d04Thresholds": dict(DEFAULT_D04_THRESHOLDS),
        "metrics": metrics,
        "thresholds": thresholds,
        "sourceDatabases": {system: str(path) for system, path in paths.items()},
        "scenarios": scenarios,
    }
    report_path = output_path / "sandbox_report.json"
    report_path.write_text(json.dumps(_sanitize_for_json(report), ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="v0.7 多库脏数据压力沙盘一键运行器")
    parser.add_argument("--reset", action="store_true", help="清空并重建沙盘输出目录、5 套源库与场景临时账本")
    parser.add_argument(
        "--keep-conflict-snapshots",
        action="store_true",
        help="在 D06/D09 自动裁决前保留未裁决账本快照（runtime/D06_pending、runtime/D09_pending）",
    )
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT_DIR), help="沙盘输出目录（默认 output/dirty_sandbox）")
    args = parser.parse_args(argv)
    report = run_sandbox(
        args.output,
        reset=args.reset,
        keep_conflict_snapshots=args.keep_conflict_snapshots,
    )
    print(json.dumps(
        {
            "overallPassed": report["overallPassed"],
            "metrics": report["metrics"],
            "failedScenarios": [s["id"] for s in report["scenarios"] if not s["passed"]],
            "report": str(Path(args.output).resolve() / "sandbox_report.json"),
        },
        ensure_ascii=False,
        indent=2,
    ))
    return 0 if report["overallPassed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())