# PC-6 门禁记录：用第二个不同场景验证复用

| 项目 | 内容 |
| --- | --- |
| 基线 commit | `9af82ea`（PC-5 完成：完成独立部署的安全和运维基线） |
| 日期 | 2026-12-21 |
| 环境 | Windows 11；Python 3.10.11；pytest 9.2.0；Docker Compose 服务 EMQX 5.8（healthy）+ Apache IoTDB 1.3.3（healthy）+ simulator 独立容器（healthy） |
| 依据 | [产品候选版开发计划](../product-candidate-development-plan.md) PC-6；[ADR 0001](../adr/0001-product-candidate-validation-boundary.md) Q15；[ADR 0003](../adr/0003-scenario-2-decision.md)；[ADR 0002](../adr/0002-candidate-technical-baseline.md) B1–B6；[PC-0 工作包依赖图](../baselines/PC-0-work-package-dependency.md) |
| 结论 | **PC-6 通过**：第二场景 **物料批次影响分析（`material-lot-impact`）** 以独立场景配置、字段/状态映射、场景局部适配器和第二套模拟器样例实现；以 `MaterialLot` 为入口反向遍历 `MaterialConsumption / AsBuiltRelation → ProductSN → WorkOrder → OperationExecution / InspectionRecord / QualityGateRelease`，复用核心账本、规范关系注册表、BusinessActionService、IntegrationService 与 `ClosedLoopService.product_history` 读模型；批次状态机与影响评估状态落在迁移 6 场景局部表；完整批次数量平衡且影响范围完整，缺失谱系/源版本时显式报告 `impactScopeComplete=false` + `gaps` 并阻止围堵；事件重复/冲突/隔离后继续消耗被正确处理；未复制核心对象模型、关系生成、业务动作或追溯实现，未改动首场景配置、事实、映射与权限边界。非 Docker 73 passed + Docker 集成 5 passed（合计 78/78）；契约测试报告 13/13 passed |

## 1. 交付物与代码变更

