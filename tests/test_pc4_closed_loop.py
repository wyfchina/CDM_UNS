"""PC-4 单件制造闭环、故障路径、源修订隔离与制造履历测试（非 Docker）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
import pytest

from control_plane.app import create_app
from control_plane.closed_loop import ClosedLoopService
from control_plane.service import ControlPlaneService
from simulator.app import SimulatorSettings, create_simulator_app

SIM_HEADERS = {"Authorization": "Bearer sim-dev-key"}
PRODUCT_ID = "sn-sim-2026-001"
WORK_ORDER_ID = "wo-sim-2026-001"


def _simulator_client() -> TestClient:
    app = create_simulator_app(
        settings=SimulatorSettings(
            api_keys=["sim-dev-key"],
            expired_keys=["expired-key"],
            mqtt_enabled=False,
        )
    )
    return TestClient(app, base_url="http://sim.test")


def _closed_loop(tmp_path: Path) -> tuple[ControlPlaneService, ClosedLoopService, TestClient]:
    simulator = _simulator_client()
    service = ControlPlaneService(runtime_dir=tmp_path / "runtime", initial_env="test")
    loop = ClosedLoopService(service, simulator_base_url="http://sim.test", simulator_client=simulator)
    return service, loop, simulator


def _inject_fault(
    simulator: TestClient,
    profile_id: str,
    system: str,
    operation: str,
    fault_type: str,
    *,
    message: str = "",
    remaining: int = 1,
) -> None:
    response = simulator.post(
        "/sim/v1/admin/fault-profiles",
        headers=SIM_HEADERS,
        json={
            "profileId": profile_id,
            "match": {"system": system, "operation": operation},
            "fault": {"type": fault_type, "remainingCount": remaining, "message": message or fault_type},
        },
    )
    assert response.status_code == 200, response.text


def _scalar(service: ControlPlaneService, sql: str, params: tuple[Any, ...] = ()) -> Any:
    row = service.ledger.conn.execute(sql, params).fetchone()
    return row[0] if row else None


def test_pc4_closed_loop_end_to_end_idempotent_and_traceable(tmp_path: Path) -> None:
    service, loop, _simulator = _closed_loop(tmp_path)

    result = loop.run(idempotency_key="pc4-e2e-1")

    assert result["status"] == "COMPLETED"
    assert [step["stepName"] for step in result["steps"]] == loop.STEP_SEQUENCE
    assert all(step["status"] == "SUCCEEDED" for step in result["steps"])
    confirmations = result["result"]["externalConfirmations"]
    assert len(confirmations) == 12
    assert all(item["status"] == "SUCCEEDED" for item in confirmations)
    assert result["result"]["traceabilityUrl"] == f"/api/v1/traceability/products/{PRODUCT_ID}"

    trace = loop.product_history(PRODUCT_ID)
    assert trace["provenanceComplete"] is True
    assert trace["counts"] == {
        "facts": 12,
        "executions": 1,
        "materialConsumptions": 1,
        "parameters": 2,
        "inspections": 1,
        "qualityReleases": 1,
        "asBuiltRelations": 1,
        "operations": 2,
        "canonicalRelations": 13,
    }
    assert all(fact["provenanceComplete"] is True for fact in trace["facts"])
    required_fields = (
        "sourceSystem", "sourceRecordId", "sourceVersion", "occurredAt", "receivedAt",
        "recordedAt", "responsibleActor", "formedAction", "auditEvidence",
    )
    for fact in trace["facts"]:
        for field in required_fields:
            assert fact.get(field), f"fact {fact.get('kind')} 缺少 {field}"
    kinds = {fact["kind"] for fact in trace["facts"]}
    assert {
        "ProductSN", "WorkOrder", "BOPRoute", "OperationDefinition", "OperationExecution",
        "MaterialConsumption", "ProcessParameterRecord", "InspectionRecord",
        "QualityGateRelease", "AsBuiltRelation",
    } <= kinds
    assert trace["materialConsumptions"][0]["externalCallId"]
    assert trace["materialConsumptions"][0]["actionId"]
    assert trace["qualityReleases"][0]["externalConfirmation"]["confirmed"] is True
    assert trace["qualityReleases"][0]["id"].startswith("gate-sim-")
    assert all(rel["provenanceComplete"] for rel in trace["canonicalRelations"])
    # 仿真来源对象保持 candidate_not_approved，不能伪装为生产事实
    assert trace["workOrder"]["snapshot"]["object"]["dataOrigin"] == "simulation"
    assert trace["workOrder"]["snapshot"]["object"]["authorityStatus"] == "candidate_not_approved"

    call_count = _scalar(service, "SELECT COUNT(*) FROM integration_calls")
    object_count = _scalar(service, "SELECT COUNT(*) FROM cdm_objects")
    step_count = _scalar(service, "SELECT COUNT(*) FROM closed_loop_steps")
    replay = loop.run(idempotency_key="pc4-e2e-1")
    assert replay["replayed"] is True
    assert replay["runId"] == result["runId"]
    assert replay["status"] == "COMPLETED"
    assert _scalar(service, "SELECT COUNT(*) FROM integration_calls") == call_count
    assert _scalar(service, "SELECT COUNT(*) FROM cdm_objects") == object_count
    assert _scalar(service, "SELECT COUNT(*) FROM closed_loop_steps") == step_count
    assert loop.product_history(PRODUCT_ID)["counts"] == trace["counts"]


def test_pc4_business_rejection_blocks_local_facts_and_replay_does_not_retry(tmp_path: Path) -> None:
    service, loop, simulator = _closed_loop(tmp_path)
    _inject_fault(simulator, "pc4-reject", "MES", "write-adopt-work-order", "BUSINESS_REJECT",
                  message="MES 拒绝接收工单")

    result = loop.run(idempotency_key="pc4-reject-1")

    assert result["status"] == "REJECTED"
    non_success = [step for step in result["steps"] if step["status"] != "SUCCEEDED"]
    assert [step["stepName"] for step in non_success] == ["adopt_work_order"]
    assert non_success[0]["status"] == "REJECTED"
    assert non_success[0]["errorCode"] == "E_BUSINESS_REJECTED"
    assert non_success[0]["errorCategory"] == "BUSINESS_REJECTED"
    # 外部未确认，本地不得形成接收/产品/执行等正式事实
    assert _scalar(service, "SELECT COUNT(*) FROM cdm_objects WHERE kind='ProductSN' AND id=?", (PRODUCT_ID,)) == 0
    assert _scalar(
        service, "SELECT COUNT(*) FROM cdm_objects WHERE kind='OperationExecution' AND id LIKE ?", ("%exec-sim-2026-001%",)
    ) == 0
    work_order = service._current_object("WorkOrder", WORK_ORDER_ID)
    assert work_order["orderStatus"] == "RELEASED"
    assert work_order["formedByAction"] == "ATTACH_WORK_ORDER_PROCESS"
    has_action_table = _scalar(
        service,
        "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='business_action_requests'",
    )
    adopt_actions = 0
    if has_action_table:
        adopt_actions = _scalar(
            service,
            "SELECT COUNT(*) FROM business_action_requests WHERE action = 'AdoptWorkOrder' AND status = 'SUCCEEDED'",
        )
    assert adopt_actions == 0
    call = service.ledger.conn.execute(
        "SELECT status, error_code, error_category, attempts FROM integration_calls WHERE idempotency_key = ?",
        ("pc4-reject-1:adopt_work_order",),
    ).fetchone()
    assert call["status"] == "REJECTED" and call["error_category"] == "BUSINESS_REJECTED"
    assert call["attempts"] == 1

    calls_before = _scalar(service, "SELECT COUNT(*) FROM integration_calls")
    replay = loop.run(idempotency_key="pc4-reject-1")
    assert replay["replayed"] is True and replay["status"] == "REJECTED"
    assert _scalar(service, "SELECT COUNT(*) FROM integration_calls") == calls_before


def test_pc4_timeout_needs_reconciliation_then_explicit_resume_completes(tmp_path: Path) -> None:
    service, loop, simulator = _closed_loop(tmp_path)
    _inject_fault(simulator, "pc4-timeout", "MES", "write-adopt-work-order", "TIMEOUT",
                  message="MES 接收工单超时")

    result = loop.run(idempotency_key="pc4-timeout-1")

    assert result["status"] == "NEEDS_RECONCILIATION"
    non_success = [step for step in result["steps"] if step["status"] != "SUCCEEDED"]
    assert [step["stepName"] for step in non_success] == ["adopt_work_order"]
    assert non_success[0]["status"] == "NEEDS_RECONCILIATION"
    assert non_success[0]["errorCategory"] == "TIMEOUT"
    assert non_success[0]["errorCode"] == "E_TIMEOUT"
    call_row = service.ledger.conn.execute(
        "SELECT call_id, status, error_category, reconciliation_status, attempts "
        "FROM integration_calls WHERE idempotency_key = ?",
        ("pc4-timeout-1:adopt_work_order",),
    ).fetchone()
    assert call_row["status"] == "NEEDS_RECONCILIATION"
    assert call_row["error_category"] == "TIMEOUT"
    assert call_row["reconciliation_status"] == "NEEDS_RECONCILIATION"
    assert call_row["attempts"] == 1
    assert _scalar(service, "SELECT COUNT(*) FROM cdm_objects WHERE kind='ProductSN' AND id=?", (PRODUCT_ID,)) == 0
    work_order = service._current_object("WorkOrder", WORK_ORDER_ID)
    assert work_order["orderStatus"] == "RELEASED"
    assert work_order["formedByAction"] == "ATTACH_WORK_ORDER_PROCESS"

    resumed = loop.resume(result["runId"], actor="workbench-operator")

    assert resumed["runId"] == result["runId"]
    assert resumed["status"] == "COMPLETED"
    assert len(resumed["steps"]) == 14
    assert all(step["status"] == "SUCCEEDED" for step in resumed["steps"])
    # 续传复用原调用与幂等键，不新增集成调用记录
    assert _scalar(service, "SELECT COUNT(*) FROM integration_calls") == 12
    assert _scalar(
        service,
        "SELECT COUNT(*) FROM integration_calls WHERE idempotency_key = ?",
        ("pc4-timeout-1:adopt_work_order",),
    ) == 1
    call_after = service.ledger.conn.execute(
        "SELECT call_id, status, attempts FROM integration_calls WHERE call_id = ?",
        (call_row["call_id"],),
    ).fetchone()
    assert call_after["status"] == "SUCCEEDED" and call_after["attempts"] == 2
    resume_records = service.ledger.conn.execute(
        "SELECT action, previous_status, new_status FROM integration_call_reconciliations WHERE call_id = ?",
        (call_row["call_id"],),
    ).fetchall()
    assert any(item["action"] == "RESUME" and item["previous_status"] == "NEEDS_RECONCILIATION"
               and item["new_status"] == "SUCCEEDED" for item in resume_records)
    trace = loop.product_history(PRODUCT_ID)
    assert trace["provenanceComplete"] is True
    assert trace["counts"]["executions"] == 1
    assert trace["counts"]["materialConsumptions"] == 1
    assert trace["counts"]["parameters"] == 2
    assert trace["counts"]["qualityReleases"] == 1


def test_pc4_failed_read_stops_run_without_formal_objects(tmp_path: Path) -> None:
    service, loop, simulator = _closed_loop(tmp_path)
    _inject_fault(simulator, "pc4-auth", "ERP", "read-work-orders", "AUTH_EXPIRED",
                  message="ERP 凭据已失效")

    result = loop.run(idempotency_key="pc4-failed-1")

    assert result["status"] == "FAILED"
    non_success = [step for step in result["steps"] if step["status"] != "SUCCEEDED"]
    assert [step["stepName"] for step in non_success] == ["read_work_order"]
    assert non_success[0]["status"] == "FAILED"
    assert non_success[0]["errorCategory"] == "AUTHENTICATION"
    assert non_success[0]["errorCode"] == "E_AUTH_EXPIRED"
    call = service.ledger.conn.execute(
        "SELECT status, error_code, error_category, attempts FROM integration_calls WHERE idempotency_key = ?",
        ("pc4-failed-1:read_work_order",),
    ).fetchone()
    assert call["status"] == "FAILED" and call["attempts"] == 1
    assert _scalar(service, "SELECT COUNT(*) FROM cdm_objects WHERE kind IN ('WorkOrder', 'ProductSN')") == 0


def test_pc4_source_revision_preserves_product_history_and_rejects_invalid_candidates(tmp_path: Path) -> None:
    service, loop, _simulator = _closed_loop(tmp_path)
    run = loop.run(idempotency_key="pc4-source-1")
    assert run["status"] == "COMPLETED"

    before = loop.product_history(PRODUCT_ID)
    snapshot_revision = before["workOrder"]["snapshotRevision"]
    current_revision = before["workOrder"]["currentRevision"]
    snapshot_row = service.ledger.conn.execute(
        "SELECT payload_json FROM cdm_objects WHERE kind = 'WorkOrder' AND id = ? AND revision = ?",
        (WORK_ORDER_ID, current_revision),
    ).fetchone()
    original_payload = _json_loads(snapshot_row["payload_json"])
    assert snapshot_revision == current_revision
    assert before["workOrder"]["historicalSnapshotUnchanged"] is False

    change = loop.apply_work_order_source_revision(
        WORK_ORDER_ID,
        {
            "workOrderId": WORK_ORDER_ID,
            "workOrderCode": "WO-SIM-2026-001-R2",
            "productCode": "THR-01",
            "targetQuantity": 15,
            "assignedRoleId": "role-tightening-03",
            # 源修订试图改动不允许的字段：必须被忽略
            "orderStatus": "COMPLETED",
            "sourceVersion": "2",
        },
        source_version="2",
        actor="data-steward",
    )

    assert change["previousRevision"] == current_revision
    assert change["newRevision"] != current_revision
    assert set(change["changedFields"]) == {"workOrderCode", "targetQuantity"}
    assert change["object"]["orderStatus"] == "IN_PROGRESS"
    assert change["object"]["adoptedBopRouteRef"] == original_payload["adoptedBopRouteRef"]
    assert change["object"]["frozenToleranceSpecs"] == original_payload["frozenToleranceSpecs"]
    assert change["previousSnapshot"] == original_payload
    # 旧修订记录保持逐字节不可变
    old_row_after = service.ledger.conn.execute(
        "SELECT payload_json FROM cdm_objects WHERE kind = 'WorkOrder' AND id = ? AND revision = ?",
        (WORK_ORDER_ID, current_revision),
    ).fetchone()
    assert _json_loads(old_row_after["payload_json"]) == original_payload

    after = loop.product_history(PRODUCT_ID)
    assert after["provenanceComplete"] is True
    assert after["workOrder"]["snapshotRevision"] == snapshot_revision
    assert after["workOrder"]["currentRevision"] == change["newRevision"]
    assert after["workOrder"]["historicalSnapshotUnchanged"] is True
    assert after["workOrder"]["snapshot"]["object"]["workOrderCode"] == original_payload["workOrderCode"]
    assert after["workOrder"]["snapshot"]["object"]["targetQuantity"] == original_payload["targetQuantity"]
    assert after["workOrder"]["current"]["object"]["workOrderCode"] == "WO-SIM-2026-001-R2"
    assert after["workOrder"]["current"]["object"]["targetQuantity"] == 15
    history = after["workOrder"]["sourceRevisionHistory"]
    assert len(history) == len(before["workOrder"]["sourceRevisionHistory"]) + 1
    assert history[-1]["revision"] == change["newRevision"]
    assert history[-1]["formedAction"] == "APPLY_SOURCE_REVISION"
    assert history[-1]["latest"] is True and history[-1]["usedByProduct"] is False
    assert any(item["revision"] == snapshot_revision and item["usedByProduct"] is True for item in history)

    # 非法候选（targetQuantity 不是数值）进入隔离，不产生新修订、不覆盖当前工单
    work_order_rows_before = _scalar(
        service, "SELECT COUNT(*) FROM cdm_objects WHERE kind = 'WorkOrder' AND id = ?", (WORK_ORDER_ID,)
    )
    with pytest.raises(ValueError, match="源修订未生成有效候选"):
        loop.apply_work_order_source_revision(
            WORK_ORDER_ID,
            {
                "workOrderId": WORK_ORDER_ID,
                "workOrderCode": "WO-BAD-CANDIDATE",
                "productCode": "THR-01",
                "targetQuantity": "not-a-number",
                "assignedRoleId": "role-tightening-03",
                "orderStatus": "RELEASED",
                "sourceVersion": "3",
            },
            source_version="3",
            actor="data-steward",
        )
    assert _scalar(
        service, "SELECT COUNT(*) FROM cdm_objects WHERE kind = 'WorkOrder' AND id = ?", (WORK_ORDER_ID,)
    ) == work_order_rows_before
    current_after_invalid = service._current_object("WorkOrder", WORK_ORDER_ID)
    assert current_after_invalid["revision"] == change["newRevision"]
    assert current_after_invalid["workOrderCode"] == "WO-SIM-2026-001-R2"
    assert loop.product_history(PRODUCT_ID)["workOrder"]["snapshotRevision"] == snapshot_revision


def test_pc4_async_events_dedup_late_conflict_and_quarantine(tmp_path: Path) -> None:
    service, loop, _simulator = _closed_loop(tmp_path)

    def envelope(event_id: str, time: str, version: str, value: str) -> dict[str, Any]:
        return {
            "id": event_id,
            "type": "QualityGateReleased",
            "source": "SIM-QMS",
            "time": time,
            "data": {
                "sourceSystem": "SIM-QMS",
                "sourceRecordId": "gate-sim-async-1",
                "sourceVersion": version,
                "productSnId": PRODUCT_ID,
                "decision": value,
            },
        }

    first = loop.handle_async_event(
        envelope("evt-1", "2026-12-21T10:00:00Z", "2", "RELEASED"), topic="cdm/qms/quality-gate"
    )
    assert first["status"] == "PROCESSED" and first["applied"] is True
    duplicate = loop.handle_async_event(
        envelope("evt-1", "2026-12-21T10:00:00Z", "2", "RELEASED"), topic="cdm/qms/quality-gate"
    )
    assert duplicate["status"] == "DUPLICATE_IGNORED"
    assert duplicate["duplicate"] is True and duplicate["applied"] is False
    late = loop.handle_async_event(
        envelope("evt-late", "2026-12-21T09:00:00Z", "1", "OLDER"), topic="cdm/qms/quality-gate"
    )
    assert late["status"] == "LATE_QUARANTINED" and late["applied"] is False
    conflict = loop.handle_async_event(
        envelope("evt-conflict", "2026-12-21T10:00:00Z", "2", "DIFFERENT"), topic="cdm/qms/quality-gate"
    )
    assert conflict["status"] == "CONFLICT_QUARANTINED" and conflict["applied"] is False
    newer = loop.handle_async_event(
        envelope("evt-3", "2026-12-21T11:00:00Z", "3", "FINAL_RELEASED"), topic="cdm/qms/quality-gate"
    )
    assert newer["status"] == "PROCESSED" and newer["applied"] is True

    rows = service.ledger.conn.execute(
        "SELECT event_id, status, payload_json FROM closed_loop_async_events ORDER BY rowid ASC"
    ).fetchall()
    assert [(row["event_id"], row["status"]) for row in rows] == [
        ("evt-1", "PROCESSED"),
        ("evt-late", "LATE_QUARANTINED"),
        ("evt-conflict", "CONFLICT_QUARANTINED"),
        ("evt-3", "PROCESSED"),
    ]
    processed = [
        row for row in rows if row["status"] == "PROCESSED"
    ]
    assert len(processed) == 2
    assert "FINAL_RELEASED" in processed[-1]["payload_json"]
    issues = service.ledger.conn.execute(
        "SELECT test_rule_code, error_code, event_id FROM issue_queue "
        "WHERE test_rule_code LIKE 'PC4_%' ORDER BY rowid ASC"
    ).fetchall()
    assert {(row["test_rule_code"], row["error_code"], row["event_id"]) for row in issues} == {
        ("PC4_LATE_EVENT", "E_LATE_EVENT", "evt-late"),
        ("PC4_EVENT_CONFLICT", "E_EVENT_CONFLICT", "evt-conflict"),
    }
    audits = service.ledger.conn.execute(
        "SELECT target_id, action FROM audit_log WHERE target_kind = 'ClosedLoopAsyncEvent' ORDER BY audit_seq ASC"
    ).fetchall()
    assert len(audits) == 4
    assert all(row["action"] == "CLOSED_LOOP_ASYNC_EVENT" for row in audits)
    assert {row["target_id"] for row in audits} == {"evt-1", "evt-late", "evt-conflict", "evt-3"}
    # 异步事件处理不直接生成正式事实
    assert _scalar(service, "SELECT COUNT(*) FROM cdm_objects") == 0
    with pytest.raises(ValueError, match="缺少 CloudEvent id"):
        loop.handle_async_event({"type": "QualityGateReleased", "data": {}})


def test_pc4_http_routes_config_async_and_errors(tmp_path: Path) -> None:
    app = create_app(runtime_dir=tmp_path / "runtime", initial_env="test")
    with TestClient(app) as client:
        config = client.get("/api/v1/closed-loop/config")
        assert config.status_code == 200
        body = config.json()
        assert body["loopId"] == "pilot-tightening-helium-loop-v1"
        assert len(body["steps"]) == 14

        missing_run = client.get("/api/v1/closed-loop/runs/not-exist")
        assert missing_run.status_code == 404
        missing_trace = client.get("/api/v1/traceability/products/sn-not-exist")
        assert missing_trace.status_code == 404
        missing_source = client.post("/api/v1/closed-loop/source-revisions", json={
            "workOrderId": "wo-not-exist", "sourceVersion": "2", "payload": {},
        }, headers={"X-Actor-Id": "data-steward", "X-Actor-Role": "governance-approver"})
        assert missing_source.status_code == 404

        event = {
            "id": "http-evt-1",
            "type": "InspectionCompleted",
            "source": "SIM-QMS",
            "time": "2026-12-21T12:00:00Z",
            "data": {"sourceSystem": "SIM-QMS", "sourceRecordId": "insp-1", "sourceVersion": "1"},
        }
        event_headers = {"X-Actor-Id": "qa-engineer", "X-Actor-Role": "quality-engineer"}
        first = client.post("/api/v1/closed-loop/async-events", json={"envelope": event, "topic": "cdm/qms/inspection"}, headers=event_headers)
        assert first.status_code == 200 and first.json()["status"] == "PROCESSED"
        duplicate = client.post("/api/v1/closed-loop/async-events", json={"envelope": event}, headers=event_headers)
        assert duplicate.status_code == 200 and duplicate.json()["status"] == "DUPLICATE_IGNORED"
        bad_event = client.post("/api/v1/closed-loop/async-events", json={"envelope": {"type": "X"}}, headers=event_headers)
        assert bad_event.status_code == 400 and bad_event.json()["passed"] is False


def _json_loads(raw: str) -> dict[str, Any]:
    import json

    return json.loads(raw)