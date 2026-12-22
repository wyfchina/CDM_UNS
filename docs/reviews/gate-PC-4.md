# PC-4 门禁记录：贯通首个可配置单件制造闭环并保留履历凭据

| 项目 | 内容 |
| --- | --- |
| 基线 commit | `14f502f`（PC-3 完成：连接、映射和同步具备真实可执行语义） |
| 日期 | 2026-12-21 |
| 环境 | Windows 11；Python 3.10.11；pytest 9.2.0；Docker Compose 服务 EMQX 5.8（healthy）+ Apache IoTDB 1.3.3（healthy）+ simulator 独立容器（已重建，healthy） |
| 依据 | [产品候选版开发计划](../product-candidate-development-plan.md) PC-4；[ADR 0001](../adr/0001-product-candidate-validation-boundary.md) Q3/Q4/Q6/Q9/Q10/Q15；[ADR 0003](../adr/0003-scenario-2-decision.md)；[模拟器与连接器契约 v1](../specs/simulator-contract-v1.md)；[权威归属矩阵示例](../../profiles/authority/authority-matrix.example.json) |
| 结论 | **PC-4 通过**：可配置单件制造闭环在模拟 ERP/MES/PLM/QMS/WMS 契约上端到端完成；超时、业务拒绝、认证失败、重复请求/重复事件、迟到与冲突事件、外部确认缺失路径均产生明确定义状态且不误写正式事实；单件履历可返回到源记录、版本、形成动作和审计证据，源系统后续修订不覆盖已发生履历；ADR 0003 已锁定第二场景为物料批次影响分析。非 Docker 58 passed + Docker 集成 5 passed（合计 63/63）；契约测试报告 13/13 passed，`datasetSha256` 与 PC-3 一致 |

## 1. 交付物与代码变更

