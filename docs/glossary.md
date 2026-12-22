# 专业术语、缩写与口径统一辞典（v0.2）

> **文档角色**：CDM_UNS 项目的**唯一正式术语、缩写与口径辞典**。所有架构文档、数据字典（[data-dictionary.md](data-dictionary.md)）、UNS 契约（[uns-topic-spec.md](uns-topic-spec.md)）、JSON Schema、代码注释与审计报告均以本辞典为准，禁止混用禁用或容易引起歧义的表达。  
> **汇入范围**：整合本项目核心架构（CDM / UNS）、行业标准（ISA-95 / ISA-88 / PackML / MQTT / Sparkplug / OPC UA / CloudEvents / AAS / DTDL / EPCIS）、`docs/Manufacturing AI/`（UMDA 参考书）以及工程治理与安全合规领域的全部高频专业名词与缩写。

---

## A–Z 英文缩写速查索引表

| 缩写 | 英文全称 | 中文名称 | 所属分类 |
| :--- | :--- | :--- | :--- |
| **3NF** | Third Normal Form | 第三范式 | 核心架构与数据建模 |
| **AAS** | Asset Administration Shell (IEC 63278) | 资产管理壳 | 国际标准与协议 |
| **ACL** | Access Control List | 访问控制列表 | 治理与安全 |
| **AIT** | Assembly, Integration and Test | 总装、集成与测试 | 制造业务与工程 |
| **APS** | Advanced Planning and Scheduling | 高级计划与排程系统 | 制造业务与系统 |
| **B2MML** | Business To Manufacturing Markup Language | 业务到制造标记语言 | 国际标准与协议 |
| **BIN** | Bin / BinSlot | 容器库位 / 料盒格位 | 制造业务与工程 |
| **BOP** | Bill of Process | 工艺路线 / 工艺清单 | 制造业务与工程 |
| **CBV** | Core Business Vocabulary | 核心业务词汇表（GS1） | 国际标准与协议 |
| **CDC** | Change Data Capture | 变更数据捕获 | 核心架构与数据集成 |
| **CDM** | Common Data Model | 规范数据模型 / 通用数据模型 | 核心架构与数据建模 |
| **CEP** | Complex Event Processing | 复杂事件处理 | 核心架构与流计算 |
| **CMMS** | Computerized Maintenance Management System | 计算机化维护管理系统 | 制造业务与系统 |
| **DMZ** | Demilitarized Zone | 网络隔离区 | 治理与安全 |
| **DTDL** | Digital Twins Definition Language | 数字孪生定义语言 | 国际标准与协议 |
| **EAM** | Enterprise Asset Management | 企业资产管理系统 | 制造业务与系统 |
| **EBOM** | Engineering Bill of Materials | 工程物料清单 | 制造业务与工程 |
| **EIH** | Edge Intelligence Hub | 边缘智能枢纽 | UMDA 参考架构 |
| **EMS** | Energy Management System | 能源管理系统 | 制造业务与系统 |
| **EPCIS** | Electronic Product Code Information Services | 电子产品代码信息服务 | 国际标准与协议 |
| **ERP** | Enterprise Resource Planning | 企业资源计划系统 | 制造业务与系统 |
| **ESD** | Emergency Shutdown | 紧急停车系统 | 治理与安全 |
| **ETL** | Extract, Transform, Load | 抽取、转换、加载 | 核心架构与数据集成 |
| **FAT** | Factory Acceptance Test | 工厂验收测试 | 制造业务与工程 |
| **FDA** | Food and Drug Administration (cGMP) | 美国食品药品监督管理局（现行药品生产质量管理规范） | 治理与安全 |
| **FDL** | Feedback Data Layer | 反馈数据层 | UMDA 参考架构 |
| **GDPR** | General Data Protection Regulation | 通用数据保护条例 | 治理与安全 |
| **GNN** | Graph Neural Network | 图神经网络 | 工业 AI |
| **HMI** | Human-Machine Interface | 人机界面 | 制造业务与系统 |
| **HU** | Handling Unit | 搬运单元 / 配送容器 | 制造业务与工程 |
| **IoT** | Internet of Things | 物联网 | 国际标准与协议 |
| **IPC** | Industrial Personal Computer | 工业控制计算机（工控机） | 制造业务与系统 |
| **ISA-88** | ANSI/ISA-88 (IEC 61512, S88) | 批处理控制标准 | 国际标准与协议 |
| **ISA-95** | ANSI/ISA-95 (IEC 62264, S95) | 企业与控制系统集成标准 | 国际标准与协议 |
| **KPI** | Key Performance Indicator | 关键绩效指标 | 制造业务与治理 |
| **LIMS** | Laboratory Information Management System | 实验室信息管理系统 | 制造业务与系统 |
| **MBOM** | Manufacturing Bill of Materials | 制造物料清单 | 制造业务与工程 |
| **MDM** | Master Data Management | 主数据管理 | 制造业务与治理 |
| **MES** | Manufacturing Execution System | 制造执行系统 | 制造业务与系统 |
| **MFA** | Multi-Factor Authentication | 多因素身份认证 | 治理与安全 |
| **MI** | Manufacturing Instruction | 制造作业包 / 工艺指导文件 | 制造业务与工程 |
| **MLOps** | Machine Learning Operations | 机器学习运维 | 工业 AI |
| **MOM** | Manufacturing Operations Management | 制造运营管理 | 制造业务与系统 |
| **MQTT** | Message Queuing Telemetry Transport | 消息队列遥测传输协议 | 国际标准与协议 |
| **NCR** | Nonconformance / Nonconformance Report | 不合格品 / 异常处置记录 | 制造业务与工程 |
| **NTP** | Network Time Protocol | 网络时间协议 | 国际标准与协议 |
| **OEE** | Overall Equipment Effectiveness | 设备综合效率 | 制造业务与指标 |
| **OPC UA** | OPC Unified Architecture | 开放平台通信统一架构 | 国际标准与协议 |
| **OT** | Operational Technology | 操作技术（车间控制与设备层） | 制造业务与安全 |
| **PackML** | Packaging Machine Language (ISA-TR88.00.02) | 包装机械语言与标准状态机 | 国际标准与协议 |
| **PFEP** | Plan For Every Part | 物料精益配送规划 | 制造业务与工程 |
| **PITR** | Point-in-Time Recovery | 任意时间点恢复 | 治理与安全 |
| **PLC** | Programmable Logic Controller | 可编程逻辑控制器 | 制造业务与系统 |
| **PLM** | Product Lifecycle Management | 产品生命周期管理系统 | 制造业务与系统 |
| **PTP** | Precision Time Protocol (IEEE 1588) | 精确时间协议 | 国际标准与协议 |
| **QMS** | Quality Management System | 质量管理系统 | 制造业务与系统 |
| **QoS** | Quality of Service | 服务质量等级（MQTT 投递语义） | 国际标准与协议 |
| **RBAC** | Role-Based Access Control | 基于角色的访问控制 | 治理与安全 |
| **RFC 3339** | Internet Date/Time Format | 互联网日期时间格式规范 | 国际标准与协议 |
| **SAT** | Site Acceptance Test | 现场验收测试 | 制造业务与工程 |
| **SCADA** | Supervisory Control and Data Acquisition | 数据采集与监视控制系统 | 制造业务与系统 |
| **SDN** | Software-Defined Networking | 软件定义网络 | 治理与安全 |
| **SemVer** | Semantic Versioning | 语义化版本号（`MAJOR.MINOR.PATCH`） | 国际标准与协议 |
| **SHA-256** | Secure Hash Algorithm 256-bit | 256 位安全散列摘要算法 | 治理与安全 |
| **SIS** | Safety Instrumented System | 安全仪表系统 | 治理与安全 |
| **SLA** | Service Level Agreement | 服务等级协议 | 治理与安全 |
| **SN** | Serial Number | 产品序列号 | 制造业务与工程 |
| **SoR** | System of Record | 权威事实源 | 核心架构与治理 |
| **TLS** | Transport Layer Security | 传输层安全加密协议 | 治理与安全 |
| **UDL** | Unified Data Layer | 统一数据层 | UMDA 参考架构 |
| **UMDA** | Unified Manufacturing Data Architecture | 统一制造数据架构 | UMDA 参考架构 |
| **UNS** | Unified Namespace | 统一命名空间 | 核心架构与实时总线 |
| **VC** | Visual Components | 3D 制造与产线仿真软件 | 制造业务与系统 |
| **WMS** | Warehouse Management System | 仓库管理系统 | 制造业务与系统 |
| **XAI** | Explainable AI | 可解释人工智能 | 工业 AI |

