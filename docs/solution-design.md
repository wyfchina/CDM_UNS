# CDM 与 UNS 总体方案设计（v0.1 草案）

> **文档状态**：`v0.1 草案（待确认首期范围）`  
> **参考来源**：`C:\Users\吴一帆\Documents\工厂数字化` 历史沉淀（2026-06 开源 Demo、2026-07 卫星 AIT Ontology、2026-09~10 Essential CDM 与 UNS v0.3）、`docs/Manufacturing AI/`（UMDA 参考书）以及 HighByte Intelligence Hub v4.5.8 静态解析提炼的工程控制面模式；项目组织与文档规范参照 `SC Plan`。  
> **配套子规格**：边缘采集接入、配置控制面与试点工作台的详细组件取舍见 [边缘接入与轻量配置控制面建设规格建议](highbyte-reconstruction-plan.md)。  
> **验证边界**：本文档为建库初始设计基线，尚未在当前工作区落地运行代码、未连接真实 MQTT Broker、未接入真实 MES/PLM/OPC UA 或业务确权。

---

## 1. 建设目标与设计原则

### 1.1 核心目标
围绕复杂离散制造（以卫星 AIT 及高精密离散装配/加工为例），建立一套**语义统一、边界清晰、可离线验证且可本地闭环运行**的规范数据模型（CDM）与统一命名空间（UNS）基线，解决以下两类实际问题：
1. **避免 UNS 沦为“设备 Topic 清单”**：设备原始信号进入消息总线后，必须能依托统一的对象身份、工艺/工单上下文与质量规则，转化为可追溯、可订阅、可落库的业务与质量事实。
2. **避免数据模型变成“多套口径并行”**：把历史仓库中分散的「制造执行追溯本体（Ontology）」与「工程资产/工艺定义规范（Essential CDM）」收敛为一套主干，区分已确认的治理原则与待业务确权的开放项。

### 1.2 六项继承与确立的设计原则
1. **单一可执行规则源**：Topic 字符、环境隔离、事件信封、身份格式与发布门槛只在一处共享核心模块定义，注册表、发布器、消费者与校验脚本共用同一套规则实现，禁止在多处复制黑名单或手写字段子集校验。
2. **Topic 是路由，不是权威源**：UNS（EMQX/MQTT）负责实时事件分发与路由解耦，不作为主数据、基线批准或长期历史存储的权威来源；业务事实以权威系统及关系库事务（Outbox）为准，时序指标以时序库为准。
3. **角色路径与物理资产解耦**：运行数据 Topic 路径使用已确认的制造范围或 `ManufacturingRole` 角色代码，具体 `PhysicalAsset` 身份与序列号放在载荷和有效期内映射中，确保现场换机、维修或校准时 Topic 路径保持稳定且历史可追溯。
4. **身份与外部版本严格分离**：内部规范引用统一采用 `kind + id + revision`；供应商版本、固件版本、模型版本或文件哈希保留为 `externalVersion` 与摘要字段，禁止静默以 `version` 冒充 `revision` 或使用 `latest` 别名。
5. **来源隔离与白名单批准**：所有样例、模拟和演示数据必须显式标注 `dataOrigin`（如 `synthetic_demo`、`simulation`）与 `authorityStatus`（`candidate_not_approved`）；系统在入口处阻断非权威或未批准数据冒充生产/基线批准事实。
6. **区分设计、离线校验与运行时证明**：文档编写、Schema 正反例检查、本地容器闭环联调和现场系统验收各自独立记录，禁止用离线静态通过替代真实 Broker、权限与现场联调证明。

