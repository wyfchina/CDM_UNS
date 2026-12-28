"""账本 schema 统一迁移入口。

- 版本化、按序执行、记录在 ``schema_migrations`` 表；
- 每项迁移在事务内执行，失败回滚且不写入版本记录；
- 业务模块不得再在 import/初始化阶段自行执行 ``ALTER TABLE``。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from ledger.connection import SerializedConnection


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    apply: Callable[[SerializedConnection, Path], None]
    transactional: bool = True


def _column_names(conn: SerializedConnection, table: str) -> set[str]:
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return {str(row[1]) for row in rows}


def _table_exists(conn: SerializedConnection, table: str) -> bool:
    row = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
    return row is not None


def _migrate_base_schema(conn: SerializedConnection, schema_sql_path: Path) -> None:
    """初始化基础账本 schema（幂等，兼容已有旧库）。"""
    conn.executescript(schema_sql_path.read_text(encoding="utf-8"))


def _migrate_pc1_columns(conn: SerializedConnection, _schema_sql_path: Path) -> None:
    """PC-1：补齐变更治理与业务动作表的快照/状态列（仅对已存在的旧表增量追加）。"""

    def add_column(table: str, column: str, ddl: str) -> None:
        if _table_exists(conn, table) and column not in _column_names(conn, table):
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")

    add_column("change_requests", "draft_sha256", "TEXT")
    add_column("change_requests", "draft_snapshot_json", "TEXT")
    add_column("change_requests", "activated_at", "TEXT")
    add_column("change_requests", "activated_by", "TEXT")
    add_column("change_requests", "rollback_backup", "TEXT")
    add_column("change_requests", "rolled_back_at", "TEXT")
    add_column("change_requests", "rolled_back_by", "TEXT")
    add_column("business_action_requests", "status", "TEXT NOT NULL DEFAULT 'SUCCEEDED'")
    add_column("business_action_requests", "error_json", "TEXT")


def _migrate_pc3_integration_execution(conn: SerializedConnection, _schema_sql_path: Path) -> None:
    """PC-3：集成调用状态/重试、数据集幂等身份与同步批次/游标、隔离区、映射执行与候选。"""

    def add_column(table: str, column: str, ddl: str) -> None:
        if _table_exists(conn, table) and column not in _column_names(conn, table):
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")

    conn.execute(
        """CREATE TABLE IF NOT EXISTS integration_calls (
            idempotency_key TEXT PRIMARY KEY, call_id TEXT NOT NULL,
            connector_id TEXT NOT NULL, operation TEXT NOT NULL,
            request_sha256 TEXT NOT NULL, status TEXT NOT NULL,
            attempts INTEGER NOT NULL, request_json TEXT NOT NULL,
            response_json TEXT, mapping_version TEXT NOT NULL,
            environment TEXT NOT NULL, recorded_at TEXT NOT NULL,
            error_message TEXT,
            error_code TEXT, error_category TEXT, retryable INTEGER NOT NULL DEFAULT 0,
            operation_kind TEXT NOT NULL DEFAULT 'read', retry_history_json TEXT,
            actor TEXT, updated_at TEXT, reconciliation_status TEXT)"""
    )
    add_column("integration_calls", "error_code", "TEXT")
    add_column("integration_calls", "error_category", "TEXT")
    add_column("integration_calls", "retryable", "INTEGER NOT NULL DEFAULT 0")
    add_column("integration_calls", "operation_kind", "TEXT NOT NULL DEFAULT 'read'")
    add_column("integration_calls", "retry_history_json", "TEXT")
    add_column("integration_calls", "actor", "TEXT")
    add_column("integration_calls", "updated_at", "TEXT")
    add_column("integration_calls", "reconciliation_status", "TEXT")

    conn.execute(
        """CREATE TABLE IF NOT EXISTS integration_mappings (
            mapping_id TEXT PRIMARY KEY, connector_id TEXT NOT NULL,
            mapping_version TEXT NOT NULL, source_path TEXT NOT NULL,
            target_kind TEXT NOT NULL, target_field TEXT NOT NULL,
            transform_json TEXT NOT NULL, enum_map_json TEXT NOT NULL,
            status TEXT NOT NULL, confirmed_by TEXT, confirmed_at TEXT,
            created_at TEXT NOT NULL)"""
    )
    add_column("integration_mappings", "validation_json", "TEXT")

    conn.execute(
        """CREATE TABLE IF NOT EXISTS integration_datasets (
            dataset_id TEXT PRIMARY KEY, connector_id TEXT NOT NULL,
            source_record_id TEXT NOT NULL, payload_json TEXT NOT NULL,
            received_at TEXT NOT NULL,
            source_version TEXT NOT NULL DEFAULT '1', sync_batch_id TEXT,
            source_cursor TEXT, payload_sha256 TEXT, identity_status TEXT NOT NULL DEFAULT 'ACCEPTED')"""
    )
    add_column("integration_datasets", "source_version", "TEXT NOT NULL DEFAULT '1'")
    add_column("integration_datasets", "sync_batch_id", "TEXT")
    add_column("integration_datasets", "source_cursor", "TEXT")
    add_column("integration_datasets", "payload_sha256", "TEXT")
    add_column("integration_datasets", "identity_status", "TEXT NOT NULL DEFAULT 'ACCEPTED'")
    # 旧库升级时如存在同身份重复数据，保留最早一条以建立唯一约束
    conn.execute(
        """DELETE FROM integration_datasets WHERE rowid NOT IN (
            SELECT MIN(rowid) FROM integration_datasets
            GROUP BY connector_id, source_record_id, source_version)"""
    )
    conn.execute(
        """CREATE UNIQUE INDEX IF NOT EXISTS ux_integration_dataset_identity
           ON integration_datasets(connector_id, source_record_id, source_version)"""
    )

    conn.execute(
        """CREATE TABLE IF NOT EXISTS integration_sync_batches (
            sync_batch_id TEXT PRIMARY KEY, connector_id TEXT NOT NULL,
            operation TEXT, environment TEXT, started_at TEXT NOT NULL,
            finished_at TEXT, status TEXT NOT NULL,
            cursor_before TEXT, cursor_after TEXT,
            records_received INTEGER NOT NULL DEFAULT 0,
            records_created INTEGER NOT NULL DEFAULT 0,
            records_duplicate INTEGER NOT NULL DEFAULT 0,
            records_rejected INTEGER NOT NULL DEFAULT 0,
            error_message TEXT)"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS integration_sync_cursors (
            connector_id TEXT PRIMARY KEY, cursor TEXT, updated_at TEXT NOT NULL,
            last_batch_id TEXT, source_cursor TEXT)"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS integration_quarantine (
            quarantine_id TEXT PRIMARY KEY, connector_id TEXT NOT NULL,
            dataset_id TEXT, mapping_version TEXT, source_record_id TEXT,
            source_version TEXT, stage TEXT NOT NULL, error_code TEXT NOT NULL,
            message TEXT NOT NULL, payload_json TEXT,
            status TEXT NOT NULL DEFAULT 'OPEN', created_at TEXT NOT NULL,
            resolved_at TEXT, resolved_by TEXT, resolution_note TEXT,
            UNIQUE(dataset_id, mapping_version, error_code))"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS integration_mapping_executions (
            execution_id TEXT PRIMARY KEY, connector_id TEXT NOT NULL,
            mapping_version TEXT NOT NULL, executed_by TEXT NOT NULL,
            executed_at TEXT NOT NULL, status TEXT NOT NULL,
            dataset_count INTEGER NOT NULL DEFAULT 0,
            candidate_count INTEGER NOT NULL DEFAULT 0,
            quarantined_count INTEGER NOT NULL DEFAULT 0,
            result_json TEXT NOT NULL)"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS integration_candidates (
            candidate_id TEXT PRIMARY KEY, connector_id TEXT NOT NULL,
            mapping_version TEXT NOT NULL, dataset_id TEXT NOT NULL,
            source_record_id TEXT, source_version TEXT,
            target_kind TEXT NOT NULL, target_id TEXT NOT NULL,
            candidate_json TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'READ_ONLY_CANDIDATE',
            data_origin TEXT, authority_status TEXT, validation_json TEXT,
            created_at TEXT NOT NULL, promoted_at TEXT, promoted_by TEXT,
            official_revision TEXT,
            UNIQUE(connector_id, mapping_version, dataset_id, target_kind))"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS integration_call_reconciliations (
            reconciliation_id TEXT PRIMARY KEY, call_id TEXT NOT NULL,
            idempotency_key TEXT NOT NULL, action TEXT NOT NULL,
            actor TEXT NOT NULL, previous_status TEXT NOT NULL,
            new_status TEXT NOT NULL, note TEXT, response_json TEXT,
            recorded_at TEXT NOT NULL)"""
    )
    conn.execute("CREATE INDEX IF NOT EXISTS ix_integration_calls_status ON integration_calls(status)")
    conn.execute("CREATE INDEX IF NOT EXISTS ix_integration_calls_connector ON integration_calls(connector_id)")


def _migrate_pc4_closed_loop(conn: SerializedConnection, _schema_sql_path: Path) -> None:
    """PC-4：闭环运行/步骤状态与物料消耗形成凭据列。"""

    def add_column(table: str, column: str, ddl: str) -> None:
        if _table_exists(conn, table) and column not in _column_names(conn, table):
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")

    conn.execute(
        """CREATE TABLE IF NOT EXISTS closed_loop_runs (
            run_id TEXT PRIMARY KEY, idempotency_key TEXT NOT NULL UNIQUE,
            request_sha256 TEXT NOT NULL, scenario_id TEXT NOT NULL,
            environment TEXT NOT NULL, work_order_id TEXT, product_sn_id TEXT,
            status TEXT NOT NULL, result_json TEXT NOT NULL,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL)"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS closed_loop_steps (
            step_id TEXT PRIMARY KEY, run_id TEXT NOT NULL,
            step_name TEXT NOT NULL, sequence_no INTEGER NOT NULL,
            idempotency_key TEXT NOT NULL UNIQUE, status TEXT NOT NULL,
            external_call_id TEXT, action_id TEXT, result_json TEXT,
            error_code TEXT, error_category TEXT,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
            UNIQUE(run_id, step_name))"""
    )
    add_column("material_consumptions", "source_system", "TEXT")
    add_column("material_consumptions", "source_record_id", "TEXT")
    add_column("material_consumptions", "source_version", "TEXT")
    add_column("material_consumptions", "external_call_id", "TEXT")
    add_column("material_consumptions", "action_id", "TEXT")
    add_column("material_consumptions", "recorded_at", "TEXT")
    conn.execute(
        """CREATE TABLE IF NOT EXISTS closed_loop_async_events (
            event_id TEXT PRIMARY KEY, consumer_group TEXT NOT NULL,
            event_type TEXT, topic TEXT, source_system TEXT,
            source_record_id TEXT, source_version TEXT, product_sn_id TEXT,
            occurred_at TEXT, received_at TEXT, status TEXT NOT NULL,
            payload_json TEXT, result_json TEXT, recorded_at TEXT NOT NULL)"""
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS ix_closed_loop_steps_run ON closed_loop_steps(run_id, sequence_no)"
    )


def _migrate_pc5_security_ops(conn: SerializedConnection, _schema_sql_path: Path) -> None:
    """PC-5：连接器凭据加密存储表（仅存密文与元数据，不存明文）。"""
    conn.execute(
        """CREATE TABLE IF NOT EXISTS connector_credentials (
            credential_id TEXT PRIMARY KEY,
            connector_id TEXT NOT NULL,
            system_kind TEXT,
            credential_type TEXT NOT NULL DEFAULT 'api_key',
            label TEXT,
            ciphertext TEXT NOT NULL,
            key_fingerprint TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'ACTIVE',
            expires_at TEXT,
            created_by TEXT,
            created_at TEXT NOT NULL,
            updated_by TEXT,
            updated_at TEXT NOT NULL,
            revoked_by TEXT,
            revoked_at TEXT,
            last_resolved_at TEXT)"""
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS ix_connector_credentials_connector ON connector_credentials(connector_id)"
    )


def _migrate_pc6_lot_impact(conn: SerializedConnection, _schema_sql_path: Path) -> None:
    """PC-6：第二场景（物料批次影响分析）局部适配器状态/评估/缺口表。

    仅保存场景局部状态与评估投影，不修改核心 CDM 对象表、规范关系或首场景表。
    """
    conn.execute(
        """CREATE TABLE IF NOT EXISTS lot_impact_lot_states (
            lot_id TEXT PRIMARY KEY,
            status TEXT NOT NULL CHECK (status IN ('AVAILABLE','HOLD','BLOCKED','QUARANTINED','RELEASED','SCRAPPED')),
            status_revision INTEGER NOT NULL DEFAULT 1,
            source_system TEXT,
            source_record_id TEXT,
            source_version TEXT,
            last_event_id TEXT,
            reason TEXT,
            updated_by TEXT,
            updated_at TEXT NOT NULL)"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS lot_impact_assessments (
            assessment_id TEXT PRIMARY KEY,
            lot_id TEXT NOT NULL,
            revision INTEGER NOT NULL,
            scenario_id TEXT NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('OPEN','ASSESSED','CONTAINED','CLOSED')),
            source_key TEXT,
            trigger_event_id TEXT,
            lot_status TEXT,
            impact_scope_complete INTEGER NOT NULL DEFAULT 0,
            result_json TEXT NOT NULL,
            gaps_json TEXT NOT NULL DEFAULT '[]',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            assessed_at TEXT,
            contained_at TEXT,
            closed_at TEXT,
            UNIQUE(lot_id, revision))"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS lot_impact_findings (
            finding_id TEXT PRIMARY KEY,
            lot_id TEXT NOT NULL,
            finding_code TEXT NOT NULL,
            entity_kind TEXT NOT NULL,
            entity_id TEXT NOT NULL,
            message TEXT NOT NULL,
            details_json TEXT,
            created_at TEXT NOT NULL,
            UNIQUE(lot_id, finding_code, entity_kind, entity_id))"""
    )
    conn.execute("CREATE INDEX IF NOT EXISTS ix_lot_impact_assessments_lot ON lot_impact_assessments(lot_id, revision DESC)")
    conn.execute("CREATE INDEX IF NOT EXISTS ix_lot_impact_findings_lot ON lot_impact_findings(lot_id)")


def _migrate_multi_source_field_assembly(conn: SerializedConnection, _schema_sql_path: Path) -> None:
    """v0.6：多源字段拼装贡献、对象拼装状态与修订字段级血缘。"""
    conn.execute(
        """CREATE TABLE IF NOT EXISTS object_field_contributions (
            contribution_id TEXT PRIMARY KEY,
            target_kind TEXT NOT NULL,
            target_id TEXT NOT NULL,
            group_id TEXT NOT NULL,
            source_system TEXT NOT NULL,
            connector_id TEXT,
            candidate_id TEXT,
            dataset_id TEXT,
            source_record_id TEXT NOT NULL,
            source_version TEXT NOT NULL,
            data_origin TEXT NOT NULL CHECK (data_origin IN ('production', 'synthetic_demo', 'simulation')),
            authority_status TEXT NOT NULL CHECK (authority_status IN ('approved', 'field_verified', 'candidate_not_approved')),
            origin_mode TEXT NOT NULL DEFAULT 'INBOUND_CONTRIBUTION'
                CHECK (origin_mode IN ('INBOUND_CONTRIBUTION', 'EXISTING_OFFICIAL_BASELINE')),
            fields_json TEXT NOT NULL,
            content_sha256 TEXT NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('ACTIVE', 'SUPERSEDED', 'CONFLICTED', 'REJECTED')),
            observed_at TEXT NOT NULL,
            recorded_at TEXT NOT NULL,
            recorded_by TEXT NOT NULL,
            CHECK (
                (origin_mode = 'INBOUND_CONTRIBUTION' AND connector_id IS NOT NULL AND candidate_id IS NOT NULL AND dataset_id IS NOT NULL)
                OR (origin_mode = 'EXISTING_OFFICIAL_BASELINE' AND connector_id IS NULL AND candidate_id IS NULL AND dataset_id IS NULL)
            )
        )"""
    )
    conn.execute(
        """CREATE INDEX IF NOT EXISTS ix_ofc_target_group_status
           ON object_field_contributions(target_kind, target_id, group_id, status)"""
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS ix_ofc_candidate ON object_field_contributions(candidate_id)"
    )
    conn.execute(
        """CREATE UNIQUE INDEX IF NOT EXISTS ux_ofc_active_group
           ON object_field_contributions(target_kind, target_id, group_id)
           WHERE status = 'ACTIVE'"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS object_assembly_states (
            target_kind TEXT NOT NULL,
            target_id TEXT NOT NULL,
            assembly_mode TEXT NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('INCOMPLETE', 'PROMOTED', 'CONFLICTED')),
            present_groups_json TEXT NOT NULL DEFAULT '[]',
            missing_required_groups_json TEXT NOT NULL DEFAULT '[]',
            active_contributions_json TEXT NOT NULL DEFAULT '{}',
            conflict_quarantine_id TEXT,
            conflict_reason TEXT,
            last_promoted_revision TEXT,
            provenance_sha256 TEXT,
            updated_at TEXT NOT NULL,
            updated_by TEXT NOT NULL,
            PRIMARY KEY (target_kind, target_id),
            CHECK (
                (status = 'CONFLICTED' AND conflict_quarantine_id IS NOT NULL)
                OR (status <> 'CONFLICTED' AND conflict_quarantine_id IS NULL)
            )
        )"""
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS ix_oas_status ON object_assembly_states(status, updated_at DESC)"
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS object_revision_provenance (
            target_kind TEXT NOT NULL,
            target_id TEXT NOT NULL,
            revision TEXT NOT NULL,
            assembly_mode TEXT NOT NULL,
            field_provenance_json TEXT NOT NULL,
            group_hashes_json TEXT NOT NULL,
            computed_fields_json TEXT NOT NULL DEFAULT '{}',
            computed_provenance_json TEXT NOT NULL DEFAULT '{}',
            contribution_ids_json TEXT NOT NULL DEFAULT '[]',
            source_action TEXT NOT NULL,
            recorded_by TEXT NOT NULL,
            recorded_at TEXT NOT NULL,
            PRIMARY KEY (target_kind, target_id, revision)
        )"""
    )


