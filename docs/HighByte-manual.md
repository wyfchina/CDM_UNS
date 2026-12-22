# HighByte Intelligence Hub 使用手册

本手册面向 HighByte Intelligence Hub（v4.5.8）Web Portal 的实际使用团队。全篇按**“先理解核心概念与对象构成，再按岗位角色对照使用”**的顺序编写：第 1 章说明平台内各功能模块“是什么、由哪些部分构成、彼此如何衔接”；第 2–5 章说明系统入口与不同角色的日常操作方式。

---

## 1. 核心概念与对象构成

### 1.1 整体概念地图

在 HighByte Intelligence Hub 中，工业现场与 IT 系统之间的数据并非“原样转发”，而是经过**采集接入 → 标准化建模 → 组织/编排 → 对外分发**四段流水线处理。

```mermaid
flowchart LR
    Src["现场与业务系统 (PLC / OPC UA / 数据库 / API / MQTT)"] --> ConnIn["Connections & Inputs (接入通道与采集点位)"]
    ConnIn --> ModelInst["Models & Instances (标准信息模型与设备实例)"]
    Aux["Conditions / Lookup Maps / Functions (条件规则 / 码表 / 函数)"] --> ModelInst
    Aux --> Pipe["Pipelines (触发器 + 处理阶段流水线)"]
    ModelInst --> NS["Namespaces (内置对象树 + 自定义目录树 & Smart Query)"]
    ModelInst --> Pipe
    NS --> Pipe
    Pipe --> Out["Outputs (写回目标点位 / 主题 / 表)"]
    NS --> Srv["Servers (REST / MQTT / MCP / i3X 对外服务)"]
    Pipe --> Srv
```

### 1.2 连接与读写点位（Connections / Inputs / Outputs）

- **是什么**：连接与读写点位是平台与外部系统交换数据的物理/协议边界，负责“连得上、读得出、写得稳”。
- **内部构成**：
  - **Connection（连接）**：定义一个外部系统通道，包含协议类型（如 OPC UA、MQTT、Sparkplug、REST Client、Webhook Server、i3X、关系型/时序数据库等）、目标 URI、认证与 TLS 证书、连接/请求超时，以及面向稳定性的运行策略——**订阅频率（`Subscription Rate`）**、**写入限流（`Write Throttle`）**、**断网缓存与补发（`Store and Forward`）**和是否开放给 MCP 工具（`mcpEnabled`）。
  - **Input（输入点位）**：挂接在某条连接下的具体读取地址、SQL 查询或订阅主题配置，支持静态配置、动态参数化读取，以及连接内在线浏览（Browse）与 CSV 批量导入。
  - **Output（输出点位）**：挂接在某条连接下的写入目标配置（如数据库表插入、MQTT 发布主题模板、OPC UA 写入节点或 Webhook 端点），可结合连接的写队列机制实现批量节流与断网续传。

### 1.3 信息模型与实例（Models / Instances）

- **Model（信息模型）是什么**：定义设备、工单、质检或产线资产在全厂范围内的**标准数据结构蓝图**，决定“一个对象应该有哪些字段、什么类型、什么约束”，本身不直接绑定具体设备地址。
  - **Models 的构成**：
    - **模型名称、标签与版本号（`modelVersion`）**，以及可选的**模型继承（`Extends`）**关系，用于复用公共字段；
    - **属性列表（`Attributes`）**：每个属性可定义为三类形态之一——**基础数据类型**（整数 `Int8/16/32/64`、无符号整数 `UInt8/16/32/64`、单双精度浮点 `Real32/64`、布尔 `Boolean`、字符串 `String`、日期时间 `DateTime`、枚举 `Enum`、文件 `File`、任意型 `Any`）、**引用其他模型的嵌套属性（`ModeledAttribute`）**、**嵌套对象结构（`ObjectModelAttribute`）**；
    - **字段约束**：包括是否必填（`required`）、是否允许为空（`nullable`）及是否为数组（`array`）。