### 1.3 UMDA 全景分工与数字线程/数字孪生边界（吸收自 `docs/Manufacturing AI/`）
在系统全景视角上，本项目参照 UMDA（统一制造数据架构）界定五大能力层，并按分期渐进落地：
- **CDM + UNS + 最小 UDL（Phase 1 首期落地）**：UNS 承担实时发布-订阅分发；最小 UDL 由「统一关系型账本 + Apache IoTDB + 共享参考数据映射」构成，采用“数据联邦（跨系统虚拟关联、不盲目全量搬运）+ 选择性物理摄取”的混合模式。
- **EIH 边缘确定性管道与轻量配置控制面（Phase 1 落内核、Phase 2 落界面与试点工作台）**：作为 CDM 规范与 UNS 契约面向实施、运维与车间的直接外在操作载体，负责“触发读取与上下文拼装（`MergeRead`） → 去重/窗口缓存 → 单一核心校验 → Outbox/EMQX/IoTDB”确定性执行，并提供资产端口映射、只读 UNS 观测、运维看板与试点防错/单件质量包工作台（详见 [highbyte-reconstruction-plan.md](highbyte-reconstruction-plan.md)）。
- **FDL（反馈数据层）与企业本体只读投影（Phase 2–3 演进预留）**：FDL 作为只追加反馈层，独立记录建议、输入上下文、人工审批/驳回及现场实效，**严禁覆写或篡改原始生产实测事实**；向 Neo4j / OpenMetadata / 企业本体管理平台输出单向只读投影（规范对象、规范关系边、时序索引指针与配置血缘），严禁反向直写生产账本。
- **数字线程 vs. 数字孪生关注点分离**：数字线程（`AsBuiltRelation` 等历史谱系）记录“从何处来”，不介入实时设备控制；数字孪生映射当前运行状态与仿真推演，不直接篡改历史权威账本。二者共用底层 CDM/UDL 对齐事实。

---

## 2. 四层系统架构与依赖方向

沿用参考库 `four-layer-restructuring-spec-v0.1.md` 确立的四层职责边界，新建仓库按从内到外的单向依赖组织：

| 层级 | 核心职责 | 严禁混入的内容 |
| :--- | :--- | :--- |
| **1. 核心层（Core）** | 通用身份规则（`kind + id + revision`）、来源与权威状态校验、通用事件信封校验、UNS Topic 语法与注册表规则、Outbox 原子事务边界、统一校验报告外壳 | 特定客户设备名、固定示例数量、客户人名授权清单、具体专题业务规则 |
| **2. 专题包层（Profiles / Domain Packs）** | 制造业务对象、规范关系家族、业务事件载荷 Schema、运行帧 Schema（8 类 `dataClass`）、跨记录一致性规则与标准映射 | 特定产线连接参数、账号凭据、具体传输协议实现 |
| **3. 现场配置层（Site Configurations）** | 单一当前配置注册表（制造范围层级、角色清单、点位目录、Topic 注册与绑定、授权矩阵、外部系统字段映射、环境标识） | 绕过批准、版本检查或来源隔离的开关、可执行脚本路径 |
| **4. 适配器层（Adapters）** | 设备/OPC UA 网关、MQTT Broker 客户端、MES/PLM 接口、关系库/IoTDB 持久化 Worker、供应商文件接收与数字孪生工具桥接 | 自行授予业务批准、自行发明未登记身份或绕过核心校验直写事实表 |

依赖铁律：**适配器 → 现场配置 → 专题包 → 核心层**。核心层绝不反向依赖具体专题、现场配置或仿真工具夹具。

### 2.1 边缘接入与轻量配置控制面在四层中的落位
为让 CDM 语义资产与 UNS 契约真正可实施、可巡检、可交付，项目整体纳入 **边缘接入与轻量配置控制面**（详细组件裁剪与对标改造见 [highbyte-reconstruction-plan.md](highbyte-reconstruction-plan.md)），其职责严格受限于上述四层依赖，不另立旁路：
- **只读引用第 1–2 层（Core / Profiles）**：控制面只读加载受控冻结的 4 域 16 对象模型、规范关系白名单与统一校验规则，**不在运行端开放自由建改业务模型或任意 JS 脚本**；
- **可视化管理第 3 层（Site Configurations）**：通过表单、2D 资产端口连线或受控 CSV 批量导表维护 `config.json`（物理资产端口 ↔ 制造角色/标准点位绑定、固定管道触发与窗口参数、静态码表），并以内存 DAG 提供删除前引用影响提示；生产态变更须过离线契约校验与版本冻结发布门；
- **调度与观测第 4 层（Adapters & 运行态）**：围绕 5 类标准入口（OPC UA、MQTT/Sparkplug、REST、SQL/IoTDB、受控 Excel/CSV）运行配置驱动的确定性固定管道，经 EMQX WebSocket 提供只读 UNS 拓扑观测，并将写入/错误趋势、Outbox 积压、防篡改审计（前后快照 + SHA-256 摘要）与试点防错/单件质量包工作台统一呈现。

