"""PC-2 通用外部系统模拟器、故障注入与契约测试集单元/本地测试（不依赖 Docker）。"""

from __future__ import annotations

from pathlib import Path
import json
import socket
import threading
import time
import urllib.request

from fastapi.testclient import TestClient
import pytest
import uvicorn

from contract_tests.suite import ContractEnvironment, ContractTestSuite, load_environment_config
from core.envelope import validate_cloudevent_envelope
from simulator.app import SimulatorSettings, create_simulator_app

ROOT_DIR = Path(__file__).resolve().parents[1]
AUTH = {"Authorization": "Bearer sim-dev-key"}


class _RecordingPublisher:
    def __init__(self) -> None:
        self.calls = []

    def publish(self, topic, envelope, *, username=None, client_id=None):
        self.calls.append({"topic": topic, "envelope": envelope, "username": username, "clientId": client_id})
        return {"published": True, "reason": "accepted", "topic": topic, "eventId": envelope.get("id")}


def _new_app(settings=None, publisher=None):
    settings = settings or SimulatorSettings()
    state = None
    app = create_simulator_app(settings=settings, publisher=publisher)
    return app, app.state.simulator_state


def test_simulator_full_business_flow_and_idempotent_replay() -> None:
    app, _ = _new_app()
    client = TestClient(app)
    assert client.post("/sim/v1/admin/reset", headers=AUTH).status_code == 200

    # 读取契约
    r = client.get("/sim/v1/erp/work-orders?page=1&page_size=1", headers=AUTH)
    assert r.status_code == 200 and r.json()["source"] == "simulated"
    assert r.json()["data"]["total"] == 1
    r = client.get("/sim/v1/erp/work-orders/changes?", headers=AUTH)
    assert r.status_code == 200 and r.json()["data"]["nextCursor"] == "0"
    assert client.get("/sim/v1/plm/bop-routes/bop-sim-thruster-01", headers=AUTH).status_code == 200
    assert client.get("/sim/v1/qms/inspections/insp-sim-seed-001", headers=AUTH).status_code == 200
    assert client.get("/sim/v1/mes/work-orders/not-exist", headers=AUTH).json()["error"]["code"] == "E_NOT_FOUND"

    # 写动作：接收工单 + 幂等重放
    adopt_body = {"actor": "sim-op", "idempotencyKey": "key-adopt"}
    r1 = client.post("/sim/v1/mes/work-orders/wo-sim-2026-001/adopt", headers=AUTH, json=adopt_body)
    assert r1.status_code == 200
    j1 = r1.json()
    assert j1["replayed"] is False and j1["data"]["orderStatus"] == "IN_PROGRESS"
    r2 = client.post("/sim/v1/mes/work-orders/wo-sim-2026-001/adopt", headers=AUTH, json=adopt_body)
    assert r2.status_code == 200 and r2.json()["replayed"] is True
    assert r2.json()["data"] == j1["data"]
    conflict = client.post("/sim/v1/mes/work-orders/wo-sim-2026-001/adopt", headers=AUTH,
                           json={"actor": "other", "idempotencyKey": "key-adopt"})
    assert conflict.status_code == 409 and conflict.json()["error"]["code"] == "E_IDEMPOTENCY_CONFLICT"

    # 确认产品 -> 开始工序 -> 消耗物料 -> 检验 -> 放行 -> 处置 NCR
    r = client.post("/sim/v1/mes/product-units/sn-sim-001/confirm", headers=AUTH,
                    json={"workOrderId": "wo-sim-2026-001", "actor": "sim-op", "idempotencyKey": "k-confirm"})
    assert r.status_code == 200 and r.json()["data"]["lifecycleState"] == "IN_PROCESS"
    r = client.post("/sim/v1/mes/operations/exec-sim-001/start", headers=AUTH,
                    json={"productSnId": "sn-sim-001", "roleId": "role-tightening-03", "operationDefId": "op-torque-seal-10",
                          "actor": "sim-op", "idempotencyKey": "k-start"})
    assert r.status_code == 200 and r.json()["data"]["executionState"] == "RUNNING"
    r = client.post("/sim/v1/mes/material-consumptions", headers=AUTH,
                    json={"productSnId": "sn-sim-001", "materialLotId": "lot-sim-bolt-001", "quantity": 2,
                          "unitOfMeasure": "EA", "workPointCode": "WP-FLANGE-BOLT-01", "actor": "sim-op",
                          "idempotencyKey": "k-consume"})
    assert r.status_code == 200 and r.json()["data"]["consumedQuantity"] == 2.0
    # 隔离批次消耗必须业务拒绝
    r_bad = client.post("/sim/v1/mes/material-consumptions", headers=AUTH,
                        json={"productSnId": "sn-sim-001", "materialLotId": "lot-sim-seal-002", "quantity": 1,
                              "workPointCode": "WP-FLANGE-BOLT-01", "idempotencyKey": "k-consume-bad"})
    assert r_bad.status_code == 409 and r_bad.json()["error"]["code"] == "E_BUSINESS_REJECTED"
    r = client.post("/sim/v1/qms/inspections", headers=AUTH,
                    json={"inspectionId": "insp-sim-new-001", "executionId": "exec-sim-001", "productSnId": "sn-sim-001",
                          "inspectionType": "IN_PROCESS", "inspectorId": "qa-sim", "inspectionResult": "PASS",
                          "idempotencyKey": "k-insp"})
    assert r.status_code == 200 and r.json()["data"]["inspectionResult"] == "PASS"
    r = client.post("/sim/v1/qms/quality-releases", headers=AUTH,
                    json={"gateCode": "gate-sim-new-001", "productSnId": "sn-sim-001", "approverId": "qa-lead",
                          "evidenceRefs": ["insp-sim-new-001"], "idempotencyKey": "k-release"})
    assert r.status_code == 200 and r.json()["data"]["decision"] == "RELEASED"
    r = client.post("/sim/v1/qms/nonconformances/ncr-sim-001/dispose", headers=AUTH,
                    json={"disposition": "USE_AS_IS", "ncrStatus": "CLOSED", "actor": "mrb", "idempotencyKey": "k-ncr"})
    assert r.status_code == 200 and r.json()["data"]["ncrStatus"] == "CLOSED"

    # 增量读取返回变更并按游标推进
    r = client.get("/sim/v1/erp/work-orders/changes?cursor=0", headers=AUTH)
    data = r.json()["data"]
    assert len(data["items"]) >= 6
    r_next = client.get(f"/sim/v1/erp/work-orders/changes?cursor={data['nextCursor']}", headers=AUTH)
    assert r_next.json()["data"]["items"] == []