- **Instance（实例）是什么**：把抽象 `Model` 落地到具体物理设备或业务实体的**实时数据视图**（例如把通用 `Pump` 模型实例化成 `Pump_Line1_01` 并真正读出数值）。
  - **Instances 的构成**：
    - **关联模型与根值形态（`rootValueAs`）**：指定实例遵循哪个 `Model`，以及输出为对象等结构；
    - **初始化表达式（`initExpression`）与属性赋值表达式**：为模型的每个属性绑定取值来源，共有三类表达式——**引用表达式（`ReferenceExpression`）**直接指向连接 `Input` 或其他实例、**JavaScript 表达式（`JavaScriptExpression`）**进行计算加工、**管道阶段表达式（`PipelineStageExpression`）**接收管道上下文传参；
    - **模板与参数化机制（`Template` / `Parameters`）**：支持关闭（单台手工绑定）、**静态模板**或**动态参数模板**，配合参数定义批量生成同一型号设备的大量实例。

### 1.4 条件规则、码表与自定义函数（Conditions / Lookup Maps / Functions）

- **Conditions（条件规则）**：
  - **是什么**：持续监听点位或实例数据变化、按时间窗口做统计或阈值判断的规则对象，常用于设备状态判定、告警触发与聚合预处理。
  - **构成**：规则类型（包含聚合统计 `condition.aggregate`、告警判定 `condition.alarm`、死区过滤 `condition.deadband`、自定义逻辑 `condition.custom` 以及连接/约束/映射等专用条件类型） + 输入数据引用（`inReferences`，可引用实例或点位） + 扫描周期（`scanInterval`）、存储保留周期（`storageInterval`）和滑动/固定时间窗口（`window`）。
- **Lookup Maps（查找码表）**：
  - **是什么**：集中存放“代码值 ↔ 业务含义”或主数据关联关系的键值对照表（例如把 PLC 状态码 `0/1/2` 映射为 `停机/运行/故障`），避免业务口径散落在多段脚本中。
  - **构成**：**主键列（`Primary Key`）** + **数据源（`Source`）**，数据源支持**静态码表（`Static`）**手工维护条目和**动态码表（`Dynamic`）**绑定外部系统实时查询结果。
- **Functions（自定义函数）**：
  - **是什么**：全项目共享的自定义 JavaScript 函数库，封装重复使用的计算、日期解析或格式转换逻辑。
  - **构成**：函数名称、参数列表与 JavaScript 脚本体，可在 `Instances` 属性表达式与 `Pipelines` 转换阶段中直接调用。

### 1.5 统一命名空间（Namespaces）

- **是什么**：在 HighByte Intelligence Hub 中，`Namespaces` 并不是强制预设为“企业 / 工厂 / 车间 / 产线 / 设备”的固定模板，而是 Hub 内**统一的数据寻址目录树与智能查询层**——它一方面自动把节点自身的所有运行对象映射成只读系统树，另一方面允许用户按任意业务或工厂层级自由创建自定义目录树，并通过 `Smart Query` 按路径做结构化查询。
- **内部构成（对照 Portal 界面三栏与两类树来源）**：
  1. **系统内置命名空间（左侧树中斜体显示的 `HighByte` 树，只读自动维护）**：系统自动将当前 Hub 内的对象按**功能类别**组织为固定路径目录，包含 `Condition`、`Connection`（含下挂 `Input`）、`Instance`、`Pipeline`、`System`（含 `Environment`、`Internal`、`Statistics/Connection`、`Statistics/Pipeline`、`Variables`）及 `LookupMap`，用于统一检索和引用系统内置与运行时对象。
  2. **用户自定义命名空间（正常字体显示、可增删改，如自定义根节点 `OK1`）**：点击树右上角 `+` 创建，**不限制层级命名规范**——既可按项目/功能域组织，也可由建模团队按需手工搭建为 ISA-95（`企业/工厂/车间/产线/设备`）树；树节点（`NamespaceNode`）通过父节点关联（`parentNamespaceId`）嵌套，每个节点可附加元数据（`Metadata`），并支持两种挂载来源：
     - **本地节点（`LocalNamespaceNode`）**：绑定本机上的数据引用（`Reference`，如某个 `Instance`、`Input` 或 `Condition` 结果）；
     - **远程节点（`RemoteNamespaceNode`）**：在中心 Hub 架构下映射远端边缘 Hub（`clientId` + `remoteId`）上已定义的命名空间子树，实现跨节点目录联邦。
  3. **界面三栏与 `Smart Query` 查询机制**：
     - 左栏 **Namespaces 树**：提供刷新、全部折叠/展开、`+` 新增根节点/子节点及删除操作（仅自定义节点可删除）；
     - 中栏 **Details**：查看或编辑当前选中节点的 `Name`、`Reference`（支持过滤与引用复制）及节点元数据；
     - 右栏 **Smart Query Test**：对选定路径即时调试智能查询，由 `From`（起始路径，如 `HighByte.Condition.Condition...`）、`Where`（过滤/标签子句）、`Select`（返回字段：`value`、`path`、`name`、`model`、`timestamp`、`metadata`）、`Path Delimiter`（路径分隔符，默认 `.`）和 `As`（输出形态：`Hierarchy` 层级结构或 `List` 扁平列表）构成；同一查询配置可直接作为 `Pipelines` 中 `SmartQuery` 阶段的参数。

