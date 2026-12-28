"""ISA-88 设备内部模块层级（PhysicalAsset 树形结构）纯规则模块。

本模块只依赖 Python 标准库、``core.identity`` 与 ``core.report``，不导入
profiles、ledger、pipeline、adapters、control_plane 等上层模块。

暂存错误码（待 W2-04 统一迁入 ``core/errors.py``）：
- E_ASSET_HIERARCHY_CYCLE
- E_ASSET_HIERARCHY_INVALID_PARENT
- E_ASSET_HIERARCHY_LEVEL_ORDER
- E_ASSET_HIERARCHY_MISSING_PARENT
"""

from __future__ import annotations

from collections import deque
from typing import Any

from core.identity import DYNAMIC_REVISION_ALIASES
from core.report import ValidationReport

# 暂存错误码：W2-04 统一迁入 core/errors.py 前先在本模块顶部固定。
E_ASSET_HIERARCHY_CYCLE = "E_ASSET_HIERARCHY_CYCLE"
E_ASSET_HIERARCHY_INVALID_PARENT = "E_ASSET_HIERARCHY_INVALID_PARENT"
E_ASSET_HIERARCHY_LEVEL_ORDER = "E_ASSET_HIERARCHY_LEVEL_ORDER"
E_ASSET_HIERARCHY_MISSING_PARENT = "E_ASSET_HIERARCHY_MISSING_PARENT"

ISA88_LEVEL_ORDER: dict[str, int] = {
    "process_cell": 0,
    "unit": 1,
    "equipment_module": 2,
    "control_module": 3,
}

_PHYSICAL_ASSET_KIND = "PhysicalAsset"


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


def _asset_identity(asset: dict[str, Any]) -> tuple[str, str, str] | None:
    kind = asset.get("kind", _PHYSICAL_ASSET_KIND)
    asset_id = asset.get("id")
    revision = asset.get("revision")
    if not all(_is_non_empty_str(part) for part in (kind, asset_id, revision)):
        return None
    return (kind, asset_id, revision)


def _ref_identity(ref: Any) -> tuple[str, str, str] | None:
    if not isinstance(ref, dict):
        return None
    kind = ref.get("kind", _PHYSICAL_ASSET_KIND)
    ref_id = ref.get("id")
    revision = ref.get("revision")
    if not all(_is_non_empty_str(part) for part in (kind, ref_id, revision)):
        return None
    return (kind, ref_id, revision)


def _index_assets(assets: Any) -> dict[tuple[str, str, str], dict[str, Any]]:
    indexed: dict[tuple[str, str, str], dict[str, Any]] = {}
    if not isinstance(assets, list):
        return indexed
    for asset in assets:
        if not isinstance(asset, dict):
            continue
        identity = _asset_identity(asset)
        if identity is not None and identity not in indexed:
            indexed[identity] = asset
    return indexed


