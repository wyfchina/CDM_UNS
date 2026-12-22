# 候选版技术基线：SQLite 单机存储与最小技术栈

| 项目 | 内容 |
| --- | --- |
| 状态 | 已接受（Accepted） |
| 日期 | 2026-12-21 |
| 决策人 | 项目负责人 |
| 关联文档 | [ADR 0001：以通用系统契约模拟界定产品候选版](0001-product-candidate-validation-boundary.md)、[产品候选版开发计划](../product-candidate-development-plan.md)、[改造开发方案](../refactor-development-plan.md)、[业务逻辑一致性审查](../business-logic-consistency-review.md) |

## 背景

改造开发方案建议采用 Apache Camel、Temporal、NiFi、Kafka、PostgreSQL、图数据库和 OpenMetadata 等技术，但产品候选版要求每客户独立部署、干净环境可安装可升级、可备份恢复，且 [ADR 0001](0001-product-candidate-validation-boundary.md) 的 Q11 已明确候选版不强制引入重型中间件。

同时，现有实现的数据层是 `ledger/store.py` 中的单连接 `sqlite3`（`check_same_thread=False`，无显式写锁），schema 由各模块在初始化时以 `CREATE TABLE IF NOT EXISTS` 加散落的 `ALTER TABLE` 维护，没有迁移版本表，也没有备份恢复命令。PC-1 即将改造事务边界并向表中加列，PC-5 要求重复安装升级与备份恢复，若技术基线不先定死，同一份代码会出现多种实现假设。

## 决策

以下 B1–B6 为候选版技术基线约束，实施与验收不得自行扩大或缩小范围。

| 编号 | 决策 | 实施与验收含义 |
| --- | --- | --- |
| B1 | 候选版数据存储为单机 SQLite 文件库 | 正式业务事实、动作幂等记录、审计记录、集成调用与数据集、治理配置均存放于单一 SQLite 数据库文件，不引入外部数据库服务。PostgreSQL、图数据库等迁移属于客户环境阶段，不在候选版验收范围。 |
| B2 | 不强制引入重型集成中间件 | Camel、Temporal、NiFi、Kafka、OpenMetadata 等不进入候选版部署包。事件传输沿用现有 MQTT（EMQX）与事务发件箱机制；批量接入沿用文件与设备适配器。 |
| B3 | 单写者串行与显式事务 | 每个账本实例保留单个 SQLite 连接，由进程内可重入锁串行化写操作；启用 WAL 日志模式与 `busy_timeout`。所有正式写入必须经统一的显式事务上下文（`BEGIN IMMEDIATE … COMMIT/ROLLBACK`），业务事实、动作幂等记录与审计记录在同一事务内提交。 |
| B4 | 统一 schema 迁移入口 | 建立 `schema_migrations` 版本表与统一迁移入口，启动时按序执行未应用迁移，失败回滚；禁止业务模块在 import 或初始化阶段散落 `ALTER TABLE`。PC-0 只盘点现状，迁移框架在 PC-1 首个任务落地。 |
| B5 | 备份与恢复使用 SQLite 原生机制 | 备份使用 SQLite backup API 或 `VACUUM INTO` 生成带时间戳的备份文件；恢复前执行 `PRAGMA integrity_check` 并运行冒烟验证。不接受在 WAL 模式下直接拷贝数据库文件作为备份。 |
| B6 | 最小权限切片前置于 PC-1 | 候选版在 PC-1 引入基于静态“角色 → 动作权限”矩阵的接口鉴权，未授权角色默认拒绝，角色沿用 ADR 0001 Q12 的六类最小角色；凭据加密存储、越权测试扩展与部署侧配置在 PC-5 完成。企业单点登录与组织目录仍留待客户环境阶段。 |

## 当前实现与缺口

以下为代码状态截至 commit `637cba4`（2026-12-21）的快照：

