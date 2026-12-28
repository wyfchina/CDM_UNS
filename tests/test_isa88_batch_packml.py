"""W2-04：PackML 17 态、ProcessBatch 批处理与 Wave 2 混合制造端到端收口测试。"""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any

import pytest

from control_plane.governance_catalog import FIELD_ZH_DOCS, RELATION_VERB_ZH
from control_plane.service import ControlPlaneService
from core import asset_hierarchy, batch_rules, errors, phase_rules, recipe_rules
from core.asset_hierarchy import get_asset_ancestors, validate_asset_hierarchy
from core.batch_rules import (
    PACKML_17_STATES,
    PACKML_ABNORMAL_STATES,
    UNIT_MODES,
    is_abnormal_packml_state,
    validate_packml_state_frame,
    validate_process_batch,
)
from core.errors import (
    E_BATCH_DUPLICATE_MEMBER,
    E_BATCH_EMPTY_MEMBERS,
    E_BATCH_INVALID_REF,
    E_BATCH_INVALID_TIME_RANGE,
    E_PACKML_INVALID_STATE,
    E_PACKML_INVALID_UNIT_MODE,
    E_PHASE_SEQUENCE_MISMATCH,
)
from core.phase_rules import validate_operation_phases, validate_phase_executions
from core.recipe_rules import (
    evaluate_measurement_against_recipe,
    validate_control_recipe,
    validate_program_package,
)
from core.relations import validate_canonical_relation, validate_canonical_relation_batch
from core.schema_loader import SchemaRegistryValidator

ROOT = Path(__file__).resolve().parents[1]
SCHEMAS_ROOT = ROOT / "profiles" / "schemas"
OBJECTS_DIR = SCHEMAS_ROOT / "objects"
PROCESS_BATCH_SCHEMA = "extensions/isa88/ProcessBatch.schema.json"
GOLDEN_POSITIVE = ROOT / "data" / "golden" / "positive" / "cdm_16_objects.json"
I18N_JS = ROOT / "control_plane" / "static" / "i18n.js"

OLD_12_PACKML_STATES = [
    "Stopped",
    "Idle",
    "Starting",
    "Execute",
    "Completing",
    "Complete",
    "Holding",
    "Held",
    "Suspending",
    "Suspended",
    "Aborting",
    "Aborted",
]
NEW_5_PACKML_STATES = ["Resetting", "Stopping", "Unholding", "Unsuspending", "Clearing"]
EXPECTED_ABNORMAL_STATES = {
    "Holding",
    "Held",
    "Suspending",
    "Suspended",
    "Aborting",
    "Aborted",
}

WAVE2_ERROR_CODES_BY_MODULE: dict[str, set[str]] = {
    "asset_hierarchy": {
        "E_ASSET_HIERARCHY_CYCLE",
        "E_ASSET_HIERARCHY_INVALID_PARENT",
        "E_ASSET_HIERARCHY_LEVEL_ORDER",
        "E_ASSET_HIERARCHY_MISSING_PARENT",
    },
    "phase_rules": {
        "E_PHASE_DUPLICATE_CODE",
        "E_PHASE_DUPLICATE_SEQUENCE",
        "E_PHASE_NOT_IN_DEFINITION",
        "E_PHASE_SEQUENCE_MISMATCH",
        "E_PHASE_INVALID_TIME_RANGE",
    },
    "recipe_rules": {
        "E_PROGRAM_PACKAGE_INVALID_PATH",
        "E_PROGRAM_PACKAGE_DUPLICATE_FILE",
        "E_PROGRAM_PACKAGE_EMPTY_RELEASE",
        "E_RECIPE_PARAM_INVALID_RANGE",
        "E_RECIPE_PARAM_SETPOINT_OUT_OF_RANGE",
        "E_RECIPE_PARAM_INVALID_NUMBER",
        "E_RECIPE_PARAM_UNIT_MISSING",
        "E_RECIPE_PARAM_DUPLICATE_POINT",
    },
    "batch_rules": {
        "E_BATCH_EMPTY_MEMBERS",
        "E_BATCH_DUPLICATE_MEMBER",
        "E_BATCH_INVALID_REF",
        "E_BATCH_INVALID_TIME_RANGE",
        "E_PACKML_INVALID_STATE",
        "E_PACKML_INVALID_UNIT_MODE",
    },
}


@pytest.fixture(scope="module")
def validator() -> SchemaRegistryValidator:
    return SchemaRegistryValidator(SCHEMAS_ROOT)


