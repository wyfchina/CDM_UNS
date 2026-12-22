# UNS Topic 命名空间、消息契约与可靠性规范（v0.1 草案）

> **文档状态**：`v0.1 草案（待确认首期范围）`  
> **技术依据**：继承并整合 `uns-topic-structure-design-v0.3.md`、`uns-topic-contracts-v0.1` 与 `uns-minimal-closure-v0.1`；统一取代早期无环境前缀的 `FactoryDemo/...` 路径。

---

## 1. 三类 Topic 命名空间与环境隔离规则

本项目按消息职责将 UNS 划分为三类互相独立、**禁止混用与互相替代**的命名空间。所有本项目模板 Topic 强制将 `{environment}` 置于第一段（当前允许枚举：`demo`、`test`、`prod`、`vc`、`sim`）：

```text
1. 工程事件：{environment}/engineering/{project}/{contractBoundary}/{eventType}/v{major}
2. 业务事件：{environment}/uns/{enterprise}/{site}/business/{domain}/{eventType}/v{major}
3. 运行数据：{environment}/uns/{enterprise}/{site}/{area}/{workCenter}/{workUnit}/{asset}/{dataClass}/v{major}
```

### 命名与语法铁律（单点强制校验）
- **大小写与字符集**：Topic 使用 UTF-8，区分大小写；`environment`、领域、制造范围与 `dataClass` 使用小写 `kebab-case`；`eventType` 使用注册表规定的 `PascalCase`；`asset` 段优先使用批准后的 `ManufacturingRole` 角色代码（如 `role-tightening-03`）。
- **长度与禁用符**：单段最长 64 字符，禁止空段、空格、`$`、通配符 `+` / `#`（通配符仅允许出现在订阅端 Filter，严禁出现在发布地址或点位绑定中）。
- **禁止虚构制造层级**：缺失真实 `area`/`workCenter`/`workUnit` 时使用配置中约定的 scope 占位（如移动设备使用 `mobile/agv-fleet`，未归属使用 `unassigned`），不得凭空编造产线名称。
- **主版本与 Schema 版本分离**：Topic 尾部 `v{major}`（如 `v1`）仅在路由或破坏性载荷结构变更时递增；向后兼容的字段增补只升级载荷内 `schemaVersion`（完整 SemVer，如 `0.3.0`），并在单一配置注册表中明确映射。
- **工程/业务/遥测严禁混串**：工程治理事件不伪装成已批准生产事实；业务事实事件不承载高频采样点位；运行遥测帧不承担基线批准职能。

---

## 2. 国际/行业标准边界对照

| 标准 | 本项目采信范围 | 明确不越界边界 |
| :--- | :--- | :--- |
| **OASIS MQTT 5.0 (§4.7)** | Topic Name 与 Topic Filter 规则、UTF-8、`$` 保留前缀约束、QoS 与 Message Expiry | 不定义制造业务语义或工厂对象模型 |
| **Eclipse Sparkplug 3.0** | 原生遥测路径 `spBv1.0/{group_id}/{message_type}/{edge_node_id}[/{device_id}]` 与出生/死亡（Birth/Death）机制 | **保持原生路径，禁止前置 `{environment}` 或追加 `/v1`**；环境隔离改由独立 Broker 或受控桥接边界实现 |
| **OPC UA (DataValue & Part 14 PubSub)** | 地址空间映射、质量码（Good/Uncertain/Bad）、设备/网关双时间戳与 PubSub 消息结构 | 不把 OPC UA NodeId 直接当作内部 CDM 业务身份 |
| **ISA-95 / IEC 62264** | `enterprise / site / area / workCenter / workUnit` 物理/逻辑范围参考，以及生产、质量、物料信息模型（Where/Who/What） | 不直接规定 MQTT Topic 字符串格式或高频传感采样帧 |
| **ISA-88 / IEC 61512 & PackML** | 工艺步骤时序上下文（Why/How/When）与设备 `state` 标准运行状态机枚举（如 `Idle/Execute/Holding/Stopped`） | 不规定高频传感遥测帧传输格式与网络校验机制 |
| **CloudEvents 1.0** | 工程与业务事件的通用信封外壳（`specversion`/`id`/`source`/`type`/`time`/`subject`/`data`）与治理扩展属性 | 不规定 MQTT Topic 路径结构或内部业务载荷 |
| **AAS / IEC 63278 & IEC 61360** | 载荷/账本中的资产身份引用、受控属性与语义字典参考 | 不替代关系数据库事务或 MQTT 路由 |
| **DTDL（可选投影参考）** | 借鉴 `Telemetry` / `Property` / `Command` 原语分类以对齐运行 `dataClass` | 仅作外部孪生按需导出参考，不反向绑定特定云平台 |
| **GS1 EPCIS 2.0 / CBV 2.0** | 后续用于物料消耗/物流事件的非破坏式 JSON-LD 兼容导出投影 | 不反向替换 CDM 内部主键或事件主模型 |

