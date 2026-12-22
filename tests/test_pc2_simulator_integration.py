"""PC-2 Docker 集成测试：通用模拟器独立容器、EMQX 发布与控制面消费者幂等。

运行前提：`docker compose up -d --build` 已启动 emqx、iotdb、simulator（localhost:8080）。
"""

from __future__ import annotations

import json
from pathlib import Path
import time
import urllib.error
import urllib.request
import uuid

import pytest

from adapters.mqtt_bridge import MqttConsumerWorker
from contract_tests.suite import ContractEnvironment, ContractTestSuite
from ledger.store import UnifiedLedgerStore

ROOT_DIR = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.integration

SIMULATOR_URL = "http://localhost:8080"
SIMULATOR_AUTH = {"Authorization": "Bearer sim-dev-key", "Content-Type": "application/json"}
WORK_ORDER_TOPIC = "test/uns/factory-a/site-x/business/production/WorkOrderReleased/v1"


def _request(method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(f"{SIMULATOR_URL}{path}", data=data, headers=SIMULATOR_AUTH, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def _wait_until(predicate, timeout_sec: float = 8.0, interval: float = 0.1) -> bool:
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return False


def test_pc2_contract_suite_all_cases_against_docker_stack() -> None:
    env = ContractEnvironment(
        environment_id="docker-local-simulator",
        profile="simulator",
        base_url=SIMULATOR_URL,
        api_key="sim-dev-key",
        expired_api_key="expired-key",
        admin_enabled=True,
        mqtt_enabled=True,
        mqtt_host="localhost",
        mqtt_port=1883,
        mqtt_username="test_consumer",
        mqtt_password="dev",
        mqtt_topic_prefix="test/uns/factory-a/site-x",
        mqtt_timeout_sec=6.0,
    )
    report = ContractTestSuite(env).run()
    assert report["summary"]["failed"] == 0, json.dumps(report, ensure_ascii=False, indent=2)
    assert report["summary"]["passed"] == 13
    assert report["summary"]["skipped"] == 0
    assert report["summary"]["total"] == 13
    assert report["datasetSha256"]
    case_ids = [r["caseId"] for r in report["results"]]
    assert case_ids == [
        "CT-REST-01", "CT-REST-02", "CT-REST-03", "CT-REST-04", "CT-REST-05", "CT-REST-06",
        "CT-REST-07", "CT-REST-08", "CT-CAP-01", "CT-MQTT-01", "CT-MQTT-02", "CT-MQTT-03", "CT-MQTT-04",
    ]


def test_control_plane_consumer_accepts_simulator_event_and_ignores_duplicate(
    tmp_path: Path, test_site_config: dict
) -> None:
    status, payload = _request("POST", "/sim/v1/admin/reset", {})
    assert status == 200 and payload["source"] == "simulated"

    run_tag = uuid.uuid4().hex[:8]
    store = UnifiedLedgerStore(tmp_path / f"pc2_mqtt_{run_tag}.db")
    consumer = MqttConsumerWorker(
        ledger=store,
        site_config=test_site_config,
        consumer_group=f"cg-pc2-{run_tag}",
        client_id=f"pc2-consumer-{run_tag}",
        username="test_consumer",
        password="dev",
    )
    event_id = f"sim-evt-pc2-{run_tag}"
    consumer.start([WORK_ORDER_TOPIC], clean_start=True, session_expiry_seconds=60)
    try:
        status, payload = _request("POST", "/sim/v1/admin/mqtt/publish",
                                   {"eventType": "WorkOrderReleased", "eventId": event_id, "duplicate": True})
        assert status == 200 and payload["data"]["published"] is True
        assert payload["data"]["duplicate"] is True
        assert payload["data"]["event"]["source"] == "simulator_mes"
        assert payload["data"]["event"]["data"]["source"] == "simulated"

        assert _wait_until(
            lambda: len(consumer.processed_events) >= 1 and len(consumer.duplicate_events) >= 1, timeout_sec=6.0
        ), f"processed={consumer.processed_events} duplicate={consumer.duplicate_events} rejected={consumer.rejected_events}"
        assert consumer.processed_events.count(event_id) == 1
        assert consumer.duplicate_events.count(event_id) == 1
        assert consumer.rejected_events == []
    finally:
        consumer.stop()
        store.close()