"""E2E 测试场景种子数据与页面操作辅助。"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from playwright.sync_api import Page

ERP_CONN = "e2e-erp"
PLM_CONN = "e2e-plm"


def register_connectors(
    integration: Any,
    *,
    erp_origin: str = "simulation",
    plm_origin: str = "simulation",
) -> None:
    for connector_id, system_kind, enforced_origin in (
        (ERP_CONN, "ERP", erp_origin),
        (PLM_CONN, "PLM", plm_origin),
    ):
        integration.register_connector(
            connector_id,
            system_kind=system_kind,
            connector_type="mock",
            handler=lambda operation, payload: {"ok": True},
            mapping_version="v1",
            enforcedDataOrigin=enforced_origin,
        )


def save_mappings(integration: Any) -> None:
    definitions = {
        ERP_CONN: [
            ("workOrderId", "workOrderId", {"trim": True}),
            ("workOrderCode", "workOrderCode", {"trim": True}),
            ("productCode", "productCode", {"trim": True}),
            ("targetQuantity", "targetQuantity", {"number": True}),
            ("assignedRoleId", "assignedRoleId", {"trim": True}),
        ],
        PLM_CONN: [
            ("adoptedBopRouteRef", "adoptedBopRouteRef", {}),
            ("adoptedOperationRef", "adoptedOperationRef", {}),
            ("adoptedProcessStandards", "adoptedProcessStandards", {}),
            ("frozenToleranceSpecs", "frozenToleranceSpecs", {}),
        ],
    }
    for connector_id, defs in definitions.items():
        for source_path, target_field, transform in defs:
            saved = integration.save_mapping(
                connector_id=connector_id,
                mapping_version="v1",
                source_path=source_path,
                target_kind="WorkOrder",
                target_field=target_field,
                transform=transform,
            )
            integration.confirm_mapping(saved["mappingId"], actor="steward-e2e")


def specs(lower: float = 30.0, upper: float = 35.0) -> list[dict[str, Any]]:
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


def erp_payload(
    wo_id: str,
    *,
    code: str,
    product: str = "THR-E2E",
    quantity: int = 10,
    version: str = "1",
    origin: str = "simulation",
    authority: str = "candidate_not_approved",
) -> dict[str, Any]:
    return {
        "kind": "WorkOrder",
        "workOrderId": wo_id,
        "workOrderCode": code,
        "productCode": product,
        "targetQuantity": quantity,
        "assignedRoleId": "role-tightening-03",
        "dataOrigin": origin,
        "authorityStatus": authority,
        "sourceVersion": str(version),
    }


def plm_payload(
    wo_id: str,
    *,
    version: str = "1",
    origin: str = "simulation",
    authority: str = "candidate_not_approved",
) -> dict[str, Any]:
    return {
        "kind": "WorkOrder",
        "workOrderId": wo_id,
        "adoptedBopRouteRef": {"kind": "BOPRoute", "id": "bop-e2e-001", "revision": "rev-001"},
        "adoptedOperationRef": {"kind": "OperationDefinition", "id": "op-e2e-010", "revision": "rev-001"},
        "adoptedProcessStandards": [
            {"kind": "ProcessStandard", "id": "std-torque", "revision": "rev-001"},
            {"kind": "ProcessStandard", "id": "std-helium", "revision": "rev-001"},
        ],
        "frozenToleranceSpecs": specs(),
        "dataOrigin": origin,
        "authorityStatus": authority,
        "sourceVersion": str(version),
    }


def ingest_candidate(
    integration: Any,
    connector_id: str,
    payload: dict[str, Any],
    *,
    source_record_id: str | None = None,
    source_version: str | None = None,
) -> dict[str, Any]:
    version = str(source_version or payload.get("sourceVersion") or "1")
    record_id = source_record_id or f"e2e-{connector_id}-{payload.get('workOrderId')}-{version}"
    dataset = integration.ingest_dataset(
        connector_id=connector_id,
        source_record_id=record_id,
        payload=payload,
        source_version=version,
    )
    execution = integration.execute_mapping(
        connector_id,
        mapping_version="v1",
        actor="steward-e2e",
        dataset_ids=[dataset["datasetId"]],
    )
    candidates = [item for item in execution["candidates"] if item["targetKind"] == "WorkOrder"]
    assert candidates, f"未生成 WorkOrder 候选: {execution}"
    return candidates[0]


def seed_promotion_scenario(integration: Any) -> dict[str, str]:
    """场景 1：ERP 先到暂存，PLM 后到补齐并生成 rev-001。"""

    register_connectors(integration)
    save_mappings(integration)
    wo_id = "wo-e2e-promo-001"
    erp = ingest_candidate(
        integration,
        ERP_CONN,
        erp_payload(wo_id, code="WO-E2E-PROMO-001"),
        source_record_id="e2e-promo-erp-1",
    )
    plm = ingest_candidate(
        integration,
        PLM_CONN,
        plm_payload(wo_id),
        source_record_id="e2e-promo-plm-1",
    )
    return {"wo_id": wo_id, "erp": erp["candidateId"], "plm": plm["candidateId"]}


def _seed_baseline(integration: Any, wo_id: str, code: str) -> None:
    erp = ingest_candidate(
        integration,
        ERP_CONN,
        erp_payload(wo_id, code=code),
        source_record_id=f"e2e-{wo_id}-erp-1",
    )
    first = integration.promote_candidate(erp["candidateId"], actor="steward-e2e")
    assert first["outcome"] == "STAGED_INCOMPLETE"
    plm = ingest_candidate(
        integration,
        PLM_CONN,
        plm_payload(wo_id),
        source_record_id=f"e2e-{wo_id}-plm-1",
    )
    second = integration.promote_candidate(plm["candidateId"], actor="steward-e2e")
    assert second["outcome"] == "PROMOTED"
    assert second["object"]["revision"] == "rev-001"


def seed_conflict_scenario(integration: Any) -> dict[str, str]:
    """场景 2：两个既有基线对象，各有一个同版本不同内容的冲突候选。"""

    register_connectors(integration)
    save_mappings(integration)
    keep_id = "wo-e2e-conflict-keep"
    accept_id = "wo-e2e-conflict-accept"
    _seed_baseline(integration, keep_id, "WO-E2E-KEEP-001")
    _seed_baseline(integration, accept_id, "WO-E2E-ACCEPT-001")
    keep = ingest_candidate(
        integration,
        ERP_CONN,
        erp_payload(keep_id, code="WO-E2E-KEEP-001", quantity=999, version="1"),
        source_record_id="e2e-conflict-keep-erp-1",
    )
    accept = ingest_candidate(
        integration,
        ERP_CONN,
        erp_payload(accept_id, code="WO-E2E-ACCEPT-001", quantity=777, version="1"),
        source_record_id="e2e-conflict-accept-erp-1",
    )
    return {
        "keep_id": keep_id,
        "accept_id": accept_id,
        "keep": keep["candidateId"],
        "accept": accept["candidateId"],
    }


def seed_origin_mix_scenario(integration: Any) -> dict[str, str]:
    """场景 3：生产 ERP 已暂存，仿真的 PLM 试图补齐，触发不可强接红线。"""

    register_connectors(integration, erp_origin="production", plm_origin="simulation")
    save_mappings(integration)
    wo_id = "wo-e2e-origin-mix"
    erp = ingest_candidate(
        integration,
        ERP_CONN,
        erp_payload(
            wo_id,
            code="WO-E2E-MIX-001",
            origin="production",
            authority="field_verified",
            version="1",
        ),
        source_record_id="e2e-mix-erp-1",
    )
    first = integration.promote_candidate(erp["candidateId"], actor="steward-e2e")
    assert first["outcome"] == "STAGED_INCOMPLETE"
    plm = ingest_candidate(
        integration,
        PLM_CONN,
        plm_payload(wo_id, origin="simulation", version="1"),
        source_record_id="e2e-mix-plm-1",
    )
    return {"wo_id": wo_id, "plm": plm["candidateId"]}


def seed_layout_scenario(integration: Any) -> dict[str, str]:
    """场景 4：页面加载前已存在一条冲突拼装记录，用于排版与面板联动检查。"""

    from control_plane.assembly import AssemblyPromoteError

    ids = seed_conflict_scenario(integration)
    try:
        integration.promote_candidate(ids["keep"], actor="governance-approver")
    except AssemblyPromoteError:
        pass
    return ids


def open_integrations_candidates(page: Page, base_url: str) -> None:
    page.goto(f"{base_url}/", wait_until="networkidle")
    page.click("#btnWsGovernance")
    page.click('#sidebar .nav-item[data-tab="gov-integrations"]')
    page.wait_for_selector(".gov-integration-tabs")
    page.click('[data-integration-tab="candidates"]')
    page.wait_for_selector("#govIntegrationsRoot h3:has-text('只读候选对象')")
    page.wait_for_selector("#govIntegrationsRoot h3:has-text('多源拼装进度与血缘')")


def switch_identity(page: Page, role: str, display_name: str, actor_id: str) -> None:
    page.select_option("#identitySelect", role)
    page.wait_for_function(
        """([roleText, actor]) => {
          const root = document.getElementById('govIntegrationsRoot');
          return document.getElementById('identitySelect').value === roleText
            && root && root.textContent.includes(actor);
        }""",
        arg=[role, actor_id],
    )
    text = page.locator("#govIntegrationsRoot").inner_text()
    assert f"当前身份：{display_name}" in text


def click_candidate_promote(page: Page) -> None:
    page.once("dialog", lambda dialog: dialog.accept())
    page.click("#btnCandidatePromote")


def assembly_panel(page: Page):
    return page.locator("#govIntegrationsRoot .card").filter(
        has=page.locator("h3", has_text="多源拼装进度与血缘")
    )


def assembly_row(page: Page, wo_id: str):
    return assembly_panel(page).locator("tr", has_text=wo_id)


def candidate_row(page: Page, candidate_id: str):
    return page.locator(f'#govIntegrationsRoot [data-candidate-detail="{candidate_id}"]').locator("xpath=ancestor::tr")