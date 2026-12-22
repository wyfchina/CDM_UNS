"""4 段确定性固定管道执行器：
Stage 1: 触发读取与上下文拼装（MergeRead）
Stage 2: 去重与窗口缓存（OnChange / Buffer）
Stage 3: 单一核心规则校验（core/）与确定性公差判定（profiles/）
Stage 4: 同事务入账（Fact + Canonical Relations + Outbox + Audit + 异常联动）
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any
import uuid

from core.errors import (
    E_CONFIG_INVALID,
    E_POINT_UNREGISTERED,
    E_TOPIC_UNREGISTERED,
    W_TIME_CLOCK_SKEW,
)
from core.governance import validate_governance, validate_three_timestamps
from core.instance_service import InstanceRelationService
from core.report import ValidationReport
from core.scenario import default_role_id
from core.schema_loader import SchemaRegistryValidator
from core.uns_rules import validate_topic_contract
from ledger.store import UnifiedLedgerStore, utc_now_rfc3339
from pipeline.buffers import OnChangeFilter
from profiles.tolerance import evaluate_parameter


@dataclass
class PipelineResult:
    """单次固定管道执行结果摘要。"""

    accepted: bool
    dedup_skipped: bool = False
    tx_id: str | None = None
    parameter_record: dict[str, Any] | None = None
    ncr_record: dict[str, Any] | None = None
    metric_topic: str | None = None
    metric_frame: dict[str, Any] | None = None
    report: ValidationReport = field(default_factory=ValidationReport)


def _to_epoch_ms(ts_str: str) -> int:
    normalized = ts_str[:-1] + "+00:00" if ts_str.endswith("Z") else ts_str
    return int(datetime.fromisoformat(normalized).astimezone(timezone.utc).timestamp() * 1000)


def _resolve_active_asset(site_config: dict[str, Any], role_id: str, point_id: str) -> tuple[str, str]:
    """按有效期与 PointBinding 从 ManufacturingRole 解析当前物理资产与协议绑定。"""
    active_assets = {
        m["assetId"]: m.get("assetRevision", "rev-001")
        for m in site_config.get("assetRoleMappings", [])
        if m.get("roleId") == role_id and m.get("active") is True
    }
    for pb in site_config.get("pointBindings", []):
        if pb.get("roleId") == role_id and pb.get("pointId") == point_id and pb.get("assetId") in active_assets:
            return pb["assetId"], active_assets[pb["assetId"]]
    # 兜底取第一个激活资产
    if active_assets:
        aid, arev = next(iter(active_assets.items()))
        return aid, arev
    return "asset-unassigned", "rev-001"


class DeterministicPipelineRunner:
    """配置驱动的 4 段固定管道（禁止动态脚本与自由拖拽分支）。"""

    def __init__(
        self,
        *,
        site_config: dict[str, Any],
        ledger: UnifiedLedgerStore,
        schema_validator: SchemaRegistryValidator,
        relation_registry: dict[str, Any],
        scenario: dict[str, Any] | None = None,
    ) -> None:
        self.site_config = site_config
        self.ledger = ledger
        self.schema_validator = schema_validator
        self.relation_registry = relation_registry
        self.scenario = scenario or {}
        self.instance_service = InstanceRelationService(
            ledger=ledger,
            relation_registry=relation_registry,
            scenario=self.scenario,
        )
        self.env = site_config["environment"]
        self.max_clock_skew_ms = int(site_config.get("maxClockSkewMs", 5000))
        self.dedup_filter = OnChangeFilter()
        self.point_catalog = {pt["id"]: pt for pt in site_config.get("dataPoints", [])}

    def _find_topic_by_suffix(self, suffix: str) -> str | None:
        for topic in self.site_config.get("topicContracts", {}):
            if topic.endswith(suffix):
                return topic
        return None

    def process_telemetry_sample(
        self,
        sample: dict[str, Any],
        *,
        publisher_id: str = "edge_app_publisher",
        telemetry_publisher_id: str = "simulator_edge",
        actor: str = "pipeline-runner",
        force_emit: bool = True,
    ) -> PipelineResult:
        """执行 4 段固定管道处理单次设备采样或周期事件。"""
        tx_id = f"tx-{uuid.uuid4().hex[:12]}"
        pipeline_id = (
            self.site_config["pipelines"][0]["id"]
            if self.site_config.get("pipelines")
            else "pipe-default"
        )
        report = ValidationReport()

        role_id = sample.get("roleId") or default_role_id(self.scenario, self.site_config)
        point_id = sample["pointId"]
        value = sample["value"]
        unit = sample.get("unit", "N·m")
        occurred_at = sample["occurredAt"]
        received_at = sample.get("receivedAt") or utc_now_rfc3339()
        recorded_at = utc_now_rfc3339()
        data_origin = sample.get("dataOrigin", self.site_config.get("dataOrigin", "synthetic_demo"))
        authority_status = sample.get("authorityStatus", self.site_config.get("authorityStatus", "candidate_not_approved"))
        schema_version = sample.get("schemaVersion", "0.3.0")

        # Stage 1: MergeRead（关联物理资产、点位绑定与当前工单冻结上下文）
        metric_topic = sample.get("metricTopic") or self._find_topic_by_suffix(f"/{role_id}/metric/v1")
        if metric_topic is None:
            report.add_error(E_TOPIC_UNREGISTERED, f"未在站点配置中找到角色 {role_id!r} 的 metric Topic")
            self.ledger.record_pipeline_activity(
                tx_id=tx_id,
                pipeline_id=pipeline_id,
                stage="Stage1_MergeRead",
                status="FAILED",
                stop_info="METRIC_TOPIC_NOT_FOUND",
            )
            return PipelineResult(accepted=False, tx_id=tx_id, report=report)

        asset_id, asset_rev = _resolve_active_asset(self.site_config, role_id, point_id)
        wo_ctx = self.ledger.query_active_work_order_context(role_id)

        # Stage 2: 去重 / 窗缓存
        deadband = float(self.point_catalog.get(point_id, {}).get("deadband", 0.0))
        if not self.dedup_filter.should_emit(f"{role_id}:{point_id}", value, deadband=deadband, force_emit=force_emit):
            self.ledger.record_pipeline_activity(
                tx_id=tx_id,
                pipeline_id=pipeline_id,
                stage="Stage2_OnChangeFilter",
                status="DEDUP_SKIPPED",
                stop_info=f"within_deadband({deadband})",
            )
            return PipelineResult(accepted=True, dedup_skipped=True, tx_id=tx_id, report=report)

        # Stage 3: 单一核心规则校验（Topic、pointId、T10 时间偏差、T06 治理、Schema）
        _, topic_rep = validate_topic_contract(
            metric_topic,
            site_config=self.site_config,
            schema_version=schema_version,
            publisher_id=telemetry_publisher_id,
            point_ids=[point_id],
            is_publish=True,
        )
        report.merge(topic_rep, prefix="$.metricTopic")

        time_meta, time_rep = validate_three_timestamps(
            occurred_at,
            received_at,
            recorded_at,
            max_clock_skew_ms=self.max_clock_skew_ms,
            path="$.sample",
        )
        report.merge(time_rep)

        gov_rep = validate_governance(
            data_origin,
            authority_status,
            environment=self.env,
            event_type="ProcessParameterRecorded",
            namespace="business",
        )
        report.merge(gov_rep)

        if not report.passed:
            # T09 未登记点位等异常显式进入问题队列，不静默接收
            rule_tag = "T09" if report.has_code(E_POINT_UNREGISTERED) else "STAGE3_REJECTED"
            first_code = report.issues[0].code
            self.ledger.record_issue(
                test_rule_code=rule_tag,
                error_code=first_code,
                topic=metric_topic,
                summary=report.issues[0].message,
                payload=sample,
            )
            self.ledger.record_pipeline_activity(
                tx_id=tx_id,
                pipeline_id=pipeline_id,
                stage="Stage3_CoreValidation",
                status="REJECTED",
                stop_info=f"{first_code}: {report.issues[0].message}",
            )
            return PipelineResult(accepted=False, tx_id=tx_id, report=report)

        # 若触发 T10 时钟超阈值告警，记录到问题队列并保留原始时间戳
        if report.has_code(W_TIME_CLOCK_SKEW):
            self.ledger.record_issue(
                test_rule_code="T10",
                error_code=W_TIME_CLOCK_SKEW,
                topic=metric_topic,
                summary=f"pointId={point_id} 时钟偏差 {time_meta['clockSkewMs']} ms 超阈值",
                payload={"sample": sample, "timeMeta": time_meta},
            )

        # 确定性公差判定（Profiles 层）
        matched_spec = None
        if wo_ctx:
            for spec in wo_ctx.get("frozenToleranceSpecs", []):
                if spec.get("pointId") == point_id:
                    matched_spec = spec
                    break
        if matched_spec is None:
            policies = self.scenario.get("policies", {}) if isinstance(self.scenario, dict) else {}
            allow_fallback = bool(policies.get("allowToleranceFallback", self.env != "prod"))
            production_requires_context = bool(policies.get("productionRejectsMissingContext", True))
            if not allow_fallback and (self.env == "prod" or production_requires_context):
                report.add_error(
                    E_CONFIG_INVALID,
                    "当前场景禁止在缺少有效工单冻结标准时生成正式参数记录",
                    path="$.workOrderContext",
                )
                self.ledger.record_issue(
                    test_rule_code="SCENARIO_CONTEXT_REQUIRED",
                    error_code=E_CONFIG_INVALID,
                    topic=metric_topic,
                    summary="缺少有效工单冻结标准，场景门禁拒绝参数记录",
                    payload={"sample": sample, "scenarioId": self.scenario.get("scenarioId")},
                )
                self.ledger.record_pipeline_activity(
                    tx_id=tx_id,
                    pipeline_id=pipeline_id,
                    stage="Stage3_ScenarioContext",
                    status="REJECTED",
                    stop_info="SCENARIO_CONTEXT_REQUIRED",
                )
                return PipelineResult(accepted=False, tx_id=tx_id, report=report)
            matched_spec = {
                "pointId": point_id,
                "workPointCode": sample.get("workPointCode", "WP-DEFAULT-01"),
                "standardRef": {"kind": "ProcessStandard", "id": "std-default", "revision": "rev-001"},
                "targetValue": float(value),
                "lowerLimit": float(value) - 10.0,
                "upperLimit": float(value) + 10.0,
                "engineeringUnit": unit,
            }

        tolerance_res = evaluate_parameter(float(value), matched_spec)

        # 组装运行 metric 帧并做 Schema 校验
        metric_frame = {
            "dataClass": "metric",
            "schemaVersion": schema_version,
            "pointId": point_id,
            "value": float(value),
            "unit": unit,
            "sequenceNumber": int(sample.get("sequenceNumber", 1)),
            "qualityCode": "Uncertain" if time_meta["timeQualityStatus"] == "CLOCK_SKEW_EXCEEDED" else "Good",
            "roleId": role_id,
            "assetId": asset_id,
            "workPointCode": matched_spec.get("workPointCode", sample.get("workPointCode", "WP-01")),
            "cycleId": sample.get("cycleId", f"CYC-{uuid.uuid4().hex[:8]}"),
            "dataOrigin": data_origin,
            "authorityStatus": authority_status,
            "occurredAt": occurred_at,
            "receivedAt": received_at,
            "timeQualityStatus": time_meta["timeQualityStatus"],
        }
        report.merge(self.schema_validator.validate("runtime/metric.schema.json", metric_frame, path_prefix="$.metricFrame"))

        # Stage 4: 组装 ProcessParameterRecord 与 CloudEvent，同一事务落库 + Outbox
        exec_id = sample.get("executionId") or f"exec-{uuid.uuid4().hex[:8]}"
        exec_rev = sample.get("executionRevision", "rev-001")
        record_id = sample.get("recordId") or f"rec-{uuid.uuid4().hex[:10]}"
        record_rev = sample.get("recordRevision", "rev-001")
        product_sn_id = sample.get("productSnId") or (wo_ctx["productSnId"] if wo_ctx else "sn-unassigned")
        work_order_ref = wo_ctx["workOrderRef"] if wo_ctx else {"kind": "WorkOrder", "id": "wo-unassigned", "revision": "rev-001"}

        iotdb_root = self.site_config.get("iotdbRootPrefix", f"root.cdm_uns.{self.env}.default")
        iotdb_device = f"{iotdb_root}.{role_id.replace('-', '_')}"
        iotdb_measurement = point_id.replace("-", "_")

        param_record = {
            "kind": "ProcessParameterRecord",
            "id": record_id,
            "revision": record_rev,
            "dataOrigin": data_origin,
            "authorityStatus": authority_status,
            "temporalGroup": "historical_current_state",
            "sourceSystem": "EDGE_PIPELINE",
            "sourceRecordId": sample.get("sourceRecordId", record_id),
            "occurredAt": occurred_at,
            "receivedAt": received_at,
            "recordedAt": recorded_at,
            "standardMapping": {
                "sourceStandard": "ISA-95",
                "standardEntity": "JobResponseParameter",
                "mappingType": "profile_subset",
            },
            "workOrderRef": work_order_ref,
            "productSnRef": {"kind": "ProductSN", "id": product_sn_id, "revision": "rev-001"},
            "executionRef": {"kind": "OperationExecution", "id": exec_id, "revision": exec_rev},
            "standardRef": matched_spec["standardRef"],
            "roleRef": {"kind": "ManufacturingRole", "id": role_id, "revision": "rev-001"},
            "physicalAssetRef": {"kind": "PhysicalAsset", "id": asset_id, "revision": asset_rev},
            "pointId": point_id,
            "workPointCode": matched_spec.get("workPointCode", "WP-01"),
            "measuredValue": float(value),
            "engineeringUnit": unit,
            "resultCode": tolerance_res.result_code,
            "timeQualityStatus": time_meta["timeQualityStatus"],
            "clockSkewMs": time_meta["clockSkewMs"] or 0,
            "iotdbPointer": {
                "devicePath": iotdb_device,
                "measurement": iotdb_measurement,
                "timestampMs": _to_epoch_ms(occurred_at),
            },
        }
        if sample.get("materialLotRef"):
            param_record["materialLotRef"] = sample["materialLotRef"]

        report.merge(
            self.schema_validator.validate("objects/ProcessParameterRecord.schema.json", param_record, path_prefix="$.parameterRecord")
        )

        event_topic = self._find_topic_by_suffix("/business/execution/ProcessParameterRecorded/v1")
        if event_topic is None:
            report.add_error(E_TOPIC_UNREGISTERED, "缺少 ProcessParameterRecorded 业务事件 Topic 注册")
            return PipelineResult(accepted=False, tx_id=tx_id, report=report)

        event_id = sample.get("eventId") or f"evt-{uuid.uuid4().hex[:12]}"
        idem_key = f"ProcessParameterRecorded:{record_id}:{record_rev}"
        event_payload = {
            "eventType": "ProcessParameterRecorded",
            "dataOrigin": data_origin,
            "authorityStatus": authority_status,
            "parameterRecord": param_record,
            "occurredAt": occurred_at,
            "receivedAt": received_at,
        }
        report.merge(
            self.schema_validator.validate("events/ProcessParameterRecorded.schema.json", event_payload, path_prefix="$.eventPayload")
        )
        if not report.passed:
            return PipelineResult(accepted=False, tx_id=tx_id, report=report)

        ce = {
            "specversion": "1.0",
            "id": event_id,
            "source": publisher_id,
            "type": "cdm.uns.business.execution.ProcessParameterRecorded",
            "datacontenttype": "application/json",
            "time": occurred_at,
            "subject": f"ProcessParameterRecord/{record_id}/{record_rev}",
            "dataorigin": data_origin,
            "authoritystatus": authority_status,
            "schemaversion": schema_version,
            "idempotencykey": idem_key,
            "environment": self.env,
            "sourcesystem": "EDGE_PIPELINE",
            "sourcerecordid": record_id,
            "data": event_payload,
        }

        edges = [
            self.instance_service.relation(
                relation_family="PARAMETER_CHECKED_BY_STANDARD",
                source={"kind": "ProcessParameterRecord", "id": record_id, "revision": record_rev},
                target=matched_spec["standardRef"],
                action="RECORD_PROCESS_PARAMETER",
                actor=actor,
                source_system="EDGE_PIPELINE",
                source_record_id=record_id,
                occurred_at=occurred_at,
                evidence_refs=[{"kind": "DataPointDefinition", "id": point_id, "revision": "rev-001"}],
            )
        ]
        # 确保前置 OperationExecution 与 ProcessStandard 已登记过关系前不会因重边失败
        existing_exec_rel = self.ledger.conn.execute(
            "SELECT 1 FROM canonical_relations WHERE relation_family='PARAMETER_FOR_EXECUTION' AND source_id=? AND source_revision=?",
            (record_id, record_rev),
        ).fetchone()
        if existing_exec_rel is None:
            edges.append(
                self.instance_service.relation(
                    relation_family="PARAMETER_FOR_EXECUTION",
                    source={"kind": "ProcessParameterRecord", "id": record_id, "revision": record_rev},
                    target={"kind": "OperationExecution", "id": exec_id, "revision": exec_rev},
                    action="RECORD_PROCESS_PARAMETER",
                    actor=actor,
                    source_system="EDGE_PIPELINE",
                    source_record_id=record_id,
                    occurred_at=occurred_at,
                    evidence_refs=[{"kind": "OperationExecution", "id": exec_id, "revision": exec_rev}],
                )
            )

        store_rep = self.instance_service.record_instance(
            obj=param_record,
            actor=actor,
            action="RECORD_PROCESS_PARAMETER",
            relations=edges,
            outbox_event={
                "topic": event_topic,
                "environment": self.env,
                "eventType": "ProcessParameterRecorded",
                "publisherId": publisher_id,
                "envelope": ce,
            },
            site_config=self.site_config,
        )
        report.merge(store_rep, prefix="$.ledger")
        if not store_rep.passed:
            self.ledger.record_pipeline_activity(
                tx_id=tx_id,
                event_id=event_id,
                pipeline_id=pipeline_id,
                stage="Stage4_LedgerOutbox",
                status="FAILED",
                stop_info=store_rep.issues[0].code if store_rep.issues else "LEDGER_ERROR",
            )
            return PipelineResult(accepted=False, tx_id=tx_id, report=report)

        # 若公差判定 FAIL，自动联动生成 Nonconformance 与 NonconformanceCreated Outbox 事件
        ncr_record = None
        if tolerance_res.result_code == "FAIL":
            ncr_topic = self._find_topic_by_suffix("/business/quality/NonconformanceCreated/v1")
            ncr_id = f"ncr-{uuid.uuid4().hex[:10]}"
            ncr_record = {
                "kind": "Nonconformance",
                "id": ncr_id,
                "revision": "rev-001",
                "dataOrigin": data_origin,
                "authorityStatus": authority_status,
                "temporalGroup": "historical_current_state",
                "sourceSystem": "EDGE_PIPELINE",
                "sourceRecordId": ncr_id,
                "occurredAt": occurred_at,
                "receivedAt": received_at,
                "recordedAt": utc_now_rfc3339(),
                "standardMapping": {
                    "sourceStandard": "CDM_UNS",
                    "standardEntity": "Nonconformance",
                    "mappingType": "enterprise_extension",
                },
                "ncrNumber": f"NCR-{ncr_id[-6:].upper()}",
                "productSnRef": {"kind": "ProductSN", "id": product_sn_id, "revision": "rev-001"},
                "triggerRef": {"kind": "ProcessParameterRecord", "id": record_id, "revision": record_rev},
                "severity": "MAJOR",
                "ncrStatus": "CREATED",
                "disposition": "PENDING",
                "defectSummary": f"{point_id} 超差拦截：{tolerance_res.reason}",
            }
            ncr_ce = None
            if ncr_topic:
                ncr_evt_id = f"evt-{uuid.uuid4().hex[:12]}"
                ncr_ce = {
                    "topic": ncr_topic,
                    "environment": self.env,
                    "eventType": "NonconformanceCreated",
                    "publisherId": publisher_id,
                    "envelope": {
                        "specversion": "1.0",
                        "id": ncr_evt_id,
                        "source": publisher_id,
                        "type": "cdm.uns.business.quality.NonconformanceCreated",
                        "datacontenttype": "application/json",
                        "time": occurred_at,
                        "subject": f"Nonconformance/{ncr_id}/rev-001",
                        "dataorigin": data_origin,
                        "authoritystatus": authority_status,
                        "schemaversion": schema_version,
                        "idempotencykey": f"NonconformanceCreated:{ncr_id}:rev-001",
                        "environment": self.env,
                        "data": {
                            "eventType": "NonconformanceCreated",
                            "dataOrigin": data_origin,
                            "authorityStatus": authority_status,
                            "nonconformance": ncr_record,
                            "occurredAt": occurred_at,
                            "receivedAt": received_at,
                        },
                    },
                }
            ncr_edges = [
                self.instance_service.relation(
                    relation_family="NCR_TRIGGERED_BY_PARAMETER",
                    source={"kind": "Nonconformance", "id": ncr_id, "revision": "rev-001"},
                    target={"kind": "ProcessParameterRecord", "id": record_id, "revision": record_rev},
                    action="AUTO_TRIGGER_NCR",
                    actor=actor,
                    source_system="EDGE_PIPELINE",
                    source_record_id=ncr_id,
                    occurred_at=occurred_at,
                    evidence_refs=[{"kind": "ProcessParameterRecord", "id": record_id, "revision": record_rev}],
                )
            ]
            ncr_rep = self.instance_service.record_instance(
                obj=ncr_record,
                actor=actor,
                action="AUTO_TRIGGER_NCR",
                relations=ncr_edges,
                outbox_event=ncr_ce,
                site_config=self.site_config,
            )
            report.merge(ncr_rep, prefix="$.ncr")

        self.ledger.record_pipeline_activity(
            tx_id=tx_id,
            event_id=event_id,
            pipeline_id=pipeline_id,
            stage="Stage4_Completed",
            status="SUCCESS",
            stop_info=f"result={tolerance_res.result_code}, timeQuality={time_meta['timeQualityStatus']}",
        )
        return PipelineResult(
            accepted=True,
            tx_id=tx_id,
            parameter_record=param_record,
            ncr_record=ncr_record,
            metric_topic=metric_topic,
            metric_frame=metric_frame,
            report=report,
        )
