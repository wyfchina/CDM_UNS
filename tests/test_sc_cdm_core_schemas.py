"""sc-cdm-core 共享轻量主锚点 Schema 包验收测试。"""

from __future__ import annotations

import ast
import copy
import json
import sys
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from referencing import Registry, Resource

ROOT_DIR = Path(__file__).resolve().parents[1]
PACKAGES_DIR = ROOT_DIR / "packages"
PACKAGE_DIR = PACKAGES_DIR / "sc_cdm_core"
SCHEMAS_DIR = PACKAGE_DIR / "schemas"
if str(PACKAGES_DIR) not in sys.path:
    sys.path.insert(0, str(PACKAGES_DIR))

from sc_cdm_core import (  # noqa: E402
    ANCHOR_SCHEMA_NAMES,
    COMMON_SCHEMA_REL_PATH,
    load_schema,
    map_external_origin,
)


def _load_registry() -> tuple[Registry[Any], dict[str, dict[str, Any]]]:
    resources: list[tuple[str, Resource[Any]]] = []
    docs: dict[str, dict[str, Any]] = {}
    for path in sorted(SCHEMAS_DIR.rglob("*.schema.json")):
        rel = path.relative_to(SCHEMAS_DIR).as_posix()
        doc = json.loads(path.read_text(encoding="utf-8"))
        Draft202012Validator.check_schema(doc)
        docs[rel] = doc
        resources.append((doc["$id"], Resource.from_contents(doc)))
    return Registry().with_resources(resources), docs


REGISTRY, SCHEMA_DOCS = _load_registry()


def _validator(rel_path: str) -> Draft202012Validator:
    return Draft202012Validator(SCHEMA_DOCS[rel_path], registry=REGISTRY)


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
            calibrationStatus="VALID",
            calibrationValidUntil="2027-12-31T00:00:00Z",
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
            unitVolumeM3=0.001,
            unitsPerPallet=24,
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
                },
                {
                    "componentMaterialRef": _ref("MaterialDefinition", "MAT-BOLT-M8"),
                    "qtyPerParent": 8,
                    "uom": "pcs",
                },
            ],
        ),
        "BOPRoute": _envelope(
            "BOPRoute",
            "route-thr-001",
            routeCode="ROUTE-THR-001",
            materialRef=material_ref,
            operations=[
                {"sequenceNo": 10, "operationRef": operation_ref},
                {"sequenceNo": 20, "operationRef": _ref("OperationDefinition", "OP-INSP-01")},
            ],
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
                {"shiftCode": "S1", "startHHMM": "08:00", "endHHMM": "16:00", "breakMinutes": 30, "durationHours": 8},
                {"shiftCode": "S2", "startHHMM": "16:00", "endHHMM": "00:00", "breakMinutes": 30, "durationHours": 8},
            ],
            effectiveHoursPerDay=16.0,
            exceptions=[
                {"date": "2027-01-01", "kind": "holiday", "note": "元旦", "workingHours": 0}
            ],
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


def test_schema_documents_are_valid_draft_2020_12_and_complete() -> None:
    assert COMMON_SCHEMA_REL_PATH in SCHEMA_DOCS
    assert len(ANCHOR_SCHEMA_NAMES) == 10
    for name in ANCHOR_SCHEMA_NAMES:
        rel = f"anchors/{name}.schema.json"
        assert rel in SCHEMA_DOCS, f"缺少锚点 Schema：{rel}"
        doc = SCHEMA_DOCS[rel]
        assert doc["$schema"] == "https://json-schema.org/draft/2020-12/schema"
        assert doc.get("unevaluatedProperties") is False
        assert len(doc["allOf"]) == 2
        assert doc["allOf"][0]["$ref"].endswith("common/metadata.schema.json#/$defs/BaseEntity")
        branch = doc["allOf"][1]
        assert branch["type"] == "object"
        assert "additionalProperties" not in branch
        assert "additionalProperties" not in json.dumps(doc, ensure_ascii=False)


def test_metadata_schema_defines_required_envelope_primitives() -> None:
    defs = SCHEMA_DOCS[COMMON_SCHEMA_REL_PATH]["$defs"]
    for key in ("BusinessCode", "IdentityRef", "DataOrigin", "AuthorityStatus", "TemporalGroup", "BaseEntity"):
        assert key in defs, f"metadata.schema.json 缺少 $defs.{key}"
    assert defs["BusinessCode"]["maxLength"] == 128
    assert defs["DataOrigin"]["enum"] == ["production", "synthetic_demo", "simulation"]
    assert defs["AuthorityStatus"]["enum"] == ["approved", "field_verified", "candidate_not_approved"]
    assert defs["TemporalGroup"]["enum"] == [
        "historical_current_state",
        "planned_future",
        "projected_suggestion",
    ]
    excluded = defs["IdentityRef"]["properties"]["revision"]["not"]["enum"]
    assert {"latest", "current", "head", "newest", "default", "draft-latest", "LATEST"} <= set(excluded)


