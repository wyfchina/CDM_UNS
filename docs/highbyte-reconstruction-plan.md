# 边缘接入与轻量配置控制面建设规格建议（吸收 HighByte 工程模式）

> **文档定位**：本文件为本仓库总架构下的 **边缘采集接入与轻量配置控制面子规格**（对应 [产品目录](product-catalog.md) 的 `P2` 配置面与 `P4` 边缘采集模块），**不替代项目总路线**；全站 CDM 业务模型、规范关系账本、业务确权与试点业务闭环仍以 [总体方案设计](solution-design.md) 和 [分期建设路线](phase-roadmap.md) 为主轴。  
> **参考分析基线**：HighByte Intelligence Hub v4.5.8 静态解析报告（[highbyte-portal-analysis.md](../output/highbyte-portal-analysis.md)）与操作手册（[HighByte-manual.md](HighByte-manual.md)）  
> **衔接项目基线**：[总体方案设计](solution-design.md)、[CDM 数据字典](data-dictionary.md)、[UNS Topic 规范](uns-topic-spec.md)、[分期建设路线](phase-roadmap.md)  
> **验证边界**：本文档为基于制品静态分析与仓库架构基线修订后的工程规格建议，尚未启动代码实现、真实工位联调与人天工时评估。

---

## 1. 总体判断与定位边界

HighByte Intelligence Hub 是通用工业 DataOps 工具，而本仓库的目标是面向复杂离散制造构建 **UMDA（CDM + UNS + UDL + EIH + FDL）语义治理底座与质量/实装追溯闭环**。因此，**不以“复刻精简版 HighByte 通用工具”为目标**，仅定向吸收其工程化控制面与边缘接入设计，并严格服从本仓库四层架构与六项设计原则：

1. **只取工程骨架，不搬产品定位**：吸收其单配置文件校验、资产实例化模板、对象删除前引用检查、WebSocket 状态推送与审计思路；剔除其“浏览器自由建业务模型 + 自由目录树 + 拖拽流编程画布”等通用低代码工具定位。
2. **权责收口到 CDM/UNS**：业务对象模型与规范关系由仓库 Core / Profiles 冻结管理，控制面只做只读引入与现场点位绑定；UNS 仅承担路由与实时分发，结构化查询与跨系统血缘投影交由 **UDL（统一关系账本 + Apache IoTDB）** 承接。
3. **重型底座全部裁剪或外置**：40+ 私有工业驱动、内嵌图数据库 `ArcadeDB`、自建 MQTT Broker / Netty TCP 隧道、中心多 Hub 反向代理以及自由 JavaScript 脚本引擎均不自研。

---

## 2. 建议构建的 6 个受控核心模块

> 导读：下表将原 6 块能力按“留、改、删”口径重新收口，确保全部组件单向依赖本仓库共享规则核心（`core/`）。

