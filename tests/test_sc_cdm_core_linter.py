"""sc-cdm-core 校验器、防渗漏扫描器与分视图哈希回执验收测试。"""

from __future__ import annotations

import ast
import copy
import hashlib
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any

import pytest

ROOT_DIR = Path(__file__).resolve().parents[1]
PACKAGES_DIR = ROOT_DIR / "packages"
PACKAGE_DIR = PACKAGES_DIR / "sc_cdm_core"
if str(PACKAGES_DIR) not in sys.path:
    sys.path.insert(0, str(PACKAGES_DIR))

import sc_cdm_core  # noqa: E402
from sc_cdm_core import (  # noqa: E402
    ALLOWED_VIEW_DOMAINS,
    ANCHOR_FORBIDDEN_KEY_PREFIXES,
    ANCHOR_SCHEMA_NAMES,
    AUTHORITY_KEY_OWNER,
    HASH_SPEC_VERSION,
    build_hash_receipt,
    canonical_sha256,
    compute_input_hashes,
    get_anchor_allowed_keys,
    scan_anchor_leakage,
    scan_assumptions,
    scan_domain_view_leakage,
    validate_anchor,
    validate_anchor_bundle,
    verify_input_hashes,
)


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


def _positive_anchors() -> dict[str, dict[str, Any]]:
    site_ref = _ref("Site", "SITE-SH-01")
    material_ref = _ref("MaterialDefinition", "MAT-AL-6061")
    operation_ref = _ref("OperationDefinition", "OP-CNC-01")
    bom_ref = _ref("BOMDefinition", "BOM-THR-001")
    bop_ref = _ref("BOPRoute", "ROUTE-THR-001")
    return {
        "Site": _envelope(
            "Site",
            "site-sh-01",
            siteCode="SITE-SH-01",
            displayName="上海一号工厂",
            siteType="FACTORY",
            timezone="Asia/Shanghai",
            regionCode="CN-SH",
        ),
        "ManufacturingRole": _envelope(
            "ManufacturingRole",
            "role-cnc-01",
            roleCode="ROLE-CNC-01",
            displayName="数控车削工位",
            siteRef=site_ref,
            hierarchyScope={"workCenter": "WC-MACHINING", "workUnit": "WU-CNC-01"},
            spaceClass="workstation",
            capabilityTags=["CNC", "TURNING"],
        ),
        "PhysicalAsset": _envelope(
            "PhysicalAsset",
            "asset-cnc-001",
            assetSerialNumber="CNC-SN-2026-001",
            assetClass="CNC_LATHE",
            profileCode="EQP-CNC-V1",
            manufacturer="ExampleMachine",
            modelName="EX-320",
            calibrationStatus="NOT_REQUIRED",
        ),
        "MaterialDefinition": _envelope(
            "MaterialDefinition",
            "mat-al-6061",
            materialCode="MAT-AL-6061",
            displayName="6061 铝合金棒料",
            materialFamily="Aluminum Alloy",
            materialClass="raw_material",
            baseUnit="kg",
            unitWeightKg=2.7,
        ),
        "BOMDefinition": _envelope(
            "BOMDefinition",
            "bom-thr-001",
            bomCode="BOM-THR-001",
            parentMaterialRef=material_ref,
            components=[
                {
                    "componentMaterialRef": _ref("MaterialDefinition", "MAT-SEAL-001"),
                    "qtyPerParent": 2,
                    "uom": "pcs",
                    "standardScrapRate": 0.02,
                }
            ],
        ),
        "BOPRoute": _envelope(
            "BOPRoute",
            "route-thr-001",
            routeCode="ROUTE-THR-001",
            materialRef=material_ref,
            operations=[{"sequenceNo": 10, "operationRef": operation_ref}],
        ),
        "OperationDefinition": _envelope(
            "OperationDefinition",
            "op-cnc-01",
            operationCode="OP-CNC-01",
            operationName="数控车削",
            requiredRoleCapabilities=["CNC", "TURNING"],
            standardCycleTimeSec=120.5,
            standardChangeoverSec=15.0,
            standardYieldRate=0.98,
        ),
        "CalendarProfile": _envelope(
            "CalendarProfile",
            "cal-sh-3shift",
            calendarCode="CAL-SH-3SHIFT",
            displayName="上海工厂三班日历",
            timezone="Asia/Shanghai",
            workdaysPerWeek=5,
            shifts=[
                {
                    "shiftCode": "S1",
                    "startHHMM": "08:00",
                    "endHHMM": "16:00",
                    "breakMinutes": 30,
                    "durationHours": 8,
                }
            ],
            effectiveHoursPerDay=8.0,
            exceptions=[{"date": "2027-01-01", "kind": "holiday", "note": "元旦", "workingHours": 0}],
        ),
        "OrderDemand": _envelope(
            "OrderDemand",
            "demand-2026-001",
            traceId="TRACE-DEMAND-001",
            customerSiteRef=_ref("Site", "SITE-CUST-01"),
            materialRef=material_ref,
            qty=100,
            uom="pcs",
            createdAt="2026-12-28T01:10:00Z",
            dueAt="2027-01-15T01:00:00Z",
        ),
        "WorkOrder": _envelope(
            "WorkOrder",
            "wo-2026-001",
            workOrderCode="WO-2026-001",
            traceId="TRACE-DEMAND-001",
            siteRef=site_ref,
            materialRef=material_ref,
            plannedQty=50,
            adoptedBopRef=bop_ref,
            adoptedBomRef=bom_ref,
            earliestStartAt="2027-01-02T00:00:00Z",
            dueAt="2027-01-15T01:00:00Z",
            priority=1,
        ),
    }


