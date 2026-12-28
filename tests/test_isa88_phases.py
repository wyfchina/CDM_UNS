"""W2-02：ISA-88 有序工步（phases[]）与工步执行明细（phaseExecutions[]）测试。"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from core.phase_rules import (
    E_PHASE_DUPLICATE_CODE,
    E_PHASE_DUPLICATE_SEQUENCE,
    E_PHASE_INVALID_TIME_RANGE,
    E_PHASE_NOT_IN_DEFINITION,
    E_PHASE_SEQUENCE_MISMATCH,
    validate_operation_phases,
    validate_phase_executions,
)
from core.schema_loader import SchemaRegistryValidator

ROOT_DIR = Path(__file__).resolve().parents[1]
SCHEMAS_ROOT = ROOT_DIR / "profiles" / "schemas"
POSITIVE_OBJECTS = ROOT_DIR / "data" / "golden" / "positive" / "cdm_16_objects.json"


@pytest.fixture(scope="module")
def validator() -> SchemaRegistryValidator:
    return SchemaRegistryValidator(SCHEMAS_ROOT)


@pytest.fixture(scope="module")
def golden_objects() -> dict[str, dict[str, Any]]:
    doc = json.loads(POSITIVE_OBJECTS.read_text(encoding="utf-8"))
    return {item["kind"]: item for item in doc["objects"]}


def _operation_definition(golden_objects: dict[str, dict[str, Any]]) -> dict[str, Any]:
    op_def = copy.deepcopy(golden_objects["OperationDefinition"])
    op_def["phases"] = [
        {
            "phaseCode": "PH-COP-010",
            "sequenceNo": 1,
            "phaseName": "夹紧",
            "phaseType": "SETUP",
            "expectedDurationSec": 12,
            "standardChangeoverSec": 5,
            "requiredEquipmentModuleCapabilities": ["FIXTURE_CLAMP"],
            "standardRefs": [
                {"kind": "ProcessStandard", "id": "std-clamp-10", "revision": "rev-001"}
            ],
        },
        {
            "phaseCode": "PH-COP-020",
            "sequenceNo": 2,
            "phaseName": "预拧紧",
            "phaseType": "PROCESS",
            "expectedDurationSec": 18,
            "standardChangeoverSec": 0,
            "standardYieldRate": 0.995,
            "requiredEquipmentModuleCapabilities": ["NUTRUNNER_PRE_TORQUE"],
        },
        {
            "phaseCode": "PH-COP-030",
            "sequenceNo": 3,
            "phaseName": "终拧紧",
            "phaseType": "PROCESS",
            "expectedDurationSec": 25,
            "standardYieldRate": 1,
            "requiredEquipmentModuleCapabilities": ["NUTRUNNER_FINAL_TORQUE"],
        },
        {
            "phaseCode": "PH-COP-040",
            "sequenceNo": 4,
            "phaseName": "保压检漏",
            "phaseType": "INSPECT",
            "expectedDurationSec": 90,
            "standardYieldRate": 0.98,
            "requiredEquipmentModuleCapabilities": ["HELIUM_LEAK_TESTER"],
        },
    ]
    return op_def


def _operation_execution(golden_objects: dict[str, dict[str, Any]]) -> dict[str, Any]:
    execution = copy.deepcopy(golden_objects["OperationExecution"])
    execution["phaseExecutions"] = [
        {
            "phaseCode": "PH-COP-010",
            "sequenceNo": 1,
            "executionState": "COMPLETED",
            "startedAt": "2026-12-16T01:20:00Z",
            "completedAt": "2026-12-16T01:20:12Z",
            "resultCode": "PASS",
            "notes": "夹紧到位",
        },
        {
            "phaseCode": "PH-COP-020",
            "sequenceNo": 2,
            "executionState": "COMPLETED",
            "startedAt": "2026-12-16T01:20:12Z",
            "completedAt": "2026-12-16T01:20:30Z",
            "resultCode": "PASS",
        },
        {
            "phaseCode": "PH-COP-030",
            "sequenceNo": 3,
            "executionState": "COMPLETED",
            "startedAt": "2026-12-16T01:20:30Z",
            "completedAt": "2026-12-16T01:20:55Z",
            "physicalAssetRef": {
                "kind": "PhysicalAsset",
                "id": "asset-nutrunner-07",
                "revision": "rev-001",
            },
            "resultCode": "PASS",
        },
        {
            "phaseCode": "PH-COP-040",
            "sequenceNo": 4,
            "executionState": "RUNNING",
            "startedAt": "2026-12-16T01:20:55Z",
            "resultCode": "NA",
            "notes": "保压检漏进行中",
        },
    ]
    return execution


def test_operation_definition_accepts_ordered_phases(
    validator: SchemaRegistryValidator,
    golden_objects: dict[str, dict[str, Any]],
) -> None:
    op_def = _operation_definition(golden_objects)
    assert validator.validate("objects/OperationDefinition.schema.json", op_def).passed
    assert validate_operation_phases(op_def).passed


def test_operation_execution_accepts_phase_executions(
    validator: SchemaRegistryValidator,
    golden_objects: dict[str, dict[str, Any]],
) -> None:
    op_def = _operation_definition(golden_objects)
    execution = _operation_execution(golden_objects)
    assert validator.validate("objects/OperationExecution.schema.json", execution).passed
    assert validate_phase_executions(execution, op_def).passed


def test_legacy_samples_without_phase_fields_still_pass(
    validator: SchemaRegistryValidator,
    golden_objects: dict[str, dict[str, Any]],
) -> None:
    legacy_def = golden_objects["OperationDefinition"]
    legacy_exec = golden_objects["OperationExecution"]
    assert "phases" not in legacy_def
    assert "phaseExecutions" not in legacy_exec
    assert validator.validate("objects/OperationDefinition.schema.json", legacy_def).passed
    assert validator.validate("objects/OperationExecution.schema.json", legacy_exec).passed
    assert validate_operation_phases(legacy_def).passed
    assert validate_phase_executions(legacy_exec, legacy_def).passed


def test_top_level_unknown_property_is_sealed(
    validator: SchemaRegistryValidator,
    golden_objects: dict[str, dict[str, Any]],
) -> None:
    op_def = _operation_definition(golden_objects)
    op_def["unexpectedTopLevel"] = "must-be-rejected"
    assert not validator.validate("objects/OperationDefinition.schema.json", op_def).passed

    execution = _operation_execution(golden_objects)
    execution["unexpectedTopLevel"] = "must-be-rejected"
    assert not validator.validate("objects/OperationExecution.schema.json", execution).passed


def test_invalid_phase_type_and_result_code_rejected(
    validator: SchemaRegistryValidator,
    golden_objects: dict[str, dict[str, Any]],
) -> None:
    op_def = _operation_definition(golden_objects)
    op_def["phases"][0]["phaseType"] = "UNKNOWN_PHASE"
    assert not validator.validate("objects/OperationDefinition.schema.json", op_def).passed

    execution = _operation_execution(golden_objects)
    execution["phaseExecutions"][0]["resultCode"] = "UNKNOWN_RESULT"
    execution["phaseExecutions"][1]["executionState"] = "UNKNOWN_STATE"
    assert not validator.validate("objects/OperationExecution.schema.json", execution).passed


def test_duplicate_phase_code_reported(golden_objects: dict[str, dict[str, Any]]) -> None:
    op_def = _operation_definition(golden_objects)
    op_def["phases"][1]["phaseCode"] = op_def["phases"][0]["phaseCode"]
    report = validate_operation_phases(op_def)
    assert not report.passed
    assert report.has_code(E_PHASE_DUPLICATE_CODE)


def test_duplicate_sequence_no_reported(golden_objects: dict[str, dict[str, Any]]) -> None:
    op_def = _operation_definition(golden_objects)
    op_def["phases"][2]["sequenceNo"] = 2
    report = validate_operation_phases(op_def)
    assert not report.passed
    assert report.has_code(E_PHASE_DUPLICATE_SEQUENCE)


def test_phase_optional_numeric_must_be_finite_non_bool(golden_objects: dict[str, dict[str, Any]]) -> None:
    op_def = _operation_definition(golden_objects)
    op_def["phases"][0]["expectedDurationSec"] = True
    assert not validate_operation_phases(op_def).passed

    op_def = _operation_definition(golden_objects)
    op_def["phases"][0]["expectedDurationSec"] = float("nan")
    assert not validate_operation_phases(op_def).passed

    op_def = _operation_definition(golden_objects)
    op_def["phases"][1]["standardYieldRate"] = 1.2
    assert not validate_operation_phases(op_def).passed

    op_def = _operation_definition(golden_objects)
    op_def["phases"][0]["sequenceNo"] = True
    assert not validate_operation_phases(op_def).passed


def test_phase_execution_unknown_or_mismatched_sequence(
    golden_objects: dict[str, dict[str, Any]],
) -> None:
    op_def = _operation_definition(golden_objects)
    execution = _operation_execution(golden_objects)
    execution["phaseExecutions"][0]["phaseCode"] = "PH-NOT-DECLARED"
    report = validate_phase_executions(execution, op_def)
    assert not report.passed
    assert report.has_code(E_PHASE_NOT_IN_DEFINITION)

    execution = _operation_execution(golden_objects)
    execution["phaseExecutions"][2]["sequenceNo"] = 9
    report = validate_phase_executions(execution, op_def)
    assert not report.passed
    assert report.has_code(E_PHASE_SEQUENCE_MISMATCH)


def test_phase_execution_time_order_and_timezone(
    golden_objects: dict[str, dict[str, Any]],
) -> None:
    execution = _operation_execution(golden_objects)
    execution["phaseExecutions"][0]["completedAt"] = "2026-12-16T01:19:59Z"
    report = validate_phase_executions(execution)
    assert not report.passed
    assert report.has_code(E_PHASE_INVALID_TIME_RANGE)

    execution = _operation_execution(golden_objects)
    execution["phaseExecutions"][1]["startedAt"] = "2026-12-16T01:20:12"
    execution["phaseExecutions"][1]["completedAt"] = "2026-12-16T01:20:30"
    report = validate_phase_executions(execution)
    assert not report.passed
    assert report.has_code(E_PHASE_INVALID_TIME_RANGE)

    execution = _operation_execution(golden_objects)
    execution["phaseExecutions"][2]["completedAt"] = "not-a-timestamp"
    report = validate_phase_executions(execution)
    assert not report.passed
    assert report.has_code(E_PHASE_INVALID_TIME_RANGE)


def test_phase_execution_accepts_timezone_offset_and_no_definition(
    golden_objects: dict[str, dict[str, Any]],
) -> None:
    execution = _operation_execution(golden_objects)
    execution["phaseExecutions"][0]["startedAt"] = "2026-12-16T09:20:00+08:00"
    execution["phaseExecutions"][0]["completedAt"] = "2026-12-16T09:20:12+08:00"
    assert validate_phase_executions(execution).passed


def test_phase_rule_ignores_missing_collections(
    golden_objects: dict[str, dict[str, Any]],
) -> None:
    assert validate_operation_phases(copy.deepcopy(golden_objects["OperationDefinition"])).passed
    assert validate_phase_executions(copy.deepcopy(golden_objects["OperationExecution"])).passed