| 核心模块 | 定位与保留能力 | 相对 HighByte 的关键改造（对齐 CDM & UNS 红线） |
| :--- | :--- | :--- |
| **1. 配置内核与受控发布总线** | 单一规范配置包（`config.json`）、Schema 强校验、配置差异对比与自动备份、配置变更事件广播 | 校验逻辑收归唯一 `core/` 模块；**仅开发/测试环境支持保存后快速重载，生产环境（`prod`）变更必须经「草稿 → 离线契约校验（T04–T10） → 冻结版本 / Git 发布」**，禁止无审批热改生产口径，强制阻断 `synthetic_demo`/`simulation` 冒充生产事实（T06） |
| **2. 受控模型引入与资产实例化引擎** | 资产对象表与端口绑定（`PhysicalAsset` → `PointBinding` → `DataPointDefinition`）、模板批量实例化、静态码表（`Lookup Maps`）、单点/实例测试读取 | **拆权改造**：`Models`（首期 4 域 16 个核心对象与规范关系）改为**只读引入自受控冻结的 Core / Profiles**，禁止在运行端自由新建或修改业务模型字段；强制锁定 `kind + id + revision` 与 `externalVersion` 隔离，厂区扩展字段统一归入 `localExtensions` |
| **3. 只读 UNS 契约拓扑与 UDL 查询衔接** | 只读 UNS 命名空间拓扑浏览器、鉴权直连 EMQX WebSocket 实时观测、Topic 源头契约展示（管护人/SLA/QoS/白名单） | **砍掉 HighByte 的“用户自由命名空间树”与边缘内存 `Smart Query`**；严格按 `{env}/engineering`、`{env}/uns/.../business`、`{env}/uns/.../metric\|state` 及原生 `spBv1.0` 四类边界展示；跨对象结构化查询交由 **UDL 关系账本与 IoTDB 只读 API** 承担 |
| **4. 配置驱动的确定性固定管道** | 固定 4 段流水：**触发读取与上下文拼装（`MergeRead`） → 去重/窗口缓存（`OnChange` / `TimedBuffer` / `SizedBuffer`） → 单一核心规则校验（`core/`） → Outbox / EMQX / IoTDB 落地** | **砍掉可视化拖拽流画布与自由脚本节点**；现场仅通过表单/配置文件设定触发周期、工单上下文关联字段、死区与异常曲线截取窗口，保障全厂所有产线执行同一套判定与防错逻辑 |
| **5. 轻量运维控制面与试点业务工作台** | （a）轻量配置与运维页（资产-点位连线/批量导表、删除前引用检查、EMQX 实时流、写入/错误/Outbox 积压看板、审计检索）<br>（b）试点业务工作台（[产品目录](product-catalog.md) `P4`：当站防错拦截队列、异常闭环、单件实装质量包导出） | 取消通用低代码建模 IDE 定位；1 条 WebSocket 推送通道聚焦连接、队列、门禁拦截与工位实况，让前端投入直接服务于试点业务验收 |
| **6. 统一关系库与防篡改审计底座** | 1 个关系型数据库统一分表承载业务账本、规范关系表、Outbox/Inbox/Checkpoint、事件/小时统计与操作审计；Apache IoTDB 承载高频时序与曲线 | 合并 HighByte 的 6 个独立 SQLite 为单一关系库（开发 SQLite / 生产 PostgreSQL 或 SQL Server）；**对工艺冻结、异常处置、质量门放行与配置发布等高敏审计记录保留 `BEFORESTATE` / `AFTERSTATE` 快照与 SHA-256 摘要/签名**，满足航空航天/精密制造强监管追溯 |

---

## 3. 明确裁剪、替换与协同边界（8 项）

通过裁剪重型商业底座并明确外部协同接口，将研发投入聚焦于 CDM 契约、规范账本与制造试点闭环：

1. **工业协议与业务过渡适配器（收敛为 5 类标准入口）**
   - **自建范围**：`OPC UA`、`MQTT 5.0 / Sparkplug 3.0`、`REST / Webhook`、`SQL / Apache IoTDB`，以及**受控 Excel / CSV 导入适配器**（用于起步期未直连 PLM/MES 时的工单下达、冻结版本引用与批量点表导入，强制记录单元格溯源 `sourceLocation` 与 `dataOrigin`）。
   - **外置策略**：40+ 私有/老旧 PLC 协议与专有历史库（PI AF SDK、Aspen IP.21、SAP 等）不自研，交由现成边缘采集网关（如 Kepware、NeuronEX、Node-RED）转成 OPC UA 或 MQTT 后作为第 4 层适配器接入，且首期锁定设备控制输入端口为只读，禁止反向驱动设备。
2. **嵌入式图数据库 `ArcadeDB` → 内存 DAG + 关系引用表**
   - 单节点配置对象数量在百至数千级，启动和配置变更时直接从主配置构建内存 DAG 并维护轻量关系边表，即可支持“物理端口 → 点位 → 模型 → Topic”的血缘查看与删除阻断检查；该配置血缘可导出同步给企业数据目录。
