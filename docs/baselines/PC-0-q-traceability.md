# PC-0 Q1–Q15 追踪表

| 项目 | 内容 |
| --- | --- |
| 基线 commit | `637cba4`（tag `pc0-baseline`） |
| 日期 | 2026-12-21 |
| 依据 | [ADR 0001](../adr/0001-product-candidate-validation-boundary.md) Q1–Q15、[ADR 0002](../adr/0002-candidate-technical-baseline.md)、[业务逻辑一致性审查](../business-logic-consistency-review.md)、[PC-0 基线测试报告](PC-0-baseline.md) |

## 1. 状态口径

| 状态 | 含义 |
| --- | --- |
| 已具备 | 基线 commit 上已有实现或已确立口径，且有对应任务负责最终验收 |
| 缺陷 | 有实现但存在审查确认的缺口，需要修复并补自动化回归 |
| 未实现 | 基线 commit 上尚无可验收实现 |
| 依赖客户环境 | 不属于候选版验收范围，只能在客户测试环境或现场完成 |

## 2. 追踪矩阵

| 编号 | 决策摘要 | 当前状态 | 对应实现任务 | 可验证证据与验收方式 |
| --- | --- | --- | --- | --- |
| Q1 | 目标是产品候选版 | 已具备（口径已确立） | PC-7-01 总验收；所有工作包按候选版边界交付 | ADR 0001 状态“已接受”；PC-7 门禁记录 `docs/reviews/gate-PC-7.md` 显式声明“产品候选版”边界 |
| Q2 | 使用通用外部系统模拟器 | 未实现 | PC-2-01 连接器契约与模拟业务契约；PC-2-02 独立模拟器服务；PC-2-03 故障注入 | 模拟器服务代码与契约文档 `docs/specs/simulator-contract-v1.md`；模拟契约测试报告（正常、超时、重复投递、业务拒绝、凭据失效） |
| Q3 | 验收至少一个完整制造闭环 | 缺陷（部分具备） | PC-1-03 动作约束（DEF-006～DEF-010）；PC-2 契约与模拟器；PC-4-01 闭环场景配置与联调；PC-4-02 故障路径与单件追溯 | 现有 `tests/test_phase4_action_closure.py` 仅覆盖模拟工位；PC-4 后需新增模拟器中到端验收测试与 PC-4 门禁记录 |
| Q4 | 权威归属按客户配置 | 未实现 | PC-2-04 定义可配置权威归属矩阵（对象/字段来源、动作权威、读方向、写范围、版本语义）；PC-3-05 按矩阵执行写入边界 | 示例权威归属矩阵配置文件与测试；越权写入被拒绝和“权威系统确认”路径的自动化测试 |
| Q5 | 修复已审查的高优先级业务缺口后才可称候选版 | 缺陷 | PC-1-01 审批与审计（DEF-001、DEF-002）；PC-1-02 事务与幂等（DEF-003、DEF-004、TE-001～TE-003）；PC-1-03 动作约束与权限切片（DEF-005～DEF-011、TE-004） | [PC-0 缺陷优先级表](PC-0-defect-register.md) 中 P1–P3 项全部关闭；每项缺陷对应正向/反向/重复/并发/失败路径测试，见 `docs/evidence/PC-1/` |
| Q6 | 首版覆盖同步与异步交互 | 未实现（通道已有，契约未建） | PC-2-01 REST 请求/响应契约；PC-2-05 MQTT 异步事件样例与用例；PC-4-02 闭环中同步与异步路径验证 | 现有 MQTT 管道测试（`test_integration_t01_t10.py`、`test_phase2_wave2c.py`）只证明通道可用；PC-2 契约测试集需同时含 REST 与 MQTT 用例报告 |
| Q7 | 模拟器独立部署 | 未实现 | PC-2-06 模拟器独立服务纳入 `docker-compose.yml`，支持重置与故障注入 | `docker compose ps` 显示模拟器服务；重启后重置到一致状态的测试记录 |
| Q8 | 交付可复用的连接器契约测试集 | 未实现 | PC-2-07 契约测试集与可导出报告；PC-2-08 客户测试环境配置入口 | 版本化测试入口与报告样本；切换模拟器/客户环境只改配置的演示记录 |
| Q9 | 保留源版本和制造历史 | 缺陷（部分具备） | PC-3-01 数据集按连接器+源记录+源版本建立幂等身份；PC-3-02 保存同步批次、接收时间与增量游标；PC-4-03 源修订不覆盖已发生履历 | 现有账本版本与审计（`test_ledger_and_pipeline.py`、`test_phase3_wave3a.py`）可复用；代码中暂无 `source_version` 字段，PC-3 增加约束与测试；PC-4 覆盖源系统修订用例 |
| Q10 | 外部系统未确认时不得报告动作成功 | 缺陷 | PC-3-03 错误分类（认证/业务拒绝/超时/暂时故障）与可重试策略；PC-3-04 外部调用状态（待处理/失败/需对账）与幂等续传；DEF-012 | 集成调用测试：模拟器拒绝/超时/未确认时不得出现 SUCCEEDED；对账与重试历史可查询 |
| Q11 | 首版为每客户独立部署 | 未实现 | PC-5-01 每客户独立部署配置（工厂/站点可配，SQLite 单实例）；PC-5-02 干净环境安装与升级流程 | 干净环境安装/升级演示记录与 PC-5 门禁；ADR 0002 B1/B2 已定不做重型中间件 |
| Q12 | 首版具备最小安全基线 | 未实现 | PC-1-04 静态角色→动作权限矩阵与默认拒绝（ADR 0002 B6）；PC-5-03 连接器凭据保护（加密存储、最小权限）；PC-5-04 越权、凭据缺失/失效测试扩展 | 六类最小角色矩阵配置与越权拒绝测试（PC-1 起）；凭据保护与失效测试（PC-5 门禁） |
| Q13 | 首版具备基本部署运维能力 | 未实现 | PC-1-02 迁移框架与备份/恢复命令（ADR 0002 B4/B5）；PC-5-05 重复安装与升级；PC-5-06 健康检查与结构化日志；PC-5-07 备份恢复演练 | 无 `schema_migrations` 表、无备份命令、无安装脚本（基线事实）；PC-1 交付迁移/备份测试，PC-5 交付安装升级与恢复演练记录 |
| Q14 | 显示分级验证状态 | 未实现 | PC-7-02 UI 与交付文档显示“模拟契约已验证”，列明环境、场景、协议、用例和证据范围；PC-4/PC-6 各场景结果接入状态展示 | 代码与前端检索无分级验证状态实现（基线事实）；PC-7 门禁需附 UI 截图与证据清单 |
| Q15 | 第二个不同场景是产品化门槛 | 未实现 | PC-4 开始前落 `docs/adr/0003-scenario-2-decision.md`（建议物料批次影响分析）；PC-6-01 第二场景配置与映射；PC-6-02 场景隔离与全量回归；PC-6-03 不修改核心逻辑的复用验证 | `data/scenarios/` 当前仅 `pilot-tightening-helium.json` 一个场景；PC-6 门禁需两个场景独立运行与隔离测试证据 |