@pytest.mark.parametrize("name", ANCHOR_SCHEMA_NAMES)
def test_positive_anchor_payloads_pass_schema(name: str) -> None:
    payload = POSITIVE_ANCHORS[name]
    assert not list(_validator(f"anchors/{name}.schema.json").iter_errors(payload))


def test_operation_definition_standard_refs_allows_empty_or_omitted_at_l0() -> None:
    validator = _validator("anchors/OperationDefinition.schema.json")
    omitted = copy.deepcopy(POSITIVE_ANCHORS["OperationDefinition"])
    assert "standardRefs" not in omitted
    assert not list(validator.iter_errors(omitted))
    empty = copy.deepcopy(omitted)
    empty["standardRefs"] = []
    assert not list(validator.iter_errors(empty))


def test_physical_asset_not_required_without_calibration_valid_until_passes() -> None:
    payload = copy.deepcopy(POSITIVE_ANCHORS["PhysicalAsset"])
    payload["calibrationStatus"] = "NOT_REQUIRED"
    payload.pop("calibrationValidUntil")
    assert "calibrationValidUntil" not in payload
    assert not list(_validator("anchors/PhysicalAsset.schema.json").iter_errors(payload))


def test_material_definition_optional_physical_facts_may_be_omitted() -> None:
    payload = copy.deepcopy(POSITIVE_ANCHORS["MaterialDefinition"])
    for optional_field in ("unitWeightKg", "unitVolumeM3", "unitsPerPallet"):
        payload.pop(optional_field)
    assert not list(_validator("anchors/MaterialDefinition.schema.json").iter_errors(payload))


@pytest.mark.parametrize(
    ("anchor", "field", "bad_value"),
    [
        ("Site", "siteType", "WORKSHOP"),
        ("ManufacturingRole", "spaceClass", "machining"),
        ("MaterialDefinition", "materialClass", "RawMaterial"),
    ],
)
def test_controlled_enums_reject_unknown_values(anchor: str, field: str, bad_value: str) -> None:
    payload = copy.deepcopy(POSITIVE_ANCHORS[anchor])
    payload[field] = bad_value
    errors = list(_validator(f"anchors/{anchor}.schema.json").iter_errors(payload))
    assert errors, f"{anchor}.{field}={bad_value!r} 应被受控枚举拒绝"


@pytest.mark.parametrize(
    ("anchor", "field", "expected"),
    [
        ("Site", "siteType", ["SUPPLIER", "FACTORY", "DC", "CROSS_DOCK", "CUSTOMER"]),
        (
            "ManufacturingRole",
            "spaceClass",
            ["workstation", "storage", "dock", "buffer", "inspection", "utility"],
        ),
        ("MaterialDefinition", "materialClass", ["finished_good", "wip", "raw_material", "sku"]),
    ],
)
def test_controlled_enum_definitions_match_anchor_spec(anchor: str, field: str, expected: list[str]) -> None:
    branch = SCHEMA_DOCS[f"anchors/{anchor}.schema.json"]["allOf"][1]
    assert branch["properties"][field]["enum"] == expected


def test_bom_component_and_calendar_subfields_match_anchor_spec() -> None:
    bom_items = SCHEMA_DOCS["anchors/BOMDefinition.schema.json"]["allOf"][1]["properties"]["components"]["items"]
    assert bom_items["required"] == ["componentMaterialRef", "qtyPerParent", "uom"]
    assert bom_items["properties"]["qtyPerParent"]["exclusiveMinimum"] == 0
    scrap = bom_items["properties"]["standardScrapRate"]
    assert scrap["minimum"] == 0 and scrap["exclusiveMaximum"] == 1
    assert "standardScrapRate" not in bom_items["required"]

    cal = SCHEMA_DOCS["anchors/CalendarProfile.schema.json"]["allOf"][1]["properties"]
    shift = cal["shifts"]["items"]
    assert shift["required"] == ["startHHMM", "endHHMM", "breakMinutes"]
    assert set(shift["properties"]) == {"shiftCode", "startHHMM", "endHHMM", "breakMinutes", "durationHours"}
    assert shift["properties"]["breakMinutes"] == {"type": "integer", "minimum": 0}
    exception = cal["exceptions"]["items"]
    assert exception["required"] == ["date", "kind"]
    assert set(exception["properties"]) == {"date", "kind", "note", "workingHours"}


