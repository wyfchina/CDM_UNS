# CDM 数据字典与规范关系索引（v0.1 草案）

> **文档状态**：`v0.1 草案（待确认首期范围）`  
> **术语与缩写辞典**：所有专业名词与英文缩写的统一解释（含 A–Z 速查索引）见 [专业术语、缩写与口径统一辞典](glossary.md)；本文件聚焦 CDM 数据对象、字段与规范关系。  
> **口径继承**：融合 `C:\Users\吴一帆\Documents\工厂数字化` 中 `ait-uns-ontology-core-v0.1.json`（制造执行与追溯对象）与 `essential-concept-relation-catalog-v2.9.md` / `canonical-relation-schema-v0.3`（规范身份与关系机制），并吸收 `docs/Manufacturing AI/` 的领域自治扩展与时间态分组原则。  
> **业务确权状态**：所有候选对象的主键、属性级权威源与部分关系族仍待业务 Owner 评审确认，当前不得直接视为已冻结生产库表设计。

---

## 1. 全局通用元数据契约（所有核心对象与事件共享）

无论是静态 CDM 实体还是通过 UNS 流转的事件载荷，均必须遵循以下通用元数据约束：

| 字段组 | 核心字段 | 类型与约束 | 说明 |
| :--- | :--- | :--- | :--- |
| **规范身份** | `kind`、`id`、`revision` | 非空字符串；拒绝 `latest` 等动态别名 | 系统内部引用唯一凭据；数字型版本号不得与字符串修订混用 |
| **外部版本** | `externalVersion`、`mappingRef` | 字符串（可选，外部导入时必填映射） | 保留 PLM/供应商/软件/VC 模型外部版本号及带版本的映射规则引用 |
| **来源与权威** | `dataOrigin`、`authorityStatus` | 受控枚举（见 [glossary.md](glossary.md)） | 严格区分 `production` / `synthetic_demo` / `simulation` 与批准状态 |
| **溯源定位** | `sourceSystem`、`sourceRecordId`、`sourceLocation`、`contentSha256` | 字符串与 64 位 SHA-256 摘要 | 支撑从规范记录反查原始文件页码/单元格、源消息 ID 或数据库主键 |
| **三类时间** | `occurredAt`、`receivedAt`、`recordedAt` | 带时区偏移的 RFC 3339 时间戳 | 设备/业务发生时间、网关接收时间与账本落库时间严格分离 |
| **标准映射** | `sourceStandard`、`standardEntity`、`mappingType` | `mappingType` 取值：`direct` / `profile_subset` / `enterprise_extension` | 注册表与 Schema 级别必填元数据，显式界定标准复用与企业扩展边界 |

### 1.1 核心基线与受控本地扩展（`localExtensions`）
- 参照“企业 CDM 基线 + 厂区本地适配”原则，CDM 强制保证核心身份、通用元数据与标准关系在全局统一；各厂区或特定工艺的补充属性（如特定设备检测项、区域合规字段）统一收入受控的 `localExtensions` 命名空间，须登记对应 Schema 与数据管护人，不得反向破坏核心字段或隐式覆盖标准枚举。

### 1.2 时间态逻辑分组（严禁混合使用）
参照 `docs/Manufacturing AI/` 第 2 章数据分组原则，CDM 实例与视图按时间语义分为三类隔离区：
1. **实测状态与历史档案（Historical / Current State）**：现场实际发生并经校验落库的历史记录与当前快照（不可篡改原始事实）；
2. **计划未来（Planned Future）**：来自 ERP / APS / `SC Plan` 的排产工单、物料需求与维保窗口计划（独立存放，严禁冒充实测值）；
3. **预测与纠偏建议（Projected / Corrective Suggestions）**：仿真推演、故障预警或优化建议输出（须显式标为 `simulation` 或建议状态，人工确认或受控规则放行后方可在下游产生新计划或工单调整）。

---

## 2. 首期最小闭环核心对象清单（4 域 16 个核心对象）

为避免首期范围失控，在历史 35 个 Ontology 对象与 28 个 Essential 概念中，收敛出首期最小闭环必建的 **4 个业务域、16 个核心对象**：

### 域 A：制造范围与采集资产（管“在哪采、谁在采、采什么点”）
| 对象英文名 | 中文名 | 候选权威源 | 规范身份主键 | 标准映射（类型） | 继承来源与定位说明 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `ManufacturingRole` | 制造范围与角色 | 工程账本 / MES（配置） | `roleId + revision` | ISA-95 `HierarchyScope / EquipmentRole`（`profile_subset`） | 对应 ISA-95 站点/区域/产线/工位角色（原 `EC-024`），用于稳定构造 UNS 路径 |
| `PhysicalAsset` | 物理资产/设备工装 | EAM / 工程账本 | `assetId + revision` | ISA-95 `PhysicalAsset` + ISA-88 `Unit/EquipmentModule`（`direct`） | 具体可维护物理设备/传感器实例（原 `EC-010`），通过有效期映射绑定到角色 |
| `DataPointDefinition` | 数据点定义 | 工程账本 / 工艺 | `pointId + revision` | OPC UA / AAS `SubmodelElement`（`profile_subset`） | 信号的稳定语义、类型与工程单位定义（原 `EC-027`），独立于 PLC/OPC UA 地址 |
| `PointBinding` | 点位协议绑定 | OT 工程配置 | `bindingId + revision` | OPC UA `NodeId` / MQTT 绑定（`enterprise_extension`） | 把 `DataPointDefinition` 绑定到具体协议、NodeId/Topic 与物理资产（原 `EC-028`） |

