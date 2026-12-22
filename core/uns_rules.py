"""UNS Topic v0.3 命名空间、Sparkplug 边界与发布契约门禁（T04/T05/T07/T08/T09）。"""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any

from core.errors import (
    E_GOV_PUBLISHER_UNAUTHORIZED,
    E_POINT_ROLE_MISMATCH,
    E_POINT_UNREGISTERED,
    E_SCHEMA_VERSION_INVALID,
    E_SCHEMA_VERSION_MISMATCH,
    E_TOPIC_EMPTY,
    E_TOPIC_EMPTY_SEGMENT,
    E_TOPIC_INVALID_CASE,
    E_TOPIC_INVALID_DATACLASS,
    E_TOPIC_INVALID_ENV,
    E_TOPIC_INVALID_STRUCTURE,
    E_TOPIC_INVALID_VERSION_SEG,
    E_TOPIC_RESERVED_DOLLAR,
    E_TOPIC_SEGMENT_TOO_LONG,
    E_TOPIC_SPARKPLUG_ENV_PREFIX,
    E_TOPIC_SPARKPLUG_INVALID,
    E_TOPIC_SPARKPLUG_VERSION_SUFFIX,
    E_TOPIC_UNREGISTERED,
    E_TOPIC_WHITESPACE,
    E_TOPIC_WILDCARD_FORBIDDEN,
)
from core.report import ValidationReport

ALLOWED_ENVIRONMENTS = frozenset({"demo", "test", "prod", "vc", "sim"})
ALLOWED_DATA_CLASSES = frozenset(
    {"metadata", "state", "metric", "alarm", "event", "setpoint", "parameter", "health"}
)
ALLOWED_SPARKPLUG_MESSAGE_TYPES = frozenset(
    {"NBIRTH", "NDEATH", "DBIRTH", "DDEATH", "NDATA", "DDATA", "NCMD", "DCMD", "STATE"}
)

_KEBAB_LOWER_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_PASCAL_CASE_RE = re.compile(r"^[A-Z][A-Za-z0-9]*$")
_MAJOR_VER_RE = re.compile(r"^v([1-9]\d*)$")
_SEMVER_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:-[A-Za-z0-9.-]+)?$")
_SPARKPLUG_SEG_RE = re.compile(r"^[A-Za-z0-9._-]+$")


@dataclass(frozen=True)
class ParsedTopic:
    """解析后的 UNS / Sparkplug Topic 结构化表示。"""

    raw: str
    namespace: str  # "engineering" | "business" | "telemetry" | "sparkplug"
    environment: str | None
    segments: tuple[str, ...]
    enterprise: str | None = None
    site: str | None = None
    domain: str | None = None
    event_type: str | None = None
    area: str | None = None
    work_center: str | None = None
    work_unit: str | None = None
    asset: str | None = None
    data_class: str | None = None
    major_version: int | None = None
    sparkplug_group_id: str | None = None
    sparkplug_message_type: str | None = None
    sparkplug_edge_node_id: str | None = None
    sparkplug_device_id: str | None = None


def _check_common_topic_chars(topic: str, *, is_publish: bool, report: ValidationReport) -> list[str]:
    """检查基础 MQTT 字符、空段、空格、长度与通配符规则（T04）。"""
    if not isinstance(topic, str) or topic == "":
        report.add_error(E_TOPIC_EMPTY, "Topic 不能为空字符串", path="$.topic")
        return []

    if any(ch.isspace() for ch in topic):
        report.add_error(E_TOPIC_WHITESPACE, f"Topic 禁止包含空格或空白符：{topic!r}", path="$.topic")

    if topic.startswith("$"):
        report.add_error(E_TOPIC_RESERVED_DOLLAR, f"Topic 禁止以 '$' 开头：{topic!r}", path="$.topic")

    segments = topic.split("/")
    for idx, seg in enumerate(segments):
        if seg == "":
            report.add_error(
                E_TOPIC_EMPTY_SEGMENT,
                f"Topic 第 {idx + 1} 段为空（禁止首尾 '/' 或连续 '//'）：{topic!r}",
                path="$.topic",
            )
            continue
        if len(seg) > 64:
            report.add_error(
                E_TOPIC_SEGMENT_TOO_LONG,
                f"Topic 第 {idx + 1} 段超过 64 字符上限：{seg!r}",
                path="$.topic",
            )
        if "$" in seg:
            report.add_error(
                E_TOPIC_RESERVED_DOLLAR,
                f"Topic 段禁止包含 '$'：{seg!r}",
                path="$.topic",
            )
        if is_publish and ("+" in seg or "#" in seg):
            report.add_error(
                E_TOPIC_WILDCARD_FORBIDDEN,
                f"发布端 Topic 禁止包含通配符 '+' 或 '#'：{topic!r}",
                path="$.topic",
            )

    return segments


