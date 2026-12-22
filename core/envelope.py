"""CloudEvents 1.0 事件信封与治理元数据校验。"""

from __future__ import annotations

from typing import Any

from core.errors import E_ENV_INVALID_CLOUDEVENT, E_SCHEMA_VERSION_INVALID
from core.governance import validate_governance, validate_rfc3339
from core.report import ValidationReport
from core.uns_rules import parse_and_validate_topic, validate_topic_contract

_REQUIRED_CE_FIELDS = ("specversion", "id", "source", "type", "time", "subject", "data")
_REQUIRED_EXT_FIELDS = (
    "dataorigin",
    "authoritystatus",
    "schemaversion",
    "idempotencykey",
    "environment",
)


def validate_cloudevent_envelope(
    envelope: Any,
    *,
    topic: str | None = None,
    publisher_id: str | None = None,
    site_config: dict[str, Any] | None = None,
) -> ValidationReport:
    """校验 CloudEvents 1.0 必填字段、治理扩展与对应 UNS Topic 契约。"""
    report = ValidationReport()
    if not isinstance(envelope, dict):
        report.add_error(E_ENV_INVALID_CLOUDEVENT, "CloudEvent 必须为 JSON 对象", path="$")
        return report

    for field in _REQUIRED_CE_FIELDS:
        if field not in envelope or envelope[field] in (None, ""):
            report.add_error(
                E_ENV_INVALID_CLOUDEVENT,
                f"缺少 CloudEvents 1.0 必填字段 {field}",
                path=f"$.{field}",
            )

    if envelope.get("specversion") != "1.0":
        report.add_error(
            E_ENV_INVALID_CLOUDEVENT,
            f"CloudEvents specversion 必须为 '1.0'，当前为 {envelope.get('specversion')!r}",
            path="$.specversion",
        )

    if "time" in envelope and envelope["time"]:
        _, time_report = validate_rfc3339(envelope["time"], "time", path="$")
        report.merge(time_report)

    for ext in _REQUIRED_EXT_FIELDS:
        if ext not in envelope or envelope[ext] in (None, ""):
            report.add_error(
                E_ENV_INVALID_CLOUDEVENT,
                f"缺少治理扩展属性 {ext}",
                path=f"$.{ext}",
            )

    if "data" in envelope and not isinstance(envelope["data"], dict):
        report.add_error(
            E_ENV_INVALID_CLOUDEVENT,
            "CloudEvent data 载荷必须为 JSON 对象",
            path="$.data",
        )

    env_val = envelope.get("environment")
    event_type = None
    ce_type = envelope.get("type")
    if isinstance(ce_type, str) and ce_type:
        event_type = ce_type.split(".")[-1]

    namespace: str | None = None
    if topic:
        parsed, topic_report = validate_topic_contract(
            topic,
            site_config=site_config,
            schema_version=envelope.get("schemaversion")
            if isinstance(envelope.get("schemaversion"), str)
            else None,
            publisher_id=publisher_id or (envelope.get("source") if isinstance(envelope.get("source"), str) else None),
            is_publish=True,
        )
        report.merge(topic_report)
        if parsed is not None:
            namespace = parsed.namespace
            if parsed.event_type:
                event_type = parsed.event_type
            if parsed.environment and env_val and parsed.environment != env_val:
                report.add_error(
                    E_ENV_INVALID_CLOUDEVENT,
                    f"信封 environment={env_val!r} 与 Topic 环境段 {parsed.environment!r} 不一致",
                    path="$.environment",
                )

    gov_report = validate_governance(
        envelope.get("dataorigin"),
        envelope.get("authoritystatus"),
        environment=env_val if isinstance(env_val, str) else None,
        event_type=event_type,
        namespace=namespace,
        path="$",
    )
    report.merge(gov_report)

    # 校验内部载荷如果也携带了 dataOrigin/authorityStatus，不能与信封互相矛盾
    data_payload = envelope.get("data")
    if isinstance(data_payload, dict):
        inner_origin = data_payload.get("dataOrigin")
        inner_auth = data_payload.get("authorityStatus")
        if inner_origin and envelope.get("dataorigin") and inner_origin != envelope["dataorigin"]:
            report.add_error(
                E_ENV_INVALID_CLOUDEVENT,
                f"载荷 dataOrigin={inner_origin!r} 与信封 dataorigin={envelope['dataorigin']!r} 不一致",
                path="$.data.dataOrigin",
            )
        if inner_auth and envelope.get("authoritystatus") and inner_auth != envelope["authoritystatus"]:
            report.add_error(
                E_ENV_INVALID_CLOUDEVENT,
                f"载荷 authorityStatus={inner_auth!r} 与信封 authoritystatus={envelope['authoritystatus']!r} 不一致",
                path="$.data.authorityStatus",
            )

    if isinstance(envelope.get("schemaversion"), str):
        parsed_topic = parse_and_validate_topic(topic)[0] if topic else None
        if parsed_topic is None and not envelope["schemaversion"].strip():
            report.add_error(E_SCHEMA_VERSION_INVALID, "schemaversion 不能为空", path="$.schemaversion")

    return report
