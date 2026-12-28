"""sc-cdm-core 双向命名空间防渗漏扫描器。

纯函数实现，仅依赖包内校验器与标准库；不导入仓库上层业务模块。
"""

from __future__ import annotations

from typing import Any

from .validator import get_anchor_allowed_keys

ANCHOR_FORBIDDEN_KEY_PREFIXES: tuple[str, ...] = (
    "canvas_",
    "svg_",
    "dxf_",
    "wmf_",
    "pos_",
    "heatmap_",
    "color_",
    "solver_",
    "pareto_",
    "simio_",
    "plantsim_",
    "anylogic_",
    "alx_",
    "vsm_",
    "vsm4_",
    "vc_",
    "plc_",
    "opcua_",
    "mqtt_",
    "blender_",
    "gltf_",
    "usd_",
    "conceptual_",
    "draft_",
    "planning_",
    "scenario_",
)

AUTHORITY_KEY_OWNER: dict[str, str] = {
    "engineeringUnit": "DataPointDefinition",
    "calibrationStatus": "PhysicalAsset",
    "calibrationValidUntil": "PhysicalAsset",
    "protocolAddress": "PointBinding",
    "lowerLimit": "ProcessStandard",
    "upperLimit": "ProcessStandard",
    "targetValue": "ProcessStandard",
}

ALLOWED_VIEW_DOMAINS: frozenset[str] = frozenset(
    {
        "network_gis_cost",
        "layout_2d",
        "heatmap_viz",
        "solver_opt",
        "planning_scenario",
        "vsm_canvas",
        "vsm4_info",
        "field_evidence",
        "des_schedule_control",
        "vc_3d",
        "io_uns",
        "ot_binding_quality",
    }
)
# 兼容别名，便于调用方以“域名集合”语义导入。
DOMAIN_VIEW_DOMAINS = ALLOWED_VIEW_DOMAINS

# 各专业视图可合法使用的工具/领域前缀；不属于本视图域的前缀键视为串味。
VIEW_DOMAIN_ALLOWED_PREFIXES: dict[str, tuple[str, ...]] = {
    "network_gis_cost": ("canvas_", "svg_", "dxf_", "wmf_", "pos_", "color_"),
    "layout_2d": ("canvas_", "svg_", "dxf_", "wmf_", "pos_", "heatmap_", "color_"),
    "heatmap_viz": ("heatmap_", "canvas_", "svg_", "pos_", "color_"),
    "solver_opt": ("solver_", "pareto_", "canvas_", "color_"),
    "planning_scenario": (
        "planning_",
        "scenario_",
        "solver_",
        "pareto_",
        "conceptual_",
        "draft_",
    ),
    "vsm_canvas": ("vsm_", "vsm4_", "canvas_", "svg_", "pos_", "color_"),
    "vsm4_info": ("vsm4_", "vsm_", "canvas_", "svg_", "color_"),
    "field_evidence": ("pos_", "canvas_", "svg_", "color_"),
    "des_schedule_control": (
        "simio_",
        "plantsim_",
        "anylogic_",
        "alx_",
        "solver_",
        "pareto_",
        "canvas_",
        "color_",
    ),
    "vc_3d": ("vc_", "blender_", "gltf_", "usd_", "color_", "pos_"),
    "io_uns": ("plc_", "opcua_", "mqtt_", "color_"),
    "ot_binding_quality": ("plc_", "opcua_", "mqtt_", "pos_", "color_"),
}

# 共享标准中明确的专业专属键（不依赖下划线前缀时也能识别跨专业串味）。
_VIEW_EXCLUSIVE_KEYS: dict[str, str] = {
    "vcCatalogAsset": "vc_3d",
    "vcRole": "vc_3d",
    "substitutionType": "vc_3d",
    "resetPose": "vc_3d",
    "frameMap": "vc_3d",
    "signalBindings": "io_uns",
    "faultModes": "io_uns",
    "packmlStates": "io_uns",
    "timeClosureBoundary": "des_schedule_control",
    "bufferCapacity": "des_schedule_control",
    "mtbfSec": "des_schedule_control",
    "mttrSec": "des_schedule_control",
}

