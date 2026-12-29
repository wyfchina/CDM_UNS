"""W3-01 只读 AnchorBundle 打包校验与 ExternalIdMap 跨系统编码映射。

本模块复用独立包 ``packages/sc_cdm_core``（保持 ``0.2.0`` 契约），提供：
- ``build_anchor_bundle``：按站点、时间态与截止时间切片打包带防篡改指纹的公共主档快照；
- ``export_anchor_bundle_from_ledger``：仅通过 SELECT 从统一账本只读导出主锚点快照；
- ``verify_anchor_bundle``：复算哈希回执、主锚点 Schema/防渗漏与关系端点完整性；
- ``ExternalIdMap`` 记录校验、批量冲突检测与 ``ExternalIdMapRegistry`` 双向查询。

本模块不写库、不修改主锚点契约，也不将专业视图或未批准假设混入主锚点集合。
"""

from __future__ import annotations

import copy
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys
from typing import Any, Iterable

from core.errors import (
    E_ANCHOR_BUNDLE_HASH_MISMATCH,
    E_ANCHOR_BUNDLE_INVALID,
    E_ANCHOR_BUNDLE_LEAKAGE,
    E_EXTERNAL_ID_MAP_CONFLICT,
    E_EXTERNAL_ID_MAP_INVALID,
    E_GOV_DEMO_APPROVED_FORBIDDEN,
)
from core.report import ValidationReport

_PACKAGES_DIR = Path(__file__).resolve().parents[1] / "packages"
if str(_PACKAGES_DIR) not in sys.path:
    sys.path.insert(0, str(_PACKAGES_DIR))

import sc_cdm_core  # noqa: E402

ANCHOR_BUNDLE_VERSION = "anchor-bundle/v1"

TEMPORAL_GROUPS: frozenset[str] = frozenset(
    {"historical_current_state", "planned_future", "projected_suggestion"}
)
EXTERNAL_ID_MAP_STATUSES: frozenset[str] = frozenset({"ACTIVE", "DEPRECATED"})

_RFC3339_PATTERN = re.compile(
    r"\d{4}-\d{2}-\d{2}[Tt]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:[Zz]|[+-]\d{2}:\d{2})"
)
_KIND_PATTERN = re.compile(r"^[A-Z][A-Za-z0-9]{1,63}$")
_DYNAMIC_REVISION_ALIASES: frozenset[str] = frozenset(
    {
        "latest",
        "current",
        "head",
        "newest",
        "default",
        "draft-latest",
        "draft_latest",
        "draftlatest",
        "latest_revision",
        "current_revision",
    }
)


class AnchorBundleError(ValueError):
    """带统一错误码的 AnchorBundle / ExternalIdMap 拒绝异常。"""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        path: str = "$",
        report: ValidationReport | None = None,
    ) -> None:
        self.code = code
        self.message = message
        self.path = path
        self.report = report
        super().__init__(f"{code}: {message}")