POSITIVE_ANCHORS = _positive_anchors()


def _anchor_index() -> set[tuple[str, str, str]]:
    return {
        (anchor["kind"], anchor["id"], anchor["revision"])
        for anchor in POSITIVE_ANCHORS.values()
    }


def _view_doc(domain: str, records: list[dict[str, Any]]) -> dict[str, Any]:
    return {"viewDomain": domain, "records": records}


def _valid_view_record(kind: str = "PhysicalAsset", ident: str = "asset-cnc-001") -> dict[str, Any]:
    return {"targetRef": _ref(kind, ident), "note": "view-only"}


# ---------------------------------------------------------------------------
# 校验器
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", ANCHOR_SCHEMA_NAMES)
def test_all_ten_positive_anchors_pass_validate_and_leakage_scan(name: str) -> None:
    obj = POSITIVE_ANCHORS[name]
    assert validate_anchor(obj) == []
    assert validate_anchor(obj, name) == []
    assert scan_anchor_leakage(obj) == []
    assert scan_anchor_leakage(obj, allowed_keys=get_anchor_allowed_keys(name)) == []


def test_get_anchor_allowed_keys_union_and_unknown_kind() -> None:
    site_keys = get_anchor_allowed_keys("Site")
    assert {"kind", "id", "revision", "standardMapping"} <= site_keys
    assert {"siteCode", "displayName", "siteType", "timezone", "regionCode"} <= site_keys
    assert "plannedVolumePerPeriod" not in site_keys

    material_keys = get_anchor_allowed_keys("MaterialDefinition")
    assert "materialCode" in material_keys
    assert "plannedVolumePerPeriod" not in material_keys
    assert "subjectiveWeight" not in material_keys

    physical_asset_keys = get_anchor_allowed_keys("PhysicalAsset")
    assert "calibrationStatus" in physical_asset_keys
    assert "calibrationValidUntil" in physical_asset_keys

    with pytest.raises(ValueError):
        get_anchor_allowed_keys("UnknownAnchor")
    with pytest.raises(ValueError):
        get_anchor_allowed_keys("")


def test_validate_anchor_returns_chinese_errors_for_schema_violations() -> None:
    missing = copy.deepcopy(POSITIVE_ANCHORS["Site"])
    missing.pop("siteCode")
    errors = validate_anchor(missing)
    assert errors
    assert any("缺少必填字段" in error and "siteCode" in error for error in errors)

    extra = copy.deepcopy(POSITIVE_ANCHORS["Site"])
    extra["canvas_x"] = 1
    errors = validate_anchor(extra)
    assert errors
    assert any("未在 Schema 中声明" in error and "canvas_x" in error for error in errors)

    bad_revision = copy.deepcopy(POSITIVE_ANCHORS["Site"])
    bad_revision["revision"] = "latest"
    assert validate_anchor(bad_revision)


def test_validate_anchor_checks_kind_consistency_and_invalid_input() -> None:
    assert validate_anchor("not-a-dict")  # type: ignore[arg-type]
    assert any("未知主锚点类型" in error for error in validate_anchor(POSITIVE_ANCHORS["Site"], "UnknownKind"))
    mismatched = validate_anchor(POSITIVE_ANCHORS["Site"], "WorkOrder")
    assert any("期望锚点类型不一致" in error for error in mismatched)


