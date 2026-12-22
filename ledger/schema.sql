-- CDM_UNS 统一关系型账本 Schema（Phase 1：开发期 SQLite / 生产保持 PostgreSQL & SQL Server 兼容）
-- 单一数据库统一承载业务事实、规范关系、Outbox、Inbox、Checkpoint、问题队列与高敏防篡改审计。

PRAGMA foreign_keys = ON;

-- 1. 通用规范对象事实表（按 kind + id + revision 唯一标识）
CREATE TABLE IF NOT EXISTS cdm_objects (
    kind TEXT NOT NULL,
    id TEXT NOT NULL,
    revision TEXT NOT NULL,
    external_version TEXT,
    mapping_ref TEXT,
    data_origin TEXT NOT NULL CHECK (data_origin IN ('production', 'synthetic_demo', 'simulation')),
    authority_status TEXT NOT NULL CHECK (authority_status IN ('approved', 'field_verified', 'candidate_not_approved')),
    temporal_group TEXT NOT NULL CHECK (temporal_group IN ('historical_current_state', 'planned_future', 'projected_suggestion')),
    source_system TEXT NOT NULL,
    source_record_id TEXT NOT NULL,
    source_location TEXT,
    content_sha256 TEXT,
    occurred_at TEXT NOT NULL,
    received_at TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    PRIMARY KEY (kind, id, revision),
    CHECK (NOT (data_origin IN ('synthetic_demo', 'simulation') AND authority_status IN ('approved', 'field_verified')))
);

-- 2. 对象当前最新有效修订指针（支撑 T02 迟到旧修订拒收）
CREATE TABLE IF NOT EXISTS current_object_revisions (
    kind TEXT NOT NULL,
    id TEXT NOT NULL,
    latest_revision TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (kind, id)
);

-- 3. 规范关系边表（一事一主、双端带修订、唯一防重复）
CREATE TABLE IF NOT EXISTS canonical_relations (
    edge_id TEXT PRIMARY KEY,
    relation_family TEXT NOT NULL,
    source_kind TEXT NOT NULL,
    source_id TEXT NOT NULL,
    source_revision TEXT NOT NULL,
    target_kind TEXT NOT NULL,
    target_id TEXT NOT NULL,
    target_revision TEXT NOT NULL,
    write_zone TEXT NOT NULL CHECK (write_zone IN ('official', 'candidate')),
    data_origin TEXT NOT NULL CHECK (data_origin IN ('production', 'synthetic_demo', 'simulation')),
    authority_status TEXT NOT NULL CHECK (authority_status IN ('approved', 'field_verified', 'candidate_not_approved')),
    recorded_at TEXT NOT NULL,
    UNIQUE (relation_family, source_kind, source_id, source_revision, target_kind, target_id, target_revision)
);

-- 3A. 规范关系形成凭据：记录关系由哪个业务动作、来源和责任主体形成
CREATE TABLE IF NOT EXISTS relation_provenance (
    edge_id TEXT PRIMARY KEY,
    action TEXT NOT NULL,
    actor TEXT NOT NULL,
    source_system TEXT,
    source_record_id TEXT,
    occurred_at TEXT,
    formed_at TEXT NOT NULL,
    evidence_json TEXT NOT NULL
);

-- 4. 生产工单冻结上下文表（支撑 MergeRead 快速拼装）
CREATE TABLE IF NOT EXISTS work_orders (
    work_order_id TEXT NOT NULL,
    revision TEXT NOT NULL,
    work_order_code TEXT NOT NULL,
    product_code TEXT NOT NULL,
    assigned_role_id TEXT NOT NULL,
    order_status TEXT NOT NULL,
    product_sn_id TEXT,
    product_sn TEXT,
    adopted_bop_ref_json TEXT NOT NULL,
    frozen_tolerances_json TEXT NOT NULL,
    data_origin TEXT NOT NULL,
    authority_status TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    PRIMARY KEY (work_order_id, revision)
);