### 域 B：工艺定义与工单采用（管“按什么做、冻结哪一版”）
| 对象英文名 | 中文名 | 候选权威源 | 规范身份主键 | 标准映射（类型） | 继承来源与定位说明 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `BOPRoute` | 工艺路线 | PLM / MES | `bopRouteId + revision` | ISA-95 `OperationsDefinition / WorkMaster`（`profile_subset`） | 产品或部组件有序工序序列；若存在站点打包需求，可挂接可选 `ManufacturingInstruction` |
| `OperationDefinition` | 工序定义 | PLM / MES | `operationDefId + revision` | ISA-95 `OperationsSegment` + ISA-88 `Operation/Phase`（`profile_subset`） | 定义工序目标、资源能力要求与质量控制点；下含 `StepDefinition` / `WorkPointTemplate` |
| `ProcessStandard` | 工艺参数标准 | PLM / QMS | `processStandardId + revision` | ISA-95 `ParameterSpecification` / ISA-88 配方参数（`profile_subset`） | 目标值、上下公差与适用资源能力（不直接绑死具体工位），用于现场判定 PASS/FAIL |
| `WorkOrder` | 生产工单（含采用记录） | ERP / MES | `workOrderId + revision` | ISA-95 `OperationsRequest / JobOrder` + 采用扩展（`profile_subset`） | 承载排产任务及下达时对 `MBOM` / `BOPRoute` / `WorkDirective` 版本的冻结引用 |

### 域 C：现场执行与参数观测（管“谁在什么时候干了什么、实测值是多少”）
| 对象英文名 | 中文名 | 候选权威源 | 规范身份主键 | 标准映射（类型） | 继承来源与定位说明 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `ProductSN` | 产品序列号 | MES | `productSn + revision` | ISA-95 `MaterialSublot`（序列化实例，`direct`） | 单件或部组件实例追踪主线；首期明确区分在制载体与整机标识 |
| `OperationExecution` | 工序/作业点执行实例 | MES / EdgeApp | `executionId + revision` | ISA-95 `SegmentResponse / JobResponse`（`profile_subset`） | 合并首期 `OperationInstance` 与 `WorkPointInstance` 最小执行上下文（关联工单、SN、工位与实际资源） |
| `MaterialLot` | 物料批次/关键子件 | ERP / WMS / MES | `lotId + materialId + revision` | ISA-95 `MaterialLot`（`direct`） | 记录投料消耗的批次或序列号，支撑物料消耗事件与实装关系回溯 |
| `ProcessParameterRecord` | 过程参数记录 | EdgeApp / IoTDB Writer | `recordId + revision` | ISA-95 `JobResponse` 参数实绩 + OPC UA `DataValue`（`profile_subset`） | 带工单、SN、标准与公差判定结果（`resultCode`）的现场测量事实，入库 IoTDB 与追溯视图 |

### 域 D：质量检验与实装证据（管“合格吗、有问题怎么处置、证据在哪”）
| 对象英文名 | 中文名 | 候选权威源 | 规范身份主键 | 标准映射（类型） | 继承来源与定位说明 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `InspectionRecord` | 检验记录 | QMS / MES | `inspectionRecordId + revision` | ISA-95 `TestResult`（`profile_subset`） | 针对工序或检验点的实检记录与结论 |
| `Nonconformance` | 异常/不合格品记录 | QMS / MES | `nonconformanceId + revision` | 质量管理闭环对象（`enterprise_extension`） | 触发超差或异常后的闭环对象（创建 → 处置决定 → 关闭） |
| `QualityGateRelease` | 质量门放行 | QMS | `qualityGateReleaseId + revision` | 质量放行签核对象（`enterprise_extension`） | 阶段/整星级放行裁决，必须绑定有效检验/测试/异常关闭证据 |
| `AsBuiltRelation` | 实装与证据关联 | MES / QMS | `asBuiltRelationId + revision` | 数字线程实装谱系（`enterprise_extension`） | 将最终交付 `ProductSN` 与实际消耗 `MaterialLot`、执行参数及质量放行证据链锁定 |

> **二期扩展预留对象（首期不展开字段冻结）**：`EngineeringContract`、`EngineeringBaseline`、`VerificationSpecification`、`DeliveryRecord`、`HandlingUnit` / `BinSlot`、`EC-030 受控程序包`、`EC-031 加工参数集`。

---

## 3. 规范关系（Canonical Relation）写入原则

