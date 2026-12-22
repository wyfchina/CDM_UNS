"""PC-3 Docker 集成测试：模拟器 REST 连接器、故障分类、映射候选与正式对象流转。

运行前提：`docker compose up -d --build` 已启动 emqx、iotdb、simulator（localhost:8080）。
"""

from __future__ import annotations

import json
from pathlib import Path
import urllib.error
import urllib.request
import uuid

import pytest

from adapters.simulator_rest import SimulatorRestConnector
from control_plane.integration import IntegrationService
from ledger.store import UnifiedLedgerStore

pytestmark = pytest.mark.integration

SIMULATOR_URL = "http://localhost:8080"
SIMULATOR_AUTH = {"Authorization": "Bearer sim-dev-key", "Content-Type": "application/json"}


def _admin(method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(f"{SIMULATOR_URL}{path}", data=data, headers=SIMULATOR_AUTH, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def test_pc3_live_simulator_connector_faults_and_mapping_flow(tmp_path: Path) -> None:
    status, payload = _admin("POST", "/sim/v1/admin/reset", {})
    assert status == 200 and payload["source"] == "simulated"

    ledger = UnifiedLedgerStore(tmp_path / "pc3_live_sim.db")
    service = IntegrationService(ledger, environment="test", config_version="1.0.0")
    plugin = SimulatorRestConnector(base_url=SIMULATOR_URL, api_key="sim-dev-key", timeout_sec=5.0)
    service.register_plugin("sim-live-erp", plugin, system_kind="ERP", connector_type="rest")
    run_tag = uuid.uuid4().hex[:8]
    try:
        health = service.health_check("sim-live-erp")
        assert health["status"] == "HEALTHY" and health["details"]["simulatorStatus"] == "HEALTHY"

        # 暂时故障：模拟器故障档注入 503 E_TRANSIENT，控制面按指数退避重试后成功
        status, _ = _admin("POST", "/sim/v1/admin/fault-profiles", {
            "profileId": f"pc3-transient-{run_tag}",
            "match": {"system": "ERP", "operation": "read-work-orders"},
            "fault": {"type": "TRANSIENT_ERROR", "remainingCount": 1, "message": "pc3 transient"},
        })
        assert status == 200
        read = service.invoke("sim-live-erp", "read-work-orders", {}, actor="op", idempotency_key=f"pc3-read-{run_tag}")
        assert read.status == "SUCCEEDED" and read.attempts == 2
        assert [item.get("backoffMs") for item in read.retry_history if "backoffMs" in item] == [50]
        work_order = read.response["items"][0]

        # 写操作超时：结果不明确进入 NEEDS_RECONCILIATION，不自动显示成功
        status, _ = _admin("POST", "/sim/v1/admin/fault-profiles", {
            "profileId": f"pc3-timeout-{run_tag}",
            "match": {"system": "MES", "operation": "write-adopt-work-order"},
            "fault": {"type": "TIMEOUT", "remainingCount": 1, "message": "pc3 write timeout"},
        })
        assert status == 200
        write_timeout = service.invoke(
            "sim-live-erp", "write-adopt-work-order",
            {"workOrderId": work_order["workOrderId"], "actor": "pc3-operator"},
            actor="op", idempotency_key=f"pc3-write-timeout-{run_tag}",
        )
        assert write_timeout.status == "NEEDS_RECONCILIATION"
        assert write_timeout.error_category == "TIMEOUT" and write_timeout.attempts == 1
        assert write_timeout.reconciliation_status == "NEEDS_RECONCILIATION"

        # 清理故障后以新幂等键写成功
        assert _admin("POST", "/sim/v1/admin/reset", {})[0] == 200
        read2 = service.invoke("sim-live-erp", "read-work-orders", {}, actor="op", idempotency_key=f"pc3-read2-{run_tag}")
        assert read2.status == "SUCCEEDED"
        work_order = read2.response["items"][0]
        write_ok = service.invoke(
            "sim-live-erp", "write-adopt-work-order",
            {"workOrderId": work_order["workOrderId"], "actor": "pc3-operator"},
            actor="op", idempotency_key=f"pc3-write-{run_tag}",
        )
        assert write_ok.status == "SUCCEEDED" and write_ok.response["data"]["orderStatus"] == "IN_PROGRESS"
        work_order = {**work_order, "orderStatus": write_ok.response["data"]["orderStatus"]}

        # 数据经连接器 -> 数据集 -> 映射 -> 只读候选 -> 经校验正式对象
        dataset = service.ingest_dataset(
            connector_id="sim-live-erp", source_record_id=work_order["workOrderId"],
            payload={**work_order, "source": "simulated", "dataOrigin": "simulation",
                     "sourceVersion": str(work_order.get("sourceVersion") or "1")},
        )
        assert dataset["created"] is True
        for source_path, target_kind, target_field, transform in [
            ("workOrderId", "WorkOrder", "workOrderId", {"trim": True}),
            ("workOrderCode", "WorkOrder", "workOrderCode", {"trim": True}),
            ("productCode", "WorkOrder", "productCode", {"trim": True}),
            ("targetQuantity", "WorkOrder", "targetQuantity", {"number": True}),
            ("assignedRoleId", "WorkOrder", "assignedRoleId", {"trim": True}),
        ]:
            saved = service.save_mapping(
                connector_id="sim-live-erp", source_path=source_path, target_kind=target_kind,
                target_field=target_field, transform=transform,
            )
            service.confirm_mapping(saved["mappingId"], actor="steward-1")
        execution = service.execute_mapping("sim-live-erp", actor="steward-1")
        assert execution["candidateCount"] == 1
        candidate = execution["candidates"][0]
        assert "orderStatus" not in candidate["candidate"]
        assert candidate["status"] == "READ_ONLY_CANDIDATE"
        assert candidate["authorityStatus"] == "candidate_not_approved"
        # v0.6 Stage 2：ERP 单组先暂存，补齐 PLM 工艺片段后拼装晋升
        staged = service.promote_candidate(candidate["candidateId"], actor="steward-1")
        assert staged["outcome"] == "STAGED_INCOMPLETE"
        assert staged["status"] == "STAGED_IN_ASSEMBLY"
        assert staged["assembly"]["missingRequiredGroups"] == ["plm_process"]
        with ledger.conn:
            assert ledger.conn.execute(
                "SELECT COUNT(*) FROM cdm_objects WHERE kind = 'WorkOrder' AND id = ?",
                (work_order["workOrderId"],),
            ).fetchone()[0] == 0
        service.register_plugin("sim-live-plm", plugin, system_kind="PLM", connector_type="rest")
        for source_path, target_field in [
            ("adoptedBopRouteRef", "adoptedBopRouteRef"),
            ("adoptedOperationRef", "adoptedOperationRef"),
            ("adoptedProcessStandards", "adoptedProcessStandards"),
            ("frozenToleranceSpecs", "frozenToleranceSpecs"),
        ]:
            saved = service.save_mapping(
                connector_id="sim-live-plm", source_path=source_path, target_kind="WorkOrder",
                target_field=target_field, transform={},
            )
            service.confirm_mapping(saved["mappingId"], actor="steward-1")
        plm_dataset = service.ingest_dataset(
            connector_id="sim-live-plm",
            source_record_id=f"{work_order['workOrderId']}:plm-process",
            payload={
                "kind": "WorkOrder", "objectKind": "WorkOrder", "workOrderId": work_order["workOrderId"],
                "adoptedBopRouteRef": {"kind": "BOPRoute", "id": "bop-sim-thruster-01", "revision": "rev-001"},
                "adoptedOperationRef": {"kind": "OperationDefinition", "id": "op-torque-seal-10", "revision": "rev-001"},
                "adoptedProcessStandards": [{"kind": "ProcessStandard", "id": "std-sim-torque-01", "revision": "rev-001"}],
                "frozenToleranceSpecs": [{
                    "pointId": "pt-torque-nm", "workPointCode": "WP-FLANGE-BOLT-01",
                    "standardRef": {"kind": "ProcessStandard", "id": "std-sim-torque-01", "revision": "rev-001"},
                    "targetValue": 32.5, "lowerLimit": 30.0, "upperLimit": 35.0, "engineeringUnit": "N·m",
                }],
                "dataOrigin": "simulation", "sourceVersion": "1",
            },
            source_version="1",
        )
        plm_exec = service.execute_mapping(
            "sim-live-plm", mapping_version="v1", actor="steward-1", dataset_ids=[plm_dataset["datasetId"]]
        )
        plm_candidate = next(c for c in plm_exec["candidates"] if c["targetKind"] == "WorkOrder")
        promoted = service.promote_candidate(plm_candidate["candidateId"], actor="steward-1")
        assert promoted["status"] == "PROMOTED"
        assert promoted["object"]["dataOrigin"] == "simulation"
        assert promoted["object"]["authorityStatus"] == "candidate_not_approved"
        assert promoted["object"]["kind"] == "WorkOrder"
        with ledger.conn:
            official = ledger.conn.execute(
                "SELECT payload_json FROM cdm_objects WHERE kind = 'WorkOrder' AND id = ? AND revision = ?",
                (promoted["object"]["id"], promoted["object"]["revision"]),
            ).fetchone()
        assert official is not None
        assert json.loads(official[0])["authorityStatus"] == "candidate_not_approved"
        provenance = service.get_revision_provenance("WorkOrder", promoted["object"]["id"], promoted["object"]["revision"])
        assert provenance["computedFields"]["toleranceSpecCount"] == 1
    finally:
        _admin("POST", "/sim/v1/admin/reset", {})
        plugin.close()
        ledger.close()