3. **6 个独立 SQLite → 统一关系库 + Apache IoTDB（明确两层防丢分工）**
   - 开发期用 1 个 SQLite（生产切 PostgreSQL / SQL Server）承载核心事务与审计，高频测点入 IoTDB 并按强监管要求支持离线冷归档（血缘索引不断链）。
   - **明确两层防丢机制**：业务事件防丢与幂等由 Phase 1 的关系库 **`Outbox + Inbox + Checkpoint`** 保障；边缘设备连接级断网本地缓冲（**`Store and Forward`**）属于采集前置队列，按需在 Phase 2 边缘适配中补齐，避免重复建设。
4. **内置 MQTT Broker + Netty TCP 隧道 → 复用外部 EMQX**
   - 统一使用 `EMQX` 承担 MQTT 5.0 / WebSocket / TLS / 主题级 ACL，控制面 UNS 观测页鉴权后直连 EMQX WebSocket 端口，不自研 Broker 与 TCP 代理隧道。
5. **自定义 JavaScript 脚本 → 声明式映射 + 受限纯变换表达式**
   - 严禁在现场配置中执行任意 JS 脚本；受限只读安全表达式（如 JSONata / CEL）**仅允许用于字段提取、单位换算与格式映射，禁止用来编写 `PASS/FAIL` 工艺公差判定或质量门放行条件**，复杂业务判定统一收敛在专题包（Profiles）与受控核心函数中。
6. **中心多 Hub 反向代理（`/v2/proxy/{clientId}`）与内置 HA 选主 → GitOps + 基础设施层**
   - 多车间边缘节点配置统管采用 **Git 仓库 + 契约校验 CI/CD 配置包发布**；高可用与负载均衡交由容器编排、反向代理及数据库主从解决。
7. **重型格式与 AI 协议延后叠加**
   - `Parquet`/`ZIP` 编解码、`While` 循环、`Modeling Agent`、`i3X` 服务端不放入底座首期；对外 `MCP` 查询能力留待底座稳定后以**严格只读**接口叠加在 UDL 查询层之上，严禁直控现场设备。
8. **与企业本体管理（Enterprise Ontology）及图谱平台单向协同**
   - 遵守 `SoR vs. Projection` 原则：设计态对齐企业本体概念与关系定义，运行态由本底座通过只读投影适配器向 Neo4j / OpenMetadata / 企业本体平台单向供给三类干净产物——**已校验对象实例、合规规范关系边（如 `AsBuiltRelation`）及 IoTDB 时序曲线索引指针**（加配置血缘元数据）；本体侧或 AI 产生的纠偏建议与 Action 严禁直写生产事实，必须先写入只追加的 FDL 并走权威系统审批门禁。

---

## 4. 与仓库总路线对齐的三阶段实施映射

> 导读：本控制面与边缘接入能力的落地节奏严格服从 [分期建设路线](phase-roadmap.md) 的 `Phase 1 → Phase 3`，不再单独插入“通用低代码配置门户”重前端阶段，也不引入可视化拖拽管道画布。

```mermaid
flowchart LR
    P1["Phase 1: 核心规则引擎 + 固定管道 + T01-T10 闭环"] --> P2["Phase 2: 业务确权 + 轻量控制面 + 试点防错工作台"]
    P2 --> P3["Phase 3: 真实产线适配器 + 多节点 GitOps + 本体投影"]
```

