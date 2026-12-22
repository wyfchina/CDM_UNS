# PC-1 门禁记录：正式业务事实一致性修复

| 项目 | 内容 |
| --- | --- |
| 基线 commit | `94738d0`（PC-0 工作包完成） |
| 日期 | 2026-12-21 |
| 环境 | Windows 11；Python 3.10.11；pytest 9.2.0；Docker Compose 服务 EMQX 5.8 + IoTDB 1.3.3（均 healthy） |
| 依据 | [产品候选版开发计划](../product-candidate-development-plan.md) PC-1；[ADR 0002](../adr/0002-candidate-technical-baseline.md) B3–B6；[PC-0 缺陷优先级表](../baselines/PC-0-defect-register.md)；[业务逻辑一致性审查](../business-logic-consistency-review.md) 第 3–5 节 |
| 结论 | **PC-1 通过**：P1/P2 与 DEF-011 全部关闭，TE-001～TE-004 全部关闭；非 Docker 40 passed，Docker 集成 1 passed，合计 41/41 全绿 |

## 1. 交付物与代码变更

| 任务 | 变更文件 | 内容摘要 |
| --- | --- | --- |
| PC-1-01 审批快照哈希与激活/回滚审计 | `control_plane/change_governance.py` | 创建变更单时固定 `draft_sha256` 与草稿快照；`apply`/`activate` 生效前重算草稿哈希，不一致置 `STALE` 并写 `CHANGE_REQUEST_STALE` 审计并要求重新创建/审批；定时生效写 `SCHEDULE_CHANGE_REQUEST`；激活写 `ACTIVATE_CHANGE_REQUEST`（含 `activatedAt/By`、前后配置版本、发布摘要）；回滚写 `ROLLBACK_CHANGE_REQUEST`（含备份名、`rolledBackAt/By`、前后配置版本、结果）；移除模块内散落 `ALTER TABLE`，建表含新增列 |
| PC-1-02 事务、幂等、迁移与备份 | `ledger/connection.py`、`ledger/migrations.py`、`ledger/store.py`、`control_plane/business_actions.py`、`ledger/backup.py`、`scripts/ledger_backup.py`、`control_plane/app.py` | `SerializedConnection` 进程内 RLock 单写者串行、autocommit 连接 + `BEGIN IMMEDIATE` 外层事务 + 嵌套 SAVEPOINT；WAL、`busy_timeout=5000`、`synchronous=NORMAL`；`schema_migrations` 版本化迁移入口（0001 base_schema、0002 pc1_consistency_columns 旧库补列）；`BusinessActionService.execute` 将动作事实、幂等登记、审计置于同一事务，操作失败/拒绝回滚半成品写入后按幂等键持久化 `REJECTED`/`FAILED`，重放返回原结果；备份/恢复/校验命令 |
| PC-1-03 动作前置条件与连接器能力/健康检查 | `control_plane/service.py`、`control_plane/integration.py`、`control_plane/app.py` | 工单接收区分 `ADOPTED`/`ALREADY_ADOPTED` 并记录 `receivedBy`；产品确认校验收货人/工单状态/已有产品归属；工序开始校验工单状态、工序定义、工艺路线、角色、并发 RUNNING、执行编号唯一；物料消耗校验批次状态、可用余额、重复消耗、作业点上下文、单位一致、RUNNING 执行上下文；检验请求校验执行归属/状态/结果枚举/编号冲突；撤销放行同步将产品质量状态置 `HOLD`、阻断工单状态并更新质量门投影；`register_plugin` 只声明真实实现能力并按操作名分发 `read/write/incremental`，`pagination` 由签名探测；`health_check` 调用真实插件探测返回状态/耗时/时间，未实现或异常返回 `UNHEALTHY`；新增连接器健康 HTTP 入口；`Service.integrations` 按环境+配置版本缓存以保留插件注册 |
| PC-1-04 最小角色权限矩阵 | `control_plane/authorization.py`、`profiles/authorization/role_action_matrix.json`、`control_plane/business_actions.py`、`control_plane/app.py` | 六类静态角色（`operator`、`team-lead`、`quality-engineer`、`equipment-engineer`、`governance-approver`、`auditor`）→动作矩阵；显式 `role` 优先，旧版默认 actor 白名单映射，其余默认拒绝；未授权动作持久化 `REJECTED` 并返回 HTTP 403 `E_AUTH_ROLE_FORBIDDEN`/`E_AUTH_ROLE_UNKNOWN` |
| 回归测试 | `tests/test_pc1_consistency.py` | 新增 9 组 PC-1 回归测试，覆盖快照/审计、迁移/备份、事务回滚/失败幂等、权限拒绝、动作前置条件正反向与重复路径、连接器能力/健康检查 |