@pytest.fixture(scope="module")
def golden_objects() -> dict[str, dict[str, Any]]:
    doc = json.loads(GOLDEN_POSITIVE.read_text(encoding="utf-8"))
    return {item["kind"]: item for item in doc["objects"]}


@pytest.fixture(scope="module")
def relation_registry() -> dict[str, Any]:
    return json.loads((ROOT / "profiles" / "canonical_relations.json").read_text(encoding="utf-8"))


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


def _state_frame(**extra: Any) -> dict[str, Any]:
    frame: dict[str, Any] = {
        "dataClass": "state",
        "schemaVersion": "0.3.0",
        "roleId": "role-tightening-03",
        "assetId": "asset-equip-vacuum-pump",
        "packmlState": "Execute",
        "qualityCode": "Good",
        "dataOrigin": "production",
        "authorityStatus": "approved",
        "occurredAt": "2026-12-28T01:00:00Z",
        "receivedAt": "2026-12-28T01:00:05Z",
    }
    frame.update(extra)
    return frame


def _valid_batch() -> dict[str, Any]:
    return _envelope(
        "ProcessBatch",
        "batch-heat-0001",
        batchCode="PB-HT-0001",
        batchStatus="COMPLETED",
        processType="HEAT_TREAT",
        equipmentRef=_ref("PhysicalAsset", "asset-furnace-01"),
        memberProductSnRefs=[
            _ref("ProductSN", "sn-panel-0001"),
            _ref("ProductSN", "sn-panel-0002"),
        ],
        controlRecipeRef=_ref("ControlRecipe", "recipe-heat-0001"),
        programPackageRef=_ref("ProgramPackage", "pkg-heat-0001"),
        workOrderRefs=[_ref("WorkOrder", "wo-202612-001")],
        operationDefRef=_ref("OperationDefinition", "op-heat-treat-01"),
        startedAt="2026-12-28T02:00:00Z",
        completedAt="2026-12-28T03:30:00Z",
        notes="整炉真空热处理批次",
    )


def _asset_from_golden(
    golden: dict[str, dict[str, Any]],
    ident: str,
    level: str,
    parent_ref: dict[str, str] | None = None,
) -> dict[str, Any]:
    asset = copy.deepcopy(golden["PhysicalAsset"])
    asset["id"] = ident
    asset["sourceRecordId"] = f"AST-{ident}"
    asset["assetSerialNumber"] = f"SN-{ident}"
    asset["isa88Level"] = level
    if parent_ref is not None:
        asset["parentAssetRef"] = copy.deepcopy(parent_ref)
    else:
        asset.pop("parentAssetRef", None)
    return asset


def test_packml_17_schema_states_unit_modes_and_reason_code(
    validator: SchemaRegistryValidator,
) -> None:
    schema_path = SCHEMAS_ROOT / "runtime" / "state.schema.json"
    doc = json.loads(schema_path.read_text(encoding="utf-8"))
    assert doc["additionalProperties"] is False
    assert doc["required"] == [
        "dataClass",
        "schemaVersion",
        "roleId",
        "assetId",
        "packmlState",
        "qualityCode",
        "dataOrigin",
        "authorityStatus",
        "occurredAt",
        "receivedAt",
    ]
    state_enum = doc["properties"]["packmlState"]["enum"]
    assert len(state_enum) == 17 and len(set(state_enum)) == 17
    assert set(state_enum) == set(OLD_12_PACKML_STATES + NEW_5_PACKML_STATES)
    assert set(PACKML_17_STATES) == set(state_enum)
    assert len(PACKML_17_STATES) == 17
    assert set(PACKML_ABNORMAL_STATES) == EXPECTED_ABNORMAL_STATES

    for state in OLD_12_PACKML_STATES + NEW_5_PACKML_STATES:
        frame = _state_frame(packmlState=state)
        schema_rep = validator.validate("runtime/state.schema.json", frame)
        assert schema_rep.passed, f"{state}: {[i.to_dict() for i in schema_rep.issues]}"
        rule_rep = validate_packml_state_frame(frame)
        assert rule_rep.passed, f"{state}: {[i.to_dict() for i in rule_rep.issues]}"
        assert is_abnormal_packml_state(state) is (state in EXPECTED_ABNORMAL_STATES)

    bad_state = _state_frame(packmlState="Running")
    assert not validator.validate("runtime/state.schema.json", bad_state).passed
    assert validate_packml_state_frame(bad_state).has_code(E_PACKML_INVALID_STATE)

    unit_mode_enum = doc["properties"]["unitMode"]["enum"]
    assert set(unit_mode_enum) == set(UNIT_MODES)
    for mode in UNIT_MODES:
        frame = _state_frame(unitMode=mode)
        assert validator.validate("runtime/state.schema.json", frame).passed
        assert validate_packml_state_frame(frame).passed

    bad_mode = _state_frame(unitMode="Boost")
    assert not validator.validate("runtime/state.schema.json", bad_mode).passed
    assert validate_packml_state_frame(bad_mode).has_code(E_PACKML_INVALID_UNIT_MODE)

    reason_frame = _state_frame(
        unitMode="Production",
        stateReasonCode="VACUUM_PUMP_OVERHEAT",
        stateReasonText="真空泵过热保护停机",
    )
    assert validator.validate("runtime/state.schema.json", reason_frame).passed
    assert validate_packml_state_frame(reason_frame).passed

    blank_reason = _state_frame(stateReasonCode="   ")
    assert validator.validate("runtime/state.schema.json", blank_reason).passed
    assert validate_packml_state_frame(blank_reason).has_code(E_PACKML_INVALID_STATE)

    extra_key = _state_frame()
    extra_key["undeclaredStateField"] = "x"
    assert not validator.validate("runtime/state.schema.json", extra_key).passed