def _migrate_w3_external_id_maps(conn: SerializedConnection, _schema_sql_path: Path) -> None:
    """v8：Wave 3 ExternalIdMap 持久化表（外部编号与内部冻结目标修订映射）。"""
    conn.execute(
        """CREATE TABLE IF NOT EXISTS external_id_maps (
            map_id TEXT PRIMARY KEY,
            external_system TEXT NOT NULL,
            external_id TEXT NOT NULL,
            external_version TEXT NOT NULL DEFAULT '',
            mapping_ref TEXT,
            target_kind TEXT NOT NULL,
            target_id TEXT NOT NULL,
            target_revision TEXT NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('ACTIVE', 'DEPRECATED')),
            recorded_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE (external_system, external_id, external_version)
        )"""
    )
    conn.execute(
        """CREATE INDEX IF NOT EXISTS ix_external_id_maps_target
           ON external_id_maps(target_kind, target_id, target_revision)"""
    )


MIGRATIONS: tuple[Migration, ...] = (
    Migration(1, "base_schema", _migrate_base_schema, transactional=False),
    Migration(2, "pc1_consistency_columns", _migrate_pc1_columns),
    Migration(3, "pc3_integration_execution", _migrate_pc3_integration_execution),
    Migration(4, "pc4_closed_loop_execution", _migrate_pc4_closed_loop),
    Migration(5, "pc5_security_ops", _migrate_pc5_security_ops),
    Migration(6, "pc6_lot_impact", _migrate_pc6_lot_impact),
    Migration(7, "pc7_multi_source_field_assembly", _migrate_multi_source_field_assembly),
    Migration(8, "w3_external_id_maps", _migrate_w3_external_id_maps),
)


def apply_migrations(conn: SerializedConnection, schema_sql_path: Path) -> list[int]:
    """按版本号顺序应用尚未执行的迁移，返回本次新应用的版本列表。"""
    conn.execute(
        """CREATE TABLE IF NOT EXISTS schema_migrations (
            version INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            applied_at TEXT NOT NULL
        )"""
    )
    applied = {int(row[0]) for row in conn.execute("SELECT version FROM schema_migrations").fetchall()}
    newly_applied: list[int] = []
    for migration in sorted(MIGRATIONS, key=lambda item: item.version):
        if migration.version in applied:
            continue
        if migration.transactional:
            with conn:
                migration.apply(conn, schema_sql_path)
                conn.execute(
                    "INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
                    (migration.version, migration.name, _utc_now()),
                )
        else:
            migration.apply(conn, schema_sql_path)
            with conn:
                conn.execute(
                    "INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
                    (migration.version, migration.name, _utc_now()),
                )
        newly_applied.append(migration.version)
    return newly_applied


def list_applied_migrations(conn: Any) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT version, name, applied_at FROM schema_migrations ORDER BY version ASC").fetchall()
    return [{"version": int(r[0]), "name": r[1], "appliedAt": r[2]} for r in rows]