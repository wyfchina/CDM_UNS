"""W3-01 只读 AnchorBundle 打包校验与 ExternalIdMap 跨系统编码映射测试。"""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from control_plane.anchor_bundle import (
    ANCHOR_BUNDLE_VERSION,
    AnchorBundleError,
    E_ANCHOR_BUNDLE_HASH_MISMATCH,
    E_ANCHOR_BUNDLE_INVALID,
    E_ANCHOR_BUNDLE_LEAKAGE,
    E_EXTERNAL_ID_MAP_CONFLICT,
    E_EXTERNAL_ID_MAP_INVALID,
    ExternalIdMapRegistry,
    build_anchor_bundle,
    export_anchor_bundle_from_ledger,
    validate_external_id_map_batch,
    validate_external_id_map_record,
    verify_anchor_bundle,
)
from ledger.store import UnifiedLedgerStore

AS_OF = "2026-12-28T10:00:00+08:00"  # 等价于 2026-12-28T02:00:00Z


def _ref(kind: str, ident: str, revision: str = "rev-001") -> dict[str, str]:
    return {"kind": kind, "id": ident, "revision": revision}


def _envelope(kind: str, ident: str, **extra: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "kind": kind,
        "id": ident,
        "revision": "rev-001",
        "dataOrigin": "production",
        "authorityStatus": "approved",
        "sourceSystem": "ERP",
        "sourceRecordId": f"rec-{ident}",
        "occurredAt": "2026-12-28T01:00:00Z",
        "receivedAt": "2026-12-28T01:00:05Z",
        "recordedAt": "2026-12-28T01:00:06Z",
        "temporalGroup": "historical_current_state",
        "standardMapping": {
            "sourceStandard": "ISA-95",
            "standardEntity": kind,
            "mappingType": "direct",
        },
    }
    payload.update(extra)
    return payload


def _site(**extra: Any) -> dict[str, Any]:
    return _envelope(
        "Site",
        "site-sh-01",
        siteCode="SITE-SH-01",
        displayName="上海一号工厂",
        siteType="FACTORY",
        timezone="Asia/Shanghai",
        regionCode="CN-SH",
        **extra,
    )


def _asset(ident: str = "asset-cnc-001", **extra: Any) -> dict[str, Any]:
    return _envelope(
        "PhysicalAsset",
        ident,
        assetSerialNumber=f"SN-{ident}",
        assetClass="CNC_LATHE",
        calibrationStatus="NOT_REQUIRED",
        **extra,
    )


def _role(**extra: Any) -> dict[str, Any]:
    return _envelope(
        "ManufacturingRole",
        "role-cnc-01",
        roleCode="ROLE-CNC-01",
        displayName="数控车削工位",
        siteRef=_ref("Site", "site-sh-01"),
        hierarchyScope={"workCenter": "WC-MACHINING", "workUnit": "WU-CNC-01"},
        spaceClass="workstation",
        capabilityTags=["CNC"],
        **extra,
    )


def _material(**extra: Any) -> dict[str, Any]:
    return _envelope(
        "MaterialDefinition",
        "mat-al-6061",
        materialCode="MAT-AL-6061",
        displayName="6061 铝合金棒料",
        materialClass="raw_material",
        baseUnit="kg",
        **extra,
    )


def _base_anchors() -> dict[str, list[dict[str, Any]]]:
    return {
        "Site": [_site()],
        "PhysicalAsset": [_asset()],
        "ManufacturingRole": [_role()],
    }


def _map_record(
    *,
    external_system: str = "MES",
    external_id: str = "ROLE-001",
    external_version: str | None = "v1",
    mapping_ref: str = "map-mes-role-001",
    target_ref: dict[str, str] | None = None,
    status: str = "ACTIVE",
) -> dict[str, Any]:
    record: dict[str, Any] = {
        "externalSystem": external_system,
        "externalId": external_id,
        "mappingRef": mapping_ref,
        "targetRef": target_ref or _ref("ManufacturingRole", "role-cnc-01"),
        "status": status,
    }
    if external_version is not None:
        record["externalVersion"] = external_version
    return record


