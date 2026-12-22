"""统一关系账本、防篡改审计、确定性 4 段固定管道与离线 T01–T10 测试。"""

from __future__ import annotations

import json
from pathlib import Path
import sqlite3

import pytest

from adapters.excel_importer import import_work_orders_from_excel
from adapters.iotdb_writer import InMemoryIoTDBClient, IoTDBIngestionWorker
from adapters.simulator import build_asset_swap_metadata_frame, build_tightening_sample
from core.errors import (
    E_POINT_UNREGISTERED,
    E_REV_STALE_REVISION,
    W_TIME_CLOCK_SKEW,
)
from core.schema_loader import SchemaRegistryValidator
from core.uns_rules import validate_topic_contract
from ledger.audit import verify_audit_chain
from ledger.store import UnifiedLedgerStore
from pipeline.buffers import SizedBuffer
from pipeline.runner import DeterministicPipelineRunner

ROOT_DIR = Path(__file__).resolve().parents[1]


def test_t06_sqlite_check_constraint_hard_blocks_direct_insert(ledger: UnifiedLedgerStore) -> None:
    """T06 数据库硬约束：即使绕过 Python 核心规则层，直接向 event_outbox 插 demo/approved 也必须失败。"""
    with pytest.raises(sqlite3.IntegrityError):
        with ledger.conn:
            ledger.conn.execute(
                """
                INSERT INTO event_outbox (
                    outbox_id, event_id, idempotency_key, environment, namespace,
                    topic, event_type, schema_version, publisher_id, data_origin,
                    authority_status, envelope_json, status, created_at
                ) VALUES (
                    'obx-illegal-1', 'evt-illegal-1', 'key-1', 'test', 'business',
                    'test/uns/factory-a/site-x/business/production/WorkOrderReleased/v1',
                    'WorkOrderReleased', '0.3.0', 'mes_publisher',
                    'synthetic_demo', 'approved', '{}', 'PENDING', '2026-12-16T01:00:00Z'
                )
                """
            )

    with pytest.raises(sqlite3.IntegrityError):
        with ledger.conn:
            ledger.conn.execute(
                """
                INSERT INTO event_outbox (
                    outbox_id, event_id, idempotency_key, environment, namespace,
                    topic, event_type, schema_version, publisher_id, data_origin,
                    authority_status, envelope_json, status, created_at
                ) VALUES (
                    'obx-illegal-2', 'evt-illegal-2', 'key-2', 'test', 'engineering',
                    'test/engineering/cdm-uns-pilot/baseline-gate/EngineeringBaselineApproved/v1',
                    'EngineeringBaselineApproved', '0.3.0', 'plm_governance_service',
                    'simulation', 'candidate_not_approved', '{}', 'PENDING', '2026-12-16T01:00:00Z'
                )
                """
            )


def test_t02_stale_revision_rejected_and_audit_chain_tamper_evident(
    ledger: UnifiedLedgerStore,
    test_site_config: dict,
    schema_validator: SchemaRegistryValidator,
    relation_registry: dict,
) -> None:
    """T02 迟到旧修订拒收 + 链式 SHA-256 防篡改审计核验。"""
    pos_objs = json.loads((ROOT_DIR / "data" / "golden" / "positive" / "cdm_16_objects.json").read_text(encoding="utf-8"))
    bop = next(o for o in pos_objs["objects"] if o["kind"] == "BOPRoute")
    assert bop["revision"] == "rev-002"

    # 先写入较新修订 rev-002
    rep_new = ledger.upsert_cdm_object_and_outbox(
        obj=bop,
        actor="plm-sync",
        action="UPSERT_BOP",
    )
    assert rep_new.passed

    # 迟到旧修订 rev-001 试图覆写 -> T02 阻断并进 issue_queue
    stale_bop = dict(bop)
    stale_bop["revision"] = "rev-001"
    rep_stale = ledger.upsert_cdm_object_and_outbox(
        obj=stale_bop,
        actor="plm-sync",
        action="UPSERT_BOP",
    )
    assert not rep_stale.passed
    assert rep_stale.has_code(E_REV_STALE_REVISION)

    cur = ledger.conn.execute(
        "SELECT latest_revision FROM current_object_revisions WHERE kind='BOPRoute' AND id=?",
        (bop["id"],),
    ).fetchone()
    assert cur["latest_revision"] == "rev-002"

    issues = ledger.conn.execute("SELECT test_rule_code, error_code FROM issue_queue").fetchall()
    assert any(r["test_rule_code"] == "T02" and r["error_code"] == E_REV_STALE_REVISION for r in issues)

    # 正常情况审计链核验通过
    chain_ok, errs = verify_audit_chain(ledger.conn)
    assert chain_ok and errs == []

    # 模拟篡改审计快照，核验必捕获异常
    with ledger.conn:
        ledger.conn.execute("UPDATE audit_log SET after_state_json='{\"tampered\":true}' WHERE audit_seq=1")
    chain_ok_after, errs_after = verify_audit_chain(ledger.conn)
    assert not chain_ok_after and len(errs_after) >= 1