def test_validate_anchor_bundle_valid_duplicate_and_invalid_shapes() -> None:
    bundle = {"Site": [copy.deepcopy(POSITIVE_ANCHORS["Site"])]}
    assert validate_anchor_bundle(bundle) == []

    duplicate = copy.deepcopy(POSITIVE_ANCHORS["Site"])
    errors = validate_anchor_bundle({"Site": [POSITIVE_ANCHORS["Site"], duplicate]})
    assert any("重复的主锚点身份" in error for error in errors)
    assert any("Site" in error and "site-sh-01" in error for error in errors)

    same_id_other_revision = copy.deepcopy(POSITIVE_ANCHORS["Site"])
    same_id_other_revision["revision"] = "rev-002"
    assert validate_anchor_bundle({"Site": [POSITIVE_ANCHORS["Site"], same_id_other_revision]}) == []

    other_kind_same_identity = copy.deepcopy(POSITIVE_ANCHORS["Site"])
    other_kind_same_identity["kind"] = "WorkOrder"
    other_kind_same_identity["id"] = POSITIVE_ANCHORS["WorkOrder"]["id"]
    errors = validate_anchor_bundle({"WorkOrder": [POSITIVE_ANCHORS["WorkOrder"], other_kind_same_identity]})
    assert any("重复的主锚点身份" in error for error in errors)

    assert validate_anchor_bundle({"Site": "not-a-list"})  # type: ignore[dict-item]
    assert validate_anchor_bundle({"Site": ["not-a-dict"]})  # type: ignore[list-item]
    assert validate_anchor_bundle("not-a-dict")  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# 主锚点防渗漏
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "leak_key",
    ["canvas_x", "simio_table", "vcCatalogAsset", "conceptualTolerance", "plannedVolumePerPeriod"],
)
def test_anchor_leakage_blocks_required_forbidden_examples(leak_key: str) -> None:
    leaked = copy.deepcopy(POSITIVE_ANCHORS["Site"])
    leaked[leak_key] = "leaked"
    errors = scan_anchor_leakage(leaked)
    assert errors
    assert any(leak_key in error for error in errors)


@pytest.mark.parametrize("prefix", ANCHOR_FORBIDDEN_KEY_PREFIXES)
def test_anchor_leakage_blocks_every_forbidden_prefix(prefix: str) -> None:
    leaked = copy.deepcopy(POSITIVE_ANCHORS["Site"])
    leaked[f"{prefix}leak"] = 1
    errors = scan_anchor_leakage(leaked)
    assert errors
    assert any(f"{prefix}leak" in error for error in errors)
    assert len(errors) == 1, f"顶层禁用前缀 {prefix!r} 不应被重复报错：{errors}"


def test_top_level_forbidden_prefix_reported_once_but_nested_still_scanned() -> None:
    site = copy.deepcopy(POSITIVE_ANCHORS["Site"])
    site["canvas_x"] = 1
    errors = scan_anchor_leakage(site)
    assert len(errors) == 1
    assert "$.canvas_x" in errors[0] and "禁用前缀" in errors[0]

    nested = copy.deepcopy(POSITIVE_ANCHORS["PhysicalAsset"])
    nested["localExtensions"] = {"canvas_layer": 1}
    nested_errors = scan_anchor_leakage(nested)
    assert sum("canvas_layer" in error for error in nested_errors) == 1
    assert any("$.localExtensions.canvas_layer" in error for error in nested_errors)


def test_anchor_leakage_blocks_non_domain_authority_keys_and_nested_prefix() -> None:
    site = copy.deepcopy(POSITIVE_ANCHORS["Site"])
    site["calibrationStatus"] = "VALID"
    errors = scan_anchor_leakage(site)
    assert any("calibrationStatus" in error and "PhysicalAsset" in error for error in errors)

    physical_asset = copy.deepcopy(POSITIVE_ANCHORS["PhysicalAsset"])
    physical_asset["lowerLimit"] = 1.0
    errors = scan_anchor_leakage(physical_asset)
    assert any("lowerLimit" in error and "ProcessStandard" in error for error in errors)

    nested = copy.deepcopy(POSITIVE_ANCHORS["PhysicalAsset"])
    nested["localExtensions"] = {"canvas_layer": 1}
    errors = scan_anchor_leakage(nested)
    assert any("canvas_layer" in error for error in errors)

    assert scan_anchor_leakage("not-a-dict")  # type: ignore[arg-type]
    assert any("缺少非空字符串字段 kind" in error for error in scan_anchor_leakage({"id": "x"}))


# ---------------------------------------------------------------------------
# 外挂专业视图
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("domain", sorted(ALLOWED_VIEW_DOMAINS))
def test_valid_domain_views_pass_all_domains(domain: str) -> None:
    doc = _view_doc(domain, [_valid_view_record()])
    assert scan_domain_view_leakage(doc, _anchor_index()) == []


