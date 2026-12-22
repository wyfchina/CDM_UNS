"""PC-6 第二业务场景（物料批次影响分析）配置隔离、适配器复用、事件与 HTTP 测试。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
import pytest

from control_plane.app import create_app
from control_plane.authorization import is_action_allowed, resolve_actor_role
from control_plane.deployment import load_deployment_profile
from control_plane.lot_impact import LotImpactError, LotImpactService
from control_plane.service import ControlPlaneService
from simulator.app import SimulatorSettings, create_simulator_app
from simulator.events import build_cloud_event
from simulator.state import SimulatorState

ROOT = Path(__file__).resolve().parents[1]
SITE_CONFIG = ROOT / "data" / "sites" / "lot-impact" / "config.json"
SCENARIO_CONFIG = ROOT / "data" / "scenarios" / "material-lot-impact.json"
DATASET = ROOT / "simulator" / "sample_dataset_lot_impact_v1.json"
SIM_HEADERS = {"Authorization": "Bearer sim-dev-key"}
LOT_HEADERS = {"X-Actor-Id": "lot-controller-1", "X-Actor-Role": "lot-controller"}
COMPLETE_LOT = "lot-sim-bolt-002"
INCOMPLETE_LOT = "lot-sim-seal-003"


def _simulator(dataset_path: Path = DATASET) -> TestClient:
    app = create_simulator_app(
        settings=SimulatorSettings(
            api_keys=["sim-dev-key"],
            expired_keys=["expired-key"],
            mqtt_enabled=False,
            dataset_path=str(dataset_path),
        )
    )
    return TestClient(app, base_url="http://sim.test")


def _lot_service(tmp_path: Path) -> tuple[ControlPlaneService, LotImpactService, TestClient]:
    simulator = _simulator()
    service = ControlPlaneService(runtime_dir=tmp_path / "runtime", initial_env="test")
    service.activate_site_config(json.loads(SITE_CONFIG.read_text(encoding="utf-8")))
    adapter = LotImpactService(service, simulator_base_url="http://sim.test", simulator_client=simulator)
    return service, adapter, simulator


def _scalar(service: ControlPlaneService, sql: str, params: tuple[Any, ...] = ()) -> Any:
    row = service.ledger.conn.execute(sql, params).fetchone()
    return row[0] if row else None


def _gap_codes(assessment: dict[str, Any]) -> set[str]:
    return {str(gap.get("code")) for gap in assessment.get("gaps", [])}


def test_pc6_scenario_configuration_isolation_and_deployment_profile(tmp_path: Path) -> None:
    scenario = json.loads(SCENARIO_CONFIG.read_text(encoding="utf-8"))
    assert scenario["scenarioId"] == "material-lot-impact"
    assert scenario["lotImpact"]["fieldMappings"]["MaterialLot"]["supplierCode"] == "supplierCode"
    assert scenario["lotImpact"]["statusModel"]["initialLotStatus"] == "AVAILABLE"
    assert scenario["lotImpact"]["statusModel"]["assessmentStatuses"] == ["OPEN", "ASSESSED", "CONTAINED", "CLOSED"]
    assert scenario["lotImpact"]["events"]["supported"] == ["MaterialLotDispositionChanged", "MaterialConsumptionRecorded"]
    assert scenario["lotImpact"]["completenessRules"]["blockContainmentWhenIncomplete"] is True
    # 不复制核心对象/规范关系：场景仅声明需求引用，由既有平台注册表提供
    assert scenario["scope"]["site"] == "site-x"
    assert scenario["closedLoop"]["loopId"] == "lot-impact-traceability-reuse"

    # 第二套站点配置只声明第二场景，避免覆盖首场景站点配置
    site = json.loads(SITE_CONFIG.read_text(encoding="utf-8"))
    assert site["scenarioId"] == "material-lot-impact"
    assert site["configVersion"] == "0.2.0-lot-impact"
    first_site = json.loads((ROOT / "data" / "sites" / "test" / "config.json").read_text(encoding="utf-8"))
    assert first_site["scenarioId"] == "pilot-tightening-helium"
    assert first_site["configVersion"] != site["configVersion"]

    # 独立部署 profile 可安装校验，且不覆盖首场景双站点示例
    profile = load_deployment_profile(ROOT / "profiles" / "deployment" / "customer-a-lot-impact.example.json")
    assert profile["deploymentId"] == "customer-a-lot-impact-01"
    assert len(profile["factories"]) == 1
    assert profile["factories"][0]["sites"][0]["scenarioId"] == "material-lot-impact"
    assert Path(profile["factories"][0]["sites"][0]["configPath"]).as_posix().endswith("data/sites/lot-impact/config.json")
    first_profile = load_deployment_profile(ROOT / "profiles" / "deployment" / "customer-a-deployment.example.json")
    assert first_profile["deploymentId"] != profile["deploymentId"]
    first_scenarios = [s["scenarioId"] for f in first_profile["factories"] for s in f["sites"]]
    assert "material-lot-impact" not in first_scenarios
    assert first_profile["factories"][0]["sites"][0]["scenarioId"] == "pilot-tightening-helium"

    # 角色矩阵场景隔离：批次控制员可分析/处置但不能执行首场景闭环；首场景角色不能查看/处置批次影响
    assert is_action_allowed("lot-controller", "ViewLotImpact") is True
    assert is_action_allowed("lot-controller", "AssessLotImpact") is True
    assert is_action_allowed("lot-controller", "ApplyLotDisposition") is True
    assert is_action_allowed("lot-controller", "ContainLotImpact") is True
    assert is_action_allowed("lot-controller", "CloseLotImpact") is True
    assert is_action_allowed("lot-controller", "IngestLotImpactEvent") is True
    assert is_action_allowed("lot-controller", "RunClosedLoop") is False
    assert is_action_allowed("line-operator", "ViewLotImpact") is False
    assert is_action_allowed("line-operator", "ApplyLotDisposition") is False
    assert resolve_actor_role("lot-controller-1") == "lot-controller"

    # 首场景（激活默认 pilot 配置）不能运行第二场景适配器，避免错误场景写入
    service = ControlPlaneService(runtime_dir=tmp_path / "runtime-first", initial_env="test")
    with pytest.raises(LotImpactError) as exc_info:
        LotImpactService(service, simulator_base_url="http://sim.test", simulator_client=_simulator())
    assert exc_info.value.code == "E_LOT_IMPACT_SCENARIO_NOT_ACTIVE"
    assert exc_info.value.status_code == 409
    # 首场景账本没有被迁移 6 之外的场景局部对象污染
    assert _scalar(service, "SELECT COUNT(*) FROM lot_impact_assessments") == 0


def test_pc6_simulator_second_dataset_and_endpoints() -> None:
    simulator = _simulator()
    state = SimulatorState(dataset_path=str(DATASET))
    assert state.dataset_version == "sim-dataset-lot-impact-v1"
    counts = state.admin_state()["counts"]
    assert counts["materialLots"] == 3
    assert counts["products"] == 4
    assert counts["materialConsumptions"] == 4
    assert counts["asBuiltRelations"] == 3

    resp = simulator.get(
        "/sim/v1/mes/material-consumptions",
        params={"materialLotId": COMPLETE_LOT}, headers=SIM_HEADERS,
    )
    assert resp.status_code == 200, resp.text
    items = resp.json()["data"]["items"]
    assert {item["productSnId"] for item in items} == {"sn-lot-001", "sn-lot-002"}
    assert sum(float(item["consumedQuantity"]) for item in items) == 10.0

    asbuilt = simulator.get(
        "/sim/v1/mes/as-built-relations",
        params={"materialLotId": INCOMPLETE_LOT}, headers=SIM_HEADERS,
    )
    assert asbuilt.status_code == 200, asbuilt.text
    asbuilt_items = asbuilt.json()["data"]["items"]
    assert {item["productSnId"] for item in asbuilt_items} == {"sn-lot-003"}

    gate = simulator.get("/sim/v1/qms/quality-releases/gate-lot-001", headers=SIM_HEADERS)
    assert gate.status_code == 200, gate.text
    assert gate.json()["data"]["decision"] == "RELEASED"
    param = simulator.get("/sim/v1/mes/process-parameter-records/param-lot-001", headers=SIM_HEADERS)
    assert param.status_code == 200, param.text
    assert param.json()["data"]["measuredValue"] == 32.1

    # 批次处置状态机写入与兼容字段同步
    changed = simulator.post(
        f"/sim/v1/qms/material-lots/{COMPLETE_LOT}/dispositions",
        headers={**SIM_HEADERS, "Idempotency-Key": "pc6-sim-disposition-1"},
        json={"toStatus": "QUARANTINED", "reason": "sim test"},
    )
    assert changed.status_code == 200, changed.text
    record = changed.json()["data"]
    assert record["previousStatus"] == "AVAILABLE"
    assert record["toStatus"] == "QUARANTINED"
    assert record["lotStatus"] == "QUARANTINED"
    assert record["sourceSystem"] == "SIM-QMS"
    lot = simulator.get(f"/sim/v1/wms/material-lots/{COMPLETE_LOT}", headers=SIM_HEADERS).json()["data"]
    assert lot["dispositionStatus"] == "QUARANTINED"
    assert lot["lotStatus"] == "QUARANTINED"
    invalid = simulator.post(
        f"/sim/v1/qms/material-lots/{COMPLETE_LOT}/dispositions",
        headers={**SIM_HEADERS, "Idempotency-Key": "pc6-sim-disposition-2"},
        json={"toStatus": "NOT_A_STATUS"},
    )
    assert invalid.status_code in (400, 409, 422)

    event = build_cloud_event(
        "MaterialLotDispositionChanged",
        {"lotId": COMPLETE_LOT, "toStatus": "QUARANTINED", "reason": "meta check", "sourceVersion": "3"},
    )
    assert event["type"].endswith("MaterialLotDispositionChanged")
    assert event["subject"] == f"MaterialLot/{COMPLETE_LOT}"
    assert event["data"]["materialLotDisposition"]["toStatus"] == "QUARANTINED"
    assert event["data"]["sourceSystem"] == "SIM-QMS"

    consumption_event = build_cloud_event(
        "MaterialConsumptionRecorded",
        {"lotId": COMPLETE_LOT, "productSnId": "sn-lot-001", "consumedQuantity": 1, "sourceVersion": "1"},
    )
    assert consumption_event["type"].endswith("MaterialConsumptionRecorded")
    assert consumption_event["data"]["materialConsumption"]["productSnId"] == "sn-lot-001"
    assert consumption_event["data"]["sourceSystem"] == "SIM-MES"


def test_pc6_complete_lot_sync_assess_quantity_balance_and_traceability_reuse(tmp_path: Path) -> None:
    service, adapter, _simulator = _lot_service(tmp_path)
    try:
        opened = adapter.sync_lot(COMPLETE_LOT, actor="lot-controller-1", role="lot-controller")
        assert opened["status"] == "OPEN"
        assert opened["impactScopeComplete"] is False
        assert opened["revision"] == 1

        assessment = adapter.assess_lot(COMPLETE_LOT, actor="lot-controller-1", role="lot-controller")
        assert assessment["status"] == "ASSESSED"
        assert assessment["impactScopeComplete"] is True
        assert assessment["gaps"] == []
        assert assessment["affectedProductCount"] == 2
        assert [p["productSnId"] for p in assessment["affectedProducts"]] == ["sn-lot-001", "sn-lot-002"]
        assert assessment["traceabilityReuse"] == "ClosedLoopService.product_history"
        balance = assessment["quantityBalance"]
        assert balance["totalQuantity"] == 100.0
        assert balance["consumedQuantity"] == 10.0
        assert balance["remainingQuantity"] == 90.0
        assert balance["inventory"] == {"atSite": 10.0, "stocked": 80.0, "inTransit": 0.0, "total": 90.0}
        assert balance["balanced"] is True
        assert balance["productsByFlowStage"]["AT_SITE"] == 1
        assert balance["productsByFlowStage"]["IN_STOCK"] == 1

        for product in assessment["affectedProducts"]:
            trace = product["traceability"]
            assert trace["provenanceComplete"] is True
            assert trace["traceabilityUrl"] == f"/api/v1/traceability/products/{product['productSnId']}"
            assert trace["facts"]
            assert trace["canonicalRelations"]
            assert all(fact.get("provenanceComplete") is True for fact in trace["facts"])
            required = ("sourceSystem", "sourceRecordId", "sourceVersion", "formedAction", "responsibleActor", "auditEvidence")
            for fact in trace["facts"]:
                for field in required:
                    assert fact.get(field), f"{fact.get('kind')} 缺少 {field}"
            # 来源与版本/形成动作/责任主体可返回
            assert product["product"]["sourceVersion"]
            assert product["product"]["formedByAction"] == "SYNC_LOT_IMPACT_FACT"
            assert product["workOrder"]["id"] == "wo-lot-2026-001"
            assert product["process"]["route"]["id"] == "bop-lot-route-01"
            assert product["process"]["operations"][0]["operationCode"] == "OP-LOT-ASSEMBLY-10"
            assert product["executions"] and product["parameters"] and product["inspections"]
            assert product["qualityGates"] and product["asBuiltRelations"]
            # 权威执行状态保留为 COMPLETED，历史消耗仍经业务动作入账并保留审计
            assert product["executions"][0]["id"].startswith("exec-")
            assert product["executions"][0].get("formedByAction")
            for consumption in product["consumptions"]:
                assert consumption["sourceVersion"]
                assert consumption["actionId"]
                assert consumption["consumedQuantity"] > 0
            current_exec = service._current_object("OperationExecution", product["executions"][0]["id"])
            assert current_exec and current_exec["executionState"] == "COMPLETED"
            assert service._current_object("MaterialLot", COMPLETE_LOT)["dataOrigin"] == "simulation"
            assert service._current_object("MaterialLot", COMPLETE_LOT)["authorityStatus"] == "candidate_not_approved"

        # 历史消耗入账是幂等的：再次同步不重复消耗、不新增业务动作、重放返回同一评估版本
        consumption_count = _scalar(service, "SELECT COUNT(*) FROM material_consumptions WHERE material_lot_id = ?", (COMPLETE_LOT,))
        action_count = _scalar(service, "SELECT COUNT(*) FROM business_action_requests WHERE action = 'ConsumeMaterial'")
        replay = adapter.sync_lot(COMPLETE_LOT, actor="lot-controller-1", role="lot-controller")
        assert replay["assessmentId"] == opened["assessmentId"]
        assert replay["revision"] == 1
        assert _scalar(service, "SELECT COUNT(*) FROM material_consumptions WHERE material_lot_id = ?", (COMPLETE_LOT,)) == consumption_count
        assert _scalar(service, "SELECT COUNT(*) FROM business_action_requests WHERE action = 'ConsumeMaterial'") == action_count
        # 同步不会把已评估结果重置为 OPEN（同一 sourceKey 不新建评估）；重新评估仍完整
        re_assessed = adapter.assess_lot(COMPLETE_LOT, actor="lot-controller-1", role="lot-controller")
        assert re_assessed["impactScopeComplete"] is True
        assert re_assessed["assessmentId"] == assessment["assessmentId"]
        # 审计链包含批次状态初始化、评估开启/评估、消耗业务动作等记录
        actions = {
            row[0] for row in service.ledger.conn.execute(
                "SELECT DISTINCT action FROM audit_log WHERE target_id IN (?, 'lia-lot-sim-bolt-002-r1')",
                (COMPLETE_LOT,),
            ).fetchall()
        }
        assert {"LOT_STATUS_INITIALIZED", "LOT_IMPACT_ASSESSMENT_OPENED", "LOT_IMPACT_ASSESSED"} <= actions
    finally:
        adapter.close()


def test_pc6_incomplete_lot_reports_gaps_and_blocks_containment(tmp_path: Path) -> None:
    service, adapter, _simulator = _lot_service(tmp_path)
    try:
        adapter.sync_lot(INCOMPLETE_LOT, actor="lot-controller-1", role="lot-controller")
        assessment = adapter.assess_lot(INCOMPLETE_LOT, actor="lot-controller-1", role="lot-controller")
        assert assessment["status"] == "ASSESSED"
        assert assessment["impactScopeComplete"] is False
        assert _gap_codes(assessment) == {"MISSING_AS_BUILT_RELATION", "MISSING_SOURCE_VERSION"}
        gap_keys = {(g["code"], g["entityKind"], g["entityId"]) for g in assessment["gaps"]}
        assert ("MISSING_AS_BUILT_RELATION", "ProductSN", "sn-lot-004") in gap_keys
        assert ("MISSING_SOURCE_VERSION", "MaterialConsumption", "mc-lot-004") in gap_keys
        # 数量仍可平衡，但不等于影响范围完整
        balance = assessment["quantityBalance"]
        assert balance["balanced"] is True
        assert balance["totalQuantity"] == 20.0
        assert balance["consumedQuantity"] == 2.0
        assert balance["remainingQuantity"] == 18.0
        assert balance["inventory"]["total"] == 18.0
        assert balance["productsByFlowStage"]["AT_SITE"] == 1
        assert balance["productsByFlowStage"]["IN_TRANSIT"] == 1
        by_product = {p["productSnId"]: p for p in assessment["affectedProducts"]}
        assert by_product["sn-lot-004"]["traceability"]["provenanceComplete"] is True
        assert "exec-lot-004" in {e["id"] for e in by_product["sn-lot-004"]["executions"]}

        # 不完整时仍可隔离批次，但禁止围堵/关闭并不得修改受影响产品生命周期
        disposed = adapter.apply_disposition(
            INCOMPLETE_LOT, "QUARANTINED", actor="lot-controller-1", role="lot-controller", reason="incomplete test",
        )
        assert disposed["lotStatus"] == "QUARANTINED"
        with pytest.raises(LotImpactError) as exc_info:
            adapter.contain_lot(INCOMPLETE_LOT, actor="lot-controller-1", role="lot-controller", reason="must block")
        assert exc_info.value.code == "E_LOT_IMPACT_INCOMPLETE"
        assert exc_info.value.status_code == 409
        assert service._current_object("ProductSN", "sn-lot-004")["lifecycleState"] == "IN_PROCESS"
        assert service._current_object("ProductSN", "sn-lot-003")["lifecycleState"] == "RELEASED"
        with pytest.raises(LotImpactError) as close_exc:
            adapter.close_lot(INCOMPLETE_LOT, actor="lot-controller-1", role="lot-controller")
        assert close_exc.value.code == "E_LOT_ASSESSMENT_TRANSITION"
        assert _scalar(
            service,
            "SELECT status FROM lot_impact_assessments WHERE lot_id = ? ORDER BY revision DESC LIMIT 1",
            (INCOMPLETE_LOT,),
        ) == "ASSESSED"
    finally:
        adapter.close()


def test_pc6_disposition_state_machine_contain_close_and_new_event(tmp_path: Path) -> None:
    service, adapter, _simulator = _lot_service(tmp_path)
    try:
        adapter.sync_lot(COMPLETE_LOT, actor="lot-controller-1", role="lot-controller")
        adapter.assess_lot(COMPLETE_LOT, actor="lot-controller-1", role="lot-controller")

        # 非法状态与未隔离直接围堵均被守卫
        with pytest.raises(LotImpactError) as invalid:
            adapter.apply_disposition(COMPLETE_LOT, "NOT_A_STATUS", actor="lot-controller-1", role="lot-controller")
        assert invalid.value.code == "E_LOT_STATUS_INVALID"
        with pytest.raises(LotImpactError) as not_disposed:
            adapter.contain_lot(COMPLETE_LOT, actor="lot-controller-1", role="lot-controller")
        assert not_disposed.value.code == "E_LOT_NOT_DISPOSITIONED"
        with pytest.raises(LotImpactError) as close_early:
            adapter.close_lot(COMPLETE_LOT, actor="lot-controller-1", role="lot-controller")
        assert close_early.value.code == "E_LOT_ASSESSMENT_TRANSITION"

        # 状态机：AVAILABLE -> QUARANTINED 允许；QUARANTINED -> CONTAINED 不是批次状态而是评估状态
        held = adapter.apply_disposition(
            COMPLETE_LOT, "QUARANTINED", actor="lot-controller-1", role="lot-controller", reason="quality hold",
        )
        assert held["previousStatus"] == "AVAILABLE"
        assert held["lotStatus"] == "QUARANTINED"
        assert held["statusRevision"] == 2
        contained = adapter.contain_lot(
            COMPLETE_LOT, actor="lot-controller-1", role="lot-controller", reason="contain affected products",
        )
        assert contained["status"] == "CONTAINED"
        assert contained["impactScopeComplete"] is True
        assert {item["productSnId"] for item in contained["containedProducts"]} == {"sn-lot-001", "sn-lot-002"}
        for pid in ("sn-lot-001", "sn-lot-002"):
            product = service._current_object("ProductSN", pid)
            assert product["lifecycleState"] == "HOLD"
            assert product["revision"] == "rev-002"
            assert product["formedByAction"] == "CONTAIN_LOT_IMPACT"
            assert product["containment"]["lotId"] == COMPLETE_LOT
            audits = service.ledger.conn.execute(
                "SELECT COUNT(*) FROM audit_log WHERE action = 'CONTAIN_AFFECTED_PRODUCT' AND target_id = ?",
                (pid,),
            ).fetchone()[0]
            assert audits == 1
        # CONTAINED 后不能回退评估或重复围堵
        with pytest.raises(LotImpactError) as again:
            adapter.assess_lot(COMPLETE_LOT, actor="lot-controller-1", role="lot-controller")
        assert again.value.code == "E_LOT_ASSESSMENT_TRANSITION"
        with pytest.raises(LotImpactError) as contain_again:
            adapter.contain_lot(COMPLETE_LOT, actor="lot-controller-1", role="lot-controller")
        assert contain_again.value.code == "E_LOT_ASSESSMENT_TRANSITION"
        # 同步重放不得把已围堵产品覆盖回 RELEASED
        adapter.sync_lot(COMPLETE_LOT, actor="lot-controller-1", role="lot-controller")
        assert service._current_object("ProductSN", "sn-lot-001")["lifecycleState"] == "HOLD"
        assert service._current_object("ProductSN", "sn-lot-002")["lifecycleState"] == "HOLD"

        closed = adapter.close_lot(COMPLETE_LOT, actor="lot-controller-1", role="lot-controller", reason="closed after containment")
        assert closed["status"] == "CLOSED"
        assert closed["closedAt"]
        with pytest.raises(LotImpactError) as closed_assess:
            adapter.assess_lot(COMPLETE_LOT, actor="lot-controller-1", role="lot-controller")
        assert closed_assess.value.code == "E_LOT_IMPACT_CLOSED"
        with pytest.raises(LotImpactError) as closed_close:
            adapter.close_lot(COMPLETE_LOT, actor="lot-controller-1", role="lot-controller")
        assert closed_close.value.code == "E_LOT_IMPACT_CLOSED"

        # 新处置事件在已关闭批次上开启新评估版本，保留历史评估与产品围堵事实
        event = build_cloud_event(
            "MaterialLotDispositionChanged",
            {"lotId": COMPLETE_LOT, "toStatus": "AVAILABLE", "reason": "event reopen", "sourceVersion": "4"},
        )
        reopened = adapter.handle_event(event, actor="lot-controller-1", role="lot-controller")
        assert reopened["status"] == "PROCESSED"
        view = reopened["assessment"]
        assert view["revision"] == 2
        assert view["status"] == "ASSESSED"
        assert view["lotStatus"] == "AVAILABLE"
        assert view["impactScopeComplete"] is True
        # 历史评估版本保留为 CLOSED
        statuses = [
            row[0] for row in service.ledger.conn.execute(
                "SELECT status FROM lot_impact_assessments WHERE lot_id = ? ORDER BY revision ASC", (COMPLETE_LOT,)
            ).fetchall()
        ]
        assert statuses == ["CLOSED", "ASSESSED"]
        for pid in ("sn-lot-001", "sn-lot-002"):
            assert service._current_object("ProductSN", pid)["lifecycleState"] == "HOLD"
    finally:
        adapter.close()


def test_pc6_event_idempotency_conflict_and_consumption_guard(tmp_path: Path) -> None:
    service, adapter, _simulator = _lot_service(tmp_path)
    try:
        adapter.sync_lot(COMPLETE_LOT, actor="lot-controller-1", role="lot-controller")
        event = build_cloud_event(
            "MaterialLotDispositionChanged",
            {"lotId": COMPLETE_LOT, "toStatus": "HOLD", "reason": "event hold", "sourceVersion": "5"},
        )
        first = adapter.handle_event(event, actor="lot-controller-1", role="lot-controller")
        assert first["status"] == "PROCESSED"
        assert first["assessment"]["revision"] == 2
        assert first["assessment"]["status"] == "ASSESSED"
        assert first["assessment"]["lotStatus"] == "HOLD"
        assert _scalar(service, "SELECT status FROM lot_impact_lot_states WHERE lot_id = ?", (COMPLETE_LOT,)) == "HOLD"

        duplicate = adapter.handle_event(event, actor="lot-controller-1", role="lot-controller")
        assert duplicate["status"] == "DUPLICATE_IGNORED"
        assert duplicate["duplicate"] is True
        assert duplicate["assessment"]["revision"] == 2
        assert _scalar(service, "SELECT COUNT(*) FROM lot_impact_assessments WHERE lot_id = ?", (COMPLETE_LOT,)) == 2

        conflict_event = json.loads(json.dumps(event))
        conflict_event["data"]["materialLotDisposition"]["toStatus"] = "RELEASED"
        with pytest.raises(LotImpactError) as conflict:
            adapter.handle_event(conflict_event, actor="lot-controller-1", role="lot-controller")
        assert conflict.value.code == "E_DATASET_VERSION_CONFLICT"
        assert conflict.value.status_code == 409
        assert _scalar(service, "SELECT status FROM lot_impact_lot_states WHERE lot_id = ?", (COMPLETE_LOT,)) == "HOLD"

        consumption_before = _scalar(service, "SELECT COUNT(*) FROM material_consumptions WHERE material_lot_id = ?", (COMPLETE_LOT,))
        blocked_event = build_cloud_event(
            "MaterialConsumptionRecorded",
            {
                "id": "mc-event-blocked-1", "lotId": COMPLETE_LOT, "productSnId": "sn-lot-001",
                "consumedQuantity": 1.0, "workPointCode": "WP-LOT-SEAL-02",
                "unitOfMeasure": "EA", "sourceVersion": "1",
            },
        )
        with pytest.raises(LotImpactError) as blocked:
            adapter.handle_event(blocked_event, actor="lot-controller-1", role="lot-controller")
        assert blocked.value.code == "E_LOT_NOT_AVAILABLE"
        assert blocked.value.status_code == 409
        assert _scalar(service, "SELECT COUNT(*) FROM material_consumptions WHERE material_lot_id = ?", (COMPLETE_LOT,)) == consumption_before
        rejected_audit = _scalar(
            service, "SELECT COUNT(*) FROM audit_log WHERE action = 'LOT_IMPACT_EVENT_REJECTED' AND actor = 'lot-controller-1'"
        )
        assert rejected_audit == 1
        # 非法事件类型被拒绝且不创建数据集
        with pytest.raises(LotImpactError) as unsupported:
            adapter.handle_event({"id": "bad-evt", "type": "X", "data": {"eventType": "UnknownEvent", "lotId": COMPLETE_LOT}},
                                 actor="lot-controller-1", role="lot-controller")
        assert unsupported.value.code == "E_LOT_IMPACT_EVENT_UNSUPPORTED"
        assert unsupported.value.status_code == 400
    finally:
        adapter.close()


def test_pc6_consumption_event_on_available_lot_updates_scope(tmp_path: Path) -> None:
    service, adapter, _simulator = _lot_service(tmp_path)
    try:
        adapter.sync_lot(COMPLETE_LOT, actor="lot-controller-1", role="lot-controller")
        event = build_cloud_event(
            "MaterialConsumptionRecorded",
            {
                "id": "mc-event-001", "lotId": COMPLETE_LOT, "productSnId": "sn-lot-001",
                "consumedQuantity": 1.0, "workPointCode": "WP-LOT-SEAL-02",
                "unitOfMeasure": "EA", "sourceVersion": "1",
            },
        )
        result = adapter.handle_event(event, actor="lot-controller-1", role="lot-controller")
        assert result["status"] == "PROCESSED"
        view = result["assessment"]
        assert view["revision"] == 2
        assert view["status"] == "ASSESSED"
        assert view["lotStatus"] == "AVAILABLE"
        # 消耗新增 1 后剩余 89 与库存分解 90 不平衡，显式报告缺口而不是静默宣称完整
        assert view["impactScopeComplete"] is False
        assert "QUANTITY_IMBALANCE" in _gap_codes(view)
        assert view["quantityBalance"]["consumedQuantity"] == 11.0
        assert view["quantityBalance"]["remainingQuantity"] == 89.0
        count = _scalar(service, "SELECT COUNT(*) FROM material_consumptions WHERE material_lot_id = ?", (COMPLETE_LOT,))
        assert count == 3
        # 执行上下文临时 RUNNING 后恢复 COMPLETED
        exec_ids = [
            row[0] for row in service.ledger.conn.execute(
                "SELECT DISTINCT json_extract(payload_json, '$.id') FROM cdm_objects WHERE kind = 'OperationExecution' "
                "AND json_extract(payload_json, '$.productSnRef.id') = 'sn-lot-001'"
            ).fetchall()
        ]
        exec_id = [eid for eid in exec_ids if eid][0]
        assert service._current_object("OperationExecution", exec_id)["executionState"] == "COMPLETED"
        actions = {
            row[0] for row in service.ledger.conn.execute(
                "SELECT DISTINCT action FROM audit_log WHERE target_id = ?", (exec_id,)
            ).fetchall()
        }
        assert {"START_EVENT_CONSUMPTION_CONTEXT", "RESTORE_OPERATION_STATE_AFTER_CONSUMPTION"} <= actions
    finally:
        adapter.close()


def test_pc6_http_boundaries_auth_errors_events_and_traceability(tmp_path: Path) -> None:
    app = create_app(runtime_dir=tmp_path / "runtime", initial_env="test")
    with TestClient(app) as client:
        # 未激活第二场景时拒绝同步请求
        not_active = client.post("/api/v1/lot-impact/sync", json={"lotId": COMPLETE_LOT}, headers=LOT_HEADERS)
        assert not_active.status_code == 409
        assert not_active.json()["errorCode"] == "E_LOT_IMPACT_SCENARIO_NOT_ACTIVE"

        service: ControlPlaneService = app.state.service
        service.activate_site_config(json.loads(SITE_CONFIG.read_text(encoding="utf-8")))
        simulator = _simulator()
        adapter = LotImpactService(service, simulator_base_url="http://sim.test", simulator_client=simulator)
        try:
            adapter.sync_lot(COMPLETE_LOT, actor="lot-controller-1", role="lot-controller")
            adapter.assess_lot(COMPLETE_LOT, actor="lot-controller-1", role="lot-controller")
        finally:
            adapter.close()

        # 鉴权/角色隔离
        denied = client.get(f"/api/v1/lot-impact/lots/{COMPLETE_LOT}")
        assert denied.status_code == 403
        wrong_role = client.get(
            f"/api/v1/lot-impact/lots/{COMPLETE_LOT}",
            headers={"X-Actor-Id": "line-operator-1", "X-Actor-Role": "line-operator"},
        )
        assert wrong_role.status_code == 403
        view = client.get(f"/api/v1/lot-impact/lots/{COMPLETE_LOT}", headers=LOT_HEADERS)
        assert view.status_code == 200
        assert view.json()["status"] == "ASSESSED"
        assert view.json()["impactScopeComplete"] is True
        missing = client.get("/api/v1/lot-impact/lots/not-exist", headers=LOT_HEADERS)
        assert missing.status_code == 404
        assert missing.json()["errorCode"] == "E_LOT_IMPACT_NOT_FOUND"

        # HTTP 处置动作与状态守卫
        denied_disp = client.post(
            f"/api/v1/lot-impact/lots/{COMPLETE_LOT}/dispositions", json={"toStatus": "QUARANTINED"},
        )
        assert denied_disp.status_code == 403
        disposed = client.post(
            f"/api/v1/lot-impact/lots/{COMPLETE_LOT}/dispositions",
            json={"toStatus": "QUARANTINED", "reason": "http hold"}, headers=LOT_HEADERS,
        )
        assert disposed.status_code == 200, disposed.text
        assert disposed.json()["lotStatus"] == "QUARANTINED"
        bad = client.post(
            f"/api/v1/lot-impact/lots/{COMPLETE_LOT}/dispositions",
            json={"toStatus": "NOT_A_STATUS"}, headers=LOT_HEADERS,
        )
        assert bad.status_code == 409
        assert bad.json()["errorCode"] == "E_LOT_STATUS_INVALID"
        contained = client.post(
            f"/api/v1/lot-impact/lots/{COMPLETE_LOT}/contain",
            json={"reason": "http contain"}, headers=LOT_HEADERS,
        )
        assert contained.status_code == 200, contained.text
        assert contained.json()["status"] == "CONTAINED"
        closed = client.post(
            f"/api/v1/lot-impact/lots/{COMPLETE_LOT}/close",
            json={"reason": "http close"}, headers=LOT_HEADERS,
        )
        assert closed.status_code == 200, closed.text
        assert closed.json()["status"] == "CLOSED"

        # PC-4 履历读模型通过既有路由复用，无重复实现
        trace = client.get("/api/v1/traceability/products/sn-lot-001")
        assert trace.status_code == 200
        assert trace.json()["provenanceComplete"] is True
        assert trace.json()["counts"]["materialConsumptions"] == 1

        # 事件接口鉴权、处理、重复忽略
        event = build_cloud_event(
            "MaterialLotDispositionChanged",
            {"lotId": COMPLETE_LOT, "toStatus": "AVAILABLE", "reason": "http event", "sourceVersion": "6"},
        )
        denied_event = client.post("/api/v1/lot-impact/events", json={"envelope": event})
        assert denied_event.status_code == 403
        processed = client.post("/api/v1/lot-impact/events", json={"envelope": event}, headers=LOT_HEADERS)
        assert processed.status_code == 200, processed.text
        assert processed.json()["status"] == "PROCESSED"
        assert processed.json()["assessment"]["revision"] == 2
        duplicate = client.post("/api/v1/lot-impact/events", json={"envelope": event}, headers=LOT_HEADERS)
        assert duplicate.status_code == 200
        assert duplicate.json()["status"] == "DUPLICATE_IGNORED"