def _canonical_bytes(bundle: dict[str, Any]) -> bytes:
    return json.dumps(
        bundle, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")


def _view(domain: str, records: list[dict[str, Any]]) -> dict[str, Any]:
    return {"viewDomain": domain, "records": records}


def _valid_assumptions() -> dict[str, Any]:
    return {
        "assumptions": [
            {
                "assumptionId": "AS-001",
                "authorityStatus": "candidate_not_approved",
                "conceptualTolerance": 0.1,
                "note": "规划假设",
            }
        ]
    }


def test_build_and_verify_anchor_bundle_roundtrip_is_deterministic() -> None:
    anchors = {
        "Site": [_site()],
        "ManufacturingRole": [_role()],
        "PhysicalAsset": [_asset("asset-cnc-002"), _asset("asset-cnc-001")],
    }
    relations = [
        {
            "relationFamily": "ROLE_BOUND_TO_ASSET",
            "source": _ref("ManufacturingRole", "role-cnc-01"),
            "target": _ref("PhysicalAsset", "asset-cnc-001"),
        },
        {
            "relationFamily": "ROLE_BOUND_TO_ASSET",
            "source": _ref("ManufacturingRole", "role-cnc-01"),
            "target": _ref("PhysicalAsset", "asset-missing"),
        },
    ]
    external_maps = [
        _map_record(
            external_system="MES",
            external_id="ROLE-001",
            target_ref=_ref("ManufacturingRole", "role-cnc-01"),
        ),
        _map_record(
            external_system="ERP",
            external_id="ASSET-001",
            target_ref=_ref("PhysicalAsset", "asset-cnc-001"),
            mapping_ref="map-erp-asset-001",
        ),
    ]
    domain_views = {
        "layout_2d": _view(
            "layout_2d",
            [
                {
                    "targetRef": _ref("PhysicalAsset", "asset-cnc-001"),
                    "canvas_x": 120,
                    "canvas_y": 80,
                }
            ],
        ),
        "vsm_canvas": _view(
            "vsm_canvas",
            [
                {
                    "targetRef": _ref("Site", "site-sh-01"),
                    "vsm_note": "价值流当前态",
                }
            ],
        ),
    }
    assumptions = _valid_assumptions()

    first = build_anchor_bundle(
        site_id="site-sh-01",
        temporal_group="historical_current_state",
        as_of=AS_OF,
        anchors_by_kind=anchors,
        relations=relations,
        external_id_maps=external_maps,
        domain_views=domain_views,
        assumptions=assumptions,
    )
    second = build_anchor_bundle(
        site_id="site-sh-01",
        temporal_group="historical_current_state",
        as_of=AS_OF,
        anchors_by_kind=anchors,
        relations=relations,
        external_id_maps=external_maps,
        domain_views=domain_views,
        assumptions=assumptions,
    )

    assert first["bundleVersion"] == ANCHOR_BUNDLE_VERSION
    assert first["siteId"] == "site-sh-01"
    assert first["temporalGroup"] == "historical_current_state"
    assert first["asOf"] == AS_OF
    # 主锚点按 kind、id、revision 确定性排序
    assert [item["id"] for item in first["anchors"]["PhysicalAsset"]] == [
        "asset-cnc-001",
        "asset-cnc-002",
    ]
    # 悬空关系被裁剪，只保留双端锚点都存在的关系
    assert len(first["relations"]) == 1
    assert first["relations"][0]["target"]["id"] == "asset-cnc-001"
    # 映射按确定性顺序排列且无冲突
    assert [item["externalSystem"] for item in first["externalIdMaps"]] == ["ERP", "MES"]
    receipt = first["hashReceipt"]
    assert receipt["hashSpecVersion"] == "sc-cdm-canonical-json/v1"
    hashes = receipt["inputHashes"]
    assert set(hashes) == {
        "anchorSha256",
        "assumptionsSha256",
        "layout2dViewSha256",
        "vsmCanvasSha256",
    }
    # 专业视图与假设只用于独立哈希 / 随包回执，不混入主锚点集合
    assert "domainViews" in first
    assert "assumptions" in first
    assert set(first["anchors"]) == {"PhysicalAsset", "ManufacturingRole", "Site"}

    assert _canonical_bytes(first) == _canonical_bytes(second)
    report = verify_anchor_bundle(first)
    assert report.passed, [issue.to_dict() for issue in report.issues]
    assert report.has_code(E_ANCHOR_BUNDLE_HASH_MISMATCH) is False
    assert report.has_code(E_ANCHOR_BUNDLE_LEAKAGE) is False
    assert report.has_code(E_EXTERNAL_ID_MAP_INVALID) is False


def test_view_and_assumption_hashes_are_isolated_from_anchor_sha256() -> None:
    anchors = _base_anchors()
    views_a = {
        "layout_2d": _view(
            "layout_2d",
            [{"targetRef": _ref("PhysicalAsset", "asset-cnc-001"), "canvas_x": 10}],
        ),
        "vsm_canvas": _view(
            "vsm_canvas",
            [{"targetRef": _ref("Site", "site-sh-01"), "vsm_note": "版本甲"}],
        ),
    }
    views_b = copy.deepcopy(views_a)
    views_b["vsm_canvas"]["records"][0]["vsm_note"] = "版本乙"
    views_c = copy.deepcopy(views_a)
    views_c["layout_2d"]["records"][0]["canvas_x"] = 999
    assumptions_b = _valid_assumptions()
    assumptions_b["assumptions"][0]["conceptualTolerance"] = 0.25

    base = build_anchor_bundle(
        site_id="site-sh-01",
        temporal_group="historical_current_state",
        as_of=AS_OF,
        anchors_by_kind=anchors,
        domain_views=views_a,
        assumptions=_valid_assumptions(),
    )
    changed_vsm = build_anchor_bundle(
        site_id="site-sh-01",
        temporal_group="historical_current_state",
        as_of=AS_OF,
        anchors_by_kind=anchors,
        domain_views=views_b,
        assumptions=_valid_assumptions(),
    )
    changed_layout = build_anchor_bundle(
        site_id="site-sh-01",
        temporal_group="historical_current_state",
        as_of=AS_OF,
        anchors_by_kind=anchors,
        domain_views=views_c,
        assumptions=_valid_assumptions(),
    )
    changed_assumptions = build_anchor_bundle(
        site_id="site-sh-01",
        temporal_group="historical_current_state",
        as_of=AS_OF,
        anchors_by_kind=anchors,
        domain_views=views_a,
        assumptions=assumptions_b,
    )

    base_hashes = base["hashReceipt"]["inputHashes"]
    anchor_sha = base_hashes["anchorSha256"]
    for variant in (changed_vsm, changed_layout, changed_assumptions):
        assert variant["hashReceipt"]["inputHashes"]["anchorSha256"] == anchor_sha
        assert verify_anchor_bundle(variant).passed

    vsm_hashes = changed_vsm["hashReceipt"]["inputHashes"]
    assert vsm_hashes["vsmCanvasSha256"] != base_hashes["vsmCanvasSha256"]
    assert vsm_hashes["layout2dViewSha256"] == base_hashes["layout2dViewSha256"]

    layout_hashes = changed_layout["hashReceipt"]["inputHashes"]
    assert layout_hashes["layout2dViewSha256"] != base_hashes["layout2dViewSha256"]
    assert layout_hashes["vsmCanvasSha256"] == base_hashes["vsmCanvasSha256"]

    assumption_hashes = changed_assumptions["hashReceipt"]["inputHashes"]
    assert assumption_hashes["assumptionsSha256"] != base_hashes["assumptionsSha256"]
    assert assumption_hashes["vsmCanvasSha256"] == base_hashes["vsmCanvasSha256"]


def test_tampered_anchor_and_dangling_relation_are_rejected_on_verify() -> None:
    bundle = build_anchor_bundle(
        site_id="site-sh-01",
        temporal_group="historical_current_state",
        as_of=AS_OF,
        anchors_by_kind=_base_anchors(),
        relations=[
            {
                "relationFamily": "ROLE_BOUND_TO_ASSET",
                "source": _ref("ManufacturingRole", "role-cnc-01"),
                "target": _ref("PhysicalAsset", "asset-cnc-001"),
            }
        ],
    )
    assert verify_anchor_bundle(bundle).passed

    tampered = copy.deepcopy(bundle)
    tampered["anchors"]["PhysicalAsset"][0]["assetClass"] = "TAMPERED_CLASS"
    report = verify_anchor_bundle(tampered)
    assert not report.passed
    assert report.has_code(E_ANCHOR_BUNDLE_HASH_MISMATCH)

    dangling = copy.deepcopy(bundle)
    dangling["relations"].append(
        {
            "relationFamily": "ROLE_BOUND_TO_ASSET",
            "source": _ref("ManufacturingRole", "role-cnc-01"),
            "target": _ref("PhysicalAsset", "asset-cnc-001", "rev-999"),
        }
    )
    dangling_report = verify_anchor_bundle(dangling)
    assert not dangling_report.passed
    assert dangling_report.has_code(E_ANCHOR_BUNDLE_INVALID)
    assert any("悬空" in issue.message for issue in dangling_report.issues)


def test_bidirectional_leakage_guard_blocks_private_fields_on_build_and_verify() -> None:
    canvas_leak = _asset("asset-leak-1")
    canvas_leak["canvas_x"] = 12
    with pytest.raises(AnchorBundleError) as exc_canvas:
        build_anchor_bundle(
            site_id="site-sh-01",
            temporal_group="historical_current_state",
            as_of=AS_OF,
            anchors_by_kind={"PhysicalAsset": [canvas_leak]},
        )
    assert exc_canvas.value.code == E_ANCHOR_BUNDLE_LEAKAGE

    volume_leak = _material(plannedVolumePerPeriod=1200)
    with pytest.raises(AnchorBundleError) as exc_volume:
        build_anchor_bundle(
            site_id="site-sh-01",
            temporal_group="historical_current_state",
            as_of=AS_OF,
            anchors_by_kind={"MaterialDefinition": [volume_leak]},
        )
    assert exc_volume.value.code == E_ANCHOR_BUNDLE_LEAKAGE

    with pytest.raises(AnchorBundleError) as exc_view:
        build_anchor_bundle(
            site_id="site-sh-01",
            temporal_group="historical_current_state",
            as_of=AS_OF,
            anchors_by_kind=_base_anchors(),
            domain_views={
                "layout_2d": _view(
                    "layout_2d",
                    [
                        {
                            "targetRef": _ref("PhysicalAsset", "asset-dangling"),
                            "canvas_x": 1,
                        }
                    ],
                )
            },
        )
    assert exc_view.value.code == E_ANCHOR_BUNDLE_LEAKAGE

    bad_assumptions = {
        "assumptions": [
            {
                "assumptionId": "AS-BAD",
                "authorityStatus": "approved",
                "conceptualTolerance": 0.2,
            }
        ]
    }
    with pytest.raises(AnchorBundleError) as exc_assumptions:
        build_anchor_bundle(
            site_id="site-sh-01",
            temporal_group="historical_current_state",
            as_of=AS_OF,
            anchors_by_kind=_base_anchors(),
            assumptions=bad_assumptions,
        )
    assert exc_assumptions.value.code == E_ANCHOR_BUNDLE_LEAKAGE

    valid_bundle = build_anchor_bundle(
        site_id="site-sh-01",
        temporal_group="historical_current_state",
        as_of=AS_OF,
        anchors_by_kind=_base_anchors(),
    )
    tampered = copy.deepcopy(valid_bundle)
    tampered["anchors"]["PhysicalAsset"][0]["plannedVolumePerPeriod"] = 888
    report = verify_anchor_bundle(tampered)
    assert not report.passed
    assert report.has_code(E_ANCHOR_BUNDLE_LEAKAGE)
    assert any("plannedVolumePerPeriod" in issue.message for issue in report.issues)


def test_time_slicing_and_production_source_redline() -> None:
    late_asset = _asset("asset-late", recordedAt="2026-12-28T05:00:00Z")
    planned_asset = _asset(
        "asset-planned",
        temporalGroup="planned_future",
        recordedAt="2026-12-28T01:00:00Z",
    )
    bundle = build_anchor_bundle(
        site_id="site-sh-01",
        temporal_group="historical_current_state",
        as_of="2026-12-28T02:00:00Z",
        anchors_by_kind={
            "Site": [_site()],
            "PhysicalAsset": [late_asset, planned_asset, _asset("asset-on-time")],
        },
    )
    assert [item["id"] for item in bundle["anchors"]["PhysicalAsset"]] == [
        "asset-on-time"
    ]
    assert verify_anchor_bundle(bundle).passed

    # 兼容 Python 3.10 末尾小写 z
    lower_z_bundle = build_anchor_bundle(
        site_id="site-sh-01",
        temporal_group="historical_current_state",
        as_of="2026-12-28t02:00:00z",
        anchors_by_kind=_base_anchors(),
    )
    assert verify_anchor_bundle(lower_z_bundle).passed

    non_production_anchors = [
        _asset(
            "asset-sim",
            dataOrigin="simulation",
            authorityStatus="candidate_not_approved",
        ),
        _asset(
            "asset-demo",
            dataOrigin="synthetic_demo",
            authorityStatus="candidate_not_approved",
        ),
        _asset(
            "asset-candidate",
            dataOrigin="production",
            authorityStatus="candidate_not_approved",
        ),
    ]
    for anchor in non_production_anchors:
        with pytest.raises(AnchorBundleError) as exc_info:
            build_anchor_bundle(
                site_id="site-sh-01",
                temporal_group="historical_current_state",
                as_of=AS_OF,
                anchors_by_kind={"PhysicalAsset": [anchor]},
            )
        assert exc_info.value.code == E_ANCHOR_BUNDLE_INVALID
        assert "非生产或未批准" in exc_info.value.message

    mixed = build_anchor_bundle(
        site_id="site-sh-01",
        temporal_group="historical_current_state",
        as_of=AS_OF,
        anchors_by_kind={"PhysicalAsset": non_production_anchors},
        allow_non_production=True,
    )
    assert len(mixed["anchors"]["PhysicalAsset"]) == 3
    assert verify_anchor_bundle(mixed).passed

    with pytest.raises(AnchorBundleError) as exc_empty_site:
        build_anchor_bundle(
            site_id="   ",
            temporal_group="historical_current_state",
            as_of=AS_OF,
            anchors_by_kind={},
        )
    assert exc_empty_site.value.code == E_ANCHOR_BUNDLE_INVALID

    with pytest.raises(AnchorBundleError) as exc_group:
        build_anchor_bundle(
            site_id="site-sh-01",
            temporal_group="future_unknown",
            as_of=AS_OF,
            anchors_by_kind={},
        )
    assert exc_group.value.code == E_ANCHOR_BUNDLE_INVALID

    for naive_or_bad in ("2026-12-28T02:00:00", "not-a-time", "2026-12-28"):
        with pytest.raises(AnchorBundleError) as exc_time:
            build_anchor_bundle(
                site_id="site-sh-01",
                temporal_group="historical_current_state",
                as_of=naive_or_bad,
                anchors_by_kind={},
            )
        assert exc_time.value.code == E_ANCHOR_BUNDLE_INVALID

    bad_recorded = _asset("asset-bad-time", recordedAt="2026-12-28 01:00:00")
    with pytest.raises(AnchorBundleError) as exc_recorded:
        build_anchor_bundle(
            site_id="site-sh-01",
            temporal_group="historical_current_state",
            as_of=AS_OF,
            anchors_by_kind={"PhysicalAsset": [bad_recorded]},
        )
    assert exc_recorded.value.code == E_ANCHOR_BUNDLE_INVALID


def _snapshot_database(conn: Any) -> dict[str, dict[str, Any]]:
    table_rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' "
        "ORDER BY name"
    ).fetchall()
    snapshot: dict[str, dict[str, Any]] = {}
    for table_row in table_rows:
        table_name = table_row[0]
        cursor = conn.execute(f'SELECT * FROM "{table_name}"')
        columns = [description[0] for description in cursor.description]
        rows = [
            {column: value for column, value in zip(columns, tuple(row))}
            for row in cursor.fetchall()
        ]
        rows.sort(
            key=lambda item: json.dumps(
                item, ensure_ascii=False, sort_keys=True, default=str
            )
        )
        digest = hashlib.sha256(
            json.dumps(
                rows, ensure_ascii=False, sort_keys=True, default=str
            ).encode("utf-8")
        ).hexdigest()
        snapshot[table_name] = {"count": len(rows), "sha256": digest}
    return snapshot


