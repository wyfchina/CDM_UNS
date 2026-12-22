"""PC-4 Docker 集成测试：真实模拟器服务的单件制造闭环与 HTTP 路由。

运行前提：`docker compose up -d --build` 已启动 emqx、iotdb、simulator（localhost:8080）。
"""

from __future__ import annotations

import json
from pathlib import Path
import urllib.error
import urllib.request
import uuid

from fastapi.testclient import TestClient
import pytest

from control_plane.app import create_app
from control_plane.closed_loop import ClosedLoopService
from control_plane.service import ControlPlaneService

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


def test_pc4_live_simulator_closed_loop_and_http_traceability(tmp_path: Path) -> None:
    status, payload = _admin("POST", "/sim/v1/admin/reset", {})
    assert status == 200 and payload["source"] == "simulated"
    run_tag = uuid.uuid4().hex[:8]

    # 服务层：直接经真实模拟器 REST 契约完成单件制造闭环
    service = ControlPlaneService(runtime_dir=tmp_path / "runtime_service", initial_env="test")
    loop = ClosedLoopService(service, simulator_base_url=SIMULATOR_URL)
    try:
        result = loop.run(idempotency_key=f"pc4-live-{run_tag}")
        assert result["status"] == "COMPLETED", result
        assert len(result["steps"]) == 14
        assert all(step["status"] == "SUCCEEDED" for step in result["steps"])
        assert len(result["result"]["externalConfirmations"]) == 12
        assert all(item["status"] == "SUCCEEDED" for item in result["result"]["externalConfirmations"])
        trace = loop.product_history("sn-sim-2026-001")
        assert trace["provenanceComplete"] is True
        assert trace["counts"]["executions"] == 1
        assert trace["counts"]["materialConsumptions"] == 1
        assert trace["counts"]["parameters"] == 2
        assert trace["counts"]["qualityReleases"] == 1
        assert len(trace["canonicalRelations"]) == 13
        assert all(rel["provenanceComplete"] for rel in trace["canonicalRelations"])
    finally:
        loop.close()
        service.ledger.close()

    # HTTP 路由：经控制面 API 走同一闭环并查询制造履历
    status, _ = _admin("POST", "/sim/v1/admin/reset", {})
    assert status == 200
    app = create_app(runtime_dir=tmp_path / "runtime_http", initial_env="test")
    with TestClient(app) as client:
        config = client.get("/api/v1/closed-loop/config")
        assert config.status_code == 200 and len(config.json()["steps"]) == 14
        run_headers = {"X-Actor-Id": "workbench-operator", "X-Actor-Role": "operator"}
        run = client.post("/api/v1/closed-loop/run", json={
            "idempotencyKey": f"pc4-live-http-{run_tag}",
            "simulatorBaseUrl": SIMULATOR_URL,
        }, headers=run_headers)
        assert run.status_code == 200, run.text
        body = run.json()
        assert body["status"] == "COMPLETED"
        run_id = body["runId"]
        replay = client.post("/api/v1/closed-loop/run", json={
            "idempotencyKey": f"pc4-live-http-{run_tag}",
            "simulatorBaseUrl": SIMULATOR_URL,
        }, headers=run_headers)
        assert replay.status_code == 200 and replay.json()["replayed"] is True
        detail = client.get(f"/api/v1/closed-loop/runs/{run_id}")
        assert detail.status_code == 200 and detail.json()["status"] == "COMPLETED"
        trace_resp = client.get("/api/v1/traceability/products/sn-sim-2026-001")
        assert trace_resp.status_code == 200
        trace_body = trace_resp.json()
        assert trace_body["provenanceComplete"] is True
        assert trace_body["counts"]["executions"] == 1
        assert trace_body["counts"]["qualityReleases"] == 1
        assert trace_body["workOrder"]["snapshot"]["object"]["orderStatus"] == "IN_PROGRESS"
    _admin("POST", "/sim/v1/admin/reset", {})