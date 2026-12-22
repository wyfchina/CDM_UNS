"""候选版 UI 对齐专项测试：身份上下文、只读辅助接口与前端静态契约。"""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient
from openpyxl import load_workbook

from control_plane.app import create_app
from control_plane.closed_loop import ClosedLoopService

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "control_plane" / "static"

OPERATOR = {"X-Actor-Id": "operator-1", "X-Actor-Role": "operator"}
ADMIN = {"X-Actor-Id": "platform-admin-1", "X-Actor-Role": "platform-admin"}
AUDITOR = {"X-Actor-Id": "auditor-1", "X-Actor-Role": "auditor"}
QUALITY = {"X-Actor-Id": "qa-1", "X-Actor-Role": "quality-engineer"}
LOT = {"X-Actor-Id": "lot-controller-1", "X-Actor-Role": "lot-controller"}


def test_ui_roles_helper_endpoints_and_role_headers(tmp_path, monkeypatch):
    app = create_app(runtime_dir=tmp_path / "runtime", initial_env="test")
    client = TestClient(app)

    roles_resp = client.get("/api/v1/authorization/roles")
    assert roles_resp.status_code == 200, roles_resp.text
    roles = roles_resp.json()["roles"]
    role_map = {item["roleId"]: item for item in roles}
    assert set(role_map) == {
        "operator", "team-lead", "quality-engineer", "equipment-engineer",
        "governance-approver", "platform-admin", "auditor", "lot-controller",
    }
    assert len(roles) == 8
    for item in roles:
        assert {"roleId", "displayName", "actions", "actionCount"} <= set(item)
        assert isinstance(item["actions"], list)
        assert item["actionCount"] == len(item["actions"])
        assert item["displayName"] and item["displayName"] != item["roleId"]
        serialized = str(item).lower()
        assert "secret" not in serialized and "apikey" not in serialized and "token" not in serialized
    assert "RunClosedLoop" in role_map["operator"]["actions"]
    assert "ViewDeployment" in role_map["platform-admin"]["actions"]
    assert "AssessLotImpact" in role_map["lot-controller"]["actions"]

    # 只读辅助接口
    runs = client.get("/api/v1/closed-loop/runs")
    assert runs.status_code == 200
    assert isinstance(runs.json()["items"], list)
    assert runs.json()["environment"] == "test"

    products = client.get("/api/v1/traceability/products")
    assert products.status_code == 200
    assert isinstance(products.json()["items"], list)
    assert products.json()["environment"] == "test"

    assert client.get("/api/v1/lot-impact/lots").status_code == 403
    assert client.get("/api/v1/lot-impact/lots", headers=OPERATOR).status_code == 403
    service = app.state.service
    service.activate_site_config(json.loads((ROOT / "data" / "sites" / "lot-impact" / "config.json").read_text(encoding="utf-8")))
    lots = client.get("/api/v1/lot-impact/lots", headers=LOT)
    assert lots.status_code == 200, lots.text
    assert lots.json()["scenarioId"] == "material-lot-impact"
    assert isinstance(lots.json()["items"], list)

    # 请求头角色校验：无权 403、有权成功
    assert client.get("/api/v1/deployment/overview").status_code == 403
    denied_deploy = client.get("/api/v1/deployment/overview", headers=OPERATOR)
    assert denied_deploy.status_code == 403
    assert denied_deploy.json()["errorCode"] == "E_AUTH_ROLE_FORBIDDEN"
    assert client.get("/api/v1/deployment/overview", headers=AUDITOR).status_code == 200
    admin_overview = client.get("/api/v1/deployment/overview", headers=ADMIN)
    assert admin_overview.status_code == 200
    assert admin_overview.json()["storage"]["engine"] == "sqlite"

    # 闭环运行：质量人员无权，操作员通过授权（本次用替身验证路由授权与响应）
    def fake_run(self, **kwargs):
        return {
            "runId": "run-ui-auth-001",
            "status": "NEEDS_RECONCILIATION",
            "scenarioId": "pilot-tightening-helium",
            "steps": [],
        }

    monkeypatch.setattr(ClosedLoopService, "run", fake_run)
    denied_run = client.post("/api/v1/closed-loop/run", json={"idempotencyKey": "ui-auth-run"}, headers=QUALITY)
    assert denied_run.status_code == 403
    ok_run = client.post("/api/v1/closed-loop/run", json={"idempotencyKey": "ui-auth-run"}, headers=OPERATOR)
    assert ok_run.status_code == 200, ok_run.text
    assert ok_run.json()["runId"] == "run-ui-auth-001"