def test_process_batch_schema_autoload_and_core_objects_stay_16(
    validator: SchemaRegistryValidator,
) -> None:
    assert PROCESS_BATCH_SCHEMA in validator.schema_keys
    object_files = sorted(OBJECTS_DIR.glob("*.schema.json"))
    assert len(object_files) == 16
    assert all(p.name != "ProcessBatch.schema.json" for p in object_files)

    doc = json.loads((SCHEMAS_ROOT / PROCESS_BATCH_SCHEMA).read_text(encoding="utf-8"))
    assert doc["$id"] == "urn:cdm-uns:schema:extensions/isa88/ProcessBatch.schema.json"
    assert doc["unevaluatedProperties"] is False
    assert "additionalProperties" not in json.dumps(doc, ensure_ascii=False)
    branch = doc["allOf"][1]
    assert branch["required"] == [
        "kind",
        "batchCode",
        "batchStatus",
        "processType",
        "equipmentRef",
        "memberProductSnRefs",
    ]

    batch = _valid_batch()
    schema_rep = validator.validate(PROCESS_BATCH_SCHEMA, batch)
    assert schema_rep.passed, [i.to_dict() for i in schema_rep.issues]
    assert validate_process_batch(batch).passed

    minimal = _valid_batch()
    for optional_key in (
        "controlRecipeRef",
        "programPackageRef",
        "workOrderRefs",
        "operationDefRef",
        "startedAt",
        "completedAt",
        "notes",
    ):
        minimal.pop(optional_key, None)
    assert validator.validate(PROCESS_BATCH_SCHEMA, minimal).passed
    assert validate_process_batch(minimal).passed

    invalid_schema = _valid_batch()
    invalid_schema["memberProductSnRefs"] = []
    assert not validator.validate(PROCESS_BATCH_SCHEMA, invalid_schema).passed