| 阶段（对齐 `phase-roadmap.md`） | 本控制面与边缘侧核心交付 | 配套 CDM/UNS 主线任务 | 本阶段刻意不做项 | 阶段门验收标准（GO 条件） |
| :--- | :--- | :--- | :--- | :--- |
| **Phase 1：最小可运行闭环** | 1. 单一配置注册表（`config.json`）与 `core/` 共享校验模块<br>2. 只读引入 4 域 16 对象 Schema 与规范关系校验<br>3. 线性确定性固定管道（`MergeRead` → 去重/缓冲 → 核心校验 → Outbox/EMQX/IoTDB）<br>4. 适配器：受控 Excel/CSV、MQTT、REST、模拟器、IoTDB Worker<br>5. 统一关系库（含 Outbox/Inbox/Checkpoint 与高敏审计表） | 完成 Phase 0 的 4 项前置业务决策（`DEC-01`–`DEC-04`），落盘 1 个试点工位的完整正反例测试集 | 不做 Web 前端 Portal、不做拖拽画布、不接真实生产 PLC、不建自由命名空间树 | 多套隔离环境配置（`demo`/`test`）离线校验全过；本地 Docker 栈实跑通过 **T01–T10 全部反例矩阵**并形成 `phase1_check.md` |
| **Phase 2：业务确权与试点工作台** | 1. **轻量配置与运维 Web 界面**：资产表与 2D 端口连线 / CSV 批量导表、内存 DAG 删除前引用提示、EMQX 只读 UNS 拓扑观测、写入/错误/Outbox 积压看板、防篡改审计查询<br>2. **试点业务工作台（`P4`）**：当站工艺/工单防错拦截队列、异常闭环、一键生成单件实装质量包<br>3. 边缘窗口聚合、静态码表（`Lookup Maps`）与连接级 `Store and Forward` 断网缓冲 | 推动业务 Owner 确权签字；扩展专题包（EC-030/031、物流、`SC Plan` 工单/完工接口）；建立只追加 FDL 原型 | 不做可视化拖拽分支画布、不做任意 JS 脚本编辑器、不做多 Hub 反向代理隧道、不自建私密 PLC 驱动 | 试点工位端到端跑通“受控冻结 → 采数拼单 → 超差拦截 → 质量包导出”；业务 Owner 签署首期基线；Phase 1 回归零退化 |
| **Phase 3：真实产线与生产治理** | 1. 生产级 OPC UA / MES / PLM / SQL Server 适配器<br>2. EMQX TLS、客户端证书、细粒度资源/主题 ACL 与密钥托管<br>3. 多边缘节点 GitOps 批量配置下发与中心状态汇总看板<br>4. 只读 REST / `MCP` 查询服务与面向 Neo4j / OpenMetadata / 企业本体的单向投影适配器 | 生产高可用部署、安全联锁校验护栏（对接 SIS/ESD 边界）、FAT/SAT 现场验收 | 仍不开放本体/AI 反向直写生产实测库或直控设备；无跨 NAT 运维强需求不做反向代理隧道 | 真实试点工位完成回放核对、断线恢复、权限审计与 FAT/SAT 签认 |

---

## 5. 启动编码前的衔接决策清单

进入 Phase 1 编码前，需同步确认以下 5 项决策（前 4 项对应 [总体方案设计 §4.3](solution-design.md) 与 [CDM 数据字典 §4](data-dictionary.md)）：

1. **`DEC-01` 工单版本冻结方式**：推荐「引用受控定义版本 + 关键判定参数固化到工单上下文」。
2. **`DEC-02` 核心主数据属性级权威源**：明确 PLM / ERP / MES / QMS 在创建、批准、发布与消费上的白名单边界。
3. **`DEC-03` 首期追溯最小颗粒度**：明确是否直接落到「工单 + 产品 SN + 工序 + 关键作业点/子件批次」。
4. **`DEC-04` 试点工位与换机映射口径**：锁定 1 个示范工位及「路径绑 `ManufacturingRole`、换机改 `PhysicalAsset` 有效期映射并刷新 `metadata/v1`」机制。
5. **后端实现技术栈选型**：在 Python / Go / Java 中敲定 Phase 1 核心引擎与控制面主实现栈。
