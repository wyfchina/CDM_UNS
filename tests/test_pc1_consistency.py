"""PC-1 一致性与治理回归测试：快照审计、事务幂等、迁移备份、动作前置条件、连接器能力、权限矩阵。"""

from __future__ import annotations

import json
from pathlib import Path
import sqlite3

from fastapi.testclient import TestClient

from control_plane.app import create_app
from control_plane.authorization import E_AUTH_ROLE_FORBIDDEN, authorize_action, is_action_allowed
from control_plane.business_actions import BusinessActionService
from core.report import ValidationReport
from ledger.audit import verify_audit_chain
from ledger.backup import backup_database, restore_database, verify_database
from ledger.migrations import apply_migrations
from ledger.store import UnifiedLedgerStore, utc_now_rfc3339


def _seed_lot(svc, lot_id: str, quantity: float = 20, status: str = "AVAILABLE", unit: str = "EA") -> None:
    now = utc_now_rfc3339()
    lot = {
        "kind": "MaterialLot", "id": lot_id, "revision": "rev-001",
        "dataOrigin": "synthetic_demo", "authorityStatus": "candidate_not_approved",
        "temporalGroup": "historical_current_state", "sourceSystem": "WMS",
        "sourceRecordId": lot_id, "occurredAt": now, "receivedAt": now, "recordedAt": now,
        "lotNumber": lot_id.upper(), "materialCode": "BOLT-TI", "quantity": quantity,
        "unitOfMeasure": unit, "lotStatus": status,
    }
    assert svc.ledger.upsert_cdm_object_and_outbox(
        obj=lot, actor="wms", action="SEED_MATERIAL_LOT", site_config=svc.site_config
    ).passed


def _audit_actions(ledger) -> list[str]:
    rows = ledger.conn.execute("SELECT action FROM audit_log ORDER BY audit_seq ASC").fetchall()
    return [row["action"] for row in rows]


def _assert_audit_ok(ledger) -> None:
    ok, errors = verify_audit_chain(ledger.conn)
    assert ok, errors


def test_change_request_snapshot_hash_stale_and_audit(tmp_path: Path) -> None:
    app = create_app(runtime_dir=tmp_path / "runtime", initial_env="test")
    with TestClient(app) as client:
        svc = app.state.service
        base = dict(svc.site_config.get("governancePolicies", {}))
        policies_a = dict(base)
        policies_a["maxClockSkewMs"] = int(base.get("maxClockSkewMs", 15000)) + 100
        assert svc.stage_draft_policies(policies_a)["staged"] is True
        created = client.post("/api/v1/governance/change-requests", json={"title": "快照校验", "requestedBy": "engineer-a"}).json()["changeRequest"]
        assert created["draftSha256"] and len(created["draftSha256"]) == 64
        approved = client.post(f"/api/v1/governance/change-requests/{created['changeId']}/approve", json={"actor": "approver-a"})
        assert approved.status_code == 200

        policies_b = dict(policies_a)
        policies_b["maxClockSkewMs"] = int(policies_a["maxClockSkewMs"]) + 100
        assert svc.stage_draft_policies(policies_b)["staged"] is True

        stale = client.post(f"/api/v1/governance/change-requests/{created['changeId']}/apply", json={"actor": "release-a"})
        assert stale.status_code == 409
        assert "STALE" in stale.json()["error"]
        detail = client.get(f"/api/v1/governance/change-requests/{created['changeId']}").json()["changeRequest"]
        assert detail["status"] == "STALE"
        actions = _audit_actions(svc.ledger)
        assert "CHANGE_REQUEST_STALE" in actions
        _assert_audit_ok(svc.ledger)


