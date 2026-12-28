"""FDL 实绩窗口聚合只读模块（节拍 / 换型 / 良率 / MTBF / MTTR）。

设计红线：
1. 只读汇总：本模块不改写任何原始事实记录；
2. 确定性输出：同一输入窗口与样本集合输出字节级稳定 JSON 与 SHA-256 指纹；
3. 来源硬隔离：正式校准模式仅纳入 ``dataOrigin == "production"`` 且
   ``authorityStatus in ("approved", "field_verified")`` 的记录，其余记录过滤并计数；
4. 零第三方统计依赖：均值、总体标准差、分位数全部以纯 Python 数学计算实现。

新增错误码暂以常量定义在模块顶部，待 W3-04 统一迁入 ``core/errors.py`` 与
``control_plane/static/i18n.js``。
"""

from __future__ import annotations

import hashlib
import json
import math
from datetime import datetime, timezone
from typing import Any

from core.batch_rules import PACKML_17_STATES, is_abnormal_packml_state
from core.report import ValidationReport

# 暂存错误码（待 W3-04 迁入 core/errors.py 与 i18n.js）。
E_FDL_INVALID_WINDOW = "E_FDL_INVALID_WINDOW"
E_FDL_INVALID_FILTER = "E_FDL_INVALID_FILTER"

FDL_CALIBRATION_FEED_VERSION = "fdl-calibration/v1"

_PRODUCTION_ORIGINS = frozenset({"production"})
_PRODUCTION_AUTHORITIES = frozenset({"approved", "field_verified"})
_UNKNOWN_UNIT_MODE = "UNKNOWN"
_UNKNOWN_REASON_CODE = "UNSPECIFIED"


class FDLCalibrationError(ValueError):
    """参数校验失败时抛出的带错误码异常（兼容 ValueError 语义）。"""

    def __init__(self, report: ValidationReport, message: str | None = None) -> None:
        self.report = report
        first = report.issues[0] if report.issues else None
        self.code = first.code if first is not None else E_FDL_INVALID_WINDOW
        self.error_code = self.code
        detail = message or (first.message if first is not None else "FDL 校准参数校验失败")
        super().__init__(f"{self.code}: {detail}")


def _format_path(base: str, *segments: str | int) -> str:
    path = base or "$"
    for segment in segments:
        if isinstance(segment, int):
            path += f"[{segment}]"
        else:
            path += f".{segment}"
    return path