| 任务 | 变更文件 | 内容摘要 |
| --- | --- | --- |
| PC-4-01 可配置单件制造闭环场景与编排 | `data/scenarios/pilot-tightening-helium.json`、`control_plane/closed_loop.py`、`control_plane/app.py` | 场景新增 `closedLoop` 配置（loopId `pilot-tightening-helium-loop-v1`、模拟器连接器 `sim-erp/sim-mes/sim-plm/sim-qms/sim-wms`、操作者/质量/设备/数据管家角色、工单/产品/工艺/批次/执行/检验/质量门标识、映射定义、公差标准、过程参数样例）；`ClosedLoopService` 实现 14 步闭环：工单读取与映射确认 → 工艺路线读取 → 工序定义读取 → 物料批次读取 → 工单采用工艺与冻结公差（`ATTACH_WORK_ORDER_PROCESS`，规范边 `WORK_ORDER_ADOPTS_BOP`）→ MES 接收确认后本地接收 → 产品确认 → 产品读取回验 → 工序开始 → 过程参数记录 → 物料消耗 → 检验请求与结果 → 质量放行与 AsBuilt 锁定 → 制造履历摘要；运行与步骤持久化到 `closed_loop_runs`/`closed_loop_steps`；新增 `GET /api/v1/closed-loop/config`、`POST /api/v1/closed-loop/run`、`POST /api/v1/closed-loop/runs/{run_id}/resume`、`GET /api/v1/closed-loop/runs/{run_id}`、`GET /api/v1/traceability/products/{product_sn_id}` 等 HTTP 接口 |
| PC-4-01 模拟器与连接器补齐 | `simulator/state.py`、`simulator/app.py`、`adapters/simulator_rest.py`、`profiles/authority/authority-matrix.example.json`、`control_plane/integration.py` | 模拟器新增只读端点 `/sim/v1/plm/operation-definitions/{id}`、`/sim/v1/mes/product-units/{id}`、`/sim/v1/wms/material-lots/{id}`；REST 连接器新增 `read-operation-definition`/`read-product`/`read-material-lot`；权威矩阵新增 `BOPRoute`、`OperationDefinition`（权威系统 PLM）及写作用域；映射执行支持工艺路线/工序结构化字段；样本数据集未改，`datasetSha256` 保持不变 |
| PC-4-01 事实形成凭据与账本能力 | `control_plane/service.py`、`ledger/store.py`、`control_plane/business_actions.py`、`ledger/migrations.py` | `adopt_work_order`/`confirm_product`/`start_operation`/`consume_material`/`request_inspection` 支持外部确认来源版本与外部调用编号，并把来源、形成动作、外部确认写入事实对象；新增 `record_process_parameter`（参数记录带动作边界与幂等）；新增 `_operation_work_point` 校验正式工序工位点；`query_active_work_order_context` 在工单投影缺失时按产品工单引用回退；`release_quality_gate_and_as_built` 支持使用外部质量门释放编号与来源版本；迁移 4 `pc4_closed_loop_execution` 建 `closed_loop_runs`/`closed_loop_steps`/`closed_loop_async_events`，为 `material_consumptions` 补 `source_system/source_version/external_call_id/action_id/recorded_at` |
| PC-4-02 故障路径与同步/异步验证 | `control_plane/closed_loop.py`、`tests/test_pc4_closed_loop.py`、`tests/test_pc4_simulator_integration.py` | 外部调用统一经 `IntegrationService` 并持久化幂等键；超时/需对账、业务拒绝、认证失败分别让闭环停在 `NEEDS_RECONCILIATION`/`REJECTED`/`FAILED`，本地正式事实不提前推进；状态为 `NEEDS_RECONCILIATION` 的运行可在显式 `resume` 时复用原调用与幂等键续传并完成闭环；异步事件处理支持同一 CloudEvent id 重复忽略（`DUPLICATE_IGNORED`）、迟到事件隔离（`LATE_QUARANTINED`）、同时间冲突隔离（`CONFLICT_QUARANTINED`），写入 `issue_queue` 与审计；新增 `POST /api/v1/closed-loop/async-events`；同步路径由模拟器 REST 实跑覆盖，异步路径由事件处理、HTTP 路由与契约 MQTT 用例覆盖 |
| PC-4-03 单件制造履历与源修订隔离 | `control_plane/closed_loop.py`、`tests/test_pc4_closed_loop.py` | `product_history()` 按产品单件固定工单快照修订返回工单/工艺/工序执行/物料消耗/过程参数/检验/质量放行/AsBuilt 事实及规范关系，逐条附 `sourceSystem`/`sourceRecordId`/`sourceVersion`/`occurredAt`/`receivedAt`/`recordedAt`/`responsibleActor`/`formedAction`/`externalConfirmation`/`auditEvidence` 与 `provenanceComplete`；`apply_work_order_source_revision()` 经连接器/数据集/映射/只读候选校验后生成新账本修订，仅合入允许字段，旧修订不可变，非法候选进入隔离不生成新修订；新增 `POST /api/v1/closed-loop/source-revisions` |
| 回归与迁移适配 | `tests/test_pc1_consistency.py`、`tests/test_pc3_semantics.py`、`tests/test_pc4_closed_loop.py`、`tests/test_pc4_simulator_integration.py` | 迁移版本断言随迁移 4 更新为 `[1,2,3,4]`/`migrationCount=4`；`material_consumptions` 旧测试插入改为显式列以兼容新增来源列；新增 PC-4 非 Docker 测试 7 项与 Docker 集成测试 1 项 |
| 场景决策文档 | `docs/adr/0003-scenario-2-decision.md` | 锁定第二场景为物料批次影响分析，记录与首场景的对象/关系方向/状态机/质量规则/交互方式差异判据、复用约束、当前缺口与限制 |

## 2. PC-4 通过条件核对