---

## 1. 核心架构与 UMDA 体系术语

| 术语（英文/缩写） | 中文解释 | 业务含义与在本项目中的使用边界 |
| :--- | :--- | :--- |
| **规范数据模型（CDM, Common Data Model）** | 跨系统统一逻辑数据底座 | 定义制造各域共享的核心对象、属性、标准语义与规范关系，充当各业务系统的“通用翻译器”；不绑定单一物理数据库，不等同于大宽表。 |
| **统一命名空间（UNS, Unified Namespace）** | 实时发布-订阅消息命名空间 | 采用分层主题（Topic）组织事件与运行数据的实时路由中枢（本项目由 EMQX 承载）；**只承担路由与分发，不替代权威事实库或历史存储**。 |
| **统一制造数据架构（UMDA, Unified Manufacturing Data Architecture）** | 五位一体制造数据参考架构 | 整合 CDM、UNS、UDL、EIH 与 FDL 的端到端蓝图。本项目 Phase 1 先落地「CDM + UNS + 最小 UDL」，Phase 2–3 按需演进 EIH 与 FDL。 |
| **统一数据层（UDL, Unified Data Layer）** | 企业级跨域数据集成与访问层 | 协调不同领域 CDM、管理共享参考数据映射（如解决 `batch` 与 `lot` 同义异名），并支持数据联邦与选择性物理摄取；首期由关系账本 + IoTDB + 参考映射构成。 |
| **边缘智能枢纽（EIH, Edge Intelligence Hub）** | 车间/厂区边缘计算与编排层 | 贴近机台进行高频信号过滤、异常截取、情境打标与低延迟推理；受控于全局 CDM/数据契约与安全边界（Phase 2–3 扩展）。 |
| **反馈数据层（FDL, Feedback Data Layer）** | 只追加（Append-Only）闭环反馈库 | 记录分析/AI 建议、输入上下文、人工审批/驳回/调整动作及现场真实成效，**严禁覆写原始生产实测事实**，用于审计追溯与持续校准（Phase 2–3 扩展）。 |
| **数据契约（Data Contract）** | 源头交换与质量约束协议 | 生产者与消费者之间的机器可读协议，在数据生成源头强制规定 Schema 结构、采样频率、质量门槛、SLA、安全密级与留存策略，避免“先污染后清洗”。 |
| **通用外部系统模拟器（Generic External-System Simulator）** | 按统一业务契约模拟专业系统行为的验证环境 | 以可控的外部服务模拟 MES、ERP、PLM、QMS 等系统的接口交互、业务响应和故障情形，用于验证平台集成与业务闭环；不代表任何厂商产品兼容性，也不替代客户现场验收。 |
| **产品候选版（Product Candidate）** | 可部署并可配置、等待客户环境验收的产品版本 | 通过通用外部系统模拟器的端到端闭环与场景复用验收；不等同于特定厂商兼容认证、现场验收通过或生产 SLA 承诺。 |
| **数据产品（Data Product）** | 领域封装的可复用数据资产 | 由特定业务域负责的标准化数据集或事件流，自带清晰 Schema、质量 SLA、血缘说明与访问策略，供下游应用安全订阅或查询。 |
| **数据联邦（Data Federation）与数据虚拟化（Data Virtualization）** | 跨源虚拟联合访问模式 | 通过虚拟接口或参考键映射直接按需访问留存在源系统的明细数据，避免把所有系统全量物理拷贝进单一中心库。 |
| **数据网格（Data Mesh）** | 按领域分权的数据治理范式 | 强调各业务域对其拥有的数据产品负质量与管护全责，而不是全部堆积由中心 IT 团队单点背锅（高阶治理形态，需先有稳定 CDM/UDL 底座）。 |
| **数据目录（Data Catalog）与数据血缘（Data Lineage）** | 资产索引与全链路出处追踪 | 数据目录登记数据源、字段定义、管护人与质量指标；数据血缘记录数据从产生、转换、流转到决策消费的全路径（即使原始采样点降冷归档，血缘索引仍须保留）。 |
| **工业历史数据库（Data Historian）** | 高频时序数据专用库 | 针对带时间戳的高频工业传感器测量值进行高压缩存储与区间检索的数据库（本项目首期采用 **Apache IoTDB**）。 |
| **数字线程（Digital Thread）与数字孪生（Digital Twin）** | 历史谱系追踪 vs. 动态状态镜像 | **严格关注点分离**：数字线程记录产品与工艺“从何处来”的不可变全生命周期谱系（如 `AsBuiltRelation`）；数字孪生映射资产/产线“当下怎样、假设调整会怎样”。二者共用 CDM/UDL，互不篡改。 |
| **第三范式（3NF, Third Normal Form）** | 关系数据库规范化原则 | 要求非主键字段仅直接依赖于主键，消除传递依赖与数据冗余，保障 CDM 关系账本内部结构一致与可维护性。 |
| **变更数据捕获（CDC）、ETL 与复杂事件处理（CEP）** | 数据同步与流计算机制 | **CDC** 仅捕获并流式推送源库增量变化；**ETL** 执行抽取、转换与加载；**CEP** 在多条实时流上实时关联复杂模式（如同时关联温度、振动与工单状态触发预警）。 |

