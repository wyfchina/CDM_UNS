# DIAMOND 参考映射边界与 Simio 仿真导出最小字段清单

> **文档状态**：`v0.1 参考映射基线（只读参考，不改动核心 16 对象冻结契约）`  
> **参考原件位置**：`docs/Simplan/`（只读外部资料，严禁修改原文件）  
> **上位约束**：[行业标准参考资料目录](README.md)、[CDM 数据字典](../data-dictionary.md) 与仓库治理红线（`GEMINI.md` §4）。

---

## 1. 定位与上下游接力边界

DIAMOND（*Digital plant modeling with neutral data formats*）与本项目的关系是**工程建厂阶段到现场运行阶段的上下游接力**，而不是同层替代方案。

- **接力分界线**：在 [Leitfaden_DIAMOND_Common_Data_Model.pdf](../Simplan/Leitfaden_DIAMOND_Common_Data_Model.pdf) 第 2 页图 2 中，官方明确标注 **`Produktion* = Nicht Fokus im DIAMOND-Projekt`（生产运行阶段非 DIAMOND 项目重点）**。DIAMOND 管到「厂房规划 → 多专业工程设计 → 虚拟调试（VIBN）移交标准化工程包」为止；`CDM_UNS` 则从「工单下达冻结 → 实时设备采集与 UNS 分发 → 公差与异常门禁 → 单件质量包与实装追溯」接棒运行。
- **格式与内核红线**：依照 [标准参考目录](README.md) 对 AAS / IEC 63278 的既定边界，本项目内部继续坚持**轻量 JSON CDM + 关系型事实账本 + UNS 路由**，**严禁**把 AutomationML（深层 XML）或完整 AAS Submodel 嵌套结构引入 `core/` 运行时契约或边缘实时流转。仅在对外移交、资产目录集成或仿真导出时，通过投影或导出适配器做单向转换。

---

## 2. 三层数据分离对照与 `docs/Simplan/` 材料采纳矩阵

DIAMOND 将工厂工程与运营中的资产数据按生命周期切分为三层，恰好对应 `CDM_UNS` 当前的设备与工位治理骨架；同时 [Betreiber.pdf](../Simplan/Common_Data_Teilmodelle/Betreiber.pdf) 单设的 `Technischer Platz`（技术位置）直接印证了本项目的 `DEC-04` 决策：

- **规划数据（`Planungsdaten`）→ `ManufacturingRole`**：定义工位/工艺槽位需要什么能力与稳定的 UNS 路径占位，不绑定具体设备序列号。
- **型号数据（`Typdaten`）→ `DeviceProfile`**：沉淀设备厂商型号级的能力模板与原始代码对照表（不直接代表现场某一台实机）。
- **实例数据（`Instanzdaten`）→ `PhysicalAsset` + 有效期角色挂接（`assetRoleMappings`）**：具体入厂的物理设备实例与主备切换关系；设备换枪或送检时切换物理实例而不改工位逻辑路径（对应 [data-dictionary.md](../data-dictionary.md) §4 `DEC-04`）。

下表给出 `docs/Simplan/` 下全部 7 组材料的处置结论：仅有设计、型号/实例治理及物流拓扑 4 类资料可吸收或用于仿真导出，电气施工与厂务基建模型明确排除在核心模型之外。

