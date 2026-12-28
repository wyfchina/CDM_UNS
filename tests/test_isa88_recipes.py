"""W2-03 ISA-88 专题扩展：受控程序包（EC-030）与参数配方（EC-031）验收测试。"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from core.errors import E_SCHEMA_VALIDATION_FAILED
from core.recipe_rules import (
    E_PROGRAM_PACKAGE_DUPLICATE_FILE,
    E_PROGRAM_PACKAGE_EMPTY_RELEASE,
    E_PROGRAM_PACKAGE_INVALID_PATH,
    E_RECIPE_PARAM_DUPLICATE_POINT,
    E_RECIPE_PARAM_INVALID_NUMBER,
    E_RECIPE_PARAM_INVALID_RANGE,
    E_RECIPE_PARAM_SETPOINT_OUT_OF_RANGE,
    E_RECIPE_PARAM_UNIT_MISSING,
    evaluate_measurement_against_recipe,
    validate_control_recipe,
    validate_program_package,
)
from core.schema_loader import SchemaRegistryValidator

ROOT_DIR = Path(__file__).resolve().parents[1]
SCHEMAS_ROOT = ROOT_DIR / "profiles" / "schemas"
OBJECTS_DIR = SCHEMAS_ROOT / "objects"
PROGRAM_PACKAGE_SCHEMA = "extensions/isa88/ProgramPackage.schema.json"
CONTROL_RECIPE_SCHEMA = "extensions/isa88/ControlRecipe.schema.json"

VALID_SHA256 = "a" * 64
VALID_SHA256_2 = "0123456789abcdef" * 4


@pytest.fixture(scope="module")
def validator() -> SchemaRegistryValidator:
    return SchemaRegistryValidator(SCHEMAS_ROOT)


def _ref(kind: str, ident: str, revision: str = "rev-001") -> dict[str, str]:
    return {"kind": kind, "id": ident, "revision": revision}


def _envelope(kind: str, ident: str, **extra: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "kind": kind,
        "id": ident,
        "revision": "rev-001",
        "dataOrigin": "production",
        "authorityStatus": "approved",
        "sourceSystem": "MES",
        "sourceRecordId": f"rec-{ident}",
        "occurredAt": "2026-12-28T01:00:00Z",
        "receivedAt": "2026-12-28T01:00:05Z",
        "recordedAt": "2026-12-28T01:00:06Z",
        "temporalGroup": "historical_current_state",
        "standardMapping": {
            "sourceStandard": "ISA-88",
            "standardEntity": kind,
            "mappingType": "enterprise_extension",
        },
    }
    payload.update(extra)
    return payload


def _program_package() -> dict[str, Any]:
    return _envelope(
        "ProgramPackage",
        "pkg-nc-001",
        programCode="PP-NC-001",
        programType="NC",
        packageStatus="RELEASED",
        files=[
            {"relativePath": "main/O1001.nc", "sha256": VALID_SHA256, "sizeBytes": 4096},
            {"relativePath": "sub/checksum.txt", "sha256": VALID_SHA256_2, "sizeBytes": 0},
        ],
        compatibleAssetClasses=["CNC_LATHE", "NUTRUNNER"],
        compatibleOperationRefs=[_ref("OperationDefinition", "op-cnc-01")],
        description="数控车削受控程序包",
    )


def _control_recipe() -> dict[str, Any]:
    return _envelope(
        "ControlRecipe",
        "recipe-thr-001",
        recipeCode="CR-THR-001",
        recipeStatus="RELEASED",
        targetOperationRef=_ref("OperationDefinition", "op-heat-treat-01"),
        parameters=[
            {
                "pointId": "pt-torque-nm",
                "parameterName": "目标扭矩",
                "setpointValue": 32.0,
                "engineeringUnit": "N·m",
                "lowerLimit": 30.0,
                "upperLimit": 34.0,
                "phaseCode": "P_TIGHTEN",
            },
            {
                "pointId": "pt-furnace-temp-c",
                "parameterName": "目标炉温",
                "setpointValue": 850.0,
                "engineeringUnit": "°C",
                "lowerLimit": 840.0,
                "upperLimit": 860.0,
                "phaseCode": "P_HEAT",
            },
        ],
        programPackageRef=_ref("ProgramPackage", "pkg-nc-001"),
        applicableCapabilities=["CNC", "TURNING"],
        description="热处理与拧紧参数配方",
    )


def test_extension_schemas_are_loaded_without_touching_16_core_objects(validator: SchemaRegistryValidator) -> None:
    keys = validator.schema_keys
    assert PROGRAM_PACKAGE_SCHEMA in keys
    assert CONTROL_RECIPE_SCHEMA in keys

    object_files = sorted(OBJECTS_DIR.glob("*.schema.json"))
    assert len(object_files) == 16
    assert [p.name for p in object_files] == sorted(
        [
            "AsBuiltRelation.schema.json",
            "BOPRoute.schema.json",
            "DataPointDefinition.schema.json",
            "InspectionRecord.schema.json",
            "ManufacturingRole.schema.json",
            "MaterialLot.schema.json",
            "Nonconformance.schema.json",
            "OperationDefinition.schema.json",
            "OperationExecution.schema.json",
            "PhysicalAsset.schema.json",
            "PointBinding.schema.json",
            "ProcessParameterRecord.schema.json",
            "ProcessStandard.schema.json",
            "ProductSN.schema.json",
            "QualityGateRelease.schema.json",
            "WorkOrder.schema.json",
        ]
    )
    assert not (OBJECTS_DIR / "ProgramPackage.schema.json").exists()
    assert not (OBJECTS_DIR / "ControlRecipe.schema.json").exists()

    for rel_path, expected_id in (
        (PROGRAM_PACKAGE_SCHEMA, "urn:cdm-uns:schema:extensions/isa88/ProgramPackage.schema.json"),
        (CONTROL_RECIPE_SCHEMA, "urn:cdm-uns:schema:extensions/isa88/ControlRecipe.schema.json"),
    ):
        doc = json.loads((SCHEMAS_ROOT / rel_path).read_text(encoding="utf-8"))
        assert doc["$schema"] == "https://json-schema.org/draft/2020-12/schema"
        assert doc["$id"] == expected_id
        assert doc.get("unevaluatedProperties") is False
        assert doc.get("additionalProperties") is not False
        assert doc["allOf"][0]["$ref"] == "urn:cdm-uns:schema:common/metadata.schema.json#/$defs/BaseEntity"


def test_program_package_positive_passes_schema_and_rules(validator: SchemaRegistryValidator) -> None:
    pkg = _program_package()
    schema_rep = validator.validate(PROGRAM_PACKAGE_SCHEMA, pkg)
    assert schema_rep.passed, [issue.to_dict() for issue in schema_rep.issues]
    rule_rep = validate_program_package(pkg)
    assert rule_rep.passed, [issue.to_dict() for issue in rule_rep.issues]


def test_control_recipe_positive_passes_schema_and_rules(validator: SchemaRegistryValidator) -> None:
    recipe = _control_recipe()
    schema_rep = validator.validate(CONTROL_RECIPE_SCHEMA, recipe)
    assert schema_rep.passed, [issue.to_dict() for issue in schema_rep.issues]
    rule_rep = validate_control_recipe(recipe)
    assert rule_rep.passed, [issue.to_dict() for issue in rule_rep.issues]


def test_evaluate_measurement_pass_fail_and_na(validator: SchemaRegistryValidator) -> None:
    recipe = _control_recipe()
    assert validator.validate(CONTROL_RECIPE_SCHEMA, recipe).passed

    passed = evaluate_measurement_against_recipe(
        recipe,
        point_id="pt-torque-nm",
        measured_value=32.15,
        phase_code="P_TIGHTEN",
    )
    assert passed["matched"] is True
    assert passed["resultCode"] == "PASS"
    assert passed["setpointValue"] == 32.0
    assert passed["lowerLimit"] == 30.0
    assert passed["upperLimit"] == 34.0
    assert passed["engineeringUnit"] == "N·m"
    assert passed["reason"]

    boundary = evaluate_measurement_against_recipe(
        recipe,
        point_id="pt-furnace-temp-c",
        measured_value=860.0,
        phase_code="P_HEAT",
    )
    assert boundary["resultCode"] == "PASS"

    failed = evaluate_measurement_against_recipe(
        recipe,
        point_id="pt-torque-nm",
        measured_value=34.5,
        phase_code="P_TIGHTEN",
    )
    assert failed["matched"] is True
    assert failed["resultCode"] == "FAIL"
    assert failed["reason"]

    low_failed = evaluate_measurement_against_recipe(
        recipe,
        point_id="pt-torque-nm",
        measured_value=29.9,
        phase_code="P_TIGHTEN",
    )
    assert low_failed["resultCode"] == "FAIL"

    missing_point = evaluate_measurement_against_recipe(
        recipe,
        point_id="pt-not-exist",
        measured_value=32.0,
    )
    assert missing_point["matched"] is False
    assert missing_point["resultCode"] == "NA"
    assert missing_point["setpointValue"] is None
    assert missing_point["resultCode"] != "PASS"

    mismatched_phase = evaluate_measurement_against_recipe(
        recipe,
        point_id="pt-torque-nm",
        measured_value=32.0,
        phase_code="P_OTHER",
    )
    assert mismatched_phase["matched"] is False
    assert mismatched_phase["resultCode"] == "NA"


@pytest.mark.parametrize("bad_measurement", [float("nan"), float("inf"), float("-inf"), True, False, "32.0", None])
def test_evaluate_measurement_invalid_value_is_not_pass(bad_measurement: Any) -> None:
    recipe = _control_recipe()
    result = evaluate_measurement_against_recipe(
        recipe,
        point_id="pt-torque-nm",
        measured_value=bad_measurement,  # type: ignore[arg-type]
        phase_code="P_TIGHTEN",
    )
    assert result["resultCode"] == "NA"
    assert result["resultCode"] != "PASS"
    assert result["matched"] is True
    assert "有限数值" in result["reason"]


def test_evaluate_cross_phase_same_point_requires_phase_code() -> None:
    recipe = _control_recipe()
    recipe["parameters"].append(
        {
            "pointId": "pt-torque-nm",
            "parameterName": "复拧目标扭矩",
            "setpointValue": 28.0,
            "engineeringUnit": "N·m",
            "lowerLimit": 26.0,
            "upperLimit": 30.0,
            "phaseCode": "P_RETIGHTEN",
        }
    )

    ambiguous = evaluate_measurement_against_recipe(
        recipe,
        point_id="pt-torque-nm",
        measured_value=32.0,
    )
    assert ambiguous["matched"] is False
    assert ambiguous["resultCode"] == "NA"
    assert ambiguous["setpointValue"] is None
    assert ambiguous["lowerLimit"] is None
    assert ambiguous["upperLimit"] is None
    assert ambiguous["engineeringUnit"] is None
    assert "命中多条配方参数定义，必须指定 phase_code，禁止自动判定为 PASS" in ambiguous["reason"]

    tighten_pass = evaluate_measurement_against_recipe(
        recipe,
        point_id="pt-torque-nm",
        measured_value=32.0,
        phase_code="P_TIGHTEN",
    )
    assert tighten_pass["matched"] is True
    assert tighten_pass["resultCode"] == "PASS"
    assert tighten_pass["setpointValue"] == 32.0

    retighten_pass = evaluate_measurement_against_recipe(
        recipe,
        point_id="pt-torque-nm",
        measured_value=28.0,
        phase_code="P_RETIGHTEN",
    )
    assert retighten_pass["matched"] is True
    assert retighten_pass["resultCode"] == "PASS"
    assert retighten_pass["setpointValue"] == 28.0

    retighten_fail = evaluate_measurement_against_recipe(
        recipe,
        point_id="pt-torque-nm",
        measured_value=32.0,
        phase_code="P_RETIGHTEN",
    )
    assert retighten_fail["matched"] is True
    assert retighten_fail["resultCode"] == "FAIL"

    duplicate_without_phase = _control_recipe()
    duplicate_without_phase["parameters"] = [
        {
            "pointId": "pt-torque-nm",
            "parameterName": "重复定义 A",
            "setpointValue": 32.0,
            "engineeringUnit": "N·m",
            "lowerLimit": 30.0,
            "upperLimit": 34.0,
        },
        {
            "pointId": "pt-torque-nm",
            "parameterName": "重复定义 B",
            "setpointValue": 32.0,
            "engineeringUnit": "N·m",
            "lowerLimit": 30.0,
            "upperLimit": 34.0,
        },
    ]
    duplicate_result = evaluate_measurement_against_recipe(
        duplicate_without_phase,
        point_id="pt-torque-nm",
        measured_value=32.0,
    )
    assert duplicate_result["matched"] is False
    assert duplicate_result["resultCode"] == "NA"
    assert duplicate_result["setpointValue"] is None
    assert "命中多条配方参数定义" in duplicate_result["reason"]


def test_unknown_top_level_keys_are_sealed(validator: SchemaRegistryValidator) -> None:
    pkg = _program_package()
    pkg["privateProgramCache"] = {"path": "C:/tmp"}
    rep_pkg = validator.validate(PROGRAM_PACKAGE_SCHEMA, pkg)
    assert not rep_pkg.passed
    assert rep_pkg.has_code(E_SCHEMA_VALIDATION_FAILED)

    recipe = _control_recipe()
    recipe["canvasOverlay"] = {"x": 1, "y": 2}
    rep_recipe = validator.validate(CONTROL_RECIPE_SCHEMA, recipe)
    assert not rep_recipe.passed
    assert rep_recipe.has_code(E_SCHEMA_VALIDATION_FAILED)


def test_nested_file_and_parameter_items_are_sealed(validator: SchemaRegistryValidator) -> None:
    pkg = _program_package()
    pkg["files"][0]["privateCachePath"] = "C:/tmp/cache.bin"
    rep_pkg = validator.validate(PROGRAM_PACKAGE_SCHEMA, pkg)
    assert not rep_pkg.passed
    assert rep_pkg.has_code(E_SCHEMA_VALIDATION_FAILED)

    recipe = _control_recipe()
    recipe["parameters"][0]["privateOverlayKey"] = "leak"
    rep_recipe = validator.validate(CONTROL_RECIPE_SCHEMA, recipe)
    assert not rep_recipe.passed
    assert rep_recipe.has_code(E_SCHEMA_VALIDATION_FAILED)


def test_program_package_schema_rejects_bad_digest_size_and_enum(validator: SchemaRegistryValidator) -> None:
    bad_sha = _program_package()
    bad_sha["files"][0]["sha256"] = "xyz"
    assert not validator.validate(PROGRAM_PACKAGE_SCHEMA, bad_sha).passed

    short_sha = _program_package()
    short_sha["files"][0]["sha256"] = "a" * 63
    assert not validator.validate(PROGRAM_PACKAGE_SCHEMA, short_sha).passed

    negative_size = _program_package()
    negative_size["files"][0]["sizeBytes"] = -1
    assert not validator.validate(PROGRAM_PACKAGE_SCHEMA, negative_size).passed

    fractional_size = _program_package()
    fractional_size["files"][0]["sizeBytes"] = 1.5
    assert not validator.validate(PROGRAM_PACKAGE_SCHEMA, fractional_size).passed

    bad_type = _program_package()
    bad_type["programType"] = "SHELL"
    assert not validator.validate(PROGRAM_PACKAGE_SCHEMA, bad_type).passed

    bad_status = _program_package()
    bad_status["packageStatus"] = "PUBLISHED"
    assert not validator.validate(PROGRAM_PACKAGE_SCHEMA, bad_status).passed


def test_control_recipe_schema_rejects_empty_params_missing_unit_and_dynamic_alias(
    validator: SchemaRegistryValidator,
) -> None:
    no_params = _control_recipe()
    no_params["parameters"] = []
    assert not validator.validate(CONTROL_RECIPE_SCHEMA, no_params).passed

    missing_ref = _control_recipe()
    missing_ref.pop("targetOperationRef")
    assert not validator.validate(CONTROL_RECIPE_SCHEMA, missing_ref).passed

    dynamic_ref = _control_recipe()
    dynamic_ref["targetOperationRef"] = _ref("OperationDefinition", "op-heat-treat-01", revision="latest")
    assert not validator.validate(CONTROL_RECIPE_SCHEMA, dynamic_ref).passed

    missing_unit_field = _control_recipe()
    missing_unit_field["parameters"][0].pop("engineeringUnit")
    assert not validator.validate(CONTROL_RECIPE_SCHEMA, missing_unit_field).passed

    bad_phase_code = _control_recipe()
    bad_phase_code["parameters"][0]["phaseCode"] = " P_HEAT "
    assert not validator.validate(CONTROL_RECIPE_SCHEMA, bad_phase_code).passed


@pytest.mark.parametrize(
    "bad_path",
    [
        "../secret.nc",
        "sub/../secret.nc",
        "/etc/passwd",
        "sub\\..\\secret.nc",
        "main\\O1001.nc",
        "C:\\ProgramData\\prog.nc",
        "\\\\server\\share\\prog.nc",
        "",
        "   ",
        "main/\x00evil.nc",
    ],
)
def test_program_package_rejects_unsafe_file_paths(bad_path: str) -> None:
    pkg = _program_package()
    pkg["files"][0]["relativePath"] = bad_path
    rep = validate_program_package(pkg)
    assert not rep.passed
    assert rep.has_code(E_PROGRAM_PACKAGE_INVALID_PATH)


def test_program_package_rejects_duplicate_file_paths() -> None:
    pkg = _program_package()
    pkg["files"] = [
        {"relativePath": "main/O1001.nc", "sha256": VALID_SHA256, "sizeBytes": 10},
        {"relativePath": "main/O1001.nc", "sha256": VALID_SHA256_2, "sizeBytes": 20},
    ]
    rep = validate_program_package(pkg)
    assert not rep.passed
    assert rep.has_code(E_PROGRAM_PACKAGE_DUPLICATE_FILE)


def test_released_program_package_requires_at_least_one_file() -> None:
    released_empty = _program_package()
    released_empty["files"] = []
    rep = validate_program_package(released_empty)
    assert not rep.passed
    assert rep.has_code(E_PROGRAM_PACKAGE_EMPTY_RELEASE)

    released_missing_files = _program_package()
    released_missing_files.pop("files")
    rep_missing = validate_program_package(released_missing_files)
    assert not rep_missing.passed
    assert rep_missing.has_code(E_PROGRAM_PACKAGE_EMPTY_RELEASE)

    draft_empty = _program_package()
    draft_empty["packageStatus"] = "DRAFT"
    draft_empty["files"] = []
    assert validate_program_package(draft_empty).passed

    obsolete_empty = _program_package()
    obsolete_empty["packageStatus"] = "OBSOLETE"
    obsolete_empty["files"] = []
    assert validate_program_package(obsolete_empty).passed


def test_control_recipe_rejects_setpoint_out_of_range_and_inverted_limits() -> None:
    out_of_range = _control_recipe()
    out_of_range["parameters"][0]["setpointValue"] = 40.0
    rep = validate_control_recipe(out_of_range)
    assert not rep.passed
    assert rep.has_code(E_RECIPE_PARAM_SETPOINT_OUT_OF_RANGE)

    below_lower = _control_recipe()
    below_lower["parameters"][0]["setpointValue"] = 20.0
    rep_below = validate_control_recipe(below_lower)
    assert not rep_below.passed
    assert rep_below.has_code(E_RECIPE_PARAM_SETPOINT_OUT_OF_RANGE)

    single_sided = _control_recipe()
    param = single_sided["parameters"][0]
    param.pop("upperLimit")
    param["setpointValue"] = 25.0
    rep_single = validate_control_recipe(single_sided)
    assert not rep_single.passed
    assert rep_single.has_code(E_RECIPE_PARAM_SETPOINT_OUT_OF_RANGE)

    inverted = _control_recipe()
    inverted["parameters"][0]["lowerLimit"] = 36.0
    inverted["parameters"][0]["upperLimit"] = 32.0
    inverted["parameters"][0]["setpointValue"] = 34.0
    rep_inverted = validate_control_recipe(inverted)
    assert not rep_inverted.passed
    assert rep_inverted.has_code(E_RECIPE_PARAM_INVALID_RANGE)


@pytest.mark.parametrize("field", ["setpointValue", "lowerLimit", "upperLimit"])
@pytest.mark.parametrize("bad_value", [float("nan"), float("inf"), float("-inf"), True, False, "32.0", None])
def test_control_recipe_rejects_non_finite_or_bool_numbers(field: str, bad_value: Any) -> None:
    recipe = _control_recipe()
    recipe["parameters"][0][field] = bad_value
    rep = validate_control_recipe(recipe)
    assert not rep.passed
    assert rep.has_code(E_RECIPE_PARAM_INVALID_NUMBER)


@pytest.mark.parametrize("bad_unit", ["", "   ", "\t\n", None, 123])
def test_control_recipe_rejects_missing_or_blank_unit(bad_unit: Any) -> None:
    recipe = _control_recipe()
    recipe["parameters"][0]["engineeringUnit"] = bad_unit
    rep = validate_control_recipe(recipe)
    assert not rep.passed
    assert rep.has_code(E_RECIPE_PARAM_UNIT_MISSING)

    missing_unit = _control_recipe()
    missing_unit["parameters"][0].pop("engineeringUnit")
    rep_missing = validate_control_recipe(missing_unit)
    assert not rep_missing.passed
    assert rep_missing.has_code(E_RECIPE_PARAM_UNIT_MISSING)


def test_control_recipe_duplicate_point_per_phase_and_allowed_cross_phase() -> None:
    duplicate_same_phase = _control_recipe()
    duplicate_same_phase["parameters"].append(
        {
            "pointId": "pt-torque-nm",
            "parameterName": "复拧目标扭矩",
            "setpointValue": 32.0,
            "engineeringUnit": "N·m",
            "lowerLimit": 30.0,
            "upperLimit": 34.0,
            "phaseCode": "P_TIGHTEN",
        }
    )
    rep = validate_control_recipe(duplicate_same_phase)
    assert not rep.passed
    assert rep.has_code(E_RECIPE_PARAM_DUPLICATE_POINT)

    duplicate_without_phase = _control_recipe()
    duplicate_without_phase["parameters"] = [
        {"pointId": "pt-pressure-kpa", "parameterName": "保压压力 A", "setpointValue": 500, "engineeringUnit": "kPa"},
        {"pointId": "pt-pressure-kpa", "parameterName": "保压压力 B", "setpointValue": 500, "engineeringUnit": "kPa"},
    ]
    rep_no_phase = validate_control_recipe(duplicate_without_phase)
    assert not rep_no_phase.passed
    assert rep_no_phase.has_code(E_RECIPE_PARAM_DUPLICATE_POINT)

    cross_phase = _control_recipe()
    cross_phase["parameters"].append(
        {
            "pointId": "pt-torque-nm",
            "parameterName": "复拧目标扭矩",
            "setpointValue": 28.0,
            "engineeringUnit": "N·m",
            "lowerLimit": 26.0,
            "upperLimit": 30.0,
            "phaseCode": "P_RETIGHTEN",
        }
    )
    assert validate_control_recipe(cross_phase).passed


def test_control_recipe_rejects_missing_or_empty_parameters() -> None:
    empty = _control_recipe()
    empty["parameters"] = []
    rep_empty = validate_control_recipe(empty)
    assert not rep_empty.passed
    assert rep_empty.has_code(E_RECIPE_PARAM_INVALID_RANGE)
    assert any("parameters" in issue.message for issue in rep_empty.issues)

    missing = _control_recipe()
    missing.pop("parameters")
    rep_missing = validate_control_recipe(missing)
    assert not rep_missing.passed
    assert rep_missing.has_code(E_RECIPE_PARAM_INVALID_RANGE)
    assert any("缺失" in issue.message for issue in rep_missing.issues)

    non_list = _control_recipe()
    non_list["parameters"] = {"pointId": "pt-torque-nm"}
    rep_non_list = validate_control_recipe(non_list)
    assert not rep_non_list.passed
    assert rep_non_list.has_code(E_RECIPE_PARAM_INVALID_RANGE)
    assert any("不是列表" in issue.message for issue in rep_non_list.issues)


def test_evaluate_measurement_handles_invalid_recipe_definition() -> None:
    invalid_setpoint = _control_recipe()
    invalid_setpoint["parameters"][0]["setpointValue"] = float("nan")
    rep = evaluate_measurement_against_recipe(
        invalid_setpoint,
        point_id="pt-torque-nm",
        measured_value=32.0,
        phase_code="P_TIGHTEN",
    )
    assert rep["resultCode"] == "NA"

    inverted = _control_recipe()
    inverted["parameters"][0]["lowerLimit"] = 36.0
    inverted["parameters"][0]["upperLimit"] = 30.0
    rep_inverted = evaluate_measurement_against_recipe(
        inverted,
        point_id="pt-torque-nm",
        measured_value=32.0,
        phase_code="P_TIGHTEN",
    )
    assert rep_inverted["resultCode"] == "NA"

    no_limits = _control_recipe()
    no_limits["parameters"] = [
        {
            "pointId": "pt-hold-time-s",
            "parameterName": "保压时间",
            "setpointValue": 5.0,
            "engineeringUnit": "s",
        }
    ]
    assert (
        evaluate_measurement_against_recipe(no_limits, point_id="pt-hold-time-s", measured_value=5.0)["resultCode"]
        == "PASS"
    )
    assert (
        evaluate_measurement_against_recipe(no_limits, point_id="pt-hold-time-s", measured_value=6.0)["resultCode"]
        == "FAIL"
    )


def test_recipe_positive_copy_not_mutated_by_rules() -> None:
    recipe = _control_recipe()
    original = copy.deepcopy(recipe)
    assert validate_control_recipe(recipe).passed
    evaluate_measurement_against_recipe(
        recipe,
        point_id="pt-torque-nm",
        measured_value=32.0,
        phase_code="P_TIGHTEN",
    )
    assert recipe == original