@pytest.mark.parametrize(
    ("domain", "domain_fields"),
    [
        ("layout_2d", {"canvas_x": 10, "svg_width": 800, "color_hex": "#fff"}),
        ("vsm_canvas", {"vsm_nodes": [], "svg_path": "M0 0"}),
        ("network_gis_cost", {"color_scale": "red", "cost_value": 12.5}),
        ("solver_opt", {"solver_name": "ortools", "pareto_front": []}),
        ("vc_3d", {"vcRole": "robot", "vcCatalogAsset": "robot.vcm", "vc_pose": {"x": 0}}),
        ("io_uns", {"plc_tag": "DB1.DBW0", "packmlStates": []}),
        ("des_schedule_control", {"simio_table": [], "bufferCapacity": 5}),
        ("vsm4_info", {"vsm4_metric": 1.0}),
        ("field_evidence", {"pos_x": 1.0, "canvas_marker": 2}),
        ("heatmap_viz", {"heatmap_grid": [], "pos_y": 2.0}),
        ("ot_binding_quality", {"plc_quality": "good", "opcua_status": "OK"}),
    ],
)
def test_domain_views_allow_own_domain_fields(domain: str, domain_fields: dict[str, Any]) -> None:
    record = _valid_view_record()
    record.update(domain_fields)
    assert scan_domain_view_leakage(_view_doc(domain, [record]), _anchor_index()) == []


def test_domain_view_rejects_invalid_domain_missing_or_unknown_anchor() -> None:
    doc = _view_doc("not_registered", [_valid_view_record()])
    errors = scan_domain_view_leakage(doc, _anchor_index())
    assert any("非法视图域名" in error for error in errors)

    missing_anchor = _view_doc("layout_2d", [_valid_view_record("PhysicalAsset", "asset-does-not-exist")])
    errors = scan_domain_view_leakage(missing_anchor, _anchor_index())
    assert any("引用了未登记的主锚点" in error and "asset-does-not-exist" in error for error in errors)

    malformed = _view_doc("layout_2d", [{"targetRef": {"kind": "PhysicalAsset", "id": "asset-cnc-001"}}])
    errors = scan_domain_view_leakage(malformed, _anchor_index())
    assert any("缺少或非法字段" in error and "revision" in error for error in errors)

    no_records = {"viewDomain": "layout_2d"}
    assert any("缺少记录数组" in error for error in scan_domain_view_leakage(no_records, _anchor_index()))
    assert scan_domain_view_leakage("not-a-dict", _anchor_index())  # type: ignore[arg-type]


@pytest.mark.parametrize("authority_key", sorted(AUTHORITY_KEY_OWNER))
def test_domain_view_rejects_redefining_upstream_authority_properties(authority_key: str) -> None:
    record = _valid_view_record()
    record[authority_key] = 1
    errors = scan_domain_view_leakage(_view_doc("layout_2d", [record]), _anchor_index())
    assert any(authority_key in error and "权威属性" in error for error in errors)


def test_domain_view_rejects_nested_authority_and_cross_domain_prefixes() -> None:
    nested_authority = _valid_view_record()
    nested_authority["constraints"] = {"lowerLimit": 0.5}
    errors = scan_domain_view_leakage(_view_doc("vc_3d", [nested_authority]), _anchor_index())
    assert any("constraints.lowerLimit" in error for error in errors)

    cross_prefix = _valid_view_record()
    cross_prefix["simio_table"] = []
    errors = scan_domain_view_leakage(_view_doc("layout_2d", [cross_prefix]), _anchor_index())
    assert any("simio_table" in error and "其他专业前缀键" in error for error in errors)

    vc_in_layout = _valid_view_record()
    vc_in_layout["vcCatalogAsset"] = "robot.vcm"
    errors = scan_domain_view_leakage(_view_doc("layout_2d", [vc_in_layout]), _anchor_index())
    assert any("vcCatalogAsset" in error and "vc_3d" in error for error in errors)

    vc_prefix_in_vsm = _valid_view_record()
    vc_prefix_in_vsm["vc_pose"] = {"x": 0}
    errors = scan_domain_view_leakage(_view_doc("vsm_canvas", [vc_prefix_in_vsm]), _anchor_index())
    assert any("vc_pose" in error for error in errors)


# ---------------------------------------------------------------------------
# layout_2d 原生几何视图
# ---------------------------------------------------------------------------