---

## 3. 对历史参考库的继承、统一与剥离对照

针对 `C:\Users\吴一帆\Documents\工厂数字化` 中的三条历史脉络，本仓库采取「**以 9–10 月架构与 Topic v0.3 为底座，吸纳 7 月制造执行与质量对象语义，借鉴 6 月 Demo 容器闭环，剥离过程快照与外围脚本**」的策略：

| 历史脉络 | 继承与复用（保留到本项目） | 统一与调整（消除口径冲突） | 剥离与暂不引入（保持新库干净） |
| :--- | :--- | :--- | :--- |
| **2026-06 开源 UNS Demo** | EMQX + IoTDB 本地 Docker Compose 最小验证思路；“MES 工单 + PLM 标准 + 设备原始点位 → 富化 UNS 事件 → 写 IoTDB”核心业务链路。 | Topic 命名从旧无前缀 `FactoryDemo/PlantA/...` 升级为带环境前缀与小写规范的 `{env}/uns/...`（详见 [uns-topic-spec.md](uns-topic-spec.md)）。 | 剥离写死在 Node-RED 流里的单工位规则，改为可由核心 Schema 校验与配置驱动的统一链路。 |
| **2026-07 卫星 AIT Ontology** | 制造执行与质量追溯核心对象（`ProductSN`、`OperationInstance`、`WorkPointInstance`、`ProcessParameterRecord`、`InspectionRecord`、`Nonconformance`、`QualityGateRelease`、`AsBuiltRelation`）；10 类业务事件语义与幂等键设计；业务轻量评审表方法；`StepDefinition` 与可选 `ManufacturingInstruction` 边界。 | 将对象身份字段统一收敛到 `kind + id + revision`（原部分对象仅写 `version`）；将业务事件 Topic 对齐到 Topic v0.3 环境隔离命名空间；把 `MBOMNodeAllocation` 等 5 个 P0 blocker 登记为待业务确权决策项，不作为既成事实。 | 剥离 30+ 份过程版文档、177 个历史批处理脚本中的重复台账快照与未推送迁移说明，只保留最终收敛口径与待决清单。 |
| **2026-09~10 Essential CDM 与 UNS v0.3** | 四层架构与 `core/` 通用规则思路；49 个规范关系族注册表与“一事一主关系”写入门槛；`uns-topic-structure-design-v0.3.md` 三类命名空间与 8 类运行 `dataClass`；`site_configuration.py` 单一配置入口；`uns_outbox_schema.sql` Outbox/Inbox/Checkpoint 结构。 | 与 AIT Ontology 合并工作定义/工序实例表述（统一采用 `WorkMaster / WorkDirective / WorkDirectiveAdoption` 对接 `OperationPlan / OperationExecution`）；合并两份旧注册表口径。 | 剥离 v0.1–v0.39 过程版路线 Spec、v0.1–v2.9 过程版目录、合成演示临时工作簿与未接通的本地开发库快照。 |
| **外围独立资产** | 无（仅保留 `docs/standards/` 作为后续参考索引）。 | — | 剥离根目录 CNC 加工工时分析脚本、`external data/` 原始大表、工程变更 HTML 教学案例与未定型技能草稿。 |
| **`docs/Manufacturing AI/`（UMDA 参考书）** | 领域自治 + 共享参考数据 + 本地扩展；CDM 时间态分组；源头数据契约（Data Contract）；ISA-88/95 6W 分工；强监管冷归档与血缘不断链；FDL 只追加闭环与用例/KPI 牵引原则。 | 将书中 UNS 与 UDL 职责分工、标准 6W 边界、数据管护人与分层留存策略融入本仓库 `v0.1` 规范与阶段门。 | 不照搬书中无环境前缀且绑死设备名的简化 Topic 示例（如 `Site1.Area...TempSensor2`）；不把 LLM 路由器、多智能体自主调参前置到 Phase 1。 |

---

## 4. 首期建设范围建议（Phase 1）

> 详细分期与阶段门见 [分期建设路线](phase-roadmap.md)。

