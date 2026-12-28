"""W1-04 公共规范关系扩充、错误码/i18n 收口、模型目录合并遍历与来源映射测试。"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from control_plane.governance_catalog import RELATION_VERB_ZH
from control_plane.service import ControlPlaneService
from core import business_rules, errors
from core.business_rules import (
    E_OPERATION_STANDARD_REFS_REQUIRED,
    E_ROLE_HIERARCHY_SCOPE_INCOMPLETE,
    to_shared_work_order_anchor,
)
from core.errors import E_REL_ENDPOINT_MISMATCH
from core.governance import map_external_data_origin
from core.relations import validate_canonical_relation

ROOT = Path(__file__).resolve().parents[1]

EXPECTED_RELATIONS: dict[str, dict[str, object]] = {
    "ROLE_LOCATED_IN_SITE": {
        "cardinality": "many_to_one",
        "pairs": {("ManufacturingRole", "Site")},
    },
    "ROLE_USES_CALENDAR": {
        "cardinality": "many_to_one",
        "pairs": {("ManufacturingRole", "CalendarProfile"), ("Site", "CalendarProfile")},
    },
    "BOM_CONSUMES_MATERIAL": {
        "cardinality": "many_to_many",
        "pairs": {("BOMDefinition", "MaterialDefinition")},
    },
    "WORK_ORDER_FULFILLS_DEMAND": {
        "cardinality": "many_to_many",
        "pairs": {("WorkOrder", "OrderDemand")},
    },
}


@pytest.fixture(scope="module")
def relation_registry() -> dict:
    return json.loads((ROOT / "profiles" / "canonical_relations.json").read_text(encoding="utf-8"))


def test_four_public_relations_registered_approved_with_exact_endpoints(relation_registry: dict) -> None:
    families = relation_registry["relationFamilies"]
    forbidden = set(relation_registry["forbiddenBroadRelations"])
    for family, expected in EXPECTED_RELATIONS.items():
        assert family in families, f"缺少规范关系族 {family}"
        spec = families[family]
        assert spec["writeStatus"] == "approved"
        assert spec["cardinality"] == expected["cardinality"]
        assert spec.get("description")
        assert family not in forbidden
        assert not family.startswith("ER-")
        actual_pairs = {(p["sourceKind"], p["targetKind"]) for p in spec["approvedEndpointPairs"]}
        assert actual_pairs == expected["pairs"]
        for pair in actual_pairs:
            assert all(isinstance(kind, str) and kind[:1].isupper() for kind in pair)

    assert forbidden.isdisjoint(families.keys())
    for family in EXPECTED_RELATIONS:
        assert RELATION_VERB_ZH.get(family) and RELATION_VERB_ZH[family] != family


def test_new_relations_pass_canonical_edge_validation_and_reject_wrong_endpoint(
    relation_registry: dict,
) -> None:
    for family, expected in EXPECTED_RELATIONS.items():
        for source_kind, target_kind in expected["pairs"]:
            edge = {
                "relationFamily": family,
                "source": {"kind": source_kind, "id": "src-001", "revision": "rev-001"},
                "target": {"kind": target_kind, "id": "tgt-001", "revision": "rev-001"},
            }
            assert validate_canonical_relation(edge, relation_registry).passed

    wrong_edge = {
        "relationFamily": "ROLE_LOCATED_IN_SITE",
        "source": {"kind": "ManufacturingRole", "id": "role-001", "revision": "rev-001"},
        "target": {"kind": "CalendarProfile", "id": "cal-001", "revision": "rev-001"},
    }
    rep = validate_canonical_relation(wrong_edge, relation_registry)
    assert not rep.passed
    assert rep.has_code(E_REL_ENDPOINT_MISMATCH)


def test_new_relations_and_shared_anchor_supplement_documented() -> None:
    text = (ROOT / "docs" / "data-dictionary.md").read_text(encoding="utf-8")
    for family in EXPECTED_RELATIONS:
        assert family in text
    assert "L0 共享主锚点补充清单" in text
    for anchor in ("Site", "MaterialDefinition", "BOMDefinition", "CalendarProfile", "OrderDemand"):
        assert anchor in text


def test_w1_03_error_codes_centrally_exported_and_i18n_mapped() -> None:
    assert errors.E_OPERATION_STANDARD_REFS_REQUIRED == "E_OPERATION_STANDARD_REFS_REQUIRED"
    assert errors.E_ROLE_HIERARCHY_SCOPE_INCOMPLETE == "E_ROLE_HIERARCHY_SCOPE_INCOMPLETE"
    assert E_OPERATION_STANDARD_REFS_REQUIRED == errors.E_OPERATION_STANDARD_REFS_REQUIRED
    assert E_ROLE_HIERARCHY_SCOPE_INCOMPLETE == errors.E_ROLE_HIERARCHY_SCOPE_INCOMPLETE
    assert business_rules.E_OPERATION_STANDARD_REFS_REQUIRED is errors.E_OPERATION_STANDARD_REFS_REQUIRED
    assert business_rules.E_ROLE_HIERARCHY_SCOPE_INCOMPLETE is errors.E_ROLE_HIERARCHY_SCOPE_INCOMPLETE

    i18n_js = (ROOT / "control_plane" / "static" / "i18n.js").read_text(encoding="utf-8")
    for code in ("E_OPERATION_STANDARD_REFS_REQUIRED", "E_ROLE_HIERARCHY_SCOPE_INCOMPLETE"):
        match = re.search(rf"{code}\s*:\s*'([^']+)'", i18n_js)
        assert match is not None, f"i18n.js 缺少 {code} 中文映射"
        message = match.group(1)
        assert re.search(r"[\u4e00-\u9fff]", message), f"{code} 映射应为中文业务说明"
        assert "E_" not in message and ".py" not in message


def test_readonly_models_view_merges_allof_branches_without_base_fields(tmp_path: Path) -> None:
    service = ControlPlaneService(runtime_dir=tmp_path / "runtime", initial_env="test")
    try:
        models = service.get_readonly_models_view()
    finally:
        service.close()
    assert models["objectCount"] == 16
    wo = next(obj for obj in models["objects"] if obj["kind"] == "WorkOrder")
    fields = {fld["name"]: fld for fld in wo["fields"]}
    compat_fields = {
        "productSnId",
        "productSn",
        "sourceVersion",
        "receivedBy",
        "formedByAction",
        "externalConfirmation",
    }
    assert compat_fields <= set(fields)
    for name in compat_fields:
        assert fields[name]["labelZh"] and fields[name]["labelZh"] != name
        assert fields[name]["description"] and fields[name]["description"] != "规范字段"
    # 公共基础分支不重复堆砌，且兼容字段不改变既有必填集合
    assert "dataOrigin" not in fields and "revision" not in fields and "id" not in fields
    assert "workOrderCode" in wo["requiredFields"]
    assert compat_fields.isdisjoint(wo["requiredFields"])

    families = {rel["relationFamily"] for rel in models["canonicalRelations"]}
    assert set(EXPECTED_RELATIONS) <= families


def test_map_external_data_origin_matches_v08_r1_defense() -> None:
    assert map_external_data_origin("VSMTool", "system_export") == ("production", "candidate_not_approved")
    assert map_external_data_origin("vsmtool", "SYSTEM_EXPORT") == ("production", "candidate_not_approved")
    assert map_external_data_origin("VSMTool", "system_export", connector_approved=True) == (
        "production",
        "approved",
    )
    assert map_external_data_origin("VSMTool", "system_export", connector_approved=1) == (
        "production",
        "candidate_not_approved",
    )
    assert map_external_data_origin("VSMTool", "stopwatch") == ("production", "field_verified")
    assert map_external_data_origin("VSMTool", "stopwatch", connector_approved=True) == (
        "production",
        "field_verified",
    )
    assert map_external_data_origin("VSMTool", "estimate") == ("simulation", "candidate_not_approved")
    assert map_external_data_origin("VSMTool", "estimate", connector_approved=True) == (
        "simulation",
        "candidate_not_approved",
    )

    for bad_system, bad_value in (
        ("UnknownTool", "system_export"),
        ("VSMTool", "manual"),
        ("", "system_export"),
        ("VSMTool", "  "),
    ):
        with pytest.raises(ValueError):
            map_external_data_origin(bad_system, bad_value)
    with pytest.raises(ValueError):
        map_external_data_origin(None, "system_export")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        map_external_data_origin("VSMTool", 123)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "revision",
    ["latest", "current", "head", "newest", "default", "draft-latest", "LATEST", "main"],
)
def test_material_ref_rejects_dynamic_revision_aliases(revision: str) -> None:
    with pytest.raises(ValueError):
        to_shared_work_order_anchor(
            {"productCode": "SAT-THRUSTER-ASSY"},
            material_ref={"kind": "MaterialDefinition", "id": "MAT-001", "revision": revision},
        )
    assert business_rules._is_valid_material_definition_ref(
        {"kind": "MaterialDefinition", "id": "MAT-001", "revision": revision}
    ) is False


def test_material_ref_accepts_concrete_revision() -> None:
    converted = to_shared_work_order_anchor(
        {"productCode": "SAT-THRUSTER-ASSY"},
        material_ref={"kind": "MaterialDefinition", "id": "MAT-001", "revision": "rev-001"},
    )
    assert converted["materialRef"] == {"kind": "MaterialDefinition", "id": "MAT-001", "revision": "rev-001"}
    assert "productCode" not in converted