---

## 3. 运行数据 8 类 `dataClass` 与传输策略

运行空间最后一段 `dataClass` 采用受控 8 类枚举，按采样频率与语义分离传输：

| `dataClass` | 用途 | 推荐 QoS | `retained` 策略 | 载荷要点 |
| :--- | :--- | :---: | :---: | :--- |
| `metadata` | 低频/变更时发布点位清单、工程单位、量程、协议绑定与资产映射版本 | 1 | **允许 retained** | `pointId`、`unit`、`dataType`、`assetId`、`metadataVersion` |
| `state` | 设备或工位当前状态快照（如运行/空闲/故障/夹具占用） | 1 | **允许 retained** | 状态枚举、设备时间、网关接收时间、质量码 |
| `metric` | 高频数值测量帧（如扭矩、角度、温度、电流） | 0 / 1 | **不默认 retained** | 只带 `pointId`、数值、`sequenceNumber`、时间与质量码（不重复发完整工程信封） |
| `alarm` | 设备报警触发与清除 | 1 | 视需要（或仅事件流） | 报警码、严重度、确认状态、发生时间 |
| `event` | 设备侧离散周期完成事件（如单次拧紧循环完成） | 1 | **不 retained** | `cycleId`、关联参数摘要、原始状态 |
| `setpoint` | 工艺设定值下发/回读（首期仅做只读观测） | 1 | 不默认 retained | 目标值、有效范围、绑定标准引用 |
| `parameter` | 加工/设备运行参数集快照 | 1 | 允许 retained（按版本号） | 参数键值集合、程序/参数包版本引用 |
| `health` | 网关/采集器在线状态、时钟同步偏差（NTP/PTP）与缓存水位 | 1 | **允许 retained** | 在线状态、时钟偏差毫秒数、丢包/缓冲计数 |

### 3.1 源头数据契约（Data Contract）注册字段与时序分层留存策略
吸收 `docs/Manufacturing AI/` 第 6、7、9 章“源头契约治理”与“分层存储”要求，单一配置注册表（`config.json`）中的每条 Topic 注册条目除路由与 Schema 版本外，须显式声明以下契约与留存属性：
- **契约治理属性**：`dataSteward`（领域数据管护责任人）、`sla`（预期采样/发布频率与最大允许延迟）、`securityClass`（数据密级与访问控制组）、`replaySource`（断线恢复源，如 `workflow.event_outbox` 或边缘缓冲）。
- **时序分层留存（`retentionTier`）与边缘聚合策略**：
  - 常态采集可在边缘做滚动缓冲（如数小时至数天）及周期聚合摘要，仅在批次切换、工艺关键工步、超差阈值触发时上传或留存高精度原始明细，避免中心存储与网络无序膨胀；
  - **强监管/航空航天关键工序特例**：对于依法或按质量大纲要求必须全量留证的关键工序原始传感器读数，在边缘完成情境打标后须直存离线冷归档（Cold Storage），且**即使原始采样点进入冷存或老化周期，其 CDM 血缘索引（工单、SN、工序、标准版本与摘要）在主账本中必须长期可追溯**。

---

## 4. 首期最小闭环 Topic 清单（Phase 1 聚焦范围）

> 下面路径以 `test` 环境与示例站点 `factory-a/site-x` 展示；实际值从唯一 `config.json` 现场配置加载，不写死在核心代码内。

### 4.1 运行数据空间（示例拧紧/单机测试工位）
| Topic 模板（`test` 示例） | 发布者 | 订阅者 | 持久化目标 |
| :--- | :--- | :--- | :--- |
| `test/uns/factory-a/site-x/area-a/line-1/station-3/role-tightening-03/metadata/v1` | OT 边缘网关 | 目录缓存、IoTDB Writer | 点位配置/元数据缓存 |
| `test/uns/factory-a/site-x/area-a/line-1/station-3/role-tightening-03/metric/v1` | OT 边缘网关 | 实时看板、IoTDB Writer | Apache IoTDB |
| `test/uns/factory-a/site-x/area-a/line-1/station-3/role-tightening-03/state/v1` | OT 边缘网关 | MES 上下文器、监控看板 | 状态快照 / IoTDB |