### 1.6 数据流管道（Pipelines）

- **是什么**：Pipelines 是平台内置的可视化数据编排与执行引擎（前端基于画布连线编排），负责把原始数据从采集/接收入口串联经过清洗、建模、校验、缓冲、分支判断，最终写入目标系统或返回给调用方。
- **内部构成**：一条完整的 Pipeline 由**触发器 + 处理阶段 + 错误处理器 + 运行控制参数**四部分构成：
  1. **触发器（Triggers）**：决定管道何时启动，包括定时轮询（`PolledTrigger`）、按间隔或 Cron 表达式调度（`ScheduledTrigger` / `CronTrigger`）、监听输入事件（`EventTrigger`）、命名空间变更触发（`NamespaceTrigger`）、HTTP API 请求触发（`ApiTrigger`）以及被其他管道或 i3X 服务显式调用（`CallableTrigger` / `FlowTrigger` / `ExternalTrigger`）。
  2. **处理阶段（Stages）**：画布中的核心执行积木，按功能分为五组：
     - **数据读取**：读取点位或模型实例（`Read`）、读取多源（`ReadSources`）、合并读取（`MergeRead`）、读取新增输入（`ReadNewInput`）、命名空间智能查询（`SmartQuery`）；
     - **模型映射与校验**：套用信息模型（`Model`）、按模型规则校验载荷结构与附加属性限制（`ModelValidation`）；
     - **转换、解析与格式编解码**：脚本转换（`JavaScriptTransform`）、规则抽取转换（`JSONataTransform`）、属性过滤（`AttributeFilter`）、嵌套扁平化（`Flatten`）、数组拆分（`Breakup`）、解析与序列化（JSON / CSV / XML / Parquet Parser & Format）、压缩解压（`GZip` / `GUnzip` / `Zip`）；
     - **流程控制、状态与缓冲**：分支路由（`Switch`）、循环迭代（`ForEachLoop` / `WhileLoop`）、仅变化时下发（`OnChange`）、定时/定量聚合缓冲（`TimedBuffer` / `SizedBuffer`）、延时（`Delay`）、调用子管道（`SubPipeline`）以及向调用方返回结果（`Return`）；
     - **目标写入与运维动作**：写入固定 `Output`（`Write`）、按消息内容动态决定目标（`DynamicWrite`）、写日志（`Log`）和显式抛出错误（`Error`）。
  3. **错误处理（Error Handler）**：支持默认异常捕获策略（`DefaultHandler`）或将异常消息转交给独立错误响应分支（`ExternalHandler`），避免单批脏数据拖垮整条数据流。
  4. **队列与追踪控制**：每条管道可设置内部待处理队列上限（`queueSize`）以及是否开启执行活动追踪（`trackActivity`）以便上线后排查每步输入输出。

### 1.7 对外数据与 AI 服务（Servers）

- **是什么**：除了通过 `Connections` + `Outputs` 主动向外部推送数据外，Hub 本身也可作为服务端被动响应外部系统、工业客户端或 AI Agent 的查询与写入请求。
- **内部构成**：
  - **REST Data Server**：对外开放标准 HTTP REST 数据访问接口；
  - **内置 MQTT Broker（`hbMqttBroker`）**：在 Hub 内部提供轻量级 MQTT 代理，免去单机验证阶段额外搭建独立 Broker；
  - **MCP Server（`Servers > MCP`）**：按 Model Context Protocol 组织已建模对象与可控工具目录（对应连接上可开关 `mcpEnabled`），让外部 AI Agent 按语义规范安全读取工业上下文；
  - **i3X Server（`Servers > i3X`）**：在项目级配置中通过绑定两条管道——**历史读取管道（`historyReadPipeline`）**与**写入管道（`writePipeline`）**，以标准化工业接口提供上下文读写能力。

