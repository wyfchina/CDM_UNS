"""第六阶段变更单、影响分析和受控生效服务（PC-1：草稿快照哈希与完整审计）。"""

from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any, Callable

from ledger.audit import canonical_json, write_audit_record
from ledger.store import UnifiedLedgerStore, utc_now_rfc3339


class ChangeGovernanceService:
    def __init__(self, ledger: UnifiedLedgerStore, *, environment: str, config_version: str,
                 get_current_config: Callable[[], dict[str, Any]], get_draft: Callable[[], dict[str, Any] | None],
                 publish_draft: Callable[[], dict[str, Any]], rollback_config: Callable[[str], dict[str, Any]] | None = None) -> None:
        self.ledger = ledger
        self.environment = environment
        self.config_version = config_version
        self.get_current_config = get_current_config
        self.get_draft = get_draft
        self.publish_draft = publish_draft
        self.rollback_config = rollback_config
        self.ledger.conn.execute(
            """CREATE TABLE IF NOT EXISTS change_requests (
                change_id TEXT PRIMARY KEY, title TEXT NOT NULL, description TEXT NOT NULL,
                requested_by TEXT NOT NULL, status TEXT NOT NULL, target_version TEXT NOT NULL,
                effective_from TEXT, payload_json TEXT NOT NULL, impact_json TEXT NOT NULL,
                approved_by TEXT, approved_at TEXT, applied_at TEXT, created_at TEXT NOT NULL,
                approval_role TEXT, compatibility_json TEXT NOT NULL DEFAULT '{}',
                rollback_backup TEXT, draft_sha256 TEXT, draft_snapshot_json TEXT,
                activated_at TEXT, activated_by TEXT, rolled_back_at TEXT, rolled_back_by TEXT)"""
        )

    def _impact(self, base: dict[str, Any], draft: dict[str, Any] | None) -> dict[str, Any]:
        if draft is None:
            return {"hasDraft": False, "affectedSections": [], "riskLevel": "NONE", "items": []}
        sections = ["assetConnections", "pointBindings", "assetRoleMappings", "edgeConditions", "governancePolicies", "deviceProfiles"]
        items: list[dict[str, Any]] = []
        for section in sections:
            before, after = base.get(section, []), draft.get(section, [])
            if before != after:
                items.append({"section": section, "beforeCount": len(before) if isinstance(before, list) else 1, "afterCount": len(after) if isinstance(after, list) else 1})
        risk = "HIGH" if any(x["section"] in ("governancePolicies", "assetConnections") for x in items) else "MEDIUM" if items else "LOW"
        graph = []
        for item in items:
            section = item["section"]
            targets = {"assetConnections": ["pointBindings", "assetRoleMappings"], "pointBindings": ["edgeConditions", "OperationExecution"], "governancePolicies": ["QualityGateRelease", "Nonconformance"], "deviceProfiles": ["assetConnections"]}.get(section, [])
            graph.append({"source": section, "targets": targets})
        compatibility = self._compatibility(base, draft)
        return {"hasDraft": True, "affectedSections": [x["section"] for x in items], "riskLevel": risk, "items": items,
                "dependencyGraph": graph, "compatibility": compatibility,
                "checks": ["在制工单需重新确认连接和规则", "历史事实继续引用原版本", "发布前执行站点配置校验"]}

    def _compatibility(self, base: dict[str, Any], draft: dict[str, Any] | None) -> dict[str, Any]:
        if draft is None:
            return {"passed": True, "issues": []}
        issues = []
        base_topics = set(base.get("topicContracts", {}).keys())
        draft_topics = set(draft.get("topicContracts", {}).keys())
        removed = sorted(base_topics - draft_topics)
        if removed:
            issues.append({"code": "E_TOPIC_CONTRACT_REMOVED", "items": removed})
        if draft.get("environment") == "prod" and base.get("environment") != "prod":
            issues.append({"code": "E_PROD_DIRECT_CHANGE", "message": "生产环境不能直接从非生产草稿切换"})
        return {"passed": not issues, "issues": issues}

    def _draft_hash(self) -> tuple[str, dict[str, Any] | None]:
        draft = self.get_draft()
        return hashlib.sha256(canonical_json(draft).encode("utf-8")).hexdigest(), draft

    def _mark_stale(self, current: dict[str, Any], *, actor: str, attempted_action: str) -> None:
        now = utc_now_rfc3339()
        next_state = {**current, "status": "STALE", "staleAt": now, "staleReason": f"draft hash mismatch before {attempted_action}"}
        with self.ledger.conn:
            self.ledger.conn.execute("UPDATE change_requests SET status='STALE' WHERE change_id=?", (current["changeId"],))
            write_audit_record(
                self.ledger.conn, tx_id=f"tx-{uuid.uuid4().hex[:12]}", action="CHANGE_REQUEST_STALE",
                actor=actor, target_kind="ChangeRequest", target_id=current["changeId"],
                target_revision=current["targetVersion"], before_state=current, after_state=next_state, recorded_at=now,
            )

    def _verify_snapshot_current(self, current: dict[str, Any], *, actor: str, attempted_action: str) -> None:
        current_hash, _ = self._draft_hash()
        if current.get("draftSha256") != current_hash:
            self._mark_stale(current, actor=actor, attempted_action=attempted_action)
            raise ValueError(
                f"变更单 {current['changeId']} 关联草稿已变化（状态置为 STALE），需重新创建变更单并审批"
            )

    def create(self, *, title: str, description: str, requested_by: str, target_version: str | None = None) -> dict[str, Any]:
        change_id = f"chg-{uuid.uuid4().hex[:12]}"
        now = utc_now_rfc3339()
        draft_sha256, draft = self._draft_hash()
        impact = self._impact(self.get_current_config(), draft)
        payload = draft or {}
        compatibility = impact.get("compatibility", {"passed": True, "issues": []})
        record = {"changeId": change_id, "title": title, "description": description, "requestedBy": requested_by,
                  "status": "SUBMITTED", "targetVersion": target_version or f"{self.config_version}-change",
                  "effectiveFrom": None, "impact": impact, "compatibility": compatibility, "approvalRole": "governance-approver",
                  "draftSha256": draft_sha256, "createdAt": now}
        with self.ledger.conn:
            self.ledger.conn.execute(
                "INSERT INTO change_requests (change_id,title,description,requested_by,status,target_version,effective_from,payload_json,impact_json,approved_by,approved_at,applied_at,created_at,approval_role,compatibility_json,rollback_backup,draft_sha256,draft_snapshot_json,activated_at,activated_by,rolled_back_at,rolled_back_by) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (change_id, title, description, requested_by, "SUBMITTED", record["targetVersion"], None,
                 json.dumps(payload, ensure_ascii=False), json.dumps(impact, ensure_ascii=False), None, None, None, now,
                 "governance-approver", json.dumps(compatibility, ensure_ascii=False), None, draft_sha256,
                 json.dumps(draft, ensure_ascii=False), None, None, None, None),
            )
            write_audit_record(self.ledger.conn, tx_id=f"tx-{uuid.uuid4().hex[:12]}", action="CREATE_CHANGE_REQUEST", actor=requested_by,
                               target_kind="ChangeRequest", target_id=change_id, target_revision=record["targetVersion"], before_state=None, after_state=record, recorded_at=now)
        return record

    def list(self) -> list[dict[str, Any]]:
        rows = self.ledger.conn.execute("SELECT * FROM change_requests ORDER BY created_at DESC").fetchall()
        return [self._row(r) for r in rows]

    def get(self, change_id: str) -> dict[str, Any]:
        row = self.ledger.conn.execute("SELECT * FROM change_requests WHERE change_id=?", (change_id,)).fetchone()
        if row is None:
            raise KeyError(change_id)
        return self._row(row)

    def approve(self, change_id: str, *, actor: str, effective_from: str | None = None, role: str = "governance-approver") -> dict[str, Any]:
        current = self.get(change_id)
        if current["status"] != "SUBMITTED":
            raise ValueError("只有 SUBMITTED 变更单可以审批")
        if role != current.get("approvalRole", "governance-approver"):
            raise ValueError("审批角色不符合变更单要求")
        if not current.get("compatibility", {}).get("passed", True):
            raise ValueError("变更未通过契约兼容性门禁")
        now = utc_now_rfc3339()
        with self.ledger.conn:
            self.ledger.conn.execute("UPDATE change_requests SET status='APPROVED', approved_by=?, approved_at=?, effective_from=?, approval_role=? WHERE change_id=?", (actor, now, effective_from, role, change_id))
            write_audit_record(self.ledger.conn, tx_id=f"tx-{uuid.uuid4().hex[:12]}", action="APPROVE_CHANGE_REQUEST", actor=actor, target_kind="ChangeRequest", target_id=change_id, target_revision=current["targetVersion"], before_state=current, after_state={**current, "status": "APPROVED", "approvedBy": actor, "approvedAt": now, "draftSha256": current.get("draftSha256")}, recorded_at=now)
        return self.get(change_id)

    def apply(self, change_id: str, *, actor: str) -> dict[str, Any]:
        current = self.get(change_id)
        if current["status"] != "APPROVED":
            raise ValueError("只有 APPROVED 变更单可以生效")
        self._verify_snapshot_current(current, actor=actor, attempted_action="apply")
        if current.get("effectiveFrom") and current["effectiveFrom"] > utc_now_rfc3339():
            now = utc_now_rfc3339()
            with self.ledger.conn:
                self.ledger.conn.execute("UPDATE change_requests SET status='SCHEDULED' WHERE change_id=?", (change_id,))
                write_audit_record(
                    self.ledger.conn, tx_id=f"tx-{uuid.uuid4().hex[:12]}", action="SCHEDULE_CHANGE_REQUEST",
                    actor=actor, target_kind="ChangeRequest", target_id=change_id,
                    target_revision=current["targetVersion"], before_state=current,
                    after_state={**current, "status": "SCHEDULED", "scheduledAt": now}, recorded_at=now,
                )
            return self.get(change_id)
        result = self.publish_draft()
        if not result.get("published"):
            raise ValueError(result.get("error") or "配置草稿发布失败")
        now = utc_now_rfc3339()
        with self.ledger.conn:
            self.ledger.conn.execute("UPDATE change_requests SET status='EFFECTIVE', applied_at=? WHERE change_id=?", (now, change_id))
            write_audit_record(self.ledger.conn, tx_id=f"tx-{uuid.uuid4().hex[:12]}", action="APPLY_CHANGE_REQUEST", actor=actor, target_kind="ChangeRequest", target_id=change_id, target_revision=current["targetVersion"], before_state=current, after_state={**current, "status": "EFFECTIVE", "appliedAt": now, "draftSha256": current.get("draftSha256")}, recorded_at=now)
        return {**self.get(change_id), "publishResult": result}

    def activate(self, change_id: str, *, actor: str) -> dict[str, Any]:
        current = self.get(change_id)
        if current["status"] != "SCHEDULED":
            raise ValueError("只有 SCHEDULED 变更单可以激活")
        self._verify_snapshot_current(current, actor=actor, attempted_action="activate")
        before_config_version = self.get_current_config().get("configVersion")
        result = self.publish_draft()
        if not result.get("published"):
            raise ValueError("定时变更生效失败")
        now = utc_now_rfc3339()
        after_state = {**current, "status": "EFFECTIVE", "appliedAt": now, "activatedAt": now, "activatedBy": actor,
                       "configVersionBefore": before_config_version,
                       "configVersionAfter": self.get_current_config().get("configVersion"),
                       "publishSummary": {"published": True, "backupCount": len(result.get("backups", []))}}
        with self.ledger.conn:
            self.ledger.conn.execute(
                "UPDATE change_requests SET status='EFFECTIVE', applied_at=?, activated_at=?, activated_by=? WHERE change_id=?",
                (now, now, actor, change_id),
            )
            write_audit_record(self.ledger.conn, tx_id=f"tx-{uuid.uuid4().hex[:12]}", action="ACTIVATE_CHANGE_REQUEST",
                               actor=actor, target_kind="ChangeRequest", target_id=change_id,
                               target_revision=current["targetVersion"], before_state=current,
                               after_state=after_state, recorded_at=now)
        return {**self.get(change_id), "publishResult": result}

    def rollback(self, change_id: str, *, actor: str, backup_name: str) -> dict[str, Any]:
        current = self.get(change_id)
        if current["status"] != "EFFECTIVE" or self.rollback_config is None:
            raise ValueError("只有已生效变更且存在回滚服务时才能回滚")
        config_version_before = self.get_current_config().get("configVersion")
        result = self.rollback_config(backup_name)
        if not result.get("rolledBack"):
            raise ValueError("回滚失败")
        now = utc_now_rfc3339()
        after_state = {**current, "status": "ROLLED_BACK", "rollbackBackup": backup_name,
                       "rolledBackAt": now, "rolledBackBy": actor,
                       "configVersionBefore": config_version_before,
                       "configVersionAfter": self.get_current_config().get("configVersion")}
        with self.ledger.conn:
            self.ledger.conn.execute(
                "UPDATE change_requests SET status='ROLLED_BACK', rollback_backup=?, rolled_back_at=?, rolled_back_by=? WHERE change_id=?",
                (backup_name, now, actor, change_id),
            )
            write_audit_record(self.ledger.conn, tx_id=f"tx-{uuid.uuid4().hex[:12]}", action="ROLLBACK_CHANGE_REQUEST",
                               actor=actor, target_kind="ChangeRequest", target_id=change_id,
                               target_revision=current["targetVersion"], before_state=current,
                               after_state=after_state, recorded_at=now)
        return {**self.get(change_id), "rollbackResult": result, "rolledBackAt": now}

    def _row(self, row: Any) -> dict[str, Any]:
        return {"changeId": row["change_id"], "title": row["title"], "description": row["description"],
                "requestedBy": row["requested_by"], "status": row["status"], "targetVersion": row["target_version"],
                "effectiveFrom": row["effective_from"], "impact": json.loads(row["impact_json"]),
                "compatibility": json.loads(row["compatibility_json"] or "{}"), "approvalRole": row["approval_role"],
                "approvedBy": row["approved_by"], "approvedAt": row["approved_at"], "appliedAt": row["applied_at"],
                "createdAt": row["created_at"], "rollbackBackup": row["rollback_backup"],
                "draftSha256": row["draft_sha256"], "activatedAt": row["activated_at"], "activatedBy": row["activated_by"],
                "rolledBackAt": row["rolled_back_at"], "rolledBackBy": row["rolled_back_by"]}