def test_change_request_activate_and_rollback_have_audit_and_actor_fields(tmp_path: Path) -> None:
    app = create_app(runtime_dir=tmp_path / "runtime", initial_env="test")
    with TestClient(app) as client:
        svc = app.state.service
        base = dict(svc.site_config.get("governancePolicies", {}))
        scheduled_pol = dict(base)
        scheduled_pol["maxClockSkewMs"] = int(base.get("maxClockSkewMs", 15000)) + 300
        assert svc.stage_draft_policies(scheduled_pol)["staged"] is True
        c1 = client.post("/api/v1/governance/change-requests", json={"title": "定时激活", "requestedBy": "e1"}).json()["changeRequest"]
        assert client.post(f"/api/v1/governance/change-requests/{c1['changeId']}/approve", json={"actor": "a1", "effectiveFrom": "2999-01-01T00:00:00Z"}).status_code == 200
        scheduled = client.post(f"/api/v1/governance/change-requests/{c1['changeId']}/apply", json={"actor": "r1"}).json()["changeRequest"]
        assert scheduled["status"] == "SCHEDULED"
        activated = client.post(f"/api/v1/governance/change-requests/{c1['changeId']}/activate", json={"actor": "ops-activator"})
        assert activated.status_code == 200
        act_body = activated.json()["changeRequest"]
        assert act_body["status"] == "EFFECTIVE"
        assert act_body["activatedBy"] == "ops-activator"
        assert act_body["activatedAt"]

        policies2 = dict(scheduled_pol)
        policies2["maxClockSkewMs"] = int(scheduled_pol["maxClockSkewMs"]) + 300
        assert svc.stage_draft_policies(policies2)["staged"] is True
        c2 = client.post("/api/v1/governance/change-requests", json={"title": "回滚验证", "requestedBy": "e2"}).json()["changeRequest"]
        assert client.post(f"/api/v1/governance/change-requests/{c2['changeId']}/approve", json={"actor": "a2"}).status_code == 200
        applied = client.post(f"/api/v1/governance/change-requests/{c2['changeId']}/apply", json={"actor": "r2"})
        assert applied.status_code == 200
        body = applied.json()["changeRequest"]
        assert body["status"] == "EFFECTIVE"
        backup_name = body["publishResult"]["backups"][0]["backupName"]
        rolled = client.post(f"/api/v1/governance/change-requests/{c2['changeId']}/rollback", json={"actor": "rb-actor", "backupName": backup_name})
        assert rolled.status_code == 200
        rb = rolled.json()["changeRequest"]
        assert rb["status"] == "ROLLED_BACK"
        assert rb["rolledBackBy"] == "rb-actor" and rb["rolledBackAt"]
        assert rb["rollbackBackup"] == backup_name
        actions = _audit_actions(svc.ledger)
        assert "ACTIVATE_CHANGE_REQUEST" in actions
        assert "ROLLBACK_CHANGE_REQUEST" in actions
        _assert_audit_ok(svc.ledger)


def test_migrations_recorded_and_idempotent(tmp_path: Path) -> None:
    db_path = tmp_path / "ledger.db"
    store = UnifiedLedgerStore(db_path)
    assert store.applied_migrations == [1, 2, 3, 4, 5, 6, 7, 8]
    assert store.conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
    versions = [r[0] for r in store.conn.execute("SELECT version FROM schema_migrations ORDER BY version").fetchall()]
    assert versions == [1, 2, 3, 4, 5, 6, 7, 8]
    store.close()

    reopened = UnifiedLedgerStore(db_path)
    assert reopened.applied_migrations == []
    reopened.close()

    # 旧库升级：已存在的旧表由迁移 0002 补齐新增列
    legacy = tmp_path / "legacy.db"
    raw = sqlite3.connect(legacy)
    raw.executescript(
        """
        CREATE TABLE change_requests (change_id TEXT PRIMARY KEY, title TEXT NOT NULL, description TEXT NOT NULL,
            requested_by TEXT NOT NULL, status TEXT NOT NULL, target_version TEXT NOT NULL, effective_from TEXT,
            payload_json TEXT NOT NULL, impact_json TEXT NOT NULL, approved_by TEXT, approved_at TEXT,
            applied_at TEXT, created_at TEXT NOT NULL);
        CREATE TABLE business_action_requests (idempotency_key TEXT PRIMARY KEY, action_id TEXT NOT NULL,
            action TEXT NOT NULL, request_sha256 TEXT NOT NULL, result_json TEXT NOT NULL,
            occurred_at TEXT NOT NULL, actor TEXT NOT NULL, config_version TEXT NOT NULL);
        """
    )
    raw.commit()
    raw.close()
    upgraded = UnifiedLedgerStore(legacy)
    change_cols = {r[1] for r in upgraded.conn.execute("PRAGMA table_info(change_requests)").fetchall()}
    assert {"draft_sha256", "draft_snapshot_json", "activated_at", "activated_by", "rollback_backup", "rolled_back_at", "rolled_back_by"} <= change_cols
    action_cols = {r[1] for r in upgraded.conn.execute("PRAGMA table_info(business_action_requests)").fetchall()}
    assert {"status", "error_json"} <= action_cols
    upgraded.close()


