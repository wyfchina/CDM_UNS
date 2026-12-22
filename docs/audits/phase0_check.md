# Phase 0 阶段门核查与工作基线裁决纪要

> **文档状态**：`工作基线（待业务 Owner 正式签字确权）`  
> **验证类型**：设计评审与前置业务决策收敛（无现场设备实测、无业务 Owner 签字扫描件）  
> **关联基线**：[总体方案设计 §4.3](../solution-design.md)、[CDM 数据字典 §4](../data-dictionary.md)、[边缘接入与轻量配置控制面建设规格建议 §5](../highbyte-reconstruction-plan.md)、[分期建设路线](../phase-roadmap.md)

---

## 1. 四项前置业务决策（`DEC-01` 至 `DEC-04`）及技术选型工作基线

为启动 Phase 1 无 UI 核心闭环与 T01–T10 实跑验证，现锁定以下技术团队工作基线。**注意**：涉及制造、质量、工艺与物料的业务主数据确权在未获得对应业务 Owner 正式签署前，系统默认保留 `candidate_not_approved` 标记与受控配置隔离，不得伪称为业务已批准生产口径。

| 编号 | 决策主题 | 首期工作基线结论 | 落地方式与 Phase 1 验证映射 | 业务确权状态 |
| :--- | :--- | :--- | :--- | :--- |
| **`DEC-01`** | 工单版本冻结方式 | **采纳方案 C（混合模式）**：工单引用受控冻结的 `kind + id + revision`（`BOPRoute`、`ProcessStandard`），同时将当站判定所需的目标值与上下公差固化快照写入工单执行上下文 | `WorkOrder` 与 `WorkOrderReleased` 同时携带 `adoptedBopRouteRef`、`adoptedProcessStandards` 与 `frozenToleranceSpecs`，确保离线工位仍可执行确定性防错 | `candidate_not_approved`（待工艺/生产 Owner 签署） |
| **`DEC-02`** | 核心主数据属性级权威源与发布白名单 | 严格拆分创建方、批准方、发布方与禁发方：<br>1. **PLM / 工程**：负责物料定义、EBOM/MBOM、`BOPRoute`、`ProcessStandard` 与 `EngineeringBaselineApproved`；<br>2. **ERP / 计划 / MES**：ERP/计划创建工单，MES（及受控 Excel 过渡适配器）释放与冻结工单并发布 `WorkOrderReleased`；<br>3. **MES / EdgeApp**：发布 `ProcessParameterRecorded`；<br>4. **QMS / MES**：发布 `InspectionCompleted`、`NonconformanceCreated`；**QMS 独占** `QualityGateReleased`；<br>5. **严禁发布方**：IoTDB、投影视图（Neo4j/OpenMetadata/企业本体）、纯采数边缘连接器与 AI 建议流严禁发布批准或业务事实事件 | 通过 `config.json` 中每条 Topic 契约的 `publishers` 与 `forbiddenPublishers` 白名单双校验，并在本地 EMQX `acl.conf` 实测拦截（对应 **T07**） | `candidate_not_approved`（待 PLM/ERP/MES/QMS 管护人签署） |
| **`DEC-03`** | 首期制造追溯最小颗粒度 | 主线锁定为 **`WorkOrder` + `ProductSN` + `OperationDefinition`/`OperationExecution`**，并在 `ProcessParameterRecord` 与 `AsBuiltRelation` 中强制要求关键 `workPointCode`（作业点编号）与关键 `materialLotRef`（实装物料/子件批次引用） | 保障后续生成「单件实装质量包」时具备真实离散装配所需的扭矩/检漏点位与关键物料批次追溯链，而非仅有工单粗粒度流水 | `candidate_not_approved`（待质量/AIT Owner 签署） |
| **`DEC-04`** | 首期试点工位与换机映射口径 | 锁定 **1 个高精度装配与检漏综合工位**（逻辑角色 `role-tightening-03`，包含拧紧扭矩/角度测点、氦检漏率测点与工位状态）；UNS 路径与数据模型永久绑定 `ManufacturingRole`，具体 `PhysicalAsset` 通过有效期窗口映射及 `PointBinding` 关联，更换或校准设备时触发 retained `metadata/v1` 元数据刷新事件 | 在 `demo` 与 `test` 两套完全隔离的站点配置（不同工厂、站点与阈值）中跑通角色-资产解耦、点位契约与换机刷新（对应 **T09**） | `candidate_not_approved`（待试点车间设备/工艺 Owner 签署） |
| **`TECH-01`** | Phase 1–2 后端主技术栈 | 选定 **Python 3.10+（兼容 3.10.11 现网环境）**，结合 `jsonschema`（Draft 2020-12）、SQLite（开发期单统一关系库，保持 PostgreSQL/SQL Server 兼容 SQL）、`paho-mqtt`（MQTT 5.0）、`httpx`（Apache IoTDB REST v2）、`openpyxl`（受控 Excel）与 `pytest` | 单一代码栈推进 `core/`、固定管道、受控适配器与测试闭环；Phase 3 若出现高频并发瓶颈，再将纯采集转发拆出轻量边缘采集进程 | 技术团队确认（工程基线） |

---

## 2. Phase 0 交付物与未覆盖边界

- **已完成 Phase 0 交付物**：
  - [总体方案设计](../solution-design.md)（v0.1 草案，含 UMDA 分工、四层架构与控制面分阶段映射）
  - [专业术语、缩写与口径统一辞典](../glossary.md)（v0.2 唯一口径辞典）
  - [CDM 数据字典与规范关系索引](../data-dictionary.md)（v0.1 草案，4 域 16 核心对象与 5 条关系铁律）
  - [UNS Topic 命名空间、消息契约与可靠性规范](../uns-topic-spec.md)（v0.1 草案，T01–T10 矩阵）
  - [边缘接入与轻量配置控制面建设规格建议](../highbyte-reconstruction-plan.md)
  - [分期建设路线与阶段门验收清单](../phase-roadmap.md)
- **明确未覆盖边界（留待 Phase 2–3）**：
  - 业务 Owner 对 `DEC-01` 至 `DEC-04` 及 16 对象属性级 SoR 的正式签字确权尚未取得；
  - 真实生产 PLM/ERP/MES/QMS/OPC UA 专线尚未连接；
  - 本文件仅确认进入 Phase 1 本地开发与容器闭环测试的技术工作边界，不代表生产上线批准。