def test_end_to_end_offline_pipeline_excel_to_quality_package(
    ledger: UnifiedLedgerStore,
    test_site_config: dict,
    schema_validator: SchemaRegistryValidator,
    relation_registry: dict,
) -> None:
    """打通受控 Excel 导入工单 -> MergeRead -> 去重 -> 公差超差联动 NCR -> IoTDB 幂等 -> 单件质量包。"""
    # 1. 受控 Excel 导入工单（带冻结公差）
    xlsx_path = ROOT_DIR / "data" / "golden" / "excel" / "work_order_import.xlsx"
    orders, xl_rep = import_work_orders_from_excel(
        xlsx_path,
        site_config=test_site_config,
        ledger=ledger,
        schema_validator=schema_validator,
        relation_registry=relation_registry,
    )
    assert xl_rep.passed and len(orders) == 1
    pending = ledger.fetch_pending_outbox()
    assert len(pending) == 1 and pending[0]["event_type"] == "WorkOrderReleased"

    runner = DeterministicPipelineRunner(
        site_config=test_site_config,
        ledger=ledger,
        schema_validator=schema_validator,
        relation_registry=relation_registry,
    )
    iotdb = InMemoryIoTDBClient()
    worker = IoTDBIngestionWorker(ledger=ledger, iotdb_client=iotdb, site_config=test_site_config)

    # 2. 合格拧紧测量（PASS）+ 死区重复去重（Stage 2）
    s_pass = build_tightening_sample(point_id="pt-torque-nm", value=32.10, sequence_number=1, record_id="rec-pass-01")
    res_pass = runner.process_telemetry_sample(s_pass, force_emit=False)
    assert res_pass.accepted and not res_pass.dedup_skipped
    assert res_pass.parameter_record["resultCode"] == "PASS"
    assert res_pass.parameter_record["workOrderRef"]["id"] == "wo-202612-001"

    # 在 deadband=0.02 内变化 0.01 -> 被去重跳过
    s_dup = build_tightening_sample(point_id="pt-torque-nm", value=32.11, sequence_number=2, record_id="rec-dup-02")
    res_dup = runner.process_telemetry_sample(s_dup, force_emit=False)
    assert res_dup.accepted and res_dup.dedup_skipped

    # 3. 氦检漏超差（FAIL: 8.5e-9 > 5.0e-9）-> 自动生成 Nonconformance 与 NonconformanceCreated Outbox
    s_fail = build_tightening_sample(
        point_id="pt-helium-leak-rate",
        value=8.5e-9,
        unit="Pa·m3/s",
        sequence_number=3,
        record_id="rec-fail-03",
    )
    res_fail = runner.process_telemetry_sample(s_fail, force_emit=True)
    assert res_fail.accepted
    assert res_fail.parameter_record["resultCode"] == "FAIL"
    assert res_fail.ncr_record is not None
    assert res_fail.ncr_record["ncrStatus"] == "CREATED"

    # 4. T09 未登记点位拦截入 issue_queue
    s_t09 = build_tightening_sample(point_id="pt-unknown-09", value=1.0, sequence_number=4, record_id="rec-t09")
    res_t09 = runner.process_telemetry_sample(s_t09, force_emit=True)
    assert not res_t09.accepted and res_t09.report.has_code(E_POINT_UNREGISTERED)

    # 5. T10 时钟超阈值保留两端时间戳并记录告警
    s_t10 = build_tightening_sample(
        point_id="pt-torque-nm",
        value=32.25,
        sequence_number=5,
        clock_skew_ms=15000,
        record_id="rec-t10",
    )
    res_t10 = runner.process_telemetry_sample(s_t10, force_emit=True)
    assert res_t10.accepted
    assert res_t10.report.has_code(W_TIME_CLOCK_SKEW)
    assert res_t10.parameter_record["timeQualityStatus"] == "CLOCK_SKEW_EXCEEDED"
    assert res_t10.parameter_record["clockSkewMs"] >= 15000

    # 6. T01 IoTDB 幂等写入与重复事件防重 + T03 Checkpoint 推进
    first_write = worker.ingest_metric_frame(res_pass.metric_topic, res_pass.metric_frame, event_id="evt-rt-001")
    dup_write = worker.ingest_metric_frame(res_pass.metric_topic, res_pass.metric_frame, event_id="evt-rt-001")
    assert first_write is True and dup_write is False
    device = "root.cdm_uns.test.factory_a.site_x.role_tightening_03"
    assert iotdb.count_points(device, "pt_torque_nm") == 1
    cp = ledger.get_checkpoint("iotdb-writer", res_pass.metric_topic)
    assert cp is not None and cp["last_event_id"] == "evt-rt-001"

    # 7. DEC-04 换机验证：路径绑定 ManufacturingRole 不变，发布 retained metadata/v1
    meta_frame = build_asset_swap_metadata_frame(new_asset_id="asset-nutrunner-08")
    meta_topic = "test/uns/factory-a/site-x/area-a/line-1/station-3/role-tightening-03/metadata/v1"
    assert schema_validator.validate("runtime/metadata.schema.json", meta_frame).passed
    _, meta_top_rep = validate_topic_contract(
        meta_topic, site_config=test_site_config, schema_version="0.3.0", publisher_id="ot_edge_gateway"
    )
    assert meta_top_rep.passed

    # 8. 导出单件实装质量数据包 + SizedBuffer 基本功能
    pkg = ledger.export_single_unit_quality_package("sn-thruster-0009")
    assert pkg["summary"]["parameterCount"] == 3  # PASS + FAIL + T10 PASS
    assert pkg["summary"]["passCount"] == 2
    assert pkg["summary"]["failCount"] == 1
    assert pkg["summary"]["ncrCount"] == 1
    assert len(pkg["packageSha256"]) == 64

    buf = SizedBuffer(max_count=2)
    assert buf.push("a") == []
    assert buf.push("b") == ["a", "b"]
    chain_ok, _ = verify_audit_chain(ledger.conn)
    assert chain_ok