| 要求 | 实现与证据 | 状态 |
| --- | --- | --- |
| 可配置场景完成正常路径端到端 | `pilot-tightening-helium.json` 的 `closedLoop` 配置驱动 14 步闭环；`test_pc4_closed_loop_end_to_end_idempotent_and_traceable` 验证全步骤 `SUCCEEDED`、12 次外部调用均确认、履历计数与 13 条规范关系完整；Docker `test_pc4_live_simulator_closed_loop_and_http_traceability` 经真实模拟器 REST 与控制面 HTTP 路由实跑完成 | 已满足 |
| 流程覆盖工单、产品和工艺读取，映射确认，工单接收，产品确认，工序开始，物料消耗，检验请求与结果处理，质量放行，按产品单件查询履历 | 步骤序列包含 `read_work_order`、`read_bop_route`、`read_operation_definitions`、`read_material_lot`、`attach_process`、`adopt_work_order`、`confirm_product`、`read_product`、`start_operation`、`record_parameters`、`consume_material`、`request_inspection`、`release_quality_gate`、`build_traceability`；映射在编排前幂等保存并确认，读取均经数据集→映射→候选→提升；测试断言 14 步与履历 12 类事实 | 已满足 |
| 每条正式事实保留来源系统、源版本、发生和记录时间、责任主体、形成动作及审计证据 | `product_history()` 每条 fact 均带来源字段、时间字段、责任主体、形成动作与审计证据且 `provenanceComplete=true`；物料消耗记录保留来源/版本/外部调用/动作关联；质量放行与 AsBuilt 使用模拟器确认的质量门编号；`test_pc4_closed_loop_end_to_end_idempotent_and_traceable` 逐字段校验 | 已满足 |
| 源系统后续修订不能静默改写已发生产品履历 | `apply_work_order_source_revision` 只合入 `workOrderCode/productCode/targetQuantity/assignedRoleId`，保持状态与工艺采用引用不变，生成新修订且旧修订逐字节不变；`test_pc4_source_revision_preserves_product_history_and_rejects_invalid_candidates` 验证产品履历仍固定旧修订、`historicalSnapshotUnchanged=true`、工单历史修订增加；非法候选被映射隔离拒绝且不产生新修订 | 已满足 |
| 覆盖超时、重复消息、业务拒绝、迟到事件和外部确认缺失 | `test_pc4_timeout_needs_reconciliation_then_explicit_resume_completes`：MES 接收超时停在与 `NEEDS_RECONCILIATION`，外部调用 `TIMEOUT`/`NEEDS_RECONCILIATION`、本地无接收/产品事实，显式续传复用原调用完成；`test_pc4_business_rejection_blocks_local_facts_and_replay_does_not_retry`：MES 业务拒绝停在 `REJECTED`，工单仍 `RELEASED`、无产品/执行事实，同幂等键重放不再发起调用；`test_pc4_failed_read_stops_run_without_formal_objects`：认证失败停在 `FAILED` 且无正式对象；`test_pc4_async_events_dedup_late_conflict_and_quarantine`：重复事件 `DUPLICATE_IGNORED`、迟到 `LATE_QUARANTINED`、冲突 `CONFLICT_QUARANTINED`，隔离写 `issue_queue` 与审计且不改写已处理事件 | 已满足 |
| 同一幂等请求不重复生成事实 | 闭环运行按 `idempotency_key` 唯一持久化并返回 `replayed=true`；同键重放不新增集成调用、对象或步骤记录；超时续传复用原外部调用与同一动作幂等键；测试断言调用数、对象数、步骤数与履历计数不变 | 已满足 |
| 从追溯结果可返回源记录和形成动作 | 履历事实含 `sourceRecordId`、`sourceSystem`、`sourceVersion`、`formedAction`、`responsibleActor`、`businessRecord`/`object` 与 `auditEvidence`；规范关系附 `relation_provenance`；测试断言 12 条事实与 13 条关系均有形成凭据 | 已满足 |
| 候选数据不能绕过校验进入正式事实 | 所有读取与源修订均经 `ingest_dataset`→已确认映射`execute_mapping`→只读候选`promote_candidate`/受控源修订路径；非法源修订候选进入 `integration_quarantine` 并被拒绝，不写新对象；模拟来源对象保持 `dataOrigin=simulation`、`authorityStatus=candidate_not_approved` | 已满足 |
| ADR 0003 场景决策记录 | `docs/adr/0003-scenario-2-decision.md` 已接受并登记到 ADR 目录；锁定第二场景为物料批次影响分析，给出结构差异判据与 PC-6 约束 | 已满足 |