| 任务 | 变更文件 | 内容摘要 |
| --- | --- | --- |
| PC-6-01 第二场景配置与字段/状态映射 | `data/scenarios/material-lot-impact.json`、`data/sites/lot-impact/config.json`、`profiles/deployment/customer-a-lot-impact.example.json`、`profiles/authorization/role_action_matrix.json` | 新增独立场景配置 `scenarioId=material-lot-impact`（scope factory-a/site-x，复用既有对象/规范关系注册表）；`lotImpact` 配置声明模拟器连接器、字段映射（`MaterialLot`）、批次状态映射（`lotDisposition`/`sourceLotStatus`）、状态机（批次 `AVAILABLE/HOLD/BLOCKED/QUARANTINED/RELEASED/SCRAPPED`、评估 `OPEN/ASSESSED/CONTAINED/CLOSED`）、完整性规则、权威归属与事件类型；新增独立站点配置 `data/sites/lot-impact/config.json` 与独立部署示例，不覆盖首场景 `data/sites/test/config.json` 与 `customer-a-deployment.example.json`；角色矩阵新增 `lot-controller` 及批次影响动作，未修改首场景角色权限 |
| PC-6-01 场景局部适配器 | `control_plane/lot_impact.py`、`control_plane/app.py`、`control_plane/authorization.py`、`ledger/migrations.py` | 新增 `LotImpactService`：同步读取 WMS 批次/库存、MES 消耗与实装谱系、MES/PLM 工单/路线/工序上下文、QMS 检验与质量放行，经既有数据集→映射→只读候选→事实能力形成/复用规范事实与关系；历史消耗复用 `ControlPlaneService.consume_material`（业务动作幂等键确定、审计保留、执行上下文临时 RUNNING 后恢复权威状态）；影响评估调用 `ClosedLoopService.product_history` 复用单件履历读模型；数量平衡核对总量/消耗/剩余与库存分解（在场/已入库/在途）；缺口显式写入 `gaps` 与 `impactScopeComplete=false`；批次处置/围堵/关闭与事件处理经 `BusinessActionService` 或受控动作边界并写审计；迁移 6 `pc6_lot_impact` 仅新建场景局部表 `lot_impact_lot_states`/`lot_impact_assessments`/`lot_impact_findings`；新增 HTTP 接口 `POST /api/v1/lot-impact/sync`、`POST /api/v1/lot-impact/lots/{lot_id}/assess`、`GET /api/v1/lot-impact/lots/{lot_id}`、`POST /api/v1/lot-impact/lots/{lot_id}/dispositions`、`POST /api/v1/lot-impact/lots/{lot_id}/contain`、`POST /api/v1/lot-impact/lots/{lot_id}/close`、`POST /api/v1/lot-impact/events`，按 `X-Actor-Id`/`X-Actor-Role` 鉴权 |
| PC-6-01 模拟器与连接器扩展 | `simulator/sample_dataset_lot_impact_v1.json`、`simulator/state.py`、`simulator/app.py`、`simulator/events.py`、`adapters/simulator_rest.py` | 新增第二套模拟样例（3 批次、2 工单、4 产品、4 消耗、3 实装谱系；完整批次 `lot-sim-bolt-002` 与故意缺失实装谱系/源版本的不完整批次 `lot-sim-seal-003`）；模拟器支持通过 `SIMULATOR_DATASET_PATH`/`dataset_path` 选择样例，默认样例与 `datasetSha256` 不变；新增批次消耗/实装谱系/质量放行/过程参数读取接口与批次处置写入接口及状态机；新增 `MaterialLotDispositionChanged`、`MaterialConsumptionRecorded` 事件元数据；REST 连接器补齐读取与处置写操作。未新增核心对象 schema 或规范关系族 |
| PC-6-02 场景隔离与场景级全量回归 | `tests/test_pc6_lot_impact.py`、`tests/test_pc1_consistency.py`、`tests/test_pc3_semantics.py`、`tests/test_pc5_deployment_security.py` | 新增 8 项非 Docker 测试：双场景配置/站点/部署 profile/权限矩阵隔离、首场景拒绝启用第二场景适配器；第二套模拟器数据集/查询/处置状态机与事件构造；完整批次同步/评估/数量平衡/履历复用与幂等重放；不完整批次显式缺口与围堵阻断；批次状态机/围堵/关闭/新事件重开与产品 HOLD 不被同步覆盖；事件重复/冲突/隔离后消耗拒绝；可用批次消耗事件重算数量缺口；HTTP 鉴权/越权/错误/事件/PC-4 履历路由复用；旧迁移计数断言同步为 6。回归中修复 `list_quality_gate_releases` 在 Windows 时钟粒度下同时间戳排序不确定问题（追加 `rowid DESC` 决胜，关联 PC-1 回归稳定） |
| PC-6-03 不修改核心逻辑的复用验证 | 代码边界核对与本门禁记录 | 未修改核心对象 schema、`MaterialLot` 枚举、首场景 `control_plane/service.py` 业务动作逻辑、`ClosedLoopService` 14 步编排、规范关系注册表；第二场景状态与评估存场景局部表；场景配置通过 `closedLoop` 最小复用配置启用既有 `product_history` 读模型（不启用首场景编排）；第二场景专属动作/角色与独立站点/部署 profile 隔离，变更该场景配置不覆盖首场景事实、映射或权限边界 |
| 文档更新 | `docs/adr/0003-scenario-2-decision.md`、`docs/adr/0002-candidate-technical-baseline.md`、`docs/README.md`、`docs/baselines/PC-0-q-traceability.md`、`docs/baselines/PC-0-defect-register.md`、`docs/operations/deployment-operations.md` | 更新 ADR 0003/0002 的 PC-6 实现状态、迁移 6 与复用边界说明；更新文档导航、Q15 追踪、缺陷状态与第二场景部署说明 |

## 2. PC-6 通过条件核对