## 3. 覆盖检查

- Q1–Q15 每项均有至少一个实现任务和可验证证据，无孤儿决策。
- 当前状态统计：已具备 1 项（Q1）；缺陷 4 项（Q3、Q5、Q9、Q10）；未实现 10 项（Q2、Q4、Q6、Q7、Q8、Q11、Q12、Q13、Q14、Q15）；依赖客户环境 0 项（该类事项不属候选版验收，如厂商兼容、SSO、FAT/SAT 另见计划第 5 节）。
- 所有“未实现/缺陷”项的任务均落在 PC-1 至 PC-7 内，不新增计划外工作包；客户环境阶段事项不计入本表完成度。

## 4. 与缺陷优先级表的关系

- Q5 的具体缺陷条目编号、优先级、归属与关闭判据见 [PC-0 缺陷优先级表](PC-0-defect-register.md)。
- Q9、Q10、Q12、Q13 对应的技术基线缺口以 `TE-xxx` 编号记录在同一张缺陷表的第 2 节。

## 5. PC-1 完成与 PC-2 契约设计后的状态更新（2026-12-21）

> 第 2 节为 PC-0 基线 commit `637cba4` 的历史快照，保持不改写；本节记录后续进展与证据索引。

| 编号 | 最新状态 | 说明与证据 |
| --- | --- | --- |
| Q2 | 契约设计完成，模拟器实现未开始 | 契约冻结见 [模拟器与连接器契约 v1](../specs/simulator-contract-v1.md)；PC-2-02～07 待实施 |
| Q4 | 契约与示例配置完成，执行校验未开始 | [权威归属矩阵示例](../../profiles/authority/authority-matrix.example.json) 已覆盖对象/字段来源、动作权威、读取方向、写入范围与版本语义；PC-3-05 执行写入边界 |
| Q5 | PC-1 已通过（P1/P2 与 DEF-011、TE-001～TE-004 关闭） | 见 [PC-1 门禁记录](../reviews/gate-PC-1.md) 与 `docs/evidence/PC-1/`，合计 41/41 通过 |
| Q6 | 契约设计完成（REST + MQTT 最小集） | 契约第 4、5 节；模拟器实现与 MQTT 契约用例归 PC-2-02/05 |
| Q12 | 最小角色矩阵已落地（PC-1-04） | `profiles/authorization/role_action_matrix.json`、`control_plane/authorization.py`；凭据保护与失效测试仍归 PC-5 |
| Q13 | 迁移框架与备份/恢复命令已落地（PC-1-02） | `ledger/migrations.py`、`ledger/backup.py`、`scripts/ledger_backup.py`；安装/升级与恢复演练仍归 PC-5 |
| Q10 | 部分推进：DEF-011 连接器能力/健康检查已关闭 | 错误分类与对账状态（DEF-012、PC-3-03/04）仍待 PC-3 |
## 6. PC-2 完成后的状态更新（2026-12-21）

