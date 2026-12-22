"""业务对象实例和规范关系生成服务。"""

from __future__ import annotations

from typing import Any

from core.errors import E_CONFIG_INVALID
from core.report import ValidationReport
from core.scenario import validate_scenario

class InstanceRelationService:
    """统一生成业务实例关系，并把关系形成依据交给账本原子写入。"""

    def __init__(
        self,
        *,
        ledger: Any,
        relation_registry: dict[str, Any],
        scenario: dict[str, Any] | None = None,
    ) -> None:
        self.ledger = ledger
        self.relation_registry = relation_registry
        self.scenario = scenario or {}

    def validate_instance_kind(self, kind: str, *, required: bool = False) -> ValidationReport:
        report = ValidationReport()
        requirements = self.scenario.get("objectRequirements", []) if isinstance(self.scenario, dict) else []
        if not requirements:
            return report
        match = next((item for item in requirements if item.get("kind") == kind), None)
        if match is None and required:
            report.add_error(E_CONFIG_INVALID, f"对象类型 {kind!r} 未被当前场景声明", path="$.kind")
        return report

    def relation(
        self,
        *,
        relation_family: str,
        source: dict[str, str],
        target: dict[str, str],
        action: str,
        actor: str,
        source_system: str | None = None,
        source_record_id: str | None = None,
        occurred_at: str | None = None,
        evidence_refs: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """构造带形成凭据的规范关系边。"""
        return {
            "relationFamily": relation_family,
            "source": source,
            "target": target,
            "provenance": {
                "action": action,
                "actor": actor,
                "sourceSystem": source_system,
                "sourceRecordId": source_record_id,
                "occurredAt": occurred_at,
                "evidenceRefs": evidence_refs or [],
            },
        }

    def record_instance(
        self,
        *,
        obj: dict[str, Any],
        actor: str,
        action: str,
        relations: list[dict[str, Any]] | None = None,
        outbox_event: dict[str, Any] | None = None,
        site_config: dict[str, Any] | None = None,
    ) -> ValidationReport:
        """校验场景对象需求并通过账本原子写入实例、关系、事件和审计。"""
        report = self.validate_instance_kind(str(obj.get("kind") or ""), required=True)
        if not report.passed:
            return report
        return self.ledger.upsert_cdm_object_and_outbox(
            obj=obj,
            actor=actor,
            action=action,
            canonical_edges=relations,
            relation_registry=self.relation_registry if relations else None,
            outbox_event=outbox_event,
            site_config=site_config,
        )

    def validate_required_scenario(self) -> ValidationReport:
        """验证当前场景本身可被实例服务使用。"""
        return validate_scenario(self.scenario)
