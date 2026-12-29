"""sc-cdm-core 分视图规范摘要与回执校验。

纯函数实现：按 UTF-8 稳定规范化 JSON 分别计算主锚点、假设与各专业视图的
SHA-256，确保修改某一专业视图不会使其他视图或主锚点的校验回执误失效。
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from typing import Any

# 跨产品唯一互认的规范 JSON 哈希协议版本。
HASH_SPEC_VERSION = "sc-cdm-canonical-json/v1"

# 已知视图域到回执哈希键的显式规范映射；未登记域名按 <camelDomain>Sha256 回退。
DOMAIN_VIEW_HASH_KEYS: dict[str, str] = {
    "network_gis_cost": "networkCostViewSha256",
    "layout_2d": "layout2dViewSha256",
    "heatmap_viz": "heatmapVizSha256",
    "solver_opt": "solverOptSha256",
    "planning_scenario": "planningScenarioSha256",
    "vsm_canvas": "vsmCanvasSha256",
    "vsm4_info": "vsm4InfoSha256",
    "field_evidence": "fieldEvidenceSha256",
    "des_schedule_control": "desScheduleControlSha256",
    "vc_3d": "vc3dSha256",
    "io_uns": "ioUnsSha256",
    "ot_binding_quality": "otBindingQualitySha256",
}


def canonical_sha256(payload: Any) -> str:
    """返回稳定 JSON 序列化后的 64 位小写十六进制 SHA-256。"""
    canonical = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _camelize_domain(domain: str) -> str:
    parts = [part for part in re.split(r"[_\-\s]+", domain.strip()) if part]
    if not parts:
        return "view"
    first = parts[0].lower()
    rest = [part[:1].upper() + part[1:] for part in parts[1:]]
    return first + "".join(rest)


def get_view_hash_key(domain: str) -> str:
    """返回指定视图域对应的回执哈希键名。"""
    if not isinstance(domain, str) or not domain:
        raise ValueError("视图域名必须是非空字符串")
    explicit = DOMAIN_VIEW_HASH_KEYS.get(domain)
    if explicit is not None:
        return explicit
    return f"{_camelize_domain(domain)}Sha256"


def compute_input_hashes(
    anchors: Any,
    *,
    assumptions: Any = None,
    domain_views: dict[str, Any] | None = None,
) -> dict[str, str]:
    """分别计算主锚点、可选假设与各专业视图的输入摘要。"""
    hashes: dict[str, str] = {"anchorSha256": canonical_sha256(anchors)}
    if assumptions is not None:
        hashes["assumptionsSha256"] = canonical_sha256(assumptions)
    if domain_views is not None:
        for domain in sorted(domain_views):
            hashes[get_view_hash_key(str(domain))] = canonical_sha256(domain_views[domain])
    return hashes


def canonicalize_anchors(anchors: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """规范化主锚点集合：移除空分类、按类型排序，类内按 (id, revision, canonical_sha256) 排序。"""
    if not isinstance(anchors, dict):
        raise ValueError("anchors 必须是 {锚点类型: [锚点对象, ...]} 对象")
    out: dict[str, list[dict[str, Any]]] = {}
    for kind_key in sorted(anchors, key=str):
        items = anchors.get(kind_key)
        if not isinstance(items, list) or not items:
            continue
        copied = [copy.deepcopy(item) for item in items]
        copied.sort(
            key=lambda item: (
                str(item.get("id") or "") if isinstance(item, dict) else "",
                str(item.get("revision") or "") if isinstance(item, dict) else "",
                canonical_sha256(item),
            )
        )
        out[str(kind_key)] = copied
    return out


def compute_envelope_sha256(bundle: dict[str, Any]) -> str:
    """计算包头与关系/外部映射摘要（覆盖 bundleVersion / siteId / temporalGroup / asOf / relations / externalIdMaps）。"""
    envelope_payload = {
        "bundleVersion": bundle.get("bundleVersion"),
        "siteId": bundle.get("siteId"),
        "temporalGroup": bundle.get("temporalGroup"),
        "asOf": bundle.get("asOf"),
        "relations": bundle.get("relations") if bundle.get("relations") is not None else [],
        "externalIdMaps": (
            bundle.get("externalIdMaps") if bundle.get("externalIdMaps") is not None else []
        ),
    }
    return canonical_sha256(envelope_payload)


def build_hash_receipt(
    anchors: Any,
    *,
    assumptions: Any = None,
    domain_views: dict[str, Any] | None = None,
    envelope: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """构建带规范协议版本的分视图输入哈希回执。"""
    receipt: dict[str, Any] = {
        "hashSpecVersion": HASH_SPEC_VERSION,
        "canonicalization": "json-utf8-sort-keys-compact",
        "inputHashes": compute_input_hashes(
            anchors,
            assumptions=assumptions,
            domain_views=domain_views,
        ),
    }
    if envelope is not None:
        receipt["envelopeSha256"] = compute_envelope_sha256(envelope)
    return receipt


def verify_input_hashes(expected: dict[str, str], actual: dict[str, str]) -> list[str]:
    """比较期望与实际输入摘要，返回变更/缺失/多余键的中文说明列表。"""
    if not isinstance(expected, dict) or not isinstance(actual, dict):
        return ["输入摘要必须均为 JSON 对象（dict）"]
    errors: list[str] = []
    for key in sorted(expected):
        expected_value = expected[key]
        if key not in actual:
            errors.append(f"缺失哈希键 {key}：期望 {expected_value!r}，实际未提供")
        elif actual[key] != expected_value:
            errors.append(
                f"哈希不匹配 {key}：期望 {expected_value!r}，实际 {actual[key]!r}（对应输入或视图已变更）"
            )
    for key in sorted(actual):
        if key not in expected:
            errors.append(f"预期外哈希键 {key}：实际 {actual[key]!r}，期望字典未包含（新增/变更）")
    return errors