def _parse_rfc3339_with_tz(value: Any) -> datetime | None:
    """解析带时区的 RFC3339 时间戳，兼容 Python 3.10 末尾 Z/z。"""
    if not isinstance(value, str) or not value.strip():
        return None
    candidate = value.strip()
    if candidate.endswith(("Z", "z")):
        candidate = candidate[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed


def _is_non_empty_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _is_finite_number(value: Any) -> bool:
    """仅接受有限 int/float，显式拒绝 bool、NaN 与 ±Infinity。"""
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _extract_role_id(record: dict[str, Any]) -> str | None:
    direct = record.get("roleId")
    if _is_non_empty_str(direct):
        return str(direct).strip()
    ref = record.get("roleRef")
    if isinstance(ref, dict) and _is_non_empty_str(ref.get("id")):
        return str(ref["id"]).strip()
    return None


def _extract_operation_def_id(record: dict[str, Any]) -> str | None:
    for key in ("operationDefId", "operationDefinitionId"):
        direct = record.get(key)
        if _is_non_empty_str(direct):
            return str(direct).strip()
    ref = record.get("operationDefRef")
    if isinstance(ref, dict) and _is_non_empty_str(ref.get("id")):
        return str(ref["id"]).strip()
    return None


def _extract_unit_mode(record: dict[str, Any]) -> str | None:
    value = record.get("unitMode")
    if _is_non_empty_str(value):
        return str(value).strip()
    return None


def _is_production_record(record: dict[str, Any]) -> bool:
    return (
        record.get("dataOrigin") in _PRODUCTION_ORIGINS
        and record.get("authorityStatus") in _PRODUCTION_AUTHORITIES
    )


def validate_calibration_window_params(
    window_start: Any,
    window_end: Any,
    role_id: Any = None,
    operation_def_id: Any = None,
    *,
    path: str = "$",
) -> ValidationReport:
    """校验 FDL 校准窗口起止时间与可选过滤参数。

    - ``window_start`` / ``window_end`` 必须为带时区 RFC3339 时间戳且 ``window_end > window_start``；
    - 可选 ``role_id`` / ``operation_def_id`` 若提供（非 None），必须为去空白后非空的字符串。
    """
    report = ValidationReport()
    start_dt = _parse_rfc3339_with_tz(window_start)
    end_dt = _parse_rfc3339_with_tz(window_end)
    if start_dt is None:
        report.add_error(
            E_FDL_INVALID_WINDOW,
            "window_start 必须为带时区的合法 RFC3339 时间戳",
            path=_format_path(path, "windowStart"),
            context={"value": window_start},
        )
    if end_dt is None:
        report.add_error(
            E_FDL_INVALID_WINDOW,
            "window_end 必须为带时区的合法 RFC3339 时间戳",
            path=_format_path(path, "windowEnd"),
            context={"value": window_end},
        )
    if start_dt is not None and end_dt is not None and end_dt <= start_dt:
        report.add_error(
            E_FDL_INVALID_WINDOW,
            "window_end 必须严格晚于 window_start",
            path=_format_path(path, "windowEnd"),
            context={"windowStart": window_start, "windowEnd": window_end},
        )

    if role_id is not None and not _is_non_empty_str(role_id):
        report.add_error(
            E_FDL_INVALID_FILTER,
            "role_id 必须为去空白后非空的字符串",
            path=_format_path(path, "roleId"),
            context={"value": role_id},
        )
    if operation_def_id is not None and not _is_non_empty_str(operation_def_id):
        report.add_error(
            E_FDL_INVALID_FILTER,
            "operation_def_id 必须为去空白后非空的字符串",
            path=_format_path(path, "operationDefId"),
            context={"value": operation_def_id},
        )
    return report


def _filter_records(
    records: Any,
    *,
    allow_non_production: bool,
    reference_only: bool = False,
) -> tuple[list[dict[str, Any]], int]:
    """按来源与确权红线过滤记录，返回（纳入记录列表, 排除计数）。"""
    if not isinstance(records, list):
        return [], 0
    included: list[dict[str, Any]] = []
    excluded = 0
    for record in records:
        if not isinstance(record, dict):
            excluded += 1
            continue
        if allow_non_production:
            included.append(record)
            continue
        # 工序定义仅用于 phaseType 参考映射：若完全未携带来源/确权元数据则按只读参考放行；
        # 一旦携带任一来源或确权字段，则严格执行正式校准隔离红线。
        if reference_only and "dataOrigin" not in record and "authorityStatus" not in record:
            included.append(record)
            continue
        if _is_production_record(record):
            included.append(record)
        else:
            excluded += 1
    return included, excluded


def _matches_filters(
    role_value: str | None,
    operation_value: str | None,
    *,
    role_id: str | None,
    operation_def_id: str | None,
) -> bool:
    if role_id is not None and role_value != role_id.strip():
        return False
    if operation_def_id is not None and operation_value != operation_def_id.strip():
        return False
    return True


def _percentile(sorted_values: list[float], percentile: float) -> float:
    """线性插值分位数（与常见 R-7 / inclusive 口径一致）。"""
    if len(sorted_values) == 1:
        return float(sorted_values[0])
    rank = (len(sorted_values) - 1) * (percentile / 100.0)
    lower = math.floor(rank)
    upper = math.ceil(rank)
    if lower == upper:
        return float(sorted_values[lower])
    fraction = rank - lower
    low_value = sorted_values[lower]
    high_value = sorted_values[upper]
    return float(low_value + (high_value - low_value) * fraction)


def _cycle_time_stats(samples: list[float]) -> dict[str, Any]:
    if not samples:
        return {
            "sampleCount": 0,
            "min": None,
            "p50": None,
            "p90": None,
            "mean": None,
            "stdDev": None,
        }
    ordered = sorted(float(value) for value in samples)
    count = len(ordered)
    mean_value = sum(ordered) / count
    variance = sum((value - mean_value) ** 2 for value in ordered) / count
    return {
        "sampleCount": count,
        "min": ordered[0],
        "p50": _percentile(ordered, 50.0),
        "p90": _percentile(ordered, 90.0),
        "mean": mean_value,
        "stdDev": math.sqrt(variance),
    }


def _changeover_stats(samples: list[float]) -> dict[str, Any]:
    if not samples:
        return {"sampleCount": 0, "mean": None, "p50": None, "p90": None}
    ordered = sorted(float(value) for value in samples)
    count = len(ordered)
    return {
        "sampleCount": count,
        "mean": sum(ordered) / count,
        "p50": _percentile(ordered, 50.0),
        "p90": _percentile(ordered, 90.0),
    }


def _yield_metrics(pass_count: int, fail_count: int) -> dict[str, Any]:
    evaluated = pass_count + fail_count
    return {
        "passCount": pass_count,
        "failCount": fail_count,
        "evaluatedCount": evaluated,
        "firstPassYield": (pass_count / evaluated) if evaluated > 0 else None,
    }


def _new_bucket() -> dict[str, Any]:
    return {"cycleSamples": [], "changeoverSamples": [], "passCount": 0, "failCount": 0}


def _record_yield(bucket: dict[str, Any], result_code: Any) -> None:
    if result_code == "PASS":
        bucket["passCount"] += 1
    elif result_code == "FAIL":
        bucket["failCount"] += 1


def _build_phase_type_lookup(
    operation_definitions: list[dict[str, Any]],
) -> tuple[dict[tuple[str | None, str], str], dict[str, str | None]]:
    """构建 ``(operationDefId, phaseCode) -> phaseType`` 与无冲突的 ``phaseCode -> phaseType`` 查找表。"""
    by_op_phase: dict[tuple[str | None, str], str] = {}
    by_code: dict[str, str | None] = {}
    for definition in operation_definitions:
        op_id = definition.get("id") or definition.get("operationDefId")
        op_id = str(op_id).strip() if _is_non_empty_str(op_id) else None
        phases = definition.get("phases")
        if not isinstance(phases, list):
            continue
        for phase in phases:
            if not isinstance(phase, dict):
                continue
            phase_code = phase.get("phaseCode")
            phase_type = phase.get("phaseType")
            if not _is_non_empty_str(phase_code) or not _is_non_empty_str(phase_type):
                continue
            code = str(phase_code).strip()
            ptype = str(phase_type).strip()
            by_op_phase[(op_id, code)] = ptype
            existing = by_code.get(code)
            if code not in by_code:
                by_code[code] = ptype
            elif existing != ptype:
                by_code[code] = None
    return by_op_phase, by_code


def aggregate_fdl_calibration_window(
    *,
    window_start: str,
    window_end: str,
    executions: list[dict[str, Any]],
    state_frames: list[dict[str, Any]] | None = None,
    parameter_records: list[dict[str, Any]] | None = None,
    operation_definitions: list[dict[str, Any]] | None = None,
    role_id: str | None = None,
    operation_def_id: str | None = None,
    allow_non_production: bool = False,
) -> dict[str, Any]:
    """按时间窗聚合 FDL 校准只读指标并输出确定性结构。

    返回结构：
    - ``calibrationFeedVersion`` / ``windowStart`` / ``windowEnd`` / ``isProductionCalibration``；
    - ``dataQualitySummary``：``excludedNonProductionCount``、``invalidSampleCount``；
    - ``buckets``：按 ``(roleId, operationDefId, phaseCode, unitMode)`` 分组，
      每组包含 ``cycleTimeSec``、``changeoverTimeSec``、``yieldMetrics``；
    - ``reliabilityByAsset``：按 ``assetId`` 聚合的可靠性指标；
    - ``feedSha256``：除自身外内容的稳定规范化 JSON SHA-256。
    """
    report = validate_calibration_window_params(
        window_start,
        window_end,
        role_id=role_id,
        operation_def_id=operation_def_id,
    )
    if not report.passed:
        raise FDLCalibrationError(report)

    start_dt = _parse_rfc3339_with_tz(window_start)
    end_dt = _parse_rfc3339_with_tz(window_end)
    assert start_dt is not None and end_dt is not None  # 已由参数校验保证
    if start_dt.tzinfo is None:
        start_dt = start_dt.replace(tzinfo=timezone.utc)
    if end_dt.tzinfo is None:
        end_dt = end_dt.replace(tzinfo=timezone.utc)

    included_executions, exec_excluded = _filter_records(
        executions, allow_non_production=allow_non_production
    )
    included_frames, frames_excluded = _filter_records(
        state_frames or [], allow_non_production=allow_non_production
    )
    included_params, params_excluded = _filter_records(
        parameter_records or [], allow_non_production=allow_non_production
    )
    included_defs, defs_excluded = _filter_records(
        operation_definitions or [],
        allow_non_production=allow_non_production,
        reference_only=True,
    )
    excluded_non_production = (
        0
        if allow_non_production
        else exec_excluded + frames_excluded + params_excluded + defs_excluded
    )

    invalid_sample_count = 0
    buckets: dict[tuple[str | None, str | None, str | None, str], dict[str, Any]] = {}

    def _bucket_for(
        role_value: str | None,
        op_value: str | None,
        phase_code: str | None,
        unit_mode: str,
    ) -> dict[str, Any]:
        key = (role_value, op_value, phase_code, unit_mode or _UNKNOWN_UNIT_MODE)
        bucket = buckets.get(key)
        if bucket is None:
            bucket = _new_bucket()
            buckets[key] = bucket
        return bucket

    phase_by_op_phase, phase_by_code = _build_phase_type_lookup(included_defs)

    def _phase_type(op_value: str | None, phase_code: str | None) -> str | None:
        if not phase_code:
            return None
        direct = phase_by_op_phase.get((op_value, phase_code))
        if direct is not None:
            return direct
        fallback = phase_by_code.get(phase_code)
        return fallback if isinstance(fallback, str) else None

    def _in_window(moment: datetime) -> bool:
        return start_dt <= moment <= end_dt

    # 建立执行记录索引，供过程参数实测记录按 executionRef.id 关联工序定义与运行模式。
    execution_index: dict[str, dict[str, Any]] = {}
    for execution in included_executions:
        execution_id = execution.get("id") or execution.get("executionId")
        if _is_non_empty_str(execution_id):
            execution_index.setdefault(str(execution_id).strip(), execution)

    for execution in included_executions:
        ex_role = _extract_role_id(execution)
        ex_op = _extract_operation_def_id(execution)
        if not _matches_filters(
            ex_role,
            ex_op,
            role_id=role_id,
            operation_def_id=operation_def_id,
        ):
            continue
        ex_unit = _extract_unit_mode(execution) or _UNKNOWN_UNIT_MODE
        ex_occurred = _parse_rfc3339_with_tz(execution.get("occurredAt"))
        phase_executions = execution.get("phaseExecutions")
        has_phases = isinstance(phase_executions, list) and len(phase_executions) > 0

        if has_phases:
            for phase in phase_executions:
                if not isinstance(phase, dict):
                    invalid_sample_count += 1
                    continue
                phase_code_raw = phase.get("phaseCode")
                phase_code = (
                    str(phase_code_raw).strip() if _is_non_empty_str(phase_code_raw) else None
                )
                phase_unit = _extract_unit_mode(phase) or ex_unit
                bucket = _bucket_for(ex_role, ex_op, phase_code, phase_unit)

                started_raw = phase.get("startedAt")
                completed_raw = phase.get("completedAt")
                started = _parse_rfc3339_with_tz(started_raw) if started_raw is not None else None
                completed = (
                    _parse_rfc3339_with_tz(completed_raw) if completed_raw is not None else None
                )
                invalid_time = False
                if started_raw is not None and started is None:
                    invalid_time = True
                if completed_raw is not None and completed is None:
                    invalid_time = True
                if started is not None and completed is not None and completed < started:
                    invalid_time = True
                if invalid_time:
                    invalid_sample_count += 1

                phase_state = phase.get("executionState", execution.get("executionState"))
                if phase_state == "COMPLETED":
                    if invalid_time or started is None or completed is None:
                        if not invalid_time:
                            invalid_sample_count += 1
                    else:
                        duration_sec = (completed - started).total_seconds()
                        if not _is_finite_number(duration_sec):
                            invalid_sample_count += 1
                        elif _in_window(started) and _in_window(completed):
                            bucket["cycleSamples"].append(duration_sec)
                            if _phase_type(ex_op, phase_code) == "SETUP":
                                bucket["changeoverSamples"].append(duration_sec)

                result_code = phase.get("resultCode")
                if result_code in ("PASS", "FAIL") and not invalid_time:
                    event_time = completed if completed is not None else started
                    if event_time is None:
                        event_time = ex_occurred
                    if event_time is None or _in_window(event_time):
                        _record_yield(bucket, result_code)
            continue

        # 旧版执行记录缺少 phaseExecutions：按工序级记录归入 phaseCode=None。
        bucket = _bucket_for(ex_role, ex_op, None, ex_unit)
        started_raw = execution.get("startedAt")
        completed_raw = execution.get("completedAt")
        started = _parse_rfc3339_with_tz(started_raw) if started_raw is not None else None
        completed = _parse_rfc3339_with_tz(completed_raw) if completed_raw is not None else None
        invalid_time = False
        if started_raw is not None and started is None:
            invalid_time = True
        if completed_raw is not None and completed is None:
            invalid_time = True
        if started is not None and completed is not None and completed < started:
            invalid_time = True
        if invalid_time:
            invalid_sample_count += 1

        if execution.get("executionState") == "COMPLETED":
            if invalid_time or started is None or completed is None:
                if not invalid_time:
                    invalid_sample_count += 1
            else:
                duration_sec = (completed - started).total_seconds()
                if not _is_finite_number(duration_sec):
                    invalid_sample_count += 1
                elif _in_window(started) and _in_window(completed):
                    bucket["cycleSamples"].append(duration_sec)

        result_code = execution.get("resultCode")
        if result_code is None:
            result_code = execution.get("inspectionResult")
        if result_code in ("PASS", "FAIL") and not invalid_time:
            event_time = completed if completed is not None else started
            if event_time is None:
                event_time = ex_occurred
            if event_time is None or _in_window(event_time):
                _record_yield(bucket, result_code)

    for record in included_params:
        linked_execution: dict[str, Any] | None = None
        execution_ref = record.get("executionRef")
        if isinstance(execution_ref, dict) and _is_non_empty_str(execution_ref.get("id")):
            linked_execution = execution_index.get(str(execution_ref["id"]).strip())
        if linked_execution is None and _is_non_empty_str(record.get("executionId")):
            linked_execution = execution_index.get(str(record["executionId"]).strip())

        record_role = _extract_role_id(record)
        if record_role is None and linked_execution is not None:
            record_role = _extract_role_id(linked_execution)
        record_op = _extract_operation_def_id(record)
        if record_op is None and linked_execution is not None:
            record_op = _extract_operation_def_id(linked_execution)
        if not _matches_filters(
            record_role,
            record_op,
            role_id=role_id,
            operation_def_id=operation_def_id,
        ):
            continue

        if "measuredValue" in record and not _is_finite_number(record.get("measuredValue")):
            invalid_sample_count += 1
            continue

        occurred_raw = (
            record.get("occurredAt") or record.get("recordedAt") or record.get("completedAt")
        )
        if occurred_raw is not None:
            occurred = _parse_rfc3339_with_tz(occurred_raw)
            if occurred is None:
                invalid_sample_count += 1
                continue
            if not _in_window(occurred):
                continue

        result_code = record.get("resultCode")
        if result_code not in ("PASS", "FAIL"):
            result_code = record.get("inspectionResult")
        if result_code not in ("PASS", "FAIL"):
            continue
        unit_mode = _extract_unit_mode(record)
        if unit_mode is None and linked_execution is not None:
            unit_mode = _extract_unit_mode(linked_execution)
        phase_code_raw = record.get("phaseCode")
        phase_code = str(phase_code_raw).strip() if _is_non_empty_str(phase_code_raw) else None
        bucket = _bucket_for(record_role, record_op, phase_code, unit_mode or _UNKNOWN_UNIT_MODE)
        _record_yield(bucket, result_code)

    # --- PackML 17 态可靠性聚合（按 assetId 排序帧序列并在窗口边界截断） ---
    frames_by_asset: dict[str, list[tuple[datetime, int, dict[str, Any]]]] = {}
    for index, frame in enumerate(included_frames):
        if role_id is not None:
            frame_role = _extract_role_id(frame)
            if frame_role != role_id.strip():
                continue
        state = frame.get("packmlState")
        if not isinstance(state, str) or state not in PACKML_17_STATES:
            invalid_sample_count += 1
            continue
        occurred = _parse_rfc3339_with_tz(frame.get("occurredAt"))
        if occurred is None:
            invalid_sample_count += 1
            continue
        asset_id = frame.get("assetId")
        if not _is_non_empty_str(asset_id):
            asset_ref = frame.get("assetRef")
            if isinstance(asset_ref, dict) and _is_non_empty_str(asset_ref.get("id")):
                asset_id = asset_ref["id"]
        if not _is_non_empty_str(asset_id):
            asset_id = "UNKNOWN"
        frames_by_asset.setdefault(str(asset_id).strip(), []).append((occurred, index, frame))

    reliability_by_asset: list[dict[str, Any]] = []
    for asset_id in sorted(frames_by_asset.keys()):
        ordered_frames = sorted(frames_by_asset[asset_id], key=lambda item: (item[0], item[1]))
        execute_sec = 0.0
        total_downtime_sec = 0.0
        abnormal_incident_count = 0
        recovered_incident_count = 0
        recovery_durations: list[float] = []
        active_incident = False
        incident_start: datetime | None = None
        reason_incident_counts: dict[str, int] = {}
        reason_downtime: dict[str, float] = {}
        changeover_start: datetime | None = None
        changeover_end: datetime | None = None
        changeover_role: str | None = None

        def _flush_changeover() -> None:
            nonlocal changeover_start, changeover_end, changeover_role
            if changeover_start is not None and changeover_end is not None:
                changeover_duration = (changeover_end - changeover_start).total_seconds()
                if _is_finite_number(changeover_duration) and changeover_duration > 0:
                    changeover_bucket = _bucket_for(
                        changeover_role, None, None, "Changeover"
                    )
                    changeover_bucket["changeoverSamples"].append(changeover_duration)
            changeover_start = None
            changeover_end = None
            changeover_role = None

        for position, (frame_time, _idx, frame) in enumerate(ordered_frames):
            next_time = (
                ordered_frames[position + 1][0]
                if position + 1 < len(ordered_frames)
                else end_dt
            )
            interval_start = max(frame_time, start_dt)
            interval_end = min(next_time, end_dt)
            if interval_end <= interval_start:
                continue
            duration_sec = (interval_end - interval_start).total_seconds()
            if not _is_finite_number(duration_sec) or duration_sec <= 0:
                continue

            state = str(frame.get("packmlState"))
            abnormal = is_abnormal_packml_state(state)
            if state == "Execute":
                execute_sec += duration_sec
            if abnormal:
                total_downtime_sec += duration_sec
                raw_reason = frame.get("stateReasonCode")
                reason_code = (
                    str(raw_reason).strip() if _is_non_empty_str(raw_reason) else _UNKNOWN_REASON_CODE
                )
                reason_downtime[reason_code] = reason_downtime.get(reason_code, 0.0) + duration_sec
                if not active_incident:
                    active_incident = True
                    incident_start = interval_start
                    abnormal_incident_count += 1
                    reason_incident_counts[reason_code] = (
                        reason_incident_counts.get(reason_code, 0) + 1
                    )
            elif active_incident:
                if incident_start is not None:
                    recovery_sec = (interval_start - incident_start).total_seconds()
                    if _is_finite_number(recovery_sec) and recovery_sec >= 0:
                        recovered_incident_count += 1
                        recovery_durations.append(recovery_sec)
                active_incident = False
                incident_start = None

            if frame.get("unitMode") == "Changeover":
                frame_role = _extract_role_id(frame)
                if (
                    changeover_start is None
                    or changeover_end != interval_start
                    or changeover_role != frame_role
                ):
                    _flush_changeover()
                    changeover_start = interval_start
                    changeover_role = frame_role
                changeover_end = interval_end
            else:
                _flush_changeover()
        _flush_changeover()

        mean_recovery = (
            sum(recovery_durations) / len(recovery_durations)
            if recovered_incident_count > 0
            else None
        )
        mtbf = execute_sec / abnormal_incident_count if abnormal_incident_count > 0 else None
        availability_denominator = execute_sec + total_downtime_sec
        availability = (
            execute_sec / availability_denominator if availability_denominator > 0 else None
        )
        top_reason_codes = sorted(
            reason_downtime.keys(),
            key=lambda code: (
                -reason_downtime.get(code, 0.0),
                -reason_incident_counts.get(code, 0),
                code,
            ),
        )
        top_reasons = [
            {
                "stateReasonCode": code,
                "incidentCount": reason_incident_counts.get(code, 0),
                "downtimeSec": reason_downtime.get(code, 0.0),
            }
            for code in top_reason_codes
        ]
        reliability_by_asset.append(
            {
                "assetId": asset_id,
                "executeSec": execute_sec,
                "abnormalIncidentCount": abnormal_incident_count,
                "totalDowntimeSec": total_downtime_sec,
                "recoveredIncidentCount": recovered_incident_count,
                "meanRecoverySec": mean_recovery,
                "mttrSec": mean_recovery,
                "mtbfSec": mtbf,
                "availability": availability,
                "topReasons": top_reasons,
            }
        )

    bucket_list: list[dict[str, Any]] = []
    for key in sorted(
        buckets.keys(),
        key=lambda item: (
            item[0] or "",
            item[1] or "",
            item[2] or "",
            item[3] or "",
        ),
    ):
        role_value, op_value, phase_code, unit_mode = key
        bucket = buckets[key]
        bucket_list.append(
            {
                "roleId": role_value,
                "operationDefId": op_value,
                "phaseCode": phase_code,
                "unitMode": unit_mode,
                "cycleTimeSec": _cycle_time_stats(bucket["cycleSamples"]),
                "changeoverTimeSec": _changeover_stats(bucket["changeoverSamples"]),
                "yieldMetrics": _yield_metrics(
                    int(bucket["passCount"]),
                    int(bucket["failCount"]),
                ),
            }
        )

    payload: dict[str, Any] = {
        "calibrationFeedVersion": FDL_CALIBRATION_FEED_VERSION,
        "windowStart": window_start,
        "windowEnd": window_end,
        "isProductionCalibration": not allow_non_production,
        "dataQualitySummary": {
            "excludedNonProductionCount": excluded_non_production,
            "invalidSampleCount": invalid_sample_count,
        },
        "buckets": bucket_list,
        "reliabilityByAsset": reliability_by_asset,
    }
    canonical_payload = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    feed_sha256 = hashlib.sha256(canonical_payload.encode("utf-8")).hexdigest()
    return {**payload, "feedSha256": feed_sha256}


def _decode_payload(raw: Any) -> dict[str, Any] | None:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            decoded = json.loads(raw)
        except ValueError:
            return None
        if isinstance(decoded, dict):
            return decoded
    return None


def _table_exists(conn: Any, table_name: str) -> tuple[bool, str]:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?",
        (table_name,),
    ).fetchone()
    if row is None:
        return False, ""
    sql = row[0] if not hasattr(row, "keys") else row["sql"]
    return True, str(sql or "")


