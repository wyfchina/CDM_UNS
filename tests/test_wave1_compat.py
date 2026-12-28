"""W1-03 既有 CDM_UNS 对象 Schema 顶层封口、阶段性放宽与 WorkOrder 兼容映射测试。"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from core.business_rules import (
    E_OPERATION_STANDARD_REFS_REQUIRED,
    E_ROLE_HIERARCHY_SCOPE_INCOMPLETE,
    to_shared_work_order_anchor,
    validate_operation_for_execution,
    validate_role_for_uns_boundary,
    work_order_alias_map,
)
from core.errors import E_SCHEMA_VALIDATION_FAILED
from core.schema_loader import SchemaRegistryValidator

ROOT = Path(__file__).resolve().parents[1]
SCHEMAS_ROOT = ROOT / "profiles" / "schemas"
OBJECTS_DIR = SCHEMAS_ROOT / "objects"


@pytest.fixture(scope="module")
def validator() -> SchemaRegistryValidator:
    return SchemaRegistryValidator(SCHEMAS_ROOT)


@pytest.fixture(scope="module")
def positive_objects() -> dict[str, dict[str, Any]]:
    doc = json.loads((ROOT / "data" / "golden" / "positive" / "cdm_16_objects.json").read_text(encoding="utf-8"))
    return {item["kind"]: item for item in doc["objects"]}


def _validate(validator: SchemaRegistryValidator, kind: str, obj: dict[str, Any]):
    return validator.validate(f"objects/{kind}.schema.json", obj)


def test_all_object_schemas_have_top_level_seal() -> None:
    schema_files = sorted(OBJECTS_DIR.glob("*.schema.json"))
    assert len(schema_files) == 16
    for schema_file in schema_files:
        doc = json.loads(schema_file.read_text(encoding="utf-8"))
        assert doc.get("unevaluatedProperties") is False, f"{schema_file.name} 顶层缺少封口"
        assert doc.get("additionalProperties") is not False, f"{schema_file.name} 顶层误写 additionalProperties: false"
        for index, branch in enumerate(doc.get("allOf") or []):
            if isinstance(branch, dict):
                assert branch.get("additionalProperties") is not False, (
                    f"{schema_file.name} allOf[{index}] 分支误写 additionalProperties: false"
                )

    from scripts.validate_contracts import check_object_schema_top_level_seal

    ok, checked, violations = check_object_schema_top_level_seal()
    assert ok is True
    assert checked == 16
    assert violations == []


def test_positive_golden_16_objects_pass_sealed_schemas(
    validator: SchemaRegistryValidator, positive_objects: dict[str, dict[str, Any]]
) -> None:
    assert len(positive_objects) == 16
    for kind, obj in positive_objects.items():
        rep = _validate(validator, kind, obj)
        assert rep.passed, f"{kind} 正例不应被顶层封口误拦：{[issue.to_dict() for issue in rep.issues]}"


def test_unknown_private_fields_are_rejected_by_seal(
    validator: SchemaRegistryValidator, positive_objects: dict[str, dict[str, Any]]
) -> None:
    asset = copy.deepcopy(positive_objects["PhysicalAsset"])
    asset["vcCatalogAsset"] = {"catalogId": "VC-ASSET-001"}
    rep = _validate(validator, "PhysicalAsset", asset)
    assert not rep.passed
    assert rep.has_code(E_SCHEMA_VALIDATION_FAILED)

    asset_typo = copy.deepcopy(positive_objects["PhysicalAsset"])
    asset_typo["assetClassLeak"] = "ElectricNutrunner"
    assert not _validate(validator, "PhysicalAsset", asset_typo).passed

    work_order = copy.deepcopy(positive_objects["WorkOrder"])
    work_order["conceptualTolerance"] = {"lower": 1, "upper": 2}
    rep_wo = _validate(validator, "WorkOrder", work_order)
    assert not rep_wo.passed
    assert rep_wo.has_code(E_SCHEMA_VALIDATION_FAILED)

    work_order_typo = copy.deepcopy(positive_objects["WorkOrder"])
    work_order_typo["targetQty"] = 1
    assert not _validate(validator, "WorkOrder", work_order_typo).passed


def test_temporal_group_is_required_and_enum_constrained(
    validator: SchemaRegistryValidator, positive_objects: dict[str, dict[str, Any]]
) -> None:
    metadata = json.loads((SCHEMAS_ROOT / "common" / "metadata.schema.json").read_text(encoding="utf-8"))
    temporal_def = metadata["$defs"]["TemporalGroup"]
    assert temporal_def["enum"] == ["historical_current_state", "planned_future", "projected_suggestion"]
    base_entity = metadata["$defs"]["BaseEntity"]
    assert base_entity["properties"]["temporalGroup"] == {"$ref": "#/$defs/TemporalGroup"}
    assert "temporalGroup" in base_entity["required"]

    without_temporal = copy.deepcopy(positive_objects["PhysicalAsset"])
    without_temporal.pop("temporalGroup")
    assert not _validate(validator, "PhysicalAsset", without_temporal).passed

    with_planned = copy.deepcopy(without_temporal)
    with_planned["temporalGroup"] = "planned_future"
    assert _validate(validator, "PhysicalAsset", with_planned).passed

    with_invalid = copy.deepcopy(without_temporal)
    with_invalid["temporalGroup"] = "future_unknown"
    assert not _validate(validator, "PhysicalAsset", with_invalid).passed


def test_operation_definition_planning_standard_refs_relaxed_but_execution_gate_blocks(
    validator: SchemaRegistryValidator, positive_objects: dict[str, dict[str, Any]]
) -> None:
    base = copy.deepcopy(positive_objects["OperationDefinition"])
    assert validate_operation_for_execution(base).passed

    without_refs = copy.deepcopy(base)
    without_refs.pop("standardRefs")
    assert _validate(validator, "OperationDefinition", without_refs).passed
    rep_missing = validate_operation_for_execution(without_refs)
    assert not rep_missing.passed and rep_missing.has_code(E_OPERATION_STANDARD_REFS_REQUIRED)

    empty_refs = copy.deepcopy(base)
    empty_refs["standardRefs"] = []
    assert _validate(validator, "OperationDefinition", empty_refs).passed
    rep_empty = validate_operation_for_execution(empty_refs)
    assert not rep_empty.passed and rep_empty.has_code(E_OPERATION_STANDARD_REFS_REQUIRED)

    invalid_refs = copy.deepcopy(base)
    invalid_refs["standardRefs"] = [{"kind": "ProcessStandard", "id": "std-torque-32nm"}]
    assert not validate_operation_for_execution(invalid_refs).passed


def test_manufacturing_role_l0_scope_relaxed_but_uns_boundary_requires_five_levels(
    validator: SchemaRegistryValidator, positive_objects: dict[str, dict[str, Any]]
) -> None:
    full_role = copy.deepcopy(positive_objects["ManufacturingRole"])
    assert validate_role_for_uns_boundary(full_role).passed

    l0_role = copy.deepcopy(full_role)
    l0_role["hierarchyScope"].pop("workCenter")
    l0_role["hierarchyScope"].pop("workUnit")
    assert _validate(validator, "ManufacturingRole", l0_role).passed
    rep = validate_role_for_uns_boundary(l0_role)
    assert not rep.passed
    assert rep.has_code(E_ROLE_HIERARCHY_SCOPE_INCOMPLETE)
    assert {issue.path for issue in rep.issues} == {
        "$.object.hierarchyScope.workCenter",
        "$.object.hierarchyScope.workUnit",
    }

    missing_area = copy.deepcopy(l0_role)
    missing_area["hierarchyScope"].pop("area")
    assert not _validate(validator, "ManufacturingRole", missing_area).passed
    assert not validate_role_for_uns_boundary(missing_area).passed

    blank_unit = copy.deepcopy(full_role)
    blank_unit["hierarchyScope"]["workUnit"] = "  "
    assert not validate_role_for_uns_boundary(blank_unit).passed


def test_work_order_alias_map_is_deterministic_and_isolated() -> None:
    expected = {
        "targetQuantity": "plannedQty",
        "productCode": "materialRef",
        "adoptedBopRouteRef": "adoptedBopRef",
    }
    first = work_order_alias_map()
    assert first == expected
    first["targetQuantity"] = "mutated"
    assert work_order_alias_map() == expected


def test_to_shared_work_order_anchor_requires_mapped_material_ref(
    validator: SchemaRegistryValidator, positive_objects: dict[str, dict[str, Any]]
) -> None:
    legacy = copy.deepcopy(positive_objects["WorkOrder"])
    assert _validate(validator, "WorkOrder", legacy).passed
    snapshot = copy.deepcopy(legacy)

    # 未传 material_ref 且仅有字符串 productCode：不得把字符串写入 materialRef，必须明确报错
    with pytest.raises(ValueError, match="MaterialDefinition"):
        to_shared_work_order_anchor(legacy)

    material_ref = {
        "kind": "MaterialDefinition",
        "id": "MAT-SAT-THRUSTER-ASSY",
        "revision": "rev-001",
    }
    shared = to_shared_work_order_anchor(legacy, material_ref=material_ref)
    assert legacy == snapshot  # 不修改入参
    assert shared["plannedQty"] == legacy["targetQuantity"]
    assert shared["materialRef"] == material_ref
    assert shared["adoptedBopRef"] == legacy["adoptedBopRouteRef"]
    assert "productCode" not in shared
    for legacy_field in ("targetQuantity", "productCode", "adoptedBopRouteRef"):
        assert legacy_field not in shared
    for unchanged_field in ("kind", "id", "revision", "workOrderCode", "frozenToleranceSpecs", "standardMapping"):
        assert shared[unchanged_field] == legacy[unchanged_field]
    assert to_shared_work_order_anchor(legacy, material_ref=material_ref) == shared
    assert work_order_alias_map()["productCode"] == "materialRef"

    already_shared = copy.deepcopy(shared)
    assert to_shared_work_order_anchor(already_shared) == shared
    assert to_shared_work_order_anchor(already_shared, material_ref=material_ref) == shared

    conflicting_ref = copy.deepcopy(legacy)
    conflicting_ref["materialRef"] = {
        "kind": "MaterialDefinition",
        "id": "MAT-OTHER",
        "revision": "rev-001",
    }
    with pytest.raises(ValueError):
        to_shared_work_order_anchor(conflicting_ref, material_ref=material_ref)

    for invalid_ref in (
        {"kind": "Product", "id": "MAT-001", "revision": "rev-001"},
        {"kind": "MaterialDefinition", "id": "", "revision": "rev-001"},
        {"kind": "MaterialDefinition", "id": "MAT-001", "revision": "  "},
        {"kind": "MaterialDefinition", "id": "MAT-001"},
        "SAT-THRUSTER-ASSY",
    ):
        with pytest.raises(ValueError):
            to_shared_work_order_anchor(legacy, material_ref=invalid_ref)  # type: ignore[arg-type]

    # P3-2：动态修订别名必须给出与 docstring/实际校验一致的明确错误文案
    with pytest.raises(ValueError, match="动态修订别名") as exc_info:
        to_shared_work_order_anchor(
            legacy,
            material_ref={"kind": "MaterialDefinition", "id": "MAT-001", "revision": "latest"},
        )
    assert "且 revision 不得为动态修订别名" in str(exc_info.value)

    conflicting = copy.deepcopy(legacy)
    conflicting["plannedQty"] = 999
    with pytest.raises(ValueError):
        to_shared_work_order_anchor(conflicting, material_ref=material_ref)

    with pytest.raises(TypeError):
        to_shared_work_order_anchor(["not", "a", "dict"])  # type: ignore[arg-type]