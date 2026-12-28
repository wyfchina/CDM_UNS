"""外部工具来源枚举到 sc-cdm-core 治理口径的纯函数映射。

所有映射必须显式登记；未知系统或未知枚举一律抛出 ValueError，
严禁静默回退为 production / approved。
"""

from __future__ import annotations

from typing import Final

OriginTuple = tuple[str, str]

# 每个外部工具的原始来源值 -> (DataOrigin, AuthorityStatus)
_ORIGIN_MAP: Final[dict[str, dict[str, OriginTuple]]] = {
    "vsmtool": {
        "system_export": ("production", "candidate_not_approved"),
        "stopwatch": ("production", "field_verified"),
        "estimate": ("simulation", "candidate_not_approved"),
    },
}


def map_external_origin(
    system: str,
    raw_value: str,
    connector_approved: bool = False,
) -> OriginTuple:
    """将外部工具的来源枚举映射为标准 `(dataOrigin, authorityStatus)`。

    示例：
    - `VSMTool` + `system_export` -> `("production", "candidate_not_approved")`
    - `VSMTool` + `system_export` + `connector_approved=True` -> `("production", "approved")`
    - `VSMTool` + `stopwatch` -> `("production", "field_verified")`
    - `VSMTool` + `estimate` -> `("simulation", "candidate_not_approved")`

    未知系统、未知枚举或非字符串输入直接抛出 ValueError。
    仅当 `connector_approved is True` 且来源为 `VSMTool/system_export` 时，
    才允许返回已批准权威态，不得静默降级来源信任防线。
    """
    if not isinstance(system, str) or not isinstance(raw_value, str):
        raise ValueError("system 与 raw_value 必须为字符串")
    normalized_system = system.strip().lower().replace("-", "").replace("_", "")
    normalized_value = raw_value.strip().lower()
    if not normalized_system or not normalized_value:
        raise ValueError("system 与 raw_value 不能为空")
    mappings = _ORIGIN_MAP.get(normalized_system)
    if mappings is None:
        supported = "、".join(sorted(_ORIGIN_MAP))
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