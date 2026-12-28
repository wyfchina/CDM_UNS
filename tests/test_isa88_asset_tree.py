"""W2-01 ISA-88 设备内部模块层级（PhysicalAsset 树形结构）验收测试。"""

from __future__ import annotations

import ast
import copy
import json
from pathlib import Path
from typing import Any

import pytest

from core.asset_hierarchy import (
    E_ASSET_HIERARCHY_CYCLE,
    E_ASSET_HIERARCHY_INVALID_PARENT,
    E_ASSET_HIERARCHY_LEVEL_ORDER,
    E_ASSET_HIERARCHY_MISSING_PARENT,
    ISA88_LEVEL_ORDER,
    get_asset_ancestors,
    get_asset_descendants,
    validate_asset_hierarchy,
)
from core.schema_loader import SchemaRegistryValidator

ROOT = Path(__file__).resolve().parents[1]
SCHEMAS_ROOT = ROOT / "profiles" / "schemas"
GOLDEN_POSITIVE = ROOT / "data" / "golden" / "positive" / "cdm_16_objects.json"


@pytest.fixture(scope="module")
def validator() -> SchemaRegistryValidator:
    return SchemaRegistryValidator(SCHEMAS_ROOT)


def _golden_physical_asset() -> dict[str, Any]:
    doc = json.loads(GOLDEN_POSITIVE.read_text(encoding="utf-8"))
    for item in doc["objects"]:
        if item.get("kind") == "PhysicalAsset":
            return copy.deepcopy(item)
    raise AssertionError("golden positive 中缺少 PhysicalAsset")


_GOLDEN_ASSET = _golden_physical_asset()


def _ref(
    asset_id: str,
    revision: str = "rev-001",
    *,
    kind: str = "PhysicalAsset",
) -> dict[str, str]:
    return {"kind": kind, "id": asset_id, "revision": revision}


def _asset(
    asset_id: str,
    level: str | None = None,
    parent_ref: dict[str, Any] | None = None,
) -> dict[str, Any]:
    asset = copy.deepcopy(_GOLDEN_ASSET)
    asset["id"] = asset_id
    asset["sourceRecordId"] = f"SRC-{asset_id}"
    asset["assetSerialNumber"] = f"SN-{asset_id}"
    asset.pop("isa88Level", None)
    asset.pop("parentAssetRef", None)
    if level is not None:
        asset["isa88Level"] = level
    if parent_ref is not None:
        asset["parentAssetRef"] = copy.deepcopy(parent_ref)
    return asset


def _four_level_tree() -> list[dict[str, Any]]:
    return [
        _asset("asset-cell-01", "process_cell"),
        _asset("asset-unit-01", "unit", _ref("asset-cell-01")),
        _asset("asset-equip-vacuum", "equipment_module", _ref("asset-unit-01")),
        _asset("asset-ctrl-plc", "control_module", _ref("asset-equip-vacuum")),
    ]


def test_module_isolation_and_staged_constants() -> None:
    module_path = ROOT / "core" / "asset_hierarchy.py"
    tree = ast.parse(module_path.read_text(encoding="utf-8"), filename=str(module_path))
    forbidden_top_level = {
        "profiles",
        "ledger",
        "pipeline",
        "adapters",
        "control_plane",
        "scripts",
        "tests",
        "packages",
    }
    core_imports: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".")[0] not in forbidden_top_level
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            assert module.split(".")[0] not in forbidden_top_level
            if module.startswith("core"):
                core_imports.add(module)
    assert core_imports == {"core.errors", "core.identity", "core.report"}

    assert ISA88_LEVEL_ORDER == {
        "process_cell": 0,
        "unit": 1,
        "equipment_module": 2,
        "control_module": 3,
    }
    assert E_ASSET_HIERARCHY_CYCLE == "E_ASSET_HIERARCHY_CYCLE"
    assert E_ASSET_HIERARCHY_INVALID_PARENT == "E_ASSET_HIERARCHY_INVALID_PARENT"
    assert E_ASSET_HIERARCHY_LEVEL_ORDER == "E_ASSET_HIERARCHY_LEVEL_ORDER"
    assert E_ASSET_HIERARCHY_MISSING_PARENT == "E_ASSET_HIERARCHY_MISSING_PARENT"


