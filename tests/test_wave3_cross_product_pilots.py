"""W3-04 Wave 3 单写锁收口、只读接口与双跨产品闭环演练测试。"""

from __future__ import annotations

import ast
import copy
import hashlib
import json
import re
import sqlite3
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

import control_plane.anchor_bundle as anchor_bundle_module
import control_plane.fdl_calibration as fdl_calibration_module
import core.errors as core_errors
from control_plane.anchor_bundle import (
    AnchorBundleError,
    E_ANCHOR_BUNDLE_HASH_MISMATCH,
    E_ANCHOR_BUNDLE_INVALID,
    E_ANCHOR_BUNDLE_LEAKAGE,
    E_EXTERNAL_ID_MAP_CONFLICT,
    E_EXTERNAL_ID_MAP_INVALID,
    ExternalIdMapRegistry,
    build_anchor_bundle,
    verify_anchor_bundle,
)
from control_plane.app import create_app
from control_plane.closed_loop import ClosedLoopService
from control_plane.fdl_calibration import (
    E_FDL_INVALID_FILTER,
    E_FDL_INVALID_WINDOW,
)
from control_plane.integration import IntegrationService, validate_authority_matrix
from control_plane.release_package import build_release_package
from core.batch_rules import validate_process_batch
from core.errors import E_BATCH_INVALID_REF
from ledger.audit import verify_audit_chain
from ledger.store import UnifiedLedgerStore


ROOT_DIR = Path(__file__).resolve().parents[1]
MATRIX_PATH = ROOT_DIR / "profiles" / "authority" / "authority-matrix.example.json"
I18N_PATH = ROOT_DIR / "control_plane" / "static" / "i18n.js"
AS_OF = "2026-12-28T10:00:00+08:00"
WINDOW_START = "2026-12-28T00:00:00Z"
WINDOW_END = "2026-12-28T01:00:00Z"


def _ref(kind: str, ident: str, revision: str = "rev-001") -> dict[str, str]:
    return {"kind": kind, "id": ident, "revision": revision}


def _envelope(kind: str, ident: str, revision: str = "rev-001", **extra: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "kind": kind,
        "id": ident,
        "revision": revision,
        "dataOrigin": "production",
        "authorityStatus": "approved",
        "sourceSystem": "ERP",
        "sourceRecordId": f"rec-{ident}",
        "occurredAt": "2026-12-28T01:00:00Z",
        "receivedAt": "2026-12-28T01:00:05Z",
        "recordedAt": "2026-12-28T01:00:06Z",
        "temporalGroup": "historical_current_state",
        "standardMapping": {
            "sourceStandard": "ISA-95",
            "standardEntity": kind,
            "mappingType": "direct",
        },
    }
    payload.update(extra)
    return payload


def _map_record(
    *,
    external_system: str = "MES",
    external_id: str = "ROLE-CNC-01",
    external_version: str | None = "v1",
    mapping_ref: str = "map-mes-role-cnc-01",
    target_ref: dict[str, str] | None = None,
    status: str = "ACTIVE",
) -> dict[str, Any]:
    record: dict[str, Any] = {
        "externalSystem": external_system,
        "externalId": external_id,
        "mappingRef": mapping_ref,
        "targetRef": target_ref or _ref("ManufacturingRole", "role-cnc-01"),
        "status": status,
    }
    if external_version is not None:
        record["externalVersion"] = external_version
    return record


def _insert_cdm_object(conn: Any, obj: dict[str, Any]) -> None:
    conn.execute(
        "INSERT INTO cdm_objects ("
        "kind, id, revision, external_version, mapping_ref, data_origin, authority_status, "
        "temporal_group, source_system, source_record_id, source_location, content_sha256, "
        "occurred_at, received_at, recorded_at, payload_json"
        ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            obj["kind"],
            obj["id"],
            obj["revision"],
            obj.get("externalVersion"),
            obj.get("mappingRef"),
            obj.get("dataOrigin", "production"),
            obj.get("authorityStatus", "approved"),
            obj.get("temporalGroup", "historical_current_state"),
            obj.get("sourceSystem", "ERP"),
            obj.get("sourceRecordId", f"rec-{obj['id']}"),
            obj.get("sourceLocation"),
            obj.get("contentSha256"),
            obj.get("occurredAt", "2026-12-28T01:00:00Z"),
            obj.get("receivedAt", "2026-12-28T01:00:05Z"),
            obj.get("recordedAt", "2026-12-28T01:00:06Z"),
            json.dumps(obj, ensure_ascii=False, sort_keys=True),
        ),
    )


def _insert_official_object(ledger: UnifiedLedgerStore, obj: dict[str, Any]) -> None:
    with ledger.conn:
        _insert_cdm_object(ledger.conn, obj)
        ledger.conn.execute(
            "INSERT INTO current_object_revisions (kind, id, latest_revision, updated_at) "
            "VALUES (?, ?, ?, ?)",
            (obj["kind"], obj["id"], obj["revision"], obj["recordedAt"]),
        )


