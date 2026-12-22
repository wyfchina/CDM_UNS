"""Phase 2 场景定义层回归测试。"""

from pathlib import Path

from control_plane.service import ControlPlaneService
from core.scenario import load_scenario, scenario_path
from core.schema_loader import SchemaRegistryValidator
from ledger.store import UnifiedLedgerStore
from adapters.simulator import build_tightening_sample
from pipeline.runner import DeterministicPipelineRunner
from core.instance_service import InstanceRelationService
import json


ROOT_DIR = Path(__file__).resolve().parents[1]


def test_pilot_scenario_is_valid_for_test_and_demo_sites() -> None:
    scenario_path_value = scenario_path(ROOT_DIR, "pilot-tightening-helium")
    scenario, report = load_scenario(scenario_path_value)
    assert report.passed
    assert scenario["context"]["defaultRoleId"] == "role-tightening-03"
    assert {item["kind"] for item in scenario["objectRequirements"]} >= {
        "WorkOrder",
        "ProductSN",
        "ProcessParameterRecord",
        "QualityGateRelease",
    }


def test_control_plane_loads_scenario_and_exposes_summary(tmp_path: Path) -> None:
    service = ControlPlaneService(runtime_dir=tmp_path, initial_env="test")
    try:
        current = service.get_scenario()
        assert current["scenarioId"] == "pilot-tightening-helium"
        assert current["runtime"]["defaultRoleId"] == "role-tightening-03"
        items = service.list_scenarios()
        assert any(item["active"] and item["valid"] for item in items)
    finally:
        service.close()


def test_strict_scenario_rejects_parameter_without_work_order(tmp_path: Path) -> None:
    site_config = json.loads((ROOT_DIR / "data/sites/test/config.json").read_text(encoding="utf-8"))
    scenario, report = load_scenario(scenario_path(ROOT_DIR, "pilot-tightening-helium"), site_config=site_config)
    assert report.passed
    scenario["policies"]["allowToleranceFallback"] = False
    scenario["policies"]["productionRejectsMissingContext"] = True

    ledger = UnifiedLedgerStore(tmp_path / "strict_scenario.db")
    try:
        runner = DeterministicPipelineRunner(
            site_config=site_config,
            ledger=ledger,
            schema_validator=SchemaRegistryValidator(ROOT_DIR / "profiles/schemas"),
            relation_registry=json.loads((ROOT_DIR / "profiles/canonical_relations.json").read_text(encoding="utf-8")),
            scenario=scenario,
        )
        result = runner.process_telemetry_sample(
            build_tightening_sample(point_id="pt-torque-nm", value=32.0, sequence_number=1, record_id="strict-01"),
            force_emit=True,
        )
        assert not result.accepted
        assert result.report.has_code("E_CONFIG_INVALID")
    finally:
        ledger.close()


def test_instance_relation_service_records_relation_provenance(tmp_path: Path) -> None:
    site_config = json.loads((ROOT_DIR / "data/sites/test/config.json").read_text(encoding="utf-8"))
    scenario, report = load_scenario(scenario_path(ROOT_DIR, "pilot-tightening-helium"), site_config=site_config)
    assert report.passed
    ledger = UnifiedLedgerStore(tmp_path / "relation_provenance.db")
    try:
        service = InstanceRelationService(
            ledger=ledger,
            relation_registry=json.loads((ROOT_DIR / "profiles/canonical_relations.json").read_text(encoding="utf-8")),
            scenario=scenario,
        )
        now = "2026-12-19T00:00:00Z"
        obj = {
            "kind": "ProcessParameterRecord",
            "id": "rec-provenance-01",
            "revision": "rev-001",
            "dataOrigin": "synthetic_demo",
            "authorityStatus": "candidate_not_approved",
            "temporalGroup": "historical_current_state",
            "sourceSystem": "TEST",
            "sourceRecordId": "rec-provenance-01",
            "occurredAt": now,
            "receivedAt": now,
            "recordedAt": now,
            "workOrderRef": {"kind": "WorkOrder", "id": "wo-1", "revision": "rev-001"},
            "productSnRef": {"kind": "ProductSN", "id": "sn-1", "revision": "rev-001"},
            "executionRef": {"kind": "OperationExecution", "id": "exec-1", "revision": "rev-001"},
            "standardRef": {"kind": "ProcessStandard", "id": "std-1", "revision": "rev-001"},
            "roleRef": {"kind": "ManufacturingRole", "id": "role-tightening-03", "revision": "rev-001"},
            "physicalAssetRef": {"kind": "PhysicalAsset", "id": "asset-1", "revision": "rev-001"},
            "pointId": "pt-torque-nm",
            "workPointCode": "WP-FLANGE-BOLT-01",
            "measuredValue": 32.0,
            "engineeringUnit": "N·m",
            "resultCode": "PASS",
            "timeQualityStatus": "OK",
            "clockSkewMs": 0,
        }
        edge = service.relation(
            relation_family="PARAMETER_CHECKED_BY_STANDARD",
            source={"kind": "ProcessParameterRecord", "id": "rec-provenance-01", "revision": "rev-001"},
            target={"kind": "ProcessStandard", "id": "std-1", "revision": "rev-001"},
            action="RECORD_PROCESS_PARAMETER",
            actor="tester",
            source_system="TEST",
            source_record_id="rec-provenance-01",
            occurred_at=now,
            evidence_refs=[{"kind": "DataPointDefinition", "id": "pt-torque-nm", "revision": "rev-001"}],
        )
        result = service.record_instance(obj=obj, actor="tester", action="RECORD_PROCESS_PARAMETER", relations=[edge])
        assert result.passed
        provenance = ledger.list_relation_provenance()
        assert provenance[0]["action"] == "RECORD_PROCESS_PARAMETER"
        assert provenance[0]["actor"] == "tester"
        assert provenance[0]["evidenceRefs"][0]["id"] == "pt-torque-nm"
    finally:
        ledger.close()