def _save_modified_work_order(tmp_path: Path, name: str, mutator) -> Path:
    source = ROOT / "data" / "golden" / "excel" / "work_order_import.xlsx"
    wb = load_workbook(source)
    ws = wb["WorkOrders"]
    headers = {str(cell.value).strip(): cell.column for cell in ws[1]}
    mutator(ws, headers)
    target = tmp_path / name
    wb.save(target)
    wb.close()
    return target


def test_reimport_rejects_same_revision_with_changed_business_content(tmp_path):
    app = create_app(runtime_dir=tmp_path / "runtime", initial_env="test")
    client = TestClient(app)
    assert client.post("/api/v1/workbench/work-orders/import").status_code == 200

    def change_business_fields(ws, headers):
        ws.cell(row=2, column=headers["target_quantity"], value=2)
        ws.cell(row=2, column=headers["lower_limit"], value=31.0)

    modified = _save_modified_work_order(tmp_path, "work_order_modified.xlsx", change_business_fields)
    conflict = client.post(
        "/api/v1/workbench/work-orders/import",
        files={
            "file": (
                modified.name,
                modified.read_bytes(),
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        },
    )
    assert conflict.status_code == 409, conflict.text
    data = conflict.json()
    assert data["passed"] is False
    assert data["errorCode"] == "E_REV_CONTENT_CONFLICT"
    issue = data["report"]["issues"][0]
    assert issue["code"] == "E_REV_CONTENT_CONFLICT"
    assert {"targetQuantity", "frozenToleranceSpecs"} <= set(issue["context"]["conflictFields"])

    service = app.state.service
    rows = service.ledger.conn.execute(
        "SELECT revision, payload_json FROM cdm_objects WHERE kind = 'WorkOrder' AND id = 'wo-202612-001'"
    ).fetchall()
    assert [row["revision"] for row in rows] == ["rev-001"]
    stored = json.loads(rows[0]["payload_json"])
    assert stored["targetQuantity"] == 1
    assert stored["frozenToleranceSpecs"][0]["lowerLimit"] == 30.5
    outbox_count = service.ledger.conn.execute(
        "SELECT COUNT(*) FROM event_outbox WHERE event_type = 'WorkOrderReleased'"
    ).fetchone()[0]
    assert outbox_count == 1

    def bump_revision_with_changes(ws, headers):
        change_business_fields(ws, headers)
        for row in (2, 3):
            ws.cell(row=row, column=headers["revision"], value="rev-002")

    revised = _save_modified_work_order(tmp_path, "work_order_rev2.xlsx", bump_revision_with_changes)
    accepted = client.post(
        "/api/v1/workbench/work-orders/import",
        files={
            "file": (
                revised.name,
                revised.read_bytes(),
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        },
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["imported"] == 1
    rows = service.ledger.conn.execute(
        "SELECT revision, payload_json FROM cdm_objects WHERE kind = 'WorkOrder' AND id = 'wo-202612-001' ORDER BY revision"
    ).fetchall()
    assert [row["revision"] for row in rows] == ["rev-001", "rev-002"]
    revised_payload = json.loads(rows[-1]["payload_json"])
    assert revised_payload["targetQuantity"] == 2
    assert revised_payload["frozenToleranceSpecs"][0]["lowerLimit"] == 31.0
    assert service.ledger.conn.execute(
        "SELECT COUNT(*) FROM event_outbox WHERE event_type = 'WorkOrderReleased'"
    ).fetchone()[0] == 2


def test_workbench_ncr_and_quality_gate_enforce_identity_headers(tmp_path):
    app = create_app(runtime_dir=tmp_path / "runtime", initial_env="test")
    client = TestClient(app)
    assert client.post("/api/v1/workbench/work-orders/import").status_code == 200
    failed = client.post("/api/v1/workbench/simulate", json={"mode": "leak_fail"})
    assert failed.status_code == 200
    ncr_id = failed.json()["ncrRecord"]["id"]

    # 请求头角色优先于请求体：审计角色即使伪造质量角色也应被拒绝
    denied_ncr = client.post(
        f"/api/v1/workbench/ncr/{ncr_id}/dispose",
        headers=AUDITOR,
        json={
            "disposition": "REWORK",
            "ncrStatus": "CLOSED",
            "summaryNote": "越权尝试",
            "actor": "qa-1",
            "role": "quality-engineer",
        },
    )
    assert denied_ncr.status_code == 403
    assert denied_ncr.json()["report"]["issues"][0]["code"] == "E_AUTH_ROLE_FORBIDDEN"
    station = client.get("/api/v1/workbench/station/role-tightening-03").json()
    ncr = next(item for item in station["nonconformances"] if item["id"] == ncr_id)
    assert ncr["ncrStatus"] == "CREATED"

    # 仅带请求头身份（请求体不带 actor/role）时质量角色可以正常处置
    ok_ncr = client.post(
        f"/api/v1/workbench/ncr/{ncr_id}/dispose",
        headers=QUALITY,
        json={"disposition": "REWORK", "ncrStatus": "CLOSED", "summaryNote": "复检合格"},
    )
    assert ok_ncr.status_code == 200, ok_ncr.text
    assert ok_ncr.json()["nonconformance"]["ncrStatus"] == "CLOSED"

    denied_gate = client.post(
        "/api/v1/workbench/quality-gate/release",
        headers=AUDITOR,
        json={"productSnId": "sn-thruster-0009", "publisherId": "qms_publisher"},
    )
    assert denied_gate.status_code == 403
    assert denied_gate.json()["report"]["issues"][0]["code"] == "E_AUTH_ROLE_FORBIDDEN"
    denied_gate_operator = client.post(
        "/api/v1/workbench/quality-gate/release",
        headers=OPERATOR,
        json={"productSnId": "sn-thruster-0009", "publisherId": "qms_publisher"},
    )
    assert denied_gate_operator.status_code == 403

    ok_gate = client.post(
        "/api/v1/workbench/quality-gate/release",
        headers=QUALITY,
        json={"productSnId": "sn-thruster-0009", "publisherId": "qms_publisher"},
    )
    assert ok_gate.status_code == 200, ok_gate.text
    assert ok_gate.json()["asBuiltRelation"]["kind"] == "AsBuiltRelation"
    audit_rows = app.state.service.ledger.conn.execute(
        "SELECT actor FROM audit_log WHERE action = 'EXECUTE_BUSINESS_ACTION'"
    ).fetchall()
    assert any(row["actor"] == "qa-1" for row in audit_rows)


def test_sample_work_order_import_is_idempotent(tmp_path):
    app = create_app(runtime_dir=tmp_path / "runtime", initial_env="test")
    client = TestClient(app)

    first = client.post("/api/v1/workbench/work-orders/import")
    assert first.status_code == 200, first.text
    assert first.json()["imported"] == 1
    second = client.post("/api/v1/workbench/work-orders/import")
    assert second.status_code == 200, second.text
    assert second.json()["imported"] == 1

    station = client.get("/api/v1/workbench/station/role-tightening-03")
    assert station.status_code == 200
    assert station.json()["activeWorkOrder"]["workOrderCode"] == "WO-202612-001"


def test_candidate_ui_html_and_scripts_alignment():
    index = (STATIC / "index.html").read_text(encoding="utf-8")
    for needle in (
        'id="identitySelect"',
        'id="btnIdentityScope"',
        'id="identityScopePopover"',
        'data-tab="closed-loop"',
        'data-tab="traceability"',
        'data-tab="lot-impact"',
        'id="tab-closed-loop"',
        'id="tab-traceability"',
        'id="tab-lot-impact"',
        'id="opsSubtabs"',
        'data-subtab="ops-overview"',
        'data-subtab="ops-deploy"',
        'data-subtab="ops-backup"',
        'id="deploymentRoot"',
        'id="deploymentBackupRoot"',
        '/static/identity.js',
        '/static/candidate-ui.js',
        '/static/closed_loop.js',
        '/static/traceability.js',
        '/static/lot_impact.js',
        '/static/deployment.js',
        '/static/governance-integration-v2.js',
    ):
        assert needle in index, f"index.html 缺少 {needle}"
    assert 'data-tab="ops-deploy"' not in index
    assert 'id="tab-ops-deploy"' not in index
    assert "专业系统接入" in index and "单件制造闭环" in index and "单件制造履历" in index
    assert "物料批次影响分析" in index and "变更与生效" in index
    assert not (STATIC / "governance-integration.js").exists()

    app_js = (STATIC / "app.js").read_text(encoding="utf-8")
    for needle in ("X-Actor-Id", "X-Actor-Role", "X-Request-Id", "class ApiError", "errorCode", "report", "issues", "detail", "renderApiErrorBox"):
        assert needle in app_js, f"app.js 缺少 {needle}"
    assert "apiJson" in app_js
    assert app_js.count("actor: _currentApiIdentity().actorId") >= 2
    assert app_js.count("role: _currentApiIdentity().role") >= 2

    candidate_js = (STATIC / "candidate-ui.js").read_text(encoding="utf-8")
    assert "renderTechDetails();" not in candidate_js

    identity_js = (STATIC / "identity.js").read_text(encoding="utf-8")
    for needle in ("cdm_uns_identity_v1", "loadRoles", "/api/v1/authorization/roles", "withActor", "cdm:actor-changed", "rolesForAction"):
        assert needle in identity_js, f"identity.js 缺少 {needle}"

    closed_js = (STATIC / "closed_loop.js").read_text(encoding="utf-8")
    for needle in (
        "/api/v1/closed-loop/config", "/api/v1/closed-loop/runs", "/api/v1/closed-loop/run",
        "/resume", "/api/v1/closed-loop/source-revisions", "/api/v1/closed-loop/async-events",
        "credentialRef", "data-cl-aux-tab", "window.confirm",
    ):
        assert needle in closed_js, f"closed_loop.js 缺少 {needle}"

    trace_js = (STATIC / "traceability.js").read_text(encoding="utf-8")
    for needle in (
        "/api/v1/traceability/products/", "/api/v1/workbench/quality-package/",
        "导出单件质量包", "历史工单快照未受后续改版污染", "全链路数据溯源完整",
        "单件实装谱系", "工序时间轴", "未找到该单件的制造履历", "参数超差", "未关闭不合格项",
    ):
        assert needle in trace_js, f"traceability.js 缺少 {needle}"

    lot_js = (STATIC / "lot_impact.js").read_text(encoding="utf-8")
    for needle in (
        "/api/v1/lot-impact/sync", "/api/v1/lot-impact/lots", "/assess", "/dispositions",
        "/contain", "/close", "/api/v1/lot-impact/events", "data-lot-tab", "事件重算",
        "idempotencyKey", "window.confirm", "围堵受影响批次",
    ):
        assert needle in lot_js, f"lot_impact.js 缺少 {needle}"

    deploy_js = (STATIC / "deployment.js").read_text(encoding="utf-8")
    for needle in (
        "/api/v1/deployment/overview", "/api/v1/security/credentials",
        "/api/v1/ops/ledger-backups", "/api/v1/ops/logs", "deploymentBackupRoot",
        "/api/v1/health/live", "/api/v1/health/ready", "/api/v1/validation/status",
        "deploymentId", "scenarioLabel", "SQLite",
        'type="password"', "window.confirm", "rotate", "revoke",
        "cred.label || cred.credentialId",
    ):
        assert needle in deploy_js, f"deployment.js 缺少 {needle}"

    gov_js = (STATIC / "governance-integration-v2.js").read_text(encoding="utf-8")
    for needle in (
        "/api/v1/governance/change-requests",
        "/approve", "/apply", "/activate", "/rollback",
        "/api/v1/integrations/connectors", "/health",
        "/api/v1/integrations/calls", "/reconcile", "/resume",
        "/api/v1/integrations/datasets", "/api/v1/integrations/sync/batches",
        "/api/v1/integrations/sync/cursors?connectorId=", "/api/v1/integrations/sync/incremental",
        "/api/v1/integrations/mappings", "/validate", "/confirm", "/execute",
        "/api/v1/integrations/candidates", "/quarantine", "/api/v1/integrations/instant-analysis",
        "不得直接进入正式事实", "候选不得直接进入正式事实", "window.confirm", "apiJson",
    ):
        assert needle in gov_js, f"governance-integration-v2.js 缺少 {needle}"
    assert "Promise.resolve({ items: [] })" not in gov_js
    assert "function api(" not in gov_js

    i18n_js = (STATIC / "i18n.js").read_text(encoding="utf-8")
    for needle in (
        "governanceStatus", "loopRunStatus", "loopStepStatus", "lotImpactStatus",
        "gapCode", "integrationStatus", "mappingStatus", "candidateStatus",
        "syncBatchStatus", "credentialStatus", "PROMOTE_INTEGRATION_CANDIDATE",
        "CONSUME_MATERIAL", "LOCK_AS_BUILT_RELATION", "executionStatus",
        "integrationOperation", "（未识别）", "orderStatus", "lifecycleState",
        "EXECUTE_BUSINESS_ACTION", "LOT_IMPACT_EVENT_REJECTED",
    ):
        assert needle in i18n_js, f"i18n.js 缺少 {needle}"

    styles = (STATIC / "styles.css").read_text(encoding="utf-8")
    for needle in ("identity-switch", "identity-popover", "@media (max-width: 1360px)", "api-error-box", "trace-timeline", "select option", "max-height: calc(100vh - 40px)", "overflow-y: auto"):
        assert needle in styles, f"styles.css 缺少 {needle}"