def _snapshot_database(conn: Any) -> dict[str, dict[str, Any]]:
    table_rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' "
        "ORDER BY name"
    ).fetchall()
    snapshot: dict[str, dict[str, Any]] = {}
    for table_row in table_rows:
        table_name = table_row[0]
        cursor = conn.execute(f'SELECT * FROM "{table_name}"')
        columns = [description[0] for description in cursor.description]
        rows = [
            {column: value for column, value in zip(columns, tuple(row))}
            for row in cursor.fetchall()
        ]
        rows.sort(
            key=lambda item: json.dumps(
                item, ensure_ascii=False, sort_keys=True, default=str
            )
        )
        digest = hashlib.sha256(
            json.dumps(rows, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
        ).hexdigest()
        snapshot[table_name] = {"count": len(rows), "sha256": digest}
    return snapshot


def _snapshot_path(db_path: Path) -> dict[str, dict[str, Any]]:
    conn = sqlite3.connect(str(db_path))
    try:
        return _snapshot_database(conn)
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 迁移 v8 与 ExternalIdMap 持久化
# ---------------------------------------------------------------------------


def test_external_id_map_migration_upsert_conflict_and_audit(tmp_path: Path) -> None:
    db_path = tmp_path / "ledger.db"
    ledger = UnifiedLedgerStore(db_path)
    assert ledger.applied_migrations == [1, 2, 3, 4, 5, 6, 7, 8]
    ledger.close()
    reopened = UnifiedLedgerStore(db_path)
    assert reopened.applied_migrations == []
    ledger = reopened

    target_role = _ref("ManufacturingRole", "role-cnc-01")
    record = _map_record(target_ref=target_role)
    first = ledger.upsert_external_id_map(record, actor="steward-1")
    assert first.passed, [issue.to_dict() for issue in first.issues]
    first_map_id = first.metadata.get("mapId")
    assert first_map_id

    # 同键同目标幂等更新：允许更新 status 与 mappingRef，行数不增加
    updated = _map_record(
        target_ref=target_role,
        mapping_ref="map-mes-role-cnc-01-rev2",
        status="DEPRECATED",
    )
    second = ledger.upsert_external_id_map(updated, actor="steward-2")
    assert second.passed
    assert second.metadata.get("mapId") == first_map_id
    items = ledger.list_external_id_maps()
    assert len(items) == 1
    assert items[0]["status"] == "DEPRECATED"
    assert items[0]["mappingRef"] == "map-mes-role-cnc-01-rev2"
    assert items[0]["externalVersion"] == "v1"
    assert items[0]["targetRef"] == target_role

    # 无版本号键使用空串归一化，输出省略 externalVersion；对应 resolve 也按无版本查询
    no_version = _map_record(
        external_system="ERP",
        external_id="ASSET-001",
        external_version=None,
        mapping_ref="map-erp-asset-001",
        target_ref=_ref("PhysicalAsset", "asset-cnc-001"),
    )
    third = ledger.upsert_external_id_map(no_version)
    assert third.passed
    no_version_items = ledger.list_external_id_maps(external_system="ERP")
    assert len(no_version_items) == 1
    assert "externalVersion" not in no_version_items[0]
    assert ledger.resolve_external_id_map("ERP", "ASSET-001") == _ref(
        "PhysicalAsset", "asset-cnc-001"
    )
    assert ledger.resolve_external_id_map("MES", "ROLE-CNC-01", "v1") == target_role
    assert ledger.resolve_external_id_map("MES", "ROLE-CNC-01") is None

    # 同键异目标：报冲突且不改动已有行
    before_conflict = ledger.list_external_id_maps()
    conflict = _map_record(
        target_ref=_ref("PhysicalAsset", "asset-cnc-001"),
        mapping_ref="map-conflict",
    )
    conflict_report = ledger.upsert_external_id_map(conflict)
    assert not conflict_report.passed
    assert conflict_report.has_code(E_EXTERNAL_ID_MAP_CONFLICT)
    assert ledger.list_external_id_maps() == before_conflict

    # 动态修订别名与 externalVersion 缺 mappingRef 拦截
    dynamic = _map_record(target_ref=_ref("ManufacturingRole", "role-cnc-01", "latest"))
    dynamic_report = ledger.upsert_external_id_map(dynamic)
    assert not dynamic_report.passed
    assert dynamic_report.has_code(E_EXTERNAL_ID_MAP_INVALID)
    missing_mapping = _map_record(external_id="ROLE-NO-MAP")
    missing_mapping.pop("mappingRef")
    missing_report = ledger.upsert_external_id_map(missing_mapping)
    assert not missing_report.passed
    assert missing_report.has_code(E_EXTERNAL_ID_MAP_INVALID)
    bad_status = _map_record(external_id="ROLE-BAD-STATUS", status="RETIRED")
    bad_status_report = ledger.upsert_external_id_map(bad_status)
    assert not bad_status_report.passed
    assert bad_status_report.has_code(E_EXTERNAL_ID_MAP_INVALID)

    audit_ok, audit_errors = verify_audit_chain(ledger.conn)
    assert audit_ok, audit_errors
    audit_actions = [
        row[0]
        for row in ledger.conn.execute(
            "SELECT action FROM audit_log ORDER BY audit_seq ASC"
        ).fetchall()
    ]
    assert audit_actions.count("UPSERT_EXTERNAL_ID_MAP") == 3
    ledger.close()


# ---------------------------------------------------------------------------
# 错误码与文案收口、两条 P3 回归
# ---------------------------------------------------------------------------


def test_wave3_error_codes_and_i18n_catalog_closure() -> None:
    shared_names = (
        "E_ANCHOR_BUNDLE_INVALID",
        "E_ANCHOR_BUNDLE_HASH_MISMATCH",
        "E_ANCHOR_BUNDLE_LEAKAGE",
        "E_EXTERNAL_ID_MAP_INVALID",
        "E_EXTERNAL_ID_MAP_CONFLICT",
    )
    for name in shared_names:
        assert getattr(anchor_bundle_module, name) is getattr(core_errors, name)
    for name in ("E_FDL_INVALID_WINDOW", "E_FDL_INVALID_FILTER"):
        assert getattr(fdl_calibration_module, name) is getattr(core_errors, name)

    i18n_text = I18N_PATH.read_text(encoding="utf-8")
    all_codes = [
        *shared_names,
        "E_FDL_INVALID_WINDOW",
        "E_FDL_INVALID_FILTER",
    ]
    for code in all_codes:
        match = re.search(rf"{code}:\s*'([^']+)'", i18n_text)
        assert match is not None, f"缺少 i18n 文案：{code}"
        text = match.group(1)
        assert re.search(r"[A-Za-z_/\\]", text) is None, f"文案泄漏英文/路径：{code} -> {text}"
        assert "E_" not in text
    for kind, expected in (
        ("ProgramPackage", "受控程序包"),
        ("ControlRecipe", "参数配方"),
        ("ProcessBatch", "批处理单据"),
    ):
        assert f"{kind}: '{expected}'" in i18n_text


def test_wave3_p3_process_batch_refs_and_baseline_external_version(tmp_path: Path) -> None:
    base_batch: dict[str, Any] = {
        "kind": "ProcessBatch",
        "id": "batch-001",
        "revision": "rev-001",
        "memberProductSnRefs": [_ref("ProductSN", "sn-001"), _ref("ProductSN", "sn-002")],
        "equipmentRef": _ref("PhysicalAsset", "asset-furnace-01"),
        "workOrderRefs": [_ref("WorkOrder", "wo-001")],
        "operationDefRef": _ref("OperationDefinition", "op-heat-treat-01"),
        "startedAt": "2026-12-28T00:00:00Z",
        "completedAt": "2026-12-28T01:00:00Z",
    }
    assert validate_process_batch(base_batch).passed

    bad_work_orders = copy.deepcopy(base_batch)
    bad_work_orders["workOrderRefs"] = "wo-001"
    report = validate_process_batch(bad_work_orders)
    assert not report.passed and report.has_code(E_BATCH_INVALID_REF)

    bad_work_kind = copy.deepcopy(base_batch)
    bad_work_kind["workOrderRefs"] = [_ref("PhysicalAsset", "asset-furnace-01")]
    report = validate_process_batch(bad_work_kind)
    assert not report.passed and report.has_code(E_BATCH_INVALID_REF)

    dynamic_work = copy.deepcopy(base_batch)
    dynamic_work["workOrderRefs"] = [_ref("WorkOrder", "wo-001", "LATEST")]
    report = validate_process_batch(dynamic_work)
    assert not report.passed and report.has_code(E_BATCH_INVALID_REF)

    bad_operation_kind = copy.deepcopy(base_batch)
    bad_operation_kind["operationDefRef"] = _ref("WorkOrder", "wo-001")
    report = validate_process_batch(bad_operation_kind)
    assert not report.passed and report.has_code(E_BATCH_INVALID_REF)

    dynamic_operation = copy.deepcopy(base_batch)
    dynamic_operation["operationDefRef"] = _ref("OperationDefinition", "op-001", "current")
    report = validate_process_batch(dynamic_operation)
    assert not report.passed and report.has_code(E_BATCH_INVALID_REF)

    # P3-1 回归：非 WorkOrder 基线对象仅写 externalVersion 时，基线占位贡献回退读取该版本
    specs = [_spec("MaterialDefinition")]
    ledger = UnifiedLedgerStore(tmp_path / "baseline.db")
    integration, _matrix = _setup_integration(ledger, specs, origin="production")
    baseline = _envelope(
        "MaterialDefinition",
        "mat-al-6061",
        materialCode="MAT-AL-6061",
        displayName="6061 铝合金棒料",
        materialClass="raw_material",
        materialFamily="Aluminum Alloy",
        baseUnit="kg",
        unitsPerPallet=24,
        externalVersion="2026.1",
        mappingRef="baseline-mat-map",
    )
    baseline.pop("sourceVersion", None)
    _insert_official_object(ledger, baseline)

    candidate = _candidate(
        integration,
        specs[0],
        "erp",
        version="1",
        record_id="p3-baseline-erp-1",
    )
    result = integration.promote_candidate(candidate["candidateId"], actor="steward-1")
    assert result["outcome"] == "BASELINE_ADOPTED", result
    contribution_rows = ledger.conn.execute(
        "SELECT group_id, source_version, origin_mode FROM object_field_contributions "
        "WHERE target_kind = 'MaterialDefinition' AND target_id = 'mat-al-6061' "
        "ORDER BY group_id ASC"
    ).fetchall()
    baseline_rows = [
        row
        for row in contribution_rows
        if row["origin_mode"] == "EXISTING_OFFICIAL_BASELINE"
    ]
    assert baseline_rows, [dict(row) for row in contribution_rows]
    assert baseline_rows[0]["group_id"] == "plm_spec"
    assert baseline_rows[0]["source_version"] == "2026.1"
    ledger.close()


# ---------------------------------------------------------------------------
# 5 条只读 HTTP 路由
# ---------------------------------------------------------------------------


def test_wave3_readonly_http_routes_positive_negative_and_zero_mutation(tmp_path: Path) -> None:
    runtime_dir = tmp_path / "runtime"
    runtime_dir.mkdir(parents=True)
    db_path = runtime_dir / "test_ledger.db"
    ledger = UnifiedLedgerStore(db_path)

    role = _envelope(
        "ManufacturingRole",
        "role-cnc-01",
        roleCode="ROLE-CNC-01",
        displayName="数控车削工位",
        hierarchyScope={"workCenter": "WC-MACHINING", "workUnit": "WU-CNC-01"},
        spaceClass="workstation",
        capabilityTags=["CNC"],
    )
    material = _envelope(
        "MaterialDefinition",
        "mat-al-6061",
        materialCode="MAT-AL-6061",
        displayName="6061 铝合金棒料",
        materialClass="raw_material",
        materialFamily="Aluminum Alloy",
        baseUnit="kg",
    )
    execution = _envelope(
        "OperationExecution",
        "exec-route-001",
        executionState="COMPLETED",
        roleRef=_ref("ManufacturingRole", "role-cnc-01"),
        operationDefRef=_ref("OperationDefinition", "op-cnc-01"),
        phaseExecutions=[
            {
                "phaseCode": "PH-CUT",
                "sequenceNo": 1,
                "phaseName": "切削",
                "executionState": "COMPLETED",
                "startedAt": "2026-12-28T00:10:00Z",
                "completedAt": "2026-12-28T00:10:15Z",
                "resultCode": "PASS",
            }
        ],
    )
    state_frame = {
        "kind": "StateFrame",
        "id": "frame-route-001",
        "revision": "rev-001",
        "dataOrigin": "production",
        "authorityStatus": "approved",
        "roleId": "role-cnc-01",
        "assetId": "asset-cnc-001",
        "packmlState": "Execute",
        "unitMode": "Changeover",
        "occurredAt": "2026-12-28T00:20:00Z",
        "receivedAt": "2026-12-28T00:20:00Z",
        "recordedAt": "2026-12-28T00:20:00Z",
    }
    with ledger.conn:
        for obj in (role, material, execution, state_frame):
            _insert_cdm_object(ledger.conn, obj)
    upsert_report = ledger.upsert_external_id_map(
        _map_record(target_ref=_ref("ManufacturingRole", "role-cnc-01")),
        actor="steward-1",
    )
    assert upsert_report.passed
    ledger.close()

    app = create_app(runtime_dir=runtime_dir, initial_env="test")
    with TestClient(app) as client:
        svc = app.state.service
        before = _snapshot_database(svc.ledger.conn)

        response = client.get(
            "/api/v1/anchor-bundle",
            params={
                "siteId": "site-sh-01",
                "temporalGroup": "historical_current_state",
                "asOf": AS_OF,
            },
        )
        assert response.status_code == 200, response.text
        bundle = response.json()
        assert bundle["siteId"] == "site-sh-01"
        assert [item["id"] for item in bundle["anchors"]["MaterialDefinition"]] == ["mat-al-6061"]
        assert [item["externalSystem"] for item in bundle["externalIdMaps"]] == ["MES"]
        assert verify_anchor_bundle(bundle).passed

        bad_site = client.get("/api/v1/anchor-bundle", params={"asOf": AS_OF})
        assert bad_site.status_code == 400
        assert bad_site.json()["errorCode"] == E_ANCHOR_BUNDLE_INVALID
        assert bad_site.json()["path"]

        bad_time = client.get(
            "/api/v1/anchor-bundle",
            params={"siteId": "site-sh-01", "asOf": "2026-12-28T02:00:00"},
        )
        assert bad_time.status_code == 400
        assert bad_time.json()["errorCode"] == E_ANCHOR_BUNDLE_INVALID

        verify_response = client.post("/api/v1/anchor-bundle/verify", json=bundle)
        assert verify_response.status_code == 200
        assert verify_response.json()["valid"] is True

        tampered = copy.deepcopy(bundle)
        tampered["anchors"]["MaterialDefinition"][0]["displayName"] = "被篡改名称"
        tampered_response = client.post("/api/v1/anchor-bundle/verify", json=tampered)
        assert tampered_response.status_code == 200
        assert tampered_response.json()["valid"] is False
        tampered_codes = {
            issue["code"] for issue in tampered_response.json()["report"]["issues"]
        }
        assert E_ANCHOR_BUNDLE_HASH_MISMATCH in tampered_codes

        maps_response = client.get(
            "/api/v1/external-id-maps",
            params={"externalSystem": "MES", "targetKind": "ManufacturingRole"},
        )
        assert maps_response.status_code == 200
        maps_payload = maps_response.json()
        assert maps_payload["count"] == 1
        assert maps_payload["items"][0]["targetRef"] == _ref(
            "ManufacturingRole", "role-cnc-01"
        )
        empty_maps = client.get(
            "/api/v1/external-id-maps", params={"externalSystem": "ERP"}
        )
        assert empty_maps.json() == {"count": 0, "items": []}

        valid_map = _map_record(target_ref=_ref("ManufacturingRole", "role-cnc-01"))
        validate_items = client.post(
            "/api/v1/external-id-maps/validate", json={"items": [valid_map]}
        )
        assert validate_items.status_code == 200
        assert validate_items.json()["valid"] is True
        validate_list = client.post(
            "/api/v1/external-id-maps/validate", json=[valid_map]
        )
        assert validate_list.status_code == 200
        assert validate_list.json()["valid"] is True

        conflict = _map_record(
            target_ref=_ref("PhysicalAsset", "asset-cnc-001"),
            mapping_ref="map-conflict",
        )
        conflict_response = client.post(
            "/api/v1/external-id-maps/validate", json={"items": [valid_map, conflict]}
        )
        assert conflict_response.status_code == 200
        assert conflict_response.json()["valid"] is False
        conflict_codes = {
            issue["code"] for issue in conflict_response.json()["report"]["issues"]
        }
        assert E_EXTERNAL_ID_MAP_CONFLICT in conflict_codes

        bad_map = _map_record(
            target_ref=_ref("ManufacturingRole", "role-cnc-01", "latest")
        )
        bad_map_response = client.post(
            "/api/v1/external-id-maps/validate", json=[bad_map]
        )
        assert bad_map_response.status_code == 200
        assert bad_map_response.json()["valid"] is False
        bad_map_codes = {
            issue["code"] for issue in bad_map_response.json()["report"]["issues"]
        }
        assert E_EXTERNAL_ID_MAP_INVALID in bad_map_codes

        feed_response = client.get(
            "/api/v1/fdl/calibration",
            params={"windowStart": WINDOW_START, "windowEnd": WINDOW_END},
        )
        assert feed_response.status_code == 200, feed_response.text
        feed = feed_response.json()
        assert feed["calibrationFeedVersion"] == "fdl-calibration/v1"
        assert feed["isProductionCalibration"] is True
        assert any(bucket["cycleTimeSec"]["mean"] == 15.0 for bucket in feed["buckets"])
        assert any(
            bucket["unitMode"] == "Changeover"
            and bucket["changeoverTimeSec"]["sampleCount"] == 1
            for bucket in feed["buckets"]
        )

        bad_window = client.get(
            "/api/v1/fdl/calibration",
            params={"windowStart": "2026-12-28T00:00:00", "windowEnd": WINDOW_END},
        )
        assert bad_window.status_code == 400
        assert bad_window.json()["errorCode"] == E_FDL_INVALID_WINDOW

        reversed_window = client.get(
            "/api/v1/fdl/calibration",
            params={"windowStart": WINDOW_END, "windowEnd": WINDOW_START},
        )
        assert reversed_window.status_code == 400
        assert reversed_window.json()["errorCode"] == E_FDL_INVALID_WINDOW

        bad_filter = client.get(
            "/api/v1/fdl/calibration",
            params={
                "windowStart": WINDOW_START,
                "windowEnd": WINDOW_END,
                "roleId": "   ",
            },
        )
        assert bad_filter.status_code == 400
        assert bad_filter.json()["errorCode"] == E_FDL_INVALID_FILTER

        after = _snapshot_database(svc.ledger.conn)
        assert before == after


# ---------------------------------------------------------------------------
# 组合 1：VSMTool → AnchorBundle → Layout
# ---------------------------------------------------------------------------


def _valve_site() -> dict[str, Any]:
    return _envelope(
        "Site",
        "site-sh-01",
        siteCode="SITE-SH-01",
        displayName="上海一号工厂",
        siteType="FACTORY",
        timezone="Asia/Shanghai",
        regionCode="CN-SH",
    )


def _combo1_anchors() -> tuple[dict[str, list[dict[str, Any]]], dict[str, Any]]:
    material = _envelope(
        "MaterialDefinition",
        "mat-valve-x200",
        materialCode="MAT-VALVE-X200",
        displayName="X200 阀门总成",
        materialClass="finished_good",
        materialFamily="Valve Assembly",
        baseUnit="pcs",
    )
    role = _envelope(
        "ManufacturingRole",
        "role-valve-line",
        roleCode="ROLE-VALVE-LINE",
        displayName="X200 阀门装配工位",
        hierarchyScope={"workCenter": "WC-VALVE", "workUnit": "WU-ASM-01"},
        spaceClass="workstation",
        capabilityTags=["ASSEMBLY", "WELDING"],
    )
    op10 = _envelope(
        "OperationDefinition",
        "op-valve-10",
        operationCode="OP-VALVE-10",
        operationName="阀体预装",
        requiredRoleCapabilities=["ASSEMBLY"],
        standardCycleTimeSec=45,
    )
    op20 = _envelope(
        "OperationDefinition",
        "op-valve-20",
        operationCode="OP-VALVE-20",
        operationName="支路并行装配",
        requiredRoleCapabilities=["ASSEMBLY"],
        standardCycleTimeSec=50,
    )
    op30 = _envelope(
        "OperationDefinition",
        "op-valve-30",
        operationCode="OP-VALVE-30",
        operationName="合流总装",
        requiredRoleCapabilities=["ASSEMBLY", "WELDING"],
        standardCycleTimeSec=80,
    )
    material_ref = _ref("MaterialDefinition", "mat-valve-x200")
    op10_ref = _ref("OperationDefinition", "op-valve-10")
    op20_ref = _ref("OperationDefinition", "op-valve-20")
    op30_ref = _ref("OperationDefinition", "op-valve-30")
    route = _envelope(
        "BOPRoute",
        "route-valve-x200",
        routeCode="ROUTE-VALVE-X200",
        productCode="VALVE-X200",
        materialRef=material_ref,
        operations=[
            {
                "sequenceNo": 10,
                "operationRef": op10_ref,
                "parallelGroup": "PG-VALVE-PARALLEL",
            },
            {
                "sequenceNo": 20,
                "operationRef": op20_ref,
                "parallelGroup": "PG-VALVE-PARALLEL",
            },
            {
                "sequenceNo": 30,
                "operationRef": op30_ref,
                "predecessorOperationRefs": [op10_ref, op20_ref],
            },
        ],
    )
    calendar = _envelope(
        "CalendarProfile",
        "cal-valve-2shift",
        calendarCode="CAL-VALVE-2SHIFT",
        displayName="X200 双班日历",
        workdaysPerWeek=5,
        shifts=[
            {
                "shiftCode": "DAY",
                "startHHMM": "08:00",
                "endHHMM": "16:00",
                "breakMinutes": 30,
                "durationHours": 8,
            },
            {
                "shiftCode": "SWING",
                "startHHMM": "16:00",
                "endHHMM": "24:00",
                "breakMinutes": 30,
                "durationHours": 8,
            },
        ],
        effectiveHoursPerDay=16.0,
        timezone="Asia/Shanghai",
    )
    anchors = {
        "Site": [_valve_site()],
        "ManufacturingRole": [role],
        "MaterialDefinition": [material],
        "OperationDefinition": [op10, op20, op30],
        "BOPRoute": [route],
        "CalendarProfile": [calendar],
    }
    return anchors, material_ref


def _combo1_views(material_ref: dict[str, str]) -> dict[str, Any]:
    return {
        "vsm_canvas": {
            "viewDomain": "vsm_canvas",
            "records": [
                {
                    "targetRef": material_ref,
                    "vsm_note": "X200 价值流当前态",
                    "vsm_cycleTimeTargetSec": 175,
                }
            ],
        },
        "layout_2d": {
            "viewDomain": "layout_2d",
            "records": [
                {
                    "targetRef": material_ref,
                    "canvas_x": 320,
                    "canvas_y": 180,
                }
            ],
        },
        "planning_scenario": {
            "viewDomain": "planning_scenario",
            "records": [
                {
                    "targetRef": material_ref,
                    "plannedVolumePerPeriod": 1200,
                    "periodUnit": "week",
                }
            ],
        },
    }


def test_combo1_vsmtool_anchor_bundle_layout_closure(tmp_path: Path) -> None:
    anchors, material_ref = _combo1_anchors()
    views = _combo1_views(material_ref)
    external_maps = [
        _map_record(
            external_system="VSMTool",
            external_id="VALVE-X200",
            external_version="v1",
            mapping_ref="map-vsm-valve-x200",
            target_ref=material_ref,
        ),
        _map_record(
            external_system="Layout",
            external_id="MAT-VALVE-X200",
            external_version="v1",
            mapping_ref="map-layout-valve-x200",
            target_ref=material_ref,
        ),
    ]

    bundle = build_anchor_bundle(
        site_id="site-sh-01",
        temporal_group="historical_current_state",
        as_of=AS_OF,
        anchors_by_kind=anchors,
        external_id_maps=external_maps,
        domain_views=views,
    )
    assert verify_anchor_bundle(bundle).passed
    assert "plannedVolumePerPeriod" not in bundle["anchors"]["MaterialDefinition"][0]
    assert (
        bundle["domainViews"]["planning_scenario"]["records"][0][
            "plannedVolumePerPeriod"
        ]
        == 1200
    )
    assert bundle["domainViews"]["planning_scenario"]["records"][0]["periodUnit"] == "week"
    assert (
        len(
            bundle["anchors"]["BOPRoute"][0]["operations"][2][
                "predecessorOperationRefs"
            ]
        )
        == 2
    )
    assert bundle["anchors"]["CalendarProfile"][0]["shifts"][1]["endHHMM"] == "24:00"

    # 将计划产量注入主锚点必须被防渗漏拦截
    leaked_anchors = copy.deepcopy(anchors)
    leaked_anchors["MaterialDefinition"][0]["plannedVolumePerPeriod"] = 1200
    with pytest.raises(AnchorBundleError) as exc_info:
        build_anchor_bundle(
            site_id="site-sh-01",
            temporal_group="historical_current_state",
            as_of=AS_OF,
            anchors_by_kind=leaked_anchors,
        )
    assert exc_info.value.code == E_ANCHOR_BUNDLE_LEAKAGE

    # 修改任一专业视图不改变 anchorSha256，仅对应视图哈希变化
    base_hashes = bundle["hashReceipt"]["inputHashes"]
    assert "planningScenarioSha256" in base_hashes
    for domain, patch in (
        ("vsm_canvas", {"vsm_cycleTimeTargetSec": 999}),
        ("layout_2d", {"canvas_x": 999}),
        ("planning_scenario", {"plannedVolumePerPeriod": 2400}),
    ):
        changed_views = copy.deepcopy(views)
        changed_views[domain]["records"][0].update(patch)
        changed_bundle = build_anchor_bundle(
            site_id="site-sh-01",
            temporal_group="historical_current_state",
            as_of=AS_OF,
            anchors_by_kind=anchors,
            external_id_maps=external_maps,
            domain_views=changed_views,
        )
        assert verify_anchor_bundle(changed_bundle).passed
        assert (
            changed_bundle["hashReceipt"]["inputHashes"]["anchorSha256"]
            == base_hashes["anchorSha256"]
        )

    # ExternalIdMap 双向打通外部编号与冻结主档引用
    registry = ExternalIdMapRegistry(bundle["externalIdMaps"])
    assert registry.resolve_external("VSMTool", "VALVE-X200", "v1") == material_ref
    assert [
        item["externalSystem"] for item in registry.find_by_target(material_ref)
    ] == ["Layout", "VSMTool"]

    # 通过只读校验 HTTP 路由确认组合 1 快照有效
    app = create_app(runtime_dir=tmp_path / "combo1-runtime", initial_env="test")
    with TestClient(app) as client:
        response = client.post("/api/v1/anchor-bundle/verify", json=bundle)
        assert response.status_code == 200
        assert response.json()["valid"] is True


# ---------------------------------------------------------------------------
# 组合 2：Anylo ↔ DFactory ↔ CDM_UNS
# ---------------------------------------------------------------------------

PILOT_SPECS: dict[str, dict[str, Any]] = {
    "MaterialDefinition": {
        "object_id": "mat-al-6061",
        "sources": [
            {
                "key": "erp",
                "systemKind": "ERP",
                "groupId": "erp_material",
                "required": ["materialCode", "materialClass", "baseUnit"],
                "optional": ["unitsPerPallet"],
                "payload": {
                    "id": "mat-al-6061",
                    "materialCode": "MAT-AL-6061",
                    "materialClass": "raw_material",
                    "baseUnit": "kg",
                    "unitsPerPallet": 24,
                },
            },
            {
                "key": "plm",
                "systemKind": "PLM",
                "groupId": "plm_spec",
                "required": ["displayName", "materialFamily"],
                "optional": ["unitWeightKg", "unitVolumeM3"],
                "payload": {
                    "id": "mat-al-6061",
                    "displayName": "6061 铝合金棒料",
                    "materialFamily": "Aluminum Alloy",
                    "unitWeightKg": 2.7,
                    "unitVolumeM3": 0.001,
                },
            },
        ],
    },
    "CalendarProfile": {
        "object_id": "cal-sh-3shift",
        "sources": [
            {
                "key": "erp",
                "systemKind": "ERP",
                "groupId": "erp_calendar",
                "required": [
                    "calendarCode",
                    "displayName",
                    "workdaysPerWeek",
                    "shifts",
                    "effectiveHoursPerDay",
                ],
                "optional": [],
                "payload": {
                    "id": "cal-sh-3shift",
                    "calendarCode": "CAL-SH-3SHIFT",
                    "displayName": "上海工厂双班日历",
                    "workdaysPerWeek": 5,
                    "shifts": [
                        {
                            "shiftCode": "S1",
                            "startHHMM": "08:00",
                            "endHHMM": "16:00",
                            "breakMinutes": 30,
                            "durationHours": 8,
                        },
                        {
                            "shiftCode": "S2",
                            "startHHMM": "16:00",
                            "endHHMM": "24:00",
                            "breakMinutes": 30,
                            "durationHours": 8,
                        },
                    ],
                    "effectiveHoursPerDay": 16.0,
                },
            },
            {
                "key": "mes",
                "systemKind": "MES",
                "groupId": "factory_calendar",
                "required": ["exceptions"],
                "optional": ["timezone"],
                "payload": {
                    "id": "cal-sh-3shift",
                    "exceptions": [
                        {
                            "date": "2027-01-01",
                            "kind": "holiday",
                            "note": "元旦",
                            "workingHours": 0,
                        }
                    ],
                    "timezone": "Asia/Shanghai",
                },
            },
        ],
    },
    "OperationDefinition": {
        "object_id": "op-cnc-01",
        "sources": [
            {
                "key": "plm",
                "systemKind": "PLM",
                "groupId": "plm_operation",
                "required": ["operationCode", "operationName", "requiredRoleCapabilities"],
                "optional": [],
                "payload": {
                    "id": "op-cnc-01",
                    "operationCode": "OP-CNC-01",
                    "operationName": "数控车削",
                    "requiredRoleCapabilities": ["CNC", "TURNING"],
                },
            },
            {
                "key": "qms",
                "systemKind": "QMS",
                "groupId": "qms_standard",
                "required": ["standardRefs"],
                "optional": [],
                "payload": {
                    "id": "op-cnc-01",
                    "standardRefs": [
                        {
                            "kind": "ProcessStandard",
                            "id": "std-cnc-01",
                            "revision": "rev-001",
                        }
                    ],
                },
            },
        ],
    },
}


def _spec(kind: str) -> dict[str, Any]:
    return {"kind": kind, **copy.deepcopy(PILOT_SPECS[kind])}


def _connector_id(kind: str, source_key: str) -> str:
    return f"pilot-{kind.lower()}-{source_key}"


def _build_pilot_matrix(specs: list[dict[str, Any]]) -> dict[str, Any]:
    matrix = json.loads(MATRIX_PATH.read_text(encoding="utf-8"))
    for spec in specs:
        kind = spec["kind"]
        field_sources: dict[str, Any] = {}
        groups: dict[str, Any] = {}
        for source in spec["sources"]:
            for field_name in [*source["required"], *source["optional"]]:
                field_sources[field_name] = {
                    "system": source["systemKind"],
                    "field": field_name,
                    "readDirection": "inbound",
                    "writableByControlPlane": False,
                }
            groups[source["groupId"]] = {
                "ownerSystem": source["systemKind"],
                "writeMode": "inbound_contribution",
                "requiredForPromotion": True,
                "sourceVersionFormat": "integer",
                "requiredFields": list(source["required"]),
                "optionalFields": list(source["optional"]),
            }
        matrix["objectAuthorities"][kind] = {
            "authoritativeSystem": spec["sources"][0]["systemKind"],
            "readDirection": "inbound",
            "fieldSources": field_sources,
            "writeScope": [],
            "assembly": {
                "mode": "multi_source_disjoint",
                "mergeStrategy": "DISJOINT_FIELD_MERGE",
                "fieldGroups": groups,
                "computedFields": {},
                "terminalStates": [],
                "initialControlledDefaults": {},
            },
        }
    return matrix


def _setup_integration(
    ledger: UnifiedLedgerStore,
    specs: list[dict[str, Any]],
    *,
    origin: str = "production",
) -> tuple[IntegrationService, dict[str, Any]]:
    matrix = _build_pilot_matrix(specs)
    report = validate_authority_matrix(matrix)
    assert report.passed, [issue.to_dict() for issue in report.issues]
    integration = IntegrationService(
        ledger,
        environment="test",
        config_version="1.0.0",
        authority_matrix=matrix,
    )
    for spec in specs:
        kind = spec["kind"]
        for source in spec["sources"]:
            connector_id = _connector_id(kind, source["key"])
            integration.register_connector(
                connector_id,
                system_kind=source["systemKind"],
                connector_type="mock",
                handler=lambda operation, payload: {"ok": True},
                mapping_version="v1",
                enforced_data_origin=origin,
            )
            for key in source["payload"]:
                saved = integration.save_mapping(
                    connector_id=connector_id,
                    mapping_version="v1",
                    source_path=key,
                    target_kind=kind,
                    target_field=key,
                    transform={},
                )
                integration.confirm_mapping(saved["mappingId"], actor="steward-1")
    return integration, matrix


def _candidate(
    integration: IntegrationService,
    spec: dict[str, Any],
    source_key: str,
    *,
    version: str = "1",
    record_id: str | None = None,
) -> dict[str, Any]:
    kind = spec["kind"]
    source = next(item for item in spec["sources"] if item["key"] == source_key)
    payload = copy.deepcopy(source["payload"])
    payload["kind"] = kind
    payload["authorityStatus"] = "approved"
    dataset = integration.ingest_dataset(
        connector_id=_connector_id(kind, source_key),
        source_record_id=record_id or f"{kind}-{source_key}-{version}",
        payload=payload,
        source_version=version,
    )
    execution = integration.execute_mapping(
        _connector_id(kind, source_key),
        mapping_version="v1",
        actor="steward-1",
        dataset_ids=[dataset["datasetId"]],
    )
    candidates = [item for item in execution["candidates"] if item["targetKind"] == kind]
    assert candidates, execution
    return candidates[0]


def _assemble_production_object(
    integration: IntegrationService,
    spec: dict[str, Any],
) -> dict[str, Any]:
    first, second = spec["sources"]
    first_candidate = _candidate(integration, spec, first["key"], version="1")
    first_result = integration.promote_candidate(
        first_candidate["candidateId"], actor="steward-1"
    )
    assert first_result["outcome"] == "STAGED_INCOMPLETE", first_result
    second_candidate = _candidate(integration, spec, second["key"], version="1")
    second_result = integration.promote_candidate(
        second_candidate["candidateId"], actor="steward-1"
    )
    assert second_result["outcome"] == "PROMOTED", second_result
    obj = second_result["object"]
    assert obj["dataOrigin"] == "production"
    assert obj["authorityStatus"] == "approved"
    return obj


def _fdl_execution(
    ident: str,
    *,
    started_at: str,
    completed_at: str,
    result_code: str,
) -> dict[str, Any]:
    return {
        "kind": "OperationExecution",
        "id": ident,
        "revision": "rev-001",
        "dataOrigin": "production",
        "authorityStatus": "approved",
        "temporalGroup": "historical_current_state",
        "sourceSystem": "MES",
        "sourceRecordId": f"rec-{ident}",
        "occurredAt": started_at,
        "receivedAt": completed_at,
        "recordedAt": completed_at,
        "executionState": "COMPLETED",
        "roleRef": _ref("ManufacturingRole", "role-valve-assembly"),
        "operationDefRef": _ref("OperationDefinition", "op-cnc-01"),
        "phaseExecutions": [
            {
                "phaseCode": "PH-ASSEMBLY",
                "sequenceNo": 1,
                "phaseName": "总装",
                "executionState": "COMPLETED",
                "startedAt": started_at,
                "completedAt": completed_at,
                "resultCode": result_code,
            }
        ],
    }


def _fdl_frame(
    ident: str,
    *,
    occurred_at: str,
    state: str,
    unit_mode: str = "Production",
    reason_code: str | None = None,
) -> dict[str, Any]:
    frame: dict[str, Any] = {
        "kind": "StateFrame",
        "id": ident,
        "revision": "rev-001",
        "dataOrigin": "production",
        "authorityStatus": "approved",
        "temporalGroup": "historical_current_state",
        "roleId": "role-valve-assembly",
        "assetId": "asset-valve-station-01",
        "packmlState": state,
        "unitMode": unit_mode,
        "occurredAt": occurred_at,
        "receivedAt": occurred_at,
        "recordedAt": occurred_at,
    }
    if reason_code is not None:
        frame["stateReasonCode"] = reason_code
    return frame


def test_combo2_anylo_dfactory_cdm_uns_udl_fdl_closure(tmp_path: Path) -> None:
    runtime_dir = tmp_path / "combo2-runtime"
    runtime_dir.mkdir(parents=True)
    db_path = runtime_dir / "test_ledger.db"
    ledger = UnifiedLedgerStore(db_path)
    specs = [_spec(kind) for kind in ("MaterialDefinition", "CalendarProfile", "OperationDefinition")]
    integration, _matrix = _setup_integration(ledger, specs, origin="production")
    objects = {
        spec["kind"]: _assemble_production_object(integration, spec) for spec in specs
    }
    _insert_official_object(ledger, _valve_site())

    for external_system, external_id, kind in (
        ("ANYLO", "ANYLO-MAT-AL-6061", "MaterialDefinition"),
        ("DFACTORY", "DFACTORY-CAL-SH-3SHIFT", "CalendarProfile"),
        ("CDM_UNS", "CDM-OP-CNC-01", "OperationDefinition"),
    ):
        obj = objects[kind]
        report = ledger.upsert_external_id_map(
            _map_record(
                external_system=external_system,
                external_id=external_id,
                external_version="2026.1",
                mapping_ref=f"map-{external_system.lower()}-{kind.lower()}",
                target_ref=_ref(kind, obj["id"], obj["revision"]),
            ),
            actor="steward-1",
        )
        assert report.passed, [issue.to_dict() for issue in report.issues]
    ledger.close()

    app = create_app(runtime_dir=runtime_dir, initial_env="test")
    with TestClient(app) as client:
        svc = app.state.service
        bundle_response = client.get(
            "/api/v1/anchor-bundle",
            params={"siteId": "site-sh-01", "asOf": "2030-01-01T00:00:00Z"},
        )
        assert bundle_response.status_code == 200, bundle_response.text
        bundle = bundle_response.json()
        assert set(bundle["anchors"]) == {
            "Site",
            "MaterialDefinition",
            "CalendarProfile",
            "OperationDefinition",
        }
        assert len(bundle["externalIdMaps"]) == 3
        assert verify_anchor_bundle(bundle).passed

        maps_response = client.get(
            "/api/v1/external-id-maps", params={"targetKind": "OperationDefinition"}
        )
        assert maps_response.status_code == 200
        assert maps_response.json()["count"] == 1
        assert maps_response.json()["items"][0]["externalSystem"] == "CDM_UNS"

        # 混入非生产主锚点后，allowNonProduction=false 必须拦截，显式开启才放行
        simulation_anchor = _envelope(
            "PhysicalAsset",
            "asset-sim-001",
            dataOrigin="simulation",
            authorityStatus="candidate_not_approved",
            assetSerialNumber="SIM-001",
            assetClass="CNC_LATHE",
            calibrationStatus="NOT_REQUIRED",
        )
        with svc.ledger.conn:
            _insert_cdm_object(svc.ledger.conn, simulation_anchor)
        blocked = client.get(
            "/api/v1/anchor-bundle",
            params={"siteId": "site-sh-01", "asOf": "2030-01-01T00:00:00Z"},
        )
        assert blocked.status_code == 400
        assert blocked.json()["errorCode"] == E_ANCHOR_BUNDLE_INVALID
        allowed = client.get(
            "/api/v1/anchor-bundle",
            params={
                "siteId": "site-sh-01",
                "asOf": "2030-01-01T00:00:00Z",
                "allowNonProduction": "true",
            },
        )
        assert allowed.status_code == 200
        assert any(
            item["id"] == "asset-sim-001"
            for item in allowed.json()["anchors"]["PhysicalAsset"]
        )

        fdl_objects = [
            _fdl_execution(
                "exec-combo2-pass",
                started_at="2026-12-28T00:05:00Z",
                completed_at="2026-12-28T00:05:12Z",
                result_code="PASS",
            ),
            _fdl_execution(
                "exec-combo2-fail",
                started_at="2026-12-28T00:06:00Z",
                completed_at="2026-12-28T00:06:18Z",
                result_code="FAIL",
            ),
            _fdl_frame(
                "frame-combo2-1",
                occurred_at="2026-12-28T00:10:00Z",
                state="Execute",
            ),
            _fdl_frame(
                "frame-combo2-2",
                occurred_at="2026-12-28T00:11:00Z",
                state="Execute",
                unit_mode="Changeover",
            ),
            _fdl_frame(
                "frame-combo2-3",
                occurred_at="2026-12-28T00:11:20Z",
                state="Held",
                reason_code="VACUUM_PUMP_OVERHEAT",
            ),
            _fdl_frame(
                "frame-combo2-4",
                occurred_at="2026-12-28T00:12:20Z",
                state="Execute",
            ),
            _fdl_frame(
                "frame-combo2-5",
                occurred_at="2026-12-28T00:13:00Z",
                state="Stopped",
            ),
        ]
        with svc.ledger.conn:
            for obj in fdl_objects:
                _insert_cdm_object(svc.ledger.conn, obj)

        before_query = _snapshot_database(svc.ledger.conn)
        fdl_response = client.get(
            "/api/v1/fdl/calibration",
            params={"windowStart": WINDOW_START, "windowEnd": WINDOW_END},
        )
        assert fdl_response.status_code == 200, fdl_response.text
        feed = fdl_response.json()
        assert feed["isProductionCalibration"] is True
        cycle_buckets = [
            bucket
            for bucket in feed["buckets"]
            if bucket["operationDefId"] == "op-cnc-01"
            and bucket["phaseCode"] == "PH-ASSEMBLY"
            and bucket["unitMode"] == "UNKNOWN"
        ]
        assert len(cycle_buckets) == 1
        cycle = cycle_buckets[0]["cycleTimeSec"]
        assert cycle["sampleCount"] == 2
        assert cycle["mean"] == 15.0
        yield_metrics = cycle_buckets[0]["yieldMetrics"]
        assert yield_metrics["passCount"] == 1
        assert yield_metrics["failCount"] == 1
        assert yield_metrics["firstPassYield"] == 0.5

        changeover_buckets = [
            bucket
            for bucket in feed["buckets"]
            if bucket["operationDefId"] is None and bucket["unitMode"] == "Changeover"
        ]
        assert len(changeover_buckets) == 1
        assert changeover_buckets[0]["changeoverTimeSec"]["sampleCount"] == 1
        assert changeover_buckets[0]["changeoverTimeSec"]["mean"] == 20.0
        reliability = feed["reliabilityByAsset"][0]
        assert reliability["assetId"] == "asset-valve-station-01"
        assert reliability["executeSec"] == 120.0
        assert reliability["abnormalIncidentCount"] == 1
        assert reliability["totalDowntimeSec"] == 60.0
        assert reliability["mttrSec"] == 60.0
        assert reliability["mtbfSec"] == 120.0
        assert reliability["availability"] == pytest.approx(120.0 / 180.0)
        assert reliability["topReasons"][0]["stateReasonCode"] == "VACUUM_PUMP_OVERHEAT"

        # 仅按 operationDefId 过滤时仍保留设备级换型桶（operationDefId=None）
        filtered = client.get(
            "/api/v1/fdl/calibration",
            params={
                "windowStart": WINDOW_START,
                "windowEnd": WINDOW_END,
                "operationDefId": "op-cnc-01",
            },
        )
        assert filtered.status_code == 200
        assert any(
            bucket["operationDefId"] is None
            and bucket["unitMode"] == "Changeover"
            for bucket in filtered.json()["buckets"]
        )
        after_query = _snapshot_database(svc.ledger.conn)
        assert before_query == after_query


# ---------------------------------------------------------------------------
# W3-04 审查整改：发布包携带 sc_cdm_core、闭环本地回环代理隔离、ledger 零反向依赖
# ---------------------------------------------------------------------------


def test_ledger_store_has_no_control_plane_import() -> None:
    source = (ROOT_DIR / "ledger" / "store.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported_modules: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_modules.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported_modules.append(node.module)
    assert not any(
        name == "control_plane" or name.startswith("control_plane.")
        for name in imported_modules
    ), f"ledger/store.py 不得反向导入 control_plane，实际导入: {imported_modules}"


def test_ledger_external_id_map_validation_is_self_contained(tmp_path: Path) -> None:
    ledger = UnifiedLedgerStore(tmp_path / "ledger.db")
    try:
        invalid_cases = [
            _map_record(external_system=" "),
            _map_record(external_id=""),
            _map_record(external_version=""),
            _map_record(target_ref=_ref("bad-kind", "role-cnc-01")),
            _map_record(target_ref=_ref("ManufacturingRole", " role-cnc-01 ")),
            _map_record(target_ref=_ref("ManufacturingRole", "role\n-cnc-01")),
            _map_record(target_ref=_ref("ManufacturingRole", "role-cnc-01", "rev-001 ")),
            _map_record(target_ref=_ref("ManufacturingRole", "role-cnc-01", "LATEST")),
            _map_record(target_ref={"kind": "ManufacturingRole", "id": "role-cnc-01"}),
        ]
        for index, record in enumerate(invalid_cases):
            report = ledger.upsert_external_id_map(record)
            assert not report.passed, f"invalid case #{index} 不应通过: {record!r}"
            assert report.has_code(E_EXTERNAL_ID_MAP_INVALID)
            assert ledger.list_external_id_maps() == []

        valid = ledger.upsert_external_id_map(
            _map_record(
                external_system="MES",
                external_id="ROLE-CNC-01",
                external_version="v1",
                mapping_ref="map-mes-role-cnc-01",
                target_ref=_ref("ManufacturingRole", "role-cnc-01"),
            )
        )
        assert valid.passed, [issue.to_dict() for issue in valid.issues]
    finally:
        ledger.close()


def test_closed_loop_client_trust_env_isolates_local_and_keeps_remote_proxy() -> None:
    class _DummyClosedLoopService:
        ledger = None
        scenario = {"closedLoop": {}}

    local = ClosedLoopService(
        _DummyClosedLoopService(),
        simulator_base_url="http://localhost:8080",
    )
    try:
        assert local._client().trust_env is False
    finally:
        local.close()

    remote = ClosedLoopService(
        _DummyClosedLoopService(),
        simulator_base_url="https://erp.example.com",
    )
    try:
        assert remote._client().trust_env is True
    finally:
        remote.close()


def test_release_package_bundles_sc_cdm_core_and_imports_isolated(tmp_path: Path) -> None:
    result = build_release_package(tmp_path / "release")
    package_path = Path(result["packagePath"])
    expected_schema_names = {
        "BOMDefinition",
        "BOPRoute",
        "CalendarProfile",
        "ManufacturingRole",
        "MaterialDefinition",
        "OperationDefinition",
        "OrderDemand",
        "PhysicalAsset",
        "Site",
        "WorkOrder",
    }
    expected_schemas = {
        f"packages/sc_cdm_core/schemas/anchors/{name}.schema.json"
        for name in expected_schema_names
    } | {"packages/sc_cdm_core/schemas/common/metadata.schema.json"}

    extracted = tmp_path / "isolated_extract"
    with zipfile.ZipFile(package_path) as zf:
        names = set(zf.namelist())
        assert "packages/sc_cdm_core/__init__.py" in names
        assert expected_schemas <= names
        bundled_schemas = [
            name
            for name in names
            if name.startswith("packages/sc_cdm_core/schemas/") and name.endswith(".schema.json")
        ]
        assert len(bundled_schemas) == 11
        assert not any("dirty_sandbox" in name for name in names)
        assert not any(
            part.endswith(".egg-info")
            for name in names
            for part in Path(name).parts
        )
        zf.extractall(extracted)

    probe = (
        "import importlib.util, site, sys\n"
        "from pathlib import Path\n"
        f"sys.path.insert(0, {str(extracted)!r})\n"
        # 本地云主机把部分三方依赖装在 user site，python -I 默认忽略 user site；
        # 仅在三方依赖缺失时补 user site，仓库根目录始终不进入 sys.path。
        "if importlib.util.find_spec('paho') is None:\n"
        "    user_site = site.getusersitepackages()\n"
        "    if user_site:\n"
        "        sys.path.append(user_site)\n"
        "import control_plane.anchor_bundle\n"
        "from control_plane.integration import _core_schema_facts\n"
        "facts = _core_schema_facts('MaterialDefinition', Path('profiles/schemas'))\n"
        "assert facts is not None and facts[0] and facts[1], facts\n"
        "print('SC_CDM_CORE_IMPORT_OK')\n"
    )
    proc = subprocess.run(
        [sys.executable, "-I", "-c", probe],
        cwd=str(extracted),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "SC_CDM_CORE_IMPORT_OK" in proc.stdout

    # egg-info 目录段必须被排除：用临时根目录构造假包树验证真实 zip 产物
    fake_root = tmp_path / "fake_root"
    for rel in (
        "packages/sc_cdm_core/__init__.py",
        "packages/sc_cdm_core.egg-info/PKG-INFO",
        "simulator/dirty_db_sandbox.py",
        "adapters/sql_readonly.py",
    ):
        path = fake_root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# fixture\n", encoding="utf-8")
    fake_result = build_release_package(tmp_path / "fake_release", root_dir=fake_root)
    with zipfile.ZipFile(Path(fake_result["packagePath"])) as zf:
        fake_names = set(zf.namelist())
    assert "packages/sc_cdm_core/__init__.py" in fake_names
    assert "adapters/sql_readonly.py" in fake_names
    assert not any("dirty_sandbox" in name for name in fake_names)
    assert not any(
        part.endswith(".egg-info")
        for name in fake_names
        for part in Path(name).parts
    )