> 第 2 节保持 PC-0 基线快照不改写；PC-2 交付与门禁证据见 [PC-2 门禁记录](../reviews/gate-PC-2.md) 与 `docs/evidence/PC-2/`。

| 编号 | 最新状态 | 说明与证据 |
| --- | --- | --- |
| Q2 | PC-2 已通过（模拟器与故障注入已实现） | 独立服务 `simulator/`（FastAPI、固定样例、重置、8 类故障档）；契约测试报告 13/13 通过；非 Docker 44 passed + Docker 集成 3 passed |
| Q4 | 契约与示例配置完成，执行校验未开始 | [权威归属矩阵示例](../../profiles/authority/authority-matrix.example.json)；PC-3-05 执行写入边界 |
| Q6 | PC-2 已通过（REST + MQTT 契约与模拟器实现/用例已交付） | `docs/specs/simulator-contract-v1.md` 第 4–5 节；REST/MQTT 契约用例 13/13 通过；MQTT 经 EMQX 与控制面消费者实测（重复投递去重）；PC-4 闭环验证仍归 PC-4-02 |
| Q7 | PC-2 已通过（模拟器独立部署） | `docker-compose.yml` 的 `simulator` 服务独立容器且 healthy；重启后 reset 哈希一致（`docs/evidence/PC-2/restart-reset.txt`） |
| Q8 | PC-2 已通过（契约测试集与客户环境配置入口） | `contract_tests/suite.py`、`scripts/run_contract_tests.py`、`profiles/contract/environment.example.json`、`profiles/contract/environment.customer.example.json`；可导出 JSON 报告 `docs/evidence/PC-2/contract-report.json` |
| Q10 | 部分推进：契约错误分类与模拟器故障语义已冻结并实测；控制面调用状态与对账仍待 PC-3 | `docs/specs/simulator-contract-v1.md` 3.4 节与 6.2 节；PC-3-03/04 与 DEF-012 |