def _select_payloads(conn: Any, sql: str) -> list[dict[str, Any]]:
    rows = conn.execute(sql).fetchall()
    payloads: list[dict[str, Any]] = []
    for row in rows:
        raw = row[0] if not hasattr(row, "keys") else row["payload_json"]
        decoded = _decode_payload(raw)
        if decoded is not None:
            payloads.append(decoded)
    return payloads


def _select_cdm_objects_by_kind(conn: Any, kinds: tuple[str, ...]) -> list[dict[str, Any]]:
    if not kinds:
        return []
    placeholders = ", ".join("?" for _ in kinds)
    has_revisions, _ = _table_exists(conn, "current_object_revisions")
    if has_revisions:
        sql = f"""
            SELECT c.payload_json
            FROM cdm_objects c
            LEFT JOIN current_object_revisions r
                   ON r.kind = c.kind AND r.id = c.id
            WHERE c.kind IN ({placeholders})
              AND (r.latest_revision IS NULL OR r.latest_revision = c.revision)
            ORDER BY c.kind ASC, c.id ASC, c.revision ASC, c.recorded_at ASC
        """
    else:
        sql = f"""
            SELECT c.payload_json
            FROM cdm_objects c
            WHERE c.kind IN ({placeholders})
            ORDER BY c.kind ASC, c.id ASC, c.revision ASC, c.recorded_at ASC
        """
    rows = conn.execute(sql, kinds).fetchall()
    payloads: list[dict[str, Any]] = []
    for row in rows:
        raw = row[0] if not hasattr(row, "keys") else row["payload_json"]
        decoded = _decode_payload(raw)
        if decoded is not None:
            payloads.append(decoded)
    return payloads