继承 `canonical-relation-schema-v0.3` 确立的五条铁律，所有写入主账本或关系视图的边必须遵守：
1. **一事一主关系**：写入层只允许存在唯一规范关系族名称，禁止同一业务事实同时写入多套别名关系；废止旧 `ER-xxx` ID 新写入，历史数据仅通过兼容视图只读投影。
2. **端点必须带修订**：关系两端的 `source` 与 `target` 均须显式提供 `kind + id + revision`；禁止仅传业务编号而不带版本号。
3. **禁止宽泛成员/证据关系**：沿用已批准的拆分规范——路线、资源组、工作流、基线成员拆分为精确关系族；验证活动产生证据、引用证据与资格引用证据分开表达。
4. **注册表白名单与 `writeStatus` 门禁**：
   - `approved` 且端点类型命中 `approvedEndpointPairs`：允许正式写入；
   - `pendingReview`：只允许进入候选/试用区，禁止进入已批准正式事实区；
   - 未登记关系或越权端点组合：直接拒绝写入并进入问题队列。
5. **同快照/同批次冲突拦截**：在事务写入前联合已存记录检查重复、互斥冲突与基数约束，失败整体回滚，不得留半套边记录。

### 3.1 跨工具公共基础规范关系（`writeStatus: approved`）

以下 4 条基础业务关系已登记至 `profiles/canonical_relations.json`，供供应链规划、价值流诊断、布局、排程仿真与车间执行等工具统一复用：

| 规范关系族 | 业务含义 | 基数 | 允许端点对（源 → 目标） |
| :--- | :--- | :--- | :--- |
| `ROLE_LOCATED_IN_SITE` | 制造角色（工位）在有效期内位于特定厂区 | 多对一 | `ManufacturingRole → Site` |
| `ROLE_USES_CALENDAR` | 制造角色或厂区采用特定班次日历 | 多对一 | `ManufacturingRole → CalendarProfile`、`Site → CalendarProfile` |
| `BOM_CONSUMES_MATERIAL` | 物料清单消耗具体物料定义 | 多对多 | `BOMDefinition → MaterialDefinition` |
| `WORK_ORDER_FULFILLS_DEMAND` | 生产工单满足需求订单 | 多对多 | `WorkOrder → OrderDemand` |

上述关系族与既有关系族遵循同一铁律：一事一主关系、双端 `kind + id + revision` 带修订、禁止宽泛成员/证据别名；写入正式事实区前须命中各关系族的 `approvedEndpointPairs` 白名单。

### 3.2 L0 共享主锚点补充清单（`sc-cdm-core`）

除首期 4 域 16 个核心对象外，跨工具共享的 L0 轻量主锚点由 `packages/sc_cdm_core/` 维护（8 类共 10 份 Schema）：`Site`、`ManufacturingRole`、`PhysicalAsset`、`MaterialDefinition`、`BOMDefinition`、`BOPRoute`、`OperationDefinition`、`CalendarProfile`、`OrderDemand`、`WorkOrder`。

- 其中 `Site`、`MaterialDefinition`、`BOMDefinition`、`CalendarProfile`、`OrderDemand` 为补充主档，用于承载厂区、物料主档、物料清单、班次日历与需求订单等跨工具公共身份；
- 补充主锚点通过上述 4 条规范关系与 16 个核心对象衔接：工位归属厂区、工位/厂区采用班次日历、物料清单消耗物料、生产工单满足需求订单；
- 主锚点定位为 L0 共享轻量契约，只保留公共身份与稳定属性，不吸收画布、仿真、排程或规划假设等专业视图字段。

---

## 4. 首期进入 Phase 1 前必须确认的 4 项最小业务决策

参考原 Ontology 5 个 P0 blocker，首期启动前聚焦以下 **4 项必须拍板问题**（未确认前对应字段保持可配或标为 `candidate_not_approved`）：

| 编号 | 待拍板问题 | 可选方案 | 对首期 CDM / UNS 的影响 |
| :--- | :--- | :--- | :--- |
| **DEC-01** | 工单下达时如何冻结 MBOM / BOP / 工艺标准？ | A. 仅引用受控定义版本<br>B. 生成工单独立快照副本<br>C. 引用受控版本 + 关键参数固化到工单上下文 | 决定 `WorkOrderReleased` 载荷结构及工单修改期间的追溯口径 |
| **DEC-02** | 物料、工艺标准与工单的属性级权威源边界？ | 拆分为创建方、批准方、发布事件方与消费方（PLM / ERP / MES / QMS） | 决定 `uns-pubsub-matrix` 中每个 Topic 的合法 `publishers` 白名单 |
| **DEC-03** | 首期制造追溯的最小落脚点颗粒度？ | A. 工单 + 产品 SN + 工序<br>B. 细化到工步 + 作业点（`WorkPoint`）+ 物料批次 | 决定 `ProcessParameterRecorded` 与 `AsBuiltRelation` 的必填引用键 |
| **DEC-04** | 物理设备更换或校准时如何保持路径稳定？ | 路径固定为 `ManufacturingRole`，`PhysicalAsset` 切换通过账本有效期映射 + 元数据事件刷新 | 决定 OT 边缘网关点位绑定表的变更触发机制 |
