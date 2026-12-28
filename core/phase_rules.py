"""ISA-88 有序工步（phases[]）与工步执行明细（phaseExecutions[]）纯规则校验。

本模块严格隔离：仅依赖 Python 标准库与 `core.errors` / `core.report`，不导入
profiles/ledger/pipeline/adapters/control_plane。
"""

from __future__ import annotations

import math
from datetime import datetime
from typing import Any

from core.errors import (
    E_PHASE_DUPLICATE_CODE,
    E_PHASE_DUPLICATE_SEQUENCE,
    E_PHASE_INVALID_TIME_RANGE,
    E_PHASE_NOT_IN_DEFINITION,
    E_PHASE_SEQUENCE_MISMATCH,
    E_SCHEMA_VALIDATION_FAILED,
)
from core.report import ValidationReport

# 结构性 / 数值合法性错误沿用既有 Schema 校验失败码。
_E_SCHEMA_VALIDATION_FAILED = E_SCHEMA_VALIDATION_FAILED

_PHASE_NUMERIC_FIELDS: tuple[str, ...] = (
    "expectedDurationSec",
    "standardChangeoverSec",
    "standardYieldRate",
)


def _format_path(base: str, *segments: str | int) -> str:
    path = base or "$"
    for segment in segments:
        if isinstance(segment, int):
            path += f"[{segment}]"
        else:
            path += f".{segment}"
    return path


def _is_finite_number(value: Any) -> bool:
    """仅接受有限 int/float，显式拒绝 bool、NaN 与 ±Infinity。"""
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _is_strict_positive_int(value: Any) -> bool:
    """仅接受严格正整数，显式拒绝 bool。"""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1


