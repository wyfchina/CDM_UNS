"""验证上游 3 项契约缺口修复、三层隔离约束与 vc 隔离环境回放适配器闭环。"""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3

from fastapi.testclient import TestClient
import pytest

from control_plane.app import create_app
from core.config_loader import load_site_config
from core.errors import E_CONFIG_INVALID, E_GOV_NON_PROD_FIELD_VERIFIED_FORBIDDEN
from core.governance import validate_governance
from core.schema_loader import SchemaRegistryValidator
from ledger.store import UnifiedLedgerStore
from scripts.validate_contracts import check_core_isolation

ROOT_DIR = Path(__file__).resolve().parents[1]


def _iso_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def test_bugs_cdm_001_002_003_fixed_in_core_and_schemas(tmp_path: Path) -> None:
    """核验 BUG-CDM-001/002/003 已在核心契约、Schema 与数据库表级约束完整修复。"""
    registry = SchemaRegistryValidator(ROOT_DIR / "profiles" / "schemas")
    now = _iso_now()

    # BUG-CDM-001: runtime/parameter.schema.json 强制必填 dataOrigin 与 authorityStatus
    missing_gov_param = {
        "dataClass": "parameter",
        "schemaVersion": "0.3.0",
        "parameterSetRef": {"kind": "ProcessStandard", "id": "std-torque-32nm", "revision": "rev-001"},
        "values": {"rampSpeedRpm": 45},
        "occurredAt": now,
        "receivedAt": now,
    }
    r1 = registry.validate("runtime/parameter.schema.json", missing_gov_param)
    assert not r1.passed

    valid_param = {
        **missing_gov_param,
        "dataOrigin": "simulation",
        "authorityStatus": "candidate_not_approved",
    }
    assert registry.validate("runtime/parameter.schema.json", valid_param).passed

    # BUG-CDM-002: 运行帧严格禁用额外字段，拦截已废除旧时间戳 sampledAt / observedAt
    metric_with_sampled_at = {
        "dataClass": "metric",
        "schemaVersion": "0.3.0",
        "pointId": "pt-torque-nm",
        "value": 32.1,
        "unit": "N·m",
        "sequenceNumber": 1,
        "qualityCode": "Good",
        "dataOrigin": "simulation",
        "authorityStatus": "candidate_not_approved",
        "occurredAt": now,
        "receivedAt": now,
        "sampledAt": now,
    }
    assert not registry.validate("runtime/metric.schema.json", metric_with_sampled_at).passed

    state_with_observed_at = {
        "dataClass": "state",
        "schemaVersion": "0.3.0",
        "roleId": "role-tightening-03",
        "assetId": "asset-nutrunner-07",
        "packmlState": "Execute",
        "qualityCode": "Good",
        "dataOrigin": "simulation",
        "authorityStatus": "candidate_not_approved",
        "occurredAt": now,
        "receivedAt": now,
        "observedAt": now,
    }
    assert not registry.validate("runtime/state.schema.json", state_with_observed_at).passed

    param_with_sampled_at = {**valid_param, "sampledAt": now}
    assert not registry.validate("runtime/parameter.schema.json", param_with_sampled_at).passed

    # BUG-CDM-003: 非 production 来源严禁标记 field_verified（Python 核心 + SQLite CHECK 双重拦截）
    for origin, env in (("simulation", "vc"), ("synthetic_demo", "test")):
        gov = validate_governance(origin, "field_verified", environment=env)
        assert not gov.passed
        assert gov.has_code(E_GOV_NON_PROD_FIELD_VERIFIED_FORBIDDEN)

    store = UnifiedLedgerStore(tmp_path / "ledger_guard.db")
    try:
        with pytest.raises(sqlite3.IntegrityError):
            store.conn.execute(
                """
                INSERT INTO cdm_objects (
                    kind, id, revision, external_version, mapping_ref,
                    data_origin, authority_status, temporal_group,
                    source_system, source_record_id, source_location, content_sha256,
                    occurred_at, received_at, recorded_at, payload_json
                ) VALUES (?, ?, ?, NULL, NULL, ?, ?, ?, ?, ?, NULL, NULL, ?, ?, ?, ?)
                """,
                (
                    "WorkOrder",
                    "wo-illegal-fv",
                    "rev-001",
                    "simulation",
                    "field_verified",
                    "planned_future",
                    "VC_TEST",
                    "src-1",
                    now,
                    now,
                    now,
                    "{}",
                ),
            )
    finally:
        store.close()