_VIEW_RECORD_LIST_KEYS = ("records", "items", "entries", "rows", "objects")
_ASSUMPTION_RECORD_LIST_KEYS = ("assumptions", "records", "items", "entries", "rows", "objects")


def _match_forbidden_prefix(key: str) -> str | None:
    for prefix in ANCHOR_FORBIDDEN_KEY_PREFIXES:
        if key.startswith(prefix):
            return prefix
    return None


def _iter_nested_keys(value: Any, path: str) -> list[tuple[str, str]]:
    """递归收集除根对象顶层外的嵌套对象/数组元素键及其路径。"""
    found: list[tuple[str, str]] = []
    if isinstance(value, dict):
        for key, child in value.items():
            child_path = f"{path}.{key}" if path else str(key)
            # 根对象顶层键由 scan_anchor_leakage 的顶层循环单独检查，避免重复报错。
            if path:
                found.append((child_path, str(key)))
            found.extend(_iter_nested_keys(child, child_path))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            found.extend(_iter_nested_keys(child, f"{path}[{index}]"))
    return found


def scan_anchor_leakage(
    obj: dict[str, Any],
    *,
    allowed_keys: frozenset[str] | None = None,
) -> list[str]:
    """扫描主锚点夹带未声明键、禁用前缀键或非本域权威键，返回中文错误列表。"""
    if not isinstance(obj, dict):
        return ["主锚点对象必须是 JSON 对象（dict）"]
    errors: list[str] = []
    kind = obj.get("kind")
    allowed: frozenset[str] | None = allowed_keys
    if allowed is None:
        if not isinstance(kind, str) or not kind:
            errors.append("主锚点缺少非空字符串字段 kind，无法计算字段白名单")
        else:
            try:
                allowed = get_anchor_allowed_keys(kind)
            except ValueError as exc:
                errors.append(str(exc))

    for key in obj:
        key_name = str(key)
        path = f"$.{key_name}"
        forbidden_prefix = _match_forbidden_prefix(key_name)
        if forbidden_prefix is not None:
            errors.append(f"{path}: 主锚点禁止夹带工具/假设前缀字段（禁用前缀 {forbidden_prefix!r}）")
            continue
        owner = AUTHORITY_KEY_OWNER.get(key_name)
        if owner is not None and owner != kind:
            errors.append(f"{path}: 非本域权威属性，归属 {owner}，禁止在 {kind!s} 中重复定义")
            continue
        if allowed is not None and key_name not in allowed:
            errors.append(f"{path}: 未在 {kind!s} Schema 中声明的字段（违反白名单封口）")

    # 嵌套字段同样不得夹带主锚点禁用前缀（顶层已检查，避免重复报告）。
    for path, key_name in _iter_nested_keys(obj, ""):
        forbidden_prefix = _match_forbidden_prefix(key_name)
        if forbidden_prefix is not None:
            nested_path = path if path.startswith("$") else f"$.{path}"
            errors.append(
                f"{nested_path}: 主锚点嵌套字段禁止夹带工具/假设前缀（禁用前缀 {forbidden_prefix!r}）"
            )
    return errors


def _extract_records(
    doc: Any,
    list_keys: tuple[str, ...],
) -> tuple[list[Any], list[str]]:
    if isinstance(doc, list):
        return doc, []
    if not isinstance(doc, dict):
        return [], ["文档必须是 JSON 对象（dict）"]
    for key in list_keys:
        if key in doc:
            value = doc[key]
            if not isinstance(value, list):
                return [], [f"$.{key}: 记录列表必须是数组"]
            return value, []
    if "targetRef" in doc or "authorityStatus" in doc:
        return [doc], []
    return [], [f"文档缺少记录数组（支持键：{'、'.join(list_keys)}）"]


