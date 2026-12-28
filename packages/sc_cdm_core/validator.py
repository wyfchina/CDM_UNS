"""sc-cdm-core 主锚点 Schema 校验器。

只使用 JSON Schema Draft 2020-12、referencing 与标准库，不依赖仓库内
profiles/core/control_plane/adapters/ledger/pipeline 等上层模块。
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource

_SCHEMAS_DIR = Path(__file__).resolve().parent / "schemas"
_COMMON_SCHEMA_REL_PATH = "common/metadata.schema.json"
_VALIDATION_MESSAGES = {
    "required": "缺少必填字段",
    "type": "字段类型不符合要求",
    "enum": "取值不在受控枚举集合内",
    "const": "取值与固定值不一致",
    "pattern": "字段格式不满足正则约束",
    "minLength": "字段长度小于最小值",
    "maxLength": "字段长度超过最大值",
    "minItems": "数组元素数量少于最小要求",
    "maxItems": "数组元素数量超过最大限制",
    "minimum": "数值小于允许下界",
    "maximum": "数值超过允许上界",
    "exclusiveMinimum": "数值必须严格大于下界",
    "exclusiveMaximum": "数值必须严格小于上界",
    "unevaluatedProperties": "存在未在 Schema 中声明的字段",
    "additionalProperties": "存在不允许的附加字段",
    "not": "字段取值命中明确禁止项",
    "format": "字段格式不符合约束",
    "minProperties": "对象属性数量不足",
    "uniqueItems": "数组元素不允许重复",
}


@lru_cache(maxsize=1)
def _schema_bundle() -> tuple[dict[str, dict[str, Any]], Registry[Any], tuple[str, ...]]:
    docs: dict[str, dict[str, Any]] = {}
    resources: list[tuple[str, Resource[Any]]] = []
    for path in sorted(_SCHEMAS_DIR.rglob("*.schema.json")):
        rel_path = path.relative_to(_SCHEMAS_DIR).as_posix()
        doc = json.loads(path.read_text(encoding="utf-8"))
        Draft202012Validator.check_schema(doc)
        docs[rel_path] = doc
        resources.append((doc["$id"], Resource.from_contents(doc)))
    anchor_names = tuple(
        sorted(
            path.relative_to(_SCHEMAS_DIR / "anchors").name[: -len(".schema.json")]
            for path in (_SCHEMAS_DIR / "anchors").glob("*.schema.json")
        )
    )
    return docs, Registry().with_resources(resources), anchor_names


def _anchor_names() -> tuple[str, ...]:
    return _schema_bundle()[2]


@lru_cache(maxsize=64)
def _get_validator(kind: str) -> Draft202012Validator:
    docs, registry, _ = _schema_bundle()
    schema = docs[f"anchors/{kind}.schema.json"]
    return Draft202012Validator(schema, registry=registry, format_checker=FormatChecker())


def _collect_branch_property_keys(branch: dict[str, Any]) -> set[str]:
    """收集一个 allOf 分支（含嵌套 allOf）声明的全部顶层属性键。"""
    keys: set[str] = set()
    properties = branch.get("properties")
    if isinstance(properties, dict):
        keys.update(str(key) for key in properties)
    for child in branch.get("allOf") or []:
        if isinstance(child, dict):
            keys.update(_collect_branch_property_keys(child))
    return keys


@lru_cache(maxsize=64)
def _allowed_keys_cached(kind: str) -> frozenset[str]:
    docs, _, _ = _schema_bundle()
    base_entity = docs[_COMMON_SCHEMA_REL_PATH]["$defs"]["BaseEntity"]
    base_properties = base_entity.get("properties") or {}
    keys = {str(key) for key in base_properties}
    anchor_doc = docs[f"anchors/{kind}.schema.json"]
    for branch in anchor_doc.get("allOf", [])[1:]:
        if isinstance(branch, dict):
            keys.update(_collect_branch_property_keys(branch))
    return frozenset(keys)


def get_anchor_allowed_keys(kind: str) -> frozenset[str]:
    """返回 `BaseEntity.properties ∪ <Kind>.allOf[1:].properties` 的白名单键集合。"""
    if not isinstance(kind, str) or not kind:
        raise ValueError("锚点 kind 必须是非空字符串")
    if kind not in _anchor_names():
        supported = "、".join(_anchor_names())
        raise ValueError(f"未知主锚点类型：{kind!r}；支持：{supported}")
    return _allowed_keys_cached(kind)


def _format_instance_path(path: Any) -> str:
    result = "$"
    for segment in path:
        if isinstance(segment, int):
            result += f"[{segment}]"
        else:
            result += f".{segment}"
    return result


def _format_schema_error(error: Any) -> str:
    path = _format_instance_path(error.absolute_path)
    keyword = str(error.validator)
    label = _VALIDATION_MESSAGES.get(keyword, "字段校验失败")
    if keyword == "required":
        match = re.search(r"'([^']+)'", error.message)
        if match:
            return f"{path}: {label} {match.group(1)}（{keyword}）"
    if keyword == "unevaluatedProperties":
        match = re.search(r"\((.+)\)", error.message)
        if match:
            return f"{path}: {label}：{match.group(1)}（{keyword}）"
    return f"{path}: {label}（{keyword}）：{error.message}"


def validate_anchor(obj: dict[str, Any], kind: str | None = None) -> list[str]:
    """校验单个主锚点对象，返回中文错误列表；空列表表示通过。"""
    if not isinstance(obj, dict):
        return ["锚点对象必须是 JSON 对象（dict）"]
    resolved_kind = kind if kind is not None else obj.get("kind")
    if not isinstance(resolved_kind, str) or not resolved_kind:
        return ["无法确定主锚点 kind：请显式传入 kind 或提供非空字符串字段 kind"]
    if resolved_kind not in _anchor_names():
        supported = "、".join(_anchor_names())
        return [f"未知主锚点类型：{resolved_kind!r}；支持：{supported}"]

    errors: list[str] = []
    if "kind" in obj and obj.get("kind") != resolved_kind:
        errors.append(
            f"$.kind: 与期望锚点类型不一致（期望 {resolved_kind!r}，实际 {obj.get('kind')!r}）"
        )
    schema_errors = sorted(
        _get_validator(resolved_kind).iter_errors(obj),
        key=lambda item: (list(item.absolute_path), str(item.validator), str(item.message)),
    )
    for error in schema_errors:
        if (
            error.validator == "const"
            and list(error.absolute_path) == ["kind"]
            and "kind" in obj
            and obj.get("kind") != resolved_kind
        ):
            continue
        errors.append(_format_schema_error(error))
    return errors


def validate_anchor_bundle(anchors: dict[str, list[dict[str, Any]]]) -> list[str]:
    """批量校验主锚点集合，并检查重复的 `(kind, id, revision)` 身份三元组。"""
    if not isinstance(anchors, dict):
        return ["主锚点集合必须是 dict：{锚点类型: [锚点对象, ...]}"]
    errors: list[str] = []
    seen: dict[tuple[str, str, str], str] = {}
    for kind_key, items in anchors.items():
        if not isinstance(items, list):
            errors.append(f"anchors.{kind_key}: 锚点列表必须是数组")
            continue
        for index, obj in enumerate(items):
            location = f"anchors.{kind_key}[{index}]"
            if not isinstance(obj, dict):
                errors.append(f"{location}: 锚点对象必须是 JSON 对象（dict）")
                continue
            kind_for_validation = kind_key if isinstance(kind_key, str) else None
            errors.extend(f"{location}: {message}" for message in validate_anchor(obj, kind_for_validation))
            declared_kind = obj.get("kind")
            identity = (
                declared_kind if isinstance(declared_kind, str) and declared_kind else str(kind_key),
                obj.get("id"),
                obj.get("revision"),
            )
            if all(isinstance(part, str) and part for part in identity):
                triple = (identity[0], identity[1], identity[2])
                if triple in seen:
                    errors.append(
                        f"{location}: 重复的主锚点身份 "
                        f"(kind={triple[0]!r}, id={triple[1]!r}, revision={triple[2]!r})，"
                        f"首次出现于 {seen[triple]}"
                    )
                else:
                    seen[triple] = location
    return errors