def _is_non_empty_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _parse_rfc3339(value: Any) -> datetime | None:
    """解析带时区的 RFC3339 时间戳，兼容 Python 3.10 的末尾 Z/z。"""
    if not isinstance(value, str) or not value:
        return None
    if _RFC3339_PATTERN.fullmatch(value) is None:
        return None
    normalized = value
    if normalized[-1] in ("Z", "z"):
        normalized = normalized[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed


def _edge_ref_triple(ref: Any) -> tuple[str, str, str] | None:
    if not isinstance(ref, dict):
        return None
    triple = (ref.get("kind"), ref.get("id"), ref.get("revision"))
    if not all(isinstance(part, str) and part for part in triple):
        return None
    return triple  # type: ignore[return-value]


def _relation_sort_key(record: dict[str, Any]) -> tuple[Any, ...]:
    source = _edge_ref_triple(record.get("source")) or ("", "", "")
    target = _edge_ref_triple(record.get("target")) or ("", "", "")
    return (
        str(record.get("relationFamily") or ""),
        source,
        target,
        sc_cdm_core.canonical_sha256(record),
    )


def _external_map_sort_key(record: dict[str, Any]) -> tuple[Any, ...]:
    target_ref = record.get("targetRef") if isinstance(record.get("targetRef"), dict) else {}
    return (
        str(record.get("externalSystem") or ""),
        str(record.get("externalId") or ""),
        str(record.get("externalVersion") or ""),
        str(target_ref.get("kind") or ""),
        str(target_ref.get("id") or ""),
        str(target_ref.get("revision") or ""),
        str(record.get("mappingRef") or ""),
        str(record.get("status") or ""),
        sc_cdm_core.canonical_sha256(record),
    )


def _raise_from_report(report: ValidationReport, default_code: str) -> None:
    first = report.issues[0]
    code = first.code if first.code else default_code
    message = "；".join(issue.message for issue in report.issues)
    raise AnchorBundleError(code, message, path=first.path, report=report)


def build_anchor_bundle(
    *,
    site_id: str,
    temporal_group: str,
    as_of: str,
    anchors_by_kind: dict[str, list[dict[str, Any]]],
    relations: list[dict[str, Any]] | None = None,
    external_id_maps: list[dict[str, Any]] | None = None,
    domain_views: dict[str, Any] | None = None,
    assumptions: Any = None,
    allow_non_production: bool = False,
) -> dict[str, Any]:
    """按站点、时间态与截止时间切片构建只读 AnchorBundle。"""
    if not _is_non_empty_str(site_id):
        raise AnchorBundleError(
            E_ANCHOR_BUNDLE_INVALID,
            "site_id 必须是非空字符串",
            path="$.siteId",
        )
    if not isinstance(temporal_group, str) or temporal_group not in TEMPORAL_GROUPS:
        raise AnchorBundleError(
            E_ANCHOR_BUNDLE_INVALID,
            f"temporal_group 必须属于 {sorted(TEMPORAL_GROUPS)}，实际为 {temporal_group!r}",
            path="$.temporalGroup",
        )
    as_of_dt = _parse_rfc3339(as_of)
    if as_of_dt is None:
        raise AnchorBundleError(
            E_ANCHOR_BUNDLE_INVALID,
            f"as_of 必须为带时区的 RFC3339 时间戳，实际为 {as_of!r}",
            path="$.asOf",
        )
    if not isinstance(anchors_by_kind, dict):
        raise AnchorBundleError(
            E_ANCHOR_BUNDLE_INVALID,
            "anchors_by_kind 必须是 {锚点类型: [锚点对象, ...]} 对象",
            path="$.anchors",
        )
    if relations is not None and not isinstance(relations, list):
        raise AnchorBundleError(
            E_ANCHOR_BUNDLE_INVALID,
            "relations 必须是数组",
            path="$.relations",
        )
    if external_id_maps is not None and not isinstance(external_id_maps, list):
        raise AnchorBundleError(
            E_ANCHOR_BUNDLE_INVALID,
            "external_id_maps 必须是数组",
            path="$.externalIdMaps",
        )
    if domain_views is not None and not isinstance(domain_views, dict):
        raise AnchorBundleError(
            E_ANCHOR_BUNDLE_INVALID,
            "domain_views 必须是 {视图域: 视图文档} 对象",
            path="$.domainViews",
        )

    input_errors: list[str] = []
    retained: dict[str, list[dict[str, Any]]] = {}

    for kind_key in sorted(anchors_by_kind, key=str):
        items = anchors_by_kind[kind_key]
        if not isinstance(kind_key, str) or not kind_key:
            input_errors.append("$.anchors: 锚点类型键必须是非空字符串")
            continue
        if not isinstance(items, list):
            input_errors.append(f"$.anchors.{kind_key}: 锚点列表必须是数组")
            continue
        for index, anchor in enumerate(items):
            path = f"$.anchors.{kind_key}[{index}]"
            if not isinstance(anchor, dict):
                input_errors.append(f"{path}: 锚点对象必须是 JSON 对象（dict）")
                continue
            if anchor.get("temporalGroup") != temporal_group:
                continue
            recorded_at = _parse_rfc3339(anchor.get("recordedAt"))
            if recorded_at is None:
                input_errors.append(
                    f"{path}.recordedAt: 锚点 recordedAt 必须为带时区的 RFC3339 时间戳，"
                    f"实际为 {anchor.get('recordedAt')!r}"
                )
                continue
            if recorded_at > as_of_dt:
                continue
            if not allow_non_production:
                data_origin = anchor.get("dataOrigin")
                authority_status = anchor.get("authorityStatus")
                if data_origin != "production" or authority_status == "candidate_not_approved":
                    input_errors.append(
                        f"{path}: 非生产或未批准记录（dataOrigin={data_origin!r}，"
                        f"authorityStatus={authority_status!r}）禁止混入正式生产快照包；"
                        "如确需打包请显式传入 allow_non_production=True"
                    )
                    continue
            retained.setdefault(kind_key, []).append(copy.deepcopy(anchor))

    anchors_out = sc_cdm_core.canonicalize_anchors(retained)

    schema_errors = sc_cdm_core.validate_anchor_bundle(anchors_out)
    leakage_errors: list[str] = []
    for kind_key in sorted(anchors_out):
        for index, anchor in enumerate(anchors_out[kind_key]):
            declared_kind = anchor.get("kind")
            if (
                isinstance(declared_kind, str)
                and declared_kind in sc_cdm_core.ANCHOR_SCHEMA_NAMES
            ):
                for message in sc_cdm_core.scan_anchor_leakage(anchor):
                    leakage_errors.append(f"$.anchors.{kind_key}[{index}]: {message}")
            elif not isinstance(declared_kind, str) or not declared_kind:
                # 缺少 kind 属于契约缺失，交由 Schema 校验报 E_ANCHOR_BUNDLE_INVALID。
                continue

    if leakage_errors:
        raise AnchorBundleError(
            E_ANCHOR_BUNDLE_LEAKAGE,
            "；".join(leakage_errors),
            path="$.anchors",
        )
    if input_errors or schema_errors:
        messages = input_errors + schema_errors
        report = ValidationReport()
        for message in messages:
            report.add_error(E_ANCHOR_BUNDLE_INVALID, message, path="$.anchors")
        raise AnchorBundleError(
            E_ANCHOR_BUNDLE_INVALID,
            "；".join(messages),
            path="$.anchors",
            report=report,
        )

    anchor_index: set[tuple[str, str, str]] = set()
    for kind_key in sorted(anchors_out):
        for anchor in anchors_out[kind_key]:
            triple = (anchor.get("kind"), anchor.get("id"), anchor.get("revision"))
            if all(isinstance(part, str) and part for part in triple):
                anchor_index.add(triple)  # type: ignore[arg-type]

    if domain_views is not None:
        views_leakage: list[str] = []
        for domain in sorted(domain_views, key=str):
            if not isinstance(domain, str) or not domain:
                views_leakage.append("$.domainViews: 视图域名必须是非空字符串")
                continue
            for message in sc_cdm_core.scan_domain_view_leakage(
                domain_views[domain], anchor_index
            ):
                views_leakage.append(f"$.domainViews.{domain}: {message}")
        if views_leakage:
            raise AnchorBundleError(
                E_ANCHOR_BUNDLE_LEAKAGE,
                "；".join(views_leakage),
                path="$.domainViews",
            )

    if assumptions is not None:
        assumptions_errors = sc_cdm_core.scan_assumptions(assumptions)
        if assumptions_errors:
            raise AnchorBundleError(
                E_ANCHOR_BUNDLE_LEAKAGE,
                "；".join(assumptions_errors),
                path="$.assumptions",
            )

    relations_out: list[dict[str, Any]] = []
    for record in relations or []:
        if not isinstance(record, dict):
            continue
        source = _edge_ref_triple(record.get("source"))
        target = _edge_ref_triple(record.get("target"))
        if source is None or target is None:
            continue
        if source in anchor_index and target in anchor_index:
            relations_out.append(copy.deepcopy(record))
    relations_out.sort(key=_relation_sort_key)

    external_maps_out: list[dict[str, Any]] = []
    if external_id_maps is not None:
        map_report = validate_external_id_map_batch(external_id_maps)
        if not map_report.passed:
            _raise_from_report(map_report, E_ANCHOR_BUNDLE_INVALID)
        external_maps_out = [copy.deepcopy(record) for record in external_id_maps]
        external_maps_out.sort(key=_external_map_sort_key)

    assumptions_copy = copy.deepcopy(assumptions) if assumptions is not None else None
    views_copy = copy.deepcopy(domain_views) if domain_views is not None else None
    envelope_meta = {
        "bundleVersion": ANCHOR_BUNDLE_VERSION,
        "siteId": site_id.strip(),
        "temporalGroup": temporal_group,
        "asOf": as_of,
        "relations": relations_out,
        "externalIdMaps": external_maps_out,
    }
    hash_receipt = sc_cdm_core.build_hash_receipt(
        anchors_out,
        assumptions=assumptions_copy,
        domain_views=views_copy,
        envelope=envelope_meta,
    )

    bundle: dict[str, Any] = {
        "bundleVersion": ANCHOR_BUNDLE_VERSION,
        "siteId": site_id.strip(),
        "temporalGroup": temporal_group,
        "asOf": as_of,
        "anchors": anchors_out,
        "relations": relations_out,
        "externalIdMaps": external_maps_out,
        "hashReceipt": hash_receipt,
    }
    if views_copy is not None:
        bundle["domainViews"] = views_copy
    if assumptions is not None:
        bundle["assumptions"] = assumptions_copy
    return bundle


def export_anchor_bundle_from_ledger(
    ledger: Any,
    *,
    site_id: str,
    temporal_group: str = "historical_current_state",
    as_of: str | None = None,
    allow_non_production: bool = False,
) -> dict[str, Any]:
    """严格只读地从统一账本导出主锚点快照包（仅执行 SELECT）。"""
    conn = getattr(ledger, "conn", None)
    if conn is None:
        raise AnchorBundleError(
            E_ANCHOR_BUNDLE_INVALID,
            "ledger 必须提供只读连接 conn",
            path="$.ledger",
        )
    resolved_as_of = (
        as_of
        if as_of is not None
        else datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    )
    anchor_kinds = tuple(sc_cdm_core.ANCHOR_SCHEMA_NAMES)
    placeholders = ",".join("?" for _ in anchor_kinds)
    object_cursor = conn.execute(
        "SELECT kind, payload_json FROM cdm_objects "
        f"WHERE kind IN ({placeholders}) ORDER BY kind, id, revision",
        anchor_kinds,
    )
    anchors_by_kind: dict[str, list[dict[str, Any]]] = {}
    for row in object_cursor.fetchall():
        row_kind = _row_value(row, "kind", 0)
        payload_raw = _row_value(row, "payload_json", 1)
        try:
            payload = json.loads(payload_raw)
        except (TypeError, ValueError) as exc:
            raise AnchorBundleError(
                E_ANCHOR_BUNDLE_INVALID,
                f"账本对象 payload_json 无法解析：{exc}",
                path="$.ledger.cdm_objects",
            ) from exc
        if not isinstance(payload, dict):
            raise AnchorBundleError(
                E_ANCHOR_BUNDLE_INVALID,
                "账本对象 payload_json 必须是 JSON 对象（dict）",
                path="$.ledger.cdm_objects",
            )
        anchors_by_kind.setdefault(str(row_kind), []).append(payload)

    relation_cursor = conn.execute(
        "SELECT relation_family, source_kind, source_id, source_revision, "
        "target_kind, target_id, target_revision FROM canonical_relations "
        "ORDER BY relation_family, source_kind, source_id, source_revision, "
        "target_kind, target_id, target_revision"
    )
    relations: list[dict[str, Any]] = []
    for row in relation_cursor.fetchall():
        relations.append(
            {
                "relationFamily": _row_value(row, "relation_family", 0),
                "source": {
                    "kind": _row_value(row, "source_kind", 1),
                    "id": _row_value(row, "source_id", 2),
                    "revision": _row_value(row, "source_revision", 3),
                },
                "target": {
                    "kind": _row_value(row, "target_kind", 4),
                    "id": _row_value(row, "target_id", 5),
                    "revision": _row_value(row, "target_revision", 6),
                },
            }
        )

    preview_bundle = build_anchor_bundle(
        site_id=site_id,
        temporal_group=temporal_group,
        as_of=resolved_as_of,
        anchors_by_kind=anchors_by_kind,
        relations=relations,
        allow_non_production=allow_non_production,
    )

    table_row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'external_id_maps'"
    ).fetchone()
    if table_row is None:
        return preview_bundle

    anchor_index: set[tuple[str, str, str]] = set()
    for items in preview_bundle["anchors"].values():
        for anchor in items:
            triple = (anchor.get("kind"), anchor.get("id"), anchor.get("revision"))
            if all(isinstance(part, str) and part for part in triple):
                anchor_index.add(triple)  # type: ignore[arg-type]

    map_cursor = conn.execute(
        "SELECT external_system, external_id, external_version, mapping_ref, "
        "target_kind, target_id, target_revision, status FROM external_id_maps "
        "ORDER BY external_system, external_id, external_version, "
        "target_kind, target_id, target_revision, COALESCE(mapping_ref, ''), status"
    )
    matched_maps: list[dict[str, Any]] = []
    for row in map_cursor.fetchall():
        target_ref = {
            "kind": _row_value(row, "target_kind", 4),
            "id": _row_value(row, "target_id", 5),
            "revision": _row_value(row, "target_revision", 6),
        }
        triple = (target_ref["kind"], target_ref["id"], target_ref["revision"])
        if triple not in anchor_index:
            continue
        record: dict[str, Any] = {
            "externalSystem": _row_value(row, "external_system", 0),
            "externalId": _row_value(row, "external_id", 1),
            "targetRef": target_ref,
            "status": _row_value(row, "status", 7),
        }
        external_version = _row_value(row, "external_version", 2)
        if external_version:
            record["externalVersion"] = external_version
        mapping_ref = _row_value(row, "mapping_ref", 3)
        if mapping_ref is not None:
            record["mappingRef"] = mapping_ref
        matched_maps.append(record)

    if not matched_maps:
        return preview_bundle
    return build_anchor_bundle(
        site_id=site_id,
        temporal_group=temporal_group,
        as_of=resolved_as_of,
        anchors_by_kind=anchors_by_kind,
        relations=relations,
        external_id_maps=matched_maps,
        allow_non_production=allow_non_production,
    )