---

## 2. 国际标准与工业通信协议

| 标准 / 协议 | 全称与代号 | 核心语义与在本项目中的职责边界 |
| :--- | :--- | :--- |
| **ISA-95** | ANSI/ISA-95 (IEC 62264) | 确立企业与控制系统集成的分层模型（`Enterprise → Site → Area → WorkCenter → WorkUnit`）及生产、质量、物料、维护信息模型。在本项目中回答 **Where / Who / What**，是 CDM 业务主干。 |
| **B2MML** | Business To Manufacturing Markup Language | ISA-95 的官方 XML/JSON 交换实现规范。本项目采纳其概念语义构建**轻量 JSON Profile**，不在实时 UNS 消息中照搬其深层嵌套 XML，仅在外部系统适配器按需转换。 |
| **ISA-88** | ANSI/ISA-88 (IEC 61512, S88) | 批处理与模块化工艺控制标准，定义设备物理分解（`Process Cell → Unit → Equipment Module → Control Module`）与配方工序分解（`Procedure → Operation → Phase`）。在本项目中回答工艺 **Why / How / When**，补齐 `WorkUnit` 以下设备内部结构。 |
| **PackML & PackTags** | ISA-TR88.00.02 | ISA-88 衍生标准，规定离散与包装设备的标准状态机（`Idle / Starting / Execute / Holding / Held / Aborting / Stopped` 等）与标准状态标签。本项目用于统一 UNS 运行数据 `state` 载荷枚举。 |
| **MQTT 5.0** | OASIS MQTT Version 5.0 | 轻量级发布/订阅传输协议。规定 Topic UTF-8 编码、大小写敏感、通配符 `+`/`#` 仅限订阅端使用、`$` 为服务端保留前缀、**QoS（0 最多一次 / 1 至少一次 / 2 恰好一次）**、**Retained（保留最新快照消息）**与 **Message Expiry（消息过期时间）**。不定义业务本体。 |
| **Sparkplug 3.0** | Eclipse Sparkplug Specification 3.0 | 建立在 MQTT 之上的工业边缘遥测规范，定义原生路径 `spBv1.0/{group_id}/{message_type}/{edge_node_id}[/{device_id}]` 与 **NBIRTH / NDEATH / DBIRTH / DDEATH / DDATA** 出生/死亡及指标机制。**严禁前置 `{environment}` 或改写原生路径**，环境隔离依靠独立 Broker 或受控桥接实现。 |
| **OPC UA** | IEC 62541 (含 Part 14 PubSub) | 工业设备互操作统一架构，提供地址空间（**NodeId**）、数据值模型（**DataValue**）、标准质量码（**StatusCode**：`Good / Uncertain / Bad`）、**SourceTimestamp / ServerTimestamp** 双时间戳及 PubSub over MQTT 映射。禁止把 NodeId 直接当作内部 CDM 业务身份。 |
| **CloudEvents 1.0** | CNCF CloudEvents Specification 1.0 | 行业通用的云原生事件信封规范，规定 `specversion`、`id`、`source`、`type`、`time`、`subject`、`data` 等标准头字段，并通过扩展字段容纳本项目治理元数据，避免厂商锁定。 |
| **AAS & IEC 61360** | Asset Administration Shell (IEC 63278) | 工业 4.0 数字资产管理壳与标准属性语义字典（IRDI），用于表达资产子模型引用与跨厂商受控属性参考。 |
| **DTDL** | Digital Twins Definition Language | 微软主导的开放 JSON-LD 数字孪生建模语言，核心原语包括 `Telemetry`（遥测）、`Property`（属性）、`Command`（命令）、`Component`（组件）与 `Relationship`（关系）。本项目仅借鉴其原语分类对齐 `dataClass`，不绑定特定云平台。 |
| **EPCIS 2.0 / CBV 2.0** | GS1 EPCIS & Core Business Vocabulary | 供应链与物流追溯标准（`ObjectEvent`、`AggregationEvent`、`TransformationEvent`、`AssociationEvent`）。本项目将其定位为**非破坏式兼容导出投影**，不反向替换 CDM 主键。 |
| **JSON Schema (Draft 2020-12)** | IETF JSON Schema Draft 2020-12 | 本项目静态与运行态契约的机器校验标准格式，统一由 `core/` 校验器加载执行，禁止手写字段子集检查替代。 |
| **SemVer / RFC 3339 / NTP & PTP** | 语义化版本、时间格式与时钟同步协议 | **SemVer**（`主.次.修订`）用于载荷 Schema 精确版本；**RFC 3339** 规定带时区偏移的时间戳格式；**NTP**（毫秒级）与 **PTP**（亚微秒级）用于保证边缘设备与网关时钟同步并在 `health` 载荷中上报偏差。 |