def test_backup_restore_and_verify(tmp_path: Path) -> None:
    db_path = tmp_path / "ledger.db"
    store = UnifiedLedgerStore(db_path)
    store.conn.execute(
        "INSERT INTO cdm_objects (kind, id, revision, data_origin, authority_status, temporal_group, "
        "source_system, source_record_id, occurred_at, received_at, recorded_at, payload_json) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        ("WorkOrder", "wo-backup", "rev-001", "synthetic_demo", "candidate_not_approved",
         "historical_current_state", "MES", "wo-backup", utc_now_rfc3339(),
         utc_now_rfc3339(), utc_now_rfc3339(), "{}"),
    )
    store.conn.commit()
    store.close()

    backup = backup_database(db_path, tmp_path / "backups", label="pc1")
    assert backup["integrity"] == "ok"
    assert backup["migrationCount"] == 8
    assert verify_database(db_path)["ok"] is True

    # 备份后变更数据，再恢复应回到备份时点
    store = UnifiedLedgerStore(db_path)
    store.conn.execute("DELETE FROM cdm_objects WHERE id = 'wo-backup'")
    store.conn.commit()
    store.close()
    restored = restore_database(backup["backupPath"], db_path)
    assert restored["restored"] is True and restored["integrity"] == "ok"
    store = UnifiedLedgerStore(db_path)
    row = store.conn.execute("SELECT COUNT(*) FROM cdm_objects WHERE id = 'wo-backup'").fetchone()
    assert int(row[0]) == 1
    store.close()


def test_business_action_failure_is_persisted_and_rolls_back(tmp_path: Path) -> None:
    ledger = UnifiedLedgerStore(tmp_path / "ledger.db")
    service = BusinessActionService(ledger, environment="test", config_version="v1")
    calls = {"n": 0}

    def failing_operation():
        calls["n"] += 1
        ledger.conn.execute(
            "INSERT INTO material_consumptions (consumption_id, product_sn_id, work_order_id, material_lot_id, work_point_code, consumed_quantity, unit_of_measure, actor, occurred_at, source_record_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("mc-rollback", "sn-1", "wo-1", "lot-1", "WP-1", 1, "EA", "operator-1", utc_now_rfc3339(), "src-1"),
        )
        raise RuntimeError("下游系统拒绝")

    try:
        service.execute("ConsumeMaterial", actor="operator-1", idempotency_key="fail-1",
                        request={"x": 1}, operation=failing_operation)
        raise AssertionError("应抛出异常")
    except RuntimeError as exc:
        assert "下游系统拒绝" in str(exc)
    assert ledger.conn.execute("SELECT COUNT(*) FROM material_consumptions WHERE consumption_id='mc-rollback'").fetchone()[0] == 0
    row = ledger.conn.execute("SELECT status, error_json, result_json FROM business_action_requests WHERE idempotency_key='fail-1'").fetchone()
    assert row["status"] == "FAILED" and "下游系统拒绝" in row["error_json"]
    assert json.loads(row["result_json"])["errorType"] == "RuntimeError"

    replayed = service.execute("ConsumeMaterial", actor="operator-1", idempotency_key="fail-1",
                               request={"x": 1}, operation=failing_operation)
    assert replayed.replayed is True and replayed.status == "FAILED"
    assert calls["n"] == 1
    _assert_audit_ok(ledger)


def test_business_action_rejected_report_rolls_back_and_persists(tmp_path: Path) -> None:
    ledger = UnifiedLedgerStore(tmp_path / "ledger.db")
    service = BusinessActionService(ledger, environment="test", config_version="v1")

    def rejected_operation():
        ledger.conn.execute(
            "INSERT INTO material_consumptions (consumption_id, product_sn_id, work_order_id, material_lot_id, work_point_code, consumed_quantity, unit_of_measure, actor, occurred_at, source_record_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("mc-reject", "sn-1", "wo-1", "lot-1", "WP-1", 1, "EA", "operator-1", utc_now_rfc3339(), "src-2"),
        )
        report = ValidationReport()
        report.add_error("E_TEST_REJECT", "业务校验未通过")
        return None, report

    result = service.execute("ConsumeMaterial", actor="operator-1", idempotency_key="rej-1",
                             request={"x": 2}, operation=rejected_operation)
    assert result.status == "REJECTED" and result.replayed is False
    assert result.result["report"]["passed"] is False
    assert ledger.conn.execute("SELECT COUNT(*) FROM material_consumptions WHERE consumption_id='mc-reject'").fetchone()[0] == 0
    assert ledger.conn.execute("SELECT status FROM business_action_requests WHERE idempotency_key='rej-1'").fetchone()[0] == "REJECTED"
    _assert_audit_ok(ledger)


