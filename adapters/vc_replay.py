"""虚拟调试导出包（vc / sim）只读回放适配器。

职责边界：
- 仅在适配器层读取外部仿真导出的 runtimeFrames（metric / state / parameter），逐帧经核心校验后送入
  DeterministicPipelineRunner 4 段固定管道；
- 严禁把外部仿真自带的简化 cloudEvents 直接写入权威账本（由 4 段管道统一生成完整规范对象与 NCR）；
- 严禁静默修改站点配置（若报送 assetId 与当前激活主用资产不一致，显式记录 assetMismatch 供核对）；
- 不依赖 control_plane/，也不硬编码任何外部仓库本地路径。
"""

from __future__ import annotations

import json
from pathlib import Path
import socket
from typing import Any, Callable
import uuid

from adapters.mqtt_bridge import publish_once_mqttv5
from core.errors import E_CONFIG_INVALID, E_SCHEMA_VALIDATION_FAILED
from core.governance import validate_governance, validate_three_timestamps
from core.report import ValidationReport
from core.schema_loader import SchemaRegistryValidator
from core.uns_rules import validate_topic_contract
from pipeline.runner import DeterministicPipelineRunner

ALLOWED_REPLAY_ENVIRONMENTS = frozenset({"vc", "sim"})


def load_vc_export_bundle(bundle_path: Path) -> dict[str, Any]:
    """从 JSON 文件加载虚拟调试导出包。"""
    return json.loads(bundle_path.read_text(encoding="utf-8"))


def _find_topic_by_suffix(site_config: dict[str, Any], suffix: str) -> str | None:
    for topic in site_config.get("topicContracts", {}):
        if topic.endswith(suffix):
            return topic
    return None


def _validate_runtime_frame(
    frame: Any,
    *,
    idx: int,
    site_config: dict[str, Any],
    schema_validator: SchemaRegistryValidator,
) -> tuple[str | None, ValidationReport]:
    """对单条运行帧执行 Schema（含 additionalProperties=false）、治理门禁与三类时间戳校验。"""
    report = ValidationReport()
    path = f"$.runtimeFrames[{idx}]"
    if not isinstance(frame, dict):
        report.add_error(E_SCHEMA_VALIDATION_FAILED, "运行帧必须为 JSON 对象", path=path)
        return None, report

    data_class = frame.get("dataClass")
    schema_map = {
        "metric": "runtime/metric.schema.json",
        "state": "runtime/state.schema.json",
        "parameter": "runtime/parameter.schema.json",
    }
    schema_key = schema_map.get(str(data_class))
    if schema_key is None:
        report.add_error(
            E_SCHEMA_VALIDATION_FAILED,
            f"不支持回放的运行帧 dataClass={data_class!r}（仅支持 metric/state/parameter）",
            path=f"{path}.dataClass",
        )
        return None, report

    report.merge(schema_validator.validate(schema_key, frame, path_prefix=path))
    report.merge(
        validate_governance(
            frame.get("dataOrigin"),
            frame.get("authorityStatus"),
            environment=site_config.get("environment"),
            path=path,
        )
    )
    _, time_rep = validate_three_timestamps(
        frame.get("occurredAt"),
        frame.get("receivedAt"),
        max_clock_skew_ms=int(site_config.get("maxClockSkewMs", 5000)),
        path=path,
    )
    report.merge(time_rep)
    return str(data_class), report