def test_physical_asset_schema_required_seal_and_optional_hierarchy_fields() -> None:
    schema_path = ROOT / "profiles" / "schemas" / "objects" / "PhysicalAsset.schema.json"
    doc = json.loads(schema_path.read_text(encoding="utf-8"))
    assert doc["unevaluatedProperties"] is False
    assert "additionalProperties" not in json.dumps(doc, ensure_ascii=False)
    branch = doc["allOf"][1]
    assert branch["required"] == ["assetSerialNumber", "assetClass", "calibrationStatus"]
    props = branch["properties"]
    assert props["isa88Level"]["type"] == "string"
    assert props["isa88Level"]["enum"] == [
        "process_cell",
        "unit",
        "equipment_module",
        "control_module",
    ]
    assert props["isa88Level"]["description"]
    assert props["parentAssetRef"]["$ref"] == "common/metadata.schema.json#/$defs/IdentityRef"
    assert props["parentAssetRef"]["description"]
    assert "isa88Level" not in branch["required"]
    assert "parentAssetRef" not in branch["required"]


def test_four_level_tree_legacy_flat_asset_and_golden_positive_pass_schema(
    validator: SchemaRegistryValidator,
) -> None:
    for asset in _four_level_tree():
        rep = validator.validate("objects/PhysicalAsset.schema.json", asset)
        assert rep.passed, f"{asset['id']} Schema 校验失败：{[i.to_dict() for i in rep.issues]}"

    flat = copy.deepcopy(_GOLDEN_ASSET)
    assert "isa88Level" not in flat and "parentAssetRef" not in flat
    assert validator.validate("objects/PhysicalAsset.schema.json", flat).passed

    flat_without_optional = _asset("asset-flat-01")
    assert validator.validate("objects/PhysicalAsset.schema.json", flat_without_optional).passed


def test_physical_asset_schema_rejects_invalid_hierarchy_fields(
    validator: SchemaRegistryValidator,
) -> None:
    bad_level = _asset("asset-bad-level", "line")
    rep = validator.validate("objects/PhysicalAsset.schema.json", bad_level)
    assert not rep.passed

    bad_extra = _asset("asset-bad-extra")
    bad_extra["vcCatalogAsset"] = {"catalogId": "VC-ASSET-001"}
    assert not validator.validate("objects/PhysicalAsset.schema.json", bad_extra).passed

    bad_parent_alias = _asset("asset-child", "unit", _ref("asset-cell-01", "latest"))
    assert not validator.validate("objects/PhysicalAsset.schema.json", bad_parent_alias).passed


def test_positive_hierarchy_validation_four_levels_flat_and_partial_levels() -> None:
    tree = _four_level_tree()
    report = validate_asset_hierarchy(tree)
    assert report.passed
    assert report.issues == []

    flat = [_asset("asset-flat-a"), _asset("asset-flat-b")]
    assert validate_asset_hierarchy(flat).passed

    # 旧数据或上游未填层级标签时只校验引用关系，不强制声明 isa88Level。
    partial = [
        _asset("asset-parent-no-level"),
        _asset("asset-child-with-level", "control_module", _ref("asset-parent-no-level")),
        _asset("asset-child-no-level", parent_ref=_ref("asset-parent-no-level")),
    ]
    assert validate_asset_hierarchy(partial).passed


def test_ancestors_and_descendants_queries_are_deterministic() -> None:
    tree = _four_level_tree()
    control_ref = _ref("asset-ctrl-plc")
    assert [item["id"] for item in get_asset_ancestors(tree, control_ref)] == [
        "asset-equip-vacuum",
        "asset-unit-01",
        "asset-cell-01",
    ]
    assert get_asset_ancestors(tree, _ref("asset-cell-01")) == []
    assert [item["id"] for item in get_asset_descendants(tree, _ref("asset-cell-01"))] == [
        "asset-unit-01",
        "asset-equip-vacuum",
        "asset-ctrl-plc",
    ]
    assert get_asset_descendants(tree, control_ref) == []

    branching = [
        _asset("asset-root", "process_cell"),
        _asset("asset-unit-a", "unit", _ref("asset-root")),
        _asset("asset-unit-b", "unit", _ref("asset-root")),
        _asset("asset-module-a1", "equipment_module", _ref("asset-unit-a")),
    ]
    assert validate_asset_hierarchy(branching).passed
    descendants = get_asset_descendants(branching, _ref("asset-root"))
    assert [item["id"] for item in descendants] == [
        "asset-unit-a",
        "asset-unit-b",
        "asset-module-a1",
    ]
    assert [item["id"] for item in get_asset_descendants(branching, _ref("asset-root"))] == [
        item["id"] for item in descendants
    ]