| 参考材料 | 核心内容摘要 | 与 `CDM_UNS` 对应层 | 处置结论 |
| :--- | :--- | :--- | :--- |
| [Leitfaden_DIAMOND_Common_Data_Model.pdf](../Simplan/Leitfaden_DIAMOND_Common_Data_Model.pdf) | 阐述「规划 / 型号 / 实例」三层划分、AAS + AML 协同、`GlobalAssetID` 全周期穿透、8 个 IDTA 子模型清单及四类角色推进检查表 | 四层架构、上游标准治理与 `DeviceProfile` 推进方法 | **吸收参考**（对齐概念、预留轻量锚点与准入流程） |
| [Betreiber.pdf](../Simplan/Common_Data_Teilmodelle/Betreiber.pdf) | 工厂运维视角层级（`Enterprise → Site → Area → Production Line → WorkCell → Equipment → Komponente`）及与实体部件解耦的 `Technischer Platz`（技术位置） | `ManufacturingRole`（稳定工位角色）与 `PhysicalAsset`（物理资产）分离 | **吸收概念背书**（印证 `DEC-04`，不照搬外部命名体系） |
| [Komponente.pdf](../Simplan/Common_Data_Teilmodelle/Komponente.pdf) | 用 `AspectCollection` 组织部件铭牌、分类（ECLASS/CDD）、文档、7 类连接器、3D 模型与技术数据 | `DeviceProfile` + `PhysicalAsset` + `PointBinding` | **按需截取**：仅吸收铭牌、分类与逻辑信号端口（`LogicConnector/SignalInterface`） |
| [Materialfluss.pdf](../Simplan/Common_Data_Teilmodelle/Materialfluss.pdf) | SimPlan 主导的物流仿真子模型：PPR 三元连接（`PPRConnector`）、顺序关系 `FollowedBy`、载具 `CarrierElement`、人工 `Werker` | 上游 `BOPRoute` / `OperationDefinition` 与下游 Simio 仿真导出 | **仅用于仿真导出投影**，不写入核心 16 对象 |
| [1.1_PPR-Kopplung.png](../Simplan/2023-09-25_PPR%20Kopplung/1.1_PPR-Kopplung.png) 及同目录 4 份 `.bpmn` | OEM 基础工程阶段的「工艺视图（工序定义）× 资源视图（资源类型）」双线拆解，以及按技术、空间与产能三步筛选分配资源 | `OperationDefinition`（提能力要求）与现场设备实例绑定边界 | **用于业务流与职能边界对齐** |
| [ECAD.pdf](../Simplan/Common_Data_Teilmodelle/ECAD.pdf) | EPLAN 电气原理细粒度：设备树、电缆树、端子（`ConnPoint`）、芯线（`Connection`）与触点（`Function`） | 低于制造执行与质量追溯粒度 | **明确排除** |
| [TGA.pdf](../Simplan/Common_Data_Teilmodelle/TGA.pdf) | 厂房公用工程：给排水、暖通、压缩空气管网、房间/柱网与物业面积 | 厂房基建与设施管理域 | **明确排除**（若后续采温湿度/气压，仅作为普通传感器测点挂接） |

---

## 3. 8 个 IDTA AAS 子模型与 `Komponente.pdf` 映射边界

指南第 18–19 页推荐组件数字化采用 `GlobalAssetID` + 8 个 IDTA 子模型；其中与 `CDM_UNS` 直接相关的只有标识、铭牌、技术参数和逻辑信号口 4 项，其余 3D 几何、手册和强电/机械连接器均不应进入运行台账。

| IDTA 子模型 / 组件方面 | 在 DIAMOND 中的用途 | 在 `CDM_UNS` 中的落位与当前已有字段 | 演进与排除边界 |
| :--- | :--- | :--- | :--- |
| `GlobalAssetID` | 跨规划、建造与运维阶段保持唯一资产身份 | 对应 `PhysicalAsset` 的 `id + revision` 主键 | 后续可在 `localExtensions` 或可选字段保留外部 `globalAssetId` 作跨系统对账锚点 |
| `SM_Digital Nameplate`（IDTA 02006） | 设备电子铭牌与出厂标识 | `PhysicalAsset` 已有 `assetSerialNumber`、`assetClass`、`manufacturer`、`modelName` | 无需重复建表；缺失外部标准分类码（如 ECLASS）时放入可选扩展 |
| `SM_Technical Data`（IDTA 02003） | 量程、额定参数与物理规格 | 校准字段在 `PhysicalAsset`（`calibrationStatus`、`calibrationValidUntil`）；信号量程在 `DataPointDefinition`（`rangeMin`、`rangeMax`、`engineeringUnit`） | 不把静态产品手册全文表搬进运行时账本 |
| `SM_Interface Connectors`（IDTA 02062）与 `Komponente` 端口 | 机械、液压、气动、电气、光学、逻辑信号 7 类端口 | 仅映射 `LogicConnector / SignalInterface` 到 `PointBinding`（`pointRef`、`assetRef`、`roleRef`、`protocol`、`protocolAddress`） | 机械/液压/气动/强电物理端口明确排除，不纳入 OT 采集契约 |
| `SM_Simulation`（IDTA 02005） | 交付仿真模型包与 FMU/行为模型引用 | 仅作为静态引用挂载在 `DeviceProfile` 元数据或 `vc`/`sim` 隔离环境配置中 | 仿真结果严格标记 `dataOrigin="simulation"`，禁止冒充生产实测 |
| `SM_Contact Information`（IDTA 02002） | 厂商与售后服务联系方式 | 仅作为可选维护备注或外部目录链接 | 不作为生产运行核心必填字段 |
| `SM_Handover Documentation`（IDTA 02004） | 移交手册、图纸与 CE 证书清单 | 由企业文档库或 PDM 保管，必要时记录文档索引 | 严禁把 PDF 二进制或文档树塞进 UNS / SQLite 主账本 |
| `SM_Provision of 3D Models`（IDTA 02026）与 `SM_ECAD`（IDTA 02074） | JT/Collada 3D 几何体与 EPLAN 端子接线图 | 无对应核心对象 | **明确排除**，保持制造运行数据模型轻量 |