def test_process_batch_rules_reject_invalid_members_refs_and_time() -> None:
    empty_list = _valid_batch()
    empty_list["memberProductSnRefs"] = []
    assert validate_process_batch(empty_list).has_code(E_BATCH_EMPTY_MEMBERS)

    empty_missing = _valid_batch()
    empty_missing.pop("memberProductSnRefs")
    assert validate_process_batch(empty_missing).has_code(E_BATCH_EMPTY_MEMBERS)

    duplicate = _valid_batch()
    duplicate["memberProductSnRefs"] = [
        _ref("ProductSN", "sn-panel-0001"),
        _ref("ProductSN", "sn-panel-0001"),
    ]
    assert validate_process_batch(duplicate).has_code(E_BATCH_DUPLICATE_MEMBER)

    non_product = _valid_batch()
    non_product["memberProductSnRefs"] = [_ref("PhysicalAsset", "asset-nutrunner-07")]
    assert validate_process_batch(non_product).has_code(E_BATCH_INVALID_REF)

    dynamic_member = _valid_batch()
    dynamic_member["memberProductSnRefs"] = [_ref("ProductSN", "sn-panel-0001", "latest")]
    assert validate_process_batch(dynamic_member).has_code(E_BATCH_INVALID_REF)

    wrong_equipment = _valid_batch()
    wrong_equipment["equipmentRef"] = _ref("ManufacturingRole", "role-tightening-03")
    assert validate_process_batch(wrong_equipment).has_code(E_BATCH_INVALID_REF)

    alias_equipment = _valid_batch()
    alias_equipment["equipmentRef"] = _ref("PhysicalAsset", "asset-furnace-01", "LATEST")
    assert validate_process_batch(alias_equipment).has_code(E_BATCH_INVALID_REF)

    wrong_recipe = _valid_batch()
    wrong_recipe["controlRecipeRef"] = _ref("ProgramPackage", "pkg-machining-01")
    assert validate_process_batch(wrong_recipe).has_code(E_BATCH_INVALID_REF)

    alias_package = _valid_batch()
    alias_package["programPackageRef"] = _ref("ProgramPackage", "pkg-machining-01", "current")
    assert validate_process_batch(alias_package).has_code(E_BATCH_INVALID_REF)

    inverted = _valid_batch()
    inverted["startedAt"] = "2026-12-28T03:00:00Z"
    inverted["completedAt"] = "2026-12-28T02:00:00Z"
    assert validate_process_batch(inverted).has_code(E_BATCH_INVALID_TIME_RANGE)

    missing_tz = _valid_batch()
    missing_tz["startedAt"] = "2026-12-28T02:00:00"
    assert validate_process_batch(missing_tz).has_code(E_BATCH_INVALID_TIME_RANGE)

    invalid_time = _valid_batch()
    invalid_time["completedAt"] = "not-a-timestamp"
    assert validate_process_batch(invalid_time).has_code(E_BATCH_INVALID_TIME_RANGE)

    trailing_z = _valid_batch()
    trailing_z["startedAt"] = "2026-12-28T02:00:00Z"
    trailing_z["completedAt"] = "2026-12-28T02:30:00z"
    assert validate_process_batch(trailing_z).passed

    offset_compare = _valid_batch()
    offset_compare["startedAt"] = "2026-12-28T10:00:00+08:00"
    offset_compare["completedAt"] = "2026-12-28T02:30:00Z"
    assert validate_process_batch(offset_compare).passed


def test_wave2_error_codes_centralized_and_i18n_messages_complete() -> None:
    all_codes: set[str] = set()
    module_map = {
        "asset_hierarchy": asset_hierarchy,
        "phase_rules": phase_rules,
        "recipe_rules": recipe_rules,
        "batch_rules": batch_rules,
    }
    for module_name, codes in WAVE2_ERROR_CODES_BY_MODULE.items():
        all_codes.update(codes)
        module = module_map[module_name]
        for code in codes:
            assert getattr(errors, code) == code
            assert getattr(module, code) is getattr(errors, code)
    assert len(all_codes) == 23

    i18n_text = I18N_JS.read_text(encoding="utf-8")
    for code in sorted(all_codes):
        match = re.search(rf"{code}\s*:\s*'([^']+)'", i18n_text)
        assert match is not None, f"i18n.js 缺少 {code} 中文业务说明"
        message = match.group(1)
        assert re.search(r"[\u4e00-\u9fff]", message), f"{code} 必须为中文业务说明"
        assert re.search(r"[A-Za-z_]", message) is None, f"{code} 中文说明不得夹带英文变量/错误码：{message}"
        assert "/" not in message and "\\" not in message, f"{code} 不得夹带代码路径：{message}"


def test_phase_execution_sequence_no_rejects_float_and_bool(
    golden_objects: dict[str, dict[str, Any]],
) -> None:
    op_def = copy.deepcopy(golden_objects["OperationDefinition"])
    op_def["phases"] = [{"phaseCode": "PH-STRICT-1", "sequenceNo": 1, "phaseName": "装夹"}]
    assert validate_operation_phases(op_def).passed

    for bad_sequence in (1.0, True):
        execution = copy.deepcopy(golden_objects["OperationExecution"])
        execution["phaseExecutions"] = [
            {
                "phaseCode": "PH-STRICT-1",
                "sequenceNo": bad_sequence,
                "executionState": "COMPLETED",
            }
        ]
        report = validate_phase_executions(execution, op_def)
        assert not report.passed
        assert report.has_code(E_PHASE_SEQUENCE_MISMATCH)