def test_self_loop_is_rejected_same_identity_and_same_id() -> None:
    same_identity = [_asset("asset-self", "unit", _ref("asset-self"))]
    report = validate_asset_hierarchy(same_identity)
    assert not report.passed
    assert report.has_code(E_ASSET_HIERARCHY_CYCLE)

    same_id_other_revision = [_asset("asset-self", "unit", _ref("asset-self", "rev-002"))]
    report = validate_asset_hierarchy(same_id_other_revision)
    assert not report.passed
    assert report.has_code(E_ASSET_HIERARCHY_CYCLE)


def test_multi_hop_cycle_is_rejected_and_queries_raise_value_error() -> None:
    cycle = [
        _asset("asset-a", parent_ref=_ref("asset-b")),
        _asset("asset-b", parent_ref=_ref("asset-c")),
        _asset("asset-c", parent_ref=_ref("asset-a")),
    ]
    report = validate_asset_hierarchy(cycle)
    assert not report.passed
    assert report.has_code(E_ASSET_HIERARCHY_CYCLE)
    assert len([issue for issue in report.issues if issue.code == E_ASSET_HIERARCHY_CYCLE]) == 1

    with pytest.raises(ValueError):
        get_asset_ancestors(cycle, _ref("asset-a"))
    with pytest.raises(ValueError):
        get_asset_descendants(cycle, _ref("asset-a"))

    self_loop = [_asset("asset-self", "unit", _ref("asset-self"))]
    with pytest.raises(ValueError):
        get_asset_ancestors(self_loop, _ref("asset-self"))
    with pytest.raises(ValueError):
        get_asset_descendants(self_loop, _ref("asset-self"))


def test_level_inversion_and_same_level_attachment_are_rejected() -> None:
    inversion = [
        _asset("asset-control-parent", "control_module"),
        _asset("asset-unit-child", "unit", _ref("asset-control-parent")),
    ]
    report = validate_asset_hierarchy(inversion)
    assert not report.passed
    assert report.has_code(E_ASSET_HIERARCHY_LEVEL_ORDER)

    same_level = [
        _asset("asset-unit-parent", "unit"),
        _asset("asset-unit-child", "unit", _ref("asset-unit-parent")),
    ]
    report = validate_asset_hierarchy(same_level)
    assert not report.passed
    assert report.has_code(E_ASSET_HIERARCHY_LEVEL_ORDER)

    invalid_level = [_asset("asset-bad-level", "line")]
    report = validate_asset_hierarchy(invalid_level)
    assert not report.passed
    assert report.has_code(E_ASSET_HIERARCHY_LEVEL_ORDER)


def test_invalid_parent_kind_and_dynamic_revision_alias_are_rejected() -> None:
    wrong_kind = [
        _asset("asset-cell-parent", "process_cell"),
        _asset("asset-child", "unit", _ref("asset-cell-parent", kind="Site")),
    ]
    report = validate_asset_hierarchy(wrong_kind)
    assert not report.passed
    assert report.has_code(E_ASSET_HIERARCHY_INVALID_PARENT)
    assert any("PhysicalAsset" in issue.message for issue in report.issues)

    dynamic_alias = [
        _asset("asset-cell-parent", "process_cell"),
        _asset("asset-child", "unit", _ref("asset-cell-parent", "latest")),
    ]
    report = validate_asset_hierarchy(dynamic_alias)
    assert not report.passed
    assert report.has_code(E_ASSET_HIERARCHY_INVALID_PARENT)
    assert any("动态修订别名" in issue.message for issue in report.issues)

    malformed = [_asset("asset-child", "unit")]
    malformed[0]["parentAssetRef"] = "not-an-identity-ref"
    report = validate_asset_hierarchy(malformed)
    assert not report.passed
    assert report.has_code(E_ASSET_HIERARCHY_INVALID_PARENT)


def test_missing_parent_obeys_require_parent_present_switch() -> None:
    dangling = [_asset("asset-child", "unit", _ref("asset-missing-parent"))]

    strict = validate_asset_hierarchy(dangling)
    assert not strict.passed
    assert strict.has_code(E_ASSET_HIERARCHY_MISSING_PARENT)
    assert len(strict.issues) == 1

    relaxed = validate_asset_hierarchy(dangling, require_parent_present=False)
    assert relaxed.passed
    assert relaxed.issues == []