| 要求 | 实现与证据 | 状态 |
| --- | --- | --- |
| 选择业务结构明显不同的第二场景，不替换名称/编码/样例 | 采用 ADR 0003 已锁定的物料批次影响分析：聚合根为 `MaterialLot`、反向多对多影响闭包、批次/评估双状态机、批次数量平衡与围堵规则、事件驱动重算与按批次查询；`test_pc6_scenario_configuration_isolation_and_deployment_profile` 与 `test_pc6_complete_lot_sync_assess_quantity_balance_and_traceability_reuse` 验证入口、方向、状态与规则差异 | 已满足 |
| 第二场景优先通过场景配置、字段/状态映射和局部适配器完成，不复制核心对象、关系生成、业务动作和追溯实现 | 第二场景仅新增场景配置、站点配置、场景局部表（迁移 6）、`LotImpactService` 局部适配器与模拟样例；影响遍历复用 `cdm_objects`/`canonical_relations`/`material_consumptions`，事实写入复用 `UnifiedLedgerStore.upsert_cdm_object_and_outbox`，消耗入账复用 `consume_material`/`BusinessActionService`，追溯复用 `ClosedLoopService.product_history`（评估结果 `traceabilityReuse` 与嵌套 `facts`/`canonicalRelations` 可证）；核心对象 schema、首场景逻辑与规范关系注册表未改 | 已满足 |
| 第二场景可独立配置和运行 | 独立站点配置 `data/sites/lot-impact/config.json` 与独立部署 profile `profiles/deployment/customer-a-lot-impact.example.json` 经 `load_deployment_profile` 校验通过；`LotImpactService.sync_lot → assess_lot → apply_disposition → contain_lot → close_lot` 端到端测试通过；HTTP 路由覆盖读取/处置/围堵/关闭/事件；模拟器第二数据样例独立加载且默认样例不受影响 | 已满足 |
| 两个场景可在同一候选版中独立配置和运行，变更场景配置不得覆盖另一场景事实、映射和权限边界 | 首场景站点 `data/sites/test/config.json`、双站点部署示例与首场景闭环测试不变并通过；`test_pc6_scenario_configuration_isolation_and_deployment_profile` 验证首场景拒绝启用第二场景适配器（`E_LOT_IMPACT_SCENARIO_NOT_ACTIVE` 409）且未写入批次影响对象；独立站点/部署 profile 不改写首场景配置；`lot-controller` 不具备 `RunClosedLoop`，首场景 `line-operator` 不具备 `ViewLotImpact`/`ApplyLotDisposition` 等第二场景动作 | 已满足 |
| 场景级全量回归与权限/数据隔离检查 | 非 Docker 全量 73 passed（含 PC-6 新增 8 项），Docker 集成 5 passed，合计 78/78；HTTP 路由未认证/越权/错误角色均 403；首场景既有角色与闭环动作回归通过；第二场景站点配置与模拟器样例不共享事实或映射命名空间 | 已满足 |
| 影响结果可返回源记录、源版本、形成动作、责任主体、审计证据 | 评估结果按受影响产品返回 `product`/`workOrder`/`process`/`executions`/`parameters`/`inspections`/`qualityGates`/`asBuiltRelations`/`consumptions` 的来源字段及 PC-4 履历摘要；履历每条 fact `provenanceComplete=true` 且含 `sourceSystem`/`sourceRecordId`/`sourceVersion`/`formedByAction`/`responsibleActor`/`auditEvidence`；测试逐字段断言 | 已满足 |
| 缺消耗记录/单件谱系/源版本时显式报告不完整，不得宣称全覆盖 | `lot-sim-seal-003` 评估返回 `impactScopeComplete=false`，`gaps` 精确包含 `MISSING_AS_BUILT_RELATION`（`sn-lot-004`）与 `MISSING_SOURCE_VERSION`（`mc-lot-004`）；数量平衡仍单独报告为 `balanced=true`；不完整时 `contain_lot` 被 `E_LOT_IMPACT_INCOMPLETE` 409 阻止，受影响产品生命周期不被改写；`test_pc6_incomplete_lot_reports_gaps_and_blocks_containment` 覆盖 | 已满足 |
| 隔离后禁止继续消耗，事件重复/冲突受控 | `test_pc6_event_idempotency_conflict_and_consumption_guard` 覆盖：处置事件 `PROCESSED` 重开 ASSESSED；同 id 重复 `DUPLICATE_IGNORED` 不新增评估；同 id/sourceVersion 载荷冲突 `E_DATASET_VERSION_CONFLICT` 409 且状态不变；HOLD 状态消耗事件 `E_LOT_NOT_AVAILABLE` 409 不入账并写 `LOT_IMPACT_EVENT_REJECTED` 审计；`test_pc6_consumption_event_on_available_lot_updates_scope` 验证可用批次消耗事件入账后重算并显式暴露数量不平衡缺口 | 已满足 |
| 不因第二场景改变核心对象、正式事实状态、补偿语义或安全边界（若需变更先修订 ADR） | 未新增或修改核心对象 schema/枚举、未改变正式事实状态与补偿语义；第二场景批次/评估状态仅存场景局部表；角色矩阵新增第二场景独立角色/动作且未剥夺首场景角色权限；未触发 ADR 0003 的“先修订 ADR”条件；候选版边界与模拟数据标记 `simulation`/`candidate_not_approved` 保持 | 已满足 |

