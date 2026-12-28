"""W3-02 配置驱动通用多源字段拼装引擎验收测试（覆盖 5 类核心基础主档）。"""

from __future__ import annotations

import copy
import json
import uuid
from pathlib import Path
from typing import Any

import pytest

from control_plane.assembly import AssemblyPromoteError
from control_plane.integration import (
    IntegrationService,
    _core_schema_facts,
    validate_authority_matrix,
)
from core.errors import E_CONFIG_INVALID, E_PHASE_DUPLICATE_CODE
from ledger.store import UnifiedLedgerStore

ROOT_DIR = Path(__file__).resolve().parents[1]
MATRIX_PATH = ROOT_DIR / "profiles" / "authority" / "authority-matrix.example.json"
ERRORS = {
    "STAGED_INCOMPLETE": "STAGED_INCOMPLETE",
    "PROMOTED": "PROMOTED",
    "CONFLICT": "E_ASSEMBLY_VERSION_CONTENT_CONFLICT",
    "GROUP_VIOLATION": "E_ASSEMBLY_GROUP_VIOLATION",
    "ORIGIN": "E_ASSEMBLY_ORIGIN_MIX_FORBIDDEN",
    "READONLY": "E_ASSEMBLY_COMPUTED_FIELD_READONLY",
}

SPECS: dict[str, dict[str, Any]] = {
    "MaterialDefinition": {
        "object_id": "mat-al-6061",
        "sources": [
            {
                "key": "erp",
                "connector": "w302-erp",
                "systemKind": "ERP",
                "groupId": "erp_material",
                "required": ["materialCode", "materialClass", "baseUnit"],
                "optional": ["unitsPerPallet"],
                "payload": {
                    "id": "mat-al-6061",
                    "materialCode": "MAT-AL-6061",
                    "materialClass": "raw_material",
                    "baseUnit": "kg",
                    "unitsPerPallet": 24,
                },
            },
            {
                "key": "plm",
                "connector": "w302-plm",
                "systemKind": "PLM",
                "groupId": "plm_spec",
                "required": ["displayName", "materialFamily"],
                "optional": ["unitWeightKg", "unitVolumeM3"],
                "payload": {
                    "id": "mat-al-6061",
                    "displayName": "6061 铝合金棒料",
                    "materialFamily": "Aluminum Alloy",
                    "unitWeightKg": 2.7,
                    "unitVolumeM3": 0.001,
                },
            },
        ],
        "conflict_source": "erp",
        "conflict_patch": {"unitsPerPallet": 48},
    },
    "ManufacturingRole": {
        "object_id": "role-cnc-01",
        "sources": [
            {
                "key": "plm",
                "connector": "w302-plm",
                "systemKind": "PLM",
                "groupId": "plm_role",
                "required": ["roleCode", "displayName"],
                "optional": ["capabilityTags"],
                "payload": {
                    "id": "role-cnc-01",
                    "roleCode": "role-cnc-01",
                    "displayName": "数控车削工位",
                    "capabilityTags": ["CNC", "TURNING"],
                },
            },
            {
                "key": "mes",
                "connector": "w302-mes",
                "systemKind": "MES",
                "groupId": "mes_site_scope",
                "required": ["hierarchyScope"],
                "optional": [],
                "payload": {
                    "id": "role-cnc-01",
                    "hierarchyScope": {
                        "enterprise": "ent-cdm",
                        "site": "site-sh-01",
                        "area": "area-machining",
                        "workCenter": "wc-machining",
                        "workUnit": "wu-cnc-01",
                    },
                },
            },
        ],
        "conflict_source": "plm",
        "conflict_patch": {"displayName": "数控车削工位-变更"},
    },
    "BOPRoute": {
        "object_id": "route-thr-001",
        "sources": [
            {
                "key": "plm",
                "connector": "w302-plm",
                "systemKind": "PLM",
                "groupId": "plm_route",
                "required": ["routeCode", "operations"],
                "optional": [],
                "payload": {
                    "id": "route-thr-001",
                    "routeCode": "ROUTE-THR-001",
                    "operations": [
                        {
                            "sequenceNo": 10,
                            "operationRef": {
                                "kind": "OperationDefinition",
                                "id": "op-cnc-01",
                                "revision": "rev-001",
                            },
                        }
                    ],
                },
            },
            {
                "key": "mes",
                "connector": "w302-mes",
                "systemKind": "MES",
                "groupId": "plan_route",
                "required": ["productCode"],
                "optional": [],
                "payload": {
                    "id": "route-thr-001",
                    "productCode": "PROD-THR-001",
                },
            },
        ],
        "conflict_source": "plm",
        "conflict_patch": {
            "operations": [
                {
                    "sequenceNo": 10,
                    "operationRef": {
                        "kind": "OperationDefinition",
                        "id": "op-cnc-01",
                        "revision": "rev-001",
                    },
                },
                {
                    "sequenceNo": 20,
                    "operationRef": {
                        "kind": "OperationDefinition",
                        "id": "op-insp-01",
                        "revision": "rev-001",
                    },
                },
            ]
        },
        "computedFields": {
            "operationCount": {
                "displayName": "工序数量",
                "category": "assembly_computed",
                "storageTarget": "revision_computed_extension",
                "operator": "array_length",
                "formulaVersion": "v1",
                "inputs": ["operations"],
                "nullPolicy": "error_if_missing",
            }
        },
    },
    "OperationDefinition": {
        "object_id": "op-cnc-01",
        "sources": [
            {
                "key": "plm",
                "connector": "w302-plm",
                "systemKind": "PLM",
                "groupId": "plm_operation",
                "required": ["operationCode", "operationName", "requiredRoleCapabilities", "phases"],
                "optional": [],
                "payload": {
                    "id": "op-cnc-01",
                    "operationCode": "OP-CNC-01",
                    "operationName": "数控车削",
                    "requiredRoleCapabilities": ["CNC", "TURNING"],
                    "phases": [
                        {
                            "phaseCode": "P_SETUP",
                            "sequenceNo": 1,
                            "phaseName": "装夹",
                            "phaseType": "SETUP",
                            "expectedDurationSec": 60,
                        },
                        {
                            "phaseCode": "P_CUT",
                            "sequenceNo": 2,
                            "phaseName": "切削",
                            "phaseType": "PROCESS",
                            "expectedDurationSec": 120,
                        },
                    ],
                },
            },
            {
                "key": "qms",
                "connector": "w302-qms",
                "systemKind": "QMS",
                "groupId": "qms_standard",
                "required": ["standardRefs"],
                "optional": ["workPointTemplates"],
                "payload": {
                    "id": "op-cnc-01",
                    "standardRefs": [
                        {
                            "kind": "ProcessStandard",
                            "id": "std-cnc-01",
                            "revision": "rev-001",
                        }
                    ],
                    "workPointTemplates": [
                        {"workPointCode": "WP-CNC-01", "parameterName": "主轴转速"}
                    ],
                },
            },
        ],
        "conflict_source": "plm",
        "conflict_patch": {"operationName": "数控车削-变更"},
    },
    "CalendarProfile": {
        "object_id": "cal-sh-3shift",
        "sources": [
            {
                "key": "erp",
                "connector": "w302-erp",
                "systemKind": "ERP",
                "groupId": "erp_calendar",
                "required": [
                    "calendarCode",
                    "displayName",
                    "workdaysPerWeek",
                    "shifts",
                    "effectiveHoursPerDay",
                ],
                "optional": [],
                "payload": {
                    "id": "cal-sh-3shift",
                    "calendarCode": "CAL-SH-3SHIFT",
                    "displayName": "上海工厂三班日历",
                    "workdaysPerWeek": 5,
                    "shifts": [
                        {
                            "shiftCode": "S1",
                            "startHHMM": "08:00",
                            "endHHMM": "16:00",
                            "breakMinutes": 30,
                            "durationHours": 8,
                        },
                        {
                            "shiftCode": "S2",
                            "startHHMM": "16:00",
                            "endHHMM": "24:00",
                            "breakMinutes": 30,
                            "durationHours": 8,
                        },
                    ],
                    "effectiveHoursPerDay": 16.0,
                },
            },
            {
                "key": "mes",
                "connector": "w302-mes",
                "systemKind": "MES",
                "groupId": "factory_calendar",
                "required": ["exceptions"],
                "optional": ["timezone"],
                "payload": {
                    "id": "cal-sh-3shift",
                    "exceptions": [
                        {"date": "2027-01-01", "kind": "holiday", "note": "元旦", "workingHours": 0}
                    ],
                    "timezone": "Asia/Shanghai",
                },
            },
        ],
        "conflict_source": "erp",
        "conflict_patch": {"effectiveHoursPerDay": 15.5},
    },
}


