# 第二场景决策：以物料批次影响分析验证跨场景复用

| 项目 | 内容 |
| --- | --- |
| 状态 | 已接受（Accepted；v1.1 已记录 PC-6 实现状态） |
| 日期 | 2026-12-21 |
| 决策人 | 项目负责人 |
| 关联文档 | [ADR 0001 Q15](0001-product-candidate-validation-boundary.md)、[产品候选版开发计划](../product-candidate-development-plan.md) PC-6、[PC-0 工作包依赖图](../baselines/PC-0-work-package-dependency.md)、[PC-4 门禁记录](../reviews/gate-PC-4.md) |

## 背景

[ADR 0001](0001-product-candidate-validation-boundary.md) 的 Q15 要求：除首个制造闭环外，必须选择业务结构明显不同的第二场景验证复用；第二场景只能新增场景配置、字段/状态映射和局部适配器完成，不得复制核心对象、关系生成、业务动作和追溯实现。[产品候选版开发计划](../product-candidate-development-plan.md) 列出焊接质量追溯、物料批次影响分析和设备程序变更影响分析三个候选，并要求在 PC-6 工作包开始时将具体选择记录为单独的场景决策；[PC-0 工作包依赖图](../baselines/PC-0-work-package-dependency.md) 要求该决策建议在 PC-4 开始时锁定，不得晚于 PC-4 门禁。

PC-4 已通过 `data/scenarios/pilot-tightening-helium.json` 的 `closedLoop` 配置完成首个“拧紧 + 氦检漏”单件制造执行闭环：主链路为 `WorkOrder → ProductSN → OperationExecution → ProcessParameterRecord → InspectionRecord → QualityGateRelease → AsBuiltRelation`，以同步 REST 写入确认和 QMS 异步事件为主，质量规则是过程参数公差判定与终检结果，履历查询按单个产品 SN 正向展开。第二场景若仅更换对象名称、编码或样例数据，就不能证明核心模型与追溯实现可以复用，因此必须先锁定一个在对象类型、关系方向、状态机、质量规则和主要交互方式上均有可检查差异的场景。

## 决策

选择 **物料批次影响分析** 作为第二个验证场景。本 ADR 只锁定场景选择、差异判据与边界约束；第二场景的配置、模拟器样例、实现与验收测试归 PC-6，不在 PC-4 中提前实现。

第二场景的基线边界如下（PC-6 不得弱化为首场景的改名复刻）：

| 维度 | 首场景（单件制造执行闭环） | 第二场景（物料批次影响分析） | 可检查差异判据 |
| --- | --- | --- | --- |
| 主对象与入口 | 以 `WorkOrder` / 单个 `ProductSN` 为入口 | 以 `MaterialLot`（来料/供应商批次）为入口，关联影响事件或影响评估案例 | 主查询键与聚合根是批次，不是单个产品 SN；一条批次可关联多个产品 |
| 对象与关系方向 | 正向单链路：工单 → 单件 → 工序执行 → 参数/检验 → 放行/AsBuilt | 反向多对多影响闭包：`MaterialLot → MaterialConsumption / AsBuiltRelation → ProductSN → WorkOrder → OperationExecution / InspectionRecord / QualityGateRelease` | 必须沿消耗与 AsBuilt 关系反向遍历受影响产品集合，而不是读取单个产品的正向履历 |
| 状态机 | 工单 `RELEASED → IN_PROGRESS`、产品确认、工序执行、检验与质量放行 | 批次状态 `AVAILABLE → HOLD / BLOCKED / QUARANTINED → RELEASED / SCRAPPED`，影响评估状态 `OPEN → ASSESSED → CONTAINED → CLOSED` | 新增批次冻结/隔离/处置与影响范围闭环状态，不能仅复用产品执行状态字段 |
| 质量规则 | 过程参数落在公差带内、终检结果受控枚举 | 批次级影响与围堵规则：可用量/已消耗量/在场/已入库/已流转产品数量核对、隔离后禁止继续消耗、返工/复检后再判定、影响完整性判定 | 规则对象是批次数量平衡与围堵完整性，不是单个产品的参数公差 |
| 主要交互方式 | 同步 REST 按步骤确认外部动作，QMS 异步事件辅助 | 批次主数据/库存同步读取，批次隔离、放行、检验结果等以异步事件驱动影响重算，按批次按需查询影响清单 | 以事件驱动和影响查询为主流程，不复用首场景的 14 步同步命令编排 |
| 权威归属 | ERP 工单/物料主数据、PLM 工艺、WMS 批次、MES 执行与消耗、QMS 检验与放行 | WMS/ERP 拥有批次、收料与库存状态，MES 拥有消耗与单件谱系，QMS 拥有检验、隔离与质量处置决策，PLM 提供受影响工序的工艺上下文 | 权威矩阵需按场景补充批次状态与围堵动作的写作用域，不能绕过既有权威校验 |