def _insert_cdm_object(conn: Any, anchor: dict[str, Any]) -> None:
    conn.execute(
        "INSERT INTO cdm_objects ("
        "kind, id, revision, external_version, mapping_ref, data_origin, authority_status, "
        "temporal_group, source_system, source_record_id, source_location, content_sha256, "
        "occurred_at, received_at, recorded_at, payload_json"
        ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            anchor["kind"],
            anchor["id"],
            anchor["revision"],
            anchor.get("externalVersion"),
            anchor.get("mappingRef"),
            anchor["dataOrigin"],
            anchor["authorityStatus"],
            anchor["temporalGroup"],
            anchor["sourceSystem"],
            anchor["sourceRecordId"],
            anchor.get("sourceLocation"),
            anchor.get("contentSha256"),
            anchor["occurredAt"],
            anchor["receivedAt"],
            anchor["recordedAt"],
            json.dumps(anchor, ensure_ascii=False, sort_keys=True),
        ),
    )


def test_export_anchor_bundle_from_ledger_is_strictly_read_only(
    ledger: UnifiedLedgerStore,
) -> None:
    site = _site()
    role = _role()
    asset = _asset()
    runtime = {
        "kind": "OperationExecution",
        "id": "exec-001",
        "revision": "rev-001",
        "dataOrigin": "production",
        "authorityStatus": "approved",
        "temporalGroup": "historical_current_state",
        "sourceSystem": "MES",
        "sourceRecordId": "rec-exec-001",
        "occurredAt": "2026-12-28T01:00:00Z",
        "receivedAt": "2026-12-28T01:00:05Z",
        "recordedAt": "2026-12-28T01:00:06Z",
    }
    with ledger.conn:
        for anchor in (site, role, asset, runtime):
            _insert_cdm_object(ledger.conn, anchor)
        ledger.conn.execute(
            "INSERT INTO canonical_relations ("
            "edge_id, relation_family, source_kind, source_id, source_revision, "
            "target_kind, target_id, target_revision, write_zone, data_origin, "
            "authority_status, recorded_at"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "edge-role-asset",
                "ROLE_BOUND_TO_ASSET",
                "ManufacturingRole",
                "role-cnc-01",
                "rev-001",
                "PhysicalAsset",
                "asset-cnc-001",
                "rev-001",
                "official",
                "production",
                "approved",
                "2026-12-28T01:00:07Z",
            ),
        )
        ledger.conn.execute(
            "INSERT INTO canonical_relations ("
            "edge_id, relation_family, source_kind, source_id, source_revision, "
            "target_kind, target_id, target_revision, write_zone, data_origin, "
            "authority_status, recorded_at"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "edge-dangling",
                "ROLE_BOUND_TO_ASSET",
                "ManufacturingRole",
                "role-cnc-01",
                "rev-001",
                "PhysicalAsset",
                "asset-not-in-ledger",
                "rev-001",
                "official",
                "production",
                "approved",
                "2026-12-28T01:00:08Z",
            ),
        )

    db_path = Path(ledger.db_path)
    before_memory = _snapshot_database(ledger.conn)
    before_bytes = db_path.read_bytes()

    bundle = export_anchor_bundle_from_ledger(
        ledger,
        site_id="site-sh-01",
        temporal_group="historical_current_state",
        as_of=AS_OF,
    )

    after_memory = _snapshot_database(ledger.conn)
    after_bytes = db_path.read_bytes()
    assert before_memory == after_memory
    assert before_bytes == after_bytes

    assert set(bundle["anchors"]) == {
        "PhysicalAsset",
        "ManufacturingRole",
        "Site",
    }
    assert [item["id"] for item in bundle["anchors"]["PhysicalAsset"]] == [
        "asset-cnc-001"
    ]
    assert len(bundle["relations"]) == 1
    assert bundle["relations"][0]["relationFamily"] == "ROLE_BOUND_TO_ASSET"
    assert bundle["relations"][0]["target"]["id"] == "asset-cnc-001"
    assert bundle["externalIdMaps"] == []
    assert verify_anchor_bundle(bundle).passed