def _parse_rfc3339_with_tz(value: Any) -> datetime | None:
    """解析带时区的 RFC3339 时间戳；缺失时区或格式非法时返回 None。"""
    if not isinstance(value, str) or not value.strip():
        return None
    candidate = value.strip()
    # Python 3.10 的 datetime.fromisoformat 尚不识别末尾 Z，统一归一化为 +00:00。
    if candidate.endswith(("Z", "z")):
        candidate = candidate[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed


def validate_operation_phases(operation_def: dict[str, Any], *, path: str = "$.object") -> ValidationReport:
    """校验工序定义中的有序工步列表。

    - 无 `phases` 字段时直接通过，保持对既有工序定义的向后兼容；
    - `phaseCode` 必须唯一；
    - `sequenceNo` 必须唯一且为严格正整数；
    - 可选数值字段禁止 bool、NaN 与 ±Infinity，并满足非负 / 收率上限约束。
    """
    report = ValidationReport()
    if "phases" not in operation_def:
        return report

    phases = operation_def.get("phases")
    phases_path = _format_path(path, "phases")
    if not isinstance(phases, list):
        report.add_error(
            _E_SCHEMA_VALIDATION_FAILED,
            "phases 必须为数组",
            path=phases_path,
        )
        return report

    seen_codes: dict[str, int] = {}
    seen_sequences: dict[int, int] = {}
    for index, phase in enumerate(phases):
        item_path = _format_path(phases_path, index)
        if not isinstance(phase, dict):
            report.add_error(
                _E_SCHEMA_VALIDATION_FAILED,
                "工步项必须为对象",
                path=item_path,
            )
            continue

        phase_code = phase.get("phaseCode")
        code_path = _format_path(item_path, "phaseCode")
        if not isinstance(phase_code, str) or not phase_code.strip():
            report.add_error(
                _E_SCHEMA_VALIDATION_FAILED,
                "phaseCode 必须为非空字符串",
                path=code_path,
            )
        elif phase_code in seen_codes:
            report.add_error(
                E_PHASE_DUPLICATE_CODE,
                f"phaseCode {phase_code!r} 重复（首次出现于第 {seen_codes[phase_code]} 项）",
                path=code_path,
                context={"phaseCode": phase_code, "firstIndex": seen_codes[phase_code], "index": index},
            )
        else:
            seen_codes[phase_code] = index

        sequence_no = phase.get("sequenceNo")
        seq_path = _format_path(item_path, "sequenceNo")
        if not _is_strict_positive_int(sequence_no):
            report.add_error(
                _E_SCHEMA_VALIDATION_FAILED,
                "sequenceNo 必须为 >= 1 的整数（禁止布尔值、浮点数与零/负数）",
                path=seq_path,
            )
        elif sequence_no in seen_sequences:
            report.add_error(
                E_PHASE_DUPLICATE_SEQUENCE,
                f"sequenceNo {sequence_no} 重复（首次出现于第 {seen_sequences[sequence_no]} 项）",
                path=seq_path,
                context={"sequenceNo": sequence_no, "firstIndex": seen_sequences[sequence_no], "index": index},
            )
        else:
            seen_sequences[sequence_no] = index

        for field in _PHASE_NUMERIC_FIELDS:
            if field not in phase:
                continue
            value = phase[field]
            field_path = _format_path(item_path, field)
            if not _is_finite_number(value):
                report.add_error(
                    _E_SCHEMA_VALIDATION_FAILED,
                    f"{field} 必须为有限数值（禁止空值、布尔值、NaN 或无穷大）",
                    path=field_path,
                )
                continue
            if float(value) < 0:
                report.add_error(
                    _E_SCHEMA_VALIDATION_FAILED,
                    f"{field} 不得为负数",
                    path=field_path,
                )
            elif field == "standardYieldRate" and float(value) > 1:
                report.add_error(
                    _E_SCHEMA_VALIDATION_FAILED,
                    "standardYieldRate 必须在 [0, 1] 区间内",
                    path=field_path,
                )

    return report


def validate_phase_executions(
    execution: dict[str, Any],
    operation_def: dict[str, Any] | None = None,
    *,
    path: str = "$.object",
) -> ValidationReport:
    """校验工序执行中的工步执行明细。

    - 无 `phaseExecutions` 时直接通过，保持旧数据兼容；
    - `startedAt` / `completedAt` 若提供，必须为带时区的 RFC3339 时间戳；两者均提供时 `completedAt >= startedAt`；
    - 传入 `operation_def` 且其包含 `phases` 时，执行工步的 `phaseCode` 必须在定义中存在，
      且 `sequenceNo` 必须与定义中的顺序号一致。
    """
    report = ValidationReport()
    if "phaseExecutions" not in execution:
        return report

    items = execution.get("phaseExecutions")
    items_path = _format_path(path, "phaseExecutions")
    if not isinstance(items, list):
        report.add_error(
            _E_SCHEMA_VALIDATION_FAILED,
            "phaseExecutions 必须为数组",
            path=items_path,
        )
        return report

    definition_sequences: dict[str, Any] | None = None
    if isinstance(operation_def, dict) and isinstance(operation_def.get("phases"), list):
        definition_sequences = {}
        for phase in operation_def["phases"]:
            if isinstance(phase, dict) and isinstance(phase.get("phaseCode"), str):
                definition_sequences[phase["phaseCode"]] = phase.get("sequenceNo")

    for index, item in enumerate(items):
        item_path = _format_path(items_path, index)
        if not isinstance(item, dict):
            report.add_error(
                _E_SCHEMA_VALIDATION_FAILED,
                "工步执行项必须为对象",
                path=item_path,
            )
            continue

        parsed_times: dict[str, datetime] = {}
        for field in ("startedAt", "completedAt"):
            if field not in item:
                continue
            raw_value = item[field]
            parsed = _parse_rfc3339_with_tz(raw_value)
            if parsed is None:
                report.add_error(
                    E_PHASE_INVALID_TIME_RANGE,
                    f"{field} 必须为带时区的合法 RFC3339 时间戳",
                    path=_format_path(item_path, field),
                    context={"field": field, "value": raw_value},
                )
                continue
            parsed_times[field] = parsed

        if "startedAt" in parsed_times and "completedAt" in parsed_times:
            started = parsed_times["startedAt"]
            completed = parsed_times["completedAt"]
            if completed < started:
                report.add_error(
                    E_PHASE_INVALID_TIME_RANGE,
                    "completedAt 不得早于 startedAt",
                    path=item_path,
                    context={
                        "startedAt": item.get("startedAt"),
                        "completedAt": item.get("completedAt"),
                    },
                )

        if definition_sequences is not None:
            phase_code = item.get("phaseCode")
            code_path = _format_path(item_path, "phaseCode")
            if not isinstance(phase_code, str) or phase_code not in definition_sequences:
                report.add_error(
                    E_PHASE_NOT_IN_DEFINITION,
                    f"执行工步 {phase_code!r} 未在工序定义的 phases 中声明",
                    path=code_path,
                    context={"phaseCode": phase_code},
                )
                continue
            definition_seq = definition_sequences[phase_code]
            execution_seq = item.get("sequenceNo")
            if (
                isinstance(execution_seq, bool)
                or not isinstance(execution_seq, int)
                or isinstance(definition_seq, bool)
                or not isinstance(definition_seq, int)
                or execution_seq != definition_seq
            ):
                report.add_error(
                    E_PHASE_SEQUENCE_MISMATCH,
                    f"工步 {phase_code!r} 的 sequenceNo={execution_seq!r} 与定义值 {definition_seq!r} 不一致",
                    path=_format_path(item_path, "sequenceNo"),
                    context={
                        "phaseCode": phase_code,
                        "executionSequenceNo": execution_seq,
                        "definitionSequenceNo": definition_seq,
                    },
                )

    return report