def _layout_geometry_doc() -> dict[str, Any]:
    return {
        "viewDomain": "layout_2d",
        "coordinateSystem": {
            "type": "cartesian2d",
            "origin": "top-left",
            "unit": "mm",
            "canvas_width": 1200,
            "canvas_height": 800,
        },
        "floorBoundary": {
            "points": [
                {"x": 0, "y": 0},
                {"x": 1200, "y": 0},
                {"x": 1200, "y": 800},
                {"x": 0, "y": 800},
            ]
        },
        "obstacles": [
            {
                "obstacleId": "OBS-1",
                "polygon": [{"pos_x": 10.0, "pos_y": 10.0}, {"pos_x": 20.0, "pos_y": 20.0}],
                "heatmap_grid": [],
            }
        ],
        "placements": [
            {
                "placementId": "PLC-1",
                "targetRef": _ref("PhysicalAsset", "asset-cnc-001"),
                "x": 100.0,
                "y": 200.0,
                "rotationDeg": 0.0,
                "canvas_layer": "main",
            }
        ],
        "aisleGraph": {
            "nodes": [{"nodeId": "A1", "pos_x": 0.0, "pos_y": 0.0}],
            "edges": [{"from": "A1", "to": "A1", "svg_path": "M0 0"}],
        },
        "flowOverrides": [
            {
                "flowId": "F1",
                "fromPlacementId": "PLC-1",
                "toPlacementId": "PLC-1",
                "color_hex": "#336699",
            }
        ],
    }


def test_layout_2d_native_geometry_passes_with_valid_placement_refs() -> None:
    doc = _layout_geometry_doc()
    assert "records" not in doc
    assert isinstance(doc["placements"], list)
    assert scan_domain_view_leakage(doc, _anchor_index()) == []


def test_layout_2d_native_geometry_rejects_dangling_or_missing_placement_ref() -> None:
    dangling = _layout_geometry_doc()
    dangling["placements"][0]["targetRef"] = _ref("PhysicalAsset", "asset-does-not-exist")
    errors = scan_domain_view_leakage(dangling, _anchor_index())
    assert any("未登记的主锚点" in error and "asset-does-not-exist" in error for error in errors)

    missing = _layout_geometry_doc()
    missing["placements"][0].pop("targetRef")
    errors = scan_domain_view_leakage(missing, _anchor_index())
    assert any("targetRef" in error and "几何引用" in error for error in errors)

    malformed = _layout_geometry_doc()
    malformed["placements"][0]["targetRef"] = {"kind": "PhysicalAsset", "id": "asset-cnc-001"}
    errors = scan_domain_view_leakage(malformed, _anchor_index())
    assert any("缺少或非法字段" in error and "revision" in error for error in errors)


def test_layout_2d_native_geometry_rejects_authority_and_cross_domain_keys() -> None:
    placement_authority = _layout_geometry_doc()
    placement_authority["placements"][0]["lowerLimit"] = 1.0
    errors = scan_domain_view_leakage(placement_authority, _anchor_index())
    assert any("lowerLimit" in error and "权威属性" in error for error in errors)

    obstacle_authority = _layout_geometry_doc()
    obstacle_authority["obstacles"][0]["calibrationStatus"] = "VALID"
    errors = scan_domain_view_leakage(obstacle_authority, _anchor_index())
    assert any("calibrationStatus" in error and "权威属性" in error for error in errors)

    cross_prefix = _layout_geometry_doc()
    cross_prefix["placements"][0]["simio_table"] = []
    errors = scan_domain_view_leakage(cross_prefix, _anchor_index())
    assert any("simio_table" in error and "其他专业前缀键" in error for error in errors)

    exclusive = _layout_geometry_doc()
    exclusive["floorBoundary"]["vcCatalogAsset"] = "robot.vcm"
    errors = scan_domain_view_leakage(exclusive, _anchor_index())
    assert any("vcCatalogAsset" in error and "vc_3d" in error for error in errors)

    top_level_leak = _layout_geometry_doc()
    top_level_leak["calibrationValidUntil"] = "2027-12-31T00:00:00Z"
    errors = scan_domain_view_leakage(top_level_leak, _anchor_index())
    assert any("calibrationValidUntil" in error and "权威属性" in error for error in errors)

    not_array = _layout_geometry_doc()
    not_array["placements"] = {"placementId": "PLC-1"}
    errors = scan_domain_view_leakage(not_array, _anchor_index())
    assert any("placements 必须是数组" in error for error in errors)


# ---------------------------------------------------------------------------
# 未批准假设
# ---------------------------------------------------------------------------


