"""来源隔离、权威状态门禁（T06）与三类时间戳/偏差校验（T10）。"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
import re
from typing import Any

from core.errors import (
    E_GOV_BASELINE_ORIGIN_FORBIDDEN,
    E_GOV_DEMO_APPROVED_FORBIDDEN,
    E_GOV_INVALID_AUTHORITY,
    E_GOV_INVALID_ORIGIN,
    E_GOV_NON_PROD_FIELD_VERIFIED_FORBIDDEN,
    E_GOV_PROD_ENV_ORIGIN_MISMATCH,
    E_TIME_INVALID_FORMAT,
    E_TIME_MISSING,
    E_TIME_MISSING_TZ,
    W_TIME_CLOCK_SKEW,
)
from core.report import ValidationReport


class DataOrigin(str, Enum):
    """数据来源受控枚举。"""

    PRODUCTION = "production"
    SYNTHETIC_DEMO = "synthetic_demo"
    SIMULATION = "simulation"


class AuthorityStatus(str, Enum):
    """数据权威确权状态枚举。"""

    APPROVED = "approved"
    FIELD_VERIFIED = "field_verified"
    CANDIDATE_NOT_APPROVED = "candidate_not_approved"


_NON_PRODUCTION_ORIGINS = frozenset(
    {DataOrigin.SYNTHETIC_DEMO.value, DataOrigin.SIMULATION.value}
)
_TZ_SUFFIX_RE = re.compile(r"(Z|[+-]\d{2}:\d{2})$")

# 外部工具来源枚举 -> (DataOrigin, AuthorityStatus)，与 sc-cdm-core origin_mapping 保持同一口径。
# 所有映射必须显式登记；未知系统或枚举一律抛出 ValueError，严禁静默回退为 production / approved。
_EXTERNAL_DATA_ORIGIN_MAP: dict[str, dict[str, tuple[str, str]]] = {
    "vsmtool": {
        "system_export": ("production", "candidate_not_approved"),
        "stopwatch": ("production", "field_verified"),
        "estimate": ("simulation", "candidate_not_approved"),
    },
}


def map_external_data_origin(
    system: str,
    raw_value: str,
    *,
    connector_approved: bool = False,
) -> tuple[str, str]:
    """将外部工具来源枚举映射为标准 `(dataOrigin, authorityStatus)`。

    - `VSMTool/system_export` 默认 `("production", "candidate_not_approved")`；
      仅当显式 `connector_approved is True` 时返回 `("production", "approved")`；
    - `VSMTool/stopwatch` -> `("production", "field_verified")`；
    - `VSMTool/estimate` -> `("simulation", "candidate_not_approved")`；
    - 未知系统、未知枚举、非字符串或空值一律抛出 `ValueError`。
    """
    if not isinstance(system, str) or not isinstance(raw_value, str):
        raise ValueError("system 与 raw_value 必须为字符串")
    normalized_system = system.strip().lower().replace("-", "").replace("_", "")
    normalized_value = raw_value.strip().lower()
    if not normalized_system or not normalized_value:
        raise ValueError("system 与 raw_value 不能为空")
    mappings = _EXTERNAL_DATA_ORIGIN_MAP.get(normalized_system)
    if mappings is None:
        supported = "、".join(sorted(_EXTERNAL_DATA_ORIGIN_MAP))
        raise ValueError(f"未登记的外部系统：{system!r}；当前支持：{supported}")
    mapped = mappings.get(normalized_value)
    if mapped is None:
        supported = "、".join(sorted(mappings))
        raise ValueError(
            f"未知来源枚举：{system!r}/{raw_value!r}；已登记值：{supported}；禁止静默默认 production"
        )
    if (
        normalized_system == "vsmtool"
        and normalized_value == "system_export"
        and connector_approved is True
    ):
        return ("production", "approved")
    return mapped


def validate_governance(
    data_origin: Any,
    authority_status: Any,
    *,
    environment: str | None = None,
    event_type: str | None = None,
    namespace: str | None = None,
    path: str = "$",
) -> ValidationReport:
    """校验数据来源与权威状态门禁（含 T06 强制阻断）。"""
    report = ValidationReport()
    origin_valid = isinstance(data_origin, str) and data_origin in {e.value for e in DataOrigin}
    auth_valid = isinstance(authority_status, str) and authority_status in {e.value for e in AuthorityStatus}

    if not origin_valid:
        report.add_error(
            E_GOV_INVALID_ORIGIN,
            f"dataOrigin 必须为 {[e.value for e in DataOrigin]} 之一，当前为 {data_origin!r}",
            path=f"{path}.dataOrigin",
        )
    if not auth_valid:
        report.add_error(
            E_GOV_INVALID_AUTHORITY,
            f"authorityStatus 必须为 {[e.value for e in AuthorityStatus]} 之一，当前为 {authority_status!r}",
            path=f"{path}.authorityStatus",
        )
    if not origin_valid or not auth_valid:
        return report

    # T06 核心门禁 1：演示或仿真数据严禁冒充 approved
    if data_origin in _NON_PRODUCTION_ORIGINS and authority_status == AuthorityStatus.APPROVED.value:
        report.add_error(
            E_GOV_DEMO_APPROVED_FORBIDDEN,
            f"来源为 {data_origin} 的载荷严禁标记 authorityStatus='approved'（T06 阻断）",
            path=f"{path}.authorityStatus",
            context={"dataOrigin": data_origin, "authorityStatus": authority_status},
        )

    # T06 核心门禁 1b（BUG-CDM-003）：未经过现场物理核实的仿真或演示数据严禁标记 field_verified
    if data_origin in _NON_PRODUCTION_ORIGINS and authority_status == AuthorityStatus.FIELD_VERIFIED.value:
        report.add_error(
            E_GOV_NON_PROD_FIELD_VERIFIED_FORBIDDEN,
            f"来源为 {data_origin} 的仿真或演示载荷未经现场物理核实，严禁标记 authorityStatus='field_verified'（T06 阻断）",
            path=f"{path}.authorityStatus",
            context={"dataOrigin": data_origin, "authorityStatus": authority_status},
        )

    # T06 核心门禁 2：工程基线批准事件（EngineeringBaselineApproved）或 engineering 批准流严禁非 production 来源
    if (
        event_type == "EngineeringBaselineApproved" or namespace == "engineering"
    ) and data_origin in _NON_PRODUCTION_ORIGINS:
        report.add_error(
            E_GOV_BASELINE_ORIGIN_FORBIDDEN,
            f"工程治理/基线批准事件严禁接收 {data_origin} 来源载荷（T06 阻断）",
            path=f"{path}.dataOrigin",
            context={"dataOrigin": data_origin, "eventType": event_type, "namespace": namespace},
        )

    # 环境硬隔离：prod 环境严禁流入 synthetic_demo / simulation
    if environment == "prod" and data_origin != DataOrigin.PRODUCTION.value:
        report.add_error(
            E_GOV_PROD_ENV_ORIGIN_MISMATCH,
            f"prod 环境严禁流入来源为 {data_origin} 的数据",
            path=f"{path}.environment",
            context={"environment": environment, "dataOrigin": data_origin},
        )

    return report


def validate_rfc3339(
    ts_value: Any,
    field_name: str,
    *,
    path: str = "$",
    required: bool = True,
) -> tuple[datetime | None, ValidationReport]:
    """校验 RFC 3339 带时区偏移时间戳，返回 UTC datetime 与校验报告。"""
    report = ValidationReport()
    field_path = f"{path}.{field_name}"

    if ts_value is None or ts_value == "":
        if required:
            report.add_error(E_TIME_MISSING, f"缺少必填时间戳字段 {field_name}", path=field_path)
        return None, report

    if not isinstance(ts_value, str):
        report.add_error(E_TIME_INVALID_FORMAT, f"{field_name} 必须为 RFC 3339 字符串", path=field_path)
        return None, report

    raw = ts_value.strip()
    if "T" not in raw and "t" not in raw:
        report.add_error(E_TIME_INVALID_FORMAT, f"{field_name} 缺少日期时间分隔符 'T'：{raw!r}", path=field_path)
        return None, report

    if not _TZ_SUFFIX_RE.search(raw):
        report.add_error(
            E_TIME_MISSING_TZ,
            f"{field_name} 必须包含显式时区偏移（Z 或 +HH:MM/-HH:MM）：{raw!r}",
            path=field_path,
        )
        return None, report

    iso_candidate = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
    try:
        parsed = datetime.fromisoformat(iso_candidate)
    except ValueError as exc:
        report.add_error(
            E_TIME_INVALID_FORMAT,
            f"{field_name} 不是合法 RFC 3339 时间戳：{raw!r} ({exc})",
            path=field_path,
        )
        return None, report

    if parsed.tzinfo is None:
        report.add_error(E_TIME_MISSING_TZ, f"{field_name} 缺少时区信息", path=field_path)
        return None, report

    return parsed.astimezone(timezone.utc), report


def validate_three_timestamps(
    occurred_at: Any,
    received_at: Any,
    recorded_at: Any = None,
    *,
    max_clock_skew_ms: int = 5000,
    path: str = "$",
    require_recorded_at: bool = False,
) -> tuple[dict[str, Any], ValidationReport]:
    """校验三类时间戳（occurredAt / receivedAt / recordedAt）与 T10 时钟偏差。

    当 abs(receivedAt - occurredAt) > max_clock_skew_ms 时：
    - 严禁覆盖原始时间戳；
    - 返回 timeQualityStatus = 'CLOCK_SKEW_EXCEEDED' 与毫秒偏差；
    - 在报告中登记 W_TIME_CLOCK_SKEW 非阻断告警，供下游异常队列留痕。
    """
    report = ValidationReport()
    occ_dt, r1 = validate_rfc3339(occurred_at, "occurredAt", path=path, required=True)
    rec_dt, r2 = validate_rfc3339(received_at, "receivedAt", path=path, required=True)
    rep_dt, r3 = validate_rfc3339(recorded_at, "recordedAt", path=path, required=require_recorded_at)
    report.merge(r1)
    report.merge(r2)
    report.merge(r3)

    meta: dict[str, Any] = {
        "occurredAt": occurred_at,
        "receivedAt": received_at,
        "recordedAt": recorded_at,
        "clockSkewMs": None,
        "timeQualityStatus": "INVALID" if not report.passed else "OK",
    }

    if occ_dt is not None and rec_dt is not None:
        skew_ms = int(round(abs((rec_dt - occ_dt).total_seconds()) * 1000.0))
        meta["clockSkewMs"] = skew_ms
        if skew_ms > max_clock_skew_ms:
            meta["timeQualityStatus"] = "CLOCK_SKEW_EXCEEDED"
            report.add_warning(
                W_TIME_CLOCK_SKEW,
                f"occurredAt 与 receivedAt 时钟偏差 {skew_ms} ms 超过阈值 {max_clock_skew_ms} ms（保留两端原始时间）",
                path=path,
                context={
                    "occurredAt": occurred_at,
                    "receivedAt": received_at,
                    "clockSkewMs": skew_ms,
                    "maxClockSkewMs": max_clock_skew_ms,
                },
            )
        elif rep_dt is not None:
            meta["timeQualityStatus"] = "OK"

    return meta, report