def _row_value(row: Any, name: str, index: int) -> Any:
    if hasattr(row, "keys"):
        return row[name]
    return row[index]


def verify_anchor_bundle(bundle: dict[str, Any]) -> ValidationReport:
    """复验已导出 AnchorBundle 的契约、防渗漏、关系端点、映射与哈希回执。"""
    report = ValidationReport()
    if not isinstance(bundle, dict):
        report.add_error(
            E_ANCHOR_BUNDLE_INVALID,
            "AnchorBundle 必须是 JSON 对象（dict）",
            path="$",
        )
        return report

    if bundle.get("bundleVersion") != ANCHOR_BUNDLE_VERSION:
        report.add_error(
            E_ANCHOR_BUNDLE_INVALID,
            f"bundleVersion 必须为 {ANCHOR_BUNDLE_VERSION!r}，实际为 {bundle.get('bundleVersion')!r}",
            path="$.bundleVersion",
        )
    if not _is_non_empty_str(bundle.get("siteId")):
        report.add_error(
            E_ANCHOR_BUNDLE_INVALID,
            "siteId 必须是非空字符串",
            path="$.siteId",
        )
    temporal_group = bundle.get("temporalGroup")
    if not isinstance(temporal_group, str) or temporal_group not in TEMPORAL_GROUPS:
        report.add_error(
            E_ANCHOR_BUNDLE_INVALID,
            f"temporalGroup 必须属于 {sorted(TEMPORAL_GROUPS)}，实际为 {temporal_group!r}",
            path="$.temporalGroup",
        )
    if _parse_rfc3339(bundle.get("asOf")) is None:
        report.add_error(
            E_ANCHOR_BUNDLE_INVALID,
            f"asOf 必须为带时区的 RFC3339 时间戳，实际为 {bundle.get('asOf')!r}",
            path="$.asOf",
        )

    anchors = bundle.get("anchors")
    anchor_index: set[tuple[str, str, str]] = set()
    if not isinstance(anchors, dict):
        report.add_error(
            E_ANCHOR_BUNDLE_INVALID,
            "anchors 必须是 {锚点类型: [锚点对象, ...]} 对象",
            path="$.anchors",
        )
        anchors = {}
    else:
        for message in sc_cdm_core.validate_anchor_bundle(anchors):
            report.add_error(E_ANCHOR_BUNDLE_INVALID, message, path="$.anchors")
        for kind_key in sorted(anchors, key=str):
            items = anchors.get(kind_key)
            if not isinstance(items, list):
                continue
            for index, anchor in enumerate(items):
                if not isinstance(anchor, dict):
                    continue
                path = f"$.anchors.{kind_key}[{index}]"
                triple = (anchor.get("kind"), anchor.get("id"), anchor.get("revision"))
                if all(isinstance(part, str) and part for part in triple):
                    anchor_index.add(triple)  # type: ignore[arg-type]
                declared_kind = anchor.get("kind")
                if (
                    isinstance(declared_kind, str)
                    and declared_kind in sc_cdm_core.ANCHOR_SCHEMA_NAMES
                ):
                    for message in sc_cdm_core.scan_anchor_leakage(anchor):
                        report.add_error(E_ANCHOR_BUNDLE_LEAKAGE, message, path=path)
                if (
                    anchor.get("dataOrigin") in {"simulation", "synthetic_demo"}
                    and anchor.get("authorityStatus") == "approved"
                ):
                    report.add_error(
                        E_GOV_DEMO_APPROVED_FORBIDDEN,
                        f"非生产数据（dataOrigin={anchor.get('dataOrigin')!r}）禁止标记为 approved 生产批准状态",
                        path=path,
                    )

    views = bundle.get("domainViews")
    if views is not None:
        if not isinstance(views, dict):
            report.add_error(
                E_ANCHOR_BUNDLE_INVALID,
                "domainViews 必须是 {视图域: 视图文档} 对象",
                path="$.domainViews",
            )
        else:
            for domain in sorted(views, key=str):
                if not isinstance(domain, str) or not domain:
                    report.add_error(
                        E_ANCHOR_BUNDLE_INVALID,
                        "domainViews 视图域名必须是非空字符串",
                        path="$.domainViews",
                    )
                    continue
                for message in sc_cdm_core.scan_domain_view_leakage(
                    views[domain], anchor_index
                ):
                    report.add_error(
                        E_ANCHOR_BUNDLE_LEAKAGE,
                        message,
                        path=f"$.domainViews.{domain}",
                    )

    assumptions = bundle.get("assumptions")
    if assumptions is not None:
        for message in sc_cdm_core.scan_assumptions(assumptions):
            report.add_error(E_ANCHOR_BUNDLE_LEAKAGE, message, path="$.assumptions")

    relations = bundle.get("relations", [])
    if not isinstance(relations, list):
        report.add_error(
            E_ANCHOR_BUNDLE_INVALID,
            "relations 必须是数组",
            path="$.relations",
        )
    else:
        for index, relation in enumerate(relations):
            path = f"$.relations[{index}]"
            if not isinstance(relation, dict):
                report.add_error(
                    E_ANCHOR_BUNDLE_INVALID,
                    "规范关系记录必须是 JSON 对象（dict）",
                    path=path,
                )
                continue
            for side in ("source", "target"):
                triple = _edge_ref_triple(relation.get(side))
                if triple is None:
                    report.add_error(
                        E_ANCHOR_BUNDLE_INVALID,
                        f"关系缺少合法的 {side} 端点引用 {{kind, id, revision}}",
                        path=f"{path}.{side}",
                    )
                elif triple not in anchor_index:
                    report.add_error(
                        E_ANCHOR_BUNDLE_INVALID,
                        f"关系端点悬空：{side} 引用 {triple} 未包含在本次导出锚点集合内",
                        path=f"{path}.{side}",
                    )

    embedded_maps = bundle.get("externalIdMaps", [])
    if not isinstance(embedded_maps, list):
        report.add_error(
            E_EXTERNAL_ID_MAP_INVALID,
            "externalIdMaps 必须是数组",
            path="$.externalIdMaps",
        )
    else:
        report.merge(
            _validate_external_id_map_batch(
                embedded_maps, path="$.externalIdMaps"
            )
        )

    receipt = bundle.get("hashReceipt")
    if not isinstance(receipt, dict):
        report.add_error(
            E_ANCHOR_BUNDLE_INVALID,
            "缺少对象形式的 hashReceipt",
            path="$.hashReceipt",
        )
    else:
        if receipt.get("hashSpecVersion") != sc_cdm_core.HASH_SPEC_VERSION:
            report.add_error(
                E_ANCHOR_BUNDLE_HASH_MISMATCH,
                f"hashReceipt.hashSpecVersion 必须为 {sc_cdm_core.HASH_SPEC_VERSION!r}，"
                f"实际为 {receipt.get('hashSpecVersion')!r}",
                path="$.hashReceipt.hashSpecVersion",
            )
        expected_hashes = receipt.get("inputHashes")
        if not isinstance(expected_hashes, dict):
            report.add_error(
                E_ANCHOR_BUNDLE_HASH_MISMATCH,
                "hashReceipt 缺少对象形式的 inputHashes",
                path="$.hashReceipt.inputHashes",
            )
        elif isinstance(anchors, dict):
            actual_receipt = sc_cdm_core.build_hash_receipt(
                anchors,
                assumptions=assumptions if assumptions is not None else None,
                domain_views=views if isinstance(views, dict) else None,
            )
            for message in sc_cdm_core.verify_input_hashes(
                expected_hashes, actual_receipt["inputHashes"]
            ):
                report.add_error(
                    E_ANCHOR_BUNDLE_HASH_MISMATCH,
                    message,
                    path="$.hashReceipt.inputHashes",
                )
        expected_env_sha = receipt.get("envelopeSha256")
        actual_env_sha = sc_cdm_core.compute_envelope_sha256(bundle)
        if not isinstance(expected_env_sha, str) or not expected_env_sha:
            report.add_error(
                E_ANCHOR_BUNDLE_HASH_MISMATCH,
                f"缺少包头摘要 envelopeSha256，期望 {actual_env_sha!r}",
                path="$.hashReceipt.envelopeSha256",
            )
        elif expected_env_sha != actual_env_sha:
            report.add_error(
                E_ANCHOR_BUNDLE_HASH_MISMATCH,
                f"包头摘要不匹配：期望 {expected_env_sha!r}，实际 {actual_env_sha!r}（包头、关系或外部映射已变更）",
                path="$.hashReceipt.envelopeSha256",
            )
    return report