-- 5. 过程参数实测记录表（含工单、SN、作业点、公差结论、时间质量与 IoTDB 指针）
CREATE TABLE IF NOT EXISTS process_parameter_records (
    record_id TEXT NOT NULL,
    revision TEXT NOT NULL,
    work_order_id TEXT NOT NULL,
    work_order_revision TEXT NOT NULL,
    product_sn_id TEXT NOT NULL,
    execution_id TEXT NOT NULL,
    role_id TEXT NOT NULL,
    asset_id TEXT,
    point_id TEXT NOT NULL,
    work_point_code TEXT NOT NULL,
    standard_id TEXT NOT NULL,
    standard_revision TEXT NOT NULL,
    measured_value REAL NOT NULL,
    engineering_unit TEXT NOT NULL,
    result_code TEXT NOT NULL CHECK (result_code IN ('PASS', 'FAIL')),
    time_quality_status TEXT NOT NULL CHECK (time_quality_status IN ('OK', 'CLOCK_SKEW_EXCEEDED')),
    clock_skew_ms INTEGER NOT NULL DEFAULT 0,
    iotdb_pointer_json TEXT,
    occurred_at TEXT NOT NULL,
    received_at TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    PRIMARY KEY (record_id, revision)
);

-- 6. 检验与不合格品异常闭环表
CREATE TABLE IF NOT EXISTS inspection_records (
    inspection_id TEXT NOT NULL,
    revision TEXT NOT NULL,
    product_sn_id TEXT NOT NULL,
    execution_id TEXT NOT NULL,
    inspection_result TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    PRIMARY KEY (inspection_id, revision)
);

CREATE TABLE IF NOT EXISTS nonconformances (
    ncr_id TEXT NOT NULL,
    revision TEXT NOT NULL,
    ncr_number TEXT NOT NULL,
    product_sn_id TEXT NOT NULL,
    trigger_kind TEXT NOT NULL,
    trigger_id TEXT NOT NULL,
    trigger_revision TEXT NOT NULL,
    ncr_status TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    PRIMARY KEY (ncr_id, revision)
);

CREATE TABLE IF NOT EXISTS quality_gate_releases (
    gate_release_id TEXT NOT NULL,
    revision TEXT NOT NULL,
    product_sn_id TEXT NOT NULL,
    decision TEXT NOT NULL,
    approver_id TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    PRIMARY KEY (gate_release_id, revision)
);

CREATE TABLE IF NOT EXISTS as_built_relations (
    as_built_id TEXT NOT NULL,
    revision TEXT NOT NULL,
    product_sn_id TEXT NOT NULL,
    work_order_id TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    PRIMARY KEY (as_built_id, revision)
);

-- 7. 事务发件箱（含 T06 数据库级硬 CHECK 约束，即使绕过应用代码也无法插入违规记录）
CREATE TABLE IF NOT EXISTS event_outbox (
    outbox_id TEXT PRIMARY KEY,
    event_id TEXT NOT NULL UNIQUE,
    idempotency_key TEXT NOT NULL UNIQUE,
    environment TEXT NOT NULL CHECK (environment IN ('demo', 'test', 'prod', 'vc', 'sim')),
    namespace TEXT NOT NULL CHECK (namespace IN ('engineering', 'business', 'telemetry')),
    topic TEXT NOT NULL,
    event_type TEXT NOT NULL,
    schema_version TEXT NOT NULL,
    publisher_id TEXT NOT NULL,
    data_origin TEXT NOT NULL CHECK (data_origin IN ('production', 'synthetic_demo', 'simulation')),
    authority_status TEXT NOT NULL CHECK (authority_status IN ('approved', 'field_verified', 'candidate_not_approved')),
    envelope_json TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('PENDING', 'PUBLISHED', 'REJECTED', 'FAILED')) DEFAULT 'PENDING',
    error_message TEXT,
    created_at TEXT NOT NULL,
    published_at TEXT,
    -- T06 三道数据库强制防线：
    CHECK (NOT (data_origin IN ('synthetic_demo', 'simulation') AND authority_status = 'approved')),
    CHECK (NOT (event_type = 'EngineeringBaselineApproved' AND data_origin != 'production')),
    CHECK (NOT (environment = 'prod' AND data_origin != 'production'))
);