def test_calendar_profile_supports_24_00_end_and_optional_timezone_exceptions() -> None:
    branch = SCHEMA_DOCS["anchors/CalendarProfile.schema.json"]["allOf"][1]
    assert set(branch["required"]) == {
        "calendarCode",
        "displayName",
        "workdaysPerWeek",
        "shifts",
        "effectiveHoursPerDay",
    }
    assert "timezone" in branch["properties"]
    assert "exceptions" in branch["properties"]
    shift_props = branch["properties"]["shifts"]["items"]["properties"]
    assert shift_props["startHHMM"]["pattern"] == "^(?:[01]\\d|2[0-3]):[0-5]\\d$"
    assert shift_props["endHHMM"]["pattern"] == "^(?:(?:[01]\\d|2[0-3]):[0-5]\\d|24:00)$"

    payload = copy.deepcopy(POSITIVE_ANCHORS["CalendarProfile"])
    payload["shifts"] = [
        {"shiftCode": "DAY", "startHHMM": "08:00", "endHHMM": "20:00", "breakMinutes": 60},
        {"shiftCode": "NIGHT", "startHHMM": "20:00", "endHHMM": "24:00", "breakMinutes": 30},
    ]
    payload.pop("timezone")
    payload.pop("exceptions")
    assert not list(_validator("anchors/CalendarProfile.schema.json").iter_errors(payload))

    bad_timezone = copy.deepcopy(POSITIVE_ANCHORS["CalendarProfile"])
    bad_timezone["timezone"] = ""
    assert list(_validator("anchors/CalendarProfile.schema.json").iter_errors(bad_timezone))

    bad_exception = copy.deepcopy(POSITIVE_ANCHORS["CalendarProfile"])
    bad_exception["exceptions"] = [{"date": "2027/01/01", "kind": "holiday"}]
    assert list(_validator("anchors/CalendarProfile.schema.json").iter_errors(bad_exception))


@pytest.mark.parametrize(
    ("field", "bad_value"),
    [
        ("startHHMM", "24:00"),
        ("endHHMM", "24:01"),
    ],
)
def test_calendar_profile_rejects_invalid_shift_time_boundaries(field: str, bad_value: str) -> None:
    payload = copy.deepcopy(POSITIVE_ANCHORS["CalendarProfile"])
    payload["shifts"] = [{"startHHMM": "08:00", "endHHMM": "16:00", "breakMinutes": 30}]
    payload["shifts"][0][field] = bad_value
    errors = list(_validator("anchors/CalendarProfile.schema.json").iter_errors(payload))
    assert errors, f"shifts[0].{field}={bad_value!r} 应被拒绝"


def test_bop_route_supports_product_code_and_parallel_join_topology() -> None:
    branch = SCHEMA_DOCS["anchors/BOPRoute.schema.json"]["allOf"][1]
    assert branch["required"] == ["routeCode", "materialRef", "operations"]
    assert branch["properties"]["productCode"]["$ref"].endswith("metadata.schema.json#/$defs/BusinessCode")
    operation_props = branch["properties"]["operations"]["items"]["properties"]
    assert operation_props["parallelGroup"] == {"type": "string", "minLength": 1}
    assert operation_props["predecessorOperationRefs"]["type"] == "array"
    assert operation_props["predecessorOperationRefs"]["items"]["$ref"].endswith(
        "metadata.schema.json#/$defs/IdentityRef"
    )

    payload = copy.deepcopy(POSITIVE_ANCHORS["BOPRoute"])
    payload["productCode"] = "PROD-VALVE-X200"
    payload["operations"] = [
        {
            "sequenceNo": 10,
            "operationRef": _ref("OperationDefinition", "OP-P1"),
            "parallelGroup": "machining-parallel",
        },
        {
            "sequenceNo": 20,
            "operationRef": _ref("OperationDefinition", "OP-P2"),
            "parallelGroup": "machining-parallel",
        },
        {
            "sequenceNo": 30,
            "operationRef": _ref("OperationDefinition", "OP-P3"),
            "predecessorOperationRefs": [
                _ref("OperationDefinition", "OP-P1"),
                _ref("OperationDefinition", "OP-P2"),
            ],
        },
    ]
    assert not list(_validator("anchors/BOPRoute.schema.json").iter_errors(payload))

    bad_parallel = copy.deepcopy(payload)
    bad_parallel["operations"][0]["parallelGroup"] = ""
    assert list(_validator("anchors/BOPRoute.schema.json").iter_errors(bad_parallel))

    bad_predecessor = copy.deepcopy(payload)
    bad_predecessor["operations"][2]["predecessorOperationRefs"][0]["revision"] = "latest"
    assert list(_validator("anchors/BOPRoute.schema.json").iter_errors(bad_predecessor))