def _validate_external_map_target_ref(
    target_ref: Any,
    *,
    path: str,
    report: ValidationReport,
) -> bool:
    if not isinstance(target_ref, dict):
        report.add_error(
            E_EXTERNAL_ID_MAP_INVALID,
            "targetRef 必须是对象 {kind, id, revision}",
            path=path,
        )
        return False
    valid = True
    for field in ("kind", "id", "revision"):
        if not _is_non_empty_str(target_ref.get(field)):
            report.add_error(
                E_EXTERNAL_ID_MAP_INVALID,
                f"targetRef 缺少或用非法字段 {field}",
                path=f"{path}.{field}",
            )
            valid = False
    kind = target_ref.get("kind")
    if _is_non_empty_str(kind) and _KIND_PATTERN.fullmatch(kind) is None:
        report.add_error(
            E_EXTERNAL_ID_MAP_INVALID,
            f"targetRef.kind 必须符合大写开头的类型编码规范，实际为 {kind!r}",
            path=f"{path}.kind",
        )
        valid = False
    ident = target_ref.get("id")
    if _is_non_empty_str(ident):
        has_control = any(ord(char) < 0x20 or ord(char) == 0x7F for char in ident)
        if has_control or ident != ident.strip():
            report.add_error(
                E_EXTERNAL_ID_MAP_INVALID,
                "targetRef.id 不允许包含控制字符或首尾空白",
                path=f"{path}.id",
            )
            valid = False
    revision = target_ref.get("revision")
    if _is_non_empty_str(revision) and revision.strip().lower() in _DYNAMIC_REVISION_ALIASES:
        report.add_error(
            E_EXTERNAL_ID_MAP_INVALID,
            f"targetRef.revision 禁止使用动态修订别名 {revision!r}，必须冻结为具体版本",
            path=f"{path}.revision",
        )
        valid = False
    return valid


