"""本地 Docker（EMQX 5.8 + Apache IoTDB 1.3.3）T01–T10 闭环实跑报告生成脚本。

在真实容器环境执行完整闭环验证并将机器可核查证据落盘至 output/phase1_e2e_report.json。
"""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import time
import uuid

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from adapters.excel_importer import import_work_orders_from_excel
from adapters.iotdb_writer import IoTDBIngestionWorker, RestIoTDBClient
from adapters.mqtt_bridge import MqttConsumerWorker, OutboxRelay, publish_once_mqttv5
from adapters.simulator import build_tightening_sample
from core.config_loader import load_site_config
from core.errors import (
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
from ledger.store import UnifiedLedgerStore, utc_now_rfc3339
from pipeline.runner import DeterministicPipelineRunner


def _wait_until(pred, timeout: float = 8.0) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.2)
    return False


def main() -> int:
    site_cfg, _, cfg_rep = load_site_config(ROOT_DIR / "data" / "sites" / "test" / "config.json")
    assert cfg_rep.passed
    schema_validator = SchemaRegistryValidator(ROOT_DIR / "profiles" / "schemas")
    rel_registry = json.loads((ROOT_DIR / "profiles" / "canonical_relations.json").read_text(encoding="utf-8"))

    iotdb = RestIoTDBClient(base_url="http://localhost:18080")
    iotdb_alive = iotdb.ping()

    report: dict = {
        "generatedAt": utc_now_rfc3339(),
        "validationType": "local_docker_emqx_iotdb_integration",
        "iotdbReachable": iotdb_alive,
        "overall_passed": False,
        "t01_to_t10": {},
    }
    if not iotdb_alive:
        out_file = ROOT_DIR / "output" / "phase1_e2e_report.json"
        out_file.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print("ERROR: Apache IoTDB http://localhost:18080/ping 不可达")
        return 1

    run_tag = uuid.uuid4().hex[:8]
    with tempfile.TemporaryDirectory() as tmpdir:
        store = UnifiedLedgerStore(Path(tmpdir) / f"e2e_{run_tag}.db")
        try:
            import_work_orders_from_excel(
                ROOT_DIR / "data" / "golden" / "excel" / "work_order_import.xlsx",
                site_config=site_cfg,
                ledger=store,
                schema_validator=schema_validator,
                relation_registry=rel_registry,
            )
            iotdb_worker = IoTDBIngestionWorker(
                ledger=store,
                iotdb_client=iotdb,
                site_config=site_cfg,
                consumer_group=f"cg-iotdb-{run_tag}",
            )
            wo_topic = "test/uns/factory-a/site-x/business/production/WorkOrderReleased/v1"
            param_topic = "test/uns/factory-a/site-x/business/execution/ProcessParameterRecorded/v1"
            metric_topic = "test/uns/factory-a/site-x/area-a/line-1/station-3/role-tightening-03/metric/v1"

            consumer = MqttConsumerWorker(
                ledger=store,
                site_config=site_cfg,
                consumer_group=f"cg-e2e-{run_tag}",
                client_id=f"e2e-consumer-{run_tag}",
                username="test_consumer",
                password="dev",
                on_business_event=lambda t, ce: (
                    iotdb_worker.ingest_parameter_event(t, ce)
                    if ce.get("data", {}).get("eventType") == "ProcessParameterRecorded"
                    else None
                ),
            )
            consumer.start([wo_topic, param_topic, metric_topic], clean_start=True, session_expiry_seconds=600)

            runner = DeterministicPipelineRunner(
                site_config=site_cfg,
                ledger=store,
                schema_validator=schema_validator,
                relation_registry=rel_registry,
            )
            res_ok = runner.process_telemetry_sample(
                build_tightening_sample(point_id="pt-torque-nm", value=32.15, sequence_number=1, record_id=f"rec-1-{run_tag}")
            )
            res_t10 = runner.process_telemetry_sample(
                build_tightening_sample(point_id="pt-torque-nm", value=32.30, sequence_number=2, clock_skew_ms=10000, record_id=f"rec-2-{run_tag}")
            )
            relay = OutboxRelay(ledger=store, site_config=site_cfg)
            relay_res = relay.relay_pending(limit=20)
            _wait_until(lambda: len(consumer.processed_events) >= 3)

            dev_path = res_ok.parameter_record["iotdbPointer"]["devicePath"]
            cnt_before = iotdb.count_points(dev_path, "pt_torque_nm")

            # T01
            dup_row = store.conn.execute(
                "SELECT topic, publisher_id, envelope_json FROM event_outbox WHERE event_type='ProcessParameterRecorded' LIMIT 1"
            ).fetchone()
            dup_ce = json.loads(dup_row["envelope_json"])
            publish_once_mqttv5(
                host="localhost",
                port=1883,
                username=dup_row["publisher_id"],
                password="dev",
                client_id=f"dup-pub-{run_tag}",
                topic=dup_row["topic"],
                payload_bytes=json.dumps(dup_ce, ensure_ascii=False).encode("utf-8"),
            )
            t01_dup_caught = _wait_until(lambda: dup_ce["id"] in consumer.duplicate_events)
            cnt_after = iotdb.count_points(dev_path, "pt_torque_nm")
            report["t01_to_t10"]["T01"] = {
                "passed": bool(t01_dup_caught and cnt_before == cnt_after and cnt_before >= 2),
                "iotdbPointsBefore": cnt_before,
                "iotdbPointsAfter": cnt_after,
            }

            # T02
            pos_objs = json.loads((ROOT_DIR / "data" / "golden" / "positive" / "cdm_16_objects.json").read_text(encoding="utf-8"))
            bop = next(o for o in pos_objs["objects"] if o["kind"] == "BOPRoute")
            store.upsert_cdm_object_and_outbox(obj=bop, actor="e2e", action="UPSERT_BOP")
            stale_bop = dict(bop, revision="rev-001")
            t02_rep = store.upsert_cdm_object_and_outbox(obj=stale_bop, actor="e2e", action="UPSERT_BOP")
            report["t01_to_t10"]["T02"] = {"passed": not t02_rep.passed and t02_rep.has_code(E_REV_STALE_REVISION)}

            # T03
            cp_before = store.get_checkpoint(f"cg-e2e-{run_tag}", param_topic)
            consumer.stop()
            time.sleep(0.4)
            runner.process_telemetry_sample(
                build_tightening_sample(point_id="pt-torque-nm", value=31.90, sequence_number=3, record_id=f"rec-3-{run_tag}")
            )
            relay.relay_pending(limit=20)
            consumer.start([wo_topic, param_topic, metric_topic], clean_start=False, session_expiry_seconds=600)
            t03_ok = _wait_until(
                lambda: (store.get_checkpoint(f"cg-e2e-{run_tag}", param_topic) or {}).get("last_sequence_no", 0)
                > (cp_before["last_sequence_no"] if cp_before else 0)
            )
            consumer.stop()
            report["t01_to_t10"]["T03"] = {"passed": bool(t03_ok)}

            # T04, T05, T06, T08, T09, T10
            report["t01_to_t10"]["T04"] = {
                "passed": parse_and_validate_topic("test/uns/factory-a/site-x/area-a/line-1/+/role-tightening-03/metric/v1")[1].has_code(E_TOPIC_WILDCARD_FORBIDDEN)
            }
            report["t01_to_t10"]["T05"] = {
                "passed": validate_topic_contract(metric_topic, site_config=site_cfg, schema_version="9.0.0")[1].has_code(E_SCHEMA_VERSION_MISMATCH)
            }
            report["t01_to_t10"]["T06"] = {
                "passed": validate_governance("synthetic_demo", "approved", environment="test").has_code(E_GOV_DEMO_APPROVED_FORBIDDEN)
            }

            # T07 real Broker ACL rejection
            t07_res = publish_once_mqttv5(
                host="localhost",
                port=1883,
                username="iotdb_writer",
                password="dev",
                client_id=f"t07-{run_tag}",
                topic=wo_topic,
                payload_bytes=b"{}",
                qos=1,
            )
            report["t01_to_t10"]["T07"] = {
                "passed": not t07_res.accepted,
                "brokerReasonCode": t07_res.reason_code,
            }
            report["t01_to_t10"]["T08"] = {
                "passed": parse_and_validate_topic("test/spBv1.0/factory-a/DDATA/edge-03")[1].has_code(E_TOPIC_SPARKPLUG_ENV_PREFIX)
            }
            res_t09 = runner.process_telemetry_sample(
                build_tightening_sample(point_id="pt-missing-09", value=1.0, record_id=f"rec-9-{run_tag}")
            )
            report["t01_to_t10"]["T09"] = {"passed": not res_t09.accepted and res_t09.report.has_code(E_POINT_UNREGISTERED)}
            report["t01_to_t10"]["T10"] = {
                "passed": res_t10.accepted and res_t10.report.has_code(W_TIME_CLOCK_SKEW),
                "clockSkewMs": res_t10.parameter_record["clockSkewMs"],
            }

            audit_ok, _ = verify_audit_chain(store.conn)
            pkg = store.export_single_unit_quality_package("sn-thruster-0009")
            report["qualityPackageSummary"] = pkg["summary"]
            report["auditChainValid"] = audit_ok
            report["relayCount"] = len(relay_res)
            report["overall_passed"] = audit_ok and all(v["passed"] for v in report["t01_to_t10"].values())
        finally:
            store.close()

    out_file = ROOT_DIR / "output" / "phase1_e2e_report.json"
    out_file.parent.mkdir(parents=True, exist_ok=True)
    out_file.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Local E2E overall_passed={report['overall_passed']}")
    for k, v in report["t01_to_t10"].items():
        print(f"  [{ 'PASS' if v['passed'] else 'FAIL' }] {k}: {v}")
    print(f"Report written to: {out_file}")
    return 0 if report["overall_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
