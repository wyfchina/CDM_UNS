"""规范身份（kind + id + revision）与外部版本隔离校验。

落实核心治理红线：
1. 所有内部对象引用强制使用非空字符串 kind + id + revision；
2. 禁止数字类型冒充 revision、禁止 latest/current 等动态别名、禁止以 version 冒充 revision；
3. externalVersion 若存在必须与 mappingRef 成对提供，与内部 revision 严格分离。
"""

from __future__ import annotations

import re
from typing import Any

from core.errors import (
    E_ID_DYNAMIC_ALIAS,
    E_ID_INVALID_ID,
    E_ID_INVALID_KIND,
    E_ID_MISSING,
    E_ID_MISSING_MAPPING_REF,
    E_ID_NOT_OBJECT,
    E_ID_REVISION_TYPE,
    E_ID_VERSION_CONFUSION,
)
from core.report import ValidationReport

DYNAMIC_REVISION_ALIASES = frozenset(
    {
        "latest",
        "current",
        "head",
        "newest",
        "default",
        "draft-latest",
        "main",
    }
)

_PASCAL_CASE_RE = re.compile(r"^[A-Z][A-Za-z0-9]{1,63}$")
_ID_ALLOWED_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_REVISION_SEMVER_RE = re.compile(r"^[vV]?(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:[-_]?([A-Za-z0-9.-]+))?$")
_REVISION_PREFIX_NUM_RE = re.compile(r"^[A-Za-z]+[-_]?(\d+)$")


def validate_identity(
    obj: Any,
    path: str = "$",
    *,
    require_mapping_for_external: bool = True,
) -> ValidationReport:
    """校验规范身份三元组（kind + id + revision）及外部版本隔离字段。"""
    report = ValidationReport()
    if not isinstance(obj, dict):
        report.add_error(E_ID_NOT_OBJECT, "规范身份对象必须是 JSON 对象", path=path)
        return report

    # 禁止直接用 version 字段冒充 revision
    if "version" in obj and "revision" not in obj:
        report.add_error(
            E_ID_VERSION_CONFUSION,
            "禁止用 version 字段替代内部规范字段 revision",
            path=f"{path}.version",
        )

    kind = obj.get("kind")
    obj_id = obj.get("id")
    revision = obj.get("revision")

    if not isinstance(kind, str) or not kind.strip():
        report.add_error(E_ID_MISSING, "缺少非空字符串字段 kind", path=f"{path}.kind")
    elif not _PASCAL_CASE_RE.match(kind):
        report.add_error(
            E_ID_INVALID_KIND,
            f"kind 必须符合 PascalCase（2–64 字符），当前为 {kind!r}",
            path=f"{path}.kind",
        )

    if not isinstance(obj_id, str) or not obj_id.strip():
        report.add_error(E_ID_MISSING, "缺少非空字符串字段 id", path=f"{path}.id")
    elif not _ID_ALLOWED_RE.match(obj_id):
        report.add_error(
            E_ID_INVALID_ID,
            f"id 格式非法或超过 128 字符，禁止空格与特殊控制符：{obj_id!r}",
            path=f"{path}.id",
        )

    if "revision" not in obj or obj.get("revision") is None:
        report.add_error(E_ID_MISSING, "缺少必填字段 revision", path=f"{path}.revision")
    elif isinstance(revision, bool) or not isinstance(revision, str):
        report.add_error(
            E_ID_REVISION_TYPE,
            f"revision 必须为字符串类型，禁止数字或布尔值：{type(revision).__name__}",
            path=f"{path}.revision",
        )
    elif not revision.strip():
        report.add_error(E_ID_MISSING, "revision 不能为空字符串", path=f"{path}.revision")
    elif revision.strip().lower() in DYNAMIC_REVISION_ALIASES:
        report.add_error(
            E_ID_DYNAMIC_ALIAS,
            f"revision 禁止使用动态别名 {revision!r}",
            path=f"{path}.revision",
        )

    # 外部版本隔离校验：externalVersion 必须与 mappingRef 配对出现
    ext_ver = obj.get("externalVersion")
    mapping_ref = obj.get("mappingRef")
    if ext_ver is not None:
        if not isinstance(ext_ver, str) or not ext_ver.strip():
            report.add_error(
                E_ID_INVALID_ID,
                "externalVersion 若提供则必须为非空字符串",
                path=f"{path}.externalVersion",
            )
        elif require_mapping_for_external and (not isinstance(mapping_ref, str) or not mapping_ref.strip()):
            report.add_error(
                E_ID_MISSING_MAPPING_REF,
                "存在 externalVersion 时必须同时提供非空 mappingRef 映射规则引用",
                path=f"{path}.mappingRef",
            )

    return report


def parse_revision_key(revision: str) -> tuple[int, tuple[int, ...], str]:
    """将修订号解析为确定性可比较元组，用于 T02 迟到旧修订判定。

    支持形态：
    - 语义化或数字修订：'1', '1.0.0', 'v2.1.0', '2026.12'
    - 前缀编号修订：'rev-001', 'R2', 'r03'
    - 其他字符串：退回词法序兜底
    """
    raw = revision.strip()
    match_prefix = _REVISION_PREFIX_NUM_RE.match(raw)
    if match_prefix:
        return (1, (int(match_prefix.group(1)),), raw)

    match_semver = _REVISION_SEMVER_RE.match(raw)
    if match_semver:
        parts = tuple(int(p) for p in match_semver.groups()[:3] if p is not None)
        suffix = match_semver.group(4) or ""
        return (2, parts, suffix)

    return (0, (), raw)


def compare_revisions(rev_a: str, rev_b: str) -> int:
    """比较两个修订号：rev_a < rev_b 返回 -1，相等返回 0，rev_a > rev_b 返回 1。"""
    if rev_a == rev_b:
        return 0
    key_a = parse_revision_key(rev_a)
    key_b = parse_revision_key(rev_b)
    if key_a[0] == key_b[0]:
        if key_a < key_b:
            return -1
        if key_a > key_b:
            return 1
        return 0
    # 若格式族不同，按字符串比较并优先保证常见 rev-N / 数字可比
    return -1 if rev_a < rev_b else 1