---

## 3. 制造业务系统、工程与执行对象术语

### 3.1 业务与控制软件系统

| 系统 / 缩写 | 全称 | 职责定位与在 CDM/UNS 中的角色 |
| :--- | :--- | :--- |
| **ERP** | Enterprise Resource Planning | 管理销售/生产主订单、采购、库存财务账与物料主数据基线，通常作为工单与物料基础定义的上游权威源之一。 |
| **PLM** | Product Lifecycle Management | 管理产品设计构型（EBOM）、工程变更、工艺标准与 MBOM/BOP 定义基线。 |
| **MES / MOM** | Manufacturing Execution System / Manufacturing Operations Management | 承接生产工单下达、工序过站、SN 绑定、投料与现场执行记录；MOM 涵盖更广义的计划、执行、质量与物流运营。 |
| **APS** | Advanced Planning and Scheduling | 依据产能、物料齐套与约束计算排产序列（与 `SC Plan` 计划层对应）；在主排程确认后向 MES 下达可执行工单。 |
| **QMS** | Quality Management System | 管理检验计划、检验记录、**不合格品处置（NCR）**、让步放行与 **质量门放行（QualityGateRelease）** 的权威系统。 |
| **WMS** | Warehouse Management System | 管理仓储库位、容器（**HU**）、容器格位（**BIN**）、批次收发与线边物料配送。 |
| **EAM / CMMS** | Enterprise Asset Management / Computerized Maintenance Management System | 管理物理资产台账、设备状态、备品备件、预防性维保工单与设备校准有效期。 |
| **LIMS** | Laboratory Information Management System | 管理理化、环境或材料实验室样品流转、检测任务与检验报告。 |
| **SCADA / PLC / HMI / IPC** | 监控采集、控制器、人机界面与工控机 | **PLC** 执行毫秒级设备控制；**HMI** 提供机台旁人机操作交互；**SCADA** 汇集现场信号监视；**IPC** 承载边缘采集网关或本地计算节点。 |
| **EMS** | Energy Management System | 监测设备与产线能耗、峰谷电价响应与碳排统计。 |
| **MDM** | Master Data Management | 跨 PLM/ERP/MES/QMS 建立客户、物料、供应商、设备等黄金记录与跨系统 ID 归并规则的主数据治理系统。 |
| **VC / Simio** | Visual Components / Simio | **VC** 用于 3D 产线布局、运动学与虚拟调试仿真；**Simio** 用于离散事件运营仿真（均属 `simulation` 环境，严禁混入 `prod` 事实）。 |