def test_external_id_map_validation_conflicts_and_registry_queries() -> None:
    role_target = _ref("ManufacturingRole", "role-cnc-01")
    asset_target = _ref("PhysicalAsset", "asset-cnc-001", "rev-002")
    mes_role = _map_record(
        external_system="MES",
        external_id="EXT-1",
        external_version=None,
        mapping_ref="map-mes-1",
        target_ref=role_target,
    )
    erp_role = _map_record(
        external_system="ERP",
        external_id="ERP-ROLE-01",
        external_version="v1",
        mapping_ref="map-erp-1",
        target_ref=role_target,
    )
    mes_role_v2 = _map_record(
        external_system="MES",
        external_id="EXT-1",
        external_version="v2",
        mapping_ref="map-mes-2",
        target_ref=asset_target,
        status="DEPRECATED",
    )

    batch_report = validate_external_id_map_batch([mes_role, erp_role, mes_role_v2])
    assert batch_report.passed, [issue.to_dict() for issue in batch_report.issues]

    registry = ExternalIdMapRegistry([mes_role_v2, erp_role, mes_role])
    assert registry.resolve_external("MES", "EXT-1") == role_target
    assert registry.resolve_external("MES", "EXT-1", "v2") == asset_target
    assert registry.resolve_external("MES", "EXT-999") is None

    by_target = registry.find_by_target(role_target)
    assert [record["externalSystem"] for record in by_target] == ["ERP", "MES"]
    assert registry.find_by_target(asset_target)[0]["externalId"] == "EXT-1"
    assert registry.find_by_target(_ref("PhysicalAsset", "unknown")) == []
    assert [record["externalSystem"] for record in registry.list_records()] == [
        "ERP",
        "MES",
        "MES",
    ]

    # 冲突映射：同 (externalSystem, externalId, externalVersion) 指向不同 targetRef
    conflict = _map_record(
        external_system="MES",
        external_id="EXT-1",
        external_version=None,
        mapping_ref="map-mes-conflict",
        target_ref=asset_target,
    )
    conflict_report = validate_external_id_map_batch([mes_role, conflict])
    assert not conflict_report.passed
    assert conflict_report.has_code(E_EXTERNAL_ID_MAP_CONFLICT)
    with pytest.raises(AnchorBundleError) as exc_registry_conflict:
        registry.add(conflict)
    assert exc_registry_conflict.value.code == E_EXTERNAL_ID_MAP_CONFLICT

    # 不同 externalVersion 不冲突
    versioned_conflict = copy.deepcopy(mes_role)
    versioned_conflict["externalVersion"] = "v2"
    versioned_conflict["mappingRef"] = "map-v2"
    versioned_conflict["targetRef"] = asset_target
    assert validate_external_id_map_batch([mes_role, versioned_conflict]).passed

    # 动态修订别名拦截
    for alias in ("latest", "LATEST", "current", "HEAD", "draft-latest"):
        dynamic = _map_record(target_ref=_ref("PhysicalAsset", "asset-cnc-001", alias))
        report = validate_external_id_map_record(dynamic)
        assert not report.passed
        assert report.has_code(E_EXTERNAL_ID_MAP_INVALID)
        assert any("动态修订别名" in issue.message for issue in report.issues)

    # 存在 externalVersion 却缺 mappingRef
    missing_mapping = _map_record()
    missing_mapping.pop("mappingRef")
    missing_report = validate_external_id_map_record(missing_mapping)
    assert not missing_report.passed
    assert missing_report.has_code(E_EXTERNAL_ID_MAP_INVALID)
    assert any("mappingRef" in issue.message for issue in missing_report.issues)

    # 非法 status
    bad_status = _map_record(status="RETIRED")
    bad_status_report = validate_external_id_map_record(bad_status)
    assert not bad_status_report.passed
    assert bad_status_report.has_code(E_EXTERNAL_ID_MAP_INVALID)

    # 缺 targetRef 字段
    bad_target = _map_record(target_ref={"kind": "PhysicalAsset", "id": "asset-1"})
    bad_target_report = validate_external_id_map_record(bad_target)
    assert not bad_target_report.passed
    assert bad_target_report.has_code(E_EXTERNAL_ID_MAP_INVALID)

    with pytest.raises(AnchorBundleError) as exc_registry_invalid:
        registry.add(bad_status)
    assert exc_registry_invalid.value.code == E_EXTERNAL_ID_MAP_INVALID

    # build_anchor_bundle 对非法/冲突映射显式拒绝
    with pytest.raises(AnchorBundleError) as exc_build_invalid:
        build_anchor_bundle(
            site_id="site-sh-01",
            temporal_group="historical_current_state",
            as_of=AS_OF,
            anchors_by_kind=_base_anchors(),
            external_id_maps=[bad_status],
        )
    assert exc_build_invalid.value.code == E_EXTERNAL_ID_MAP_INVALID

    with pytest.raises(AnchorBundleError) as exc_build_conflict:
        build_anchor_bundle(
            site_id="site-sh-01",
            temporal_group="historical_current_state",
            as_of=AS_OF,
            anchors_by_kind=_base_anchors(),
            external_id_maps=[mes_role, conflict],
        )
    assert exc_build_conflict.value.code == E_EXTERNAL_ID_MAP_CONFLICT

    # verify_anchor_bundle 校验内嵌映射冲突
    bundle = build_anchor_bundle(
        site_id="site-sh-01",
        temporal_group="historical_current_state",
        as_of=AS_OF,
        anchors_by_kind=_base_anchors(),
        external_id_maps=[mes_role],
    )
    assert verify_anchor_bundle(bundle).passed
    tampered_maps = copy.deepcopy(bundle)
    tampered_maps["externalIdMaps"].append(conflict)
    map_verify_report = verify_anchor_bundle(tampered_maps)
    assert not map_verify_report.passed
    assert map_verify_report.has_code(E_EXTERNAL_ID_MAP_CONFLICT)
    # P1-02 强化后，包头摘要 envelopeSha256 覆盖 externalIdMaps，篡改后同时报哈希不匹配
    assert map_verify_report.has_code(E_ANCHOR_BUNDLE_HASH_MISMATCH)