def _build_matrix(
    spec: dict[str, Any],
    *,
    standard_mapping: dict[str, Any] | None = None,
    extra_field_sources: dict[str, str] | None = None,
    computed_fields: dict[str, Any] | None = None,
) -> dict[str, Any]:
    matrix = json.loads(MATRIX_PATH.read_text(encoding="utf-8"))
    kind = spec["kind"]
    field_sources: dict[str, Any] = {}
    groups: dict[str, Any] = {}
    for source in spec["sources"]:
        for field_name in [*source["required"], *source["optional"]]:
            field_sources[field_name] = {
                "system": source["systemKind"],
                "field": field_name,
                "readDirection": "inbound",
                "writableByControlPlane": False,
            }
        groups[source["groupId"]] = {
            "ownerSystem": source["systemKind"],
            "writeMode": "inbound_contribution",
            "requiredForPromotion": True,
            "sourceVersionFormat": "integer",
            "requiredFields": list(source["required"]),
            "optionalFields": list(source["optional"]),
        }
    for field_name, system_kind in (extra_field_sources or {}).items():
        field_sources[field_name] = {
            "system": system_kind,
            "field": field_name,
            "readDirection": "inbound",
            "writableByControlPlane": False,
        }
    assembly: dict[str, Any] = {
        "mode": "multi_source_disjoint",
        "mergeStrategy": "DISJOINT_FIELD_MERGE",
        "fieldGroups": groups,
        "computedFields": copy.deepcopy(
            spec.get("computedFields") if computed_fields is None else computed_fields
        )
        or {},
        "terminalStates": [],
        "initialControlledDefaults": {},
    }
    if standard_mapping is not None:
        assembly["standardMapping"] = copy.deepcopy(standard_mapping)
    matrix["objectAuthorities"][kind] = {
        "authoritativeSystem": spec["sources"][0]["systemKind"],
        "readDirection": "inbound",
        "fieldSources": field_sources,
        "writeScope": [],
        "assembly": assembly,
    }
    return matrix