def test_assumptions_positive_and_candidate_only_enforcement() -> None:
    positive = {
        "assumptions": [
            {"assumptionId": "AS-001", "authorityStatus": "candidate_not_approved", "conceptualTolerance": 0.1}
        ]
    }
    assert scan_assumptions(positive) == []
    assert scan_assumptions({"authorityStatus": "candidate_not_approved", "id": "AS-single"}) == []
    assert scan_assumptions([]) == []

    for bad_status in ("approved", "field_verified", None):
        doc = {
            "assumptions": [
                {
                    "assumptionId": "AS-001",
                    "authorityStatus": bad_status,
                    "conceptualTolerance": 0.1,
                }
            ]
        }
        errors = scan_assumptions(doc)
        assert any("candidate_not_approved" in error and "AS-001" in error for error in errors)

    missing = {"assumptions": [{"assumptionId": "AS-002"}]}
    errors = scan_assumptions(missing)
    assert any("candidate_not_approved" in error and "AS-002" in error for error in errors)

    assert any("必须是 JSON 对象" in error for error in scan_assumptions("not-doc"))  # type: ignore[arg-type]
    assert any("记录必须是 JSON 对象" in error for error in scan_assumptions({"assumptions": ["not-a-dict"]}))


# ---------------------------------------------------------------------------
# 分视图哈希回执
# ---------------------------------------------------------------------------


def test_canonical_sha256_is_utf8_sorted_compact_and_lowercase() -> None:
    payload = {"b": 1, "a": "上海"}
    expected = hashlib.sha256('{"a":"上海","b":1}'.encode("utf-8")).hexdigest()
    digest = canonical_sha256(payload)
    assert digest == expected
    assert len(digest) == 64
    assert digest == digest.lower()
    assert canonical_sha256({"a": "上海", "b": 1}) == digest
    assert canonical_sha256({"a": "上海", "b": 2}) != digest


def test_compute_input_hashes_keys_and_values() -> None:
    anchors = {"Site": [POSITIVE_ANCHORS["Site"]]}
    minimal = compute_input_hashes(anchors)
    assert minimal == {"anchorSha256": canonical_sha256(anchors)}

    assumptions = {"assumptions": [{"assumptionId": "AS-001", "authorityStatus": "candidate_not_approved"}]}
    views = {
        "layout_2d": {"viewDomain": "layout_2d", "records": []},
        "vsm_canvas": {"viewDomain": "vsm_canvas", "records": []},
        "network_gis_cost": {"viewDomain": "network_gis_cost", "records": []},
        "vc_3d": {"viewDomain": "vc_3d", "records": []},
        "custom_domain_x": {"anything": 1},
    }
    hashes = compute_input_hashes(anchors, assumptions=assumptions, domain_views=views)
    assert hashes["anchorSha256"] == canonical_sha256(anchors)
    assert hashes["assumptionsSha256"] == canonical_sha256(assumptions)
    assert hashes["layout2dViewSha256"] == canonical_sha256(views["layout_2d"])
    assert hashes["vsmCanvasSha256"] == canonical_sha256(views["vsm_canvas"])
    assert hashes["networkCostViewSha256"] == canonical_sha256(views["network_gis_cost"])
    assert hashes["vc3dSha256"] == canonical_sha256(views["vc_3d"])
    assert hashes["customDomainXSha256"] == canonical_sha256(views["custom_domain_x"])
    assert set(hashes) == {
        "anchorSha256",
        "assumptionsSha256",
        "layout2dViewSha256",
        "vsmCanvasSha256",
        "networkCostViewSha256",
        "vc3dSha256",
        "customDomainXSha256",
    }


def test_view_hash_independence_for_vsm_canvas_and_layout_2d_modifications() -> None:
    anchors = copy.deepcopy({"Site": [POSITIVE_ANCHORS["Site"]]})
    assumptions = {"assumptions": [{"assumptionId": "AS-001", "authorityStatus": "candidate_not_approved"}]}
    base_views = {
        "layout_2d": {"viewDomain": "layout_2d", "records": [{"targetRef": _ref("PhysicalAsset", "asset-cnc-001"), "canvas_x": 1}]},
        "vsm_canvas": {"viewDomain": "vsm_canvas", "records": [{"targetRef": _ref("PhysicalAsset", "asset-cnc-001"), "vsm_nodes": []}]},
        "network_gis_cost": {"viewDomain": "network_gis_cost", "records": [{"cost_value": 1.0}]},
        "vc_3d": {"viewDomain": "vc_3d", "records": [{"targetRef": _ref("PhysicalAsset", "asset-cnc-001")}]},
    }
    base_hashes = compute_input_hashes(anchors, assumptions=assumptions, domain_views=base_views)

    modified_vsm_views = copy.deepcopy(base_views)
    modified_vsm_views["vsm_canvas"]["records"][0]["vsm_nodes"] = [{"id": "node-1"}]
    vsm_hashes = compute_input_hashes(anchors, assumptions=assumptions, domain_views=modified_vsm_views)
    assert vsm_hashes["vsmCanvasSha256"] != base_hashes["vsmCanvasSha256"]
    for unchanged in (
        "anchorSha256",
        "assumptionsSha256",
        "layout2dViewSha256",
        "networkCostViewSha256",
        "vc3dSha256",
    ):
        assert vsm_hashes[unchanged] == base_hashes[unchanged]

    modified_layout_views = copy.deepcopy(base_views)
    modified_layout_views["layout_2d"]["records"][0]["canvas_x"] = 999
    layout_hashes = compute_input_hashes(anchors, assumptions=assumptions, domain_views=modified_layout_views)
    assert layout_hashes["layout2dViewSha256"] != base_hashes["layout2dViewSha256"]
    for unchanged in (
        "anchorSha256",
        "assumptionsSha256",
        "vsmCanvasSha256",
        "networkCostViewSha256",
        "vc3dSha256",
    ):
        assert layout_hashes[unchanged] == base_hashes[unchanged]