为避免在业务尚未完全确权前一次性铺开 35+ 对象和全部外部系统导致返工，建议首期采取**「小步闭环、先跑通一条端到端实跑样板，再横向扩域」**策略：

### 4.1 首期建议必做（3 项）
1. **建立“最小可用统一 CDM 子集”（4 域约 16 个核心对象 + 核心规范关系）**
   - 聚焦「制造范围与采集资产 → 工艺与工单采用 → 现场执行与参数记录 → 质量检验与实装追溯」主线（对象清单见 [data-dictionary.md](data-dictionary.md) §2），统一 `kind + id + revision` 身份与三类时间字段。
2. **统一 UNS Topic v0.3 契约与单一配置注册表**
   - 落地工程事件、业务事件、运行数据三类命名空间，首期收敛运行 `metadata` + `metric`/`state`、5 个核心业务事件（`WorkOrderReleased`、`ProcessParameterRecorded`、`InspectionCompleted`、`NonconformanceCreated`、`QualityGateReleased`）及 1 个工程治理阻断演示事件，并接入单一 `config.json` 现场配置机制。
3. **打通本地可运行的“契约校验 + 确定性固定管道 + Outbox + EMQX + 时序落库”闭环**
   - 在本机搭建 EMQX Broker + 统一关系库（Outbox/Inbox/Checkpoint + 高敏审计表）+ 共享 Schema 校验器 + 配置驱动的 4 段固定管道（`MergeRead` → 去重/缓冲 → 核心校验 → 落地）+ 受控 Excel/CSV 及模拟器适配器 + Apache IoTDB 持久化 Worker，并把此前仅停留在文档中的 **T01–T10 可靠性反例矩阵**（重复 `eventId` 幂等、乱序/旧修订拒收、断线按 Checkpoint 回放、非法 Topic/Schema 拦截、Demo 数据越权发布阻断）全部实跑通过。

### 4.2 首期明确不做（3 项）
1. **暂不做重前端控制面与可视化拖拽编排画布，不接真实生产专线**：Phase 1 先脱离 Web Portal 跑稳配置内核、确定性管道与 T01–T10 闭环；不建自由命名空间树、不提供在线 JS 脚本编辑器、暂不接真实生产 ERP/PLM/MES/OPC UA 专线与生产 TLS/ACL 集群。
2. **暂不展开二期复杂专题与重型治理平台实装**：包括 OpenMetadata / Neo4j 生产环境部署、EC-030/EC-031 受控程序包/参数集、HU/BIN 精细物流、EPCIS 2.0 扩展投影、Visual Components / Simio 联仿与 SC Plan 排程引擎集成（均在 CDM 与路线图中预留扩展接口）。
3. **暂不替业务方私下拍板未关闭的 P0 blocker**：需要业务 Owner 确认的规则先保留为“待裁决配置项”，在工具与门禁上保持 `candidate_not_approved` 显式标记。

### 4.3 启动 Phase 1 开发前需确认的 4 项最小业务决策
1. **工单版本冻结方式**：工单下达时采用「引用受控定义版本（轻量引用）」「生成工单独立快照副本」还是「两者混合」？
2. **核心主数据属性级权威源**：物料、工艺路线、检验规范在 PLM / ERP / MES / QMS 之间由谁创建、谁维护、谁发布事件？
3. **首期制造追溯最小颗粒度**：首期追溯闭环落实到「工单 + 产品 SN + 工序」，还是直接细化到「工步 + 作业点（WorkPoint）+ 实装子件批次」？
4. **首期试点工位与采集口径**：选定 1 个代表性工位（例如复现拧紧工位或单机测试工位）作为首期贯通样板，确认该工位设备换型/换机时角色编码与物理资产映射的维护方式。

### 4.4 外在控制面与边缘能力的分阶段建设与验证安排
边缘接入、轻量配置控制面与试点业务工作台不单独另起并行路线，而是按“先跑稳内核、再建可用界面、最后生产规模化”的顺序，嵌入本仓库 `Phase 1 → Phase 3` 整体节奏同步建设与验证（对应 [highbyte-reconstruction-plan.md §4](highbyte-reconstruction-plan.md) 与 [phase-roadmap.md](phase-roadmap.md)）：