### 3.2 工程定义、制造执行与质量核心对象

| 术语 / 缩写 | 中文名称 | 清晰定义与边界说明 |
| :--- | :--- | :--- |
| **AIT** | 总装、集成与测试 | 复杂装备（如卫星、航空器）从部组件总装、系统集成到环境/功能测试的核心制造阶段。 |
| **EBOM 与 MBOM** | 工程 BOM 与制造 BOM | **EBOM** 按产品设计功能结构组织；**MBOM** 按制造装配与工艺领料结构重构。 |
| **BOP（`BOPRoute`）** | 工艺路线 | 规定某产品或部组件经过哪些有序工序（`OperationDefinition`）及相应工艺条件。 |
| **`OperationDefinition` / `StepDefinition` / `MI`** | 工序定义 / 工步定义 / 可选作业包 | 工序与工步为受控工艺定义层级；**`MI`（ManufacturingInstruction）** 仅在业务确认存在时，作为 `BOPRoute → MI → OperationDefinition` 的站点打包容器，**严禁把 `MI` 当成工步或把 `StepDefinition` 挂在 `MI` 下**。 |
| **`WorkMaster` / `WorkDirective` / `WorkDirectiveAdoption`** | 工作主定义 / 具体工作指令 / 工单指令采用记录 | `WorkMaster` 定义通用方法；`WorkDirective` 结合产线/资源资格做工程适配；`WorkDirectiveAdoption` 记录工单下达时冻结选用哪一版本指令，**工单不得反向改写上游工程定义**。 |
| **`ManufacturingRole` vs. `PhysicalAsset`** | 制造角色与物理资产 | 前者表达 ISA-95 层级下的稳定岗位/工位角色（如 `role-tightening-03`），用于稳定构造 UNS 路径；后者表达带序列号的具体实体设备，通过账本有效期映射绑定到角色。 |
| **`DataPointDefinition` vs. `PointBinding`** | 数据点定义与点位绑定 | 前者定义采集信号的稳定业务语义、数据类型与工程单位；后者定义该信号在具体协议（如 OPC UA NodeId、MQTT Topic）下的物理地址。地址变化只升级绑定修订，不断语义链。 |
| **`ProductSN` / `MaterialLot` / `MaterialSublot`** | 产品序列号与物料批次/子批次 | 分别追踪单件成品/部组件实例与原材料批次/序列号，是物料消耗与实装谱系的主线标识。 |
| **`As-Built`（`AsBuiltRelation`）** | 实装谱系 | 记录某件最终交付 `ProductSN` 实际装入了哪些 `MaterialLot`/子件 SN、经过哪道工序执行与参数检验、由哪份质量门放行的不可变关联链。 |
| **NCR（`Nonconformance`）** | 异常 / 不合格品处置 | 覆盖从发现超差创建（`Created`）、评审处置决定（`DispositionDecided`：返工/报废/让步接收）到验证关闭（`Closed`）的质量闭环对象。 |
| **`QualityGateRelease`** | 质量门放行 | 阶段或整机转序前的强制放行签核记录，必须绑定齐备的检验、测试及异常关闭证据。 |
| **HU / BIN / PFEP** | 搬运单元 / 容器格位 / 精益配送规划 | **HU** 为物理配送或周转容器；**BIN** 为容器内部存储格位；**PFEP** 定义每个物料的包装规格、配送批量、线边库存上下限与目标工位。 |
| **OEE** | 设备综合效率 | 衡量设备有效产出的经典指标：$\text{OEE} = \text{时间开动率} \times \text{性能开动率} \times \text{合格品率}$。统计前必须具备班次日历、计划停机与良品口径，不可仅靠加工时长估算。 |
| **FAT / SAT** | 工厂验收测试 / 现场验收测试 | **FAT** 为设备/系统出厂前在制造厂进行的验收；**SAT** 为安装到最终生产现场后的集成验收。沙盘或仿真通过不能替代 FAT/SAT。 |
| **EC-030 / EC-031** | 受控程序包 / 加工参数集 | 参考库已规划的二期专题概念：分别管理带文件哈希清单的受控 NC/机器人程序包，以及绑定适用设备范围与公差上下限的加工参数集。 |

---

## 4. UNS 运行数据类别与可靠传输机制