## 7. PC-3 完成后的状态更新（2026-12-21）

> 第 2 节保持 PC-0 基线快照不改写；PC-3 交付与门禁证据见 [PC-3 门禁记录](../reviews/gate-PC-3.md) 与 `docs/evidence/PC-3/`。

| 编号 | 最新状态 | 说明与证据 |
| --- | --- | --- |
| Q4 | PC-3 已通过（权威归属矩阵执行校验与写入边界落地） | 映射校验绑定权威矩阵字段与写作用域；候选提升校验对象/字段来源与动作 `writeScope`，越权进入隔离并持久化；T06 下模拟/合成来源对象提升后保持 `candidate_not_approved`；见 `tests/test_pc3_semantics.py` |
| Q6 | PC-2 已通过（REST + MQTT 契约与模拟器实现/用例已交付） | REST 连接器插件 `adapters/simulator_rest.py` 与模拟器故障包络解析在 PC-3 接入真实执行语义；契约 13/13 通过；PC-4 闭环验证仍归 PC-4-02 |
| Q8 | PC-2 已通过（契约测试集与客户环境配置入口） | PC-3 重新运行契约报告 13/13 通过，见 `docs/evidence/PC-3/contract-report.json` |
| Q9 | PC-3 已通过（数据集幂等身份、同步批次、接收时间与游标已落地） | 迁移 3 `integration_datasets`/`integration_sync_batches`/`integration_sync_cursors`；`UNIQUE(connector_id, source_record_id, source_version)`；重复同步不新增数据集；源修订不覆盖已发生履历仍归 PC-4-03 |
| Q10 | PC-3 已通过（DEF-012 关闭；外部调用状态、续传与人工对账已落地） | 错误分类、指数退避与最大总耗时、写超时/写连接中断进入 `NEEDS_RECONCILIATION`、`PENDING` 续传原幂等键、人工裁定与审计；`tests/test_pc3_semantics.py` 与 Docker 实跑覆盖 |
| Q13 | PC-3 迁移 3 可重复升级与备份计数已回归 | `tests/test_pc1_consistency.py` 与 `test_pc3_migration_3_upgrades_existing_database` 验证旧库升级保留数据、去重身份、备份/恢复覆盖迁移 3；独立部署与恢复演练仍归 PC-5 |
| Q14 | 不变：仍归 PC-7-02 分级验证状态展示 | PC-3 模拟器状态与证据可供后续接入展示，但 UI 显示未开始 |

## 8. PC-4 完成后的状态更新（2026-12-21）

> 第 2 节保持 PC-0 基线快照不改写；PC-4 交付与门禁证据见 [PC-4 门禁记录](../reviews/gate-PC-4.md) 与 `docs/evidence/PC-4/`。