def test_wave2_relations_governance_catalog_and_schema_wrappers(
    tmp_path: Path,
    relation_registry: dict[str, Any],
) -> None:
    expected_relations: dict[str, tuple[str, str, tuple[str, str]]] = {
        "EXECUTION_USES_PROGRAM_PACKAGE": (
            "approved",
            "many_to_one",
            ("OperationExecution", "ProgramPackage"),
        ),
        "ASSET_CONTAINS_SUBASSET": ("approved", "one_to_many", ("PhysicalAsset", "PhysicalAsset")),
        "EXECUTION_USES_CONTROL_RECIPE": (
            "approved",
            "many_to_one",
            ("OperationExecution", "ControlRecipe"),
        ),
        "BATCH_CONTAINS_PRODUCT_SN": ("approved", "one_to_many", ("ProcessBatch", "ProductSN")),
        "BATCH_USES_CONTROL_RECIPE": (
            "approved",
            "many_to_one",
            ("ProcessBatch", "ControlRecipe"),
        ),
    }
    for family, (status, cardinality, pair) in expected_relations.items():
        spec = relation_registry["relationFamilies"][family]
        assert spec["writeStatus"] == status
        assert spec["cardinality"] == cardinality
        actual_pairs = {
            (item["sourceKind"], item["targetKind"]) for item in spec["approvedEndpointPairs"]
        }
        assert actual_pairs == {pair}
        edge = {
            "relationFamily": family,
            "source": _ref(pair[0], "src-001"),
            "target": _ref(pair[1], "tgt-001"),
        }
        assert validate_canonical_relation(edge, relation_registry, write_zone="official").passed
        assert RELATION_VERB_ZH.get(family)
        assert RELATION_VERB_ZH[family] != family
    assert RELATION_VERB_ZH["EXECUTION_USES_PROGRAM_PACKAGE"] == "引用受控程序包"

    for field_name in ("isa88Level", "parentAssetRef", "phases", "phaseExecutions"):
        label, description = FIELD_ZH_DOCS[field_name]
        assert label and label != field_name
        assert description and description != "规范字段"
        assert re.search(r"[\u4e00-\u9fff]", label)
        assert re.search(r"[\u4e00-\u9fff]", description)

    service = ControlPlaneService(runtime_dir=tmp_path / "runtime", initial_env="test")
    try:
        models = service.get_readonly_models_view()
    finally:
        service.close()
    assert models["objectCount"] == 16
    objects_by_kind = {obj["kind"]: obj for obj in models["objects"]}
    expected_fields = {
        "PhysicalAsset": ("isa88Level", "parentAssetRef"),
        "OperationDefinition": ("phases",),
        "OperationExecution": ("phaseExecutions",),
    }
    for kind, field_names in expected_fields.items():
        fields = {fld["name"]: fld for fld in objects_by_kind[kind]["fields"]}
        for field_name in field_names:
            assert field_name in fields, f"{kind} 缺少字段 {field_name}"
            assert fields[field_name]["labelZh"] != field_name
            assert fields[field_name]["description"] != "规范字段"
            assert re.search(r"[\u4e00-\u9fff]", fields[field_name]["description"])

    physical_doc = json.loads(
        (OBJECTS_DIR / "PhysicalAsset.schema.json").read_text(encoding="utf-8")
    )
    assert "properties" not in physical_doc
    assert "isa88Level" in physical_doc["allOf"][1]["properties"]
    assert "parentAssetRef" in physical_doc["allOf"][1]["properties"]

    op_def_doc = json.loads(
        (OBJECTS_DIR / "OperationDefinition.schema.json").read_text(encoding="utf-8")
    )
    assert "OperationPhaseExtensions" not in op_def_doc["$defs"]
    assert "OperationPhase" in op_def_doc["$defs"]
    assert len(op_def_doc["allOf"]) == 2
    assert "phases" in op_def_doc["allOf"][1]["properties"]

    op_exec_doc = json.loads(
        (OBJECTS_DIR / "OperationExecution.schema.json").read_text(encoding="utf-8")
    )
    assert "PhaseExecutionExtensions" not in op_exec_doc["$defs"]
    assert "PhaseExecution" in op_exec_doc["$defs"]
    assert len(op_exec_doc["allOf"]) == 2
    assert "phaseExecutions" in op_exec_doc["allOf"][1]["properties"]