| 阶段 | 边缘接入与控制面侧建设重点 | 对应验证目标与交付证明 |
| :--- | :--- | :--- |
| **Phase 1：先落无 UI 运行内核** | 单一配置注册表（`config.json`）+ 只读 CDM 模型校验 + **4 段确定性固定管道**（`MergeRead` → 去重/缓冲 → 单一核心校验 → Outbox/EMQX/IoTDB）+ 统一关系库（Outbox/Inbox/Checkpoint + 高敏操作前后快照与 SHA-256 审计）+ 受控 Excel/CSV、MQTT、REST、模拟器与 IoTDB 适配器 | 多套隔离环境配置（`demo`/`test`）离线全量契约检查全过；本地 Docker 容器栈实跑通过 **T01–T10 全部反例矩阵**，形成 `docs/audits/phase1_check.md`（不在此阶段做 Web UI） |
| **Phase 2：建轻量控制面与试点工作台** | ① **轻量配置与运维 Web 界面**（资产对象表与 2D 端口连线 / CSV 批量导表、内存 DAG 删除前引用提示、直连 EMQX 的只读 UNS 拓扑观测、写入/错误/Outbox 积压看板、防篡改审计查询）<br>② **试点垂直业务工作台（`P4`）**（当站工单/工艺防错拦截队列、异常闭环、一键导出单件实装质量包）<br>③ 边缘窗口聚合、静态码表（`Lookup Maps`）与采集连接级 `Store and Forward` 断网缓冲 | 在锁定试点工位（受控 Excel 或直连 MES 起步）跑通“草稿校验冻结 → 端口接入 → 拼装与超差拦截 → 异常处置留痕 → 导出单件质量包”全流程；Phase 1 回归零退化；完成业务 Owner 基线签署 |
| **Phase 3：生产多节点治理与本体协同** | 生产级 OPC UA / MES / PLM / SQL Server 适配器；EMQX TLS、证书认证与细粒度 ACL/RBAC；多边缘节点 **GitOps 批量配置下发**与中心状态看板；基于 UDL 的只读 REST/`MCP` 查询接口，以及面向 Neo4j / OpenMetadata / **企业本体管理平台**的单向只读投影（规范对象、规范关系边、时序曲线指针与配置血缘） | 真实试点工位生产/准生产数据回放核对、断网恢复与主备切换演练、权限越权与只读边界验证（含 `T07` 生产 ACL 与物理联锁护栏核查），形成独立 FAT/SAT 验收报告 |

---

## 5. 首期最小可运行技术栈蓝图（Phase 1 目标形态）

```text
[受控业务输入：MES / 受控 Excel 适配器]     [设备/边缘采集：OPC UA / MQTT-Sparkplug / 模拟器]
                │                                              │
                └──────────────► [配置驱动确定性固定管道] ◄─────┘
                                 (MergeRead → 去重/窗缓存 → core/ 单一契约校验)
                                                │ 同事务写入事实 + event_outbox + 防篡改审计
                                                ▼
                      [统一关系型账本库 (SQLite 开发 / PG·SQL Server 生产)]
                                                │ Outbox Relay（来源/权威门禁校验）
                                                ▼
                         [EMQX MQTT 5.0 Broker (按 {env} 隔离 + WS/ACL)]
                           │                    │                    │
                           ▼                    ▼                    ▼
        [持久化 Worker (Inbox/Checkpoint)]  [追溯投影 Worker]   [Phase 2 轻量控制面 & 试点工作台]
                           │                    │               (资产点位映射 / 只读 UNS 观测 /
                           ▼                    ▼                运维看板 / 当站防错与单件质量包)
              [Apache IoTDB (时序曲线)]   [关系追溯视图 / 审计]
```

> **Phase 2–3 演进预留位**：Phase 1 先跑通不含 Web UI 的核心闭环与 T01–T10 验证；Phase 2 叠加轻量配置运维控制面、试点业务工作台、连接级 `Store and Forward`、与 `SC Plan` 的工单/完工联动及只追加 FDL 原型；Phase 3 将关系库切至受控生产库、接入真实 OPC UA/MES/PLM 适配器与多节点 GitOps 统管，并通过单向只读投影把规范对象、规范关系边、时序索引指针与配置血缘同步至 Neo4j、OpenMetadata 或企业本体管理平台。