-- 8. 幂等消费收件箱（T01）
CREATE TABLE IF NOT EXISTS consumer_inbox (
    consumer_group TEXT NOT NULL,
    event_id TEXT NOT NULL,
    idempotency_key TEXT,
    topic TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('PROCESSED', 'DUPLICATE_IGNORED', 'REJECTED')),
    processed_at TEXT NOT NULL,
    PRIMARY KEY (consumer_group, event_id)
);

-- 9. 消费断点表（T03 断线补齐）
CREATE TABLE IF NOT EXISTS consumer_checkpoint (
    consumer_group TEXT NOT NULL,
    topic TEXT NOT NULL,
    last_sequence_no INTEGER NOT NULL DEFAULT 0,
    last_event_id TEXT,
    last_occurred_at TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (consumer_group, topic)
);

-- 10. 异常与治理拦截问题队列（记录 T02 迟到旧版本 / T07 越权 / T09 未登记点位 / T10 时钟超差）
CREATE TABLE IF NOT EXISTS issue_queue (
    issue_id TEXT PRIMARY KEY,
    test_rule_code TEXT NOT NULL,
    error_code TEXT NOT NULL,
    topic TEXT,
    event_id TEXT,
    summary TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

-- 11. 高敏防篡改链式审计表（记录 BEFORESTATE / AFTERSTATE 与 SHA-256 哈希链）
CREATE TABLE IF NOT EXISTS audit_log (
    audit_seq INTEGER PRIMARY KEY AUTOINCREMENT,
    audit_id TEXT NOT NULL UNIQUE,
    tx_id TEXT NOT NULL,
    action TEXT NOT NULL,
    actor TEXT NOT NULL,
    target_kind TEXT NOT NULL,
    target_id TEXT NOT NULL,
    target_revision TEXT NOT NULL,
    before_state_json TEXT,
    after_state_json TEXT NOT NULL,
    prev_hash TEXT NOT NULL,
    record_sha256 TEXT NOT NULL,
    recorded_at TEXT NOT NULL
);

-- 12. 确定性管道运行轨迹表（记录 TX_ID / EVENT_ID / STOP_INFO）
CREATE TABLE IF NOT EXISTS pipeline_activity (
    activity_id TEXT PRIMARY KEY,
    tx_id TEXT NOT NULL,
    event_id TEXT,
    pipeline_id TEXT NOT NULL,
    stage TEXT NOT NULL,
    status TEXT NOT NULL,
    stop_info TEXT,
    recorded_at TEXT NOT NULL
);

-- 13. 只追加反馈数据层（FDL, Phase 3 Wave 3A）
--     严禁更新或删除已写入记录，严禁借此绕过权威账本修改生产事实
CREATE TABLE IF NOT EXISTS fdl_feedback_records (
    feedback_id TEXT PRIMARY KEY,
    record_type TEXT NOT NULL CHECK (record_type IN ('PROPOSAL', 'DECISION', 'OUTCOME')),
    parent_feedback_id TEXT,
    source_actor_type TEXT NOT NULL CHECK (source_actor_type IN ('AI_AGENT', 'HUMAN', 'SYSTEM')),
    actor_id TEXT NOT NULL,
    target_kind TEXT NOT NULL,
    target_id TEXT NOT NULL,
    summary TEXT NOT NULL,
    context_json TEXT NOT NULL,
    decision_code TEXT,
    created_at TEXT NOT NULL,
    record_sha256 TEXT NOT NULL
);

CREATE TRIGGER IF NOT EXISTS trg_fdl_no_update
BEFORE UPDATE ON fdl_feedback_records
BEGIN
    SELECT RAISE(ABORT, 'FDL_APPEND_ONLY_VIOLATION: fdl_feedback_records forbids UPDATE');
END;

CREATE TRIGGER IF NOT EXISTS trg_fdl_no_delete
BEFORE DELETE ON fdl_feedback_records
BEGIN
    SELECT RAISE(ABORT, 'FDL_APPEND_ONLY_VIOLATION: fdl_feedback_records forbids DELETE');
END;