def _spec(kind: str) -> dict[str, Any]:
    return {"kind": kind, **copy.deepcopy(SPECS[kind])}


def _source(spec: dict[str, Any], key: str) -> dict[str, Any]:
    return next(source for source in spec["sources"] if source["key"] == key)


def _payload(spec: dict[str, Any], key: str, *, patch: dict[str, Any] | None = None) -> dict[str, Any]:
    source = _source(spec, key)
    payload = copy.deepcopy(source["payload"])
    payload["kind"] = spec["kind"]
    if patch:
        payload.update(copy.deepcopy(patch))
    return payload


def _setup(
    tmp_path: Path,
    spec: dict[str, Any],
    *,
    origins: dict[str, str] | None = None,
    standard_mapping: dict[str, Any] | None = None,
    extra_field_sources: dict[str, str] | None = None,
    computed_fields: dict[str, Any] | None = None,
) -> tuple[UnifiedLedgerStore, IntegrationService, dict[str, Any]]:
    matrix = _build_matrix(
        spec,
        standard_mapping=standard_mapping,
        extra_field_sources=extra_field_sources,
        computed_fields=computed_fields,
    )
    report = validate_authority_matrix(matrix)
    assert report.passed, [issue.to_dict() for issue in report.issues]
    ledger = UnifiedLedgerStore(tmp_path / "ledger.db")
    integration = IntegrationService(
        ledger,
        environment="test",
        config_version="1.0.0",
        authority_matrix=matrix,
    )
    origin_map = origins or {}
    for source in spec["sources"]:
        integration.register_connector(
            source["connector"],
            system_kind=source["systemKind"],
            connector_type="mock",
            handler=lambda operation, payload: {"ok": True},
            mapping_version="v1",
            enforced_data_origin=origin_map.get(source["key"], "simulation"),
        )
        for key, value in source["payload"].items():
            # 既有映射转换器仅接受标量字段，复杂结构字段在候选创建后按 payload 注入，
            # 仍完整经过拼装引擎的分组归属、Schema 校验与血缘冻结。
            if isinstance(value, (dict, list)):
                continue
            saved = integration.save_mapping(
                connector_id=source["connector"],
                mapping_version="v1",
                source_path=key,
                target_kind=spec["kind"],
                target_field=key,
                transform={},
            )
            integration.confirm_mapping(saved["mappingId"], actor="steward-1")
    return ledger, integration, matrix