def test_wave2_mixed_manufacturing_end_to_end_simulation(
    validator: SchemaRegistryValidator,
    golden_objects: dict[str, dict[str, Any]],
    relation_registry: dict[str, Any],
) -> None:
    # 1) 4 层设备树：工艺单元 → 总装单元 → 真空泵设备模块 → 泵控制模块
    assets = [
        _asset_from_golden(golden_objects, "asset-cell-assembly", "process_cell"),
        _asset_from_golden(
            golden_objects,
            "asset-unit-assembly",
            "unit",
            _ref("PhysicalAsset", "asset-cell-assembly"),
        ),
        _asset_from_golden(
            golden_objects,
            "asset-equip-vacuum-pump",
            "equipment_module",
            _ref("PhysicalAsset", "asset-unit-assembly"),
        ),
        _asset_from_golden(
            golden_objects,
            "asset-ctrl-pump-plc",
            "control_module",
            _ref("PhysicalAsset", "asset-equip-vacuum-pump"),
        ),
        _asset_from_golden(golden_objects, "asset-furnace-01", "process_cell"),
    ]
    for asset in assets:
        rep = validator.validate("objects/PhysicalAsset.schema.json", asset)
        assert rep.passed, f"{asset['id']}: {[i.to_dict() for i in rep.issues]}"
    hierarchy_rep = validate_asset_hierarchy(assets)
    assert hierarchy_rep.passed, [i.to_dict() for i in hierarchy_rep.issues]

    # 2) 两件单件产品与单件机加工序（有序工步 + 程序包 + 参数配方）
    products: list[dict[str, Any]] = []
    for index in (1, 2):
        product = copy.deepcopy(golden_objects["ProductSN"])
        product["id"] = f"sn-panel-000{index}"
        product["sourceRecordId"] = f"SN-PANEL-000{index}"
        product["productSn"] = f"SN-PANEL-000{index}"
        assert validator.validate("objects/ProductSN.schema.json", product).passed
        products.append(product)

    op_machining = copy.deepcopy(golden_objects["OperationDefinition"])
    op_machining.update(
        {
            "id": "op-machining-01",
            "sourceRecordId": "OP-MACH-01",
            "operationCode": "OP-MACH-01",
            "operationName": "单件精密机加",
        }
    )
    op_machining["phases"] = [
        {
            "phaseCode": "PH-MACH-010",
            "sequenceNo": 1,
            "phaseName": "装夹找正",
            "phaseType": "SETUP",
            "expectedDurationSec": 60,
            "standardChangeoverSec": 10,
            "requiredEquipmentModuleCapabilities": ["FIXTURE_CLAMP"],
        },
        {
            "phaseCode": "PH-MACH-020",
            "sequenceNo": 2,
            "phaseName": "精加工",
            "phaseType": "PROCESS",
            "expectedDurationSec": 180,
            "standardYieldRate": 0.99,
            "requiredEquipmentModuleCapabilities": ["CNC_SPINDLE"],
        },
    ]
    rep = validator.validate("objects/OperationDefinition.schema.json", op_machining)
    assert rep.passed, [i.to_dict() for i in rep.issues]
    assert validate_operation_phases(op_machining).passed

    package = _envelope(
        "ProgramPackage",
        "pkg-machining-01",
        programCode="PP-MACH-01",
        programType="NC",
        packageStatus="RELEASED",
        files=[
            {
                "relativePath": "nc/panel_machining.nc",
                "sha256": "a" * 64,
                "sizeBytes": 2048,
            }
        ],
        compatibleAssetClasses=["CNC_LATHE"],
        compatibleOperationRefs=[_ref("OperationDefinition", "op-machining-01")],
    )
    assert validator.validate(
        "extensions/isa88/ProgramPackage.schema.json", package
    ).passed
    assert validate_program_package(package).passed

    machining_recipe = _envelope(
        "ControlRecipe",
        "recipe-machining-01",
        recipeCode="CR-MACH-01",
        recipeStatus="RELEASED",
        targetOperationRef=_ref("OperationDefinition", "op-machining-01"),
        parameters=[
            {
                "pointId": "pt-torque-nm",
                "parameterName": "拧紧扭矩",
                "setpointValue": 32.0,
                "engineeringUnit": "N·m",
                "lowerLimit": 30.5,
                "upperLimit": 33.5,
                "phaseCode": "PH-MACH-020",
            }
        ],
        programPackageRef=_ref("ProgramPackage", "pkg-machining-01"),
    )
    assert validator.validate(
        "extensions/isa88/ControlRecipe.schema.json", machining_recipe
    ).passed
    assert validate_control_recipe(machining_recipe).passed

    machining_executions: list[dict[str, Any]] = []
    for index, product in enumerate(products, start=1):
        execution = copy.deepcopy(golden_objects["OperationExecution"])
        execution.update(
            {
                "id": f"exec-machining-000{index}",
                "sourceRecordId": f"EXEC-MACH-000{index}",
                "executionCode": f"EXEC-MACH-000{index}",
                "executionState": "COMPLETED",
            }
        )
        execution["productSnRef"] = _ref("ProductSN", product["id"])
        execution["operationDefRef"] = _ref("OperationDefinition", "op-machining-01")
        execution["physicalAssetRef"] = _ref("PhysicalAsset", "asset-nutrunner-07")
        execution["phaseExecutions"] = [
            {
                "phaseCode": "PH-MACH-010",
                "sequenceNo": 1,
                "executionState": "COMPLETED",
                "startedAt": "2026-12-28T01:00:00Z",
                "completedAt": "2026-12-28T01:01:00Z",
                "resultCode": "PASS",
            },
            {
                "phaseCode": "PH-MACH-020",
                "sequenceNo": 2,
                "executionState": "COMPLETED",
                "startedAt": "2026-12-28T01:01:00Z",
                "completedAt": "2026-12-28T01:04:00Z",
                "physicalAssetRef": _ref("PhysicalAsset", "asset-nutrunner-07"),
                "resultCode": "PASS",
            },
        ]
        rep = validator.validate("objects/OperationExecution.schema.json", execution)
        assert rep.passed, [i.to_dict() for i in rep.issues]
        assert validate_phase_executions(execution, op_machining).passed
        machining_executions.append(execution)

    # 3) 整炉热处理批处理：两件单件同炉 + 热处理炉 + 炉温配方，并做实测判定
    heat_recipe = _envelope(
        "ControlRecipe",
        "recipe-heat-0001",
        recipeCode="CR-HEAT-0001",
        recipeStatus="RELEASED",
        targetOperationRef=_ref("OperationDefinition", "op-heat-treat-01"),
        parameters=[
            {
                "pointId": "pt-furnace-temp-c",
                "parameterName": "目标炉温",
                "setpointValue": 850.0,
                "engineeringUnit": "°C",
                "lowerLimit": 840.0,
                "upperLimit": 860.0,
                "phaseCode": "P_HEAT",
            }
        ],
    )
    assert validator.validate(
        "extensions/isa88/ControlRecipe.schema.json", heat_recipe
    ).passed
    assert validate_control_recipe(heat_recipe).passed

    batch = _envelope(
        "ProcessBatch",
        "batch-heat-0001",
        batchCode="PB-HT-0001",
        batchStatus="COMPLETED",
        processType="HEAT_TREAT",
        equipmentRef=_ref("PhysicalAsset", "asset-furnace-01"),
        memberProductSnRefs=[_ref("ProductSN", product["id"]) for product in products],
        controlRecipeRef=_ref("ControlRecipe", "recipe-heat-0001"),
        workOrderRefs=[_ref("WorkOrder", "wo-202612-001")],
        startedAt="2026-12-28T02:00:00Z",
        completedAt="2026-12-28T03:30:00Z",
        notes="两件单件同炉真空热处理",
    )
    rep = validator.validate(PROCESS_BATCH_SCHEMA, batch)
    assert rep.passed, [i.to_dict() for i in rep.issues]
    assert validate_process_batch(batch).passed

    measurement = evaluate_measurement_against_recipe(
        heat_recipe,
        point_id="pt-furnace-temp-c",
        measured_value=852.0,
        phase_code="P_HEAT",
    )
    assert measurement["matched"] is True
    assert measurement["resultCode"] == "PASS"

    # 4) 拆回单件总装；设备树子模块真空泵过热触发 PackML Holding / Aborted 停机
    op_assembly = copy.deepcopy(op_machining)
    op_assembly.update(
        {
            "id": "op-assembly-01",
            "sourceRecordId": "OP-ASM-01",
            "operationCode": "OP-ASM-01",
            "operationName": "单件总装与复检",
        }
    )
    op_assembly["phases"] = [
        {
            "phaseCode": "PH-ASM-010",
            "sequenceNo": 1,
            "phaseName": "总装装配",
            "phaseType": "PROCESS",
            "expectedDurationSec": 120,
            "requiredEquipmentModuleCapabilities": ["VACUUM_CLAMP"],
        },
        {
            "phaseCode": "PH-ASM-020",
            "sequenceNo": 2,
            "phaseName": "总装复检",
            "phaseType": "INSPECT",
            "expectedDurationSec": 60,
            "requiredEquipmentModuleCapabilities": ["VACUUM_LEAK_CHECK"],
        },
    ]
    assert validator.validate("objects/OperationDefinition.schema.json", op_assembly).passed
    assert validate_operation_phases(op_assembly).passed

    assembly_executions: list[dict[str, Any]] = []
    for index, product in enumerate(products, start=1):
        execution = copy.deepcopy(golden_objects["OperationExecution"])
        execution.update(
            {
                "id": f"exec-assembly-000{index}",
                "sourceRecordId": f"EXEC-ASM-000{index}",
                "executionCode": f"EXEC-ASM-000{index}",
                "executionState": "HOLD",
            }
        )
        execution["productSnRef"] = _ref("ProductSN", product["id"])
        execution["operationDefRef"] = _ref("OperationDefinition", "op-assembly-01")
        execution["physicalAssetRef"] = _ref("PhysicalAsset", "asset-unit-assembly")
        execution["phaseExecutions"] = [
            {
                "phaseCode": "PH-ASM-010",
                "sequenceNo": 1,
                "executionState": "COMPLETED",
                "startedAt": "2026-12-28T04:00:00Z",
                "completedAt": "2026-12-28T04:02:00Z",
                "physicalAssetRef": _ref("PhysicalAsset", "asset-unit-assembly"),
                "resultCode": "PASS",
            },
            {
                "phaseCode": "PH-ASM-020",
                "sequenceNo": 2,
                "executionState": "HOLD",
                "startedAt": "2026-12-28T04:02:00Z",
                "physicalAssetRef": _ref("PhysicalAsset", "asset-equip-vacuum-pump"),
                "resultCode": "NA",
                "notes": "真空泵过热保护停机",
            },
        ]
        rep = validator.validate("objects/OperationExecution.schema.json", execution)
        assert rep.passed, [i.to_dict() for i in rep.issues]
        assert validate_phase_executions(execution, op_assembly).passed
        assembly_executions.append(execution)

    fault_frames: list[dict[str, Any]] = []
    for packml_state in ("Holding", "Aborted"):
        frame = _state_frame(
            packmlState=packml_state,
            qualityCode="Bad",
            unitMode="Production",
            stateReasonCode="VACUUM_PUMP_OVERHEAT",
            stateReasonText="真空泵过热保护停机",
        )
        rep = validator.validate("runtime/state.schema.json", frame)
        assert rep.passed, [i.to_dict() for i in rep.issues]
        assert validate_packml_state_frame(frame).passed
        assert is_abnormal_packml_state(packml_state)
        fault_frames.append(frame)

    pump_ancestors = get_asset_ancestors(
        assets, _ref("PhysicalAsset", "asset-equip-vacuum-pump")
    )
    assert [item["id"] for item in pump_ancestors] == [
        "asset-unit-assembly",
        "asset-cell-assembly",
    ]

    # 5) 全链路规范关系写入校验：机加/总装执行关联程序包与配方，批次包含单件并使用炉温配方
    edges: list[dict[str, Any]] = []
    for execution in machining_executions:
        execution_ref = _ref("OperationExecution", execution["id"])
        edges.append(
            {
                "relationFamily": "EXECUTION_USES_PROGRAM_PACKAGE",
                "source": execution_ref,
                "target": _ref("ProgramPackage", package["id"]),
            }
        )
        edges.append(
            {
                "relationFamily": "EXECUTION_USES_CONTROL_RECIPE",
                "source": execution_ref,
                "target": _ref("ControlRecipe", machining_recipe["id"]),
            }
        )
    for product in products:
        edges.append(
            {
                "relationFamily": "BATCH_CONTAINS_PRODUCT_SN",
                "source": _ref("ProcessBatch", batch["id"]),
                "target": _ref("ProductSN", product["id"]),
            }
        )
    edges.append(
        {
            "relationFamily": "BATCH_USES_CONTROL_RECIPE",
            "source": _ref("ProcessBatch", batch["id"]),
            "target": _ref("ControlRecipe", heat_recipe["id"]),
        }
    )
    for child_id, parent_id in (
        ("asset-unit-assembly", "asset-cell-assembly"),
        ("asset-equip-vacuum-pump", "asset-unit-assembly"),
        ("asset-ctrl-pump-plc", "asset-equip-vacuum-pump"),
    ):
        edges.append(
            {
                "relationFamily": "ASSET_CONTAINS_SUBASSET",
                "source": _ref("PhysicalAsset", parent_id),
                "target": _ref("PhysicalAsset", child_id),
            }
        )

    assert len(assembly_executions) == 2
    assert len(fault_frames) == 2
    for edge in edges:
        single = validate_canonical_relation(edge, relation_registry, write_zone="official")
        assert single.passed, f"{edge['relationFamily']}: {[i.to_dict() for i in single.issues]}"
    batch_rep = validate_canonical_relation_batch(edges, relation_registry, write_zone="official")
    assert batch_rep.passed, [i.to_dict() for i in batch_rep.issues]