### 4.1 运行数据 8 类受控 `dataClass`
在运行数据 Topic `{env}/uns/{enterprise}/{site}/{area}/{workCenter}/{workUnit}/{asset}/{dataClass}/v{major}` 中，末段强制使用以下 8 类小写枚举（高频测量与低频元数据分离）：

| `dataClass` | 中文含义 | 典型内容与传输策略 |
| :--- | :--- | :--- |
| **`metric`** | 高频测量帧 | 扭矩、角度、温度、振动等连续数值；**不默认 retained**，只带 `pointId`、值、`sequenceNumber`、时间与质量码。 |
| **`state`** | 当前状态快照 | 设备/工位实时状态（建议对齐 PackML 状态枚举）；**允许 retained**，新订阅者上线即获知最新状态。 |
| **`alarm`** | 设备报警 | 报警触发、严重度、确认与清除事件。 |
| **`event`** | 设备离散循环事件 | 单次加工/拧紧循环完成事件（含 `cycleId` 与摘要），**不 retained**。 |
| **`setpoint`** | 设定值 | 工艺目标设定值下发或回读（首期仅做只读观测，不开放无审计远控）。 |
| **`parameter`** | 运行参数快照 | 设备当前激活的工艺参数集或配方参数键值（按版本号 retained）。 |
| **`health`** | 网关/采集器健康度 | 在线心跳、NTP/PTP 时钟偏差毫秒数、本地缓存水位与丢包计数（**允许 retained**）。 |
| **`metadata`** | 点位与资产元数据 | 点位清单、工程单位、量程、协议绑定与资产映射版本，低频变更发布（**允许 retained**）。 |

### 4.2 一致性、身份与可靠传输机制

| 术语 | 中文解释 | 核心规则与约束 |
| :--- | :--- | :--- |
| **对象身份三元组（`kind + id + revision`）** | 规范对象唯一标识 | 任何内部对象引用与规范关系端点必须同时提供类型、编号与受控修订；禁止使用 `latest` 等动态别名，禁止把外部 **`externalVersion`** 静默当成内部 `revision`。 |
| **规范关系（Canonical Relation）** | 一事一主受控关系边 | 写入层只允许注册表批准（`approved`）且端点组合合法的规范关系族；旧宽泛关系（如 `includesMember`）与旧 `ER-xxx` ID 禁止新写入。 |
| **受控本地扩展（`localExtensions`）** | 厂区/专题扩展隔离区 | 核心 CDM 保持全局统一；特定厂区或工艺新增字段收入 `localExtensions`，须登记 Schema 与管护人，不破坏核心字段。 |
| **三类时间戳（`occurredAt` / `receivedAt` / `recordedAt`）** | 发生 / 接收 / 落库时间 | 分别记录设备物理发生时刻、边缘网关接收时刻与账本入库时刻（带时区 RFC 3339），严禁混用或用接收时间冒充发生时间。 |
| **数据来源（`dataOrigin`）与权威状态（`authorityStatus`）** | 来源性质与确权级别 | `dataOrigin` 枚举：`production` / `synthetic_demo` / `simulation`；`authorityStatus` 枚举：`approved` / `field_verified` / `candidate_not_approved`。**演示与仿真数据严禁发布为 `approved`**。 |
| **Outbox（`event_outbox`）** | 事务发件箱 | 与业务事实在同一数据库事务内写入的待发事件表，消除“写库成功但发 MQTT 失败”或“发出幽灵事件”的不一致。 |
| **Consumer Inbox & Consumer Checkpoint** | 幂等收件箱与消费断点 | **Consumer Inbox** 依据 **幂等键（Idempotency Key，如 `eventId`）** 防止重复消费写重账；**Consumer Checkpoint** 记录各 Topic 已确认位点以支持断线按序补读。 |
| **SoR vs. Projection** | 权威事实源 vs. 查询投影 | 业务系统/工程账本是权威写入口（SoR）；Neo4j 图谱、OpenMetadata 目录或统计看板仅是只读投影（Projection），禁止反向写入或作为事件发布方。 |
| **权威归属映射（Authority Assignment）** | 业务数据与动作的权威系统配置 | 按客户、业务对象/字段及业务动作指定权威系统与写入边界；平台可保留来源和追溯信息，并通过授权动作调用权威系统，不得以固定的系统名称推断所有客户的权威归属。 |

---

## 5. 数据治理、网络与合规安全术语