def _candidate(
    integration: IntegrationService,
    spec: dict[str, Any],
    source_key: str,
    *,
    version: str = "1",
    patch: dict[str, Any] | None = None,
    record_id: str | None = None,
    extra_fields: dict[str, Any] | None = None,
) -> dict[str, Any]:
    source = _source(spec, source_key)
    payload = _payload(spec, source_key, patch=patch)
    record = record_id or f"{source['connector']}-{spec['object_id']}-{version}-{uuid.uuid4().hex[:8]}"
    dataset = integration.ingest_dataset(
        connector_id=source["connector"],
        source_record_id=record,
        payload=payload,
        source_version=version,
    )
    execution = integration.execute_mapping(
        source["connector"],
        mapping_version="v1",
        actor="steward-1",
        dataset_ids=[dataset["datasetId"]],
    )
    candidates = [item for item in execution["candidates"] if item["targetKind"] == spec["kind"]]
    assert candidates, f"未生成 {spec['kind']} 候选: {execution}"
    candidate = candidates[0]
    complex_fields = {
        key: copy.deepcopy(value)
        for key, value in payload.items()
        if isinstance(value, (dict, list))
    }
    injected = {**complex_fields, **(extra_fields or {})}
    if injected:
        row = integration.ledger.conn.execute(
            "SELECT candidate_json FROM integration_candidates WHERE candidate_id = ?",
            (candidate["candidateId"],),
        ).fetchone()
        candidate_obj = json.loads(row["candidate_json"])
        candidate_obj.update(injected)
        with integration.ledger.conn:
            integration.ledger.conn.execute(
                "UPDATE integration_candidates SET candidate_json = ? WHERE candidate_id = ?",
                (json.dumps(candidate_obj, ensure_ascii=False, sort_keys=True), candidate["candidateId"]),
            )
    return candidate


def _promote(
    integration: IntegrationService,
    spec: dict[str, Any],
    source_key: str,
    *,
    version: str = "1",
    patch: dict[str, Any] | None = None,
    record_id: str | None = None,
    extra_fields: dict[str, Any] | None = None,
) -> dict[str, Any]:
    candidate = _candidate(
        integration,
        spec,
        source_key,
        version=version,
        patch=patch,
        record_id=record_id,
        extra_fields=extra_fields,
    )
    return integration.promote_candidate(candidate["candidateId"], actor="steward-1")


def _official(integration: IntegrationService, kind: str, obj_id: str, revision: str) -> dict[str, Any]:
    row = integration.ledger.conn.execute(
        "SELECT payload_json FROM cdm_objects WHERE kind = ? AND id = ? AND revision = ?",
        (kind, obj_id, revision),
    ).fetchone()
    assert row is not None
    return json.loads(row["payload_json"])


def _assemble(integration: IntegrationService, spec: dict[str, Any]) -> dict[str, Any]:
    first_source, second_source = spec["sources"]
    first = _promote(integration, spec, first_source["key"])
    assert first["outcome"] == ERRORS["STAGED_INCOMPLETE"]
    assert first["status"] == "STAGED_IN_ASSEMBLY"
    assert first["assembly"]["status"] == "INCOMPLETE"
    assert first["assembly"]["presentGroups"] == [first_source["groupId"]]
    assert first["assembly"]["missingRequiredGroups"] == [second_source["groupId"]]
    assert (
        integration.ledger.conn.execute(
            "SELECT COUNT(*) FROM cdm_objects WHERE kind = ? AND id = ?",
            (spec["kind"], spec["object_id"]),
        ).fetchone()[0]
        == 0
    )

    second = _promote(integration, spec, second_source["key"])
    assert second["outcome"] == ERRORS["PROMOTED"]
    assert second["status"] == "PROMOTED"
    assert second["assembly"]["status"] == "PROMOTED"
    assert second["assembly"]["lastPromotedRevision"] == "rev-001"
    return second


