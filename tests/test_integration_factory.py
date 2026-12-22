from pathlib import Path

from fastapi.testclient import TestClient

from control_plane.app import create_app


def test_connector_mapping_dataset_and_instant_analysis(tmp_path: Path) -> None:
    app = create_app(runtime_dir=tmp_path / "runtime", initial_env="test")
    with TestClient(app) as client:
        connectors = client.get("/api/v1/integrations/connectors").json()["connectors"]
        assert {item["connectorId"] for item in connectors} >= {"excel-import", "mqtt-gateway", "iotdb"}

        created = client.post("/api/v1/integrations/mappings", json={
            "connectorId": "excel-import", "sourcePath": "work_order_id",
            "targetKind": "WorkOrder", "targetField": "workOrderCode",
            "transform": {"trim": True}, "enumMap": {"RELEASED": "RELEASED"},
        })
        assert created.status_code == 201
        mapping_id = created.json()["mapping"]["mappingId"]
        confirmed = client.post(f"/api/v1/integrations/mappings/{mapping_id}/confirm", json={"actor": "steward-1"})
        assert confirmed.status_code == 200
        assert confirmed.json()["mapping"]["status"] == "CONFIRMED"

        dataset = client.post("/api/v1/integrations/datasets", json={
            "connectorId": "excel-import", "sourceRecordId": "row-1",
            "payload": {"workOrderId": "WO-1", "kind": "WorkOrder"},
        })
        assert dataset.status_code == 201
        analysis = client.get("/api/v1/integrations/instant-analysis?connectorId=excel-import").json()
        assert analysis["mode"] == "read_only_candidate"
        assert analysis["objectCounts"]["WorkOrder"] == 1