@pytest.mark.parametrize(
    ("anchor", "omitted_fields", "expected_required"),
    [
        ("MaterialDefinition", ("materialFamily", "baseUnit"), {"materialCode", "displayName", "materialClass"}),
        ("ManufacturingRole", ("siteRef",), {"roleCode", "displayName", "hierarchyScope"}),
        (
            "OperationDefinition",
            (
                "standardCycleTimeSec",
                "standardChangeoverSec",
                "standardYieldRate",
                "requiredRoleCapabilities",
            ),
            {"operationCode", "operationName"},
        ),
        (
            "PhysicalAsset",
            ("profileCode", "manufacturer", "modelName"),
            {"assetSerialNumber", "assetClass", "calibrationStatus"},
        ),
        ("Site", ("timezone", "regionCode"), {"siteCode", "displayName", "siteType"}),
    ],
)
def test_relaxed_non_core_required_fields_may_be_omitted(
    anchor: str,
    omitted_fields: tuple[str, ...],
    expected_required: set[str],
) -> None:
    branch = SCHEMA_DOCS[f"anchors/{anchor}.schema.json"]["allOf"][1]
    assert set(branch["required"]) == expected_required
    for field in omitted_fields:
        assert field in branch["properties"], f"{anchor}.{field} 应保留为可选属性"
        assert field not in branch["required"]

    payload = copy.deepcopy(POSITIVE_ANCHORS[anchor])
    for field in omitted_fields:
        payload.pop(field)
    assert not list(_validator(f"anchors/{anchor}.schema.json").iter_errors(payload))


@pytest.mark.parametrize(
    ("field", "bad_value"),
    [
        ("id", "WO\nBAD"),
        ("id", "W" * 129),
        ("id", " WO-SPACE "),
        ("siteCode", "SITE\tBAD"),
    ],
)
def test_business_code_rejects_control_chars_overlength_and_outer_spaces(field: str, bad_value: str) -> None:
    payload = copy.deepcopy(POSITIVE_ANCHORS["Site"])
    payload[field] = bad_value
    errors = list(_validator("anchors/Site.schema.json").iter_errors(payload))
    assert errors, f"{field}={bad_value!r} 应被 BusinessCode 拒绝"


@pytest.mark.parametrize("alias", ["latest", "current", "head", "newest", "default", "draft-latest", "LATEST"])
def test_dynamic_revision_aliases_are_rejected(alias: str) -> None:
    site = copy.deepcopy(POSITIVE_ANCHORS["Site"])
    site["revision"] = alias
    assert list(_validator("anchors/Site.schema.json").iter_errors(site))

    work_order = copy.deepcopy(POSITIVE_ANCHORS["WorkOrder"])
    work_order["materialRef"]["revision"] = alias
    assert list(_validator("anchors/WorkOrder.schema.json").iter_errors(work_order))


@pytest.mark.parametrize(
    ("anchor", "extra_field", "extra_value"),
    [
        ("Site", "vcCatalogAsset", {"assetId": "VC-001"}),
        ("MaterialDefinition", "plannedVolumePerPeriod", 1200),
        ("WorkOrder", "conceptualTolerance", {"lower": 1, "upper": 2}),
    ],
)
def test_undeclared_top_level_fields_are_blocked_by_unevaluated_properties(
    anchor: str, extra_field: str, extra_value: Any
) -> None:
    payload = copy.deepcopy(POSITIVE_ANCHORS[anchor])
    payload[extra_field] = extra_value
    errors = list(_validator(f"anchors/{anchor}.schema.json").iter_errors(payload))
    assert errors
    assert any(error.validator == "unevaluatedProperties" for error in errors)