def validate_external_id_map_record(
    record: dict[str, Any],
    *,
    path: str = "$.map",
) -> ValidationReport:
    """校验单条外部编号映射记录。"""
    report = ValidationReport()
    if not isinstance(record, dict):
        report.add_error(
            E_EXTERNAL_ID_MAP_INVALID,
            "外部编号映射记录必须是 JSON 对象（dict）",
            path=path,
        )
        return report

    for field in ("externalSystem", "externalId"):
        if not _is_non_empty_str(record.get(field)):
            report.add_error(
                E_EXTERNAL_ID_MAP_INVALID,
                f"{field} 必须是非空字符串",
                path=f"{path}.{field}",
            )

    has_version = "externalVersion" in record and record.get("externalVersion") is not None
    if has_version and not _is_non_empty_str(record.get("externalVersion")):
        report.add_error(
            E_EXTERNAL_ID_MAP_INVALID,
            "externalVersion 存在时必须是非空字符串",
            path=f"{path}.externalVersion",
        )

    mapping_value = record.get("mappingRef")
    if has_version and not _is_non_empty_str(mapping_value):
        report.add_error(
            E_EXTERNAL_ID_MAP_INVALID,
            "存在 externalVersion 时必须提供非空 mappingRef，防止外部版本与内部修订混淆",
            path=f"{path}.mappingRef",
        )
    elif "mappingRef" in record and record.get("mappingRef") is not None and not _is_non_empty_str(mapping_value):
        report.add_error(
            E_EXTERNAL_ID_MAP_INVALID,
            "mappingRef 必须是非空字符串",
            path=f"{path}.mappingRef",
        )

    status = record.get("status")
    if status not in EXTERNAL_ID_MAP_STATUSES:
        report.add_error(
            E_EXTERNAL_ID_MAP_INVALID,
            f"status 仅允许 ACTIVE 或 DEPRECATED，实际为 {status!r}",
            path=f"{path}.status",
        )

    _validate_external_map_target_ref(
        record.get("targetRef"),
        path=f"{path}.targetRef",
        report=report,
    )
    return report