| 编号 | 最新状态 | 说明与证据 |
| --- | --- | --- |
| Q3 | PC-4 已通过（首个可配置单件制造闭环端到端完成） | `data/scenarios/pilot-tightening-helium.json` 的 `closedLoop` 配置驱动 14 步闭环（工单/工艺/工序/批次读取与映射确认、接单、产品确认、工序开始、参数记录、物料消耗、检验、质量放行、履历查询）；`tests/test_pc4_closed_loop.py` 7 项非 Docker 测试与 `tests/test_pc4_simulator_integration.py` Docker 实跑通过；非 Docker 58 passed + Docker 5 passed |
| Q4 | PC-4 补充 BOPRoute/OperationDefinition 权威归属并继续执行写入边界 | 权威矩阵新增 `BOPRoute`/`OperationDefinition`（PLM 权威）；闭环读取均经数据集→已确认映射→只读候选→经校验正式对象；模拟来源对象保持 `candidate_not_approved`；源修订非法候选进入隔离且不写新修订 |
| Q6 | PC-4 已通过（同步与异步路径在闭环中验证） | 同步路径：模拟器 REST 写入确认后才推进本地正式事实，超时/拒绝/认证失败停在对账/拒绝/失败状态且不误写事实；异步路径：`handle_async_event` 覆盖重复忽略、迟到隔离、同时间冲突隔离，写入 `issue_queue` 与审计；`POST /api/v1/closed-loop/async-events` 路由测试通过；契约报告 13/13（含 MQTT）通过 |
| Q9 | PC-4 已通过（源修订不覆盖已发生履历，制造履历可追溯到源记录与形成动作） | `product_history()` 返回 12 条事实与 13 条规范关系，每条事实附来源系统/源记录/源版本/发生接收记录时间/责任主体/形成动作/外部确认/审计证据且 `provenanceComplete=true`；`apply_work_order_source_revision()` 仅合入允许字段、旧修订不可变、产品履历固定旧修订；`tests/test_pc4_closed_loop.py` 覆盖 |
| Q15 | ADR 0003 已接受，第二场景锁定为物料批次影响分析；实现仍归 PC-6 | [ADR 0003](../adr/0003-scenario-2-decision.md) 已记录对象/关系方向/状态机/质量规则/交互方式差异判据与复用约束；当前 `data/scenarios/` 仍只有首场景，PC-6 需实现第二场景配置、场景隔离与不修改核心逻辑的复用验证 |
| Q14 | 不变：仍归 PC-7-02 分级验证状态展示 | PC-4 提供闭环与履历证据索引，但 UI 与交付文档分级验证状态展示未开始 |


## 9. PC-5 完成后的状态更新（2026-12-21）

> 第 2 节保持 PC-0 基线快照不改写；PC-5 交付与门禁证据见 [PC-5 门禁记录](../reviews/gate-PC-5.md)、[独立部署与运维手册](../operations/deployment-operations.md) 与 `docs/evidence/PC-5/`。

| 编号 | 最新状态 | 说明与证据 |
| --- | --- | --- |
| Q11 | PC-5 已通过（每客户独立部署配置与工厂/站点支持落地） | `profiles/deployment/customer-a-deployment.example.json` 定义独立部署身份与 `factory-a/site-x`、`factory-demo/site-alpha`；`load_deployment_profile` 强校验 SQLite 单实例与站点配置一致；`install_deployment`/`upgrade_deployment`/`activate_deployment_site` 在干净根安装升级与切换站点且复用同一 SQLite 账本；`tests/test_pc5_deployment_security.py` 覆盖 |
| Q12 | PC-5 已通过（最小安全基线补齐） | 角色矩阵新增 `platform-admin` 并扩展闭环/源修订动作；管理接口与闭环路由强制请求头鉴权、未知角色/越权 403；凭据保险库加密存储、轮换/吊销/过期/连接器不匹配/主密钥缺失/密文篡改/错误主密钥均明确拒绝且明文不落库/审计/日志/备份；`test_pc5_credential_vault_encryption_lifecycle_and_no_plaintext_leak`、`test_pc5_closed_loop_credential_ref_fail_closed_on_missing_expired_revoked_and_external_reject`、`test_pc5_api_role_authorization_health_and_structured_logs` 覆盖 |
| Q13 | PC-5 已通过（部署运维基线形成闭环） | 重复安装/重复升级幂等、降级与身份冲突拒绝；`GET /api/v1/health` 聚合数据库/迁移/审计链/SQLite 单实例/日志检查，新增 `live`/`ready`；JSONL 结构化日志带 `X-Request-Id` 且敏感字段打码；部署级备份（不含主密钥）可恢复到原根与干净根且恢复后数据与凭据可用，缺失/错误主密钥与损坏备份拒绝；[独立部署与运维手册](../operations/deployment-operations.md) 记录演练步骤 |
| Q15 | PC-6 已通过（第二场景复用验证完成） | 按 [ADR 0003](../adr/0003-scenario-2-decision.md) 实现物料批次影响分析：独立场景/站点/部署配置、字段与状态映射、`LotImpactService` 局部适配器、迁移 6 场景局部表、第二套模拟样例与事件；反向影响闭包复用核心账本/规范关系/业务动作与 `product_history`，数量平衡与缺口显式报告，不完整批次阻止围堵；未改核心对象 schema、首场景配置/映射/权限边界。`test_pc6_lot_impact.py` 8 项 + 场景级全量回归 73 passed（非 Docker）+ 5 passed（Docker）= 78/78，契约 13/13，详见 [PC-6 门禁记录](../reviews/gate-PC-6.md) |
| Q14 | 不变：仍归 PC-7-02 分级验证状态展示 | PC-5 仅完成部署与运维基线，UI 与交付文档分级验证状态展示未开始 |