### 4.2 业务事件空间（5 类首期核心事件）
| `eventType` | Topic 路径模式 | 授权发布者 | 禁发方（拦截） | 幂等键 |
| :--- | :--- | :--- | :--- | :--- |
| `WorkOrderReleased` | `{env}/uns/{ent}/{site}/business/production/WorkOrderReleased/v1` | ERP / MES | IoTDB / 投影库 | `WorkOrderReleased:{workOrderId}:{revision}` |
| `ProcessParameterRecorded` | `{env}/uns/{ent}/{site}/business/execution/ProcessParameterRecorded/v1` | EdgeApp / MES | PLM / QMS | `ProcessParameterRecorded:{recordId}` |
| `InspectionCompleted` | `{env}/uns/{ent}/{site}/business/quality/InspectionCompleted/v1` | QMS / MES | IoTDB / 投影库 | `InspectionCompleted:{inspectionRecordId}:{revision}` |
| `NonconformanceCreated` | `{env}/uns/{ent}/{site}/business/quality/NonconformanceCreated/v1` | QMS / MES | IoTDB / 投影库 | `NonconformanceCreated:{nonconformanceId}:{revision}` |
| `QualityGateReleased` | `{env}/uns/{ent}/{site}/business/quality/QualityGateReleased/v1` | QMS | MES / IoTDB | `QualityGateReleased:{qualityGateReleaseId}:{revision}` |

### 4.3 工程治理空间（1 类首期门禁验证事件）
- `{env}/engineering/{project}/{contractBoundary}/EngineeringBaselineApproved/v1`
  - **首期用途**：专门用于验证“只有授权服务 + 完整批准上下文才能发布，任何 `synthetic_demo` / `simulation` 载荷在 Outbox 与发布网关前必须被阻断”。

---

## 5. 可靠性与治理测试矩阵（T01–T10，Phase 1 必验清单）

继承 `pubsub-test-matrix-v0.1.md`，首期必须全部实现离线与测试 Broker 实跑自动化校验：

| 编号 | 测试场景 / 反例 | 预期处理结果 | 责任组件 | 验证方式 |
| :--- | :--- | :--- | :--- | :--- |
| **T01** | 重复投递相同 `eventId` | 幂等消费，业务表与 IoTDB 不重复写入 | `Consumer Inbox` | 测试 Broker 实跑 |
| **T02** | 同一对象旧 `revision` 报文迟到 | 拒绝覆盖新版或转入冲突/问题队列 | Ledger / 消费者门禁 | 离线 + Broker 实跑 |
| **T03** | 消费者断线重启并恢复 | 按 `consumer_checkpoint` 仅补齐未确认区间 | `Consumer Checkpoint` | 测试 Broker 实跑 |
| **T04** | 发布 Topic 含空段、空格或通配符 `+`/`#` | 发布前直接拒绝并返回明确错误码 | 共享 `uns_rules` | 离线单测 |
| **T05** | 使用不匹配的 `schemaVersion` 发往 Topic `v1` | 拒绝发布并记录版本不匹配 | Schema 校验门禁 | 离线单测 |
| **T06** | `synthetic_demo`/`simulation` 载荷试图发布批准基线 | **强制阻断**，数据库 `CHECK` 约束与发布门同时拦截 | Outbox + 发布门 | 离线 + 事务单测 |
| **T07** | 未授权发布者（不在 `publishers` 白名单或无 ACL 权限）发布 | Broker ACL 或网关鉴权拒绝 | Broker ACL / 网关 | 测试 Broker 实跑 |
| **T08** | Sparkplug `spBv1.0/...` 路径误加 `test/` 环境前缀 | 校验拒绝并要求保留原生路径 | Sparkplug 规则校验 | 离线单测 |
| **T09** | `metric` 帧携带未登记 `pointId` | 标记质量异常并进入问题记录，不静默接收 | 点位注册表校验 | 离线 + Broker 实跑 |
| **T10** | 设备发生时间与网关接收时间偏差超过阈值 | 保留两端时间并在载荷显式标记时间质量异常 | 边缘网关 / 校验器 | 离线 + Broker 实跑 |