@pytest.mark.parametrize("kind", list(SPECS))
def test_generic_stage_promote_provenance_and_metadata(kind: str, tmp_path: Path) -> None:
    spec = _spec(kind)
    _ledger, integration, _matrix = _setup(tmp_path, spec)
    result = _assemble(integration, spec)
    obj = result["object"]

    assert obj["kind"] == kind
    assert obj["id"] == spec["object_id"]
    assert obj["revision"] == "rev-001"
    assert obj["sourceSystem"] == "CDM_UNS"
    assert obj["sourceRecordId"] == f"assembly:{kind}:{spec['object_id']}:rev-001"
    assert obj["dataOrigin"] == "simulation"
    assert obj["authorityStatus"] == "candidate_not_approved"
    assert obj["mappingRef"].startswith("assembly:")
    assert obj["externalVersion"] == "1"
    assert "sourceVersion" not in obj
    assert len(obj["contentSha256"]) == 64
    assert obj["standardMapping"]["sourceStandard"] == "ISA-95"
    assert obj["standardMapping"]["mappingType"] in ("direct", "profile_subset", "enterprise_extension")

    prov = integration.get_revision_provenance(kind, spec["object_id"], "rev-001")
    assert prov["sourceAction"] == "PROMOTE_ASSEMBLED_OBJECT"
    for source in spec["sources"]:
        for field_name, value in source["payload"].items():
            if field_name == "id":
                continue
            assert obj[field_name] == value
        check_field = source["required"][0]
        fp = prov["fieldProvenance"][check_field]
        assert fp["groupId"] == source["groupId"]
        assert fp["sourceSystem"] == source["systemKind"]
        assert fp["sourceVersion"] == "1"
        assert fp["originMode"] == "INBOUND_CONTRIBUTION"
        assert source["groupId"] in prov["groupHashes"]

    if kind == "BOPRoute":
        assert prov["computedFields"]["operationCount"] == 1
        assert prov["computedProvenance"]["operationCount"]["category"] == "assembly_computed"
        assert "operationCount" not in obj
    if kind == "OperationDefinition":
        assert [phase["phaseCode"] for phase in obj["phases"]] == ["P_SETUP", "P_CUT"]


@pytest.mark.parametrize("kind", list(SPECS))
def test_generic_conflict_keep_and_accept_next_revision(kind: str, tmp_path: Path) -> None:
    spec = _spec(kind)
    _ledger, integration, _matrix = _setup(tmp_path, spec)
    first = _assemble(integration, spec)
    original_obj = first["object"]
    conflict_source = spec["conflict_source"]
    patch = spec["conflict_patch"]

    keep_candidate = _candidate(integration, spec, conflict_source, version="1", patch=patch)
    with pytest.raises(AssemblyPromoteError) as excinfo:
        integration.promote_candidate(keep_candidate["candidateId"], actor="steward-1")
    assert excinfo.value.error_code == ERRORS["CONFLICT"]
    assert integration.get_candidate(keep_candidate["candidateId"])["status"] == "QUARANTINED"
    conflict_assembly = integration.get_assembly(kind, spec["object_id"])["assembly"]
    assert conflict_assembly["status"] == "CONFLICTED"
    assert conflict_assembly["conflictReason"] == ERRORS["CONFLICT"]

    kept = integration.resolve_assembly_conflict(
        kind,
        spec["object_id"],
        decision="KEEP_CURRENT_ACTIVE",
        reason="保持已生效值",
        actor="governance-approver",
    )
    assert kept["outcome"] == "KEEP_CURRENT_ACTIVE"
    assert kept["assembly"]["status"] == "PROMOTED"
    assert kept["assembly"]["lastPromotedRevision"] == "rev-001"
    assert kept["candidate"]["status"] == "REJECTED"
    assert _official(integration, kind, spec["object_id"], "rev-001") == original_obj
    assert (
        integration.ledger.conn.execute(
            "SELECT COUNT(*) FROM cdm_objects WHERE kind = ? AND id = ?",
            (kind, spec["object_id"]),
        ).fetchone()[0]
        == 1
    )

    accept_candidate = _candidate(integration, spec, conflict_source, version="1", patch=patch)
    with pytest.raises(AssemblyPromoteError) as excinfo2:
        integration.promote_candidate(accept_candidate["candidateId"], actor="steward-1")
    assert excinfo2.value.error_code == ERRORS["CONFLICT"]
    accepted = integration.resolve_assembly_conflict(
        kind,
        spec["object_id"],
        decision="ACCEPT_INCOMING_AS_NEXT_REVISION",
        reason="经审批采用新值",
        actor="governance-approver",
    )
    assert accepted["outcome"] == "ACCEPT_INCOMING_AS_NEXT_REVISION"
    assert accepted["revision"] == "rev-002"
    assert accepted["candidate"]["status"] == "PROMOTED"
    assert accepted["assembly"]["status"] == "PROMOTED"
    assert accepted["assembly"]["lastPromotedRevision"] == "rev-002"
    for field_name, value in patch.items():
        assert accepted["object"][field_name] == value
    prov2 = integration.get_revision_provenance(kind, spec["object_id"], "rev-002")
    assert prov2["sourceAction"] == "RESOLVE_ASSEMBLY_CONFLICT"