| 术语 / 缩写 | 中文解释 | 在本项目中的含义与要求 |
| :--- | :--- | :--- |
| **数据管护者（Data Steward）** | 领域数据责任人 | 在 Topic 注册表与 CDM 域中明确的业务或技术责任人，对其管辖领域数据的口径定义、质量规则与变更评审负责。 |
| **SLA** | 服务等级协议 | 在数据契约中约定的数据刷新周期、最大端到端允许延迟、可用性指标及质量合格率底线。 |
| **RBAC & MFA** | 基于角色的访问控制与多因素认证 | 按岗位角色严格隔离读取与修改权限（如操作员看本工位、工程师审标准、投影库只读）；关键管理与审批操作须经 MFA 校验。 |
| **Zero Trust（零信任）** | 零信任安全架构 | 不因设备或服务处于内网就默认可信；所有接入 Broker、网关与账本的客户端均须持续校验身份、证书与 Topic 级 **ACL** 权限。 |
| **TLS** | 传输层安全协议 | 生产与跨区 MQTT/HTTP 通信必须启用 TLS 加密，防止生产工艺参数与控制消息被窃听或中间人篡改。 |
| **DMZ & IT/OT 分区** | 隔离区与网段隔离 | IT 工程/业务网与 OT 车间控制网之间通过 DMZ 隔离；工程 Broker 与 OT 边缘 Broker 分区部署，仅通过受控白名单桥接同步。 |
| **SHA-256** | 256 位文件/载荷内容摘要 | 用于校验程序包、工程原件、配置清单与验证报告的字节完整性，防止静默篡改或同名异容。 |
| **PITR** | 任意时间点恢复 | 数据库容灾能力，支持账本在意外损坏或误操作时恢复到指定历史时刻。 |
| **SIS / ESD** | 安全仪表系统 / 紧急停车系统 | 独立于普通控制与 IT/AI 系统的底层物理安全联锁。任何 AI 或上层调度指令不得绕过 SIS/ESD 的物理硬保护边界。 |
| **ISO 9001 / 14001 / 27001 / NIST 800-171 / FDA cGMP / GDPR** | 质量、环境、信息安全与行业合规标准 | 分别对应质量体系（9001）、环境管理（14001）、信息安全（27001）、防务供应链受控非密信息（NIST 800-171）、医药/高监管数据完整性（cGMP）及个人隐私保护（GDPR），决定审计追踪与冷归档保留年限。 |

---

## 6. 工业 AI 与模型治理术语

| 术语 / 缩写 | 中文解释 | 业务定位与安全治理边界 |
| :--- | :--- | :--- |
| **Agentic AI（智能体 AI）** | 具备自主协同与动作执行能力的 AI | 能够在预设边界内持续监测并协调多系统任务的 AI 代理；在制造现场必须受限于安全参数区间与人工审批门控，禁止无约束直控设备。 |
| **Causal AI（因果 AI）** | 因果推断人工智能 | 区分“统计相关性”与“真实因果机制”（例如定位上游微振动与下游公差漂移的物理因果链），避免模型学入历史误操作偏见。 |
| **XAI（可解释 AI）** | 可解释人工智能 | 要求模型输出建议时同步给出支撑特征、历史基准与现场工况依据，使一线工程师能够复核验证而非盲从黑盒。 |
| **Automated Reasoning（自动推理）** | 基于逻辑与物理边界的自动校验 | 在 AI 建议执行前，对照设备能力极限、物理定律与硬合规规则执行确定性验证的门控屏障。 |
| **LLM Router（LLM 路由器）** | 大模型分级调度路由 | 根据问题时效、数据敏感度与所属域，将请求路由至边缘轻量模型、跨域企业模型或 FDL 历史分析引擎（属 Phase 2–3 高阶演进，不前置到首期）。 |
| **Model Drift（模型漂移）与 MLOps** | 模型性能退化与模型全生命周期运维 | 随设备磨损、换型或季节变化，原模型分布与现实产生偏差即为漂移；MLOps 负责持续监控准确率、版本注册与受控重训。 |
| **Edge AI 轻量化（Pruning / Quantization / Knowledge Distillation）** | 剪枝、量化与知识蒸馏 | 将重型模型压缩至工控机或边缘网关可毫秒级运行的三大技术：剪枝（裁冗余参数）、量化（降数值位宽如 FP32→INT8）、蒸馏（大模型带小模型）。 |
| **GNN（图神经网络）** | 图结构神经网络 | 直接在制造实体关联图谱（设备–工序–物料谱系）上学习多跳特征的神经网络，适合跨工序根因分析与影响传播预测。 |

---

## 7. 禁限词对照与验证状态表述红线

### 7.1 核心概念禁限词对照（沿用并固化 `v0.1` 约束）

| 概念 | 唯一正式表达 | 禁用或须纠正的说法 |
| :--- | :--- | :--- |
| CDM | **规范数据模型（CDM）** | “接口大宽表”“数据库物理表合集” |
| UNS | **统一命名空间（UNS）** | “UNS 数据库”“设备 Topic 列表” |
| 对象版本 | **`kind + id + revision`** 与 **`externalVersion`** | 用 `version` 冒充 `revision`、使用 `latest` 别名 |
| 关系边 | **规范关系（Canonical Relation）** | 旧宽泛关系（`includesMember` 等）或旧 `ER-xxx` 新写入 |
| 工位与设备 | **`ManufacturingRole`** 与 **`PhysicalAsset`** | 把物理设备序列号写死进固定工位 Topic 路径 |
| 工艺与指导 | **`OperationDefinition` / `StepDefinition` / 可选 `MI`** | 把 `MI` 当成工步，或把 `StepDefinition` 挂到 `MI` 下 |
| 时序与位置 | **`occurredAt` / `receivedAt` / `recordedAt`** | 只有一个笼统 `timestamp`，或用接收时间冒充发生时间 |
| 事务发布 | **Outbox + Inbox + Checkpoint** | “先写库再顺便发 MQTT”“靠 QoS 就够了” |
| 存储定位 | **权威事实源（SoR）** vs. **投影（Projection）** | 把 Neo4j、OpenMetadata 或 MQTT Broker 当成主写入口 |

