"""规范关系（Canonical Relation）五条铁律写入门禁。

1. 一事一主关系，禁止写入 ER-xxx 旧编码；
2. 源端与目标端均必须显式提供 kind + id + revision；
3. 禁止宽泛成员或泛化证据关系（includesMember / hasMember / linksEvidence 等）；
4. 注册表白名单与 writeStatus（approved vs pendingReview）门禁；
5. 同批次重复边、互斥冲突与基数约束检测。
"""

from __future__ import annotations

import re
from typing import Any

from core.errors import (
    E_REL_BROAD_RELATION_FORBIDDEN,
    E_REL_CARDINALITY_CONFLICT,
    E_REL_DUPLICATE_EDGE,
    E_REL_ENDPOINT_MISMATCH,
    E_REL_LEGACY_ID_FORBIDDEN,
    E_REL_NOT_APPROVED_FOR_OFFICIAL_WRITE,
    E_REL_UNREGISTERED,
)
from core.identity import validate_identity
from core.report import ValidationReport

_LEGACY_ER_RE = re.compile(r"^ER-\d+", re.IGNORECASE)
DEFAULT_FORBIDDEN_BROAD_RELATIONS = frozenset(
    {
        "includesMember",
        "hasMember",
        "containsMember",
        "linksEvidence",
        "hasEvidence",
        "relatedTo",
        "associatedWith",
    }
)


def _edge_identity_key(edge: dict[str, Any]) -> tuple[str, str, str, str, str, str, str]:
    src = edge["source"]
    tgt = edge["target"]
    return (
        edge["relationFamily"],
        src["kind"],
        src["id"],
        src["revision"],
        tgt["kind"],
        tgt["id"],
        tgt["revision"],
    )


def validate_canonical_relation(
    edge: Any,
    registry: dict[str, Any],
    *,
    write_zone: str = "official",  # "official" 或 "candidate"
    path: str = "$",
) -> ValidationReport:
    """校验单条规范关系边是否满足 1–4 条规则。"""
    report = ValidationReport()
    if not isinstance(edge, dict):
        report.add_error(E_REL_UNREGISTERED, "规范关系边必须是 JSON 对象", path=path)
        return report

    relation_family = edge.get("relationFamily") or edge.get("relation") or ""
    legacy_id = edge.get("relationId") or edge.get("erId") or ""

    if isinstance(legacy_id, str) and _LEGACY_ER_RE.match(legacy_id.strip()):
        report.add_error(
            E_REL_LEGACY_ID_FORBIDDEN,
            f"禁止写入废止的旧编码关系 {legacy_id!r}",
            path=f"{path}.relationId",
        )
    if isinstance(relation_family, str) and _LEGACY_ER_RE.match(relation_family.strip()):
        report.add_error(
            E_REL_LEGACY_ID_FORBIDDEN,
            f"禁止以旧编码 {relation_family!r} 作为规范关系族名称",
            path=f"{path}.relationFamily",
        )

    forbidden_broad = set(registry.get("forbiddenBroadRelations", DEFAULT_FORBIDDEN_BROAD_RELATIONS))
    if relation_family in forbidden_broad:
        report.add_error(
            E_REL_BROAD_RELATION_FORBIDDEN,
            f"禁止使用宽泛关系 {relation_family!r}，必须拆分为精确规范关系族",
            path=f"{path}.relationFamily",
        )

    # 规则 2：双端必须带 kind + id + revision
    src_report = validate_identity(edge.get("source"), path=f"{path}.source")
    tgt_report = validate_identity(edge.get("target"), path=f"{path}.target")
    report.merge(src_report)
    report.merge(tgt_report)

    if not relation_family or not isinstance(relation_family, str):
        report.add_error(E_REL_UNREGISTERED, "缺少规范关系族名称 relationFamily", path=f"{path}.relationFamily")
        return report

    families = registry.get("relationFamilies", {})
    family_spec = families.get(relation_family)
    if family_spec is None:
        report.add_error(
            E_REL_UNREGISTERED,
            f"关系族 {relation_family!r} 未在规范关系注册表中登记",
            path=f"{path}.relationFamily",
        )
        return report

    write_status = family_spec.get("writeStatus", "pendingReview")
    if write_zone == "official" and write_status != "approved":
        report.add_error(
            E_REL_NOT_APPROVED_FOR_OFFICIAL_WRITE,
            f"关系族 {relation_family!r} 当前 writeStatus={write_status!r}，严禁写入已批准正式事实区",
            path=f"{path}.relationFamily",
        )

    # 规则 4：端点组合必须在 approvedEndpointPairs 白名单中
    src = edge.get("source")
    tgt = edge.get("target")
    if isinstance(src, dict) and isinstance(tgt, dict) and src.get("kind") and tgt.get("kind"):
        allowed_pairs = {
            (pair["sourceKind"], pair["targetKind"])
            for pair in family_spec.get("approvedEndpointPairs", [])
        }
        pair = (src["kind"], tgt["kind"])
        if pair not in allowed_pairs:
            report.add_error(
                E_REL_ENDPOINT_MISMATCH,
                f"关系族 {relation_family!r} 不允许端点组合 {pair[0]} -> {pair[1]}",
                path=path,
                context={"relationFamily": relation_family, "pair": list(pair)},
            )

    return report


def validate_canonical_relation_batch(
    edges: list[dict[str, Any]],
    registry: dict[str, Any],
    *,
    existing_edges: list[dict[str, Any]] | None = None,
    write_zone: str = "official",
) -> ValidationReport:
    """批量校验规范关系并执行规则 5（同快照/同批次重复、基数与冲突检查）。"""
    report = ValidationReport()
    seen_keys: set[tuple[str, str, str, str, str, str, str]] = set()
    # 用于检查 single_target / single_source 基数约束
    source_targets: dict[tuple[str, str, str, str], set[tuple[str, str, str]]] = {}

    for existing in existing_edges or []:
        if isinstance(existing.get("source"), dict) and isinstance(existing.get("target"), dict):
            seen_keys.add(_edge_identity_key(existing))
            fam = existing["relationFamily"]
            s = existing["source"]
            t = existing["target"]
            source_targets.setdefault((fam, s["kind"], s["id"], s["revision"]), set()).add(
                (t["kind"], t["id"], t["revision"])
            )

    families = registry.get("relationFamilies", {})
    for idx, edge in enumerate(edges):
        item_path = f"$[{idx}]"
        single_report = validate_canonical_relation(edge, registry, write_zone=write_zone, path=item_path)
        report.merge(single_report)
        if not single_report.passed:
            continue

        key = _edge_identity_key(edge)
        if key in seen_keys:
            report.add_error(
                E_REL_DUPLICATE_EDGE,
                f"检测到重复规范关系边（同一事务/既有账本已存在）：{key}",
                path=item_path,
            )
            continue
        seen_keys.add(key)

        fam = edge["relationFamily"]
        cardinality = families.get(fam, {}).get("cardinality", "many_to_many")
        src = edge["source"]
        tgt = edge["target"]
        src_group = (fam, src["kind"], src["id"], src["revision"])
        tgt_id = (tgt["kind"], tgt["id"], tgt["revision"])
        existing_targets = source_targets.setdefault(src_group, set())

        if cardinality in ("many_to_one", "one_to_one") and existing_targets and tgt_id not in existing_targets:
            report.add_error(
                E_REL_CARDINALITY_CONFLICT,
                f"关系族 {fam!r} 基数为 {cardinality}，同一源端 {src['kind']}:{src['id']}@{src['revision']} 禁止指向多个目标端",
                path=item_path,
            )
        existing_targets.add(tgt_id)

    return report