## 3. 测试结果

| 测试集 | 命令 | 结果 | 证据 |
| --- | --- | --- | --- |
| 非 Docker 全量回归 | `.venv\Scripts\python.exe -m pytest -m "not integration" -q --junitxml docs\evidence\PC-6\non-docker.xml` | **73 passed, 5 deselected**（36.79s） | [non-docker.txt](../evidence/PC-6/non-docker.txt)、[non-docker.xml](../evidence/PC-6/non-docker.xml) |
| Docker 集成 | `.venv\Scripts\python.exe -m pytest -m "integration" -q --junitxml docs\evidence\PC-6\docker.xml` | **5 passed, 73 deselected**（41.55s） | [docker.txt](../evidence/PC-6/docker.txt)、[docker.xml](../evidence/PC-6/docker.xml)、[docker-services.txt](../evidence/PC-6/docker-services.txt) |
| 契约测试集（独立脚本，含 MQTT） | `.venv\Scripts\python.exe scripts\run_contract_tests.py --env-file profiles\contract\environment.example.json --with-mqtt --output docs\evidence\PC-6\contract-report.json` | **13 passed, 0 failed, 0 skipped** | [contract-report.json](../evidence/PC-6/contract-report.json)、[contract-report.txt](../evidence/PC-6/contract-report.txt) |
| 合计 | — | **78/78 自动化测试通过，0 失败；契约报告 13/13 通过** | — |

- 非 Docker 73 项 = PC-5 的 65 项 + PC-6 新增 8 项；新增 8 项全部位于 `tests/test_pc6_lot_impact.py`。
- Docker 集成 5 项沿用 PC-4/PC-5 场景与模拟器容器，验证新增迁移与适配器未破坏既有模拟集成路径；第二场景不依赖 Docker 服务即可运行（模拟器 TestClient 与独立样例）。
- 契约测试报告 13/13 passed；默认模拟样例 `sample_dataset_v1.json` 未修改，`datasetSha256` 与 PC-2～PC-5 一致。
- 证据目录：`docs/evidence/PC-6/`。

## 4. 未关闭事项与后续归属

| 事项 | 状态 | 归属 |
| --- | --- | --- |
| 候选版总验收、UI 与交付文档分级验证状态展示（两场景结果接入展示） | 未开始 | PC-7 |
| 第二场景 UI 专用页面/工位大屏 | 未实现；当前提供 HTTP 接口与评估 JSON | PC-7 及候选版后 |
| 客户真实系统接入与现场验收 | 仅模拟契约验证；未对客户系统执行，不得表述为客户系统已连通、现场验收完成或替代 QMS 正式裁定/召回（Q14 / ADR 0003） | 客户环境阶段 / PC-7 交付说明 |
| 批次事件外部 MQTT 生产订阅与调度 | 当前经 HTTP 事件入口/模拟器事件样例验证；EMQX 契约测试只验证既有模拟器事件契约 | 客户环境集成 / 后续 |
| 批次影响分析性能与大数据量分页 | 候选版未承诺性能/SLA；当前按批次返回完整影响清单 | 客户容量明确后评估 |
| `list_quality_gate_releases` 同时间戳排序稳定性 | 已在 PC-6 回归中修复（追加 `rowid DESC` 决胜）并纳入非 Docker 全量回归 | 已关闭 |

## 5. 门禁结论

PC-6 的第二场景配置、站点/部署隔离、字段/状态映射、场景局部适配器与第二批模拟器样例、批次状态机/影响评估状态、反向影响查询、数量平衡与缺口报告、事件驱动重算、HTTP 鉴权边界、场景级全量回归和复用边界验证均已完成；非 Docker 73 passed + Docker 集成 5 passed（78/78），契约报告 13/13 passed。满足 [产品候选版开发计划](../product-candidate-development-plan.md) PC-6 通过条件，允许进入 **PC-7：候选版总验收**。