### 1.8 项目、多节点与治理对象（Project / Hubs / Users & Roles / Tags / Settings）

- **Project**：打包全量配置（连接、模型、实例、条件、函数、标签、管道、命名空间、查找码表及 i3X 服务配置）的版本化单元，支持全量/局部 JSON 导入导出以及 Git 仓库版本协同。
- **Hubs（中心多节点管理）**：将多台工厂/边缘节点按网络分组（`Network Groups`）接入中心节点（`Network Hubs`）；中心节点可下发项目更新、环境变量，并通过远程代理机制直接打开边缘 Hub 的配置界面。
- **Users & Roles**：基于角色的访问控制（RBAC）体系，内置 `admin`（全资源全操作）与 `default`（全局只读 + 连接/实例/管道全操作）角色，同时支持 API Key 给自动化脚本鉴权。
- **Tags**：跨对象分类标签，可贴在连接、模型、实例、管道和码表上，方便按产线、工厂或项目分组管理。
- **Settings**：承载环境变量、密钥库（Secrets）、TLS 证书、系统日志与审计（`Auditing`）、冗余主备（`Redundancy`）、Git 定时备份及许可证状态。

### 1.9 核心对象构成与关系速查表

> 导读：下表梳理了平台内 8 类核心配置对象各自解决什么问题、由什么要素构成，以及它们在完整数据链路中的上下游连接关系。

| 核心概念 | 一句话定位（是什么） | 核心构成要素 | 常见上下游联系 |
| :--- | :--- | :--- | :--- |
| **Connections / Inputs / Outputs** | 对接外部系统协议的收发通道与点位 | 连接 URI、认证/证书、订阅/限流/断网缓存策略、下挂 `Input`/`Output` | 上承外部 PLC/库/API，下供 `Instances` 与 `Pipelines` 读写 |
| **Models** | 全厂统一的数据结构蓝图 | 基础类型/嵌套模型/嵌套对象属性、必填/可空/数组约束、继承 `Extends` | 被 `Instances`、`Pipelines`（校验与映射阶段）引用 |
| **Instances** | 模型落地到具体设备的实时数据实体 | 绑定 `Model`、三类属性赋值表达式、可选模板与参数 | 读取 `Inputs`/`Functions`/`Lookup Maps`，挂载进 `Namespaces` 或被 `Pipelines` 读取 |
| **Conditions / Lookup Maps / Functions** | 加工、判定与复用的辅助计算积木 | 窗口与聚合/告警规则、静态/动态码表、JavaScript 函数体 | 嵌入 `Instances` 与 `Pipelines` 内部逻辑 |
| **Namespaces** | Hub 统一数据目录树与智能查询层 | 系统内置只读 `HighByte` 对象树 + 用户自定义树（`Local`/`Remote` 节点、`Reference`、`Metadata`）+ `Smart Query` | 汇总 `Instances`/点位/系统状态，供 `Pipelines`（触发/查询）及 `Servers` 暴露 |
| **Pipelines** | 串联采、洗、算、存、发的可视化工作流 | 触发器、五类处理阶段（读/校验/转换/控流缓冲/写）、错误处理器、队列与追踪 | 从 `Inputs`/`Instances`/`Namespaces` 取数，输出至 `Outputs` 或 `Servers` |
| **Servers（REST / MQTT / MCP / i3X）** | 对外提供查询、订阅与 AI 上下文的服务端 | REST 接口、内置 Broker、MCP 工具树、i3X 历史读/写绑定管道 | 向外部 IT 应用与 AI Agent 开放经过建模的数据 |
| **Project / Hubs / Users & Roles** | 跨环境交付、多厂区统管与安全权限体系 | 项目配置包、Git 同步、边缘分组与代理、RBAC 角色声明与 API Key | 治理上述全部对象的发布、审计与访问边界 |

