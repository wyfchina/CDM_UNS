"""业务语义纯函数校验规则。

本模块只依赖 core 内部错误码与报告结构，不导入 control_plane、adapters、ledger 等上层模块。
当前覆盖：
1. 工单冻结公差规格（上下限关系、目标值范围、有限数值、单位非空、测点不重复）；
2. 业务编码文本约束（与 JSON Schema BusinessCode 定义保持一致，用于摄取/映射阶段提前隔离）；
3. 工序执行冻结门禁（standardRefs 至少 1 项）与制造角色 UNS 采集边界门禁（五级层级齐全）；
4. WorkOrder 既有字段到共享主锚点规范字段的确定性无损兼容映射。
"""

from __future__ import annotations

import copy
import math
from typing import Any

from core.errors import (
    E_BUSINESS_CODE_INVALID,
    E_OPERATION_STANDARD_REFS_REQUIRED,
    E_ROLE_HIERARCHY_SCOPE_INCOMPLETE,
    E_TOLERANCE_DUPLICATE_POINT,
    E_TOLERANCE_INVALID_NUMBER,
    E_TOLERANCE_INVALID_RANGE,
    E_TOLERANCE_SPEC_INVALID,
    E_TOLERANCE_TARGET_OUT_OF_RANGE,
    E_TOLERANCE_UNIT_MISSING,
)
from core.identity import DYNAMIC_REVISION_ALIASES
from core.report import ValidationReport

BUSINESS_CODE_MAX_LENGTH = 128

# W1-03：WorkOrder 既有字段 -> 共享主锚点规范字段（单向确定性映射，严禁反向推断覆盖既有契约）。
WORK_ORDER_ANCHOR_ALIASES: dict[str, str] = {
    "targetQuantity": "plannedQty",
    "productCode": "materialRef",
    "adoptedBopRouteRef": "adoptedBopRef",
}

# UNS 采集边界要求制造角色五级层级齐全。
UNS_REQUIRED_HIERARCHY_LEVELS: tuple[str, ...] = ("enterprise", "site", "area", "workCenter", "workUnit")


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


def _is_non_empty_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def validate_operation_for_execution(obj: Any, *, path: str = "$.object") -> ValidationReport:
    """执行冻结期工序门禁：OperationDefinition 必须至少包含 1 项有效 standardRefs。

    L0 规划期 Schema 允许省略 standardRefs 或使用空数组；进入执行冻结期前必须调用本函数兜底拦截。
    """
    report = ValidationReport()
    if not isinstance(obj, dict):
        report.add_error(E_OPERATION_STANDARD_REFS_REQUIRED, "执行冻结期工序对象必须为 JSON 对象", path=path)
        return report
    if "kind" in obj and obj.get("kind") != "OperationDefinition":
        report.add_error(
            E_OPERATION_STANDARD_REFS_REQUIRED,
            f"执行冻结期工序对象 kind 必须为 OperationDefinition（当前 {obj.get('kind')!r}）",
            path=_format_path(path, "kind"),
        )
        return report

    refs = obj.get("standardRefs")
    refs_path = _format_path(path, "standardRefs")
    if not isinstance(refs, list) or len(refs) < 1:
        report.add_error(
            E_OPERATION_STANDARD_REFS_REQUIRED,
            "进入执行冻结期的工序必须至少包含 1 项 standardRefs",
            path=refs_path,
        )
        return report

    for index, ref in enumerate(refs):
        item_path = _format_path(refs_path, index)
        if not isinstance(ref, dict) or not all(
            _is_non_empty_str(ref.get(key)) for key in ("kind", "id", "revision")
        ):
            report.add_error(
                E_OPERATION_STANDARD_REFS_REQUIRED,
                "standardRefs 每一项必须为包含非空 kind/id/revision 的身份引用",
                path=item_path,
            )
    return report