def test_business_action_authorization_persists_rejected(tmp_path: Path) -> None:
    ledger = UnifiedLedgerStore(tmp_path / "ledger.db")
    service = BusinessActionService(ledger, environment="test", config_version="v1")
    called = {"n": 0}

    def operation():
        called["n"] += 1
        return {"ok": True}

    denied = service.execute("AdoptWorkOrder", actor="stranger", idempotency_key="auth-1",
                             request={"w": 1}, operation=operation)
    assert denied.status == "REJECTED" and called["n"] == 0
    codes = {item["code"] for item in denied.result["report"]["issues"]}
    assert E_AUTH_ROLE_FORBIDDEN in codes
    row = ledger.conn.execute("SELECT status FROM business_action_requests WHERE idempotency_key='auth-1'").fetchone()
    assert row[0] == "REJECTED"

    auditor_denied = service.execute("ConfirmProduct", actor="auditor-1", role="auditor", idempotency_key="auth-2",
                                     request={"p": 1}, operation=operation)
    assert auditor_denied.status == "REJECTED"
    assert authorize_action("auditor", "AdoptWorkOrder", actor="auditor-1").passed is False
    assert is_action_allowed("operator", "AdoptWorkOrder") is True
    assert is_action_allowed("governance-approver", "ConsumeMaterial") is False
    assert is_action_allowed("unknown-role", "AdoptWorkOrder") is False