---

## 2. 系统入口与界面概览

- **访问地址**：在浏览器打开 `http://<主机地址>:45245/ui/index.html`（本机默认 `http://localhost:45245/ui/index.html#/dashboard`）。
- **登录方式**：首次打开会自动跳转至登录页（`#/login`），默认管理员账号为 `administrator`（密码为部署初始化时设置的密码；如已对接外部身份认证，可在登录页选择对应登录方式）。
- **试用与许可证说明**：未导入正式许可证时系统以未授权试用模式运行，顶部或 `Settings > License` 会提示剩余试用时长；到期后可在许可证页面导入正式文件或重置试用计时器继续测试。

### 侧边栏导航速查

> 导读：下表将左侧导航栏 5 个分区与第 1 章概念一一对应，方便按功能直接定位操作页面。

| 导航分区 | 包含菜单 | 对应概念与主要用途 |
| :--- | :--- | :--- |
| **首页** | `Dashboard` | 运行健康度、连接与管道异常统计、小时级写入/错误趋势与核心服务状态 |
| **Configure（配置与建模）** | `Connections`、`Conditions`、`Models`、`Instances`、`Namespaces`、`Pipelines`、`Lookup Maps` | 管理通道点位、条件规则、信息模型、设备实例、UNS 命名空间、数据管道与码表 |
| **Servers（数据服务）** | `MCP`、`i3X` | 查看与配置对外提供工业上下文与 AI 工具目录的协议服务 |
| **Manage（治理与运维）** | `Project`、`Hubs`、`Functions`、`Users`、`Roles`、`Tags`、`Settings` | 导入导出与 Git 备份、多节点集中管理、脚本函数、权限安全与系统设置 |
| **Tools（诊断与工具）** | `Log`、`Modeling Agent`、`UNS Client` | 查运行日志与审计记录、辅助建模、浏览器内实时查看 MQTT/UNS 主题消息 |

---

## 3. 分角色使用指南

### 角色一：日常运维与监控操作人员

**核心目标**：第一时间发现断连、写入失败或管道异常，定位故障并确认现场数据是否正常流转。

#### 1. 通过 `Dashboard` 进行日常巡检
登录后默认进入 `Dashboard`，重点关注 9 块核心看板：
- **Hub 状态卡片**：确认软件版本、最近重启时间（`Last restart`），检查是否存在过期代理告警（`Outdated Agents Detected`，如 IP.21、PI AF SDK 代理版本过旧）。
- **Overview（项目概览）**：查看当前节点的连接、条件、模型、实例、命名空间与管道总数。
- **Connections / Pipelines 状态卡片**：优先关注非健康计数（连接的 `NotConnected` / `Bad`；管道的 `Error` / `Warning` / `Not Started`），点击卡片可直接跳转至对应列表页定位故障项。
- **Writes Per Hour（每小时写入趋势）**：观察近 24 小时写入成功数与失败数曲线，判断下游数据库、Broker 或接口是否出现抖动。
- **Error Logs（小时级错误柱状图）与 Logs（近期告警）**：直接查看最近 20 条 `ERROR`/`FATAL`/`WARN` 记录；点击柱状图中某小时的柱条，会自动携带时间窗口和日志级别跳转到 `Log` 页面查看明细。
- **Store and Forward（存储与转发）**：检查启用了断网缓存的连接是否存在积压队列。
- **Settings 状态卡片**：核对 `REST Data Server`、`MCP Server`、`MQTT Broker`、`Auditing`、`Redundancy`、`Git Backup` 六项基础服务是否处于预期启用状态。

#### 2. 故障排查与队列处置
- **处理积压写队列**：进入 `Configure > Connections`，选中异常连接，查看其健康状态与最近错误信息；确认积压数据无需补发时，可执行清空待写队列（Clear Pending Writes）或重置写队列。
- **验证 UNS 实时数据**：进入 `Tools > UNS Client`，选择已配置的 MQTT/Sparkplug 连接，可直接在浏览器中订阅和浏览实时主题载荷，无需在本机额外安装 MQTT 客户端软件。
- **日志检索与核验**：进入 `Tools > Log`，按日志级别（`ERROR`、`WARN`、`INFO`）、来源模块、关键词和时间区间筛选运行事件；若开启审计日志，可在此查看变更操作记录。