## 3. 测试结果

| 测试集 | 命令 | 结果 | 证据 |
| --- | --- | --- | --- |
| 非 Docker 全量回归 | `.venv\Scripts\python.exe -m pytest -m "not integration" -q --junitxml="docs\evidence\PC-4\non-docker.xml"` | **58 passed, 5 deselected**（18.80s） | [non-docker.txt](../evidence/PC-4/non-docker.txt)、[non-docker.xml](../evidence/PC-4/non-docker.xml) |
| Docker 集成 | `.venv\Scripts\python.exe -m pytest -m "integration" -q --junitxml="docs\evidence\PC-4\docker.xml"` | **5 passed, 58 deselected**（43.53s） | [docker.txt](../evidence/PC-4/docker.txt)、[docker.xml](../evidence/PC-4/docker.xml)、[docker-services.txt](../evidence/PC-4/docker-services.txt) |
| 契约测试集（独立脚本，含 MQTT） | `.venv\Scripts\python.exe scripts\run_contract_tests.py --env-file profiles\contract\environment.example.json --with-mqtt --output docs\evidence\PC-4\contract-report.json` | **13 passed, 0 failed, 0 skipped** | [contract-report.json](../evidence/PC-4/contract-report.json)、[contract-report.txt](../evidence/PC-4/contract-report.txt) |
| 合计 | — | **63/63 自动化测试通过，0 失败；契约报告 13/13 通过** | — |

- 非 Docker 58 项 = PC-0 基线 31 项 + PC-1 新增 9 项 + PC-2 新增 4 项 + PC-3 新增 7 项 + PC-4 新增 7 项。
- Docker 集成 5 项 = 既有 EMQX/IoTDB T01–T10 闭环 1 项 + PC-2 契约全量实跑 1 项 + PC-2 控制面 MQTT 消费/幂等 1 项 + PC-3 模拟器 REST 连接器/故障分类/映射提升全链路 1 项 + PC-4 真实模拟器闭环与 HTTP 履历查询 1 项。
- PC-4 契约报告 `datasetSha256=f7895921bd71dbcb71ec42de993e8bd156161b4f0da74403bd352b9899e096ea`，与 PC-3 一致；模拟器容器已按 PC-4 代码重建（新增三个只读端点），环境为 `local-simulator`，报告不包含 API 凭据与 MQTT 密码。
- 证据目录：`docs/evidence/PC-4/`。

## 4. 未关闭事项与后续归属

| 事项 | 状态 | 归属 |
| --- | --- | --- |
| 第二场景（物料批次影响分析）配置、模拟器样例、批次状态/围堵模型与反向影响查询 | ADR 0003 已接受，第二场景未实现 | PC-6-01～PC-6-03 |
| 独立部署安全与运维基线（每客户部署、凭据保护、安装升级、健康检查/日志、备份恢复演练） | 未开始 | PC-5 |
| 候选版总验收、UI 与交付文档分级验证状态展示 | 未开始 | PC-7 |
| 客户端真实系统接入与现场验收 | 仅模拟契约验证；未对客户系统执行，不得表述为客户系统已连通或现场验收完成（Q14） | 客户环境阶段 / PC-7 交付说明 |
| 首场景编排为显式步骤序列 | 当前 `ClosedLoopService` 显式编排首场景 14 步；PC-6 不复制该服务，需按场景配置/适配器复用底层通用服务 | PC-6 |
| 模拟来源对象保持 `candidate_not_approved` | 候选版按 T06 设计保持模拟数据不可冒充生产批准事实；不是缺陷 | 候选版边界 |

## 5. 门禁结论

PC-4 的可配置单件制造闭环、模拟器 ERP/MES/PLM/QMS/WMS 契约协同、外部确认后落本地事实、超时/拒绝/失败/重复/迟到/冲突与续传路径、源修订隔离、单件制造履历与形成凭据、迁移 4、ADR 0003 场景决策、测试与证据均已完成；满足 [产品候选版开发计划](../product-candidate-development-plan.md) PC-4 通过条件，允许进入 **PC-5：完成独立部署的安全和运维基线**。