def validate_asset_hierarchy(
    assets: list[dict[str, Any]],
    *,
    require_parent_present: bool = True,
) -> ValidationReport:
    """校验 PhysicalAsset 设备层级树（自环、多跳环、父引用合法性、层级顺序与悬空父引用）。"""
    report = ValidationReport()
    if not isinstance(assets, list):
        report.add_error(
            E_ASSET_HIERARCHY_INVALID_PARENT,
            "assets 必须为 PhysicalAsset 对象列表",
            path="$.assets",
        )
        return report

    assets_by_identity: dict[tuple[str, str, str], dict[str, Any]] = {}
    index_by_identity: dict[tuple[str, str, str], int] = {}
    entries: list[tuple[int, dict[str, Any], tuple[str, str, str]]] = []

    for index, asset in enumerate(assets):
        item_path = _format_path("$.assets", index)
        if not isinstance(asset, dict):
            report.add_error(
                E_ASSET_HIERARCHY_INVALID_PARENT,
                "设备层级资产项必须为 JSON 对象",
                path=item_path,
            )
            continue
        if "kind" in asset and asset.get("kind") != _PHYSICAL_ASSET_KIND:
            report.add_error(
                E_ASSET_HIERARCHY_INVALID_PARENT,
                f"设备层级资产 kind 必须为 'PhysicalAsset'，当前为 {asset.get('kind')!r}",
                path=_format_path(item_path, "kind"),
            )
            continue
        identity = _asset_identity(asset)
        if identity is None:
            report.add_error(
                E_ASSET_HIERARCHY_INVALID_PARENT,
                "设备层级资产缺少合法的非空 kind/id/revision 身份字段",
                path=item_path,
            )
            continue
        if identity not in assets_by_identity:
            assets_by_identity[identity] = asset
            index_by_identity[identity] = index
        entries.append((index, asset, identity))

    parent_edges: dict[tuple[str, str, str], tuple[str, str, str]] = {}

    for index, asset, identity in entries:
        item_path = _format_path("$.assets", index)
        if "isa88Level" in asset and asset.get("isa88Level") not in ISA88_LEVEL_ORDER:
            report.add_error(
                E_ASSET_HIERARCHY_LEVEL_ORDER,
                "isa88Level 必须为 process_cell/unit/equipment_module/control_module 之一，"
                f"当前为 {asset.get('isa88Level')!r}",
                path=_format_path(item_path, "isa88Level"),
            )

        if "parentAssetRef" not in asset:
            continue
        parent_ref = asset.get("parentAssetRef")
        parent_ref_path = _format_path(item_path, "parentAssetRef")
        if not isinstance(parent_ref, dict):
            report.add_error(
                E_ASSET_HIERARCHY_INVALID_PARENT,
                "parentAssetRef 必须为对象形式的 IdentityRef {kind, id, revision}",
                path=parent_ref_path,
            )
            continue

        ref_valid = True
        parent_kind = parent_ref.get("kind")
        if parent_kind != _PHYSICAL_ASSET_KIND:
            report.add_error(
                E_ASSET_HIERARCHY_INVALID_PARENT,
                f"parentAssetRef.kind 必须为 'PhysicalAsset'，当前为 {parent_kind!r}",
                path=_format_path(parent_ref_path, "kind"),
            )
            ref_valid = False

        parent_id = parent_ref.get("id")
        if not _is_non_empty_str(parent_id):
            report.add_error(
                E_ASSET_HIERARCHY_INVALID_PARENT,
                "parentAssetRef.id 必须为非空字符串",
                path=_format_path(parent_ref_path, "id"),
            )
            ref_valid = False

        parent_revision = parent_ref.get("revision")
        if not _is_non_empty_str(parent_revision):
            report.add_error(
                E_ASSET_HIERARCHY_INVALID_PARENT,
                "parentAssetRef.revision 必须为非空字符串",
                path=_format_path(parent_ref_path, "revision"),
            )
            ref_valid = False
        elif parent_revision.strip().lower() in DYNAMIC_REVISION_ALIASES:
            report.add_error(
                E_ASSET_HIERARCHY_INVALID_PARENT,
                f"parentAssetRef.revision 禁止使用动态修订别名 {parent_revision!r}",
                path=_format_path(parent_ref_path, "revision"),
            )
            ref_valid = False

        if not ref_valid:
            continue

        # 自环：完整身份相同或同 id 指向自身均拒绝。
        if parent_id == identity[1]:
            report.add_error(
                E_ASSET_HIERARCHY_CYCLE,
                f"PhysicalAsset {identity[1]!r} 的 parentAssetRef 指向自身（自环）",
                path=parent_ref_path,
            )
            continue

        parent_identity = (_PHYSICAL_ASSET_KIND, parent_id, parent_revision)
        parent_asset = assets_by_identity.get(parent_identity)
        if parent_asset is None:
            if require_parent_present:
                report.add_error(
                    E_ASSET_HIERARCHY_MISSING_PARENT,
                    f"parentAssetRef 指向不存在的上级 PhysicalAsset {parent_identity!r}",
                    path=parent_ref_path,
                )
            continue

        child_level = asset.get("isa88Level")
        parent_level = parent_asset.get("isa88Level")
        if (
            "isa88Level" in asset
            and "isa88Level" in parent_asset
            and child_level in ISA88_LEVEL_ORDER
            and parent_level in ISA88_LEVEL_ORDER
            and not (ISA88_LEVEL_ORDER[parent_level] < ISA88_LEVEL_ORDER[child_level])
        ):
            report.add_error(
                E_ASSET_HIERARCHY_LEVEL_ORDER,
                f"父级 isa88Level {parent_level!r} 必须严格高于子级 {child_level!r}"
                "（禁止同级挂接或层级倒挂）",
                path=_format_path(item_path, "isa88Level"),
            )

        parent_edges[identity] = parent_identity

    # 多跳环：在有效父指针构成的有向单出度图上做确定性 DFS，每个环只报 1 条错误。
    state: dict[tuple[str, str, str], int] = {}
    for _, _, identity in entries:
        if state.get(identity, 0) != 0:
            continue
        path_identities: list[tuple[str, str, str]] = []
        positions: dict[tuple[str, str, str], int] = {}
        current: tuple[str, str, str] | None = identity
        while current is not None and state.get(current, 0) == 0:
            state[current] = 1
            positions[current] = len(path_identities)
            path_identities.append(current)
            current = parent_edges.get(current)
        if current is not None and state.get(current) == 1 and current in positions:
            cycle_nodes = path_identities[positions[current] :] + [current]
            cycle_index = index_by_identity.get(current, 0)
            cycle_label = " -> ".join(f"{node[1]}@{node[2]}" for node in cycle_nodes)
            report.add_error(
                E_ASSET_HIERARCHY_CYCLE,
                f"检测到 PhysicalAsset 多跳层级环：{cycle_label}",
                path=_format_path("$.assets", cycle_index, "parentAssetRef"),
            )
        for node in path_identities:
            state[node] = 2

    return report