def parse_and_validate_topic(
    topic: str,
    *,
    is_publish: bool = True,
) -> tuple[ParsedTopic | None, ValidationReport]:
    """解析并校验 UNS Topic v0.3 与 Eclipse Sparkplug 3.0 原生路径边界（T04/T08）。"""
    report = ValidationReport()
    segments = _check_common_topic_chars(topic, is_publish=is_publish, report=report)
    if not segments or not report.passed:
        # 仍然在无空格/非空情况下检查是否为错加前缀的 Sparkplug，以便给出精确 T08 错误码
        if not segments:
            return None, report

    # T08 优先级最高：只要包含 spBv1.0，必须位于第 0 段且禁止结尾 /v{major}
    if "spBv1.0" in segments:
        if segments[0] != "spBv1.0":
            report.add_error(
                E_TOPIC_SPARKPLUG_ENV_PREFIX,
                f"Sparkplug 原生路径禁止前置环境段或父路径（spBv1.0 必须为首段）：{topic!r}",
                path="$.topic",
            )
        if len(segments) >= 2 and _MAJOR_VER_RE.match(segments[-1]):
            report.add_error(
                E_TOPIC_SPARKPLUG_VERSION_SUFFIX,
                f"Sparkplug 原生路径禁止追加版本后缀 {segments[-1]!r}：{topic!r}",
                path="$.topic",
            )
        if len(segments) not in (4, 5):
            report.add_error(
                E_TOPIC_SPARKPLUG_INVALID,
                "Sparkplug 原生路径必须为 spBv1.0/{group_id}/{message_type}/{edge_node_id}[/{device_id}]",
                path="$.topic",
            )
        else:
            msg_type = segments[2]
            if msg_type not in ALLOWED_SPARKPLUG_MESSAGE_TYPES:
                report.add_error(
                    E_TOPIC_SPARKPLUG_INVALID,
                    f"非法 Sparkplug message_type {msg_type!r}",
                    path="$.topic",
                )
            for idx, seg in enumerate(segments[1:], start=1):
                if seg and not _SPARKPLUG_SEG_RE.match(seg):
                    report.add_error(
                        E_TOPIC_SPARKPLUG_INVALID,
                        f"Sparkplug 第 {idx + 1} 段包含非法字符：{seg!r}",
                        path="$.topic",
                    )
        if not report.passed:
            return None, report
        return (
            ParsedTopic(
                raw=topic,
                namespace="sparkplug",
                environment=None,
                segments=tuple(segments),
                sparkplug_group_id=segments[1],
                sparkplug_message_type=segments[2],
                sparkplug_edge_node_id=segments[3],
                sparkplug_device_id=segments[4] if len(segments) == 5 else None,
            ),
            report,
        )

    if not report.passed:
        return None, report

    env = segments[0]
    if env not in ALLOWED_ENVIRONMENTS:
        report.add_error(
            E_TOPIC_INVALID_ENV,
            f"首段环境标识 {env!r} 不在允许枚举 {sorted(ALLOWED_ENVIRONMENTS)} 中",
            path="$.topic",
        )
        return None, report

    if len(segments) < 2:
        report.add_error(E_TOPIC_INVALID_STRUCTURE, f"Topic 段数不足：{topic!r}", path="$.topic")
        return None, report

    # 1. 工程事件：{env}/engineering/{project}/{contractBoundary}/{eventType}/v{major}
    if segments[1] == "engineering":
        if len(segments) != 6:
            report.add_error(
                E_TOPIC_INVALID_STRUCTURE,
                "工程事件 Topic 必须为 6 段：{env}/engineering/{project}/{contractBoundary}/{eventType}/v{major}",
                path="$.topic",
            )
            return None, report
        project, contract_boundary, event_type, ver_seg = segments[2], segments[3], segments[4], segments[5]
        for label, seg in (("project", project), ("contractBoundary", contract_boundary)):
            if not _KEBAB_LOWER_RE.match(seg):
                report.add_error(
                    E_TOPIC_INVALID_CASE,
                    f"工程 Topic {label} 必须为小写 kebab-case：{seg!r}",
                    path="$.topic",
                )
        if not _PASCAL_CASE_RE.match(event_type):
            report.add_error(
                E_TOPIC_INVALID_CASE,
                f"工程 eventType 必须为 PascalCase：{event_type!r}",
                path="$.topic",
            )
        ver_match = _MAJOR_VER_RE.match(ver_seg)
        if not ver_match:
            report.add_error(
                E_TOPIC_INVALID_VERSION_SEG,
                f"Topic 末段必须为 v{{major}}（如 v1）：{ver_seg!r}",
                path="$.topic",
            )
        if not report.passed:
            return None, report
        return (
            ParsedTopic(
                raw=topic,
                namespace="engineering",
                environment=env,
                segments=tuple(segments),
                domain=contract_boundary,
                event_type=event_type,
                major_version=int(ver_match.group(1)),  # type: ignore[union-attr]
            ),
            report,
        )

    # 2 & 3. UNS 业务事件 / 运行数据：{env}/uns/{enterprise}/{site}/...
    if segments[1] != "uns":
        report.add_error(
            E_TOPIC_INVALID_STRUCTURE,
            f"第 2 段必须为 'engineering' 或 'uns'（或原生 'spBv1.0' 首段）：{topic!r}",
            path="$.topic",
        )
        return None, report

    if len(segments) < 5:
        report.add_error(E_TOPIC_INVALID_STRUCTURE, f"UNS Topic 段数不足：{topic!r}", path="$.topic")
        return None, report

    enterprise, site = segments[2], segments[3]
    for label, seg in (("enterprise", enterprise), ("site", site)):
        if not _KEBAB_LOWER_RE.match(seg):
            report.add_error(
                E_TOPIC_INVALID_CASE,
                f"UNS {label} 必须为小写 kebab-case：{seg!r}",
                path="$.topic",
            )

    # 2. 业务事件：{env}/uns/{enterprise}/{site}/business/{domain}/{eventType}/v{major}
    if segments[4] == "business":
        if len(segments) != 8:
            report.add_error(
                E_TOPIC_INVALID_STRUCTURE,
                "业务事件 Topic 必须为 8 段：{env}/uns/{enterprise}/{site}/business/{domain}/{eventType}/v{major}",
                path="$.topic",
            )
            return None, report
        domain, event_type, ver_seg = segments[5], segments[6], segments[7]
        if not _KEBAB_LOWER_RE.match(domain):
            report.add_error(
                E_TOPIC_INVALID_CASE,
                f"业务 domain 必须为小写 kebab-case：{domain!r}",
                path="$.topic",
            )
        if not _PASCAL_CASE_RE.match(event_type):
            report.add_error(
                E_TOPIC_INVALID_CASE,
                f"业务 eventType 必须为 PascalCase：{event_type!r}",
                path="$.topic",
            )
        ver_match = _MAJOR_VER_RE.match(ver_seg)
        if not ver_match:
            report.add_error(
                E_TOPIC_INVALID_VERSION_SEG,
                f"Topic 末段必须为 v{{major}}：{ver_seg!r}",
                path="$.topic",
            )
        if not report.passed:
            return None, report
        return (
            ParsedTopic(
                raw=topic,
                namespace="business",
                environment=env,
                segments=tuple(segments),
                enterprise=enterprise,
                site=site,
                domain=domain,
                event_type=event_type,
                major_version=int(ver_match.group(1)),  # type: ignore[union-attr]
            ),
            report,
        )

    # 3. 运行数据：{env}/uns/{enterprise}/{site}/{area}/{workCenter}/{workUnit}/{asset}/{dataClass}/v{major}
    if len(segments) != 10:
        report.add_error(
            E_TOPIC_INVALID_STRUCTURE,
            "运行数据 Topic 必须为 10 段：{env}/uns/{enterprise}/{site}/{area}/{workCenter}/{workUnit}/{asset}/{dataClass}/v{major}",
            path="$.topic",
        )
        return None, report

    area, work_center, work_unit, asset, data_class, ver_seg = segments[4:10]
    for label, seg in (
        ("area", area),
        ("workCenter", work_center),
        ("workUnit", work_unit),
        ("asset", asset),
    ):
        if not _KEBAB_LOWER_RE.match(seg):
            report.add_error(
                E_TOPIC_INVALID_CASE,
                f"运行层级 {label} 必须为小写 kebab-case：{seg!r}",
                path="$.topic",
            )

    if data_class not in ALLOWED_DATA_CLASSES:
        report.add_error(
            E_TOPIC_INVALID_DATACLASS,
            f"dataClass {data_class!r} 不在受控 8 类枚举 {sorted(ALLOWED_DATA_CLASSES)} 中",
            path="$.topic",
        )

    ver_match = _MAJOR_VER_RE.match(ver_seg)
    if not ver_match:
        report.add_error(
            E_TOPIC_INVALID_VERSION_SEG,
            f"Topic 末段必须为 v{{major}}：{ver_seg!r}",
            path="$.topic",
        )

    if not report.passed:
        return None, report

    return (
        ParsedTopic(
            raw=topic,
            namespace="telemetry",
            environment=env,
            segments=tuple(segments),
            enterprise=enterprise,
            site=site,
            area=area,
            work_center=work_center,
            work_unit=work_unit,
            asset=asset,
            data_class=data_class,
            major_version=int(ver_match.group(1)),  # type: ignore[union-attr]
        ),
        report,
    )


