"""v0.6 Stage 1：权威矩阵 12 条加载期静态门禁、越权止血、计算字段只读与单源防覆盖测试。"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from control_plane.app import create_app
from control_plane.integration import (
    AuthorityMatrixValidationError,
    IntegrationService,
    validate_authority_matrix,
)
from ledger.store import UnifiedLedgerStore

ROOT_DIR = Path(__file__).resolve().parents[1]
MATRIX_PATH = ROOT_DIR / "profiles" / "authority" / "authority-matrix.example.json"


def _load_matrix() -> dict[str, Any]:
    return json.loads(MATRIX_PATH.read_text(encoding="utf-8"))


def _issues(report: Any) -> list[Any]:
    return list(report.issues)


def _codes(report: Any) -> set[str]:
    return {issue.code for issue in report.issues}


def test_default_authority_matrix_passes_static_gate_and_declares_assembly() -> None:
    matrix = _load_matrix()
    work_order = matrix["objectAuthorities"]["WorkOrder"]
    assert work_order["fieldSources"]["adoptedProcessStandards"]["system"] == "PLM"
    assembly = work_order["assembly"]
    assert assembly["mode"] == "multi_source_disjoint"
    assert assembly["mergeStrategy"] == "DISJOINT_FIELD_MERGE"
    assert set(assembly["fieldGroups"]) == {"erp_plan", "plm_process", "mes_execution"}
    assert "sourceVersion" not in assembly["fieldGroups"]["erp_plan"]["requiredFields"]
    assert set(assembly["computedFields"]) == {"toleranceSpecCount", "governedPointIds", "frozenToleranceSha256"}

    report = validate_authority_matrix(matrix, schemas_root=ROOT_DIR / "profiles" / "schemas")
    assert report.passed, [issue.to_dict() for issue in report.issues]


@pytest.mark.parametrize(
    ("name", "mutate", "expected_code"),
    [
        (
            "ownerSystem 未声明",
            lambda m: m["objectAuthorities"]["WorkOrder"]["assembly"]["fieldGroups"]["erp_plan"].__setitem__("ownerSystem", "UNKNOWN_SYS"),
            "E_CONFIG_INVALID",
        ),
        (
            "writeMode 非法",
            lambda m: m["objectAuthorities"]["WorkOrder"]["assembly"]["fieldGroups"]["erp_plan"].__setitem__("writeMode", "last_write_wins"),
            "E_CONFIG_INVALID",
        ),
        (
            "sourceVersionFormat 非法",
            lambda m: m["objectAuthorities"]["WorkOrder"]["assembly"]["fieldGroups"]["erp_plan"].__setitem__("sourceVersionFormat", "semver"),
            "E_CONFIG_INVALID",
        ),
        (
            "组内字段重复",
            lambda m: m["objectAuthorities"]["WorkOrder"]["assembly"]["fieldGroups"]["erp_plan"]["optionalFields"].append("productCode"),
            "E_CONFIG_INVALID",
        ),
        (
            "跨组字段重叠",
            lambda m: m["objectAuthorities"]["WorkOrder"]["assembly"]["fieldGroups"]["plm_process"]["optionalFields"].append("productCode"),
            "E_CONFIG_INVALID",
        ),
        (
            "字段未在 fieldSources 声明",
            lambda m: m["objectAuthorities"]["WorkOrder"]["assembly"]["fieldGroups"]["erp_plan"]["optionalFields"].append("ghostField"),
            "E_CONFIG_INVALID",
        ),
        (
            "入站字段来源系统与组 owner 不一致",
            lambda m: m["objectAuthorities"]["WorkOrder"]["fieldSources"]["productCode"].__setitem__("system", "MES"),
            "E_CONFIG_INVALID",
        ),
        (
            "sourceVersion 列入组业务字段",
            lambda m: m["objectAuthorities"]["WorkOrder"]["assembly"]["fieldGroups"]["erp_plan"]["optionalFields"].append("sourceVersion"),
            "E_CONFIG_INVALID",
        ),
        (
            "受控初值覆盖入站字段",
            lambda m: m["objectAuthorities"]["WorkOrder"]["assembly"]["initialControlledDefaults"].__setitem__("productCode", "X"),
            "E_CONFIG_INVALID",
        ),
        (
            "必需字段组未覆盖领域必填项",
            lambda m: m["objectAuthorities"]["WorkOrder"]["assembly"]["fieldGroups"]["erp_plan"]["requiredFields"].remove("targetQuantity"),
            "E_CONFIG_INVALID",
        ),
        (
            "mergeStrategy 非法",
            lambda m: m["objectAuthorities"]["WorkOrder"]["assembly"].__setitem__("mergeStrategy", "LAST_WRITE_WINS"),
            "E_CONFIG_INVALID",
        ),
        (
            "计算字段与字段组重叠",
            lambda m: m["objectAuthorities"]["WorkOrder"]["assembly"]["computedFields"].__setitem__(
                "productCode",
                {
                    "storageTarget": "revision_computed_extension",
                    "operator": "canonical_sha256",
                    "inputs": ["frozenToleranceSpecs"],
                },
            ),
            "E_CONFIG_INVALID",
        ),
        (
            "计算字段引用未声明输入",
            lambda m: m["objectAuthorities"]["WorkOrder"]["assembly"]["computedFields"]["toleranceSpecCount"].__setitem__("inputs", ["notDeclared"]),
            "E_CONFIG_INVALID",
        ),
        (
            "storageTarget 非法",
            lambda m: m["objectAuthorities"]["WorkOrder"]["assembly"]["computedFields"]["toleranceSpecCount"].__setitem__("storageTarget", "db_column"),
            "E_CONFIG_INVALID",
        ),
        (
            "core_schema_field 不在核心 Schema properties",
            lambda m: m["objectAuthorities"]["WorkOrder"]["assembly"]["computedFields"].__setitem__(
                "ghostComputed",
                {
                    "storageTarget": "core_schema_field",
                    "operator": "array_length",
                    "inputs": ["frozenToleranceSpecs"],
                },
            ),
            "E_CONFIG_INVALID",
        ),
        (
            "未知算子参数",
            lambda m: m["objectAuthorities"]["WorkOrder"]["assembly"]["computedFields"]["toleranceSpecCount"].__setitem__("params", {"unexpected": 1}),
            "E_CONFIG_INVALID",
        ),
        (
            "未知算子名",
            lambda m: m["objectAuthorities"]["WorkOrder"]["assembly"]["computedFields"]["toleranceSpecCount"].__setitem__("operator", "eval_script"),
            "E_CONFIG_INVALID",
        ),
        (
            "脚本表达式算子",
            lambda m: m["objectAuthorities"]["WorkOrder"]["assembly"]["computedFields"]["toleranceSpecCount"].__setitem__("operator", "__import__('os')"),
            "E_COND_CUSTOM_SCRIPT_FORBIDDEN",
        ),
        (
            "template_concat 表达式模板",
            lambda m: m["objectAuthorities"]["WorkOrder"]["assembly"]["computedFields"].__setitem__(
                "toleranceSpecCount",
                {
                    "storageTarget": "revision_computed_extension",
                    "operator": "template_concat",
                    "inputs": ["frozenToleranceSpecs"],
                    "params": {"template": "eval({frozenToleranceSpecs})"},
                },
            ),
            "E_COND_CUSTOM_SCRIPT_FORBIDDEN",
        ),
    ],
)
def test_authority_matrix_static_gate_rejects_invalid_configurations(
    name: str, mutate: Any, expected_code: str
) -> None:
    matrix = _load_matrix()
    mutate(matrix)
    report = validate_authority_matrix(matrix, schemas_root=ROOT_DIR / "profiles" / "schemas")
    assert not report.passed, name
    assert expected_code in _codes(report), (name, [issue.to_dict() for issue in _issues(report)])


def test_authority_matrix_detects_computed_cycle_and_service_constructor_fails() -> None:
    matrix = _load_matrix()
    computed = matrix["objectAuthorities"]["WorkOrder"]["assembly"]["computedFields"]
    computed["toleranceSpecCount"]["inputs"] = ["governedPointIds"]
    computed["governedPointIds"]["inputs"] = ["toleranceSpecCount"]
    report = validate_authority_matrix(matrix, schemas_root=ROOT_DIR / "profiles" / "schemas")
    assert not report.passed
    assert "E_ASSEMBLY_COMPUTED_CYCLE_DETECTED" in _codes(report)

    with pytest.raises(AuthorityMatrixValidationError, match="E_ASSEMBLY_COMPUTED_CYCLE_DETECTED"):
        IntegrationService(
            UnifiedLedgerStore(":memory:"),
            environment="test",
            config_version="1.0.0",
            authority_matrix=matrix,
        )


def test_mapping_rejects_computed_field_as_readonly(tmp_path: Path) -> None:
    app = create_app(runtime_dir=tmp_path / "runtime", initial_env="test")
    service: IntegrationService = app.state.service.integrations
    validation = service.validate_mapping_definition(
        "excel-import", "frozenToleranceSpecs", "WorkOrder", "toleranceSpecCount",
    )
    assert validation["passed"] is False
    assert any(
        item.get("code") == "E_ASSEMBLY_COMPUTED_FIELD_READONLY" and item["field"] == "targetField"
        for item in validation["errors"]
    )
    with pytest.raises(ValueError, match="E_ASSEMBLY_COMPUTED_FIELD_READONLY"):
        service.save_mapping(
            connector_id="excel-import", source_path="frozenToleranceSpecs",
            target_kind="WorkOrder", target_field="governedPointIds",
        )


def test_authority_non_action_path_blocks_control_plane_fields_but_action_allows() -> None:
    service = IntegrationService(
        UnifiedLedgerStore(":memory:"), environment="test", config_version="1.0.0",
    )
    service.register_connector(
        "erp-direct", system_kind="ERP", connector_type="mock",
        handler=lambda operation, payload: {"ok": True}, mapping_version="v1", capabilities=["read"],
    )
    allowed, violations, details = service._authority_decision(
        target_kind="WorkOrder",
        mapped_fields={"workOrderCode": "WO-1", "orderStatus": "RELEASED"},
        connector_system="ERP",
        action=None,
    )
    assert allowed is False
    assert any("orderStatus" in item for item in violations)
    assert details["fields"]["orderStatus"]["decision"] == "denied_authority_mismatch"
    assert details["fields"]["orderStatus"]["mode"] == "denied"

    # 显式动作路径仍可写 AdoptWorkOrder 的受控字段（动作权威系统为 MES）
    allowed_action, action_violations, action_details = service._authority_decision(
        target_kind="WorkOrder",
        mapped_fields={"orderStatus": "RELEASED"},
        connector_system="MES",
        action="AdoptWorkOrder",
    )
    assert allowed_action is True
    assert action_violations == []
    assert action_details["fields"]["orderStatus"]["decision"] == "allowed"


def test_single_source_existing_official_rejects_partial_or_non_increasing_revision(tmp_path: Path) -> None:
    service = IntegrationService(
        UnifiedLedgerStore(tmp_path / "ledger.db"), environment="test", config_version="1.0.0",
    )
    service.register_connector(
        "wms-test", system_kind="WMS", connector_type="mock",
        handler=lambda operation, payload: {"ok": True}, mapping_version="v1", capabilities=["read"],
    )
    for source_path, target_field, transform in [
        ("materialLotId", "materialLotId", {"trim": True}),
        ("lotNumber", "lotNumber", {"trim": True}),
        ("materialCode", "materialCode", {"trim": True}),
        ("quantity", "quantity", {"number": True}),
        ("unitOfMeasure", "unitOfMeasure", {"trim": True}),
        ("lotStatus", "lotStatus", {"trim": True}),
    ]:
        saved = service.save_mapping(
            connector_id="wms-test", source_path=source_path, target_kind="MaterialLot",
            target_field=target_field, transform=transform,
        )
        service.confirm_mapping(saved["mappingId"], actor="steward-1")

    def _run_candidate(payload: dict[str, Any], source_record_id: str) -> dict[str, Any]:
        service.ingest_dataset(connector_id="wms-test", source_record_id=source_record_id, payload=payload)
        service.execute_mapping("wms-test", actor="steward-1")
        hit = next(
            c for c in service.list_candidates(connector_id="wms-test", target_kind="MaterialLot")
            if c["sourceRecordId"] == source_record_id
        )
        return hit

    full_v1 = {
        "materialLotId": "lot-001", "lotNumber": "LOT-001", "materialCode": "BOLT",
        "quantity": 10, "unitOfMeasure": "EA", "lotStatus": "AVAILABLE",
        "dataOrigin": "production", "authorityStatus": "approved", "sourceVersion": "1",
    }
    c1 = _run_candidate(full_v1, "lot-row-1")
    promoted1 = service.promote_candidate(c1["candidateId"], actor="steward-1")
    assert promoted1["status"] == "PROMOTED"
    assert promoted1["object"]["revision"] == "rev-1"

    # 已有正式对象时，半截候选禁止用占位值覆盖
    partial_v2 = {
        "materialLotId": "lot-001", "lotNumber": "LOT-001",
        "dataOrigin": "production", "authorityStatus": "approved", "sourceVersion": "2",
    }
    c2 = _run_candidate(partial_v2, "lot-row-2")
    with pytest.raises(ValueError, match="E_ASSEMBLY_INCOMPLETE"):
        service.promote_candidate(c2["candidateId"], actor="steward-1")
    assert any(
        q["errorCode"] == "E_ASSEMBLY_INCOMPLETE" and q["sourceRecordId"] == "lot-row-2"
        for q in service.list_quarantine(connector_id="wms-test")
    )

    # 新修订必须严格大于当前最新修订
    full_same_rev = {**full_v1, "lotStatus": "ALLOCATED", "sourceVersion": "2", "revision": "rev-1"}
    c3 = _run_candidate(full_same_rev, "lot-row-3")
    with pytest.raises(ValueError, match="E_PROMOTION_VALIDATION"):
        service.promote_candidate(c3["candidateId"], actor="steward-1")

    # 完整且严格更大的修订可以正常升版
    full_v2 = {**full_v1, "lotStatus": "ALLOCATED", "sourceVersion": "2"}
    c4 = _run_candidate(full_v2, "lot-row-4")
    promoted2 = service.promote_candidate(c4["candidateId"], actor="steward-1")
    assert promoted2["status"] == "PROMOTED"
    assert promoted2["object"]["revision"] == "rev-2"
    assert promoted2["object"]["lotStatus"] == "ALLOCATED"