---

### 角色二：账户与安全管理员

**核心目标**：遵循最小权限原则分配账号、管理角色策略与外部接口凭据，保障证书安全与操作可审计。

#### 1. 角色规划与权限控制（`Manage > Roles`）
系统内置两个基础角色，可作为权限拆分参考：
- **`admin`**：拥有所有资源（`*`）的全部操作权限（`*`），仅授予系统管理员。
- **`default`**：拥有全局只读权限（`*` 的 `read`），同时允许操作 `connection`、`instance`、`pipeline`。

**实操建议**：按岗位新建自定义角色，针对每类资源（连接、模型、实例、管道、设置、网络、标签等）精细勾选允许动作（列表查看、读取、创建、更新、删除、执行读测试、执行写操作），避免日常用户共用 `administrator` 账号。

#### 2. 用户与接口凭据管理（`Manage > Users`）
- **新增与停用用户**：创建独立账户并绑定对应角色；人员离岗或调岗时及时修改角色或删除账户。
- **API Key 管理**：当外部程序、CI/CD 流水线或监控脚本需要调用配置接口时，签发专用 API Key 而非直接使用人工登录口令。
- **标签隔离（`Manage > Tags`）**：配合标签对不同车间、产线或项目对象分组，便于按业务边界管理资产与视图。

#### 3. 证书、密钥与审计合规（`Manage > Settings`）
- **证书管理**：在证书设置页上传 TLS/客户端证书并维护别名，用于 OPC UA、MQTT over TLS、HTTPS 等安全连接。
- **密钥托管（Secrets）**：数据库密码、Broker 凭据、Git 访问令牌等敏感信息应存入密钥库或系统变量，避免在配置导出文件中明文暴露。
- **启用审计与防篡改校验**：在 `Settings` 的日志配置中开启 `Auditing`（审计事件记录）；开启后系统会记录项目导入导出与关键变更，日志数据库中的事件记录带有完整性签名，可在日志管理中执行校验。

---

### 角色三：数据建模师

**核心目标**：基于第 1 章的 `Models`、`Instances`、`Conditions`、`Lookup Maps` 与 `Namespaces` 概念，把底层分散测点转化为标准化工业对象树。

#### 1. 定义标准信息模型（`Configure > Models`）
1. 进入 `Configure > Models`，新建模型（例如按设备类型定义 `Pump`、`CNC_Machine`，或按制造业务对象定义 `WorkOrder`、`QualityInspection`）。
2. 为模型添加属性字段，设定基础数据类型或嵌套模型/对象，明确是否允许为空（`nullable`）、是否必填（`required`）以及是否为数组（`array`）。
3. 复用公共属性时，使用模型继承（`Extends`）或嵌套引用子模型，保持全厂口径一致。
4. 如需辅助梳理复杂结构，可结合 `Tools > Modeling Agent` 进行建模辅助。

#### 2. 实例化与模板批量映射（`Configure > Instances`）
1. 进入 `Configure > Instances`，选择对应的模型创建实例。
2. 将模型的每个属性绑定到具体数据源表达式（可引用连接下的 `Input`、其他 `Instance`、`Functions` 函数或管道阶段输入）。
3. **批量资产复用**：当同一产线有几十台同型号设备时，开启实例模板模式（静态或动态参数模板），通过参数替换批量生成实例，无需逐台重复配置。
4. 使用页面上的**测试读取（Test Read）**功能，实时预览实例化后的 JSON 输出结构与字段值是否正确。

#### 3. 配置状态条件与码表映射（`Configure > Conditions` / `Lookup Maps`）
- **`Conditions`**：对模型实例或原始测点选择规则类型（如聚合、告警、死区或自定义），设置扫描周期、存储周期、滑动/固定时间窗口与输入引用。
- **`Lookup Maps`**：选定主键字段（`Primary Key`），创建静态对照表或绑定动态外部数据源，供实例表达式与管道统一查表，避免在脚本里写死对照表。