---

## 4. 从 `CDM_UNS` 实测账本向 Simio / 离散事件仿真导出的最小字段清单

对照 [Materialfluss.pdf](../Simplan/Common_Data_Teilmodelle/Materialfluss.pdf) 的物流仿真需求，并严格遵守 [data-dictionary.md](../data-dictionary.md) §1.2 时间态隔离规则：**只能从 `CDM_UNS` 导出已校验的实测事实与生效配置，作为仿真模型的实证输入（如加工时间分布、一次合格率、返工比例、设备 MTBF/MTTR）；仿真跑出的预测结果若回流系统，必须留在 `sim` / `vc` 隔离环境且标注 `dataOrigin="simulation"`。**

以下 5 张最小导出表全部使用 `profiles/schemas/` 中已冻结的规范字段名与通用元数据字段。

### 4.1 工位与设备资源表（对应仿真 Server / Resource 基础清单）

本表解决仿真模型「有哪些工位、每个工位配置几台可用设备、当前主备能力如何」的问题。

| 仿真所需语义 | `CDM_UNS` 来源对象与配置 | 最小导出字段清单 | 导出/换算说明 |
| :--- | :--- | :--- | :--- |
| 工位节点定义 | `ManufacturingRole` | `id`、`revision`、`roleCode`、`displayName`、`hierarchyScope`、`capabilityTags` | 一个稳定工位角色通常映射仿真中的一个工作站（Server）或工位组 |
| 实体设备资产 | `PhysicalAsset` | `id`、`revision`、`assetSerialNumber`、`assetClass`、`manufacturer`、`modelName`、`calibrationStatus` | 区分物理资源池数量及当前可用/送检停用状态 |
| 工位—设备主备关系 | 现场配置 `assetRoleMappings` | `roleId`、`assetId`、`active` | 确定当前工作站生效的主用资源与备用切换能力 |

### 4.2 工艺路线与工序步骤表（对应仿真 Routing / Sequence 与检验标准）

本表提供不同产品型号经过哪些工位顺序、每道工序对应哪项标准节拍基准与质量判定规则。

| 仿真所需语义 | `CDM_UNS` 来源对象 | 最小导出字段清单 | 导出/换算说明 |
| :--- | :--- | :--- | :--- |
| 产品工艺路线 | `BOPRoute` | `id`、`revision`、`routeCode`、`productCode`、`operations` | 确定产品族的主加工序列（有序工序引用数组） |
| 工序能力与工步模板 | `OperationDefinition` | `id`、`revision`、`operationCode`、`operationName`、`requiredRoleCapabilities`、`standardRefs`、`workPointTemplates` | 通过 `requiredRoleCapabilities` 匹配可加工工位池 |
| 公差判定基准 | `ProcessStandard` | `id`、`revision`、`parameterName`、`pointId`、`engineeringUnit`、`targetValue`、`lowerLimit`、`upperLimit` | 为仿真质检分流逻辑提供参考判定边界 |

### 4.3 工单与单件到达表（对应仿真 Order Arrival / Source 激励）

本表把真实排产计划或历史实际投产记录转化为离散事件仿真的订单到达表与产品实例列表。

| 仿真所需语义 | `CDM_UNS` 来源对象 | 最小导出字段清单 | 导出/换算说明 |
| :--- | :--- | :--- | :--- |
| 生产工单需求 | `WorkOrder` | `id`、`revision`、`workOrderCode`、`productCode`、`targetQuantity`、`orderStatus`、`assignedRoleId`、`adoptedBopRouteRef`、`adoptedOperationRef`、`occurredAt` | 若用于历史回放仿真，取实际投产与工单批量；若用于未来排程评估，独立存放于「计划未来」区 |
| 单件序列实体 | `ProductSN` | `id`、`revision`、`productSn`、`productCode`、`carrierType`、`workOrderRef`、`lifecycleState` | 确定仿真实体（ModelEntity）类型、单件标识及所承载工单 |

### 4.4 实测节拍、良率与返工分布表（对应仿真 Processing Time 与 Routing Weight）

本表从现场执行台账统计真实作业耗时、一次合格率及不合格处置分流权重，避免仿真仅靠经验拍脑袋设常数。