def _normalized_external_version(record: dict[str, Any]) -> str | None:
    value = record.get("externalVersion")
    return value if value is not None else None


def _validate_external_id_map_batch(
    records: list[dict[str, Any]],
    *,
    path: str,
) -> ValidationReport:
    report = ValidationReport()
    if not isinstance(records, list):
        report.add_error(
            E_EXTERNAL_ID_MAP_INVALID,
            "外部编号映射批次必须是数组",
            path=path,
        )
        return report

    seen: dict[tuple[str, str, str | None], tuple[tuple[str, str, str], int]] = {}
    for index, record in enumerate(records):
        record_path = f"{path}[{index}]"
        record_report = validate_external_id_map_record(record, path=record_path)
        report.merge(record_report)
        if not record_report.passed:
            continue
        key = (
            record["externalSystem"],
            record["externalId"],
            _normalized_external_version(record),
        )
        target_ref = record["targetRef"]
        target = (target_ref["kind"], target_ref["id"], target_ref["revision"])
        previous = seen.get(key)
        if previous is None:
            seen[key] = (target, index)
        elif previous[0] != target:
            report.add_error(
                E_EXTERNAL_ID_MAP_CONFLICT,
                f"外部编号映射冲突：键 {key!r} 在 {path}[{previous[1]}] 指向 {previous[0]}，"
                f"在 {record_path} 指向 {target}",
                path=record_path,
                context={
                    "externalSystem": key[0],
                    "externalId": key[1],
                    "externalVersion": key[2],
                    "firstIndex": previous[1],
                    "firstTarget": previous[0],
                    "secondTarget": target,
                },
            )
    return report