@pytest.mark.parametrize("kind", list(SPECS))
def test_generic_group_boundary_violation_is_blocked(kind: str, tmp_path: Path) -> None:
    spec = _spec(kind)
    first_source = spec["sources"][0]
    shadow_field = "unassignedShadowField"
    _ledger, integration, _matrix = _setup(
        tmp_path,
        spec,
        extra_field_sources={shadow_field: first_source["systemKind"]},
    )
    bad_candidate = _candidate(
        integration,
        spec,
        first_source["key"],
        extra_fields={shadow_field: "outside-group"},
    )
    with pytest.raises(AssemblyPromoteError) as excinfo:
        integration.promote_candidate(bad_candidate["candidateId"], actor="steward-1")
    assert excinfo.value.error_code == ERRORS["GROUP_VIOLATION"]
    assert integration.get_candidate(bad_candidate["candidateId"])["status"] == "QUARANTINED"


@pytest.mark.parametrize("kind", list(SPECS))
def test_generic_origin_mix_is_blocked(kind: str, tmp_path: Path) -> None:
    spec = _spec(kind)
    first_source, second_source = spec["sources"]
    _ledger, integration, _matrix = _setup(
        tmp_path,
        spec,
        origins={first_source["key"]: "simulation", second_source["key"]: "production"},
    )
    first = _promote(integration, spec, first_source["key"])
    assert first["outcome"] == ERRORS["STAGED_INCOMPLETE"]
    second_candidate = _candidate(integration, spec, second_source["key"])
    with pytest.raises(AssemblyPromoteError) as excinfo:
        integration.promote_candidate(second_candidate["candidateId"], actor="steward-1")
    assert excinfo.value.error_code == ERRORS["ORIGIN"]
    assert integration.get_candidate(second_candidate["candidateId"])["status"] == "QUARANTINED"
    assembly = integration.get_assembly(kind, spec["object_id"])["assembly"]
    assert assembly["status"] == "CONFLICTED"
    assert assembly["conflictReason"] == ERRORS["ORIGIN"]
    assert (
        integration.ledger.conn.execute(
            "SELECT COUNT(*) FROM cdm_objects WHERE kind = ? AND id = ?",
            (kind, spec["object_id"]),
        ).fetchone()[0]
        == 0
    )


def test_computed_field_evaluation_and_readonly_rejection(tmp_path: Path) -> None:
    spec = _spec("BOPRoute")
    _ledger, integration, _matrix = _setup(tmp_path, spec)

    validation = integration.validate_mapping_definition(
        connector_id="w302-plm",
        mapping_version="v1",
        source_path="operationCount",
        target_kind="BOPRoute",
        target_field="operationCount",
        transform={},
    )
    assert ERRORS["READONLY"] in json.dumps(validation, ensure_ascii=False)

    result = _assemble(integration, spec)
    assert result["outcome"] == ERRORS["PROMOTED"]
    prov = integration.get_revision_provenance("BOPRoute", spec["object_id"], "rev-001")
    assert prov["computedFields"]["operationCount"] == 1
    assert prov["computedProvenance"]["operationCount"]["category"] == "assembly_computed"

    bad_candidate = _candidate(
        integration,
        spec,
        "plm",
        extra_fields={"operationCount": 99},
    )
    with pytest.raises(AssemblyPromoteError) as excinfo:
        integration.promote_candidate(bad_candidate["candidateId"], actor="steward-1")
    assert excinfo.value.error_code == ERRORS["READONLY"]
    assert integration.get_candidate(bad_candidate["candidateId"])["status"] == "QUARANTINED"