#### 4. 管理与构建命名空间（`Configure > Namespaces`）
1. 进入 `Configure > Namespaces` 后，左侧斜体 **`HighByte`** 为系统自动生成并实时维护的只读内置目录（按 `Condition` / `Connection` / `Instance` / `Pipeline` / `System` / `LookupMap` 分类），可直接点选节点并在中栏 `Details` 查看对应 `Reference` 引用；如果需要将结果暴露给管道或外部查询，可在右栏 **`Smart Query Test`** 中配置 `From`、`Where`、`Select`（如 `value`/`path`/`metadata`）、`Path Delimiter`（默认 `.`）与 `As`（`Hierarchy` 或 `List`）并点击 `Test` 实时验证输出。
2. 若需要按工厂、产线或业务主题（例如自选采用 ISA-95 层级）重新组织自由命名空间树，点击左上角 **`+`** 创建用户自定义根节点（正常字体显示、支持删除），再逐级添加子节点、绑定本地 `Reference`（`Instance`、`Input` 或 `Condition`）与 `Metadata`；在中心多 Hub 场景中，可添加远程节点映射边缘 Hub 子树。
3. **变更影响检查**：在修改或删除任何模型、实例、连接或自定义命名空间节点前，先查看该对象的**引用/依赖视图（Usage / References）**，确认哪些下游管道、命名空间或条件正在引用它，防止误删导致数据断链。

---

### 角色四：OT/IT 集成与数据流编排工程师

**核心目标**：打通南北向工业协议与 IT 系统，使用 `Connections` 和 `Pipelines` 编排清洗、校验与路由工作流，并通过 `Servers` 对外开放数据服务。

#### 1. 配置连接与读写点位（`Configure > Connections`）
1. 新建连接，选择对应协议，填入地址、认证方式、超时参数及是否在 MCP 中开放。
2. 根据现场网络稳定性配置关键运行策略：
   - **订阅频率（`Subscription Rate`）**：控制变更订阅采集周期；
   - **写入限流（`Write Throttle`）**：控制单批写入最大条数与批次延迟，保护下游库或接口；
   - **存储与转发（`Store and Forward`）**：对网络易抖动的边缘链路开启本地缓存及最大缓存条数（`maxEntries`），断网恢复后自动补发。
3. 在连接下定义 `Input`（采集源）与 `Output`（写入目标）：
   - 支持在线浏览数据源节点（Browse）并直接生成点位；
   - 大批量点位可使用 **CSV 批量导入 / 导出** 功能提高配置效率；
   - 随时使用单点读取测试验证通信是否正常。

#### 2. 编写自定义处理函数（`Manage > Functions`）
当内置引用和 JSONata 表达式无法满足复杂计算（如时间格式转换、数组拆分、业务规则清洗）时，在 `Functions` 中利用内置代码编辑器编写可复用的 JavaScript 函数，供实例属性与管道阶段调用。

#### 3. 编排数据流管道（`Configure > Pipelines`）
1. 进入 `Configure > Pipelines`，在可视化流画布上组装完整数据链路：
   - **选定触发器（Trigger）**：按业务实时性选择定时轮询、Cron 计划、事件驱动、命名空间变更、API 请求或可被调用触发器；
   - **串联处理阶段（Stages）**：按“读取（`Read`/`MergeRead`/`SmartQuery`）→ 建模/校验（`Model`/`ModelValidation`）→ 转换/编解码（`JavaScriptTransform`/`JSONata`/`CSV`/`Parquet` 等）→ 控流/缓冲（`Switch`/`ForEach`/`OnChange`/`TimedBuffer`/`SizedBuffer`）→ 写入（`Write`/`DynamicWrite`）”顺序连线，并配置 `Error Handler`；
   - **配置追踪与队列**：调试期开启 `Track Activity` 并合理设置队列容量。
2. 在发布运行前使用**管道调试与单步查看**检查每阶段输入输出载荷；启用后结合管道状态和活动记录核对实际执行情况。

#### 4. 配置对外数据与 AI 协议服务（`Servers > MCP` / `i3X`）
- **REST Data Server / 内置 MQTT Broker**：在 `Manage > Settings` 中启停并配置端口与认证，供外部 IT 系统按接口或主题订阅上下文数据。
- **MCP Server（`Servers > MCP`）**：将经过建模的工业数据与受控工具能力按 Model Context Protocol 组织暴露，供外部 AI Agent 规范查询。
- **i3X Server（`Servers > i3X`）**：在 `Servers > i3X` 中绑定项目级的历史读取管道（`historyReadPipeline`）与写入管道（`writePipeline`），实现标准化工业上下文交互。