def get_asset_ancestors(
    assets: list[dict[str, Any]],
    asset_ref: dict[str, Any],
) -> list[dict[str, Any]]:
    """返回自近到远的上级资产链；未找到起始资产时返回空列表，遇环抛 ValueError。"""
    assets_by_identity = _index_assets(assets)
    start_identity = _ref_identity(asset_ref)
    if start_identity is None:
        return []
    current = assets_by_identity.get(start_identity)
    if current is None:
        return []

    ancestors: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = {start_identity}
    current_identity = start_identity
    while True:
        parent_ref = current.get("parentAssetRef")
        if parent_ref is None or not isinstance(parent_ref, dict):
            break
        if parent_ref.get("id") == current_identity[1]:
            raise ValueError(
                f"检测到 PhysicalAsset 设备层级环（自环）：{current_identity[1]!r}"
            )
        parent_identity = _ref_identity(parent_ref)
        if parent_identity is None:
            break
        parent = assets_by_identity.get(parent_identity)
        if parent is None:
            break
        if parent_identity in seen:
            raise ValueError(f"检测到 PhysicalAsset 设备层级环：{parent_identity!r}")
        ancestors.append(parent)
        seen.add(parent_identity)
        current = parent
        current_identity = parent_identity
    return ancestors


def get_asset_descendants(
    assets: list[dict[str, Any]],
    asset_ref: dict[str, Any],
) -> list[dict[str, Any]]:
    """返回全部下属子资产（广度优先、按输入顺序确定性排序）；未找到起始资产时返回空列表，遇环抛 ValueError。"""
    assets_by_identity = _index_assets(assets)
    start_identity = _ref_identity(asset_ref)
    if start_identity is None or start_identity not in assets_by_identity:
        return []

    children_by_parent: dict[
        tuple[str, str, str], list[tuple[tuple[str, str, str], dict[str, Any]]]
    ] = {}
    if isinstance(assets, list):
        for asset in assets:
            if not isinstance(asset, dict):
                continue
            identity = _asset_identity(asset)
            if identity is None:
                continue
            parent_ref = asset.get("parentAssetRef")
            if not isinstance(parent_ref, dict):
                continue
            parent_identity = _ref_identity(parent_ref)
            if parent_identity is None:
                continue
            children_by_parent.setdefault(parent_identity, []).append((identity, asset))

    descendants: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = {start_identity}
    queue: deque[tuple[tuple[str, str, str], dict[str, Any]]] = deque()

    def _enqueue_children(parent_identity: tuple[str, str, str]) -> None:
        for child_identity, child in children_by_parent.get(parent_identity, []):
            if child_identity in seen:
                raise ValueError(
                    f"检测到 PhysicalAsset 设备层级环：{child_identity!r}"
                )
            seen.add(child_identity)
            queue.append((child_identity, child))

    _enqueue_children(start_identity)
    while queue:
        identity, asset = queue.popleft()
        descendants.append(asset)
        _enqueue_children(identity)
    return descendants