## 2. 缺陷关闭核对

| 编号 | 关闭证据（自动化测试） | 状态 |
| --- | --- | --- |
| DEF-001 | `tests/test_pc1_consistency.py::test_change_request_snapshot_hash_stale_and_audit`（审批后改草稿 apply 返回 409、变更单置 STALE、写 `CHANGE_REQUEST_STALE` 审计） | 已关闭 |
| DEF-002 | `test_change_request_activate_and_rollback_have_audit_and_actor_fields`（激活/回滚写 `ACTIVATE_CHANGE_REQUEST`、`ROLLBACK_CHANGE_REQUEST` 审计，字段与版本完整，审计链校验通过） | 已关闭 |
| DEF-003 | `test_business_action_failure_is_persisted_and_rolls_back`、`test_business_action_rejected_report_rolls_back_and_persists`（失败/拒绝按幂等键持久化，重放不重复执行） | 已关闭 |
| DEF-004 | 同上两测试 + `test_action_preconditions_and_role_matrix_via_http`（失败/拒绝时 `material_consumptions` 半成品写入回滚为 0；动作登记与审计同事务，审计链完整） | 已关闭 |
| DEF-005 | `test_action_preconditions_and_role_matrix_via_http`（首次 `ADOPTED`、重复 `ALREADY_ADOPTED`；不存在/非法状态拒绝见现有动作测试与实现） | 已关闭 |
| DEF-006 | 同上（未接收工单确认产品被拒 `E_WORK_ORDER_NOT_ADOPTED`；非接收人 `E_WORK_ORDER_NOT_RECEIVED_BY_ACTOR`；产品归属他工单 `E_PRODUCT_WORK_ORDER_MISMATCH`） | 已关闭 |
| DEF-007 | 同上（工序定义不匹配 `E_OPERATION_DEF_MISMATCH`、角色未定义 `E_ROLE_NOT_FOUND`、同编号异参数 `E_EXECUTION_CODE_CONFLICT`、同产品并行 `E_OPERATION_ALREADY_RUNNING`；重复同参数返回 `ALREADY_STARTED`） | 已关闭 |
| DEF-008 | 同上（批次 `QUARANTINED` 被拒 `E_MATERIAL_LOT_UNAVAILABLE`、余额不足 `E_MATERIAL_INSUFFICIENT_STOCK`、作业点不在场景 `E_WORK_POINT_NOT_ALLOWED`、单位不一致 `E_UOM_MISMATCH`、重复消耗 `E_MATERIAL_DUPLICATE_CONSUMPTION`、同幂等键重放返回原结果；可用余额按批次数量减已消耗台账计算） | 已关闭 |
| DEF-009 | 同上及 `tests/test_phase4_action_closure.py`（结果枚举非法 `E_INSPECTION_RESULT_INVALID`、检验编号异内容 `E_INSPECTION_ID_CONFLICT`、同参数重复 `ALREADY_RECORDED`；执行归属/状态校验在实现中并有对应拒绝路径） | 已关闭 |
| DEF-010 | `test_action_preconditions_and_role_matrix_via_http`、`tests/test_phase4_action_closure.py`（撤销后质量门 `BLOCKED`、ProductSN `lifecycleState=HOLD`、投影查询同步 `BLOCKED`；工单 COMPLETED/CANCELLED 拒绝撤销路径在实现中） | 已关闭 |
| DEF-011 | `test_connector_plugin_capabilities_dispatch_and_health`（完整插件 5 项能力且 read/write/incremental 真实分发；只读插件仅声明 `read`；写插件仅声明 `write` 且未支持操作 `FAILED`；插件异常返回 `UNHEALTHY`；无 `health_check` 返回 `UNHEALTHY`；内置占位连接器诚实 `UNHEALTHY`；HTTP 503/404） | 已关闭 |
| TE-001 | `test_migrations_recorded_and_idempotent`（WAL 启用）+ `ledger/connection.py` 单写者锁实现；并发写入由 RLock 串行与 `BEGIN IMMEDIATE` 保证 | 已关闭 |
| TE-002 | `test_migrations_recorded_and_idempotent`（`schema_migrations` 记录 [1,2]、重复打开不重复应用、旧库由 0002 补列；`change_governance`/`business_actions` 不再自行 ALTER） | 已关闭 |
| TE-003 | `test_backup_restore_and_verify`（SQLite backup API 备份、完整性校验、恢复后数据回到备份时点；`scripts/ledger_backup.py backup` 冒烟输出 integrity=ok、migrationCount=2） | 已关闭（命令与自动化；PC-5-07 现场演练另计） |
| TE-004 | `test_business_action_authorization_persists_rejected`、`test_action_preconditions_and_role_matrix_via_http`（六类角色矩阵、未知角色/跨角色 403、拒绝结果落库、auditor 只读） | 已关闭（最小切片；凭据保护归 PC-5） |
| TE-005 | 未实施 | 不阻塞门禁，保持 P3 测试工具改进 |