---

### 角色五：项目与多节点系统管理员

**核心目标**：管理跨环境（开发/测试/生产）配置迁移、Git 版本控制、多厂区边缘节点集中纳管以及高可用部署运维。

#### 1. 项目备份、迁移与 Git 治理（`Manage > Project`）
- **全量 / 局部导入导出**：支持将整个项目或勾选的特定对象（连同依赖项）导出为 JSON 配置包，再导入至测试或生产节点；全量导入前系统会自动留存配置备份。
- **Git 集成导入导出**：支持绑定 Git 仓库与分支，先执行导出预览确认变更内容，再提交至代码仓库；也可在 `Manage > Settings` 中开启 `Git Backup` 定时自动备份。

#### 2. 系统级运行配置（`Manage > Settings`）
统一管理服务监听配置、环境变量（用于跨环境差异化配置主机地址与路径）、日志级别与保留策略、备份份数、冗余（`Redundancy`）参数及许可证激活。

#### 3. 集中管理多台边缘 Hub（`Manage > Hubs`）
在“中心 Hub + 多台工厂/边缘 Hub”架构下：
1. 在中心节点开启集中配置服务并在 `Manage > Hubs` 中划分网络分组（`Groups`）与登记边缘节点（`Hubs`）。
2. 边缘节点主动与中心节点建立长连接后，管理员可在中心 Portal 查看各边缘节点在线状态、发起项目同步与系统变量下发。
3. 点击进入某个远程边缘节点时，Portal 会自动切换至代理模式（`/v2/proxy/...`），使管理员无需直连车间内网 IP 即可远程配置该边缘节点。**注意**：进入远程代理视图后，左侧导航会自动隐藏顶层 `Hubs` 与 `UNS Client` 菜单，避免跨层误操作。

#### 4. 高可用（HA）主备环境运维注意
当节点部署为高可用模式且当前处于 **从节点（Secondary）** 状态时，系统会保护配置不被双写：除基础探活接口与节点信息外，其余管理操作会被拒绝（返回 `503`）。日常配置修改请始终连接 **主节点（Primary）** 或经过负载均衡指向主节点的统一入口。

---

## 4. 团队端到端标准协作流程

```text
1. 账户与安全管理员：创建角色与用户、导入 TLS 证书、录入敏感连接密钥、开启审计日志
         ↓
2. 集成工程师：在 Connections 接入 PLC/OPC UA/数据库/MQTT，配置并测试 Input 与 Output
         ↓
3. 数据建模师：在 Models 定义统一数据结构 → Instances 绑定数据源并测试读取 → Namespaces 挂接 UNS 树
         ↓
4. 集成工程师：在 Pipelines 编排触发与流转链路，按需开启 MCP / i3X / REST Data / MQTT Broker 服务
         ↓
5. 运维操作人员：通过 Dashboard、Log 与 UNS Client 持续巡检健康度、写入趋势与异常队列
         ↓
6. 系统管理员：通过 Project + Git 归档版本，借助 Hubs 将验证通过的配置同步发布至各边缘节点
```

---

## 5. 常见操作注意事项

1. **删除对象前必看引用关系**：删除 `Connection`、`Model`、`Instance`、`Function`、`Namespace` 或 `Lookup Map` 之前，先检查其被引用情况，避免造成下游管道报错或命名空间节点失效。
2. **严禁明文保存密码**：所有连接密码、API 令牌、Git 凭据统一使用密钥存储与变量引用，确保导出项目文件或提交 Git 时不泄露生产凭据。
3. **修改即时生效（热重载）**：在 Portal 中保存连接、模型、实例或管道变更后，系统会自动落盘并热更新运行实例；生产环境修改核心采集连接或高频管道前，建议先在测试环境验证并通过 `Project` 局部导入发布。
4. **合理开启断网缓存**：面向云端或不稳定的跨网段写入目标建议启用 `Store and Forward`，同时按磁盘空间合理设置缓存上限（`maxEntries`），防止长时间断网导致本地存储写满。