def test_build_hash_receipt_version_and_view_independence() -> None:
    anchors = {"Site": [POSITIVE_ANCHORS["Site"]]}
    assumptions = {
        "assumptions": [{"assumptionId": "AS-001", "authorityStatus": "candidate_not_approved"}]
    }
    views = {
        "layout_2d": _layout_geometry_doc(),
        "vsm_canvas": {
            "viewDomain": "vsm_canvas",
            "records": [{"targetRef": _ref("PhysicalAsset", "asset-cnc-001"), "vsm_nodes": []}],
        },
    }
    receipt = build_hash_receipt(anchors, assumptions=assumptions, domain_views=views)
    assert HASH_SPEC_VERSION == "sc-cdm-canonical-json/v1"
    assert receipt == {
        "hashSpecVersion": HASH_SPEC_VERSION,
        "canonicalization": "json-utf8-sort-keys-compact",
        "inputHashes": compute_input_hashes(anchors, assumptions=assumptions, domain_views=views),
    }

    modified_vsm = copy.deepcopy(views)
    modified_vsm["vsm_canvas"]["records"][0]["vsm_nodes"] = [{"id": "node-1"}]
    vsm_receipt = build_hash_receipt(anchors, assumptions=assumptions, domain_views=modified_vsm)
    vsm_hashes = vsm_receipt["inputHashes"]
    assert vsm_hashes["vsmCanvasSha256"] != receipt["inputHashes"]["vsmCanvasSha256"]
    for unchanged in ("anchorSha256", "assumptionsSha256", "layout2dViewSha256"):
        assert vsm_hashes[unchanged] == receipt["inputHashes"][unchanged]

    modified_layout = copy.deepcopy(views)
    modified_layout["layout_2d"]["placements"][0]["x"] = 999.0
    layout_receipt = build_hash_receipt(
        anchors, assumptions=assumptions, domain_views=modified_layout
    )
    layout_hashes = layout_receipt["inputHashes"]
    assert layout_hashes["layout2dViewSha256"] != receipt["inputHashes"]["layout2dViewSha256"]
    for unchanged in ("anchorSha256", "assumptionsSha256", "vsmCanvasSha256"):
        assert layout_hashes[unchanged] == receipt["inputHashes"][unchanged]


def test_verify_input_hashes_reports_changed_missing_and_extra_keys() -> None:
    expected = {"anchorSha256": "a" * 64, "layout2dViewSha256": "b" * 64, "vsmCanvasSha256": "c" * 64}
    assert verify_input_hashes(expected, copy.deepcopy(expected)) == []

    changed = copy.deepcopy(expected)
    changed["layout2dViewSha256"] = "d" * 64
    errors = verify_input_hashes(expected, changed)
    assert len(errors) == 1
    assert "layout2dViewSha256" in errors[0] and "不匹配" in errors[0]

    missing = copy.deepcopy(expected)
    missing.pop("vsmCanvasSha256")
    errors = verify_input_hashes(expected, missing)
    assert len(errors) == 1
    assert "缺失哈希键" in errors[0] and "vsmCanvasSha256" in errors[0]

    extra = copy.deepcopy(expected)
    extra["extraViewSha256"] = "e" * 64
    errors = verify_input_hashes(expected, extra)
    assert len(errors) == 1
    assert "预期外哈希键" in errors[0] and "extraViewSha256" in errors[0]

    combined = {"anchorSha256": "x" * 64, "extraViewSha256": "e" * 64}
    errors = verify_input_hashes(expected, combined)
    assert len(errors) == 4
    assert any("anchorSha256" in error for error in errors)
    assert any("layout2dViewSha256" in error and "缺失" in error for error in errors)
    assert any("vsmCanvasSha256" in error and "缺失" in error for error in errors)
    assert any("extraViewSha256" in error for error in errors)
    assert verify_input_hashes("bad", {})  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# 分层隔离与独立 wheel 打包冒烟