def test_simulator_auth_faults_reset_and_validation_errors() -> None:
    app, _ = _new_app()
    client = TestClient(app)

    missing = client.get("/sim/v1/erp/work-orders")
    assert missing.status_code == 401 and missing.json()["error"]["code"] == "E_AUTH_MISSING"
    expired = client.get("/sim/v1/erp/work-orders", headers={"Authorization": "Bearer expired-key"})
    assert expired.status_code == 401 and expired.json()["error"]["code"] == "E_AUTH_EXPIRED"
    invalid = client.get("/sim/v1/erp/work-orders", headers={"X-Simulator-Api-Key": "wrong"})
    assert invalid.status_code == 401 and invalid.json()["error"]["code"] == "E_AUTH_EXPIRED"
    assert client.get("/sim/v1/erp/work-orders?page=0", headers=AUTH).status_code == 400
    assert client.get("/sim/v1/erp/work-orders?page_size=101", headers=AUTH).status_code == 400
    assert client.get("/sim/v1/erp/work-orders/changes?cursor=abc", headers=AUTH).json()["error"]["code"] == "E_VALIDATION"

    # 缺少幂等键 / 头与体不一致 / 错误故障类型
    assert client.post("/sim/v1/mes/work-orders/wo-sim-2026-001/adopt", headers=AUTH, json={"actor": "x"}).status_code == 400
    mismatch = client.post("/sim/v1/mes/work-orders/wo-sim-2026-001/adopt", headers={**AUTH, "Idempotency-Key": "a"},
                           json={"actor": "x", "idempotencyKey": "b"})
    assert mismatch.status_code == 400 and mismatch.json()["error"]["code"] == "E_VALIDATION"
    bad_fault = client.post("/sim/v1/admin/fault-profiles", headers=AUTH,
                            json={"profileId": "bad", "fault": {"type": "UNKNOWN"}})
    assert bad_fault.status_code == 400

    # 故障档：TRANSIENT_ERROR / BUSINESS_REJECT / TIMEOUT / AUTH_MISSING / DELAY / RATE_LIMIT
    def add_fault(pid, system, op, ftype, **extra):
        body = {"profileId": pid, "match": {"system": system, "operation": op},
                "fault": {"type": ftype, "remainingCount": 1, **extra}}
        r = client.post("/sim/v1/admin/fault-profiles", headers=AUTH, json=body)
        assert r.status_code == 200, r.text

    add_fault("f-transient", "ERP", "read-work-orders", "TRANSIENT_ERROR", httpStatus=503, errorCode="E_TRANSIENT")
    r = client.get("/sim/v1/erp/work-orders", headers=AUTH)
    assert r.status_code == 503 and r.json()["error"]["code"] == "E_TRANSIENT" and r.json()["error"]["retryable"] is True
    assert r.headers["X-Simulator-Fault-Profile"] == "f-transient"
    assert r.headers["X-Simulator-Fault-Type"] == "TRANSIENT_ERROR"
    # remainingCount=1 应已消耗
    assert client.get("/sim/v1/erp/work-orders", headers=AUTH).status_code == 200

    add_fault("f-business", "MES", "write-adopt-work-order", "BUSINESS_REJECT")
    r = client.post("/sim/v1/mes/work-orders/wo-sim-2026-001/adopt", headers=AUTH,
                    json={"actor": "x", "idempotencyKey": "fb-1"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "E_BUSINESS_REJECTED"

    add_fault("f-timeout", "MES", "write-adopt-work-order", "TIMEOUT", httpStatus=504, errorCode="E_TIMEOUT")
    r = client.post("/sim/v1/mes/work-orders/wo-sim-2026-001/adopt", headers=AUTH,
                    json={"actor": "x", "idempotencyKey": "ft-1"})
    assert r.status_code == 504 and r.json()["status"] == "FAILED" and r.json()["error"]["code"] == "E_TIMEOUT"

    add_fault("f-auth", "ERP", "read-work-orders", "AUTH_MISSING")
    r = client.get("/sim/v1/erp/work-orders", headers=AUTH)
    assert r.status_code == 401 and r.json()["error"]["code"] == "E_AUTH_MISSING"

    add_fault("f-ratelimit", "ERP", "read-work-orders", "RATE_LIMIT")
    r = client.get("/sim/v1/erp/work-orders", headers=AUTH)
    assert r.status_code == 429 and r.json()["error"]["code"] == "E_TRANSIENT" and r.json()["error"]["retryable"] is True

    add_fault("f-delay", "ERP", "read-work-orders", "DELAY", delayMs=80)
    started = time.time()
    r = client.get("/sim/v1/erp/work-orders", headers=AUTH)
    assert r.status_code == 200 and time.time() - started >= 0.06
    assert r.headers["X-Simulator-Fault-Type"] == "DELAY"

    assert len(client.get("/sim/v1/admin/fault-profiles", headers=AUTH).json()["data"]["items"]) == 0

    # reset 清空幂等缓存、故障档并返回确定性 datasetSha256
    first = client.post("/sim/v1/admin/reset", headers=AUTH).json()["data"]
    client.post("/sim/v1/admin/fault-profiles", headers=AUTH,
                json={"profileId": "persist", "fault": {"type": "DELAY", "delayMs": 1}})
    client.post("/sim/v1/mes/work-orders/wo-sim-2026-001/adopt", headers=AUTH,
                json={"actor": "x", "idempotencyKey": "before-reset"})
    state_before = client.get("/sim/v1/admin/state", headers=AUTH).json()["data"]
    assert state_before["idempotencyKeyCount"] >= 1 and state_before["faultProfileCount"] == 1
    second = client.post("/sim/v1/admin/reset", headers=AUTH).json()["data"]
    assert first["datasetSha256"] == second["datasetSha256"]
    state_after = client.get("/sim/v1/admin/state", headers=AUTH).json()["data"]
    assert state_after["idempotencyKeyCount"] == 0 and state_after["faultProfileCount"] == 0
    assert client.get("/sim/v1/health").json()["data"]["datasetSha256"] == first["datasetSha256"]


def test_simulator_mqtt_event_contract_and_duplicate_delivery_fault() -> None:
    publisher = _RecordingPublisher()
    app, _ = _new_app(publisher=publisher)
    client = TestClient(app)
    site_config = json.loads((ROOT_DIR / "data" / "sites" / "test" / "config.json").read_text(encoding="utf-8"))

    r = client.post("/sim/v1/admin/mqtt/publish", headers=AUTH,
                    json={"eventType": "WorkOrderReleased", "eventId": "evt-unit-1", "duplicate": True})
    assert r.status_code == 200
    data = r.json()["data"]
    assert data["published"] is True and data["duplicate"] is True
    assert len(publisher.calls) == 2
    assert publisher.calls[0]["username"] == "simulator_mes"
    envelope = data["event"]
    topic = data["topic"]
    assert envelope["specversion"] == "1.0" and envelope["source"] == "simulator_mes"
    assert envelope["data"]["source"] == "simulated" and envelope["data"]["workOrder"]["source"] == "simulated"
    assert publisher.calls[0]["envelope"]["id"] == publisher.calls[1]["envelope"]["id"] == "evt-unit-1"
    report = validate_cloudevent_envelope(envelope, topic=topic, publisher_id="simulator_mes", site_config=site_config)
    assert report.passed, [e.to_dict() for e in report.errors]

    # 自动写事件：adopt -> WorkOrderReleased；重复投递故障档 -> 发布两次同 eventId
    client.post("/sim/v1/admin/reset", headers=AUTH)
    r = client.post("/sim/v1/mes/work-orders/wo-sim-2026-001/adopt", headers=AUTH,
                    json={"actor": "sim-op", "idempotencyKey": "k-mqtt-auto"})
    assert r.status_code == 200
    assert r.json()["meta"]["mqtt"]["published"] is True
    assert len(publisher.calls) == 3
    auto_event = publisher.calls[2]["envelope"]
    assert auto_event["type"] == "cdm.uns.business.production.WorkOrderReleased"
    assert auto_event["data"]["workOrder"]["orderStatus"] == "IN_PROGRESS"

    # 质量类事件使用 simulator_qms 身份
    r = client.post("/sim/v1/qms/inspections", headers=AUTH,
                    json={"inspectionId": "insp-unit-2", "executionId": "exec-x", "productSnId": "sn-x",
                          "inspectionResult": "PASS", "idempotencyKey": "k-missing-parent"})
    # 缺执行/产品样例对象应返回 404；先走完整流程后事件走 qms
    assert r.status_code == 404

    # reset 后构造完整流程触发 InspectionCompleted / QualityGateReleased
    client.post("/sim/v1/admin/reset", headers=AUTH)
    for path, body in (
        ("/sim/v1/mes/work-orders/wo-sim-2026-001/adopt", {"actor": "op", "idempotencyKey": "k1"}),
        ("/sim/v1/mes/product-units/sn-unit-1/confirm", {"workOrderId": "wo-sim-2026-001", "actor": "op", "idempotencyKey": "k2"}),
        ("/sim/v1/mes/operations/exec-unit-1/start",
         {"productSnId": "sn-unit-1", "roleId": "role-tightening-03", "operationDefId": "op-torque-seal-10", "idempotencyKey": "k3"}),
        ("/sim/v1/qms/inspections",
         {"inspectionId": "insp-unit-01", "executionId": "exec-unit-1", "productSnId": "sn-unit-1", "inspectionResult": "PASS", "idempotencyKey": "k4"}),
        ("/sim/v1/qms/quality-releases", {"gateCode": "gate-unit-1", "productSnId": "sn-unit-1", "idempotencyKey": "k5"}),
    ):
        resp = client.post(path, headers=AUTH, json=body)
        assert resp.status_code == 200, (path, resp.text)
    qms_events = [c for c in publisher.calls if c["username"] == "simulator_qms"]
    assert len(qms_events) == 2
    assert qms_events[0]["envelope"]["type"] == "cdm.uns.business.quality.InspectionCompleted"
    assert qms_events[1]["envelope"]["type"] == "cdm.uns.business.quality.QualityGateReleased"
    for call in qms_events:
        assert call["envelope"]["source"] == "simulator_qms"
        rep = validate_cloudevent_envelope(call["envelope"], topic=call["topic"], publisher_id="simulator_qms", site_config=site_config)
        assert rep.passed, [e.to_dict() for e in rep.errors]

    # DUPLICATE_DELIVERY 故障档触发重复发布
    publisher.calls.clear()
    client.post("/sim/v1/admin/reset", headers=AUTH)
    r = client.post("/sim/v1/admin/fault-profiles", headers=AUTH, json={
        "profileId": "unit-dup-mqtt", "match": {"system": "MQTT", "operation": "publish"},
        "fault": {"type": "DUPLICATE_DELIVERY", "remainingCount": 1},
    })
    assert r.status_code == 200
    r = client.post("/sim/v1/admin/mqtt/publish", headers=AUTH,
                    json={"eventType": "QualityGateReleased", "eventId": "evt-unit-dup"})
    assert r.status_code == 200 and r.json()["data"]["duplicate"] is True
    assert r.headers["X-Simulator-Fault-Type"] == "DUPLICATE_DELIVERY"
    assert len(publisher.calls) == 2


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_contract_suite_against_local_simulator_and_config_entry(tmp_path: Path, monkeypatch) -> None:
    port = _free_port()
    settings = SimulatorSettings(api_keys={"sim-dev-key"}, expired_keys={"expired-key"})
    app = create_simulator_app(settings=settings)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{port}"
    try:
        deadline = time.time() + 8
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(f"{base_url}/sim/v1/health", timeout=1) as resp:
                    if resp.status == 200:
                        break
            except Exception:  # noqa: BLE001
                time.sleep(0.1)
        env = load_environment_config(ROOT_DIR / "profiles" / "contract" / "environment.example.json")
        env.base_url = base_url
        report = ContractTestSuite(env).run()
        assert report["reportVersion"] == "contract-test-report/v1"
        assert report["datasetSha256"]
        assert report["summary"]["failed"] == 0, json.dumps(report, ensure_ascii=False, indent=2)
        assert report["summary"]["passed"] == 9
        assert report["summary"]["skipped"] == 4  # 未启用 MQTT 时跳过 CT-MQTT-01..04
        case_ids = [r["caseId"] for r in report["results"]]
        assert case_ids[:9] == ["CT-REST-01", "CT-REST-02", "CT-REST-03", "CT-REST-04", "CT-REST-05",
                                "CT-REST-06", "CT-REST-07", "CT-REST-08", "CT-CAP-01"]
        for result in report["results"]:
            for key in ("caseId", "protocol", "scenario", "status", "durationMs", "details"):
                assert key in result
        assert "sim-dev-key" not in json.dumps(report, ensure_ascii=False)
        assert "expired-key" not in json.dumps(report, ensure_ascii=False)
        assert all(k not in ("apiKey", "apiKeyValue", "password") for k in report["environment"].keys())
    finally:
        server.should_exit = True
        thread.join(timeout=5)

    # 客户环境配置入口：凭据从环境变量解析，管理面关闭时跳过故障注入/reset 用例
    monkeypatch.setenv("CDM_UNS_CONTRACT_API_KEY", "secret-from-env")
    customer_env = load_environment_config(ROOT_DIR / "profiles" / "contract" / "environment.customer.example.json")
    assert customer_env.api_key == "secret-from-env"
    assert customer_env.admin_enabled is False
    assert customer_env.profile == "customer"
    assert customer_env.base_url.startswith("https://customer-test.example.invalid")
    assert "apiKey" not in customer_env.to_public_dict()