"""业务语义纯函数校验规则。

本模块只依赖 core 内部错误码与报告结构，不导入 control_plane、adapters、ledger 等上层模块。
当前覆盖：
1. 工单冻结公差规格（上下限关系、目标值范围、有限数值、单位非空、测点不重复）；
2. 业务编码文本约束（与 JSON Schema BusinessCode 定义保持一致，用于摄取/映射阶段提前隔离）。
"""

from __future__ import annotations

import math
from typing import Any

from core.errors import (
    E_BUSINESS_CODE_INVALID,
    E_TOLERANCE_DUPLICATE_POINT,
    E_TOLERANCE_INVALID_NUMBER,
    E_TOLERANCE_INVALID_RANGE,
    E_TOLERANCE_SPEC_INVALID,
    E_TOLERANCE_TARGET_OUT_OF_RANGE,
    E_TOLERANCE_UNIT_MISSING,
)
from core.report import ValidationReport

BUSINESS_CODE_MAX_LENGTH = 128


def _format_path(base: str, *segments: str | int) -> str:
    path = base or "$"
    for segment in segments:
        if isinstance(segment, int):
            path += f"[{segment}]"
        elif path == "$":
            path += f".{segment}"
        else:
            path += f".{segment}"
    return path


def _is_finite_number(value: Any) -> bool:
    """仅接受有限 int/float，显式拒绝 bool、NaN 与 ±Infinity。"""
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def validate_tolerance_specs(specs: Any, *, path: str = "$.object.frozenToleranceSpecs") -> ValidationReport:
    """校验 frozenToleranceSpecs 的业务语义，返回标准校验报告。"""
    report = ValidationReport()
    if not isinstance(specs, list):
        report.add_error(E_TOLERANCE_SPEC_INVALID, "冻结公差规格必须为列表", path=path)
        return report

    seen_points: dict[str, int] = {}
    for index, item in enumerate(specs):
        item_path = _format_path(path, index)
        if not isinstance(item, dict):
            report.add_error(E_TOLERANCE_SPEC_INVALID, "公差规格项必须为对象", path=item_path)
            continue

        lower = item.get("lowerLimit")
        upper = item.get("upperLimit")
        lower_ok = _is_finite_number(lower)
        upper_ok = _is_finite_number(upper)
        if not lower_ok:
            report.add_error(
                E_TOLERANCE_INVALID_NUMBER,
                "公差下限必须为有限数值（禁止空值、布尔值、NaN 或无穷大）",
                path=_format_path(item_path, "lowerLimit"),
            )
        if not upper_ok:
            report.add_error(
                E_TOLERANCE_INVALID_NUMBER,
                "公差上限必须为有限数值（禁止空值、布尔值、NaN 或无穷大）",
                path=_format_path(item_path, "upperLimit"),
            )
        if lower_ok and upper_ok and float(lower) > float(upper):
            report.add_error(
                E_TOLERANCE_INVALID_RANGE,
                f"公差下限 {lower} 大于上限 {upper}，上下限倒挂",
                path=item_path,
            )

        if "targetValue" in item:
            target = item.get("targetValue")
            if not _is_finite_number(target):
                report.add_error(
                    E_TOLERANCE_INVALID_NUMBER,
                    "目标值必须为有限数值（禁止空值、布尔值、NaN 或无穷大）",
                    path=_format_path(item_path, "targetValue"),
                )
            elif lower_ok and upper_ok and not (float(lower) <= float(target) <= float(upper)):
                report.add_error(
                    E_TOLERANCE_TARGET_OUT_OF_RANGE,
                    f"目标值 {target} 超出公差范围 [{lower}, {upper}]",
                    path=_format_path(item_path, "targetValue"),
                )

        unit = item.get("engineeringUnit")
        if not isinstance(unit, str) or not unit.strip():
            report.add_error(
                E_TOLERANCE_UNIT_MISSING,
                "工程单位不能为空或纯空白",
                path=_format_path(item_path, "engineeringUnit"),
            )

        point_id = item.get("pointId")
        if isinstance(point_id, str) and point_id.strip():
            if point_id in seen_points:
                report.add_error(
                    E_TOLERANCE_DUPLICATE_POINT,
                    f"同一工单内测点 {point_id!r} 重复（首次出现于第 {seen_points[point_id] + 1} 项）",
                    path=_format_path(item_path, "pointId"),
                )
            else:
                seen_points[point_id] = index
    return report


def validate_work_order_business_rules(obj: dict[str, Any], *, path: str = "$.object") -> ValidationReport:
    """校验工单对象的业务语义（当前为冻结公差；非 WorkOrder 返回空报告）。"""
    report = ValidationReport()
    if not isinstance(obj, dict):
        return report
    if obj.get("kind") != "WorkOrder" and "frozenToleranceSpecs" not in obj:
        return report
    if "frozenToleranceSpecs" in obj:
        report.merge(validate_tolerance_specs(obj.get("frozenToleranceSpecs"), path=_format_path(path, "frozenToleranceSpecs")))
    return report


def validate_business_code(value: Any, *, field: str = "id", path: str = "$") -> list[tuple[str, str, str]]:
    """校验单个业务编码文本，返回 ``(error_code, path, message)`` 列表。"""
    issues: list[tuple[str, str, str]] = []
    if not isinstance(value, str):
        issues.append((E_BUSINESS_CODE_INVALID, path, f"字段 {field} 必须为字符串业务编码"))
        return issues
    if len(value) < 1 or len(value) > BUSINESS_CODE_MAX_LENGTH:
        issues.append(
            (
                E_BUSINESS_CODE_INVALID,
                path,
                f"字段 {field} 长度必须在 1–{BUSINESS_CODE_MAX_LENGTH} 个字符之间（当前 {len(value)}）",
            )
        )
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value):
        issues.append((E_BUSINESS_CODE_INVALID, path, f"字段 {field} 不能包含控制字符（如换行、制表符或空字符）"))
    if value != value.strip():
        issues.append((E_BUSINESS_CODE_INVALID, path, f"字段 {field} 首尾不能包含空白字符"))
    return issues


def validate_business_code_value(value: Any, *, field: str = "id") -> tuple[bool, str]:
    """供摄取阶段调用的简化校验：返回 (是否合法, 中文错误信息)。"""
    issues = validate_business_code(value, field=field)
    if not issues:
        return True, ""
    return False, issues[0][2]