def validate_external_id_map_batch(
    records: list[dict[str, Any]],
) -> ValidationReport:
    """校验外部编号映射批次：逐条合法性 + 同键异目标冲突检测。"""
    return _validate_external_id_map_batch(records, path="$.maps")


class ExternalIdMapRegistry:
    """外部系统编号 ↔ 标准主锚点的双向只读映射登记簿。"""

    def __init__(self, records: Iterable[dict[str, Any]] | None = None) -> None:
        self._records: dict[tuple[str, str, str | None], dict[str, Any]] = {}
        if records is not None:
            for record in records:
                self.add(record)

    @staticmethod
    def _key(record: dict[str, Any]) -> tuple[str, str, str | None]:
        return (
            record["externalSystem"],
            record["externalId"],
            _normalized_external_version(record),
        )

    def add(self, record: dict[str, Any]) -> dict[str, Any]:
        """登记一条映射；非法记录报 E_EXTERNAL_ID_MAP_INVALID，同键异目标报 CONFLICT。"""
        record_report = validate_external_id_map_record(record)
        if not record_report.passed:
            _raise_from_report(record_report, E_EXTERNAL_ID_MAP_INVALID)
        key = self._key(record)
        target_ref = record["targetRef"]
        target = (target_ref["kind"], target_ref["id"], target_ref["revision"])
        existing = self._records.get(key)
        if existing is not None:
            existing_target_ref = existing["targetRef"]
            existing_target = (
                existing_target_ref["kind"],
                existing_target_ref["id"],
                existing_target_ref["revision"],
            )
            if existing_target != target:
                report = ValidationReport()
                report.add_error(
                    E_EXTERNAL_ID_MAP_CONFLICT,
                    f"外部编号映射冲突：键 {key!r} 已指向 {existing_target}，"
                    f"拒绝改为 {target}",
                    path="$.map",
                    context={"key": key, "existingTarget": existing_target, "newTarget": target},
                )
                _raise_from_report(report, E_EXTERNAL_ID_MAP_CONFLICT)
        stored = copy.deepcopy(record)
        self._records[key] = stored
        return copy.deepcopy(stored)

    def resolve_external(
        self,
        external_system: str,
        external_id: str,
        external_version: str | None = None,
    ) -> dict[str, str] | None:
        """按 (外部系统, 外部编号, 外部版本) 查标准主锚点 targetRef。"""
        if not _is_non_empty_str(external_system) or not _is_non_empty_str(external_id):
            return None
        if external_version is not None and not isinstance(external_version, str):
            return None
        record = self._records.get((external_system, external_id, external_version))
        if record is None:
            return None
        return copy.deepcopy(record["targetRef"])

    def find_by_target(self, target_ref: dict[str, Any]) -> list[dict[str, Any]]:
        """按标准主锚点 targetRef 反查全部外部映射记录（确定性排序）。"""
        triple = _edge_ref_triple(target_ref)
        if triple is None:
            return []
        matches = [
            record
            for record in self._records.values()
            if _edge_ref_triple(record.get("targetRef")) == triple
        ]
        matches.sort(key=_external_map_sort_key)
        return [copy.deepcopy(record) for record in matches]

    def list_records(self) -> list[dict[str, Any]]:
        """返回按确定性顺序排列的全部映射记录副本。"""
        records = list(self._records.values())
        records.sort(key=_external_map_sort_key)
        return [copy.deepcopy(record) for record in records]


__all__ = [
    "ANCHOR_BUNDLE_VERSION",
    "AnchorBundleError",
    "E_ANCHOR_BUNDLE_HASH_MISMATCH",
    "E_ANCHOR_BUNDLE_INVALID",
    "E_ANCHOR_BUNDLE_LEAKAGE",
    "E_EXTERNAL_ID_MAP_CONFLICT",
    "E_EXTERNAL_ID_MAP_INVALID",
    "EXTERNAL_ID_MAP_STATUSES",
    "ExternalIdMapRegistry",
    "TEMPORAL_GROUPS",
    "build_anchor_bundle",
    "export_anchor_bundle_from_ledger",
    "validate_external_id_map_batch",
    "validate_external_id_map_record",
    "verify_anchor_bundle",
]