### 7.2 验证与阶段状态表述规范

| 状态层级 | 允许使用的精确结论 | 禁止越级宣称的表述 |
| :--- | :--- | :--- |
| 文档设计完成 | `设计草案完成（待审）` | 不得宣称为“方案已定版”或“已获业务批准” |
| Schema / 规则脚本跑通 | `离线结构与反例校验通过（含声明范围）` | 不得宣称为“端到端系统已验证”或“生产可用” |
| 本地 Docker 栈跑通 | `本地测试环境闭环验证通过（模拟数据源）` | 不得宣称为“现场设备接入已通过”或“FAT/SAT 完成” |
| 通用契约模拟测试通过 | `模拟契约已验证（注明场景、协议与用例范围）` | 不得宣称为特定厂商连接器已验证或客户现场已连通 |
| 客户测试环境联调通过 | `指定客户测试环境集成验证通过（附系统、版本和证据）` | 不得扩大为生产环境已验证或现场验收完成 |
| 现场试点接入通过 | `指定工位现场联调与业务验收通过（附证据清单）` | 不得由单一工位直接外推为“全厂生产推广完成” |


---

## 8. 控制面界面中文术语对照（展示层唯一口径）

> **适用范围**：`control_plane/static/` 全部界面文案、提示、状态徽标、表头与按钮，以及面向用户的接口 `message` 文案。
> **基本规则**：界面一律以中文为主；机器枚举值、字段名、Schema、Topic、错误码保持英文原值不翻译，只在展示层映射为中文标签，必要时以小号等宽字体附原值。英文只允许出现在括号内作为首次出现的轻注（如「死区（Deadband）」），按钮、表头、状态不得单独使用英文。
> **实现约束**：前端集中维护一份术语映射表（`control_plane/static/i18n.js` 内 `I18N_ZH`），页面不得散写英文文案；新增术语须先补入本表。

### 8.1 连接状态（由最近入账样本 + 时间断流看门狗推导，不使用「已连通」）

| 英文 / 机器值 | 界面中文 | 含义与边界 |
| :--- | :--- | :--- |
| `Receiving` | **接收中** | 最近一次入账样本仍在断流阈值内 |
| `Stale` | **断流** | 超过断流阈值（Time 看门狗）未收到样本 |
| `No Data` | **无数据** | 尚无任何入账样本 |
| `Connected` / `Not Connected` | 已连通 / 未连通 | **本项目不使用**：模拟数据源不得显示为「已连通」，避免误导为真实设备在线 |
| `synthetic_demo` | **模拟演示数据** | 行内来源标注；原值 `synthetic_demo` 作等宽小字附注 |
| `simulation` | **仿真数据** | 同上 |
| `production` | **生产数据** | 同上 |
| `candidate_not_approved` | **候选·未确权** | 确权状态徽标 |
| `field_verified` | **现场已核验** | 确权状态徽标 |
| `approved` | **已批准** | 确权状态徽标 |

### 8.2 连接页与通用控件

| 英文 | 界面中文 | 英文 | 界面中文 |
| :--- | :--- | :--- | :--- |
| Connections / Connection | 连接 | Protocol | 协议 |
| New Connection | 新建连接 | Details | 基本信息 |
| Overview | 概览 | Inputs | 输入端口 |
| Statistics | 统计 | Usage | 引用关系 |
| Name / Description | 名称 / 描述 | Group As | 所属分组 |
| Tags / Tag Filter | 标签 / 标签筛选 | Search | 搜索 |
| Actions | 批量操作 | Status | 状态 |
| Host / Port / Path | 主机 / 端口 / 路径 | Security | 安全模式 |
| Authentication Type | 认证方式 | Anonymous | 匿名 |
| Connect Timeout / Request Timeout | 连接超时 / 请求超时 | Mode：Subscribe / Poll | 模式：订阅 / 轮询 |
| Subscription Rate | 订阅周期 | Store & Forward | 断网缓存转发 |
| Healthy | 健康 | Pending Writes | 待写入 |
| Active / Standby | 主用 / 备用 | Port | 端口（设备侧）|
| Test Read | 测试读取 | Index Cache / Reset Index | 窗缓存 / 清零缓存 |
| Draft / Diff / Publish / Discard / Rollback | 草稿 / 差异 / 发布 / 丢弃 / 回滚 | ADDED / MODIFIED / REMOVED | 新增 / 修改 / 移除 |
| Condition / Aggregate / Deadband / Alarm (Time) | 边缘预处理规则 / 聚合 / 死区 / 断流告警 | Execution Time | 执行耗时 |
| Next / Previous / Create / Save / Reset / Cancel | 下一步 / 上一步 / 创建 / 保存 / 重置 / 取消 | Required | 必填 |