def _view_key_errors(
    key_path: str,
    key_name: str,
    domain: Any,
    allowed_prefixes: tuple[str, ...],
) -> list[str]:
    """检查单个视图字段键是否重定义权威属性或跨域串味。"""
    if key_name in AUTHORITY_KEY_OWNER:
        owner = AUTHORITY_KEY_OWNER[key_name]
        return [f"{key_path}: 专业视图禁止重定义上游权威属性 {key_name}（归属 {owner}）"]
    forbidden_prefix = _match_forbidden_prefix(key_name)
    if forbidden_prefix is not None and not any(
        key_name.startswith(prefix) for prefix in allowed_prefixes
    ):
        return [
            f"{key_path}: 视图域 {domain!r} 禁止夹带其他专业前缀键 {key_name!r}（前缀 {forbidden_prefix!r}）"
        ]
    exclusive_owner = _VIEW_EXCLUSIVE_KEYS.get(key_name)
    if exclusive_owner is not None and exclusive_owner != domain:
        return [f"{key_path}: 视图域 {domain!r} 禁止夹带 {exclusive_owner} 专属字段 {key_name!r}"]
    return []


def _scan_view_keys(
    value: Any,
    location: str,
    domain: Any,
    allowed_prefixes: tuple[str, ...],
) -> list[str]:
    errors: list[str] = []
    for key_path, key_name in _iter_all_keys(value, location):
        errors.extend(_view_key_errors(key_path, key_name, domain, allowed_prefixes))
    return errors


def _validate_view_target_ref(
    record: dict[str, Any],
    location: str,
    anchor_set: set[tuple[str, str, str]],
    *,
    geometry: bool = False,
) -> list[str]:
    target_ref = record.get("targetRef")
    if not isinstance(target_ref, dict):
        if geometry:
            return [
                f"{location}.targetRef: 布局几何 placement 缺少对象形式的 targetRef 几何引用 {{kind, id, revision}}"
            ]
        return [f"{location}.targetRef: 缺少对象形式的 targetRef {{kind, id, revision}}"]
    errors: list[str] = []
    triple = (
        target_ref.get("kind"),
        target_ref.get("id"),
        target_ref.get("revision"),
    )
    malformed = [
        name
        for name in ("kind", "id", "revision")
        if not isinstance(target_ref.get(name), str) or not target_ref.get(name)
    ]
    if malformed:
        errors.append(f"{location}.targetRef: 缺少或非法字段 {', '.join(malformed)}")
    elif triple not in anchor_set:
        errors.append(f"{location}.targetRef: 引用了未登记的主锚点 {triple}")
    return errors


