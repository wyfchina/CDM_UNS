"""v0.6 Stage 2 多源字段拼装引擎验收（A01–A10、A13–A18、A20、A22、A23）。"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from control_plane.assembly import (
    AssemblyPromoteError,
    canonical_json,
    canonical_sha256,
    object_content_sha256,
    provenance_sha256,
)
from control_plane.service import ControlPlaneService
from core.report import ValidationReport

WO_ID = "wo-ms-stage2-001"
ERP_CONN = "ms-erp"
PLM_CONN = "ms-plm"

ERRORS = {
    "STALE": "E_ASSEMBLY_STALE_SOURCE_VERSION",
    "CONFLICT": "E_ASSEMBLY_VERSION_CONTENT_CONFLICT",
    "ORIGIN": "E_ASSEMBLY_ORIGIN_MIX_FORBIDDEN",
    "TERMINAL": "E_ASSEMBLY_TERMINAL_STATE_BLOCKED",
    "BASELINE": "E_ASSEMBLY_BASELINE_CONFLICT",
    "READONLY": "E_ASSEMBLY_COMPUTED_FIELD_READONLY",
    "GROUP_INCOMPLETE": "E_ASSEMBLY_GROUP_INCOMPLETE",
    "AUTHORITY": "E_AUTHORITY_VIOLATION",
}


def _specs(lower: float = 30.0, upper: float = 35.0) -> list[dict[str, Any]]:
    return [
        {
            "pointId": "pt-torque-nm",
            "workPointCode": "WP-FLANGE-BOLT-01",
            "standardRef": {"kind": "ProcessStandard", "id": "std-torque", "revision": "rev-001"},
            "targetValue": 32.5,
            "lowerLimit": lower,
            "upperLimit": upper,
            "engineeringUnit": "N·m",
        },
        {
            "pointId": "pt-helium-leak-rate",
            "workPointCode": "WP-SEAL-PORT-01",
            "standardRef": {"kind": "ProcessStandard", "id": "std-helium", "revision": "rev-001"},
            "targetValue": 1.0e-9,
            "lowerLimit": 0.0,
            "upperLimit": 5.0e-9,
            "engineeringUnit": "Pa·m3/s",
        },
    ]


def _register(integration: Any, connector_id: str, system_kind: str) -> None:
    integration.register_connector(
        connector_id,
        system_kind=system_kind,
        connector_type="mock",
        handler=lambda operation, payload: {"ok": True},
        mapping_version="v1",
    )


def _save_mappings(integration: Any, connector_id: str, defs: list[tuple[str, str, dict[str, Any]]]) -> None:
    for source_path, target_field, transform in defs:
        saved = integration.save_mapping(
            connector_id=connector_id,
            mapping_version="v1",
            source_path=source_path,
            target_kind="WorkOrder",
            target_field=target_field,
            transform=transform,
        )
        integration.confirm_mapping(saved["mappingId"], actor="steward-1")


def _setup(tmp_path: Path) -> tuple[ControlPlaneService, Any]:
    service = ControlPlaneService(runtime_dir=tmp_path / "runtime", initial_env="test")
    integration = service.integrations
    _register(integration, ERP_CONN, "ERP")
    _register(integration, PLM_CONN, "PLM")
    _save_mappings(
        integration,
        ERP_CONN,
        [
            ("workOrderId", "workOrderId", {"trim": True}),
            ("workOrderCode", "workOrderCode", {"trim": True}),
            ("productCode", "productCode", {"trim": True}),
            ("targetQuantity", "targetQuantity", {"number": True}),
            ("assignedRoleId", "assignedRoleId", {"trim": True}),
        ],
    )
    _save_mappings(
        integration,
        PLM_CONN,
        [
            ("adoptedBopRouteRef", "adoptedBopRouteRef", {}),
            ("adoptedOperationRef", "adoptedOperationRef", {}),
            ("adoptedProcessStandards", "adoptedProcessStandards", {}),
            ("frozenToleranceSpecs", "frozenToleranceSpecs", {}),
        ],
    )
    return service, integration


def _erp_payload(
    *,
    wo_id: str = WO_ID,
    code: str = "WO-MS-001",
    product: str = "THR-01",
    quantity: Any = 10,
    role: str = "role-tightening-03",
    version: str = "1",
    origin: str = "simulation",
    authority: str = "candidate_not_approved",
    omit: set[str] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "kind": "WorkOrder",
        "workOrderId": wo_id,
        "workOrderCode": code,
        "productCode": product,
        "targetQuantity": quantity,
        "assignedRoleId": role,
        "dataOrigin": origin,
        "authorityStatus": authority,
        "sourceVersion": str(version),
    }
    for key in omit or set():
        payload.pop(key, None)
    return payload


def _plm_payload(
    *,
    wo_id: str = WO_ID,
    specs: list[dict[str, Any]] | None = None,
    version: str = "1",
    origin: str = "simulation",
    authority: str = "candidate_not_approved",
) -> dict[str, Any]:
    return {
        "kind": "WorkOrder",
        "workOrderId": wo_id,
        "adoptedBopRouteRef": {"kind": "BOPRoute", "id": "bop-ms-001", "revision": "rev-001"},
        "adoptedOperationRef": {"kind": "OperationDefinition", "id": "op-ms-010", "revision": "rev-001"},
        "adoptedProcessStandards": [
            {"kind": "ProcessStandard", "id": "std-torque", "revision": "rev-001"},
            {"kind": "ProcessStandard", "id": "std-helium", "revision": "rev-001"},
        ],
        "frozenToleranceSpecs": _specs() if specs is None else specs,
        "dataOrigin": origin,
        "authorityStatus": authority,
        "sourceVersion": str(version),
    }


def _candidate(
    integration: Any,
    connector_id: str,
    payload: dict[str, Any],
    *,
    source_record_id: str | None = None,
    source_version: str | None = None,
) -> dict[str, Any]:
    version = str(source_version or payload.get("sourceVersion") or "1")
    record_id = source_record_id or f"{connector_id}:{payload.get('workOrderId')}:{version}:{len(canonical_json(payload))}"
    dataset = integration.ingest_dataset(
        connector_id=connector_id,
        source_record_id=record_id,
        payload=payload,
        source_version=version,
    )
    execution = integration.execute_mapping(
        connector_id, mapping_version="v1", actor="steward-1", dataset_ids=[dataset["datasetId"]]
    )
    candidates = [c for c in execution["candidates"] if c["targetKind"] == "WorkOrder"]
    assert candidates, f"未生成 WorkOrder 候选: quarantined={execution.get('quarantined')}"
    return candidates[0]


def _candidate_with_extra_field(
    integration: Any, connector_id: str, payload: dict[str, Any], extra: dict[str, Any]
) -> dict[str, Any]:
    candidate = _candidate(integration, connector_id, payload)
    row = integration.ledger.conn.execute(
        "SELECT candidate_json FROM integration_candidates WHERE candidate_id = ?", (candidate["candidateId"],)
    ).fetchone()
    obj = json.loads(row["candidate_json"])
    obj.update(extra)
    with integration.ledger.conn:
        integration.ledger.conn.execute(
            "UPDATE integration_candidates SET candidate_json = ? WHERE candidate_id = ?",
            (json.dumps(obj, ensure_ascii=False, sort_keys=True), candidate["candidateId"]),
        )
    return candidate


def _staged_erp(service: ControlPlaneService, integration: Any, **kwargs: Any) -> dict[str, Any]:
    candidate = _candidate(integration, ERP_CONN, _erp_payload(**kwargs))
    return integration.promote_candidate(candidate["candidateId"], actor="steward-1")


def _assemble(
    service: ControlPlaneService,
    integration: Any,
    *,
    wo_id: str = WO_ID,
    erp_kwargs: dict[str, Any] | None = None,
    plm_kwargs: dict[str, Any] | None = None,
) -> dict[str, Any]:
    erp_payload = _erp_payload(wo_id=wo_id, **(erp_kwargs or {}))
    plm_payload = _plm_payload(wo_id=wo_id, **(plm_kwargs or {}))
    first = integration.promote_candidate(
        _candidate(integration, ERP_CONN, erp_payload)["candidateId"], actor="steward-1"
    )
    assert first["outcome"] == "STAGED_INCOMPLETE"
    second = integration.promote_candidate(
        _candidate(integration, PLM_CONN, plm_payload)["candidateId"], actor="steward-1"
    )
    return second


def _official(integration: Any, wo_id: str, revision: str) -> dict[str, Any]:
    row = integration.ledger.conn.execute(
        "SELECT payload_json FROM cdm_objects WHERE kind = 'WorkOrder' AND id = ? AND revision = ?",
        (wo_id, revision),
    ).fetchone()
    assert row is not None
    return json.loads(row["payload_json"])


def _quarantines(integration: Any) -> list[dict[str, Any]]:
    rows = integration.ledger.conn.execute(
        "SELECT * FROM integration_quarantine ORDER BY created_at DESC, rowid DESC"
    ).fetchall()
    return [dict(r) for r in rows]


# ----------------------------------------------------------------------
# A01 / A02 / A03 / A18
# ----------------------------------------------------------------------
def test_a01_erp_only_stages_incomplete_without_official_object(tmp_path: Path) -> None:
    service, integration = _setup(tmp_path)
    result = _staged_erp(service, integration)

    assert result["outcome"] == "STAGED_INCOMPLETE"
    assert result["status"] == "STAGED_IN_ASSEMBLY"
    assert result["assembly"]["status"] == "INCOMPLETE"
    assert result["assembly"]["presentGroups"] == ["erp_plan"]
    assert result["assembly"]["missingRequiredGroups"] == ["plm_process"]
    assert integration.ledger.conn.execute(
        "SELECT COUNT(*) FROM cdm_objects WHERE kind = 'WorkOrder' AND id = ?", (WO_ID,)
    ).fetchone()[0] == 0
    assert integration.get_candidate(result["candidateId"])["status"] == "STAGED_IN_ASSEMBLY"


def test_a02_plm_completes_assembly_and_initial_controlled_default(tmp_path: Path) -> None:
    service, integration = _setup(tmp_path)
    first = _staged_erp(service, integration)
    plm_candidate = _candidate(integration, PLM_CONN, _plm_payload())
    result = integration.promote_candidate(plm_candidate["candidateId"], actor="steward-1")

    assert result["outcome"] == "PROMOTED"
    assert result["status"] == "PROMOTED"
    obj = result["object"]
    assert obj["revision"] == "rev-001"
    assert obj["orderStatus"] == "RELEASED"
    assert obj["targetQuantity"] == 10
    assert len(obj["frozenToleranceSpecs"]) == 2
    assert obj["kind"] == "WorkOrder" and obj["id"] == WO_ID
    assert result["assembly"]["status"] == "PROMOTED"
    assert result["assembly"]["lastPromotedRevision"] == "rev-001"

    prov = integration.get_revision_provenance("WorkOrder", WO_ID, "rev-001")
    assert prov["fieldProvenance"]["orderStatus"]["sourceSystem"] == "CDM_UNS"
    assert prov["fieldProvenance"]["orderStatus"]["originMode"] == "INITIAL_CONTROLLED_DEFAULT"
    assert prov["fieldProvenance"]["targetQuantity"]["sourceSystem"] == "ERP"
    assert prov["fieldProvenance"]["frozenToleranceSpecs"]["sourceSystem"] == "PLM"
    assert prov["computedFields"]["toleranceSpecCount"] == 2
    assert set(result["object"]).isdisjoint({"toleranceSpecCount", "governedPointIds", "frozenToleranceSha256"})

    # 同一已提升候选重放返回幂等
    replay = integration.promote_candidate(first["candidateId"], actor="steward-1")
    assert replay["outcome"] == "IDEMPOTENT_REPLAY"
    assert replay["status"] == "PROMOTED"
    assert replay["alreadyPromoted"] is True
    promoted_replay = integration.promote_candidate(plm_candidate["candidateId"], actor="steward-1")
    assert promoted_replay["outcome"] == "IDEMPOTENT_REPLAY"
    assert promoted_replay["object"]["revision"] == "rev-001"


def test_a03_reverse_arrival_order_is_equivalent(tmp_path: Path) -> None:
    service, integration = _setup(tmp_path)
    plm_candidate = _candidate(integration, PLM_CONN, _plm_payload(version="1"))
    staged = integration.promote_candidate(plm_candidate["candidateId"], actor="steward-1")
    assert staged["outcome"] == "STAGED_INCOMPLETE"
    assert staged["assembly"]["presentGroups"] == ["plm_process"]
    assert staged["assembly"]["missingRequiredGroups"] == ["erp_plan"]
    erp_candidate = _candidate(integration, ERP_CONN, _erp_payload(version="1"))
    result = integration.promote_candidate(erp_candidate["candidateId"], actor="steward-1")
    assert result["outcome"] == "PROMOTED"
    assert result["object"]["revision"] == "rev-001"
    assert result["object"]["orderStatus"] == "RELEASED"
    assert result["object"]["adoptedProcessStandards"]
    prov = integration.get_revision_provenance("WorkOrder", WO_ID, "rev-001")
    assert prov["fieldProvenance"]["frozenToleranceSpecs"]["sourceSystem"] == "PLM"


def test_a18_synthesized_object_metadata_rules(tmp_path: Path) -> None:
    service, integration = _setup(tmp_path)
    result = _assemble(
        service,
        integration,
        erp_kwargs={"origin": "production", "authority": "field_verified", "version": "3"},
        plm_kwargs={"origin": "production", "authority": "approved", "version": "5"},
    )
    obj = result["object"]
    assert obj["standardMapping"] == {
        "sourceStandard": "ISA-95",
        "standardEntity": "JobOrder",
        "mappingType": "profile_subset",
    }
    assert obj["sourceSystem"] == "CDM_UNS"
    assert obj["sourceRecordId"] == f"assembly:WorkOrder:{WO_ID}:rev-001"
    assert obj["mappingRef"] == "assembly:candidate-example-v1:WorkOrder"
    assert obj["authorityStatus"] == "field_verified"
    assert obj["dataOrigin"] == "production"
    assert obj["sourceVersion"] == "3"
    assert obj["occurredAt"] and obj["receivedAt"] and obj["recordedAt"]
    assert obj["revision"] == "rev-001"
    # 非生产来源强制保守权威等级
    service2, integration2 = _setup(tmp_path / "sim")
    sim_result = _assemble(
        service2,
        integration2,
        erp_kwargs={"origin": "simulation", "authority": "approved"},
        plm_kwargs={"origin": "simulation", "authority": "approved"},
    )
    assert sim_result["object"]["authorityStatus"] == "candidate_not_approved"


# ----------------------------------------------------------------------
# A04 / A05 / A06 / A07 / A08 / A10 / A13 / A16
# ----------------------------------------------------------------------
def test_a04_authority_and_group_boundary_rejections(tmp_path: Path) -> None:
    service, integration = _setup(tmp_path)
    erp_with_plm = _candidate_with_extra_field(
        integration,
        ERP_CONN,
        _erp_payload(version="1"),
        {"frozenToleranceSpecs": _specs()},
    )
    with pytest.raises(AssemblyPromoteError) as excinfo:
        integration.promote_candidate(erp_with_plm["candidateId"], actor="steward-1")
    assert excinfo.value.error_code == ERRORS["AUTHORITY"]
    assert integration.get_candidate(erp_with_plm["candidateId"])["status"] == "QUARANTINED"

    service2, integration2 = _setup(tmp_path / "mes")
    erp_with_status = _candidate_with_extra_field(
        integration2,
        ERP_CONN,
        _erp_payload(version="1"),
        {"orderStatus": "COMPLETED"},
    )
    with pytest.raises(AssemblyPromoteError) as exc2:
        integration2.promote_candidate(erp_with_status["candidateId"], actor="steward-1")
    assert exc2.value.error_code == ERRORS["AUTHORITY"]
    assert integration2.get_candidate(erp_with_status["candidateId"])["status"] == "QUARANTINED"
    assert len(_quarantines(integration2)) >= 1


def test_a05_stale_or_invalid_source_version_rejected(tmp_path: Path) -> None:
    service, integration = _setup(tmp_path)
    result = _assemble(
        service,
        integration,
        plm_kwargs={"version": "2"},
    )
    assert result["outcome"] == "PROMOTED"
    before = result["object"]

    stale = _candidate(
        integration,
        PLM_CONN,
        _plm_payload(version="1"),
        source_record_id="plm-stale-record",
    )
    with pytest.raises(AssemblyPromoteError) as excinfo:
        integration.promote_candidate(stale["candidateId"], actor="steward-1")
    assert excinfo.value.error_code == ERRORS["STALE"]
    assert integration.get_candidate(stale["candidateId"])["status"] == "QUARANTINED"
    assert integration.get_revision_provenance("WorkOrder", WO_ID, before["revision"])["revision"] == "rev-001"
    assert integration.get_assembly("WorkOrder", WO_ID)["assembly"]["status"] == "PROMOTED"

    invalid = _candidate(
        integration,
        PLM_CONN,
        {**_plm_payload(version="abc"), "sourceVersion": "abc"},
        source_version="abc",
        source_record_id="plm-invalid-format",
    )
    with pytest.raises(AssemblyPromoteError) as exc_bad:
        integration.promote_candidate(invalid["candidateId"], actor="steward-1")
    assert exc_bad.value.error_code == ERRORS["STALE"]


def test_a06_same_version_identical_content_is_idempotent(tmp_path: Path) -> None:
    service, integration = _setup(tmp_path)
    first = _staged_erp(service, integration)
    replay_candidate = _candidate(
        integration, ERP_CONN, _erp_payload(version="1"), source_record_id="erp-replay-same"
    )
    replay = integration.promote_candidate(replay_candidate["candidateId"], actor="steward-1")
    assert replay["outcome"] == "IDEMPOTENT_REPLAY"
    assert replay["status"] == "STAGED_IN_ASSEMBLY"
    assert integration.ledger.conn.execute(
        "SELECT COUNT(*) FROM object_field_contributions WHERE target_id = ? AND group_id = 'erp_plan' AND status = 'ACTIVE'",
        (WO_ID,),
    ).fetchone()[0] == 1
    # 补齐 PLM 后仍只有 rev-001，未因 ERP 重放额外升版
    plm_candidate = _candidate(integration, PLM_CONN, _plm_payload(version="1"))
    promoted = integration.promote_candidate(plm_candidate["candidateId"], actor="steward-1")
    assert promoted["object"]["revision"] == "rev-001"
    assert first["outcome"] == "STAGED_INCOMPLETE"


def test_a07_same_version_different_content_quarantines_and_locks_conflict(tmp_path: Path) -> None:
    service, integration = _setup(tmp_path)
    _staged_erp(service, integration)
    conflicting = _candidate(
        integration,
        ERP_CONN,
        _erp_payload(version="1", quantity=999),
        source_record_id="erp-same-version-different-content",
    )
    with pytest.raises(AssemblyPromoteError) as excinfo:
        integration.promote_candidate(conflicting["candidateId"], actor="steward-1")
    assert excinfo.value.error_code == ERRORS["CONFLICT"]
    assert integration.get_candidate(conflicting["candidateId"])["status"] == "QUARANTINED"
    assembly = integration.get_assembly("WorkOrder", WO_ID)
    assert assembly["assembly"]["status"] == "CONFLICTED"
    assert assembly["assembly"]["conflictReason"] == ERRORS["CONFLICT"]
    assert assembly["assembly"]["conflictQuarantineId"]
    conflict_rows = [
        c for c in assembly["contributions"] if c["groupId"] == "erp_plan" and c["status"] == "CONFLICTED"
    ]
    assert len(conflict_rows) == 1
    assert conflict_rows[0]["fields"]["targetQuantity"] == 999
    assert any(q["error_code"] == ERRORS["CONFLICT"] for q in _quarantines(integration))


def test_a08_origin_mix_is_blocked_and_conflicted(tmp_path: Path) -> None:
    service, integration = _setup(tmp_path)
    erp_candidate = _candidate(
        integration,
        ERP_CONN,
        _erp_payload(origin="production", authority="field_verified", version="1"),
    )
    assert integration.promote_candidate(erp_candidate["candidateId"], actor="steward-1")["outcome"] == "STAGED_INCOMPLETE"
    plm_candidate = _candidate(
        integration,
        PLM_CONN,
        _plm_payload(origin="simulation", version="1"),
    )
    with pytest.raises(AssemblyPromoteError) as excinfo:
        integration.promote_candidate(plm_candidate["candidateId"], actor="steward-1")
    assert excinfo.value.error_code == ERRORS["ORIGIN"]
    assembly = integration.get_assembly("WorkOrder", WO_ID)
    assert assembly["assembly"]["status"] == "CONFLICTED"
    assert assembly["assembly"]["conflictReason"] == ERRORS["ORIGIN"]
    assert integration.get_candidate(plm_candidate["candidateId"])["status"] == "QUARANTINED"
    assert integration.ledger.conn.execute(
        "SELECT COUNT(*) FROM cdm_objects WHERE kind = 'WorkOrder' AND id = ?", (WO_ID,)
    ).fetchone()[0] == 0


def test_a10_terminal_state_blocks_any_new_revision(tmp_path: Path) -> None:
    service, integration = _setup(tmp_path)
    result = _assemble(service, integration)
    rev = result["object"]["revision"]
    payload = _official(integration, WO_ID, rev)
    payload["orderStatus"] = "COMPLETED"
    with integration.ledger.conn:
        integration.ledger.conn.execute(
            "UPDATE cdm_objects SET payload_json = ? WHERE kind = 'WorkOrder' AND id = ? AND revision = ?",
            (json.dumps(payload, ensure_ascii=False, sort_keys=True), WO_ID, rev),
        )
    new_erp = _candidate(integration, ERP_CONN, _erp_payload(version="2", quantity=11), source_record_id="erp-terminal-2")
    with pytest.raises(AssemblyPromoteError) as excinfo:
        integration.promote_candidate(new_erp["candidateId"], actor="steward-1")
    assert excinfo.value.error_code == ERRORS["TERMINAL"]
    assert integration.get_candidate(new_erp["candidateId"])["status"] == "QUARANTINED"
    assert integration.ledger.conn.execute(
        "SELECT COUNT(*) FROM cdm_objects WHERE kind = 'WorkOrder' AND id = ?", (WO_ID,)
    ).fetchone()[0] == 1
    assert any(q["error_code"] == ERRORS["TERMINAL"] for q in _quarantines(integration))


def test_a13_computed_field_readonly_at_mapping_and_promote(tmp_path: Path) -> None:
    service, integration = _setup(tmp_path)
    validation = integration.validate_mapping_definition(
        connector_id=ERP_CONN,
        mapping_version="v1",
        source_path="toleranceSpecCount",
        target_kind="WorkOrder",
        target_field="toleranceSpecCount",
        transform={},
    )
    assert ERRORS["READONLY"] in json.dumps(validation, ensure_ascii=False)

    candidate = _candidate_with_extra_field(
        integration,
        ERP_CONN,
        _erp_payload(version="1"),
        {"toleranceSpecCount": 99},
    )
    with pytest.raises(AssemblyPromoteError) as excinfo:
        integration.promote_candidate(candidate["candidateId"], actor="steward-1")
    assert excinfo.value.error_code == ERRORS["READONLY"]
    assert integration.get_candidate(candidate["candidateId"])["status"] == "QUARANTINED"


def test_a16_incomplete_group_is_rejected_and_not_marked_ready(tmp_path: Path) -> None:
    service, integration = _setup(tmp_path)
    payload = _erp_payload(version="1", omit={"productCode"})
    candidate = _candidate(integration, ERP_CONN, payload)
    assert "productCode" not in candidate["candidate"]
    with pytest.raises(AssemblyPromoteError) as excinfo:
        integration.promote_candidate(candidate["candidateId"], actor="steward-1")
    assert excinfo.value.error_code == ERRORS["GROUP_INCOMPLETE"]
    assert integration.get_candidate(candidate["candidateId"])["status"] == "QUARANTINED"
    assert integration.ledger.conn.execute(
        "SELECT COUNT(*) FROM object_field_contributions WHERE target_id = ? AND status = 'ACTIVE'", (WO_ID,)
    ).fetchone()[0] == 0
    assert integration.ledger.conn.execute(
        "SELECT COUNT(*) FROM object_assembly_states WHERE target_id = ?", (WO_ID,)
    ).fetchone()[0] == 0


# ----------------------------------------------------------------------
# A14 计算字段 / A09+A20 受控动作血缘
# ----------------------------------------------------------------------
def test_a14_computed_fields_recompute_on_plm_revision_and_keep_old_snapshot(tmp_path: Path) -> None:
    service, integration = _setup(tmp_path)
    result = _assemble(service, integration)
    obj = result["object"]
    assert set(obj).isdisjoint({"toleranceSpecCount", "governedPointIds", "frozenToleranceSha256"})
    prov1 = integration.get_revision_provenance("WorkOrder", WO_ID, "rev-001")
    assert prov1["computedFields"]["toleranceSpecCount"] == 2
    assert prov1["computedFields"]["governedPointIds"] == ["pt-helium-leak-rate", "pt-torque-nm"]
    assert prov1["computedFields"]["frozenToleranceSha256"] == canonical_sha256(obj["frozenToleranceSpecs"])
    inputs1 = prov1["computedProvenance"]["toleranceSpecCount"]["inputsSha256"]

    new_specs = _specs(lower=31.0, upper=36.0)
    plm2 = _candidate(
        integration,
        PLM_CONN,
        _plm_payload(specs=new_specs, version="2"),
        source_record_id="plm-revision-2",
    )
    promoted2 = integration.promote_candidate(plm2["candidateId"], actor="steward-1")
    assert promoted2["outcome"] == "PROMOTED"
    assert promoted2["object"]["revision"] == "rev-002"
    assert promoted2["object"]["frozenToleranceSpecs"][0]["lowerLimit"] == 31.0
    prov2 = integration.get_revision_provenance("WorkOrder", WO_ID, "rev-002")
    assert prov2["computedFields"]["frozenToleranceSha256"] != prov1["computedFields"]["frozenToleranceSha256"]
    assert prov2["computedProvenance"]["toleranceSpecCount"]["inputsSha256"] != inputs1
    # 旧修订血缘与计算快照不可变
    assert integration.get_revision_provenance("WorkOrder", WO_ID, "rev-001")["computedFields"] == prov1["computedFields"]


def test_a09_a20_adopt_syncs_provenance_and_assembly_state_then_plm_preserves_mes_fields(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, integration = _setup(tmp_path)
    result = _assemble(service, integration)
    rev1_obj = result["object"]
    rev1_raw = _official(integration, WO_ID, "rev-001")

    adopted = service.adopt_work_order(
        WO_ID,
        actor="workbench-operator",
        role="operator",
        idempotency_key="stage2-adopt-1",
        source_version="2",
        external_call_id="mes-call-stage2",
    )
    assert adopted.status == "SUCCEEDED"
    business2 = adopted.result["business"]
    assert business2["orderStatus"] == "IN_PROGRESS"
    assert business2["receivedBy"] == "workbench-operator"
    rev2 = business2["revision"]
    assert rev2 == "rev-002"
    rev2_raw = _official(integration, WO_ID, rev2)

    assembly2 = integration.get_assembly("WorkOrder", WO_ID)["assembly"]
    assert assembly2["lastPromotedRevision"] == rev2
    assert assembly2["status"] == "PROMOTED"
    prov2 = integration.get_revision_provenance("WorkOrder", WO_ID, rev2)
    assert prov2["sourceAction"] == "AdoptWorkOrder"
    assert prov2["fieldProvenance"]["orderStatus"]["sourceSystem"] == "MES"
    assert prov2["fieldProvenance"]["orderStatus"]["actionId"] == adopted.action_id
    assert prov2["fieldProvenance"]["orderStatus"]["originMode"] == "CONTROLLED_ACTION"
    assert prov2["fieldProvenance"]["targetQuantity"]["sourceSystem"] == "ERP"
    assert prov2["fieldProvenance"]["frozenToleranceSpecs"]["sourceSystem"] == "PLM"
    assert "mes_execution" in prov2["groupHashes"]
    assert prov2["groupHashes"]["erp_plan"] == prov2["groupHashes"]["erp_plan"]

    new_specs = _specs(lower=31.0, upper=36.0)
    plm2 = _candidate(
        integration,
        PLM_CONN,
        _plm_payload(specs=new_specs, version="2"),
        source_record_id="plm-after-adopt",
    )
    promoted3 = integration.promote_candidate(plm2["candidateId"], actor="steward-1")
    assert promoted3["outcome"] == "PROMOTED"
    obj3 = promoted3["object"]
    assert obj3["revision"] == "rev-003"
    assert obj3["orderStatus"] == "IN_PROGRESS"
    assert obj3["receivedBy"] == "workbench-operator"
    assert obj3["receivedAt"] == rev2_raw["receivedAt"]
    assert obj3["targetQuantity"] == 10
    assert obj3["frozenToleranceSpecs"][0]["lowerLimit"] == 31.0
    # rev-001 / rev-002 不可变
    assert _official(integration, WO_ID, "rev-001") == rev1_raw
    assert _official(integration, WO_ID, rev2) == rev2_raw
    prov3 = integration.get_revision_provenance("WorkOrder", WO_ID, "rev-003")
    assert prov3["fieldProvenance"]["targetQuantity"]["sourceSystem"] == "ERP"
    assert prov3["fieldProvenance"]["frozenToleranceSpecs"]["sourceSystem"] == "PLM"
    assert prov3["fieldProvenance"]["orderStatus"]["sourceSystem"] == "MES"
    assert prov3["fieldProvenance"]["orderStatus"]["originMode"] == "CONTROLLED_ACTION"
    assert integration.get_assembly("WorkOrder", WO_ID)["assembly"]["lastPromotedRevision"] == "rev-003"


# ----------------------------------------------------------------------
# A17 基线接管与基线冲突
# ----------------------------------------------------------------------
def _seed_baseline(service: ControlPlaneService, integration: Any, tmp_path: Path, baseline_id: str) -> dict[str, Any]:
    seed = _assemble(
        service,
        integration,
        wo_id=f"wo-ms-seed-{baseline_id}",
        erp_kwargs={"code": f"WO-{baseline_id}", "version": "1"},
        plm_kwargs={"version": "1"},
    )["object"]
    baseline = copy.deepcopy(seed)
    baseline["id"] = baseline_id
    baseline["workOrderCode"] = f"WO-{baseline_id}"
    baseline["productSnId"] = f"sn-{baseline_id}"
    baseline["productSn"] = f"sn-{baseline_id}"
    baseline["revision"] = "rev-001"
    baseline["contentSha256"] = object_content_sha256(baseline)
    report = service.ledger.upsert_cdm_object_and_outbox(obj=baseline, actor="seed-1", action="SEED_BASELINE")
    assert report.passed, [issue.message for issue in report.issues]
    return baseline


def test_a17_baseline_adoption_preserves_fields_and_conflict_reports_baseline_revision(tmp_path: Path) -> None:
    service, integration = _setup(tmp_path)
    baseline_id = "wo-excel-baseline-1"
    baseline = _seed_baseline(service, integration, tmp_path, baseline_id)

    consistent = _candidate(
        integration,
        ERP_CONN,
        _erp_payload(
            wo_id=baseline_id,
            code=baseline["workOrderCode"],
            product=baseline["productCode"],
            quantity=baseline["targetQuantity"],
            role=baseline["assignedRoleId"],
            version="2",
        ),
        source_record_id="excel-baseline-erp-2",
    )
    result = integration.promote_candidate(consistent["candidateId"], actor="steward-1")
    assert result["outcome"] == "BASELINE_ADOPTED"
    assert result["object"]["revision"] == "rev-001"
    assembly = integration.get_assembly("WorkOrder", baseline_id)
    assert assembly["assembly"]["status"] == "PROMOTED"
    assert assembly["assembly"]["lastPromotedRevision"] == "rev-001"
    plm_contrib = next(c for c in assembly["contributions"] if c["groupId"] == "plm_process" and c["status"] == "ACTIVE")
    assert plm_contrib["originMode"] == "EXISTING_OFFICIAL_BASELINE"
    assert plm_contrib["connectorId"] is None and plm_contrib["candidateId"] is None and plm_contrib["datasetId"] is None
    assert integration.ledger.conn.execute(
        "SELECT COUNT(*) FROM cdm_objects WHERE kind = 'WorkOrder' AND id = ?", (baseline_id,)
    ).fetchone()[0] == 1

    plm2 = _candidate(
        integration,
        PLM_CONN,
        _plm_payload(wo_id=baseline_id, specs=_specs(lower=31.0), version="2"),
        source_record_id="excel-baseline-plm-2",
    )
    next_result = integration.promote_candidate(plm2["candidateId"], actor="steward-1")
    assert next_result["outcome"] == "PROMOTED"
    assert next_result["object"]["revision"] == "rev-002"
    assert next_result["object"]["productSnId"] == baseline["productSnId"]
    assert next_result["object"]["productSn"] == baseline["productSn"]
    assert next_result["object"]["frozenToleranceSpecs"][0]["lowerLimit"] == 31.0

    # 基线冲突：同名字段差异必须报 E_ASSEMBLY_BASELINE_CONFLICT 且保留基线修订号
    conflict_id = "wo-excel-baseline-2"
    baseline2 = _seed_baseline(service, integration, tmp_path, conflict_id)
    conflict = _candidate(
        integration,
        ERP_CONN,
        _erp_payload(
            wo_id=conflict_id,
            code=baseline2["workOrderCode"],
            product=baseline2["productCode"],
            quantity=999,
            role=baseline2["assignedRoleId"],
            version="2",
        ),
        source_record_id="excel-baseline-erp-conflict",
    )
    with pytest.raises(AssemblyPromoteError) as excinfo:
        integration.promote_candidate(conflict["candidateId"], actor="steward-1")
    assert excinfo.value.error_code == ERRORS["BASELINE"]
    conflict_state = integration.get_assembly("WorkOrder", conflict_id)["assembly"]
    assert conflict_state["status"] == "CONFLICTED"
    assert conflict_state["lastPromotedRevision"] == "rev-001"
    assert conflict_state["conflictQuarantineId"]
    assert integration.get_candidate(conflict["candidateId"])["status"] == "QUARANTINED"
    assert integration.ledger.conn.execute(
        "SELECT COUNT(*) FROM cdm_objects WHERE kind = 'WorkOrder' AND id = ?", (conflict_id,)
    ).fetchone()[0] == 1


# ----------------------------------------------------------------------
# A22 保存点回滚留痕 / A23 五类哈希
# ----------------------------------------------------------------------
def test_a22_inner_savepoint_rolls_back_partial_work_but_keeps_quarantine_and_audit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, integration = _setup(tmp_path)
    staged = _staged_erp(service, integration)
    plm_candidate = _candidate(integration, PLM_CONN, _plm_payload())
    audit_before = integration.ledger.conn.execute(
        "SELECT COUNT(*) FROM audit_log WHERE action = 'PROMOTE_INTEGRATION_CANDIDATE_REJECTED'"
    ).fetchone()[0]

    def fail_upsert(*args: Any, **kwargs: Any) -> ValidationReport:
        report = ValidationReport()
        report.add_error("E_INJECTED", "injected ledger failure", path="$.ledger")
        return report

    monkeypatch.setattr(integration.ledger, "upsert_cdm_object_and_outbox", fail_upsert)
    with pytest.raises(AssemblyPromoteError) as excinfo:
        integration.promote_candidate(plm_candidate["candidateId"], actor="steward-1")
    assert excinfo.value.error_code == "E_PROMOTION_VALIDATION"

    assembly = integration.get_assembly("WorkOrder", WO_ID)
    assert assembly["assembly"]["status"] == "INCOMPLETE"
    assert assembly["assembly"]["missingRequiredGroups"] == ["plm_process"]
    assert assembly["assembly"]["presentGroups"] == ["erp_plan"]
    active_groups = [c["groupId"] for c in assembly["contributions"] if c["status"] == "ACTIVE"]
    assert active_groups == ["erp_plan"]
    assert all(c["groupId"] != "plm_process" for c in assembly["contributions"])
    assert integration.get_candidate(plm_candidate["candidateId"])["status"] == "QUARANTINED"
    assert any(q["error_code"] == "E_PROMOTION_VALIDATION" for q in _quarantines(integration))
    audit_after = integration.ledger.conn.execute(
        "SELECT COUNT(*) FROM audit_log WHERE action = 'PROMOTE_INTEGRATION_CANDIDATE_REJECTED'"
    ).fetchone()[0]
    assert audit_after > audit_before
    assert staged["outcome"] == "STAGED_INCOMPLETE"
    assert integration.ledger.conn.execute(
        "SELECT COUNT(*) FROM cdm_objects WHERE kind = 'WorkOrder' AND id = ?", (WO_ID,)
    ).fetchone()[0] == 0


def test_a23_five_hashes_are_independently_recomputable(tmp_path: Path) -> None:
    service, integration = _setup(tmp_path)
    result = _assemble(service, integration)
    obj = result["object"]
    rev = obj["revision"]
    prov = integration.get_revision_provenance("WorkOrder", WO_ID, rev)
    assembly = integration.get_assembly("WorkOrder", WO_ID)

    # 1) contribution content_sha256
    contrib_rows = integration.ledger.conn.execute(
        "SELECT group_id, fields_json, content_sha256 FROM object_field_contributions "
        "WHERE target_kind = 'WorkOrder' AND target_id = ? AND status = 'ACTIVE' ORDER BY group_id",
        (WO_ID,),
    ).fetchall()
    for row in contrib_rows:
        fields = json.loads(row["fields_json"])
        assert row["content_sha256"] == canonical_sha256(fields)

    # 2) groupHashes: active contributions + controlled group
    expected_group_hashes = {r["group_id"]: r["content_sha256"] for r in contrib_rows}
    controlled = {
        "orderStatus": obj["orderStatus"],
        "receivedAt": obj["receivedAt"],
    }
    expected_group_hashes["mes_execution"] = canonical_sha256(controlled)
    assert prov["groupHashes"] == expected_group_hashes

    # 3) inputsSha256
    input_value = {"frozenToleranceSpecs": obj["frozenToleranceSpecs"]}
    expected_inputs_sha = canonical_sha256(input_value)
    for field_name in ("toleranceSpecCount", "governedPointIds", "frozenToleranceSha256"):
        assert prov["computedProvenance"][field_name]["inputsSha256"] == expected_inputs_sha

    # 4) provenance_sha256
    expected_prov_sha = provenance_sha256("multi_source_disjoint", expected_group_hashes, prov["computedProvenance"])
    assert prov["provenanceSha256"] == expected_prov_sha
    assert assembly["assembly"]["provenanceSha256"] == expected_prov_sha
    state_row = integration.ledger.conn.execute(
        "SELECT provenance_sha256 FROM object_assembly_states WHERE target_kind = 'WorkOrder' AND target_id = ?",
        (WO_ID,),
    ).fetchone()
    assert state_row["provenance_sha256"] == expected_prov_sha

    # 5) object.contentSha256 排除自身与 recordedAt
    recomputed_content = canonical_sha256(
        {k: v for k, v in obj.items() if k not in ("contentSha256", "recordedAt")}
    )
    assert obj["contentSha256"] == recomputed_content
    assert _official(integration, WO_ID, rev)["contentSha256"] == recomputed_content