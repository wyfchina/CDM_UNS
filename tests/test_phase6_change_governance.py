from pathlib import Path

from fastapi.testclient import TestClient

from control_plane.app import create_app


def test_change_request_impact_approval_and_apply(tmp_path: Path) -> None:
    app = create_app(runtime_dir=tmp_path / "runtime", initial_env="test")
    with TestClient(app) as client:
        svc = app.state.service
        policies = dict(svc.site_config.get("governancePolicies", {}))
        policies["maxClockSkewMs"] = int(policies.get("maxClockSkewMs", 15000)) + 1000
        staged = svc.stage_draft_policies(policies)
        assert staged["staged"] is True

        created = client.post("/api/v1/governance/change-requests", json={
            "title": "调整时钟偏差阈值", "description": "第六阶段治理测试", "requestedBy": "engineer-1",
        })
        assert created.status_code == 201
        change = created.json()["changeRequest"]
        assert change["status"] == "SUBMITTED"
        assert "governancePolicies" in change["impact"]["affectedSections"]

        approved = client.post(f"/api/v1/governance/change-requests/{change['changeId']}/approve", json={"actor": "approver-1"})
        assert approved.status_code == 200
        applied = client.post(f"/api/v1/governance/change-requests/{change['changeId']}/apply", json={"actor": "release-1"})
        assert applied.status_code == 200
        assert applied.json()["changeRequest"]["status"] == "EFFECTIVE"


def test_change_request_role_schedule_and_rollback_guards(tmp_path: Path) -> None:
    app = create_app(runtime_dir=tmp_path / "runtime", initial_env="test")
    with TestClient(app) as client:
        svc = app.state.service
        policies = dict(svc.site_config.get("governancePolicies", {}))
        policies["maxClockSkewMs"] = int(policies.get("maxClockSkewMs", 15000)) + 2000
        assert svc.stage_draft_policies(policies)["staged"] is True
        created = client.post("/api/v1/governance/change-requests", json={"title": "定时策略变更", "requestedBy": "engineer-2"}).json()["changeRequest"]
        bad = client.post(f"/api/v1/governance/change-requests/{created['changeId']}/approve", json={"actor": "x", "role": "wrong-role"})
        assert bad.status_code == 409
        ok = client.post(f"/api/v1/governance/change-requests/{created['changeId']}/approve", json={"actor": "x", "role": "governance-approver", "effectiveFrom": "2999-01-01T00:00:00Z"})
        assert ok.status_code == 200
        scheduled = client.post(f"/api/v1/governance/change-requests/{created['changeId']}/apply", json={}).json()["changeRequest"]
        assert scheduled["status"] == "SCHEDULED"