def test_action_preconditions_and_role_matrix_via_http(tmp_path: Path) -> None:
    app = create_app(runtime_dir=tmp_path / "runtime", initial_env="test")
    with TestClient(app) as client:
        assert client.post("/api/v1/workbench/work-orders/import").status_code == 200
        svc = app.state.service

        # 未接收工单不能确认产品
        not_adopted = client.post("/api/v1/workbench/actions/confirm-product", json={
            "productSnId": "sn-pre-0001", "workOrderId": "wo-202612-001", "idempotencyKey": "p-cf-0",
        })
        assert not_adopted.status_code == 400
        assert any(i["code"] == "E_WORK_ORDER_NOT_ADOPTED" for i in not_adopted.json()["report"]["issues"])

        # 未登记角色默认拒绝（403）且拒绝结果落库
        forbidden = client.post("/api/v1/workbench/actions/adopt-work-order", json={
            "workOrderId": "wo-202612-001", "actor": "unknown-actor", "idempotencyKey": "p-fb-1",
        })
        assert forbidden.status_code == 403
        assert any(i["code"] == "E_AUTH_ROLE_FORBIDDEN" for i in forbidden.json()["report"]["issues"])
        assert svc.ledger.conn.execute("SELECT status FROM business_action_requests WHERE idempotency_key='p-fb-1'").fetchone()[0] == "REJECTED"

        # 跨角色动作被拒（质量角色不能接收工单）
        cross = client.post("/api/v1/workbench/actions/adopt-work-order", json={
            "workOrderId": "wo-202612-001", "actor": "qa-engineer", "idempotencyKey": "p-fb-2",
        })
        assert cross.status_code == 403

        # 正常接收，第二次接收显式返回已接收语义
        first = client.post("/api/v1/workbench/actions/adopt-work-order", json={
            "workOrderId": "wo-202612-001", "idempotencyKey": "p-ad-1",
        })
        assert first.status_code == 200
        assert first.json()["result"]["adoptionOutcome"] == "ADOPTED"
        second = client.post("/api/v1/workbench/actions/adopt-work-order", json={
            "workOrderId": "wo-202612-001", "idempotencyKey": "p-ad-2",
        })
        assert second.json()["result"]["adoptionOutcome"] == "ALREADY_ADOPTED"

        # 非接收人不能确认产品
        wrong_actor = client.post("/api/v1/workbench/actions/confirm-product", json={
            "productSnId": "sn-pre-0001", "workOrderId": "wo-202612-001", "actor": "operator-1", "idempotencyKey": "p-cf-1",
        })
        assert wrong_actor.status_code == 400
        assert any(i["code"] == "E_WORK_ORDER_NOT_RECEIVED_BY_ACTOR" for i in wrong_actor.json()["report"]["issues"])

        ok_confirm = client.post("/api/v1/workbench/actions/confirm-product", json={
            "productSnId": "sn-pre-0001", "workOrderId": "wo-202612-001", "idempotencyKey": "p-cf-2",
        })
        assert ok_confirm.status_code == 200
        # 同一产品绑定其他工单时报错
        other_wo = svc._current_object("WorkOrder", "wo-202612-001")
        other = dict(other_wo); other.update({"id": "wo-other-0001", "revision": "rev-001", "receivedBy": "workbench-operator"})
        assert svc.ledger.upsert_cdm_object_and_outbox(obj=other, actor="mes", action="SEED_WORK_ORDER", site_config=svc.site_config).passed
        mismatch = client.post("/api/v1/workbench/actions/confirm-product", json={
            "productSnId": "sn-pre-0001", "workOrderId": "wo-other-0001", "idempotencyKey": "p-cf-3",
        })
        assert mismatch.status_code == 400
        assert any(i["code"] == "E_PRODUCT_WORK_ORDER_MISMATCH" for i in mismatch.json()["report"]["issues"])

        # 开始工序：工序定义不匹配、角色未定义
        bad_op = client.post("/api/v1/workbench/actions/start-operation", json={
            "executionCode": "exec-pre-1", "productSnId": "sn-pre-0001", "operationDefId": "op-wrong", "idempotencyKey": "p-st-1",
        })
        assert bad_op.status_code == 400
        assert any(i["code"] == "E_OPERATION_DEF_MISMATCH" for i in bad_op.json()["report"]["issues"])
        bad_role = client.post("/api/v1/workbench/actions/start-operation", json={
            "executionCode": "exec-pre-1", "productSnId": "sn-pre-0001", "roleId": "role-unknown", "idempotencyKey": "p-st-2",
        })
        assert bad_role.status_code == 400
        assert any(i["code"] == "E_ROLE_NOT_FOUND" for i in bad_role.json()["report"]["issues"])
        started = client.post("/api/v1/workbench/actions/start-operation", json={
            "executionCode": "exec-pre-1", "productSnId": "sn-pre-0001", "idempotencyKey": "p-st-3",
        })
        assert started.status_code == 200
        # 同执行编号不同参数冲突
        conflict = client.post("/api/v1/workbench/actions/start-operation", json={
            "executionCode": "exec-pre-1", "productSnId": "sn-pre-0001", "operationDefId": "op-other", "idempotencyKey": "p-st-4",
        })
        assert conflict.status_code == 400
        assert any(i["code"] == "E_EXECUTION_CODE_CONFLICT" for i in conflict.json()["report"]["issues"])
        # 同产品不允许并行 RUNNING 执行
        parallel = client.post("/api/v1/workbench/actions/start-operation", json={
            "executionCode": "exec-pre-2", "productSnId": "sn-pre-0001", "idempotencyKey": "p-st-5",
        })
        assert parallel.status_code == 400
        assert any(i["code"] == "E_OPERATION_ALREADY_RUNNING" for i in parallel.json()["report"]["issues"])

        # 物料消耗前置条件
        _seed_lot(svc, "lot-quarantine", 10, status="QUARANTINED")
        _seed_lot(svc, "lot-small", 1, status="AVAILABLE")
        _seed_lot(svc, "lot-ok", 5, status="AVAILABLE", unit="EA")
        quarantined = client.post("/api/v1/workbench/actions/consume-material", json={
            "productSnId": "sn-pre-0001", "materialLotId": "lot-quarantine", "quantity": 1,
            "workPointCode": "WP-FLANGE-BOLT-01", "idempotencyKey": "p-cm-1",
        })
        assert any(i["code"] == "E_MATERIAL_LOT_UNAVAILABLE" for i in quarantined.json()["report"]["issues"])
        insufficient = client.post("/api/v1/workbench/actions/consume-material", json={
            "productSnId": "sn-pre-0001", "materialLotId": "lot-small", "quantity": 2,
            "workPointCode": "WP-FLANGE-BOLT-01", "idempotencyKey": "p-cm-2",
        })
        assert any(i["code"] == "E_MATERIAL_INSUFFICIENT_STOCK" for i in insufficient.json()["report"]["issues"])
        bad_point = client.post("/api/v1/workbench/actions/consume-material", json={
            "productSnId": "sn-pre-0001", "materialLotId": "lot-ok", "quantity": 1,
            "workPointCode": "WP-NOT-ALLOWED", "idempotencyKey": "p-cm-3",
        })
        assert any(i["code"] == "E_WORK_POINT_NOT_ALLOWED" for i in bad_point.json()["report"]["issues"])
        bad_unit = client.post("/api/v1/workbench/actions/consume-material", json={
            "productSnId": "sn-pre-0001", "materialLotId": "lot-ok", "quantity": 1,
            "workPointCode": "WP-FLANGE-BOLT-01", "unitOfMeasure": "KG", "idempotencyKey": "p-cm-4",
        })
        assert any(i["code"] == "E_UOM_MISMATCH" for i in bad_unit.json()["report"]["issues"])
        consumed = client.post("/api/v1/workbench/actions/consume-material", json={
            "productSnId": "sn-pre-0001", "materialLotId": "lot-ok", "quantity": 2,
            "workPointCode": "WP-FLANGE-BOLT-01", "unitOfMeasure": "EA", "idempotencyKey": "p-cm-5",
        })
        assert consumed.status_code == 200
        duplicate = client.post("/api/v1/workbench/actions/consume-material", json={
            "productSnId": "sn-pre-0001", "materialLotId": "lot-ok", "quantity": 1,
            "workPointCode": "WP-FLANGE-BOLT-01", "idempotencyKey": "p-cm-6",
        })
        assert duplicate.status_code == 400
        assert any(i["code"] == "E_MATERIAL_DUPLICATE_CONSUMPTION" for i in duplicate.json()["report"]["issues"])

        # 检验前置条件
        bad_result = client.post("/api/v1/workbench/actions/request-inspection", json={
            "inspectionId": "insp-pre-1", "executionId": "exec-pre-1", "productSnId": "sn-pre-0001",
            "inspectorId": "qa-1", "inspectionResult": "MAYBE", "idempotencyKey": "p-in-1",
        })
        assert bad_result.status_code == 400
        assert any(i["code"] == "E_INSPECTION_RESULT_INVALID" for i in bad_result.json()["report"]["issues"])
        ok_insp = client.post("/api/v1/workbench/actions/request-inspection", json={
            "inspectionId": "insp-pre-1", "executionId": "exec-pre-1", "productSnId": "sn-pre-0001",
            "inspectorId": "qa-1", "inspectionResult": "PASS", "idempotencyKey": "p-in-2",
        })
        assert ok_insp.status_code == 200
        id_conflict = client.post("/api/v1/workbench/actions/request-inspection", json={
            "inspectionId": "insp-pre-1", "executionId": "exec-pre-1", "productSnId": "sn-pre-0001",
            "inspectorId": "qa-1", "inspectionResult": "FAIL", "idempotencyKey": "p-in-3",
        })
        assert id_conflict.status_code == 400
        assert any(i["code"] == "E_INSPECTION_ID_CONFLICT" for i in id_conflict.json()["report"]["issues"])

        # 撤销放行同步 HOLD 产品并阻断后续放行
        now = utc_now_rfc3339()
        gate = {
            "kind": "QualityGateRelease", "id": "gate-pre-0001", "revision": "rev-001",
            "dataOrigin": "synthetic_demo", "authorityStatus": "candidate_not_approved",
            "temporalGroup": "historical_current_state", "sourceSystem": "QMS", "sourceRecordId": "gate-pre-0001",
            "occurredAt": now, "receivedAt": now, "recordedAt": now, "gateCode": "GATE-A",
            "productSnRef": {"kind": "ProductSN", "id": "sn-pre-0001", "revision": "rev-001"},
            "decision": "RELEASED", "approverId": "qa-1",
            "evidenceRefs": [{"kind": "InspectionRecord", "id": "insp-pre-1", "revision": "rev-001"}],
        }
        assert svc.ledger.upsert_cdm_object_and_outbox(obj=gate, actor="qa-1", action="SEED_GATE", site_config=svc.site_config).passed
        revoked = client.post("/api/v1/workbench/actions/revoke-quality-release", json={
            "productSnId": "sn-pre-0001", "reason": "复检异常", "idempotencyKey": "p-rv-1",
        })
        assert revoked.status_code == 200
        assert revoked.json()["result"]["decision"] == "BLOCKED"
        product_now = svc._current_object("ProductSN", "sn-pre-0001")
        assert product_now["lifecycleState"] == "HOLD"
        assert svc.ledger.list_quality_gate_releases(product_sn_id="sn-pre-0001")[0]["decision"] == "BLOCKED"
        _assert_audit_ok(svc.ledger)