def test_three_layer_isolation_and_vc_site_config() -> None:
    """验证核心层零反向依赖/零工具硬编码，且 vc 隔离配置独立通过校验与 DAG 阻断。"""
    ok, violations = check_core_isolation()
    assert ok and violations == []

    cfg, dag, rep = load_site_config(ROOT_DIR / "data" / "sites" / "vc" / "config.json")
    assert rep.passed
    assert cfg["environment"] == "vc"
    assert cfg["dataOrigin"] == "simulation"
    del_rep = dag.check_delete_allowed("point:pt-torque-nm")
    assert not del_rep.passed and del_rep.has_code("E_CONFIG_DELETE_BLOCKED")


def test_vc_replay_adapter_scenarios_and_env_isolation(tmp_path: Path) -> None:
    """验证跨环境隔离拦截、NORMAL/OOT/ASSET_SWAP_08 回放闭环、坏帧拒收与简化事件忽略。"""
    app = create_app(runtime_dir=tmp_path / "runtime", initial_env="test")
    now = _iso_now()
    normal_bundle = {
        "scenarioMode": "NORMAL",
        "environment": "vc",
        "dataOrigin": "simulation",
        "authorityStatus": "candidate_not_approved",
        "runtimeFrames": [
            {
                "dataClass": "state",
                "schemaVersion": "0.3.0",
                "roleId": "role-tightening-03",
                "assetId": "asset-nutrunner-07",
                "packmlState": "Execute",
                "qualityCode": "Good",
                "dataOrigin": "simulation",
                "authorityStatus": "candidate_not_approved",
                "occurredAt": now,
                "receivedAt": now,
            },
            {
                "dataClass": "metric",
                "schemaVersion": "0.3.0",
                "pointId": "pt-torque-nm",
                "value": 32.15,
                "unit": "N·m",
                "sequenceNumber": 1,
                "qualityCode": "Good",
                "roleId": "role-tightening-03",
                "assetId": "asset-nutrunner-07",
                "dataOrigin": "simulation",
                "authorityStatus": "candidate_not_approved",
                "occurredAt": now,
                "receivedAt": now,
            },
            {
                "dataClass": "metric",
                "schemaVersion": "0.3.0",
                "pointId": "pt-helium-leak-rate",
                "value": 3.0e-9,
                "unit": "Pa·m3/s",
                "sequenceNumber": 2,
                "qualityCode": "Good",
                "roleId": "role-tightening-03",
                "assetId": "asset-helium-02",
                "dataOrigin": "simulation",
                "authorityStatus": "candidate_not_approved",
                "occurredAt": now,
                "receivedAt": now,
            },
        ],
        "cloudEvents": [{"type": "ProcessParameterRecorded", "data": {"torque": 32.15}}],
    }

    with TestClient(app) as client:
        # 1. test 环境下投递 vc 导出包必须被环境隔离门禁阻断
        cross_env = client.post("/api/v1/workbench/replay-vc-bundle", json={"bundle": normal_bundle})
        assert cross_env.status_code == 400
        assert cross_env.json()["errorCode"] == E_CONFIG_INVALID

        # 2. 切换至 vc 隔离环境并导入工单
        sw = client.post("/api/v1/environment", json={"environment": "vc"})
        assert sw.status_code == 200 and sw.json()["environment"] == "vc"
        assert client.post("/api/v1/workbench/work-orders/import").status_code == 200

        # 回放 NORMAL：入账 PASS，连接状态转为 RECEIVING，简化 cloudEvents 不直写账本
        r_norm = client.post("/api/v1/workbench/replay-vc-bundle", json={"bundle": normal_bundle})
        assert r_norm.status_code == 200
        b_norm = r_norm.json()
        assert b_norm["accepted"] is True
        assert b_norm["acceptedMetricCount"] == 2
        assert b_norm["acceptedStateCount"] == 1
        assert b_norm["ignoredSimplifiedCloudEventsCount"] == 1
        assert all(m["resultCode"] == "PASS" for m in b_norm["acceptedMetrics"])

        conns = {c["assetId"]: c for c in client.get("/api/v1/asset-connections").json()["items"]}
        assert conns["asset-nutrunner-07"]["status"] == "RECEIVING"
        assert conns["asset-helium-02"]["status"] == "RECEIVING"

        # 实时 UNS 环形流应记录 vc/ 前缀 state 与 metric 帧
        live = client.get("/api/v1/uns/live-messages?limit=50").json()["items"]
        assert any(m["topic"].startswith("vc/uns/") and m["dataClass"] == "state" for m in live)

        # 3. 回放含 sampledAt 的非法运行帧（BUG-CDM-002 防护） -> 拒收并写入问题队列
        bad_bundle = json.loads(json.dumps(normal_bundle))
        bad_bundle["runtimeFrames"] = [{**normal_bundle["runtimeFrames"][1], "sampledAt": now}]
        r_bad = client.post("/api/v1/workbench/replay-vc-bundle", json={"bundle": bad_bundle})
        assert r_bad.status_code == 200
        assert r_bad.json()["accepted"] is False
        assert r_bad.json()["rejectedCount"] == 1

        # 4. 超差扭矩 (35.8 N·m) -> FAIL + 自动建 NCR -> 阻断质量门
        oot_bundle = json.loads(json.dumps(normal_bundle))
        oot_bundle["scenarioMode"] = "TORQUE_OUT_OF_TOLERANCE"
        oot_bundle["runtimeFrames"] = [{**normal_bundle["runtimeFrames"][1], "value": 35.8, "sequenceNumber": 9}]
        r_oot = client.post("/api/v1/workbench/replay-vc-bundle", json={"bundle": oot_bundle}).json()
        assert r_oot["accepted"] is True
        assert r_oot["acceptedMetrics"][0]["resultCode"] == "FAIL"
        assert r_oot["acceptedMetrics"][0]["ncrId"] is not None
        assert client.post(
            "/api/v1/workbench/quality-gate/release",
            json={"productSnId": "sn-thruster-0009", "publisherId": "qms_publisher"},
        ).status_code == 409

        # 5. ASSET_SWAP_08：未切换主备时报告 mismatch；切换发布后由 asset-nutrunner-08 入账
        swap_bundle = json.loads(json.dumps(normal_bundle))
        swap_bundle["scenarioMode"] = "ASSET_SWAP_08"
        swap_bundle["runtimeFrames"] = [
            {**normal_bundle["runtimeFrames"][1], "assetId": "asset-nutrunner-08", "value": 32.02, "sequenceNumber": 10}
        ]
        r_sw1 = client.post("/api/v1/workbench/replay-vc-bundle", json={"bundle": swap_bundle}).json()
        assert len(r_sw1["assetMismatches"]) == 1

        assert client.post(
            "/api/v1/config/draft/role-mapping",
            json={"roleId": "role-tightening-03", "assetId": "asset-nutrunner-08", "active": True},
        ).status_code == 200
        assert client.post("/api/v1/config/draft/publish").json()["published"] is True

        r_sw2 = client.post("/api/v1/workbench/replay-vc-bundle", json={"bundle": swap_bundle}).json()
        assert len(r_sw2["assetMismatches"]) == 0
        assert r_sw2["acceptedMetrics"][0]["resolvedAssetId"] == "asset-nutrunner-08"

        # 6. test 隔离环境账本未受 vc 污染
        assert client.post("/api/v1/environment", json={"environment": "test"}).status_code == 200
        wb_test = client.get("/api/v1/workbench/station/role-tightening-03").json()
        assert wb_test["activeWorkOrder"] is None
        assert len(wb_test["parameterRecords"]) == 0