## 10. PC-6 状态记录（2026-12-21）

| Q | 状态 | 证据 |
| --- | --- | --- |
| Q15 | PC-6 已通过（第二场景复用验证完成） | 物料批次影响分析以场景配置/字段状态映射/局部适配器实现；两个场景独立配置运行，首场景配置、事实、映射与权限边界不被覆盖；完整/不完整批次数量平衡与影响范围完整性分别显式报告；事件重复/冲突/隔离后消耗拒绝受控；复用边界核对见 [PC-6 门禁记录](../reviews/gate-PC-6.md) 第 1、2 节，测试证据见 `docs/evidence/PC-6/` |
| Q1–Q14 | 沿用既有状态（无回归） | 非 Docker 全量 73 passed + Docker 集成 5 passed（78/78），契约报告 13/13 passed；[PC-6 门禁记录](../reviews/gate-PC-6.md) 第 3 节 |

- 本节不改写前文基线原文；PC-6 新增测试与证据见 `tests/test_pc6_lot_impact.py` 与 `docs/evidence/PC-6/`。


## 11. PC-7 状态记录（2026-12-22）

| Q | 状态 | 证据 |
| --- | --- | --- |
| Q1–Q15 | **PC-7 总验收全部满足（产品候选版 0.2.0，仅模拟契约已验证）** | 按 [PC-7 门禁记录](../reviews/gate-PC-7.md) 第 1 节逐项评审；[测试与缺陷报告](../reviews/test-and-defect-report.md)；非 Docker 76 passed + Docker 集成 5 passed（81/81），契约 13/13；证据 `docs/evidence/PC-7/` |
| Q14 | PC-7 已通过（分级验证状态展示闭环） | `GET /api/v1/validation/status`、`profiles/validation/candidate-validation-v1.json`、前端顶栏徽标/运维卡片/验证弹窗显示“模拟契约已验证 / 客户测试环境已验证（未执行）/ 现场验收已完成（未执行）”，列明环境、两场景、REST/MQTT/控制面协议、用例与证据；`test_pc7_validation_status_endpoint_ui_and_version_guards` 覆盖；[验证状态报告](../releases/validation-status-0.2.0.md) |
| Q5 缺陷 | 前置缺陷全部关闭，P4 豁免已记录 | DEF-001～DEF-015、TE-001～TE-004 全部关闭；DEF-016～DEF-018 按 P4 在 [已知限制与豁免记录](../releases/known-limitations.md) 记录豁免，TE-005 为可选改进不阻塞门禁 |

- 本节不改写前文基线原文；PC-7 新增测试与证据见 `tests/test_pc7_candidate_acceptance.py` 与 `docs/evidence/PC-7/`。
