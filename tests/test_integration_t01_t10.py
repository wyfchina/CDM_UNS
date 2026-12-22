"""本地 Docker 容器栈（EMQX 5.8 + Apache IoTDB 1.3.3）实跑集成测试（覆盖 T01–T10 闭环）。

运行前提：已通过 `docker compose up -d` 启动本地 EMQX (1883) 与 IoTDB REST v2 (18080)。
"""

from __future__ import annotations

import json
from pathlib import Path
import time
import uuid

import pytest

from adapters.excel_importer import import_work_orders_from_excel
from adapters.iotdb_writer import IoTDBIngestionWorker, RestIoTDBClient
from adapters.mqtt_bridge import MqttConsumerWorker, OutboxRelay, publish_once_mqttv5
from adapters.simulator import build_tightening_sample
from core.errors import (
    E_GOV_BASELINE_ORIGIN_FORBIDDEN,
    E_GOV_DEMO_APPROVED_FORBIDDEN,
    E_POINT_UNREGISTERED,
    E_REV_STALE_REVISION,
    E_SCHEMA_VERSION_MISMATCH,
    E_TOPIC_SPARKPLUG_ENV_PREFIX,
    E_TOPIC_WILDCARD_FORBIDDEN,
    W_TIME_CLOCK_SKEW,
)
from core.governance import validate_governance
from core.schema_loader import SchemaRegistryValidator
from core.uns_rules import parse_and_validate_topic, validate_topic_contract
from ledger.audit import verify_audit_chain
from ledger.store import UnifiedLedgerStore
from pipeline.runner import DeterministicPipelineRunner

ROOT_DIR = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.integration


def _wait_until(predicate, timeout_sec: float = 8.0, interval: float = 0.2) -> bool:
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return False