def validate_role_for_uns_boundary(role_obj: Any, *, path: str = "$.object") -> ValidationReport:
    """UNS 采集边界门禁：ManufacturingRole.hierarchyScope 必须企业/厂区/区域/工作中心/工作单元五级齐全。"""
    report = ValidationReport()
    if not isinstance(role_obj, dict):
        report.add_error(E_ROLE_HIERARCHY_SCOPE_INCOMPLETE, "UNS 采集边界制造角色对象必须为 JSON 对象", path=path)
        return report
    if "kind" in role_obj and role_obj.get("kind") != "ManufacturingRole":
        report.add_error(
            E_ROLE_HIERARCHY_SCOPE_INCOMPLETE,
            f"UNS 采集边界角色对象 kind 必须为 ManufacturingRole（当前 {role_obj.get('kind')!r}）",
            path=_format_path(path, "kind"),
        )
        return report

    scope = role_obj.get("hierarchyScope")
    scope_path = _format_path(path, "hierarchyScope")
    if not isinstance(scope, dict):
        report.add_error(
            E_ROLE_HIERARCHY_SCOPE_INCOMPLETE,
            "UNS 采集边界要求 hierarchyScope 五级层级齐全",
            path=scope_path,
        )
        return report

    for level in UNS_REQUIRED_HIERARCHY_LEVELS:
        if not _is_non_empty_str(scope.get(level)):
            report.add_error(
                E_ROLE_HIERARCHY_SCOPE_INCOMPLETE,
                f"UNS 采集边界要求 hierarchyScope.{level} 为非空字符串",
                path=_format_path(scope_path, level),
            )
    return report


def work_order_alias_map() -> dict[str, str]:
    """返回 WorkOrder 既有字段 -> 共享主锚点规范字段的单向别名映射副本。"""
    return dict(WORK_ORDER_ANCHOR_ALIASES)


def _is_valid_material_definition_ref(value: Any) -> bool:
    """校验共享主锚点 materialRef：必须为 kind=MaterialDefinition 的合法 IdentityRef（拒绝动态修订别名）。"""
    if not isinstance(value, dict) or value.get("kind") != "MaterialDefinition":
        return False
    if not _is_non_empty_str(value.get("id")) or not _is_non_empty_str(value.get("revision")):
        return False
    return value["revision"].strip().lower() not in DYNAMIC_REVISION_ALIASES


def to_shared_work_order_anchor(
    legacy_obj: dict[str, Any],
    *,
    material_ref: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """将既有 WorkOrder 字段确定性无损转换为共享主锚点规范字段。

    - ``targetQuantity -> plannedQty``、``adoptedBopRouteRef -> adoptedBopRef`` 直接重命名；
    - ``productCode -> materialRef`` 因类型不同（字符串编码 -> IdentityRef 对象）不得直接重命名：
      需调用方经外部映射传入合法 ``material_ref``（``kind == "MaterialDefinition"`` 且
      ``id``/``revision`` 非空，且 revision 不得为动态修订别名）；未传入且原对象缺少
      ``materialRef`` 时抛出 ``ValueError``；
    - 本函数仅做既有字段别名适配，不裁剪执行侧字段，也不补齐共享锚点其余必填项
      （完整投影归属 Wave 3 ``AnchorBundle``）；
    - 不修改入参对象；新旧字段同时存在且取值不一致时抛出 ``ValueError`` 避免歧义覆盖。
    """
    if not isinstance(legacy_obj, dict):
        raise TypeError("legacy_obj 必须为 dict")

    if material_ref is not None:
        if not _is_valid_material_definition_ref(material_ref):
            raise ValueError(
                "material_ref 必须为合法 IdentityRef：kind=='MaterialDefinition' 且 id/revision 为非空字符串，且 revision 不得为动态修订别名"
            )
        if "materialRef" in legacy_obj and legacy_obj["materialRef"] != material_ref:
            raise ValueError("原对象已存在的 materialRef 与传入的 material_ref 不一致，无法确定性转换")

    converted = copy.deepcopy(legacy_obj)
    for legacy_field, shared_field in WORK_ORDER_ANCHOR_ALIASES.items():
        if legacy_field == "productCode":
            continue
        if legacy_field not in legacy_obj:
            continue
        legacy_value = legacy_obj[legacy_field]
        if shared_field in legacy_obj and legacy_obj[shared_field] != legacy_value:
            raise ValueError(
                f"字段 {legacy_field} 与共享主锚点字段 {shared_field} 同时存在且取值不一致，无法确定性转换"
            )
        converted[shared_field] = copy.deepcopy(legacy_value)
        converted.pop(legacy_field, None)

    if material_ref is not None:
        converted["materialRef"] = copy.deepcopy(material_ref)
        converted.pop("productCode", None)
    elif "productCode" in legacy_obj and "materialRef" not in legacy_obj:
        raise ValueError(
            "productCode 为字符串业务编码，不能直接写入共享主锚点 materialRef（需要 MaterialDefinition 的 IdentityRef）；"
            "请通过外部映射提供 material_ref 参数"
        )
    elif "materialRef" in legacy_obj:
        if not _is_valid_material_definition_ref(legacy_obj["materialRef"]):
            raise ValueError(
                "原对象已有 materialRef 不是合法 IdentityRef：kind 必须为 MaterialDefinition 且 id/revision 非空"
            )
        converted.pop("productCode", None)

    return converted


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