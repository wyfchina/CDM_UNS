from pathlib import Path

from fastapi.testclient import TestClient

from control_plane.app import create_app
from ledger.store import utc_now_rfc3339


def test_phase4_remaining_actions_close_the_workbench_loop(tmp_path: Path) -> None:
    app = create_app(runtime_dir=tmp_path / "runtime", initial_env="test")
    with TestClient(app) as client:
        assert client.post("/api/v1/workbench/work-orders/import").status_code == 200
        svc = app.state.service
        now = utc_now_rfc3339()
        lot = {
            "kind": "MaterialLot", "id": "lot-test-001", "revision": "rev-001",
            "dataOrigin": "synthetic_demo", "authorityStatus": "candidate_not_approved",
            "temporalGroup": "historical_current_state", "sourceSystem": "WMS",
            "sourceRecordId": "lot-test-001", "occurredAt": now, "receivedAt": now, "recordedAt": now,
            "lotNumber": "LOT-TEST-001", "materialCode": "BOLT-TI", "quantity": 20,
            "unitOfMeasure": "EA", "lotStatus": "AVAILABLE",
        }
        assert svc.ledger.upsert_cdm_object_and_outbox(obj=lot, actor="wms", action="SEED_MATERIAL_LOT", site_config=svc.site_config).passed

        assert client.post("/api/v1/workbench/actions/adopt-work-order", json={"workOrderId": "wo-202612-001", "idempotencyKey": "a1"}).status_code == 200
        assert client.post("/api/v1/workbench/actions/confirm-product", json={"productSnId": "sn-action-0001", "workOrderId": "wo-202612-001", "idempotencyKey": "a2"}).status_code == 200
        assert client.post("/api/v1/workbench/actions/start-operation", json={"executionCode": "exec-action-0001", "productSnId": "sn-action-0001", "idempotencyKey": "a3"}).status_code == 200
        consume = client.post("/api/v1/workbench/actions/consume-material", json={"productSnId": "sn-action-0001", "materialLotId": "lot-test-001", "quantity": 2, "workPointCode": "WP-FLANGE-BOLT-01", "idempotencyKey": "a4"})
        assert consume.status_code == 200
        inspect = client.post("/api/v1/workbench/actions/request-inspection", json={"inspectionId": "insp-action-0001", "executionId": "exec-action-0001", "productSnId": "sn-action-0001", "inspectorId": "qa-1", "inspectionResult": "PASS", "idempotencyKey": "a5"})
        assert inspect.status_code == 200
        assert client.post("/api/v1/workbench/actions/consume-material", json={"productSnId": "sn-action-0001", "materialLotId": "lot-test-001", "quantity": 2, "workPointCode": "WP-FLANGE-BOLT-01", "idempotencyKey": "a4"}).json()["replayed"] is True

        gate = {
            "kind": "QualityGateRelease", "id": "gate-action-0001", "revision": "rev-001",
            "dataOrigin": "synthetic_demo", "authorityStatus": "candidate_not_approved",
            "temporalGroup": "historical_current_state", "sourceSystem": "QMS", "sourceRecordId": "gate-action-0001",
            "occurredAt": now, "receivedAt": now, "recordedAt": now, "gateCode": "GATE-A",
            "productSnRef": {"kind": "ProductSN", "id": "sn-action-0001", "revision": "rev-001"},
            "decision": "RELEASED", "approverId": "qa-1",
            "evidenceRefs": [{"kind": "InspectionRecord", "id": "insp-action-0001", "revision": "rev-001"}],
        }
        assert svc.ledger.upsert_cdm_object_and_outbox(obj=gate, actor="qa-1", action="SEED_GATE", site_config=svc.site_config).passed
        revoke = client.post("/api/v1/workbench/actions/revoke-quality-release", json={"productSnId": "sn-action-0001", "reason": "复检发现新问题", "idempotencyKey": "a6"})
        assert revoke.status_code == 200
        assert revoke.json()["result"]["decision"] == "BLOCKED"