@pytest.mark.parametrize(
    "forbidden_field",
    [
        "plannedVolumePerPeriod",
        "periodUnit",
        "unit_value",
        "daily_demand",
        "mix_ratio",
        "subjectiveWeight",
    ],
)
def test_material_definition_does_not_declare_planning_or_value_leak_fields(forbidden_field: str) -> None:
    doc = SCHEMA_DOCS["anchors/MaterialDefinition.schema.json"]
    properties = doc["allOf"][1]["properties"]
    assert forbidden_field not in properties
    payload = copy.deepcopy(POSITIVE_ANCHORS["MaterialDefinition"])
    payload[forbidden_field] = 1
    errors = list(_validator("anchors/MaterialDefinition.schema.json").iter_errors(payload))
    assert any(error.validator == "unevaluatedProperties" for error in errors)


def test_unknown_data_origin_enum_is_rejected() -> None:
    payload = copy.deepcopy(POSITIVE_ANCHORS["Site"])
    payload["dataOrigin"] = "guess"
    assert list(_validator("anchors/Site.schema.json").iter_errors(payload))


def test_origin_mapping_known_and_unknown_enums() -> None:
    assert map_external_origin("VSMTool", "system_export") == ("production", "candidate_not_approved")
    assert map_external_origin("VSMTool", "system_export", connector_approved=False) == (
        "production",
        "candidate_not_approved",
    )
    assert map_external_origin("VSMTool", "system_export", connector_approved=True) == (
        "production",
        "approved",
    )
    # 只有显式布尔 True 才升级 system_export；非布尔真值不放开防线
    assert map_external_origin("VSMTool", "system_export", connector_approved=1) == (
        "production",
        "candidate_not_approved",
    )
    assert map_external_origin("VSMTool", "stopwatch") == ("production", "field_verified")
    assert map_external_origin("VSMTool", "stopwatch", connector_approved=True) == (
        "production",
        "field_verified",
    )
    estimate = map_external_origin("VSMTool", "estimate")
    assert estimate[0] in {"simulation", "synthetic_demo"}
    assert estimate[1] == "candidate_not_approved"
    assert map_external_origin("VSMTool", "estimate", connector_approved=True) == estimate
    # 大小写与前后空白归一化后仍应命中显式登记项
    assert map_external_origin(" vsmtool ", " STOPWATCH ") == ("production", "field_verified")

    for system, raw_value in [
        ("VSMTool", "unknown_enum"),
        ("VSMTool", ""),
        ("UnknownTool", "system_export"),
    ]:
        with pytest.raises(ValueError):
            map_external_origin(system, raw_value)
    with pytest.raises(ValueError):
        map_external_origin("VSMTool", None)  # type: ignore[arg-type]


def test_package_pyproject_declares_only_jsonschema_runtime_dependency() -> None:
    content = (PACKAGE_DIR / "pyproject.toml").read_text(encoding="utf-8")
    assert "jsonschema>=4.20,<5.0" in content
    dependencies_block = content.split("dependencies = [", 1)[1].split("]", 1)[0]
    deps = [line.strip().strip('",') for line in dependencies_block.splitlines() if line.strip()]
    assert deps == ["jsonschema>=4.20,<5.0"]
    assert "sc-cdm-core" in content
    assert 'version = "0.3.0"' in content


def test_sc_cdm_core_has_zero_imports_of_repo_upper_modules() -> None:
    forbidden_top_level = {
        "control_plane",
        "adapters",
        "ledger",
        "pipeline",
        "core",
        "profiles",
        "scripts",
        "simulator",
        "tests",
    }
    violations: list[str] = []
    py_files = sorted(PACKAGE_DIR.rglob("*.py"))
    assert py_files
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


def test_shared_anchor_package_does_not_include_layout_only_or_leak_fields() -> None:
    forbidden_anchor_kinds = {
        "HandlingEquipmentProfile",
        "MaterialFlowSpec",
        "SpatialConstraintRule",
        "ZoneObservation",
        "EvaluatorProfile",
    }
    assert len(ANCHOR_SCHEMA_NAMES) == 10
    assert forbidden_anchor_kinds.isdisjoint(ANCHOR_SCHEMA_NAMES)
    schema_files = {path.name for path in (SCHEMAS_DIR / "anchors").glob("*.schema.json")}
    assert schema_files == {f"{name}.schema.json" for name in ANCHOR_SCHEMA_NAMES}
    material_props = SCHEMA_DOCS["anchors/MaterialDefinition.schema.json"]["allOf"][1]["properties"]
    assert {"plannedVolumePerPeriod", "periodUnit"}.isdisjoint(material_props)


def test_load_schema_rejects_path_traversal() -> None:
    with pytest.raises(ValueError):
        load_schema("../core/errors.py")
    with pytest.raises(FileNotFoundError):
        load_schema("anchors/Missing.schema.json")