def replay_vc_export_bundle(
    bundle: Any,
    *,
    site_config: dict[str, Any],
    runner: DeterministicPipelineRunner,
    schema_validator: SchemaRegistryValidator,
    condition_engine: Any = None,
    on_live_message: Callable[..., None] | None = None,
    publish_to_emqx: bool = False,
    broker_host: str = "127.0.0.1",
    broker_port: int = 1883,
    telemetry_publisher_id: str = "vc_sim_adapter",
    actor: str = "vc-replay-adapter",
) -> dict[str, Any]:
    """将虚拟调试导出包的 runtimeFrames 逐帧接入 4 段固定管道（严禁跨环境与直写简化事件）。"""
    if not isinstance(bundle, dict):
        return {
            "accepted": False,
            "errorCode": E_CONFIG_INVALID,
            "detail": "导出包必须为 JSON 对象。",
        }

    bundle_env = bundle.get("environment")
    site_env = site_config.get("environment")
    if site_env not in ALLOWED_REPLAY_ENVIRONMENTS or bundle_env != site_env:
        return {
            "accepted": False,
            "errorCode": E_CONFIG_INVALID,
            "detail": (
                f"环境隔离拦截：当前站点环境为 {site_env!r}，导出包环境为 {bundle_env!r}；"
                f"仅允许在匹配的 {sorted(ALLOWED_REPLAY_ENVIRONMENTS)} 隔离环境下回放。"
            ),
        }

    top_gov = validate_governance(
        bundle.get("dataOrigin"),
        bundle.get("authorityStatus"),
        environment=site_env,
        path="$.bundle",
    )
    if not top_gov.passed:
        return {
            "accepted": False,
            "errorCode": top_gov.issues[0].code,
            "detail": top_gov.issues[0].message,
            "report": top_gov.to_dict(),
        }

    scenario_mode = str(bundle.get("scenarioMode") or "VC_REPLAY")
    frames = bundle.get("runtimeFrames") or []
    simplified_events = bundle.get("cloudEvents") or []

    accepted_metrics: list[dict[str, Any]] = []
    accepted_states: list[dict[str, Any]] = []
    accepted_parameters: list[dict[str, Any]] = []
    rejected_frames: list[dict[str, Any]] = []
    asset_mismatches: list[dict[str, Any]] = []
    latest_point_updates: dict[str, dict[str, Any]] = {}
    emqx_candidates: list[tuple[str, dict[str, Any], int, bool]] = []

    for idx, frame in enumerate(frames):
        data_class, check_rep = _validate_runtime_frame(
            frame,
            idx=idx,
            site_config=site_config,
            schema_validator=schema_validator,
        )
        if not check_rep.passed:
            first = check_rep.issues[0]
            runner.ledger.record_issue(
                test_rule_code="VC_REPLAY_GUARD",
                error_code=first.code,
                topic=None,
                summary=f"VC 运行帧[{idx}] 被拒收：{first.message}",
                payload=frame if isinstance(frame, dict) else {"raw": frame},
            )
            rejected_frames.append(
                {
                    "index": idx,
                    "dataClass": data_class,
                    "errorCode": first.code,
                    "message": first.message,
                    "issues": [i.to_dict() for i in check_rep.issues],
                }
            )
            continue

        if data_class == "metric":
            role_id = frame.get("roleId", "role-tightening-03")
            point_id = frame["pointId"]
            metric_topic = _find_topic_by_suffix(site_config, f"/{role_id}/metric/v1")
            sample = {
                "pointId": point_id,
                "value": frame["value"],
                "unit": frame["unit"],
                "roleId": role_id,
                "sequenceNumber": frame.get("sequenceNumber", idx + 1),
                "occurredAt": frame["occurredAt"],
                "receivedAt": frame["receivedAt"],
                "dataOrigin": frame["dataOrigin"],
                "authorityStatus": frame["authorityStatus"],
                "schemaVersion": frame.get("schemaVersion", "0.3.0"),
                "metricTopic": metric_topic,
                "sourceRecordId": f"vc:{scenario_mode}:{point_id}:{frame.get('sequenceNumber', idx + 1)}",
            }
            res = runner.process_telemetry_sample(
                sample,
                publisher_id="edge_app_publisher",
                telemetry_publisher_id=telemetry_publisher_id,
                actor=actor,
                force_emit=True,
            )
            if not res.accepted:
                first_err = res.report.issues[0] if res.report.issues else None
                rejected_frames.append(
                    {
                        "index": idx,
                        "dataClass": "metric",
                        "pointId": point_id,
                        "errorCode": first_err.code if first_err else "E_PIPELINE_REJECTED",
                        "message": first_err.message if first_err else "管道拒收该运行帧",
                        "issues": [i.to_dict() for i in res.report.issues],
                    }
                )
                continue

            rec = res.parameter_record or {}
            resolved_asset = (rec.get("physicalAssetRef") or {}).get("id")
            reported_asset = frame.get("assetId")
            if reported_asset and resolved_asset and reported_asset != resolved_asset:
                asset_mismatches.append(
                    {
                        "index": idx,
                        "pointId": point_id,
                        "reportedAssetId": reported_asset,
                        "resolvedActiveAssetId": resolved_asset,
                        "message": (
                            f"仿真帧标注资产 {reported_asset!r} 与当前生效挂接资产 {resolved_asset!r} 不一致；"
                            "未静默覆盖，请在 DEC-04 主备切换并发布草稿后重放。"
                        ),
                    }
                )

            if rec:
                latest_point_updates[point_id] = {
                    "value": rec.get("measuredValue"),
                    "unit": rec.get("engineeringUnit"),
                    "evaluationResult": rec.get("resultCode"),
                    "dataOrigin": rec.get("dataOrigin"),
                    "authorityStatus": rec.get("authorityStatus"),
                    "occurredAt": rec.get("occurredAt"),
                    "receivedAt": rec.get("receivedAt"),
                    "recordedAt": rec.get("recordedAt"),
                }
                if condition_engine is not None:
                    condition_engine.ingest_point_value(
                        point_id,
                        rec.get("measuredValue"),
                        occurred_at=rec.get("occurredAt"),
                        received_at=rec.get("receivedAt"),
                        source_meta={
                            "dataOrigin": rec.get("dataOrigin"),
                            "authorityStatus": rec.get("authorityStatus"),
                        },
                    )
                if on_live_message is not None:
                    if res.metric_topic and res.metric_frame:
                        on_live_message(
                            topic=res.metric_topic,
                            namespace="telemetry",
                            data_class="metric",
                            publisher_id=telemetry_publisher_id,
                            data_origin=str(rec.get("dataOrigin")),
                            authority_status=str(rec.get("authorityStatus")),
                            payload=res.metric_frame,
                        )
                    biz_topic = _find_topic_by_suffix(site_config, "/business/execution/ProcessParameterRecorded/v1") or (
                        f"{site_env}/uns/{site_config['enterprise']}/{site_config['site']}/business/execution/ProcessParameterRecorded/v1"
                    )
                    on_live_message(
                        topic=biz_topic,
                        namespace="business",
                        data_class="ProcessParameterRecorded",
                        publisher_id="edge_app_publisher",
                        data_origin=str(rec.get("dataOrigin")),
                        authority_status=str(rec.get("authorityStatus")),
                        payload=rec,
                    )
                    if res.ncr_record:
                        ncr_topic = _find_topic_by_suffix(site_config, "/business/quality/NonconformanceCreated/v1") or biz_topic
                        on_live_message(
                            topic=ncr_topic,
                            namespace="business",
                            data_class="NonconformanceCreated",
                            publisher_id="edge_app_publisher",
                            data_origin=str(res.ncr_record.get("dataOrigin")),
                            authority_status=str(res.ncr_record.get("authorityStatus")),
                            payload=res.ncr_record,
                        )

            if res.metric_topic and res.metric_frame:
                contract = site_config.get("topicContracts", {}).get(res.metric_topic, {})
                emqx_candidates.append(
                    (
                        res.metric_topic,
                        res.metric_frame,
                        int(contract.get("qos", 1)),
                        bool(contract.get("retained", False)),
                    )
                )

            accepted_metrics.append(
                {
                    "index": idx,
                    "txId": res.tx_id,
                    "pointId": point_id,
                    "measuredValue": rec.get("measuredValue"),
                    "resultCode": rec.get("resultCode"),
                    "resolvedAssetId": resolved_asset,
                    "ncrId": res.ncr_record.get("id") if res.ncr_record else None,
                }
            )

        elif data_class == "state":
            role_id = frame.get("roleId", "role-tightening-03")
            state_topic = _find_topic_by_suffix(site_config, f"/{role_id}/state/v1")
            if state_topic is None:
                rejected_frames.append(
                    {
                        "index": idx,
                        "dataClass": "state",
                        "errorCode": "E_TOPIC_UNREGISTERED",
                        "message": f"未在站点配置中找到角色 {role_id!r} 的 state Topic",
                    }
                )
                continue
            _, topic_rep = validate_topic_contract(
                state_topic,
                site_config=site_config,
                schema_version=frame.get("schemaVersion", "0.3.0"),
                publisher_id=telemetry_publisher_id,
                is_publish=True,
            )
            if not topic_rep.passed:
                first_err = topic_rep.issues[0]
                rejected_frames.append(
                    {
                        "index": idx,
                        "dataClass": "state",
                        "errorCode": first_err.code,
                        "message": first_err.message,
                    }
                )
                continue
            if on_live_message is not None:
                on_live_message(
                    topic=state_topic,
                    namespace="telemetry",
                    data_class="state",
                    publisher_id=telemetry_publisher_id,
                    data_origin=str(frame["dataOrigin"]),
                    authority_status=str(frame["authorityStatus"]),
                    payload=frame,
                )
            contract = site_config.get("topicContracts", {}).get(state_topic, {})
            emqx_candidates.append(
                (state_topic, frame, int(contract.get("qos", 1)), bool(contract.get("retained", True)))
            )
            accepted_states.append(
                {
                    "index": idx,
                    "roleId": role_id,
                    "assetId": frame.get("assetId"),
                    "packmlState": frame.get("packmlState"),
                }
            )

        else:
            accepted_parameters.append({"index": idx, "dataClass": "parameter"})

    emqx_result: dict[str, Any] = {
        "requested": publish_to_emqx,
        "brokerReachable": None,
        "published": 0,
        "failed": 0,
        "details": [],
    }
    if publish_to_emqx and emqx_candidates:
        try:
            with socket.create_connection((broker_host, broker_port), timeout=0.8):
                broker_ok = True
        except OSError:
            broker_ok = False
        emqx_result["brokerReachable"] = broker_ok
        if broker_ok:
            for topic, payload, qos, retained in emqx_candidates:
                out = publish_once_mqttv5(
                    host=broker_host,
                    port=broker_port,
                    username=telemetry_publisher_id,
                    password="cdm_uns_dev",
                    client_id=f"vc-replay-{uuid.uuid4().hex[:6]}",
                    topic=topic,
                    payload_bytes=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                    qos=qos,
                    retain=retained,
                )
                if out.accepted:
                    emqx_result["published"] += 1
                else:
                    emqx_result["failed"] += 1
                emqx_result["details"].append(
                    {"topic": topic, "accepted": out.accepted, "reasonCode": out.reason_code}
                )

    return {
        "accepted": len(rejected_frames) == 0,
        "environment": site_env,
        "scenarioMode": scenario_mode,
        "totalFrames": len(frames),
        "acceptedMetricCount": len(accepted_metrics),
        "acceptedStateCount": len(accepted_states),
        "acceptedParameterCount": len(accepted_parameters),
        "rejectedCount": len(rejected_frames),
        "acceptedMetrics": accepted_metrics,
        "acceptedStates": accepted_states,
        "rejectedFrames": rejected_frames,
        "assetMismatches": asset_mismatches,
        "latestPointUpdates": latest_point_updates,
        "ignoredSimplifiedCloudEventsCount": len(simplified_events),
        "ignoredSimplifiedCloudEventsReason": "仿真侧简化 cloudEvents 不直接写入权威账本，业务事件与 NCR 均由 4 段管道按工单冻结公差统一生成。",
        "emqxPublish": emqx_result,
    }