def test_standard_mapping_override_and_validation(tmp_path: Path) -> None:
    override = {
        "sourceStandard": "ISA-95",
        "standardEntity": "MaterialMaster",
        "mappingType": "enterprise_extension",
    }
    spec = _spec("MaterialDefinition")
    _ledger, integration, _matrix = _setup(tmp_path, spec, standard_mapping=override)
    result = _assemble(integration, spec)
    assert result["object"]["standardMapping"] == override

    invalid_matrix = _build_matrix(
        spec,
        standard_mapping={
            "sourceStandard": "ISA-95",
            "standardEntity": "MaterialMaster",
            "mappingType": "last_write_wins",
        },
    )
    report = validate_authority_matrix(invalid_matrix)
    assert not report.passed
    assert report.has_code(E_CONFIG_INVALID)

    missing_matrix = _build_matrix(
        spec,
        standard_mapping={"sourceStandard": "", "standardEntity": "MaterialMaster", "mappingType": "direct"},
    )
    missing_report = validate_authority_matrix(missing_matrix)
    assert not missing_report.passed
    assert missing_report.has_code(E_CONFIG_INVALID)

    not_object_matrix = _build_matrix(spec)
    not_object_matrix["objectAuthorities"]["MaterialDefinition"]["assembly"]["standardMapping"] = "ISA-95"
    not_object_report = validate_authority_matrix(not_object_matrix)
    assert not not_object_report.passed
    assert not_object_report.has_code(E_CONFIG_INVALID)


def test_dual_source_schema_facts_and_computed_core_schema_field() -> None:
    root = ROOT_DIR / "profiles" / "schemas"
    work_order_facts = _core_schema_facts("WorkOrder", root)
    assert work_order_facts is not None
    assert "workOrderCode" in work_order_facts[0]

    material_facts = _core_schema_facts("MaterialDefinition", root)
    assert material_facts is not None
    required, properties = material_facts
    assert {"materialCode", "displayName", "materialClass"} <= required
    assert "materialClass" in properties

    calendar_facts = _core_schema_facts("CalendarProfile", root)
    assert calendar_facts is not None
    assert {"calendarCode", "displayName", "workdaysPerWeek", "shifts", "effectiveHoursPerDay"} <= calendar_facts[0]

    spec = _spec("MaterialDefinition")
    matrix = _build_matrix(
        spec,
        computed_fields={
            "materialFamily": {
                "displayName": "物料族（由编码派生）",
                "category": "assembly_computed",
                "storageTarget": "core_schema_field",
                "operator": "template_concat",
                "formulaVersion": "v1",
                "inputs": ["materialCode"],
                "params": {"template": "{materialCode}-family"},
                "nullPolicy": "error_if_missing",
            }
        },
    )
    material_authority = matrix["objectAuthorities"]["MaterialDefinition"]
    material_authority["fieldSources"].pop("materialFamily")
    for group in material_authority["assembly"]["fieldGroups"].values():
        if "materialFamily" in group["requiredFields"]:
            group["requiredFields"].remove("materialFamily")
        if "materialFamily" in group["optionalFields"]:
            group["optionalFields"].remove("materialFamily")
    report = validate_authority_matrix(matrix)
    assert report.passed, [issue.to_dict() for issue in report.issues]


def test_operation_definition_phase_rules_are_dispatched(tmp_path: Path) -> None:
    spec = _spec("OperationDefinition")
    _ledger, integration, _matrix = _setup(tmp_path, spec)
    invalid_phases = [
        {"phaseCode": "P_DUP", "sequenceNo": 1, "phaseName": "工步一"},
        {"phaseCode": "P_DUP", "sequenceNo": 2, "phaseName": "工步二"},
    ]
    first = _promote(integration, spec, "plm", patch={"phases": invalid_phases}, record_id="plm-invalid-phases")
    assert first["outcome"] == ERRORS["STAGED_INCOMPLETE"]
    second = _candidate(integration, spec, "qms", record_id="qms-after-invalid-phases")
    with pytest.raises(AssemblyPromoteError) as excinfo:
        integration.promote_candidate(second["candidateId"], actor="steward-1")
    assert excinfo.value.error_code == E_PHASE_DUPLICATE_CODE


def test_default_work_order_matrix_and_behavior_unchanged() -> None:
    matrix = json.loads(MATRIX_PATH.read_text(encoding="utf-8"))
    report = validate_authority_matrix(matrix)
    assert report.passed, [issue.to_dict() for issue in report.issues]
    work_order = matrix["objectAuthorities"]["WorkOrder"]
    assert work_order["assembly"]["mode"] == "multi_source_disjoint"
    assert "standardMapping" not in work_order["assembly"]