| 仿真所需语义 | `CDM_UNS` 来源对象 / 帧 | 最小导出字段清单 | 导出/换算说明 |
| :--- | :--- | :--- | :--- |
| 工序开始/完成与实测节拍 | `OperationExecution` | `id`、`revision`、`executionCode`、`workOrderRef`、`productSnRef`、`operationDefRef`、`roleRef`、`physicalAssetRef`、`workPointCode`、`executionState`、`occurredAt`、`recordedAt` | 按同一 `executionCode` 或单件相邻工序事件的时间差拟合工位实测加工时间分布 |
| 节拍周期摘要事件 | `runtime/event` | `cycleId`、`cycleStatus`、`summaryMetrics`、`occurredAt` | 直接提取单次工艺循环耗时与完成状态 |
| 过程参数合格率 | `ProcessParameterRecord` | `workOrderRef`、`productSnRef`、`executionRef`、`roleRef`、`physicalAssetRef`、`pointId`、`measuredValue`、`engineeringUnit`、`resultCode`、`timeQualityStatus`、`occurredAt` | 按工位/设备/测点聚合 `PASS / FAIL` 比例；拟合前剔除或单列标注超差时钟偏差样本 |
| 异常返工 / 报废分流比 | `Nonconformance` | `ncrNumber`、`productSnRef`、`triggerRef`、`severity`、`ncrStatus`、`disposition` | 通过 `disposition`（返工 / 让步接收 / 报废隔离）统计仿真返工支路与报废支路概率 |

### 4.5 设备运行状态、停机与故障分布表（对应仿真 Reliability / Failure / MTBF-MTTR）

本表把设备运行时序里的状态迁移与报警日志转换为仿真设备的可用率、小停机和故障恢复分布。

| 仿真所需语义 | `CDM_UNS` 来源帧 / 配置 | 最小导出字段清单 | 导出/换算说明 |
| :--- | :--- | :--- | :--- |
| PackML 状态迁移时长 | `runtime/state` | `roleId`、`assetId`、`packmlState`、`qualityCode`、`occurredAt` | 统计 `Execute`（运行）、`Idle`（待料）、`Held`（暂停）、`Stopped/Aborted`（停机）持续时长，计算设备可用率与换型/阻塞时间 |
| 设备报警与停机分布 | `runtime/alarm` | `alarmCode`、`severity`、`alarmState`、`message`、`occurredAt` | 结合 `DeviceProfile` 代码对照表将厂商报警码翻译为规范故障类别，统计两次故障间隔（MTBF）与修复耗时（MTTR） |

### 4.6 对照 `Materialfluss.pdf` 的 3 项仿真外围补充（不改动核心 16 对象）

[Materialfluss.pdf](../Simplan/Common_Data_Teilmodelle/Materialfluss.pdf) 揭示了离散事件/物流仿真需要、但制造质量追溯主线不承载的 3 类外围参数；为守住「核心 16 对象最小闭环不膨胀」原则，这 3 项**应在仿真工程专题包或独立导出配置表中维护**：

| 仿真外围缺失项（来源：`Materialfluss.pdf`） | 业务含义与仿真用途 | 建议承载位置 |
| :--- | :--- | :--- |
| **物流拓扑与缓存（`FollowedBy`）** | 除 `BOPRoute` 工艺前后序外，物理工位之间的输送方向、传输时长、工位间缓冲库位容量与堵料约束 | 仿真站点配置文件或后续「物流仿真导出投影包」 |
| **载具与托盘循环（`CarrierElement`）** | 工装板/托盘总数上限、工位占用逻辑与空载具回流路径（已有 `ProductSN.carrierType` 作型号占位，缺数量与回环规则） | 仿真物料/载具配置表 |
| **班组人力与出勤（`Werker`）** | 班次日历、工位所需操作工资质及多工位巡检走动时间 | 班组排班/人力配置表（与 `ManufacturingRole` 关联，不入核心采集帧） |

---

## 5. 工程推进与集成商交付门禁借鉴（源自指南第 7–16 页）

结合 `Leitfaden_DIAMOND_Common_Data_Model.pdf` 给 OEM、集成商、工具商的落地方法，后续对外推广 `CDM_UNS` 时可直接复用三项实操抓手：

1. **分三阶渐进接入老设备与外部系统**：优先做高价值单场景受控文件交换（对应本项目受控 Excel/CSV 工单与点表导入）→ 再对接中央底座文件/标准包交换 → 最后接实时 API 与 UNS 订阅，避免一上来要求老 MES/老设备全面改造。
2. **按业务域递增扩展，不一次性全量切换**：先跑通单工位核心参数防错与质量包，再逐步叠加其他工位、设备模板与仿真回放验证。
3. **以「采购技术要求 + 自动门禁检查器」固化落地**：将 `scripts/validate_contracts.py` 与标准点表模板作为产线集成商与设备供应商交付数据的自动验收门禁（类似指南中 CADENAS DataChecker 的自动退回机制），不合格交付物直接退回整改，避免脏数据结构流入现场控制面。