def test_real_emqx_and_iotdb_t01_to_t10_closure(
    tmp_path: Path,
    test_site_config: dict,
    schema_validator: SchemaRegistryValidator,
    relation_registry: dict,
) -> None:
    """在真实 EMQX 5.8 与 Apache IoTDB 容器上实跑 T01–T10 与拧紧工位端到端闭环。"""
    iotdb = RestIoTDBClient(base_url="http://localhost:18080")
    if not iotdb.ping():
        pytest.fail("Apache IoTDB REST v2 (http://localhost:18080/ping) 不可达，请确认 docker compose up -d 已就绪")

    run_tag = uuid.uuid4().hex[:8]
    db_path = tmp_path / f"e2e_{run_tag}.db"
    store = UnifiedLedgerStore(db_path)
    try:
        # 1. 受控 Excel 导入工单（释放 WorkOrderReleased Outbox）
        orders, xl_rep = import_work_orders_from_excel(
            ROOT_DIR / "data" / "golden" / "excel" / "work_order_import.xlsx",
            site_config=test_site_config,
            ledger=store,
            schema_validator=schema_validator,
            relation_registry=relation_registry,
        )
        assert xl_rep.passed and len(orders) == 1

        # 2. 启动持久会话消费者（T01 幂等 + T03 Checkpoint + IoTDB 持久化）
        iotdb_worker = IoTDBIngestionWorker(
            ledger=store,
            iotdb_client=iotdb,
            site_config=test_site_config,
            consumer_group=f"cg-iotdb-{run_tag}",
        )
        param_topic = "test/uns/factory-a/site-x/business/execution/ProcessParameterRecorded/v1"
        wo_topic = "test/uns/factory-a/site-x/business/production/WorkOrderReleased/v1"
        metric_topic = "test/uns/factory-a/site-x/area-a/line-1/station-3/role-tightening-03/metric/v1"

        consumer = MqttConsumerWorker(
            ledger=store,
            site_config=test_site_config,
            consumer_group=f"cg-e2e-{run_tag}",
            client_id=f"test-consumer-{run_tag}",
            username="test_consumer",
            password="dev",
            on_business_event=lambda t, ce: (
                iotdb_worker.ingest_parameter_event(t, ce)
                if ce.get("data", {}).get("eventType") == "ProcessParameterRecorded"
                else None
            ),
        )
        consumer.start([wo_topic, param_topic, metric_topic], clean_start=True, session_expiry_seconds=600)

        # 3. 固定管道产生 1 条合格拧紧 + 1 条 T10 超阈值样本 + 1 条超差 FAIL 样本
        runner = DeterministicPipelineRunner(
            site_config=test_site_config,
            ledger=store,
            schema_validator=schema_validator,
            relation_registry=relation_registry,
        )
        sample_ok = build_tightening_sample(
            point_id="pt-torque-nm",
            value=32.18,
            sequence_number=101,
            record_id=f"rec-ok-{run_tag}",
        )
        res_ok = runner.process_telemetry_sample(sample_ok, force_emit=True)
        assert res_ok.accepted and res_ok.parameter_record["resultCode"] == "PASS"

        # T10 实跑：时钟偏差 12s，保留两端时间戳并标注告警
        sample_t10 = build_tightening_sample(
            point_id="pt-torque-nm",
            value=32.40,
            sequence_number=102,
            clock_skew_ms=12000,
            record_id=f"rec-t10-{run_tag}",
        )
        res_t10 = runner.process_telemetry_sample(sample_t10, force_emit=True)
        assert res_t10.accepted and res_t10.report.has_code(W_TIME_CLOCK_SKEW)

        # Outbox Relay 发往真实 EMQX
        relay = OutboxRelay(ledger=store, site_config=test_site_config)
        relay_res = relay.relay_pending(limit=20)
        assert all(item["status"] == "PUBLISHED" for item in relay_res), f"Outbox 投递异常: {relay_res}"

        assert _wait_until(lambda: len(consumer.processed_events) >= 3, timeout_sec=8.0), (
            f"消费者未及时收到 3 条事件: processed={consumer.processed_events}"
        )

        # 核验 IoTDB 真实落库数量（先查基线以支持可重复运行）
        iotdb_device = res_ok.parameter_record["iotdbPointer"]["devicePath"]
        count_before_dup = iotdb.count_points(iotdb_device, "pt_torque_nm")
        assert count_before_dup >= 2

        # === T01：重复投递相同 eventId -> EMQX 重新投递，但 Inbox 拦截且 IoTDB 点数不增加 ===
        dup_row = store.conn.execute(
            "SELECT topic, publisher_id, envelope_json FROM event_outbox WHERE event_type='ProcessParameterRecorded' LIMIT 1"
        ).fetchone()
        dup_ce = json.loads(dup_row["envelope_json"])
        dup_pub = publish_once_mqttv5(
            host="localhost",
            port=1883,
            username=dup_row["publisher_id"],
            password="dev",
            client_id=f"t01-dup-{run_tag}",
            topic=dup_row["topic"],
            payload_bytes=json.dumps(dup_ce, ensure_ascii=False).encode("utf-8"),
        )
        assert dup_pub.accepted
        assert _wait_until(lambda: dup_ce["id"] in consumer.duplicate_events, timeout_sec=6.0)
        assert iotdb.count_points(iotdb_device, "pt_torque_nm") == count_before_dup

        # === T03：消费者断线期间发布新事件，重连后按持久会话与 Checkpoint 补齐且不重复 ===
        cp_before = store.get_checkpoint(f"cg-e2e-{run_tag}", param_topic)
        assert cp_before is not None
        seq_before = cp_before["last_sequence_no"]

        consumer.stop()
        time.sleep(0.5)

        sample_missed = build_tightening_sample(
            point_id="pt-torque-nm",
            value=31.95,
            sequence_number=103,
            record_id=f"rec-t03-{run_tag}",
        )
        res_missed = runner.process_telemetry_sample(sample_missed, force_emit=True)
        assert res_missed.accepted
        relay_t03 = relay.relay_pending(limit=20)
        assert all(item["status"] == "PUBLISHED" for item in relay_t03)

        # 以相同 client_id + clean_start=False 重连 EMQX，补齐离线期间 QoS 1 消息
        consumer.start([wo_topic, param_topic, metric_topic], clean_start=False, session_expiry_seconds=600)
        assert _wait_until(
            lambda: (store.get_checkpoint(f"cg-e2e-{run_tag}", param_topic) or {}).get("last_sequence_no", 0) > seq_before,
            timeout_sec=8.0,
        ), "T03 断线重连后未能按 Checkpoint 推进补齐消息"
        consumer.stop()

        # === T07：真实 EMQX Broker ACL 拒收未授权发布者（Not authorized） ===
        t07_iotdb = publish_once_mqttv5(
            host="localhost",
            port=1883,
            username="iotdb_writer",
            password="dev",
            client_id=f"t07-iotdb-{run_tag}",
            topic=wo_topic,
            payload_bytes=b'{"test":"t07_forbidden"}',
            qos=1,
        )
        assert not t07_iotdb.accepted, f"iotdb_writer 越权发布必须被 EMQX ACL 拒绝，实际结果: {t07_iotdb}"

        t07_unauth = publish_once_mqttv5(
            host="localhost",
            port=1883,
            username="unauthorized_client",
            password="dev",
            client_id=f"t07-unauth-{run_tag}",
            topic=metric_topic,
            payload_bytes=b'{"test":"t07_unauth"}',
            qos=1,
        )
        assert not t07_unauth.accepted, f"unauthorized_client 越权发布必须被 EMQX 拒绝，实际结果: {t07_unauth}"

        # === T02 / T04 / T05 / T06 / T08 / T09 同链路复核 ===
        assert parse_and_validate_topic("test/uns/factory-a/site-x/area-a/line-1/+/role-tightening-03/metric/v1")[1].has_code(E_TOPIC_WILDCARD_FORBIDDEN)
        assert validate_topic_contract(metric_topic, site_config=test_site_config, schema_version="2.0.0")[1].has_code(E_SCHEMA_VERSION_MISMATCH)
        assert validate_governance("synthetic_demo", "approved", environment="test").has_code(E_GOV_DEMO_APPROVED_FORBIDDEN)
        assert validate_governance("simulation", "candidate_not_approved", event_type="EngineeringBaselineApproved").has_code(E_GOV_BASELINE_ORIGIN_FORBIDDEN)
        assert parse_and_validate_topic("test/spBv1.0/factory-a/DDATA/edge-03")[1].has_code(E_TOPIC_SPARKPLUG_ENV_PREFIX)

        res_t09 = runner.process_telemetry_sample(
            build_tightening_sample(point_id="pt-unregistered-real", value=1.0, record_id=f"rec-t09-{run_tag}"),
            force_emit=True,
        )
        assert not res_t09.accepted and res_t09.report.has_code(E_POINT_UNREGISTERED)

        # T02 迟到旧版本拒绝
        pos_objs = json.loads((ROOT_DIR / "data" / "golden" / "positive" / "cdm_16_objects.json").read_text(encoding="utf-8"))
        bop = next(o for o in pos_objs["objects"] if o["kind"] == "BOPRoute")
        assert store.upsert_cdm_object_and_outbox(obj=bop, actor="e2e", action="UPSERT_BOP").passed
        stale_bop = dict(bop)
        stale_bop["revision"] = "rev-001"
        stale_rep = store.upsert_cdm_object_and_outbox(obj=stale_bop, actor="e2e", action="UPSERT_BOP")
        assert not stale_rep.passed and stale_rep.has_code(E_REV_STALE_REVISION)

        # 导出单件质量包与全链防篡改审计核验
        pkg = store.export_single_unit_quality_package("sn-thruster-0009")
        assert pkg["summary"]["parameterCount"] == 3
        audit_ok, audit_errs = verify_audit_chain(store.conn)
        assert audit_ok and audit_errs == []
    finally:
        store.close()