# ---------------------------------------------------------------------------


def test_sc_cdm_core_has_zero_imports_of_repo_upper_modules() -> None:
    forbidden_top_level = {
        "core",
        "control_plane",
        "adapters",
        "ledger",
        "pipeline",
        "profiles",
        "scripts",
        "tests",
    }
    violations: list[str] = []
    py_files = sorted(PACKAGE_DIR.rglob("*.py"))
    assert {path.name for path in py_files} >= {"__init__.py", "validator.py", "linter.py", "views.py"}
    for py_file in py_files:
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.split(".")[0] in forbidden_top_level:
                        violations.append(f"{py_file.relative_to(ROOT_DIR)}: import {alias.name}")
            elif isinstance(node, ast.ImportFrom):
                if node.level == 0 and node.module and node.module.split(".")[0] in forbidden_top_level:
                    violations.append(f"{py_file.relative_to(ROOT_DIR)}: from {node.module} import ...")
    assert violations == []


def test_public_exports_include_w1_02_core_symbols() -> None:
    for symbol in (
        "get_anchor_allowed_keys",
        "validate_anchor",
        "validate_anchor_bundle",
        "ANCHOR_FORBIDDEN_KEY_PREFIXES",
        "AUTHORITY_KEY_OWNER",
        "scan_anchor_leakage",
        "scan_domain_view_leakage",
        "scan_assumptions",
        "canonical_sha256",
        "compute_input_hashes",
        "verify_input_hashes",
        "HASH_SPEC_VERSION",
        "build_hash_receipt",
    ):
        assert symbol in sc_cdm_core.__all__
        assert hasattr(sc_cdm_core, symbol)


def test_planning_scenario_domain_and_prefixes() -> None:
    from sc_cdm_core import DOMAIN_VIEW_HASH_KEYS, get_view_hash_key

    assert "planning_scenario" in ALLOWED_VIEW_DOMAINS
    assert "planning_" in ANCHOR_FORBIDDEN_KEY_PREFIXES
    assert "scenario_" in ANCHOR_FORBIDDEN_KEY_PREFIXES
    assert DOMAIN_VIEW_HASH_KEYS["planning_scenario"] == "planningScenarioSha256"
    assert get_view_hash_key("planning_scenario") == "planningScenarioSha256"

    site = POSITIVE_ANCHORS["Site"]
    anchor_index = {(site["kind"], site["id"], site["revision"])}
    good_view = {
        "viewDomain": "planning_scenario",
        "records": [
            {
                "targetRef": {
                    "kind": site["kind"],
                    "id": site["id"],
                    "revision": site["revision"],
                },
                "planning_horizonDays": 30,
                "scenario_name": "peak-demand",
                "conceptual_notes": "未冻结情景参数",
            }
        ],
    }
    assert scan_domain_view_leakage(good_view, anchor_index) == []

    bad_cross_domain = {
        "viewDomain": "planning_scenario",
        "records": [
            {
                "targetRef": {
                    "kind": site["kind"],
                    "id": site["id"],
                    "revision": site["revision"],
                },
                "vsm_cycleTimeSec": 12.5,
            }
        ],
    }
    assert scan_domain_view_leakage(bad_cross_domain, anchor_index)


def test_sc_cdm_core_independent_wheel_build_smoke(tmp_path: Path) -> None:
    source_copy = tmp_path / "sc_cdm_core_src"
    shutil.copytree(
        PACKAGE_DIR,
        source_copy,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "build", "*.egg-info"),
    )
    wheel_dir = tmp_path / "wheels"
    wheel_dir.mkdir()
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "wheel",
            "--no-deps",
            "--wheel-dir",
            str(wheel_dir),
            str(source_copy),
        ],
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    wheels = list(wheel_dir.glob("sc_cdm_core-*.whl"))
    assert len(wheels) == 1
    assert wheels[0].name == "sc_cdm_core-0.3.0-py3-none-any.whl"
    with zipfile.ZipFile(wheels[0]) as archive:
        names = set(archive.namelist())
    assert "sc_cdm_core/validator.py" in names
    assert "sc_cdm_core/linter.py" in names
    assert "sc_cdm_core/views.py" in names
    assert "sc_cdm_core/client.py" in names
    assert "sc_cdm_core/schemas/common/metadata.schema.json" in names
    assert len([name for name in names if name.endswith(".schema.json")]) == 11
    # 临时构建产物仅存在于 pytest 的 /tmp 临时目录，不污染仓库。
    assert not (PACKAGE_DIR / "build").exists()
    assert not (PACKAGE_DIR / "sc_cdm_core.egg-info").exists()