def validate_topic_contract(
    topic: str,
    *,
    site_config: dict[str, Any] | None = None,
    schema_version: str | None = None,
    publisher_id: str | None = None,
    point_ids: list[str] | None = None,
    is_publish: bool = True,
) -> tuple[ParsedTopic | None, ValidationReport]:
    """结合现场配置注册表执行 Topic 契约门禁（T04/T05/T07/T08/T09）。"""
    parsed, report = parse_and_validate_topic(topic, is_publish=is_publish)
    if parsed is None or site_config is None:
        return parsed, report

    # Sparkplug 原生路径按约定不匹配项目 topicContracts 的 {env} 模板
    if parsed.namespace == "sparkplug":
        return parsed, report

    contracts = site_config.get("topicContracts", {})
    contract = contracts.get(topic)
    if contract is None:
        report.add_error(
            E_TOPIC_UNREGISTERED,
            f"Topic 未在当前站点配置 topicContracts 中登记：{topic!r}",
            path="$.topic",
        )
        return parsed, report

    # T05: schemaVersion 与 Topic v{major} 映射校验
    if schema_version is not None:
        sem_match = _SEMVER_RE.match(schema_version) if isinstance(schema_version, str) else None
        if not sem_match:
            report.add_error(
                E_SCHEMA_VERSION_INVALID,
                f"schemaVersion 必须为合法 SemVer（如 0.3.0）：{schema_version!r}",
                path="$.schemaVersion",
            )
        else:
            allowed_versions = contract.get("allowedSchemaVersions", [])
            expected_major = contract.get("majorVersion", parsed.major_version)
            if allowed_versions and schema_version not in allowed_versions:
                report.add_error(
                    E_SCHEMA_VERSION_MISMATCH,
                    f"schemaVersion={schema_version!r} 与 Topic {topic!r} 允许版本 {allowed_versions} 不匹配（T05 阻断）",
                    path="$.schemaVersion",
                    context={"topic": topic, "expected": allowed_versions, "actual": schema_version},
                )
            elif expected_major is not None and parsed.major_version != expected_major:
                report.add_error(
                    E_SCHEMA_VERSION_MISMATCH,
                    f"Topic 主版本 v{parsed.major_version} 与契约定义 v{expected_major} 不匹配",
                    path="$.topic",
                )

    # T07: 发布者白名单 / 禁发名单校验
    if publisher_id is not None:
        publishers = set(contract.get("publishers", []))
        forbidden = set(contract.get("forbiddenPublishers", []))
        if publisher_id in forbidden or (publishers and publisher_id not in publishers):
            report.add_error(
                E_GOV_PUBLISHER_UNAUTHORIZED,
                f"发布者 {publisher_id!r} 未在 Topic {topic!r} 授权发布名单内（T07 阻断）",
                path="$.publisherId",
                context={"publisherId": publisher_id, "allowedPublishers": sorted(publishers)},
            )

    # T09: 运行帧 pointId 注册表校验
    if point_ids:
        point_catalog = {pt["id"]: pt for pt in site_config.get("dataPoints", [])}
        role_id = parsed.asset
        for idx, pid in enumerate(point_ids):
            if pid not in point_catalog:
                report.add_error(
                    E_POINT_UNREGISTERED,
                    f"pointId={pid!r} 未在站点点位目录 dataPoints 中登记（T09 拦截）",
                    path=f"$.pointIds[{idx}]",
                    context={"pointId": pid, "topic": topic},
                )
                continue
            pt_def = point_catalog[pid]
            bound_roles = set(pt_def.get("allowedRoles", []))
            if role_id and bound_roles and role_id not in bound_roles:
                report.add_error(
                    E_POINT_ROLE_MISMATCH,
                    f"pointId={pid!r} 未绑定到制造角色 {role_id!r}",
                    path=f"$.pointIds[{idx}]",
                    context={"pointId": pid, "roleId": role_id, "allowedRoles": sorted(bound_roles)},
                )

    return parsed, report