def scan_domain_view_leakage(
    view_doc: dict[str, Any],
    anchor_index: set[tuple[str, str, str]],
) -> list[str]:
    """扫描专业外挂视图：域名合法、单向锚点引用、权威属性与跨域前缀隔离。

    常规视图按 `records/items/...` 记录数组校验；`layout_2d` 原生几何视图在
    不含标准记录数组键且包含 `placements` 时，按几何结构直接校验每条 placement。
    """
    if not isinstance(view_doc, dict):
        return ["外挂视图文档必须是 JSON 对象（dict）"]
    errors: list[str] = []
    domain = view_doc.get("viewDomain")
    valid_domain = isinstance(domain, str) and domain in ALLOWED_VIEW_DOMAINS
    if not valid_domain:
        supported = "、".join(sorted(ALLOWED_VIEW_DOMAINS))
        errors.append(f"$.viewDomain: 非法视图域名 {domain!r}；允许集合：{supported}")

    anchor_set = set(anchor_index) if anchor_index is not None else set()
    allowed_prefixes = (
        VIEW_DOMAIN_ALLOWED_PREFIXES.get(domain, ()) if isinstance(domain, str) else ()
    )
    has_record_list_key = any(key in view_doc for key in _VIEW_RECORD_LIST_KEYS)

    # layout_2d 原生几何结构：无 records/items/... 列表键但含 placements 数组。
    if domain == "layout_2d" and not has_record_list_key and "placements" in view_doc:
        placements = view_doc.get("placements")
        if not isinstance(placements, list):
            errors.append("$.placements: 布局几何 placements 必须是数组")
            placement_items: list[Any] = []
        else:
            placement_items = placements
        for index, placement in enumerate(placement_items):
            location = f"layout2dGeometry.placements[{index}]"
            if not isinstance(placement, dict):
                errors.append(f"{location}: 布局几何 placement 必须是 JSON 对象（dict）")
                continue
            errors.extend(
                _validate_view_target_ref(placement, location, anchor_set, geometry=True)
            )
            errors.extend(_scan_view_keys(placement, location, domain, allowed_prefixes))

        # 同时扫描几何结构顶层键及 coordinateSystem/floorBoundary/obstacles/
        # aisleGraph/flowOverrides 等子树，拦截权威属性与跨专业非法前缀。
        for key, value in view_doc.items():
            key_name = str(key)
            if key_name in {"viewDomain", "placements"}:
                continue
            key_path = f"$.{key_name}"
            errors.extend(_view_key_errors(key_path, key_name, domain, allowed_prefixes))
            errors.extend(_scan_view_keys(value, key_path, domain, allowed_prefixes))
        return errors

    records, record_errors = _extract_records(view_doc, _VIEW_RECORD_LIST_KEYS)
    errors.extend(record_errors)
    for index, record in enumerate(records):
        location = f"views.{domain if isinstance(domain, str) else '?'}[{index}]"
        if not isinstance(record, dict):
            errors.append(f"{location}: 视图记录必须是 JSON 对象（dict）")
            continue
        errors.extend(_validate_view_target_ref(record, location, anchor_set))
        errors.extend(_scan_view_keys(record, location, domain, allowed_prefixes))
    return errors


def _iter_all_keys(value: Any, location: str) -> list[tuple[str, str]]:
    """递归收集记录内所有键（含目标记录顶层），供权威键与跨专业键扫描。"""
    found: list[tuple[str, str]] = []
    if isinstance(value, dict):
        for key, child in value.items():
            key_path = f"{location}.{key}"
            found.append((key_path, str(key)))
            found.extend(_iter_all_keys(child, key_path))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            found.extend(_iter_all_keys(child, f"{location}[{index}]"))
    return found


def scan_assumptions(assumptions_doc: dict[str, Any]) -> list[str]:
    """校验未批准假设记录必须全部为 `authorityStatus == "candidate_not_approved"`。"""
    if not isinstance(assumptions_doc, (dict, list)):
        return ["假设文档必须是 JSON 对象（dict）或记录数组"]
    errors: list[str] = []
    if isinstance(assumptions_doc, dict) and "authorityStatus" in assumptions_doc:
        top_status = assumptions_doc.get("authorityStatus")
        if top_status != "candidate_not_approved":
            errors.append(
                "$.authorityStatus: 未批准假设文档的 authorityStatus 必须为 "
                f"'candidate_not_approved'，实际为 {top_status!r}"
            )
    records, record_errors = _extract_records(assumptions_doc, _ASSUMPTION_RECORD_LIST_KEYS)
    errors.extend(record_errors)
    for index, record in enumerate(records):
        if not isinstance(record, dict):
            errors.append(f"assumptions[{index}]: 假设记录必须是 JSON 对象（dict）")
            continue
        status = record.get("authorityStatus")
        if status != "candidate_not_approved":
            record_id = record.get("assumptionId") or record.get("id") or index
            errors.append(
                f"assumptions[{index}] (id={record_id!r}): 未批准假设必须声明 "
                f"authorityStatus == 'candidate_not_approved'，实际为 {status!r}"
            )
    return errors