- `ledger/store.py` 使用单连接 `sqlite3.connect(..., check_same_thread=False)`，无显式写锁、未设置 WAL 与 `busy_timeout`。
- schema 由各模块 `CREATE TABLE IF NOT EXISTS` 加散落 `ALTER TABLE` 维护（例如 `control_plane/change_governance.py:34`），无 `schema_migrations` 版本表与统一迁移入口。
- 无备份与恢复命令。
- 无角色权限模型，仅有固定字符串角色与发布者白名单。
- `docker-compose.yml` 仅包含 EMQX 与 IoTDB，无业务数据库与外部系统模拟器服务。

以上缺口由 PC-1 与 PC-5 的工作包按 B1–B6 关闭，关闭前不得宣称满足对应验收条件。

**2026-12-21 PC-5 完成后实现状态更新**：B1–B6 已按本 ADR 边界在候选版落地——B1/B2 保持 SQLite 单机与无重型中间件；B3 单连接串行/WAL/busy_timeout 由 PC-1 实现；B4 统一迁移入口已演进至迁移 5 `pc5_security_ops`；B5 在线备份与恢复由 PC-1 账本命令及 PC-5 部署级备份/恢复演练覆盖；B6 静态角色矩阵已扩展 `platform-admin`，凭据加密保护、越权/凭据失效测试与部署侧配置在 PC-5 完成。逐项证据见 [PC-5 门禁记录](../reviews/gate-PC-5.md) 与 [独立部署与运维手册](../operations/deployment-operations.md)。决策边界未变更。

**2026-12-21 PC-6 完成后实现状态更新**：B1/B2 不变；B3 单写者事务继续由统一账本与 BusinessActionService 提供，第二场景历史消耗入账复用同一动作边界；B4 统一迁移入口按序演进至迁移 6 `pc6_lot_impact`（仅新增批次影响场景局部表，不修改核心对象 schema）；B5 备份恢复沿用既有机制；B6 角色矩阵新增第二场景独立角色 `lot-controller` 及批次影响动作，未改变首场景权限边界。第二场景通过场景配置、字段/状态映射与局部适配器实现，复用核心账本、规范关系与 `ClosedLoopService.product_history` 读模型，未引入新中间件或复制的核心实现。逐项证据见 [PC-6 门禁记录](../reviews/gate-PC-6.md)。决策边界未变更。

## 考虑过的选项

- **候选版直接采用 PostgreSQL 与独立数据库服务**：不采用。每客户独立部署会增加安装、升级与备份门槛，超出候选版运维基线；留待客户环境阶段按需迁移。
- **每线程独立连接加唯一约束重试**：不采用。幂等冲突和锁竞争需要在应用层处理重试与顺序，复杂度高于单写者串行，候选版收益不足。
- **沿用分散 `ALTER TABLE` 的做法**：不采用。没有版本记录的 schema 演进无法支撑 PC-1 加列与 PC-5 升级恢复。
- **候选版立即实现完整 RBAC 与企业单点登录**：不采用。企业身份系统接入属于客户环境阶段，候选版只保留可测试的最小权限切片。

## 后果与明确限制

- SQLite 同一时刻只允许一个写者，写并发吞吐受限；候选版不承诺生产性能指标与 SLA（见 ADR 0001 Q13）。
- 同一数据库文件只允许单个平台实例写入；多实例共享同一文件不属于候选版部署形态。
- 若客户环境要求 PostgreSQL 或图数据库，需单独立项评估 SQL 方言与迁移方案，不视为候选版缺陷。
- 角色权限矩阵为静态配置，不包含企业组织目录、岗位映射与代理审批关系。

## 修订记录

| 版本 | 日期 | 说明 |
| --- | --- | --- |
| v1.0 | 2026-12-21 | 建立候选版技术基线：确认 SQLite 单机存储、最小技术栈、单写者事务语义、统一迁移入口、备份恢复方式与最小权限切片。 |
| v1.1 | 2026-12-21 | PC-5 完成后补充 B1–B6 实现状态与证据索引，不改变决策边界。 |
| v1.2 | 2026-12-21 | PC-6 完成后补充迁移 6 与第二场景复用边界说明，不改变决策边界。 |