"""统一关系型账本存储与事务门禁（Outbox + Inbox + Checkpoint + 审计 + 质量包）。"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sqlite3
from typing import Any
import uuid

from core.envelope import validate_cloudevent_envelope
from core.errors import (
    E_EXTERNAL_ID_MAP_CONFLICT,
    E_EXTERNAL_ID_MAP_INVALID,
    E_ID_MISSING,
    E_NOT_FOUND,
    E_QUALITY_OPEN_NCR_BLOCKED,
    E_REV_STALE_REVISION,
)
from core.governance import validate_governance
from core.identity import DYNAMIC_REVISION_ALIASES, compare_revisions, validate_identity
from core.relations import validate_canonical_relation_batch
from core.report import ValidationReport
from core.uns_rules import parse_and_validate_topic, validate_topic_contract
from ledger.audit import canonical_json, verify_audit_chain, write_audit_record
from ledger.connection import SerializedConnection
from ledger.migrations import apply_migrations


def utc_now_rfc3339() -> str:
    """生成带 Z 时区的 RFC 3339 当前时间戳。"""
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


_EXTERNAL_ID_MAP_STATUSES: frozenset[str] = frozenset({"ACTIVE", "DEPRECATED"})
_EXTERNAL_MAP_KIND_PATTERN = re.compile(r"^[A-Z][A-Za-z0-9]{1,63}$")


def _is_non_empty_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _has_control_or_surrounding_whitespace(value: str) -> bool:
    return any(ord(char) < 0x20 or ord(char) == 0x7F for char in value) or value != value.strip()


def _validate_external_id_map_target_ref(
    target_ref: Any,
    *,
    path: str,
    report: ValidationReport,
) -> bool:
    if not isinstance(target_ref, dict):
        report.add_error(
            E_EXTERNAL_ID_MAP_INVALID,
            "targetRef 必须是对象 {kind, id, revision}",
            path=path,
        )
        return False
    valid = True
    for field in ("kind", "id", "revision"):
        value = target_ref.get(field)
        field_path = f"{path}.{field}"
        if not _is_non_empty_str(value):
            report.add_error(
                E_EXTERNAL_ID_MAP_INVALID,
                f"targetRef 缺少或用非法字段 {field}",
                path=field_path,
            )
            valid = False
        elif _has_control_or_surrounding_whitespace(value):
            report.add_error(
                E_EXTERNAL_ID_MAP_INVALID,
                f"targetRef.{field} 不允许包含控制字符或首尾空白",
                path=field_path,
            )
            valid = False
    kind = target_ref.get("kind")
    if _is_non_empty_str(kind) and _EXTERNAL_MAP_KIND_PATTERN.fullmatch(kind) is None:
        report.add_error(
            E_EXTERNAL_ID_MAP_INVALID,
            f"targetRef.kind 必须符合大写开头的类型编码规范，实际为 {kind!r}",
            path=f"{path}.kind",
        )
        valid = False
    revision = target_ref.get("revision")
    if _is_non_empty_str(revision) and revision.strip().lower() in DYNAMIC_REVISION_ALIASES:
        report.add_error(
            E_EXTERNAL_ID_MAP_INVALID,
            f"targetRef.revision 禁止使用动态修订别名 {revision!r}，必须冻结为具体版本",
            path=f"{path}.revision",
        )
        valid = False
    return valid


def _validate_external_id_map_record(
    record: dict[str, Any],
    *,
    path: str = "$.map",
) -> ValidationReport:
    """校验单条外部编号映射记录（与 anchor_bundle 原校验等价，且不反向依赖控制面）。"""
    report = ValidationReport()
    if not isinstance(record, dict):
        report.add_error(
            E_EXTERNAL_ID_MAP_INVALID,
            "外部编号映射记录必须是 JSON 对象（dict）",
            path=path,
        )
        return report

    for field in ("externalSystem", "externalId"):
        if not _is_non_empty_str(record.get(field)):
            report.add_error(
                E_EXTERNAL_ID_MAP_INVALID,
                f"{field} 必须是非空字符串",
                path=f"{path}.{field}",
            )

    has_version = "externalVersion" in record and record.get("externalVersion") is not None
    if has_version and not _is_non_empty_str(record.get("externalVersion")):
        report.add_error(
            E_EXTERNAL_ID_MAP_INVALID,
            "externalVersion 存在时必须是非空字符串",
            path=f"{path}.externalVersion",
        )

    mapping_value = record.get("mappingRef")
    if has_version and not _is_non_empty_str(mapping_value):
        report.add_error(
            E_EXTERNAL_ID_MAP_INVALID,
            "存在 externalVersion 时必须提供非空 mappingRef，防止外部版本与内部修订混淆",
            path=f"{path}.mappingRef",
        )
    elif "mappingRef" in record and record.get("mappingRef") is not None and not _is_non_empty_str(mapping_value):
        report.add_error(
            E_EXTERNAL_ID_MAP_INVALID,
            "mappingRef 必须是非空字符串",
            path=f"{path}.mappingRef",
        )

    status = record.get("status")
    if status not in _EXTERNAL_ID_MAP_STATUSES:
        report.add_error(
            E_EXTERNAL_ID_MAP_INVALID,
            f"status 仅允许 ACTIVE 或 DEPRECATED，实际为 {status!r}",
            path=f"{path}.status",
        )

    _validate_external_id_map_target_ref(
        record.get("targetRef"),
        path=f"{path}.targetRef",
        report=report,
    )
    return report


def _external_id_map_record_from_row(row: Any) -> dict[str, Any]:
    """将 external_id_maps 行转换为规范 camelCase 映射记录。"""
    record: dict[str, Any] = {
        "externalSystem": row["external_system"],
        "externalId": row["external_id"],
        "targetRef": {
            "kind": row["target_kind"],
            "id": row["target_id"],
            "revision": row["target_revision"],
        },
        "status": row["status"],
    }
    if row["external_version"]:
        record["externalVersion"] = row["external_version"]
    if row["mapping_ref"] is not None:
        record["mappingRef"] = row["mapping_ref"]
    return record


class UnifiedLedgerStore:
    """单统一关系数据库封装，确保业务事实、规范关系、Outbox 与审计同事务原子提交。

    PC-1 基线约束（ADR 0002 B3/B4）：
    - 底层连接以 autocommit 模式打开，经 ``SerializedConnection`` 代理提供单写者串行语义；
    - 文件库启用 WAL 与 ``busy_timeout``；
    - schema 只经 ``ledger.migrations`` 的版本化入口演进。
    """

    def __init__(self, db_path: Path | str, schema_sql_path: Path | None = None) -> None:
        self.db_path = str(db_path)
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        raw_conn = sqlite3.connect(self.db_path, check_same_thread=False, isolation_level=None)
        raw_conn.row_factory = sqlite3.Row
        raw_conn.execute("PRAGMA foreign_keys = ON")
        raw_conn.execute("PRAGMA busy_timeout = 5000")
        if self.db_path != ":memory:":
            raw_conn.execute("PRAGMA journal_mode = WAL")
            raw_conn.execute("PRAGMA synchronous = NORMAL")
        self.conn = SerializedConnection(raw_conn)

        sql_path = schema_sql_path or (Path(__file__).resolve().parent / "schema.sql")
        self.applied_migrations = apply_migrations(self.conn, sql_path)

    def transaction(self) -> SerializedConnection:
        """返回可作 ``with`` 上下文使用的串行事务连接（支持嵌套保存点）。"""
        return self.conn

    def close(self) -> None:
        """关闭数据库连接。"""
        self.conn.close()

    def record_issue(
        self,
        *,
        test_rule_code: str,
        error_code: str,
        summary: str,
        payload: dict[str, Any],
        topic: str | None = None,
        event_id: str | None = None,
    ) -> str:
        """记录违规或异常报文到 issue_queue，不静默丢弃。"""
        issue_id = f"iss-{uuid.uuid4().hex[:12]}"
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO issue_queue (issue_id, test_rule_code, error_code, topic, event_id, summary, payload_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    issue_id,
                    test_rule_code,
                    error_code,
                    topic,
                    event_id,
                    summary,
                    json.dumps(payload, ensure_ascii=False),
                    utc_now_rfc3339(),
                ),
            )
        return issue_id

    def record_pipeline_activity(
        self,
        *,
        tx_id: str,
        pipeline_id: str,
        stage: str,
        status: str,
        event_id: str | None = None,
        stop_info: str | None = None,
    ) -> None:
        """写入固定管道运行日志，满足 TX_ID / EVENT_ID / STOP_INFO 可观测要求。"""
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO pipeline_activity (activity_id, tx_id, event_id, pipeline_id, stage, status, stop_info, recorded_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    f"act-{uuid.uuid4().hex[:12]}",
                    tx_id,
                    event_id,
                    pipeline_id,
                    stage,
                    status,
                    stop_info,
                    utc_now_rfc3339(),
                ),
            )

    def _check_and_update_revision(
        self,
        kind: str,
        obj_id: str,
        revision: str,
    ) -> tuple[bool, str | None]:
        """T02 修订序检查：拒绝旧 revision 迟到覆写最新修订。"""
        row = self.conn.execute(
            "SELECT latest_revision FROM current_object_revisions WHERE kind = ? AND id = ?",
            (kind, obj_id),
        ).fetchone()
        if row is not None:
            latest_rev = str(row["latest_revision"])
            cmp_res = compare_revisions(revision, latest_rev)
            if cmp_res < 0:
                return False, latest_rev
            if cmp_res > 0:
                self.conn.execute(
                    """
                    UPDATE current_object_revisions
                    SET latest_revision = ?, updated_at = ?
                    WHERE kind = ? AND id = ?
                    """,
                    (revision, utc_now_rfc3339(), kind, obj_id),
                )
        else:
            self.conn.execute(
                """
                INSERT INTO current_object_revisions (kind, id, latest_revision, updated_at)
                VALUES (?, ?, ?, ?)
                """,
                (kind, obj_id, revision, utc_now_rfc3339()),
            )
        return True, row["latest_revision"] if row else None

    def upsert_cdm_object_and_outbox(
        self,
        *,
        obj: dict[str, Any],
        actor: str,
        action: str,
        canonical_edges: list[dict[str, Any]] | None = None,
        relation_registry: dict[str, Any] | None = None,
        outbox_event: dict[str, Any] | None = None,
        site_config: dict[str, Any] | None = None,
    ) -> ValidationReport:
        """在同一事务内提交 CDM 对象、规范关系边、Outbox 事件与高敏审计记录。

        如遇 T02 旧修订、T06 越权、身份非法或规范关系冲突，整个事务自动回滚。
        """
        report = ValidationReport()
        report.merge(validate_identity(obj, path="$.object"))
        report.merge(
            validate_governance(
                obj.get("dataOrigin"),
                obj.get("authorityStatus"),
                environment=outbox_event.get("environment") if outbox_event else None,
                event_type=outbox_event.get("eventType") if outbox_event else None,
                path="$.object",
            )
        )

        if canonical_edges and relation_registry is None:
            report.add_error(E_ID_MISSING, "写入规范关系时必须提供 relation_registry")

        if outbox_event is not None:
            env_report = validate_cloudevent_envelope(
                outbox_event["envelope"],
                topic=outbox_event["topic"],
                publisher_id=outbox_event["publisherId"],
                site_config=site_config,
            )
            report.merge(env_report, prefix="$.outbox")

        if not report.passed:
            return report

        kind = obj["kind"]
        obj_id = obj["id"]
        revision = obj["revision"]
        tx_id = f"tx-{uuid.uuid4().hex[:12]}"
        recorded_at = obj.get("recordedAt") or utc_now_rfc3339()

        try:
            with self.conn:
                # 1. T02 修订检查
                ok_rev, current_latest = self._check_and_update_revision(kind, obj_id, revision)
                if not ok_rev:
                    report.add_error(
                        E_REV_STALE_REVISION,
                        f"对象 {kind}:{obj_id} 收到旧修订 {revision!r}（当前最新 {current_latest!r}），拒绝覆写（T02 拦截）",
                        path="$.object.revision",
                        context={"kind": kind, "id": obj_id, "incomingRevision": revision, "latestRevision": current_latest},
                    )
                    raise ValueError("T02_STALE_REVISION")

                # 2. 获取旧快照用于 BEFORESTATE
                existing_row = self.conn.execute(
                    "SELECT payload_json FROM cdm_objects WHERE kind = ? AND id = ? AND revision = ?",
                    (kind, obj_id, revision),
                ).fetchone()
                before_state = json.loads(existing_row["payload_json"]) if existing_row else None

                # 3. 写入 cdm_objects
                self.conn.execute(
                    """
                    INSERT OR REPLACE INTO cdm_objects (
                        kind, id, revision, external_version, mapping_ref,
                        data_origin, authority_status, temporal_group,
                        source_system, source_record_id, source_location, content_sha256,
                        occurred_at, received_at, recorded_at, payload_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        kind,
                        obj_id,
                        revision,
                        obj.get("externalVersion"),
                        obj.get("mappingRef"),
                        obj["dataOrigin"],
                        obj["authorityStatus"],
                        obj["temporalGroup"],
                        obj["sourceSystem"],
                        obj["sourceRecordId"],
                        obj.get("sourceLocation"),
                        obj.get("contentSha256"),
                        obj["occurredAt"],
                        obj["receivedAt"],
                        recorded_at,
                        json.dumps(obj, ensure_ascii=False),
                    ),
                )

                # 4. 域专属投影表同步
                self._sync_domain_projection_table(obj, recorded_at)

                # 5. 规范关系同事务批次校验与入库
                if canonical_edges and relation_registry is not None:
                    existing_edge_rows = self.conn.execute(
                        "SELECT relation_family, source_kind, source_id, source_revision, target_kind, target_id, target_revision FROM canonical_relations"
                    ).fetchall()
                    existing_edges = [
                        {
                            "relationFamily": r["relation_family"],
                            "source": {"kind": r["source_kind"], "id": r["source_id"], "revision": r["source_revision"]},
                            "target": {"kind": r["target_kind"], "id": r["target_id"], "revision": r["target_revision"]},
                        }
                        for r in existing_edge_rows
                    ]
                    rel_report = validate_canonical_relation_batch(
                        canonical_edges,
                        relation_registry,
                        existing_edges=existing_edges,
                        write_zone="official",
                    )
                    report.merge(rel_report, prefix="$.canonicalRelations")
                    if not rel_report.passed:
                        raise ValueError("CANONICAL_RELATION_REJECTED")

                    for edge in canonical_edges:
                        edge_id = f"edge-{uuid.uuid4().hex[:12]}"
                        provenance = edge.get("provenance") if isinstance(edge.get("provenance"), dict) else {}
                        self.conn.execute(
                            """
                            INSERT INTO canonical_relations (
                                edge_id, relation_family,
                                source_kind, source_id, source_revision,
                                target_kind, target_id, target_revision,
                                write_zone, data_origin, authority_status, recorded_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'official', ?, ?, ?)
                            """,
                            (
                                edge_id,
                                edge["relationFamily"],
                                edge["source"]["kind"],
                                edge["source"]["id"],
                                edge["source"]["revision"],
                                edge["target"]["kind"],
                                edge["target"]["id"],
                                edge["target"]["revision"],
                                obj["dataOrigin"],
                                obj["authorityStatus"],
                                recorded_at,
                            ),
                        )
                        self.conn.execute(
                            """
                            INSERT INTO relation_provenance (
                                edge_id, action, actor, source_system, source_record_id,
                                occurred_at, formed_at, evidence_json
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                edge_id,
                                str(provenance.get("action") or action),
                                str(provenance.get("actor") or actor),
                                provenance.get("sourceSystem") or obj.get("sourceSystem"),
                                provenance.get("sourceRecordId") or obj.get("sourceRecordId"),
                                provenance.get("occurredAt") or obj.get("occurredAt"),
                                recorded_at,
                                json.dumps(provenance.get("evidenceRefs") or [], ensure_ascii=False),
                            ),
                        )

                # 6. Outbox 同事务写入（受 SQLite CHECK 约束保护）
                if outbox_event is not None:
                    parsed_topic, _ = parse_and_validate_topic(outbox_event["topic"], is_publish=True)
                    ns = parsed_topic.namespace if parsed_topic else outbox_event.get("namespace", "business")
                    env = outbox_event["environment"]
                    ce = outbox_event["envelope"]
                    self.conn.execute(
                        """
                        INSERT INTO event_outbox (
                            outbox_id, event_id, idempotency_key,
                            environment, namespace, topic, event_type,
                            schema_version, publisher_id, data_origin, authority_status,
                            envelope_json, status, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDING', ?)
                        """,
                        (
                            f"obx-{uuid.uuid4().hex[:12]}",
                            ce["id"],
                            ce["idempotencykey"],
                            env,
                            ns,
                            outbox_event["topic"],
                            outbox_event["eventType"],
                            ce["schemaversion"],
                            outbox_event["publisherId"],
                            ce["dataorigin"],
                            ce["authoritystatus"],
                            json.dumps(ce, ensure_ascii=False),
                            recorded_at,
                        ),
                    )

                # 7. 高敏防篡改前后快照审计
                write_audit_record(
                    self.conn,
                    tx_id=tx_id,
                    action=action,
                    actor=actor,
                    target_kind=kind,
                    target_id=obj_id,
                    target_revision=revision,
                    before_state=before_state,
                    after_state=obj,
                    recorded_at=recorded_at,
                )
        except ValueError as exc:
            # 将 T02 或关系冲突同步落入问题队列留痕
            if str(exc) == "T02_STALE_REVISION":
                self.record_issue(
                    test_rule_code="T02",
                    error_code=E_REV_STALE_REVISION,
                    summary=f"拒绝旧修订 {kind}:{obj_id}@{revision}",
                    payload=obj,
                )
            return report

        report.metadata["txId"] = tx_id
        return report

    def _sync_domain_projection_table(self, obj: dict[str, Any], recorded_at: str) -> None:
        """按 CDM 对象类型同步写入结构化查询表（同一数据库内原子操作）。"""
        kind = obj["kind"]
        if kind == "WorkOrder":
            product_sn_id = obj.get("productSnRef", {}).get("id") if isinstance(obj.get("productSnRef"), dict) else obj.get("productSnId")
            product_sn = obj.get("productSn")
            self.conn.execute(
                """
                INSERT OR REPLACE INTO work_orders (
                    work_order_id, revision, work_order_code, product_code,
                    assigned_role_id, order_status, product_sn_id, product_sn,
                    adopted_bop_ref_json, frozen_tolerances_json,
                    data_origin, authority_status, recorded_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    obj["id"],
                    obj["revision"],
                    obj["workOrderCode"],
                    obj["productCode"],
                    obj["assignedRoleId"],
                    obj["orderStatus"],
                    product_sn_id,
                    product_sn,
                    json.dumps(obj["adoptedBopRouteRef"], ensure_ascii=False),
                    json.dumps(obj["frozenToleranceSpecs"], ensure_ascii=False),
                    obj["dataOrigin"],
                    obj["authorityStatus"],
                    recorded_at,
                ),
            )
        elif kind == "ProcessParameterRecord":
            self.conn.execute(
                """
                INSERT OR REPLACE INTO process_parameter_records (
                    record_id, revision, work_order_id, work_order_revision,
                    product_sn_id, execution_id, role_id, asset_id,
                    point_id, work_point_code, standard_id, standard_revision,
                    measured_value, engineering_unit, result_code,
                    time_quality_status, clock_skew_ms, iotdb_pointer_json,
                    occurred_at, received_at, recorded_at, payload_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    obj["id"],
                    obj["revision"],
                    obj["workOrderRef"]["id"],
                    obj["workOrderRef"]["revision"],
                    obj["productSnRef"]["id"],
                    obj["executionRef"]["id"],
                    obj["roleRef"]["id"],
                    obj.get("physicalAssetRef", {}).get("id") if isinstance(obj.get("physicalAssetRef"), dict) else None,
                    obj["pointId"],
                    obj["workPointCode"],
                    obj["standardRef"]["id"],
                    obj["standardRef"]["revision"],
                    float(obj["measuredValue"]),
                    obj["engineeringUnit"],
                    obj["resultCode"],
                    obj["timeQualityStatus"],
                    int(obj.get("clockSkewMs", 0)),
                    json.dumps(obj.get("iotdbPointer"), ensure_ascii=False) if obj.get("iotdbPointer") else None,
                    obj["occurredAt"],
                    obj["receivedAt"],
                    recorded_at,
                    json.dumps(obj, ensure_ascii=False),
                ),
            )
        elif kind == "InspectionRecord":
            self.conn.execute(
                """
                INSERT OR REPLACE INTO inspection_records (
                    inspection_id, revision, product_sn_id, execution_id,
                    inspection_result, payload_json, recorded_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    obj["id"],
                    obj["revision"],
                    obj["productSnRef"]["id"],
                    obj["executionRef"]["id"],
                    obj["inspectionResult"],
                    json.dumps(obj, ensure_ascii=False),
                    recorded_at,
                ),
            )
        elif kind == "Nonconformance":
            trig = obj["triggerRef"]
            self.conn.execute(
                """
                INSERT OR REPLACE INTO nonconformances (
                    ncr_id, revision, ncr_number, product_sn_id,
                    trigger_kind, trigger_id, trigger_revision,
                    ncr_status, payload_json, recorded_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    obj["id"],
                    obj["revision"],
                    obj["ncrNumber"],
                    obj["productSnRef"]["id"],
                    trig["kind"],
                    trig["id"],
                    trig["revision"],
                    obj["ncrStatus"],
                    json.dumps(obj, ensure_ascii=False),
                    recorded_at,
                ),
            )
        elif kind == "QualityGateRelease":
            self.conn.execute(
                """
                INSERT OR REPLACE INTO quality_gate_releases (
                    gate_release_id, revision, product_sn_id, decision,
                    approver_id, payload_json, recorded_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    obj["id"],
                    obj["revision"],
                    obj["productSnRef"]["id"],
                    obj["decision"],
                    obj["approverId"],
                    json.dumps(obj, ensure_ascii=False),
                    recorded_at,
                ),
            )
        elif kind == "AsBuiltRelation":
            self.conn.execute(
                """
                INSERT OR REPLACE INTO as_built_relations (
                    as_built_id, revision, product_sn_id, work_order_id,
                    payload_json, recorded_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    obj["id"],
                    obj["revision"],
                    obj["productSnRef"]["id"],
                    obj["workOrderRef"]["id"],
                    json.dumps(obj, ensure_ascii=False),
                    recorded_at,
                ),
            )

    def query_active_work_order_context(self, role_id: str) -> dict[str, Any] | None:
        """供固定管道 Stage 1 MergeRead 查询当前工位激活工单与冻结公差。"""
        row = self.conn.execute(
            """
            SELECT work_order_id, revision, work_order_code, product_code,
                   assigned_role_id, order_status, product_sn_id, product_sn,
                   adopted_bop_ref_json, frozen_tolerances_json,
                   data_origin, authority_status
            FROM work_orders
            WHERE assigned_role_id = ? AND order_status IN ('RELEASED', 'IN_PROGRESS')
            ORDER BY recorded_at DESC
            LIMIT 1
            """,
            (role_id,),
        ).fetchone()
        if row is None:
            return None
        wo_full = self.conn.execute(
            "SELECT payload_json FROM cdm_objects WHERE kind = 'WorkOrder' AND id = ? AND revision = ?",
            (row["work_order_id"], row["revision"]),
        ).fetchone()
        full_payload = json.loads(wo_full["payload_json"]) if wo_full else {}
        product_sn_id = row["product_sn_id"] or full_payload.get("productSnId")
        product_sn = row["product_sn"] or full_payload.get("productSn")
        if not product_sn_id:
            prod_rows = self.conn.execute(
                "SELECT c.payload_json FROM current_object_revisions r JOIN cdm_objects c "
                "ON c.kind = r.kind AND c.id = r.id AND c.revision = r.latest_revision WHERE r.kind = 'ProductSN'"
            ).fetchall()
            for prod_row in prod_rows:
                prod = json.loads(prod_row["payload_json"])
                if (prod.get("workOrderRef") or {}).get("id") == row["work_order_id"]:
                    product_sn_id = prod.get("id")
                    product_sn = prod.get("productSn") or prod.get("id")
                    break
        return {
            "workOrderRef": {"kind": "WorkOrder", "id": row["work_order_id"], "revision": row["revision"]},
            "workOrderCode": row["work_order_code"],
            "productCode": row["product_code"],
            "assignedRoleId": row["assigned_role_id"],
            "productSnId": product_sn_id or "sn-unassigned",
            "productSn": product_sn or "SN-UNASSIGNED",
            "adoptedBopRouteRef": json.loads(row["adopted_bop_ref_json"]),
            "adoptedOperationRef": full_payload.get(
                "adoptedOperationRef",
                {"kind": "OperationDefinition", "id": "op-torque-seal-10", "revision": "rev-001"},
            ),
            "frozenToleranceSpecs": json.loads(row["frozen_tolerances_json"]),
            "dataOrigin": row["data_origin"],
            "authorityStatus": row["authority_status"],
        }

    def fetch_pending_outbox(self, limit: int = 100) -> list[dict[str, Any]]:
        """获取待发布 Outbox 事件列表。"""
        rows = self.conn.execute(
            """
            SELECT outbox_id, event_id, idempotency_key, environment, namespace,
                   topic, event_type, schema_version, publisher_id,
                   data_origin, authority_status, envelope_json, created_at
            FROM event_outbox
            WHERE status = 'PENDING'
            ORDER BY created_at ASC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [dict(row) for row in rows]

    def mark_outbox_status(self, outbox_id: str, status: str, error_message: str | None = None) -> None:
        """更新 Outbox 投递状态。"""
        published_at = utc_now_rfc3339() if status == "PUBLISHED" else None
        with self.conn:
            self.conn.execute(
                """
                UPDATE event_outbox
                SET status = ?, error_message = ?, published_at = COALESCE(?, published_at)
                WHERE outbox_id = ?
                """,
                (status, error_message, published_at, outbox_id),
            )

    def try_consume_inbox(
        self,
        *,
        consumer_group: str,
        event_id: str,
        idempotency_key: str | None,
        topic: str,
    ) -> bool:
        """T01 消费幂等检查：首次消费返回 True 并占位，重复投递返回 False。"""
        existing = self.conn.execute(
            "SELECT 1 FROM consumer_inbox WHERE consumer_group = ? AND event_id = ?",
            (consumer_group, event_id),
        ).fetchone()
        if existing is not None:
            return False
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO consumer_inbox (consumer_group, event_id, idempotency_key, topic, status, processed_at)
                VALUES (?, ?, ?, ?, 'PROCESSED', ?)
                """,
                (consumer_group, event_id, idempotency_key, topic, utc_now_rfc3339()),
            )
        return True

    def get_checkpoint(self, consumer_group: str, topic: str) -> dict[str, Any] | None:
        """读取 T03 消费断点位点。"""
        row = self.conn.execute(
            """
            SELECT consumer_group, topic, last_sequence_no, last_event_id, last_occurred_at, updated_at
            FROM consumer_checkpoint
            WHERE consumer_group = ? AND topic = ?
            """,
            (consumer_group, topic),
        ).fetchone()
        return dict(row) if row else None

    def advance_checkpoint(
        self,
        *,
        consumer_group: str,
        topic: str,
        sequence_no: int,
        event_id: str | None = None,
        occurred_at: str | None = None,
    ) -> None:
        """推进 T03 消费断点位点（仅在业务与 IoTDB 确认完成后推进）。"""
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO consumer_checkpoint (consumer_group, topic, last_sequence_no, last_event_id, last_occurred_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(consumer_group, topic) DO UPDATE SET
                    last_sequence_no = MAX(consumer_checkpoint.last_sequence_no, excluded.last_sequence_no),
                    last_event_id = excluded.last_event_id,
                    last_occurred_at = excluded.last_occurred_at,
                    updated_at = excluded.updated_at
                """,
                (consumer_group, topic, sequence_no, event_id, occurred_at, utc_now_rfc3339()),
            )

    def export_single_unit_quality_package(self, product_sn_id: str) -> dict[str, Any]:
        """按 ProductSN 组装单件实装质量数据包并附带包体 SHA-256 摘要。"""
        params = [
            json.loads(r["payload_json"])
            for r in self.conn.execute(
                "SELECT payload_json FROM process_parameter_records WHERE product_sn_id = ? ORDER BY occurred_at ASC",
                (product_sn_id,),
            ).fetchall()
        ]
        inspections = [
            json.loads(r["payload_json"])
            for r in self.conn.execute(
                "SELECT payload_json FROM inspection_records WHERE product_sn_id = ? ORDER BY recorded_at ASC",
                (product_sn_id,),
            ).fetchall()
        ]
        ncrs = self.list_nonconformances(product_sn_id=product_sn_id)
        gates = [
            json.loads(r["payload_json"])
            for r in self.conn.execute(
                "SELECT payload_json FROM quality_gate_releases WHERE product_sn_id = ? ORDER BY recorded_at ASC",
                (product_sn_id,),
            ).fetchall()
        ]
        as_builts = [
            json.loads(r["payload_json"])
            for r in self.conn.execute(
                "SELECT payload_json FROM as_built_relations WHERE product_sn_id = ? ORDER BY recorded_at ASC",
                (product_sn_id,),
            ).fetchall()
        ]

        body = {
            "productSnId": product_sn_id,
            "generatedAt": utc_now_rfc3339(),
            "parameterRecords": params,
            "inspectionRecords": inspections,
            "nonconformances": ncrs,
            "qualityGateReleases": gates,
            "asBuiltRelations": as_builts,
            "summary": {
                "parameterCount": len(params),
                "passCount": sum(1 for p in params if p.get("resultCode") == "PASS"),
                "failCount": sum(1 for p in params if p.get("resultCode") == "FAIL"),
                "ncrCount": len(ncrs),
                "gateReleaseCount": len(gates),
            },
        }
        digest = hashlib.sha256(canonical_json(body).encode("utf-8")).hexdigest()
        return {**body, "packageSha256": digest}

    # --- Phase 2 扩展：只读监控查询与试点闭环写入（100% 兼容 Phase 1） ---

    def get_ledger_overview(self) -> dict[str, Any]:
        """汇总统一关系账本各关键表计数与 Outbox 分状态统计。"""
        def _cnt(table: str) -> int:
            return int(self.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])

        outbox_rows = self.conn.execute(
            "SELECT status, COUNT(*) AS cnt FROM event_outbox GROUP BY status"
        ).fetchall()
        outbox_by_status = {r["status"]: int(r["cnt"]) for r in outbox_rows}
        audit_ok, audit_errors = verify_audit_chain(self.conn)
        return {
            "cdmObjectCount": _cnt("cdm_objects"),
            "canonicalRelationCount": _cnt("canonical_relations"),
            "workOrderCount": _cnt("work_orders"),
            "parameterRecordCount": _cnt("process_parameter_records"),
            "inspectionRecordCount": _cnt("inspection_records"),
            "nonconformanceCount": _cnt("nonconformances"),
            "qualityGateReleaseCount": _cnt("quality_gate_releases"),
            "asBuiltRelationCount": _cnt("as_built_relations"),
            "issueQueueCount": _cnt("issue_queue"),
            "fdlRecordCount": _cnt("fdl_feedback_records"),
            "auditLogCount": _cnt("audit_log"),
            "auditChainValid": audit_ok,
            "auditChainErrors": audit_errors,
            "outboxByStatus": {
                "PENDING": outbox_by_status.get("PENDING", 0),
                "PUBLISHED": outbox_by_status.get("PUBLISHED", 0),
                "REJECTED": outbox_by_status.get("REJECTED", 0),
                "FAILED": outbox_by_status.get("FAILED", 0),
            },
        }

    def list_work_orders(self) -> list[dict[str, Any]]:
        """返回工单列表（最新记录在前）。"""
        rows = self.conn.execute(
            """
            SELECT work_order_id, revision, work_order_code, product_code,
                   assigned_role_id, order_status, product_sn_id, product_sn,
                   adopted_bop_ref_json, frozen_tolerances_json,
                   data_origin, authority_status, recorded_at
            FROM work_orders
            ORDER BY recorded_at DESC
            """
        ).fetchall()
        result: list[dict[str, Any]] = []
        for r in rows:
            item = dict(r)
            item["adoptedBopRef"] = json.loads(item.pop("adopted_bop_ref_json"))
            item["frozenToleranceSpecs"] = json.loads(item.pop("frozen_tolerances_json"))
            result.append(item)
        return result

    def list_parameter_records(
        self,
        *,
        role_id: str | None = None,
        product_sn_id: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """查询过程参数实测记录。"""
        clauses: list[str] = []
        params: list[Any] = []
        if role_id:
            clauses.append("role_id = ?")
            params.append(role_id)
        if product_sn_id:
            clauses.append("product_sn_id = ?")
            params.append(product_sn_id)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        params.append(limit)
        rows = self.conn.execute(
            f"SELECT payload_json FROM process_parameter_records {where} ORDER BY recorded_at DESC LIMIT ?",
            tuple(params),
        ).fetchall()
        return [json.loads(r["payload_json"]) for r in rows]

    def list_nonconformances(self, *, product_sn_id: str | None = None) -> list[dict[str, Any]]:
        """返回各异常单的最新有效修订记录。"""
        where = "WHERE n.product_sn_id = ?" if product_sn_id else ""
        params = (product_sn_id,) if product_sn_id else ()
        rows = self.conn.execute(
            f"""
            SELECT n.ncr_id, n.revision, n.payload_json
            FROM nonconformances n
            INNER JOIN current_object_revisions c
                ON c.kind = 'Nonconformance' AND c.id = n.ncr_id AND c.latest_revision = n.revision
            {where}
            ORDER BY n.recorded_at DESC
            """,
            params,
        ).fetchall()
        return [json.loads(r["payload_json"]) for r in rows]

    def list_quality_gate_releases(self, *, product_sn_id: str | None = None) -> list[dict[str, Any]]:
        """查询质量门放行记录。"""
        where = "WHERE product_sn_id = ?" if product_sn_id else ""
        params = (product_sn_id,) if product_sn_id else ()
        rows = self.conn.execute(
            f"SELECT payload_json FROM quality_gate_releases {where} ORDER BY recorded_at DESC, rowid DESC",
            params,
        ).fetchall()
        return [json.loads(r["payload_json"]) for r in rows]

    def list_issues(self, limit: int = 100) -> list[dict[str, Any]]:
        """查询异常与契约拦截问题队列。"""
        rows = self.conn.execute(
            """
            SELECT issue_id, test_rule_code, error_code, topic, event_id, summary, payload_json, created_at
            FROM issue_queue
            ORDER BY created_at DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            item = dict(r)
            item["payload"] = json.loads(item.pop("payload_json"))
            out.append(item)
        return out

    def list_pipeline_activity(self, limit: int = 100) -> list[dict[str, Any]]:
        """查询 4 段固定管道执行流水。"""
        rows = self.conn.execute(
            """
            SELECT activity_id, tx_id, event_id, pipeline_id, stage, status, stop_info, recorded_at
            FROM pipeline_activity
            ORDER BY recorded_at DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]

    def list_audit_logs(self, limit: int = 100) -> list[dict[str, Any]]:
        """查询高敏防篡改审计流水。"""
        rows = self.conn.execute(
            """
            SELECT audit_seq, audit_id, tx_id, action, actor,
                   target_kind, target_id, target_revision,
                   before_state_json, after_state_json,
                   prev_hash, record_sha256, recorded_at
            FROM audit_log
            ORDER BY audit_seq DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            item = dict(r)
            before_raw = item.pop("before_state_json")
            after_raw = item.pop("after_state_json")
            item["beforeState"] = json.loads(before_raw) if before_raw else None
            item["afterState"] = json.loads(after_raw)
            out.append(item)
        return out

    def list_relation_provenance(self, *, edge_id: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        """返回规范关系的形成动作、来源、责任主体和证据引用。"""
        where = "WHERE edge_id = ?" if edge_id else ""
        params: tuple[Any, ...] = (edge_id,) if edge_id else ()
        rows = self.conn.execute(
            f"""
            SELECT edge_id, action, actor, source_system, source_record_id,
                   occurred_at, formed_at, evidence_json
            FROM relation_provenance
            {where}
            ORDER BY formed_at DESC
            LIMIT ?
            """,
            (*params, limit),
        ).fetchall()
        return [
            {**dict(row), "evidenceRefs": json.loads(row["evidence_json"])}
            for row in rows
        ]

    def _next_revision(self, current_rev: str) -> str:
        """按 rev-NNN 规则递进生成下一受控修订号。"""
        if current_rev.startswith("rev-") and current_rev[4:].isdigit():
            num = int(current_rev[4:]) + 1
            return f"rev-{num:03d}"
        return f"{current_rev}.1"

    def dispose_nonconformance(
        self,
        *,
        ncr_id: str,
        disposition: str,
        ncr_status: str = "CLOSED",
        actor: str = "qa-engineer",
        summary_note: str = "",
    ) -> tuple[dict[str, Any] | None, ValidationReport]:
        """受控处置并关闭异常单（升级新修订并在审计日志中保留处置前快照）。"""
        report = ValidationReport()
        cur_row = self.conn.execute(
            """
            SELECT c.latest_revision, o.payload_json
            FROM current_object_revisions c
            INNER JOIN cdm_objects o
                ON o.kind = c.kind AND o.id = c.id AND o.revision = c.latest_revision
            WHERE c.kind = 'Nonconformance' AND c.id = ?
            """,
            (ncr_id,),
        ).fetchone()
        if cur_row is None:
            report.add_error(E_NOT_FOUND, f"未找到异常单 Nonconformance:{ncr_id}", path="$.ncrId")
            return None, report

        prev_obj = json.loads(cur_row["payload_json"])
        next_rev = self._next_revision(str(cur_row["latest_revision"]))
        now_ts = utc_now_rfc3339()

        updated_obj = dict(prev_obj)
        updated_obj["revision"] = next_rev
        updated_obj["disposition"] = disposition
        updated_obj["ncrStatus"] = ncr_status
        updated_obj["receivedAt"] = now_ts
        updated_obj["recordedAt"] = now_ts
        if summary_note:
            updated_obj["defectSummary"] = f"{prev_obj['defectSummary']} | 处置[{disposition}]: {summary_note}"

        tx_id = f"tx-{uuid.uuid4().hex[:12]}"
        with self.conn:
            ok_rev, _ = self._check_and_update_revision("Nonconformance", ncr_id, next_rev)
            if not ok_rev:
                report.add_error(E_REV_STALE_REVISION, "异常单修订号冲突")
                return None, report

            self.conn.execute(
                """
                INSERT INTO cdm_objects (
                    kind, id, revision, external_version, mapping_ref,
                    data_origin, authority_status, temporal_group,
                    source_system, source_record_id, source_location, content_sha256,
                    occurred_at, received_at, recorded_at, payload_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "Nonconformance",
                    ncr_id,
                    next_rev,
                    updated_obj.get("externalVersion"),
                    updated_obj.get("mappingRef"),
                    updated_obj["dataOrigin"],
                    updated_obj["authorityStatus"],
                    updated_obj["temporalGroup"],
                    updated_obj["sourceSystem"],
                    updated_obj["sourceRecordId"],
                    updated_obj.get("sourceLocation"),
                    updated_obj.get("contentSha256"),
                    updated_obj["occurredAt"],
                    now_ts,
                    now_ts,
                    json.dumps(updated_obj, ensure_ascii=False),
                ),
            )
            self._sync_domain_projection_table(updated_obj, now_ts)
            write_audit_record(
                self.conn,
                tx_id=tx_id,
                action="DISPOSE_NONCONFORMANCE",
                actor=actor,
                target_kind="Nonconformance",
                target_id=ncr_id,
                target_revision=next_rev,
                before_state=prev_obj,
                after_state=updated_obj,
                recorded_at=now_ts,
            )

        report.metadata["txId"] = tx_id
        return updated_obj, report

    def release_quality_gate_and_as_built(
        self,
        *,
        product_sn_id: str,
        gate_code: str,
        approver_id: str,
        publisher_id: str,
        site_config: dict[str, Any],
        relation_registry: dict[str, Any],
        consumed_material_lots: list[dict[str, Any]] | None = None,
        gate_release_id: str | None = None,
        source_version: str | None = None,
        external_call_id: str | None = None,
    ) -> tuple[dict[str, Any] | None, ValidationReport]:
        """执行质量门放行并同事务锁定 AsBuiltRelation 实装谱系。

        强制门禁：
        1. 发布者必须属于 QualityGateReleased 授权白名单（QMS 独占）；
        2. 存在未关闭异常单（NCR != CLOSED）时禁止放行；
        3. 遵守 T06 dataOrigin/authorityStatus 隔离红线。
        """
        report = ValidationReport()
        env = site_config["environment"]
        gate_topic = next(
            (t for t in site_config.get("topicContracts", {}) if t.endswith("/business/quality/QualityGateReleased/v1")),
            None,
        )
        if gate_topic:
            _, top_rep = validate_topic_contract(
                gate_topic,
                site_config=site_config,
                schema_version="0.3.0",
                publisher_id=publisher_id,
                is_publish=True,
            )
            report.merge(top_rep, prefix="$.topic")

        # 核查是否仍有未关闭 NCR
        ncrs = self.list_nonconformances(product_sn_id=product_sn_id)
        open_ncrs = [n for n in ncrs if n.get("ncrStatus") != "CLOSED"]
        if open_ncrs:
            report.add_error(
                E_QUALITY_OPEN_NCR_BLOCKED,
                f"产品 {product_sn_id} 尚有 {len(open_ncrs)} 条未关闭异常单，禁止签发质量门放行",
                path="$.openNonconformances",
                context={"openNcrIds": [n["id"] for n in open_ncrs]},
            )

        existing_release = self.conn.execute(
            "SELECT gate_release_id FROM quality_gate_releases WHERE product_sn_id = ? ORDER BY recorded_at DESC LIMIT 1",
            (product_sn_id,),
        ).fetchone()
        if existing_release:
            latest_gate = self.conn.execute(
                "SELECT decision FROM quality_gate_releases WHERE gate_release_id = ? ORDER BY recorded_at DESC LIMIT 1",
                (existing_release["gate_release_id"],),
            ).fetchone()
            if latest_gate and latest_gate["decision"] != "RELEASED":
                existing_release = None
        if existing_release:
            report.add_error(
                "E_QUALITY_ALREADY_RELEASED",
                f"产品 {product_sn_id} 已存在有效质量放行记录 {existing_release['gate_release_id']}，需先执行撤销动作",
                path="$.qualityGateRelease",
            )

        params = self.list_parameter_records(product_sn_id=product_sn_id, limit=200)
        if not params:
            report.add_error(E_NOT_FOUND, f"产品 {product_sn_id} 尚无过程参数实测记录，无法签发质量门")

        if not report.passed:
            return None, report

        now_ts = utc_now_rfc3339()
        wo_ref = params[0]["workOrderRef"]
        origin = site_config.get("dataOrigin", "synthetic_demo")
        auth = site_config.get("authorityStatus", "candidate_not_approved")
        version = str(source_version or "1")
        prod_rev_row = self.conn.execute(
            "SELECT latest_revision FROM current_object_revisions WHERE kind = 'ProductSN' AND id = ?",
            (product_sn_id,),
        ).fetchone()
        product_rev = str(prod_rev_row["latest_revision"]) if prod_rev_row else "rev-001"

        gate_id = gate_release_id or f"qgr-{uuid.uuid4().hex[:10]}"
        gate_obj: dict[str, Any] = {
            "kind": "QualityGateRelease",
            "id": gate_id,
            "revision": "rev-001",
            "dataOrigin": origin,
            "authorityStatus": auth,
            "temporalGroup": "historical_current_state",
            "sourceSystem": "QMS",
            "sourceRecordId": gate_id,
            "sourceVersion": version,
            "occurredAt": now_ts,
            "receivedAt": now_ts,
            "recordedAt": now_ts,
            "formedByAction": "RELEASE_QUALITY_GATE",
            "standardMapping": {
                "sourceStandard": "CDM_UNS",
                "standardEntity": "QualityGateRelease",
                "mappingType": "enterprise_extension",
            },
            "gateCode": gate_code,
            "productSnRef": {"kind": "ProductSN", "id": product_sn_id, "revision": product_rev},
            "decision": "RELEASED",
            "approverId": approver_id,
            "evidenceRefs": [
                {"kind": "ProcessParameterRecord", "id": p["id"], "revision": p["revision"]}
                for p in params
            ],
            "closedNcrRefs": [
                {"kind": "Nonconformance", "id": n["id"], "revision": n["revision"]}
                for n in ncrs
            ],
        }
        if external_call_id:
            gate_obj["externalConfirmation"] = {
                "callId": external_call_id, "system": "QMS", "confirmed": True,
                "sourceVersion": version,
            }

        outbox_ev = None
        if gate_topic:
            evt_id = f"evt-{uuid.uuid4().hex[:12]}"
            outbox_ev = {
                "topic": gate_topic,
                "environment": env,
                "eventType": "QualityGateReleased",
                "publisherId": publisher_id,
                "envelope": {
                    "specversion": "1.0",
                    "id": evt_id,
                    "source": publisher_id,
                    "type": "cdm.uns.business.quality.QualityGateReleased",
                    "datacontenttype": "application/json",
                    "time": now_ts,
                    "subject": f"QualityGateRelease/{gate_id}/rev-001",
                    "dataorigin": origin,
                    "authoritystatus": auth,
                    "schemaversion": "0.3.0",
                    "idempotencykey": f"QualityGateReleased:{gate_id}:rev-001",
                    "environment": env,
                    "data": {
                        "eventType": "QualityGateReleased",
                        "dataOrigin": origin,
                        "authorityStatus": auth,
                        "qualityGateRelease": gate_obj,
                        "occurredAt": now_ts,
                        "receivedAt": now_ts,
                    },
                },
            }

        gate_rep = self.upsert_cdm_object_and_outbox(
            obj=gate_obj,
            actor=approver_id,
            action="RELEASE_QUALITY_GATE",
            canonical_edges=[
                {
                    "relationFamily": "QUALITY_GATE_FOR_PRODUCT_SN",
                    "source": {"kind": "QualityGateRelease", "id": gate_id, "revision": "rev-001"},
                    "target": {"kind": "ProductSN", "id": product_sn_id, "revision": "rev-001"},
                }
            ],
            relation_registry=relation_registry,
            outbox_event=outbox_ev,
            site_config=site_config,
        )
        report.merge(gate_rep, prefix="$.qualityGate")
        if not report.passed:
            return None, report

        lots = consumed_material_lots or [
            {
                "workPointCode": params[0].get("workPointCode", "WP-FLANGE-BOLT-01"),
                "materialLotRef": {"kind": "MaterialLot", "id": "lot-bolt-ti-8801", "revision": "rev-001"},
                "consumedQuantity": 6,
            }
        ]
        as_built_id = f"asbuilt-{uuid.uuid4().hex[:10]}"
        as_built_obj: dict[str, Any] = {
            "kind": "AsBuiltRelation",
            "id": as_built_id,
            "revision": "rev-001",
            "dataOrigin": origin,
            "authorityStatus": auth,
            "temporalGroup": "historical_current_state",
            "sourceSystem": "QMS",
            "sourceRecordId": as_built_id,
            "sourceVersion": version,
            "occurredAt": now_ts,
            "receivedAt": now_ts,
            "recordedAt": now_ts,
            "formedByAction": "LOCK_AS_BUILT_RELATION",
            "standardMapping": {
                "sourceStandard": "CDM_UNS",
                "standardEntity": "AsBuiltRelation",
                "mappingType": "enterprise_extension",
            },
            "productSnRef": {"kind": "ProductSN", "id": product_sn_id, "revision": product_rev},
            "workOrderRef": wo_ref,
            "consumedMaterialLots": lots,
            "parameterRecordRefs": [
                {"kind": "ProcessParameterRecord", "id": p["id"], "revision": p["revision"]}
                for p in params
            ],
            "qualityGateRefs": [{"kind": "QualityGateRelease", "id": gate_id, "revision": "rev-001"}],
        }
        if external_call_id:
            as_built_obj["externalConfirmation"] = {
                "callId": external_call_id, "system": "QMS", "confirmed": True,
                "sourceVersion": version,
            }
        ab_edges = [
            {
                "relationFamily": "AS_BUILT_FOR_PRODUCT_SN",
                "source": {"kind": "AsBuiltRelation", "id": as_built_id, "revision": "rev-001"},
                "target": {"kind": "ProductSN", "id": product_sn_id, "revision": "rev-001"},
            },
            {
                "relationFamily": "AS_BUILT_BACKED_BY_GATE",
                "source": {"kind": "AsBuiltRelation", "id": as_built_id, "revision": "rev-001"},
                "target": {"kind": "QualityGateRelease", "id": gate_id, "revision": "rev-001"},
            },
        ]
        for lot_item in lots:
            ab_edges.append(
                {
                    "relationFamily": "AS_BUILT_CONSUMES_LOT",
                    "source": {"kind": "AsBuiltRelation", "id": as_built_id, "revision": "rev-001"},
                    "target": lot_item["materialLotRef"],
                }
            )

        ab_rep = self.upsert_cdm_object_and_outbox(
            obj=as_built_obj,
            actor=approver_id,
            action="LOCK_AS_BUILT_RELATION",
            canonical_edges=ab_edges,
            relation_registry=relation_registry,
            site_config=site_config,
        )
        report.merge(ab_rep, prefix="$.asBuilt")
        if not report.passed:
            return None, report

        return {"qualityGateRelease": gate_obj, "asBuiltRelation": as_built_obj}, report

    # --- Phase 3 Wave 3A：只追加反馈数据层（FDL） ---

    def append_fdl_record(
        self,
        *,
        record_type: str,
        source_actor_type: str,
        actor_id: str,
        target_kind: str,
        target_id: str,
        summary: str,
        context: dict[str, Any] | None = None,
        parent_feedback_id: str | None = None,
        decision_code: str | None = None,
    ) -> tuple[dict[str, Any] | None, ValidationReport]:
        """向只追加反馈档案（FDL）写入建议、人工审批决断或现场实效，不改写原始生产事实。"""
        report = ValidationReport()
        if record_type not in ("PROPOSAL", "DECISION", "OUTCOME"):
            report.add_error("E_FDL_INVALID", f"不支持的 FDL 记录类型：{record_type!r}", path="$.recordType")
        if source_actor_type not in ("AI_AGENT", "HUMAN", "SYSTEM"):
            report.add_error("E_FDL_INVALID", f"不支持的 FDL 来源角色：{source_actor_type!r}", path="$.sourceActorType")
        if not str(actor_id or "").strip():
            report.add_error("E_FDL_INVALID", "actorId 不能为空", path="$.actorId")
        if not str(target_kind or "").strip() or not str(target_id or "").strip():
            report.add_error("E_FDL_INVALID", "targetKind 与 targetId 均为必填", path="$.targetId")
        if not str(summary or "").strip():
            report.add_error("E_FDL_INVALID", "summary 不能为空", path="$.summary")
        if parent_feedback_id:
            parent_row = self.conn.execute(
                "SELECT 1 FROM fdl_feedback_records WHERE feedback_id = ?",
                (parent_feedback_id,),
            ).fetchone()
            if parent_row is None:
                report.add_error(E_NOT_FOUND, f"未找到父级 FDL 建议记录 {parent_feedback_id!r}", path="$.parentFeedbackId")
        if record_type == "DECISION" and not str(decision_code or "").strip():
            report.add_error("E_FDL_INVALID", "人工审批决断必须填写 decisionCode（如 APPROVED/REJECTED/DEFERRED）", path="$.decisionCode")
        if not report.passed:
            return None, report

        feedback_id = f"fdl-{uuid.uuid4().hex[:10]}"
        now_ts = utc_now_rfc3339()
        ctx_obj = context if isinstance(context, dict) else {}
        ctx_json = canonical_json(ctx_obj)
        digest_src = canonical_json(
            {
                "feedbackId": feedback_id,
                "recordType": record_type,
                "parentFeedbackId": parent_feedback_id,
                "sourceActorType": source_actor_type,
                "actorId": actor_id.strip(),
                "targetKind": target_kind.strip(),
                "targetId": target_id.strip(),
                "summary": summary.strip(),
                "context": ctx_obj,
                "decisionCode": decision_code,
                "createdAt": now_ts,
            }
        )
        rec_sha = hashlib.sha256(digest_src.encode("utf-8")).hexdigest()
        record = {
            "feedbackId": feedback_id,
            "recordType": record_type,
            "parentFeedbackId": parent_feedback_id,
            "sourceActorType": source_actor_type,
            "actorId": actor_id.strip(),
            "targetKind": target_kind.strip(),
            "targetId": target_id.strip(),
            "summary": summary.strip(),
            "context": ctx_obj,
            "decisionCode": decision_code,
            "createdAt": now_ts,
            "recordSha256": rec_sha,
        }
        tx_id = f"tx-{uuid.uuid4().hex[:12]}"
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO fdl_feedback_records (
                    feedback_id, record_type, parent_feedback_id, source_actor_type,
                    actor_id, target_kind, target_id, summary, context_json,
                    decision_code, created_at, record_sha256
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    feedback_id,
                    record_type,
                    parent_feedback_id,
                    source_actor_type,
                    record["actorId"],
                    record["targetKind"],
                    record["targetId"],
                    record["summary"],
                    ctx_json,
                    decision_code,
                    now_ts,
                    rec_sha,
                ),
            )
            write_audit_record(
                self.conn,
                tx_id=tx_id,
                action=f"APPEND_FDL_{record_type}",
                actor=record["actorId"],
                target_kind="FDLFeedbackRecord",
                target_id=feedback_id,
                target_revision="append-only",
                before_state=None,
                after_state=record,
                recorded_at=now_ts,
            )
        report.metadata["txId"] = tx_id
        return record, report

    def list_fdl_records(self, *, limit: int = 100, record_type: str | None = None) -> list[dict[str, Any]]:
        """只读查询 FDL 只追加反馈记录列表（最新记录在前）。"""
        sql = """
            SELECT feedback_id, record_type, parent_feedback_id, source_actor_type,
                   actor_id, target_kind, target_id, summary, context_json,
                   decision_code, created_at, record_sha256
            FROM fdl_feedback_records
        """
        params: list[Any] = []
        if record_type:
            sql += " WHERE record_type = ?"
            params.append(record_type)
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(limit)
        rows = self.conn.execute(sql, params).fetchall()
        return [
            {
                "feedbackId": r["feedback_id"],
                "recordType": r["record_type"],
                "parentFeedbackId": r["parent_feedback_id"],
                "sourceActorType": r["source_actor_type"],
                "actorId": r["actor_id"],
                "targetKind": r["target_kind"],
                "targetId": r["target_id"],
                "summary": r["summary"],
                "context": json.loads(r["context_json"]),
                "decisionCode": r["decision_code"],
                "createdAt": r["created_at"],
                "recordSha256": r["record_sha256"],
            }
            for r in rows
        ]

    # --- Wave 3：ExternalIdMap 外部编号映射持久化与只读查询 ---

    def upsert_external_id_map(
        self,
        record: dict[str, Any],
        *,
        actor: str = "system",
    ) -> ValidationReport:
        """写入或幂等更新一条外部编号映射，同键异目标报冲突且不改动已有行。"""
        report = _validate_external_id_map_record(record)
        if not report.passed:
            return report

        external_system = str(record["externalSystem"])
        external_id = str(record["externalId"])
        external_version = (
            "" if record.get("externalVersion") is None else str(record.get("externalVersion"))
        )
        target_ref = record["targetRef"]
        target_kind = str(target_ref["kind"])
        target_id = str(target_ref["id"])
        target_revision = str(target_ref["revision"])
        status = str(record["status"])
        has_mapping_ref = "mappingRef" in record
        mapping_ref = None if record.get("mappingRef") is None else str(record.get("mappingRef"))

        existing = self.conn.execute(
            """SELECT * FROM external_id_maps
               WHERE external_system = ? AND external_id = ? AND external_version = ?""",
            (external_system, external_id, external_version),
        ).fetchone()
        now_ts = utc_now_rfc3339()

        if existing is not None:
            existing_target = (
                existing["target_kind"],
                existing["target_id"],
                existing["target_revision"],
            )
            incoming_target = (target_kind, target_id, target_revision)
            if existing_target != incoming_target:
                report.add_error(
                    E_EXTERNAL_ID_MAP_CONFLICT,
                    "外部编号映射冲突：同一外部系统、编号与版本已指向不同的内部目标修订",
                    path="$.targetRef",
                    context={
                        "externalSystem": external_system,
                        "externalId": external_id,
                        "externalVersion": external_version,
                        "existingTarget": list(existing_target),
                        "incomingTarget": list(incoming_target),
                    },
                )
                return report

            map_id = str(existing["map_id"])
            before_record = _external_id_map_record_from_row(existing)
            resolved_mapping_ref = (
                mapping_ref if has_mapping_ref else existing["mapping_ref"]
            )
            with self.conn:
                self.conn.execute(
                    """UPDATE external_id_maps
                       SET mapping_ref = ?, status = ?, updated_at = ?
                       WHERE map_id = ?""",
                    (resolved_mapping_ref, status, now_ts, map_id),
                )
                updated_row = self.conn.execute(
                    "SELECT * FROM external_id_maps WHERE map_id = ?",
                    (map_id,),
                ).fetchone()
                write_audit_record(
                    self.conn,
                    tx_id=f"tx-external-map-{uuid.uuid4().hex[:12]}",
                    action="UPSERT_EXTERNAL_ID_MAP",
                    actor=actor,
                    target_kind="ExternalIdMap",
                    target_id=map_id,
                    target_revision=target_revision,
                    before_state={"mapId": map_id, **before_record},
                    after_state={
                        "mapId": map_id,
                        **_external_id_map_record_from_row(updated_row),
                    },
                    recorded_at=now_ts,
                )
            report.metadata["mapId"] = map_id
            return report

        key_digest = hashlib.sha256(
            canonical_json([external_system, external_id, external_version]).encode("utf-8")
        ).hexdigest()
        map_id = f"map-{key_digest[:16]}"
        normalized_record = {
            "externalSystem": external_system,
            "externalId": external_id,
            "targetRef": {
                "kind": target_kind,
                "id": target_id,
                "revision": target_revision,
            },
            "status": status,
        }
        if external_version:
            normalized_record["externalVersion"] = external_version
        if mapping_ref is not None:
            normalized_record["mappingRef"] = mapping_ref

        with self.conn:
            self.conn.execute(
                """INSERT INTO external_id_maps (
                       map_id, external_system, external_id, external_version,
                       mapping_ref, target_kind, target_id, target_revision,
                       status, recorded_at, updated_at
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    map_id,
                    external_system,
                    external_id,
                    external_version,
                    mapping_ref,
                    target_kind,
                    target_id,
                    target_revision,
                    status,
                    now_ts,
                    now_ts,
                ),
            )
            write_audit_record(
                self.conn,
                tx_id=f"tx-external-map-{uuid.uuid4().hex[:12]}",
                action="UPSERT_EXTERNAL_ID_MAP",
                actor=actor,
                target_kind="ExternalIdMap",
                target_id=map_id,
                target_revision=target_revision,
                before_state=None,
                after_state={"mapId": map_id, **normalized_record},
                recorded_at=now_ts,
            )
        report.metadata["mapId"] = map_id
        return report

    def list_external_id_maps(
        self,
        *,
        external_system: str | None = None,
        external_id: str | None = None,
        target_kind: str | None = None,
        target_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """只读查询外部编号映射，按规范口径返回确定性排序的记录列表。"""
        sql = """
            SELECT map_id, external_system, external_id, external_version,
                   mapping_ref, target_kind, target_id, target_revision,
                   status, recorded_at, updated_at
            FROM external_id_maps
        """
        conditions: list[str] = []
        params: list[Any] = []
        if external_system is not None:
            conditions.append("external_system = ?")
            params.append(external_system)
        if external_id is not None:
            conditions.append("external_id = ?")
            params.append(external_id)
        if target_kind is not None:
            conditions.append("target_kind = ?")
            params.append(target_kind)
        if target_id is not None:
            conditions.append("target_id = ?")
            params.append(target_id)
        if conditions:
            sql += " WHERE " + " AND ".join(conditions)
        sql += (
            " ORDER BY external_system ASC, external_id ASC, external_version ASC, "
            "target_kind ASC, target_id ASC, target_revision ASC, "
            "COALESCE(mapping_ref, '') ASC, status ASC"
        )
        rows = self.conn.execute(sql, params).fetchall()
        return [_external_id_map_record_from_row(row) for row in rows]

    def resolve_external_id_map(
        self,
        external_system: str,
        external_id: str,
        external_version: str | None = None,
    ) -> dict[str, str] | None:
        """只读按外部编号定位内部目标修订引用。"""
        normalized_version = "" if external_version is None else str(external_version)
        row = self.conn.execute(
            """SELECT target_kind, target_id, target_revision
               FROM external_id_maps
               WHERE external_system = ? AND external_id = ? AND external_version = ?""",
            (external_system, external_id, normalized_version),
        ).fetchone()
        if row is None:
            return None
        return {
            "kind": str(row["target_kind"]),
            "id": str(row["target_id"]),
            "revision": str(row["target_revision"]),
        }