实现约束：

- 第二场景只能通过新增场景配置（`data/scenarios/` 下独立文件）、字段/状态映射、场景适配器及模拟器场景样例完成，复用 PC-1 的事务/权限/动作边界、PC-2 的连接器与模拟器契约、PC-3 的数据集/映射/调用语义以及 PC-4 的事实形成凭据与履历读模型。
- 不得复制核心对象模型、规范关系生成、业务动作服务或追溯实现；不得因第二场景改变首场景的配置、事实、映射和权限边界。
- 影响分析结果必须可返回到源记录、源版本、形成动作、责任主体和审计证据；当批次与单件/消耗的关联数据缺失时，必须显式报告影响范围不完整，不得给出“全覆盖”结论。
- 第二场景若需要改变核心对象、正式事实状态、补偿语义或安全边界，应先修订 ADR 并重新确认，再继续实现。

## 当前实现与缺口

截至 PC-4 完成：

- 首场景已由 `data/scenarios/pilot-tightening-helium.json` 的 `closedLoop` 配置驱动，经 `control_plane/closed_loop.py` 串联 ERP/MES/PLM/QMS/WMS 模拟 REST 契约，经 `control_plane/service.py` 写入事实、经 `ledger/store.py` 与迁移 4 保留来源、版本、外部确认和审计凭据，并可通过 `GET /api/v1/traceability/products/{product_sn_id}` 查询单件制造履历。
- `simulator/sample_dataset_v1.json` 目前只有首场景的单工单、单产品、单批次样例，缺少多批次、多产品、跨工单消耗及批次隔离/处置事件样例；这是 PC-6 场景数据准备的缺口，不影响首场景数据集哈希与契约测试。
- 尚未实现第二场景配置、批次状态与影响评估模型、反向影响查询接口、批次隔离/处置动作以及场景隔离测试；均归 PC-6-01～PC-6-03。
- 当前 `ClosedLoopService` 的首场景步骤顺序仍为显式编排；PC-6 引入第二场景时不得复制该服务，应通过场景配置/适配器扩展或复用底层通用服务，并保持首场景回归通过。

## PC-6 实现状态更新（2026-12-21）

PC-6 已按本 ADR 的决策与边界完成第二场景，未触发“先修订 ADR”的条件：