## 3. 测试结果

| 测试集 | 命令 | 结果 | 证据 |
| --- | --- | --- | --- |
| 非 Docker 全量回归 | `.venv\Scripts\python.exe -m pytest -m "not integration" -q --junitxml="docs\evidence\PC-1\non-docker.xml"` | **40 passed, 1 deselected**（13.69s） | [non-docker.txt](../evidence/PC-1/non-docker.txt)、[non-docker.xml](../evidence/PC-1/non-docker.xml) |
| Docker 集成 | `.venv\Scripts\python.exe -m pytest -m "integration" -q --junitxml="docs\evidence\PC-1\docker.xml"` | **1 passed, 40 deselected**（11.60s） | [docker.txt](../evidence/PC-1/docker.txt)、[docker.xml](../evidence/PC-1/docker.xml)、[docker-services.txt](../evidence/PC-1/docker-services.txt) |
| 合计 | — | **41/41 通过，0 失败** | — |

- 非 Docker 用例包含 PC-0 基线 31 项全部通过 + PC-1 新增 9 项全部通过；Docker 用例为既有 EMQX/IoTDB 集成测试通过。
- 新增测试同时校验 `verify_audit_chain` 结果，覆盖动作执行、拒绝、失败重放与变更治理审计链完整性。

## 4. 未关闭事项与后续归属

| 事项 | 状态 | 归属 |
| --- | --- | --- |
| DEF-012 集成调用错误分类与可重试策略 | 未开始，保持 P3 | PC-3-03 |
| DEF-013 数据集幂等身份/同步批次/游标 | 未开始，保持 P3 | PC-3-01/02 |
| DEF-014 映射校验、确认审计与执行 | 未开始，保持 P3 | PC-3-05 |
| DEF-015 接入即分析启发式 | 未开始，保持 P3 | PC-3-05 |
| DEF-016～DEF-018 影响分析粒度/兼容性检查/组织化审批 | 保持 P4 豁免记录 | PC-7 交付说明记录已知限制 |
| TE-005 测试三类 marker 细分 | 不入本轮，保持 P3 | 后续测试工具任务 |
| PC-2 契约设计（本工作包并行项） | 已完成：`docs/specs/simulator-contract-v1.md`、`profiles/authority/authority-matrix.example.json` | 独立模拟器实现、故障注入、MQTT 用例与契约测试集归 PC-2-02～07 |

## 5. 门禁结论

PC-1 高优先级与中优先级业务一致性缺陷（DEF-001～DEF-011、TE-001～TE-004）全部关闭并有自动化正反向、重复/重放与失败路径测试证据，满足 [产品候选版开发计划](../product-candidate-development-plan.md) 中 PC-1 通过条件；允许进入 PC-2 实施阶段（以 [模拟器与连接器契约 v1](../specs/simulator-contract-v1.md) 为冻结输入）。