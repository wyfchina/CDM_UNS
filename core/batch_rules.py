"""ISA-88 批处理单据（ProcessBatch）与 PackML 17 态运行帧纯规则模块。

本模块严格隔离：仅依赖 Python 标准库、``core.errors``、``core.identity``、
``core.report``，不导入 profiles/ledger/pipeline/adapters/control_plane。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from core.errors import (
    E_BATCH_DUPLICATE_MEMBER,
    E_BATCH_EMPTY_MEMBERS,
    E_BATCH_INVALID_REF,
    E_BATCH_INVALID_TIME_RANGE,
    E_PACKML_INVALID_STATE,
    E_PACKML_INVALID_UNIT_MODE,
)
from core.identity import DYNAMIC_REVISION_ALIASES
from core.report import ValidationReport

PACKML_17_STATES: tuple[str, ...] = (
    "Stopped",
    "Idle",
    "Starting",
    "Execute",
    "Completing",
    "Complete",
    "Holding",
    "Held",
    "Suspending",
    "Suspended",
    "Aborting",
    "Aborted",
    "Resetting",
    "Stopping",
    "Unholding",
    "Unsuspending",
    "Clearing",
)

PACKML_ABNORMAL_STATES: frozenset[str] = frozenset(
    {
        "Holding",
        "Held",
        "Suspending",
        "Suspended",
        "Aborting",
        "Aborted",
    }
)

UNIT_MODES: tuple[str, ...] = (
    "Production",
    "Maintenance",
    "Manual",
    "SemiAuto",
    "Cleaning",
    "Changeover",
)


def _format_path(base: str, *segments: str | int) -> str:
    path = base or "$"
    for segment in segments:
        if isinstance(segment, int):
            path += f"[{segment}]"
        else:
            path += f".{segment}"
    return path


def _is_non_empty_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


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


def _validate_ref(
    ref: Any,
    expected_kind: str,
    field_path: str,
    report: ValidationReport,
) -> tuple[str, str, str] | None:
    if not isinstance(ref, dict):
        report.add_error(
            E_BATCH_INVALID_REF,
            f"{field_path} 必须为包含 kind/id/revision 的规范身份引用对象",
            path=field_path,
        )
        return None
    kind = ref.get("kind")
    ref_id = ref.get("id")
    revision = ref.get("revision")
    valid = True
    if kind != expected_kind:
        report.add_error(
            E_BATCH_INVALID_REF,
            f"引用类型必须为 {expected_kind!r}，当前为 {kind!r}",
            path=_format_path(field_path, "kind"),
        )
        valid = False
    if not _is_non_empty_str(ref_id):
        report.add_error(
            E_BATCH_INVALID_REF,
            "引用 id 必须为非空字符串",
            path=_format_path(field_path, "id"),
        )
        valid = False
    if not _is_non_empty_str(revision):
        report.add_error(
            E_BATCH_INVALID_REF,
            "引用 revision 必须为非空字符串",
            path=_format_path(field_path, "revision"),
        )
        valid = False
    elif revision.strip().lower() in DYNAMIC_REVISION_ALIASES:
        report.add_error(
            E_BATCH_INVALID_REF,
            f"引用 revision 禁止使用动态修订别名 {revision!r}",
            path=_format_path(field_path, "revision"),
        )
        valid = False
    if not valid:
        return None
    return (kind, ref_id, revision)


def validate_process_batch(batch: dict[str, Any], *, path: str = "$.object") -> ValidationReport:
    """校验 ProcessBatch 的成员引用、设备/配方引用与起止时间业务规则。"""
    report = ValidationReport()
    if not isinstance(batch, dict):
        report.add_error(E_BATCH_INVALID_REF, "批处理单据必须为 JSON 对象", path=path)
        return report

    members = batch.get("memberProductSnRefs")
    members_path = _format_path(path, "memberProductSnRefs")
    if not isinstance(members, list) or len(members) == 0:
        report.add_error(
            E_BATCH_EMPTY_MEMBERS,
            "memberProductSnRefs 必须为非空数组，整批至少包含一件产品",
            path=members_path,
        )
    else:
        seen_members: dict[tuple[str, str, str], int] = {}
        for index, member in enumerate(members):
            member_path = _format_path(members_path, index)
            identity = _validate_ref(member, "ProductSN", member_path, report)
            if identity is None:
                continue
            if identity in seen_members:
                report.add_error(
                    E_BATCH_DUPLICATE_MEMBER,
                    f"成员产品 {identity[1]}@{identity[2]} 重复（首次出现于第 {seen_members[identity] + 1} 项）",
                    path=member_path,
                )
            else:
                seen_members[identity] = index

    equipment_path = _format_path(path, "equipmentRef")
    if "equipmentRef" in batch:
        _validate_ref(batch.get("equipmentRef"), "PhysicalAsset", equipment_path, report)
    else:
        report.add_error(
            E_BATCH_INVALID_REF,
            "equipmentRef 为必填的设备身份引用",
            path=equipment_path,
        )

    for field, expected_kind in (
        ("controlRecipeRef", "ControlRecipe"),
        ("programPackageRef", "ProgramPackage"),
    ):
        if field in batch:
            _validate_ref(
                batch.get(field),
                expected_kind,
                _format_path(path, field),
                report,
            )

    if "workOrderRefs" in batch:
        work_order_refs = batch.get("workOrderRefs")
        work_order_refs_path = _format_path(path, "workOrderRefs")
        if not isinstance(work_order_refs, list):
            report.add_error(
                E_BATCH_INVALID_REF,
                "workOrderRefs 若提供必须为工单身份引用数组",
                path=work_order_refs_path,
            )
        else:
            for index, item in enumerate(work_order_refs):
                _validate_ref(
                    item,
                    "WorkOrder",
                    _format_path(work_order_refs_path, index),
                    report,
                )

    if "operationDefRef" in batch:
        _validate_ref(
            batch.get("operationDefRef"),
            "OperationDefinition",
            _format_path(path, "operationDefRef"),
            report,
        )

    parsed_times: dict[str, datetime] = {}
    for field in ("startedAt", "completedAt"):
        if field not in batch:
            continue
        field_path = _format_path(path, field)
        raw_value = batch.get(field)
        parsed = _parse_rfc3339_with_tz(raw_value)
        if parsed is None:
            report.add_error(
                E_BATCH_INVALID_TIME_RANGE,
                f"{field} 必须为带时区的合法 RFC3339 时间戳",
                path=field_path,
                context={"field": field, "value": raw_value},
            )
            continue
        parsed_times[field] = parsed

    if "startedAt" in parsed_times and "completedAt" in parsed_times:
        if parsed_times["completedAt"] < parsed_times["startedAt"]:
            report.add_error(
                E_BATCH_INVALID_TIME_RANGE,
                "completedAt 不得早于 startedAt",
                path=path,
                context={
                    "startedAt": batch.get("startedAt"),
                    "completedAt": batch.get("completedAt"),
                },
            )

    return report


def validate_packml_state_frame(frame: dict[str, Any], *, path: str = "$.state") -> ValidationReport:
    """校验 PackML 17 态运行帧的状态、运行模式与非空原因码。"""
    report = ValidationReport()
    if not isinstance(frame, dict):
        report.add_error(E_PACKML_INVALID_STATE, "运行状态帧必须为 JSON 对象", path=path)
        return report

    state = frame.get("packmlState")
    if not isinstance(state, str) or state not in PACKML_17_STATES:
        report.add_error(
            E_PACKML_INVALID_STATE,
            f"packmlState 必须为 PackML 17 态之一，当前为 {state!r}",
            path=_format_path(path, "packmlState"),
        )

    if "unitMode" in frame:
        unit_mode = frame.get("unitMode")
        if not isinstance(unit_mode, str) or unit_mode not in UNIT_MODES:
            report.add_error(
                E_PACKML_INVALID_UNIT_MODE,
                f"unitMode 必须为允许的运行模式之一，当前为 {unit_mode!r}",
                path=_format_path(path, "unitMode"),
            )

    if "stateReasonCode" in frame:
        reason_code = frame.get("stateReasonCode")
        if not isinstance(reason_code, str) or not reason_code.strip():
            report.add_error(
                E_PACKML_INVALID_STATE,
                "stateReasonCode 必须为非空字符串（去除空白后不能为空）",
                path=_format_path(path, "stateReasonCode"),
            )

    return report


def is_abnormal_packml_state(state: str) -> bool:
    """判断 PackML 状态是否属于异常/保持类状态。"""
    return isinstance(state, str) and state in PACKML_ABNORMAL_STATES