class _FullPlugin:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.healthy = True

    def read(self, operation: str, payload: dict, *, page: int = 1, page_size: int = 100):
        self.calls.append(("read", operation))
        return {"items": [payload], "page": page, "pageSize": page_size}

    def write(self, operation: str, payload: dict):
        self.calls.append(("write", operation))
        return {"written": payload}

    def incremental(self, operation: str, cursor, payload: dict):
        self.calls.append(("incremental", operation))
        return {"cursor": cursor, "next": "cursor-2"}

    def health_check(self):
        if not self.healthy:
            raise ConnectionError("下游不可达")
        return {"status": "HEALTHY", "detail": "ok"}


class _ReadOnlyPlugin:
    def read(self, operation: str, payload: dict):
        return {"items": []}


class _WriteOnlyPlugin:
    def write(self, operation: str, payload: dict):
        return {"written": True}


def test_connector_plugin_capabilities_dispatch_and_health(tmp_path: Path) -> None:
    app = create_app(runtime_dir=tmp_path / "runtime", initial_env="test")
    svc = app.state.service
    full = _FullPlugin()
    svc.integrations.register_plugin("full", full, system_kind="MES", connector_type="rest")
    meta = next(c for c in svc.integrations.list_connectors() if c["connectorId"] == "full")
    assert set(meta["capabilities"]) == {"read", "write", "pagination", "incremental", "health"}
    health = svc.integrations.health_check("full")
    assert health["status"] == "HEALTHY" and health["checkedAt"] and health["details"]["detail"] == "ok"

    read_result = svc.integrations.invoke("full", "orders", {"id": 1}, actor="op", idempotency_key="pl-1")
    assert read_result.status == "SUCCEEDED" and read_result.response["page"] == 1
    write_result = svc.integrations.invoke("full", "write-order", {"id": 2}, actor="op", idempotency_key="pl-2")
    assert write_result.status == "SUCCEEDED" and write_result.response["written"]["id"] == 2
    inc_result = svc.integrations.invoke("full", "incremental-sync", {"cursor": "c1"}, actor="op", idempotency_key="pl-3")
    assert inc_result.status == "SUCCEEDED" and inc_result.response["next"] == "cursor-2"
    assert ("write", "write-order") in full.calls and ("incremental", "incremental-sync") in full.calls

    full.healthy = False
    unhealthy = svc.integrations.health_check("full")
    assert unhealthy["status"] == "UNHEALTHY" and "下游不可达" in unhealthy["error"]

    svc.integrations.register_plugin("readonly", _ReadOnlyPlugin(), system_kind="ERP", connector_type="rest")
    ro_meta = next(c for c in svc.integrations.list_connectors() if c["connectorId"] == "readonly")
    assert ro_meta["capabilities"] == ["read"]
    ro_health = svc.integrations.health_check("readonly")
    assert ro_health["status"] == "UNHEALTHY" and "health_check" in ro_health["error"]

    svc.integrations.register_plugin("writeonly", _WriteOnlyPlugin(), system_kind="QMS", connector_type="rest")
    wo_meta = next(c for c in svc.integrations.list_connectors() if c["connectorId"] == "writeonly")
    assert wo_meta["capabilities"] == ["write"]
    assert svc.integrations.invoke("writeonly", "write-x", {"a": 1}, actor="op", idempotency_key="pl-4").status == "SUCCEEDED"
    unsupported = svc.integrations.invoke("writeonly", "read-x", {"a": 1}, actor="op", idempotency_key="pl-5", max_attempts=1)
    assert unsupported.status == "FAILED"

    # 内置占位连接器未实现真实 health_check 时诚实返回 UNHEALTHY
    builtin_health = svc.integrations.health_check("excel-import")
    assert builtin_health["status"] == "UNHEALTHY"
    with TestClient(app) as client:
        resp = client.get("/api/v1/integrations/connectors/excel-import/health")
        assert resp.status_code == 503
        assert client.get("/api/v1/integrations/connectors/not-exist/health").status_code == 404