def query_fdl_calibration_from_ledger(
    ledger: Any,
    *,
    window_start: str,
    window_end: str,
    role_id: str | None = None,
    operation_def_id: str | None = None,
    allow_non_production: bool = False,
) -> dict[str, Any]:
    """从统一关系账本只读查询窗口数据并执行 FDL 校准聚合。

    本函数仅通过 ``ledger.conn`` 执行 ``SELECT`` 读取执行记录、工序定义、过程参数记录与
    可用时的运行时状态帧；不执行任何 INSERT/UPDATE/DELETE。状态帧表不存在时优雅退化为空列表。
    """
    conn = ledger.conn
    report = validate_calibration_window_params(
        window_start,
        window_end,
        role_id=role_id,
        operation_def_id=operation_def_id,
    )
    if not report.passed:
        raise FDLCalibrationError(report)

    cdm_exists, _ = _table_exists(conn, "cdm_objects")
    executions = (
        _select_cdm_objects_by_kind(conn, ("OperationExecution",)) if cdm_exists else []
    )
    operation_definitions = (
        _select_cdm_objects_by_kind(conn, ("OperationDefinition",)) if cdm_exists else []
    )

    parameter_records: list[dict[str, Any]] = []
    params_exists, _ = _table_exists(conn, "process_parameter_records")
    if params_exists:
        has_revisions, _ = _table_exists(conn, "current_object_revisions")
        if has_revisions:
            param_sql = """
                SELECT p.payload_json
                FROM process_parameter_records p
                LEFT JOIN current_object_revisions r
                       ON r.kind = 'ProcessParameterRecord' AND r.id = p.record_id
                WHERE r.latest_revision IS NULL OR r.latest_revision = p.revision
                ORDER BY p.recorded_at ASC, p.record_id ASC, p.revision ASC
            """
        else:
            param_sql = """
                SELECT p.payload_json
                FROM process_parameter_records p
                ORDER BY p.recorded_at ASC, p.record_id ASC, p.revision ASC
            """
        parameter_records = _select_payloads(conn, param_sql)
    if not parameter_records and cdm_exists:
        parameter_records = _select_cdm_objects_by_kind(conn, ("ProcessParameterRecord",))

    state_frames: list[dict[str, Any]] = []
    for table_name in ("state_frames", "runtime_state_frames", "packml_state_frames"):
        exists, create_sql = _table_exists(conn, table_name)
        if not exists:
            continue
        if "payload_json" in create_sql:
            state_frames.extend(
                _select_payloads(
                    conn,
                    f"SELECT payload_json FROM {table_name} ORDER BY rowid ASC",
                )
            )
        else:
            rows = conn.execute(f"SELECT * FROM {table_name} ORDER BY rowid ASC").fetchall()
            for row in rows:
                if hasattr(row, "keys"):
                    state_frames.append({key: row[key] for key in row.keys()})
        break
    if cdm_exists:
        state_frames.extend(
            _select_cdm_objects_by_kind(
                conn,
                ("StateFrame", "PackMLStateFrame", "RuntimeStateFrame", "PackMLState"),
            )
        )

    return aggregate_fdl_calibration_window(
        window_start=window_start,
        window_end=window_end,
        executions=executions,
        state_frames=state_frames,
        parameter_records=parameter_records,
        operation_definitions=operation_definitions,
        role_id=role_id,
        operation_def_id=operation_def_id,
        allow_non_production=allow_non_production,
    )