- **场景配置与隔离**：新增 `data/scenarios/material-lot-impact.json`（`scenarioId=material-lot-impact`，含 `lotImpact` 字段/状态映射、批次与评估状态模型、完整性规则、事件类型与权威归属），并配套独立站点配置 `data/sites/lot-impact/config.json`、独立部署示例 `profiles/deployment/customer-a-lot-impact.example.json`。首场景 `data/scenarios/pilot-tightening-helium.json`、`data/sites/test/config.json`、`profiles/deployment/customer-a-deployment.example.json` 与默认模拟样例 `simulator/sample_dataset_v1.json` 均未改动。
- **局部适配器与复用**：新增 `control_plane/lot_impact.py`（`LotImpactService`）实现批次同步、反向影响评估、批次处置/围堵/关闭与事件处理；事实写入复用核心账本/规范关系/`BusinessActionService`/`IntegrationService`，历史消耗经 `consume_material` 入账，影响评估通过 `ClosedLoopService.product_history` 复用 PC-4 单件履历读模型。未复制核心对象模型、规范关系生成、业务动作服务或追溯实现；第二场景配置保留最小 `closedLoop` 配置仅用于读取 `product_history`，不启用首场景 14 步编排。
- **场景局部状态**：迁移 6 `pc6_lot_impact` 仅新增 `lot_impact_lot_states`、`lot_impact_assessments`、`lot_impact_findings` 等场景局部表，用于保存批次状态机与影响评估状态；未修改核心对象 schema、`MaterialLot` 枚举、正式事实状态或补偿语义。
- **模拟器与事件**：新增第二套样例 `simulator/sample_dataset_lot_impact_v1.json`（多批次、多产品、跨工单消耗、实装谱系及不完整批次），模拟器支持 `SIMULATOR_DATASET_PATH`/`dataset_path` 选择样例并新增批次影响相关读取/处置写入端点；新增 `MaterialLotDispositionChanged`、`MaterialConsumptionRecorded` 事件类型；既有连接器契约与默认样例哈希保持不变。
- **反方向影响与完整性**：`sync_lot` 从 `MaterialLot` 出发经消耗/实装谱系反向得到受影响 `ProductSN` 集合并复用履历读模型；评估返回受影响产品、数量平衡（总量/消耗/剩余与在场/已入库/在途库存）、流程阶段计数、`gaps` 与 `impactScopeComplete`。完整批次 `lot-sim-bolt-002` 影响 `sn-lot-001`、`sn-lot-002` 且数量平衡；不完整批次 `lot-sim-seal-003` 显式报告 `MISSING_AS_BUILT_RELATION` 与 `MISSING_SOURCE_VERSION`，`contain_lot` 被阻止且产品生命周期不变。
- **权限边界**：`profiles/authorization/role_action_matrix.json` 新增第二场景角色 `lot-controller` 及 `ViewLotImpact`/`AssessLotImpact`/`ApplyLotDisposition`/`ContainLotImpact`/`CloseLotImpact`/`IngestLotImpactEvent`/`ConsumeMaterial`，并保留首场景角色权限不变；第二场景动作不包含 `RunClosedLoop`，首场景角色不获得第二场景动作。
- **验收证据**：非 Docker 全量 73 passed + Docker 集成 5 passed（78/78），契约报告 13/13 passed；详见 [PC-6 门禁记录](../reviews/gate-PC-6.md) 与 `docs/evidence/PC-6/`。

仍未实现、明确保留在候选版边界外的能力：客户真实系统接入、客户 QMS 正式裁定/召回流程对接、第二场景独立 UI、生产级批次订阅调度与容量/SLA 承诺（归 PC-7 交付说明或客户环境阶段）。

## 考虑过的选项

- **焊接质量追溯**：不采用。其主链路仍然是“单件 SN → 工单 → 工序 → 参数/检验”，关系方向、状态机与质量规则（焊接参数公差 + 检验结果）与首场景高度同构，容易退化为替换名称和样例数据，不满足 Q15 的结构性差异要求。
- **设备程序变更影响分析**：暂不采用。该场景主要围绕工程配置/设备程序版本与变更治理，和既有变更审批治理重叠较多，对批次数量平衡、跨产品反向影响闭包和围堵规则的覆盖弱于物料批次影响分析；可作为候选版后的扩展场景。
- **物料批次影响分析**：采用。批次聚合根、反向多对多影响遍历、批次冻结/隔离状态机、数量平衡与围堵规则、事件驱动重算均与首场景明显不同，同时能直接复用已落地的数据集/映射、权威归属、业务动作、事实凭据和单件履历能力。

## 后果与明确限制

- PC-6 需新增批次谱系与影响分析查询能力，并验证首场景在新增场景配置后不发生事实、映射和权限边界覆盖；该工作不属于 PC-4，不在本 ADR 中声称已实现。
- 候选版只验证模拟契约与通用场景复用，不代表任何客户已具备批次召回或质量处置能力；影响分析结论必须带数据完整性与来源证据。
- 影响判定与围堵动作的输出是候选版辅助结论，不替代客户 QMS 的正式质量裁定、召回或法规报告流程。
- 批次关联数据不完整（缺消耗记录、缺单件谱系或源版本缺失）时只能报告已知影响范围与缺口，不能宣称完整追溯。
- 若 PC-6 发现必须修改核心对象、关系族、正式事实状态或安全边界，按计划第 4 节规定先修订 ADR 再实现。

## 修订记录

| 版本 | 日期 | 说明 |
| --- | --- | --- |
| v1.0 | 2026-12-21 | 锁定第二场景为物料批次影响分析，记录与首场景的对象/关系/状态/质量规则/交互差异判据、复用约束、当前缺口与限制。 |
| v1.1 | 2026-12-21 | 追加 PC-6 实现状态：记录第二场景配置/局部适配器/迁移 6/模拟样例/事件/数量平衡与隔离边界落地结果及验收证据，决策与约束不变。 |