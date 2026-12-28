"""PC-3：连接、映射与同步的真实可执行语义测试（非 Docker）。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
import pytest

from adapters.simulator_rest import SimulatorRestConnector
from control_plane.app import create_app
from control_plane.integration import IntegrationCallError, IntegrationService
from ledger.store import UnifiedLedgerStore
from simulator.app import SimulatorSettings, create_simulator_app


def _service(tmp_path: Path) -> tuple[IntegrationService, UnifiedLedgerStore]:
    ledger = UnifiedLedgerStore(tmp_path / "ledger.db")
    service = IntegrationService(ledger, environment="test", config_version="1.0.0")
    return service, ledger


def test_pc3_dataset_idempotency_conflict_sync_batch_and_cursor(tmp_path: Path) -> None:
    service, ledger = _service(tmp_path)
    received_cursors: list[Any] = []

    def handler(operation: str, payload: dict[str, Any]) -> dict[str, Any]:
        received_cursors.append(payload.get("cursor"))
        return {
            "items": [
                {
                    "workOrderId": "WO-1",
                    "workOrderCode": "WO-001",
                    "productCode": "THR-01",
                    "targetQuantity": 1,
                    "sourceVersion": "3",
                }
            ],
            "nextCursor": "cursor-2",
            "hasMore": False,
        }

    service.register_connector(
        "erp-sync",
        system_kind="ERP",
        connector_type="mock",
        handler=handler,
        mapping_version="erp-v1",
        capabilities=["read", "incremental"],
    )

    first = service.ingest_dataset(
        connector_id="erp-sync",
        source_record_id="WO-1",
        payload={"workOrderId": "WO-1", "orderStatus": "RELEASED"},
    )
    second = service.ingest_dataset(
        connector_id="erp-sync",
        source_record_id="WO-1",
        payload={"workOrderId": "WO-1", "orderStatus": "RELEASED"},
    )
    assert first["created"] is True and first["duplicate"] is False
    assert second["created"] is False and second["duplicate"] is True
    assert second["datasetId"] == first["datasetId"]
    assert second["created"] is False and second["duplicate"] is True
    first_batch = service.get_sync_batch(first["syncBatchId"])
    second_batch = service.get_sync_batch(second["syncBatchId"])
    assert first_batch["recordsReceived"] == 1 and first_batch["recordsCreated"] == 1
    assert second_batch["recordsReceived"] == 1 and second_batch["recordsDuplicate"] == 1
    assert len(service.list_datasets(connector_id="erp-sync")) == 1

    # 相同身份但载荷不同：保留首次记录，进入隔离区并标记冲突
    conflict = service.ingest_dataset(
        connector_id="erp-sync",
        source_record_id="WO-1",
        payload={"workOrderId": "WO-1", "orderStatus": "IN_PROGRESS"},
    )
    assert conflict["duplicate"] is True and conflict["payloadConflict"] is True
    assert conflict["identityStatus"] == "CONFLICT"
    quarantine = service.list_quarantine(connector_id="erp-sync")
    assert any(item["errorCode"] == "E_DATASET_VERSION_CONFLICT" for item in quarantine)

    # 不同 sourceVersion 视为新数据集
    v2 = service.ingest_dataset(
        connector_id="erp-sync",
        source_record_id="WO-1",
        payload={"workOrderId": "WO-1", "orderStatus": "IN_PROGRESS"},
        source_version="2",
    )
    assert v2["created"] is True and v2["datasetId"] != first["datasetId"]
    assert len(service.list_datasets(connector_id="erp-sync")) == 2

    # 增量同步两次：重复记录不产生重复数据集，批次计数与游标均被保存
    result1 = service.sync_incremental("erp-sync", operation="incremental-work-orders")
    assert result1["created"] == 1 and result1["duplicate"] == 0
    assert result1["cursor"] == "cursor-2"
    cursor_after_first = service.get_sync_cursor("erp-sync")
    assert cursor_after_first["cursor"] == "cursor-2"
    assert cursor_after_first["lastBatchId"] == result1["batch"]["syncBatchId"]

    result2 = service.sync_incremental("erp-sync", operation="incremental-work-orders")
    assert result2["created"] == 0 and result2["duplicate"] == 1
    assert result2["batch"]["recordsCreated"] == 0 and result2["batch"]["recordsDuplicate"] == 1
    assert received_cursors == [None, "cursor-2"]
    # 同步得到的 WO-1 / version 3 为新版本；再次增量重复不会继续新增数据集
    assert len(service.list_datasets(connector_id="erp-sync")) == 3
    assert service.get_sync_cursor("erp-sync")["cursor"] == "cursor-2"
    assert len(service.list_sync_batches("erp-sync")) >= 4
    with ledger.conn:
        audits = ledger.conn.execute(
            "SELECT COUNT(*) FROM audit_log WHERE action = 'INTEGRATION_SYNC_BATCH'"
        ).fetchone()[0]
    assert audits == 2
    ledger.close()


def test_pc3_error_classification_retry_pending_and_reconciliation(tmp_path: Path) -> None:
    service, ledger = _service(tmp_path)
    attempts = {"flaky": 0, "timeout_read": 0, "write_timeout": 0, "pending": 0, "ambiguous_write": 0, "auth": 0, "business": 0}

    def handler(operation: str, payload: dict[str, Any]) -> dict[str, Any]:
        if operation == "read-auth":
            attempts["auth"] += 1
            raise IntegrationCallError("凭据过期", code="E_AUTH_EXPIRED")
        if operation == "write-business":
            attempts["business"] += 1
            raise IntegrationCallError("工单状态不允许", code="E_BUSINESS_REJECTED")
        if operation == "read-flaky":
            attempts["flaky"] += 1
            if attempts["flaky"] < 3:
                raise IntegrationCallError("暂时不可用", code="E_TRANSIENT", retryable=True)
            return {"items": ["ok"]}
        if operation == "read-timeout":
            attempts["timeout_read"] += 1
            if attempts["timeout_read"] < 2:
                raise TimeoutError("read timed out")
            return {"items": ["recovered"]}
        if operation == "write-timeout":
            attempts["write_timeout"] += 1
            raise TimeoutError("write timed out")
        if operation == "confirm-pending":
            attempts["pending"] += 1
            if attempts["pending"] == 1:
                return {"confirmed": False, "status": "PENDING", "ticket": "t-1"}
            return {"confirmed": True, "status": "SUCCEEDED", "ticket": "t-1"}
        if operation == "write-ambiguous":
            attempts["ambiguous_write"] += 1
            raise ConnectionError("connection reset after send")
        return {"ok": True}

    service.register_connector(
        "mes",
        system_kind="MES",
        connector_type="mock",
        handler=handler,
        mapping_version="mes-v1",
        capabilities=["read", "write", "incremental"],
    )

    auth = service.invoke("mes", "read-auth", {}, actor="op", idempotency_key="k-auth")
    assert auth.status == "FAILED" and auth.error_code == "E_AUTH_EXPIRED"
    assert auth.error_category == "AUTHENTICATION" and auth.attempts == 1 and not auth.retryable
    assert attempts["auth"] == 1

    business = service.invoke("mes", "write-business", {"workOrderId": "WO-1"}, actor="op", idempotency_key="k-biz")
    assert business.status == "REJECTED" and business.error_category == "BUSINESS_REJECTED"
    assert business.attempts == 1 and attempts["business"] == 1

    flaky = service.invoke("mes", "read-flaky", {}, actor="op", idempotency_key="k-flaky", max_attempts=3)
    assert flaky.status == "SUCCEEDED" and flaky.attempts == 3
    assert [item.get("backoffMs") for item in flaky.retry_history if "backoffMs" in item] == [50, 100]

    read_timeout = service.invoke("mes", "read-timeout", {}, actor="op", idempotency_key="k-read-timeout", max_attempts=3)
    assert read_timeout.status == "SUCCEEDED" and read_timeout.attempts == 2
    assert attempts["timeout_read"] == 2

    write_timeout = service.invoke("mes", "write-timeout", {"workOrderId": "WO-1"}, actor="op", idempotency_key="k-write-timeout")
    assert write_timeout.status == "NEEDS_RECONCILIATION"
    assert write_timeout.error_category == "TIMEOUT" and write_timeout.attempts == 1
    assert write_timeout.reconciliation_status == "NEEDS_RECONCILIATION"
    assert attempts["write_timeout"] == 1

    ambiguous = service.invoke("mes", "write-ambiguous", {}, actor="op", idempotency_key="k-ambiguous")
    assert ambiguous.status == "NEEDS_RECONCILIATION" and ambiguous.attempts == 1
    assert attempts["ambiguous_write"] == 1

    # 最大总耗时限制：退避会导致超时预算时不再重试
    deadline_calls = 0

    def always_fail_read(operation: str, payload: dict[str, Any]) -> dict[str, Any]:
        nonlocal deadline_calls
        deadline_calls += 1
        raise IntegrationCallError("temporary", code="E_TRANSIENT", retryable=True)

    service.register_connector("slow", system_kind="MES", connector_type="mock", handler=always_fail_read, mapping_version="v1", capabilities=["read"])
    deadline = service.invoke(
        "slow", "read-x", {}, actor="op", idempotency_key="k-deadline", max_attempts=5,
        retry_policy={"baseDelaySec": 5.0, "maxDelaySec": 5.0, "maxElapsedSec": 0.01},
    )
    assert deadline.status == "FAILED" and deadline_calls == 1
    assert deadline.retry_history[-1].get("backoffSkipped") == "MAX_ELAPSED_EXCEEDED"

    # 写操作 PENDING：不显示成功；可续传，并以原幂等键再次确认
    pending = service.invoke("mes", "confirm-pending", {"productSnId": "SN-1"}, actor="op", idempotency_key="k-pending")
    assert pending.status == "PENDING" and pending.reconciliation_status == "AWAITING_CONFIRMATION"
    call_detail = service.get_call(call_id=pending.call_id)
    assert call_detail["status"] == "PENDING" and call_detail["request"]["idempotencyKey"] == "k-pending"
    resumed = service.resume_call(pending.call_id, actor="steward", note="人工确认外部已处理")
    assert resumed["status"] == "SUCCEEDED"
    assert resumed["attempts"] == 2
    assert resumed["reconciliations"][0]["action"] == "RESUME"
    assert resumed["reconciliations"][0]["actor"] == "steward"

    # 人工接管裁定 NEEDS_RECONCILIATION 调用
    reconciled = service.reconcile_call(
        write_timeout.call_id, actor="steward", resolution="FAILED", note="外部确认未落库",
        response={"externalStatus": "NOT_FOUND"},
    )
    assert reconciled["status"] == "FAILED" and reconciled["reconciliationStatus"] == "RESOLVED_MANUALLY"
    assert reconciled["reconciliations"][-1]["action"] == "MANUAL_RECONCILE"
    assert reconciled["reconciliations"][-1]["note"] == "外部确认未落库"
    with pytest.raises(ValueError):
        service.reconcile_call(write_timeout.call_id, actor="steward", resolution="SUCCEEDED")

    # 幂等重放不重复调用外部
    replayed = service.invoke("mes", "read-flaky", {}, actor="op", idempotency_key="k-flaky", max_attempts=3)
    assert replayed.replayed is True and attempts["flaky"] == 3
    with ledger.conn:
        audit_actions = [
            row[0]
            for row in ledger.conn.execute(
                "SELECT action FROM audit_log WHERE target_kind = 'IntegrationCall' ORDER BY audit_seq"
            ).fetchall()
        ]
    assert "INTEGRATION_CALL" in audit_actions
    assert "INTEGRATION_CALL_RESUME" in audit_actions
    assert "INTEGRATION_CALL_RECONCILE" in audit_actions
    assert len(service.list_calls(status="NEEDS_RECONCILIATION")) == 1
    ledger.close()


def test_pc3_mapping_validation_confirm_execute_quarantine_and_authority_boundary(tmp_path: Path) -> None:
    app = create_app(runtime_dir=tmp_path / "runtime", initial_env="test")
    service: IntegrationService = app.state.service.integrations
    ledger = app.state.service.ledger

    # 参数校验：连接器、源路径、目标类型/字段、转换规则、枚举映射
    with pytest.raises(ValueError, match="连接器未注册"):
        service.save_mapping(connector_id="missing", source_path="workOrderId", target_kind="WorkOrder", target_field="workOrderCode")
    with pytest.raises(ValueError, match="sourcePath"):
        service.save_mapping(connector_id="excel-import", source_path="workOrderId..x", target_kind="WorkOrder", target_field="workOrderCode")
    with pytest.raises(ValueError, match="目标对象类型"):
        service.save_mapping(connector_id="excel-import", source_path="workOrderId", target_kind="UnknownKind", target_field="workOrderCode")
    with pytest.raises(ValueError, match="目标字段"):
        service.save_mapping(connector_id="excel-import", source_path="workOrderId", target_kind="WorkOrder", target_field="notAField")
    with pytest.raises(ValueError, match="转换规则"):
        service.save_mapping(
            connector_id="excel-import", source_path="workOrderId", target_kind="WorkOrder",
            target_field="workOrderCode", transform={"notAllowed": True},
        )
    validation = service.validate_mapping_definition(
        "excel-import", "workOrderId", "WorkOrder", "workOrderCode",
        transform={"trim": True, "uppercase": True},
    )
    assert validation["passed"] is True

    # 使用 ERP 来源连接器验证权威归属矩阵与模拟器来源 T06 边界
    service.register_connector(
        "erp-test",
        system_kind="ERP",
        connector_type="mock",
        handler=lambda operation, payload: {"ok": True},
        mapping_version="v1",
        capabilities=["read"],
    )
    mappings = [
        ("workOrderId", "WorkOrder", "workOrderId", {"trim": True}, {}),
        ("workOrderCode", "WorkOrder", "workOrderCode", {"trim": True, "uppercase": True}, {}),
        ("productCode", "WorkOrder", "productCode", {"trim": True}, {}),
        ("targetQuantity", "WorkOrder", "targetQuantity", {"number": True, "required": True}, {}),
        ("orderStatus", "WorkOrder", "orderStatus", {"trim": True, "uppercase": True}, {"RELEASED": "RELEASED", "IN_PROGRESS": "IN_PROGRESS"}),
        ("assignedRoleId", "WorkOrder", "assignedRoleId", {"trim": True}, {}),
        ("missingField", "WorkOrder", "receivedBy", {"default": "integration-import", "required": True}, {}),
    ]
    saved_ids: list[str] = []
    for source_path, target_kind, target_field, transform, enum_map in mappings:
        saved = service.save_mapping(
            connector_id="erp-test", source_path=source_path, target_kind=target_kind,
            target_field=target_field, transform=transform, enum_map=enum_map,
        )
        assert saved["status"] == "DRAFT"
        saved_ids.append(saved["mappingId"])
    # 确认前执行应被拒绝
    with pytest.raises(ValueError, match="已确认"):
        service.execute_mapping("erp-test")
    for mapping_id in saved_ids:
        confirmed = service.confirm_mapping(mapping_id, actor="steward-1")
        assert confirmed["status"] == "CONFIRMED" and confirmed["confirmedBy"] == "steward-1"
    with ledger.conn:
        confirm_audits = ledger.conn.execute(
            "SELECT COUNT(*) FROM audit_log WHERE action = 'CONFIRM_INTEGRATION_MAPPING'"
        ).fetchone()[0]
    assert confirm_audits == len(saved_ids)

    # 三条数据：正常、缺必填 targetQuantity 进入隔离区、模拟器来源对象保持 candidate_not_approved
    good = service.ingest_dataset(
        connector_id="erp-test", source_record_id="wo-row-1",
        payload={
            "workOrderId": "wo-erp-001", "workOrderCode": " wo-001 ", "productCode": " THR-01 ",
            "targetQuantity": "12", "orderStatus": " released ", "assignedRoleId": "role-1",
            "sourceVersion": "1", "source": "erp", "sourceSystem": "ERP", "dataOrigin": "production",
        },
    )
    bad = service.ingest_dataset(
        connector_id="erp-test", source_record_id="wo-row-2",
        payload={"workOrderId": "wo-erp-002", "workOrderCode": "WO-002", "productCode": "THR-01", "orderStatus": "RELEASED"},
    )
    sim = service.ingest_dataset(
        connector_id="erp-test", source_record_id="wo-sim-1",
        payload={
            "workOrderId": "wo-sim-candidate", "workOrderCode": "SIM-001", "productCode": "THR-01",
            "targetQuantity": 1, "orderStatus": "RELEASED", "assignedRoleId": "role-1",
            "source": "simulated", "sourceSystem": "SIM-ERP", "dataOrigin": "simulation",
        },
    )
    execution = service.execute_mapping("erp-test", actor="steward-1")
    assert execution["datasetCount"] == 3
    assert execution["candidateCount"] == 2
    assert execution["quarantinedCount"] == 1
    assert execution["status"] == "PARTIAL"
    good_candidates = [c for c in execution["candidates"] if c["sourceRecordId"] == "wo-row-1"]
    assert len(good_candidates) == 1
    candidate = good_candidates[0]
    assert candidate["status"] == "READ_ONLY_CANDIDATE"
    assert candidate["targetKind"] == "WorkOrder"
    assert candidate["targetId"] == "wo-erp-001"
    assert candidate["candidate"]["workOrderCode"] == "WO-001"
    assert candidate["candidate"]["productCode"] == "THR-01"
    assert candidate["candidate"]["targetQuantity"] == 12
    assert candidate["candidate"]["orderStatus"] == "RELEASED"
    assert candidate["candidate"]["receivedBy"] == "integration-import"
    quarantine = service.list_quarantine(connector_id="erp-test")
    assert len(quarantine) == 1
    assert quarantine[0]["errorCode"] == "E_MAPPING_VALIDATION"
    assert quarantine[0]["sourceRecordId"] == "wo-row-2"

    # 重复执行不产生重复候选
    with ledger.conn:
        count_before = ledger.conn.execute("SELECT COUNT(*) FROM integration_candidates").fetchone()[0]
    execution2 = service.execute_mapping("erp-test", actor="steward-1")
    with ledger.conn:
        count_after = ledger.conn.execute("SELECT COUNT(*) FROM integration_candidates").fetchone()[0]
    assert execution2["duplicateCandidateCount"] == 2
    assert count_before == count_after == 2
    with ledger.conn:
        official_before = ledger.conn.execute("SELECT COUNT(*) FROM cdm_objects").fetchone()[0]
    # 只读候选阶段不自动写入正式对象
    assert official_before == 0

    # v0.6 Stage 1：ERP 连接器不得借 writableByControlPlane 直接写 MES 受控字段 orderStatus / receivedBy
    sim_candidate = next(c for c in execution["candidates"] if c["sourceRecordId"] == "wo-sim-1")
    with pytest.raises(ValueError, match="权威归属矩阵"):
        service.promote_candidate(sim_candidate["candidateId"], actor="steward-1")
    assert any(
        q["errorCode"] == "E_AUTHORITY_VIOLATION" and q["sourceRecordId"] == "wo-sim-1"
        for q in service.list_quarantine(connector_id="erp-test")
    )
    with ledger.conn:
        assert ledger.conn.execute("SELECT COUNT(*) FROM cdm_objects").fetchone()[0] == 0

    # 权威矩阵边界：MES 连接器不能写 ERP 权威字段 productCode
    service.register_connector(
        "mes-misfit", system_kind="MES", connector_type="mock",
        handler=lambda operation, payload: {"ok": True}, mapping_version="v1", capabilities=["read"],
    )
    service.save_mapping(
        connector_id="mes-misfit", source_path="productCode", target_kind="WorkOrder",
        target_field="productCode", transform={"trim": True},
    )
    for m in service.list_mappings(connector_id="mes-misfit"):
        service.confirm_mapping(m["mappingId"], actor="steward-1")
    service.ingest_dataset(
        connector_id="mes-misfit", source_record_id="m-1",
        payload={"workOrderId": "wo-bad-authority", "productCode": "THR-99", "source": "mes", "dataOrigin": "production"},
    )
    ex = service.execute_mapping("mes-misfit", actor="steward-1")
    assert ex["candidateCount"] == 1
    with pytest.raises(ValueError, match="权威归属矩阵"):
        service.promote_candidate(ex["candidates"][0]["candidateId"], actor="steward-1")
    assert any(q["errorCode"] == "E_AUTHORITY_VIOLATION" for q in service.list_quarantine(connector_id="mes-misfit"))

    # 动作写作用域边界：AdoptWorkOrder 仅允许 orderStatus/receivedBy/receivedAt
    bad_action_mapping = service.save_mapping(
        connector_id="erp-test", source_path="productCode", target_kind="WorkOrder",
        target_field="productCode", mapping_version="v2",
    )
    service.confirm_mapping(bad_action_mapping["mappingId"], actor="steward-1")
    # 用 v1 执行并尝试以 AdoptWorkOrder 动作提升，productCode 不在动作 writeScope
    with pytest.raises(ValueError, match="权威归属矩阵"):
        service.promote_candidate(candidate["candidateId"], actor="steward-1", action="AdoptWorkOrder")
    ledger.close()


def test_pc3_instant_analysis_nested_objects_edges_and_evidence(tmp_path: Path) -> None:
    service, ledger = _service(tmp_path)
    service.ingest_dataset(
        connector_id="excel-import",
        source_record_id="nested-1",
        payload={
            "workOrderId": "WO-NESTED-1",
            "kind": "WorkOrder",
            "workOrderCode": "WO-NESTED-1",
            "productUnit": {
                "kind": "ProductSN",
                "productSn": "SN-NESTED-1",
                "productCode": "THR-01",
                "lifecycleState": "IN_PROCESS",
            },
            "materialLots": [
                {"kind": "MaterialLot", "lotNumber": "LOT-001", "materialCode": "BOLT", "quantity": 10},
            ],
            "resource": {"kind": "ManufacturingRole", "id": "role-tightening-03", "revision": "rev-001"},
        },
    )
    analysis = service.instant_analysis("excel-import")
    assert analysis["mode"] == "read_only_candidate"
    assert analysis["writesOfficialFacts"] is False
    assert analysis["isCompleteOntologyAnalysis"] is False
    assert analysis["datasetCount"] == 1
    assert analysis["sourceCounts"] == {"excel-import": 1}
    assert analysis["objectCounts"]["WorkOrder"] == 1
    assert analysis["objectCounts"]["ProductSN"] == 1
    assert analysis["objectCounts"]["MaterialLot"] == 1
    kinds = {item["kind"] for item in analysis["objects"]}
    assert {"WorkOrder", "ProductSN", "MaterialLot"} <= kinds
    for item in analysis["objects"]:
        assert item["basis"] and item["sourceRecordId"] == "nested-1" and item["readOnlyCandidate"] is True
    edges = analysis["relationEdges"]
    assert analysis["relationEdgeCount"] == len(edges) >= 3
    assert any(edge["from"]["kind"] == "WorkOrder" and edge["to"]["kind"] == "ProductSN" for edge in edges)
    assert any(edge["from"]["kind"] == "WorkOrder" and edge["to"]["kind"] == "MaterialLot" for edge in edges)
    assert any(edge["to"]["kind"] == "ManufacturingRole" for edge in edges)
    # 不写入正式事实
    with ledger.conn:
        assert ledger.conn.execute("SELECT COUNT(*) FROM cdm_objects").fetchone()[0] == 0
    # 兼容原有顶层启发式输出
    assert "objectCounts" in analysis and analysis["evidenceBasis"]
    ledger.close()


def test_pc3_simulator_rest_connector_roundtrip_and_fault_classification(tmp_path: Path) -> None:
    sim_settings = SimulatorSettings(api_keys=["sim-dev-key"], expired_keys=["expired-key"], mqtt_enabled=False)
    sim_app = create_simulator_app(settings=sim_settings)
    sim_client = TestClient(sim_app, base_url="http://sim.test")
    plugin = SimulatorRestConnector(base_url="http://sim.test", api_key="sim-dev-key", client=sim_client)
    service, ledger = _service(tmp_path)
    service.register_plugin("sim-mes", plugin, system_kind="MES", connector_type="rest")
    meta = next(c for c in service.list_connectors() if c["connectorId"] == "sim-mes")
    assert set(meta["capabilities"]) == {"read", "write", "pagination", "incremental", "health"}
    health = service.health_check("sim-mes")
    assert health["status"] == "HEALTHY" and health["details"]["simulatorStatus"] == "HEALTHY"

    read = service.invoke("sim-mes", "read-work-orders", {"page": 1, "page_size": 5}, actor="op", idempotency_key="sim-read-1")
    assert read.status == "SUCCEEDED"
    assert read.response["items"][0]["workOrderId"] == "wo-sim-2026-001"
    assert read.attempts == 1

    write = service.invoke(
        "sim-mes", "adopt-work-order", {"workOrderId": "wo-sim-2026-001", "actor": "op"},
        actor="op", idempotency_key="sim-write-1",
    )
    assert write.status == "SUCCEEDED"
    assert write.response["data"]["orderStatus"] == "IN_PROGRESS"
    # 同一控制面幂等键重放
    replay = service.invoke(
        "sim-mes", "adopt-work-order", {"workOrderId": "wo-sim-2026-001", "actor": "op"},
        actor="op", idempotency_key="sim-write-1",
    )
    assert replay.replayed is True and replay.response == write.response

    # 通过模拟器协议错误包络分类：业务拒绝不重试
    rejected = service.invoke(
        "sim-mes", "adopt-work-order", {"workOrderId": "wo-sim-2026-001", "actor": "op"},
        actor="op", idempotency_key="sim-write-2",
    )
    assert rejected.status == "REJECTED" and rejected.error_code == "E_BUSINESS_REJECTED"
    assert rejected.error_category == "BUSINESS_REJECTED" and rejected.attempts == 1

    # 凭据过期映射为认证失败
    bad_plugin = SimulatorRestConnector(base_url="http://sim.test", api_key="expired-key", client=sim_client)
    service.register_plugin("sim-bad", bad_plugin, system_kind="MES", connector_type="rest")
    auth = service.invoke("sim-bad", "read-work-orders", {}, actor="op", idempotency_key="sim-auth-1")
    assert auth.status == "FAILED" and auth.error_code == "E_AUTH_EXPIRED"
    assert auth.error_category == "AUTHENTICATION" and auth.attempts == 1

    # 模拟器数据经连接器 -> 数据集 -> 映射 -> 只读候选 -> 经校验正式对象流转
    # 工单主数据权威系统为 ERP：以 ERP 连接器身份执行完整链路
    service.register_plugin("sim-erp", plugin, system_kind="ERP", connector_type="rest")
    orders = service.invoke("sim-erp", "read-work-orders", {}, actor="op", idempotency_key="sim-read-2")
    work_order = orders.response["items"][0]
    dataset = service.ingest_dataset(
        connector_id="sim-erp", source_record_id=work_order["workOrderId"],
        payload={**work_order, "source": "simulated", "dataOrigin": "simulation", "sourceVersion": str(work_order.get("sourceVersion") or "1")},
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
            connector_id="sim-erp", source_path=source_path, target_kind=target_kind,
            target_field=target_field, transform=transform,
        )
        service.confirm_mapping(saved["mappingId"], actor="steward-1")
    execution = service.execute_mapping("sim-erp", actor="steward-1")
    assert execution["candidateCount"] == 1
    candidate = execution["candidates"][0]
    assert "orderStatus" not in candidate["candidate"]
    assert candidate["authorityStatus"] == "candidate_not_approved"
    # v0.6 Stage 2：ERP 单组先暂存，待 PLM 组补齐后拼装为正式工单
    staged = service.promote_candidate(candidate["candidateId"], actor="steward-1")
    assert staged["outcome"] == "STAGED_INCOMPLETE"
    assert staged["status"] == "STAGED_IN_ASSEMBLY"
    assert staged["assembly"]["missingRequiredGroups"] == ["plm_process"]
    with ledger.conn:
        assert ledger.conn.execute(
            "SELECT COUNT(*) FROM cdm_objects WHERE kind = 'WorkOrder' AND id = ?", ("wo-sim-2026-001",)
        ).fetchone()[0] == 0

    service.register_plugin("sim-plm", plugin, system_kind="PLM", connector_type="rest")
    for source_path, target_field in [
        ("adoptedBopRouteRef", "adoptedBopRouteRef"),
        ("adoptedOperationRef", "adoptedOperationRef"),
        ("adoptedProcessStandards", "adoptedProcessStandards"),
        ("frozenToleranceSpecs", "frozenToleranceSpecs"),
    ]:
        saved = service.save_mapping(
            connector_id="sim-plm", source_path=source_path, target_kind="WorkOrder",
            target_field=target_field, transform={},
        )
        service.confirm_mapping(saved["mappingId"], actor="steward-1")
    plm_dataset = service.ingest_dataset(
        connector_id="sim-plm",
        source_record_id="wo-sim-2026-001:plm-process",
        payload={
            "kind": "WorkOrder", "objectKind": "WorkOrder", "workOrderId": "wo-sim-2026-001",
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
        "sim-plm", mapping_version="v1", actor="steward-1", dataset_ids=[plm_dataset["datasetId"]]
    )
    plm_candidate = next(c for c in plm_exec["candidates"] if c["targetKind"] == "WorkOrder")
    promoted = service.promote_candidate(plm_candidate["candidateId"], actor="steward-1")
    assert promoted["outcome"] == "PROMOTED"
    assert promoted["status"] == "PROMOTED"
    assert promoted["object"]["dataOrigin"] == "simulation"
    assert promoted["object"]["authorityStatus"] == "candidate_not_approved"
    assert promoted["object"]["kind"] == "WorkOrder"
    assert promoted["object"]["id"] == "wo-sim-2026-001"
    assert promoted["object"]["orderStatus"] == "RELEASED"
    with ledger.conn:
        official = ledger.conn.execute(
            "SELECT payload_json FROM cdm_objects WHERE kind = 'WorkOrder' AND id = ? AND revision = ?",
            ("wo-sim-2026-001", promoted["object"]["revision"]),
        ).fetchone()
    assert official is not None
    assert json.loads(official[0])["authorityStatus"] == "candidate_not_approved"
    provenance = service.get_revision_provenance("WorkOrder", "wo-sim-2026-001", promoted["object"]["revision"])
    assert provenance["fieldProvenance"]["targetQuantity"]["sourceSystem"] == "ERP"
    assert provenance["fieldProvenance"]["frozenToleranceSpecs"]["sourceSystem"] == "PLM"
    assert provenance["computedFields"]["toleranceSpecCount"] == 1
    ledger.close()


def test_pc3_http_api_surfaces(tmp_path: Path) -> None:
    app = create_app(runtime_dir=tmp_path / "runtime", initial_env="test")
    svc = app.state.service
    calls = 0

    def handler(operation: str, payload: dict[str, Any]) -> dict[str, Any]:
        nonlocal calls
        calls += 1
        if operation == "write-timeout":
            raise TimeoutError("timeout")
        return {"ok": True, "calls": calls}

    svc.integrations.register_connector(
        "api-mes", system_kind="MES", connector_type="mock", handler=handler,
        mapping_version="v1", capabilities=["read", "write"],
    )
    with TestClient(app) as client:
        resp = client.post("/api/v1/integrations/call", json={
            "connectorId": "api-mes", "operation": "write-timeout",
            "payload": {"workOrderId": "WO-1"}, "idempotencyKey": "api-k-1",
        })
        assert resp.status_code == 202
        body = resp.json()
        assert body["status"] == "NEEDS_RECONCILIATION" and body["passed"] is False
        call_id = body["callId"]
        listed = client.get("/api/v1/integrations/calls?status=NEEDS_RECONCILIATION").json()
        assert any(item["callId"] == call_id for item in listed["items"])
        detail = client.get(f"/api/v1/integrations/calls/{call_id}")
        assert detail.status_code == 200 and detail.json()["status"] == "NEEDS_RECONCILIATION"
        rec = client.post(f"/api/v1/integrations/calls/{call_id}/reconcile", json={
            "actor": "steward", "resolution": "FAILED", "note": "not committed",
        })
        assert rec.status_code == 200 and rec.json()["reconciliationStatus"] == "RESOLVED_MANUALLY"

        mapping = client.post("/api/v1/integrations/mappings", json={
            "connectorId": "api-mes", "sourcePath": "workOrderId", "targetKind": "WorkOrder",
            "targetField": "orderStatus", "transform": {"trim": True},
        })
        assert mapping.status_code == 201
        mapping_id = mapping.json()["mapping"]["mappingId"]
        bad_validate = client.post("/api/v1/integrations/mappings/validate", json={
            "connectorId": "api-mes", "sourcePath": "workOrderId", "targetKind": "WorkOrder",
            "targetField": "notAField",
        })
        assert bad_validate.status_code == 422 and bad_validate.json()["passed"] is False
        confirm = client.post(f"/api/v1/integrations/mappings/{mapping_id}/confirm", json={"actor": "steward"})
        assert confirm.status_code == 200 and confirm.json()["mapping"]["status"] == "CONFIRMED"

        ds1 = client.post("/api/v1/integrations/datasets", json={
            "connectorId": "api-mes", "sourceRecordId": "row-api-1", "payload": {"workOrderId": "WO-API-1", "orderStatus": "RELEASED"},
        })
        assert ds1.status_code == 201 and ds1.json()["duplicate"] is False
        ds2 = client.post("/api/v1/integrations/datasets", json={
            "connectorId": "api-mes", "sourceRecordId": "row-api-1", "payload": {"workOrderId": "WO-API-1", "orderStatus": "RELEASED"},
        })
        assert ds2.status_code == 201 and ds2.json()["duplicate"] is True

        execute = client.post("/api/v1/integrations/mappings/execute", json={"connectorId": "api-mes", "mappingVersion": "v1"})
        assert execute.status_code == 200 and execute.json()["candidateCount"] == 1
        candidates = client.get("/api/v1/integrations/candidates?connectorId=api-mes").json()["items"]
        assert len(candidates) == 1
        quarantine = client.get("/api/v1/integrations/quarantine?connectorId=api-mes")
        assert quarantine.status_code == 200
        batches = client.get("/api/v1/integrations/sync/batches?connectorId=api-mes")
        assert batches.status_code == 200 and len(batches.json()["items"]) >= 2
        analysis = client.get("/api/v1/integrations/instant-analysis?connectorId=api-mes").json()
        assert analysis["mode"] == "read_only_candidate"
        assert analysis["writesOfficialFacts"] is False
        assert analysis["objectCounts"]["WorkOrder"] == 1
        cursor = client.get("/api/v1/integrations/sync/cursors?connectorId=api-mes")
        assert cursor.status_code == 200 and cursor.json()["cursor"] is None


def test_pc3_migration3_upgrades_legacy_integration_tables(tmp_path: Path) -> None:
    """旧库（仅含 PC-1 集成表且存在重复数据集）升级到迁移 3 后可建立唯一身份约束。"""
    import sqlite3

    from ledger.migrations import apply_migrations

    db_path = tmp_path / "legacy.db"
    raw = sqlite3.connect(db_path)
    raw.executescript(
        """
        CREATE TABLE integration_calls (
            idempotency_key TEXT PRIMARY KEY, call_id TEXT NOT NULL,
            connector_id TEXT NOT NULL, operation TEXT NOT NULL,
            request_sha256 TEXT NOT NULL, status TEXT NOT NULL,
            attempts INTEGER NOT NULL, request_json TEXT NOT NULL,
            response_json TEXT, mapping_version TEXT NOT NULL,
            environment TEXT NOT NULL, recorded_at TEXT NOT NULL,
            error_message TEXT);
        CREATE TABLE integration_mappings (
            mapping_id TEXT PRIMARY KEY, connector_id TEXT NOT NULL,
            mapping_version TEXT NOT NULL, source_path TEXT NOT NULL,
            target_kind TEXT NOT NULL, target_field TEXT NOT NULL,
            transform_json TEXT NOT NULL, enum_map_json TEXT NOT NULL,
            status TEXT NOT NULL, confirmed_by TEXT, confirmed_at TEXT,
            created_at TEXT NOT NULL);
        CREATE TABLE integration_datasets (
            dataset_id TEXT PRIMARY KEY, connector_id TEXT NOT NULL,
            source_record_id TEXT NOT NULL, payload_json TEXT NOT NULL,
            received_at TEXT NOT NULL);
        INSERT INTO integration_datasets VALUES
            ('ds-old-1','erp','row-1','{"a":1}','2026-01-01T00:00:00Z'),
            ('ds-old-2','erp','row-1','{"a":2}','2026-01-01T00:01:00Z');
        """
    )
    raw.commit()
    raw.close()
    ledger = UnifiedLedgerStore(db_path)
    with ledger.conn:
        cols = {row[1] for row in ledger.conn.execute("PRAGMA table_info(integration_datasets)")}
        assert {"source_version", "sync_batch_id", "source_cursor", "payload_sha256", "identity_status"} <= cols
        rows = ledger.conn.execute("SELECT dataset_id FROM integration_datasets").fetchall()
        assert len(rows) == 1 and rows[0][0] == "ds-old-1"
        indexes = [row[1] for row in ledger.conn.execute("PRAGMA index_list(integration_datasets)")]
        assert "ux_integration_dataset_identity" in indexes
        for table in ("integration_sync_batches", "integration_sync_cursors", "integration_quarantine", "integration_mapping_executions", "integration_candidates", "integration_call_reconciliations"):
            assert ledger.conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
        applied = [row[0] for row in ledger.conn.execute("SELECT version FROM schema_migrations ORDER BY version")]
        assert applied == [1, 2, 3, 4, 5, 6, 7, 8]
    ledger.close()