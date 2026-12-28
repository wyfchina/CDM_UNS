# 行业标准参考资料目录（`docs/standards/`）

本目录用于归档本项目采信的外部国际/行业标准版本快照、关键条款摘录与映射边界说明。

## 规划归档范围

| 标准 | 约束范围（管什么） | 不越界边界（不管什么） |
| :--- | :--- | :--- |
| **OASIS MQTT 5.0** | Topic 命名语法（UTF-8、大小写敏感、`$`/`+`/`#` 规则）与传输属性 | 不定义工厂本体、业务对象或数据语义 |
| **Eclipse Sparkplug 3.0** | 原生遥测路径 `spBv1.0/...`、出生/死亡状态（NBIRTH/NDEATH/DBIRTH/DDEATH）与指标载荷 | 不改写成工程/业务事件路径，不替代治理契约 |
| **OPC UA (DataValue & Part 14 PubSub)** | 地址空间、NodeId、采集质量码（Good/Uncertain/Bad）、双时间戳与 PubSub over MQTT 映射 | 不以协议地址代替业务对象身份 |
| **ISA-95 / IEC 62264 & B2MML** | 企业/站点/区域/工作中心/单元范围语义，生产、质量、物料与工作定义信息模型（作为 CDM 主干 Profile） | 不直接规定具体 MQTT Topic 字符串、高频传感采样格式，也不逐字照搬 B2MML 深层 XML 嵌套 |
| **ISA-88 / IEC 61512 & PackML (ISA-TR88.00.02)** | 补齐设备内部物理层级（Unit / Equipment Module / Control Module）、模块化配方步骤与设备状态机枚举（`state`） | 不直接规定高频遥测帧传输格式、网络序号或跨系统工程基线 |
| **CloudEvents 1.0** | 工程与业务事件的通用信封外壳（`specversion`、`id`、`source`、`type`、`time`、`subject`、`data`）及标准扩展属性 | 不规定事件业务载荷内部字段或 MQTT Topic 路由层级 |
| **AAS / IEC 63278 & IEC 61360** | 资产身份、子模型引用、受控属性与语义字典参考 | 不替代关系型账本事务或现场消息路由 |
| **DTDL（可选投影参考）** | 借鉴 `Telemetry` / `Property` / `Command` 原语分类，并在必要时作为数字孪生外部导出投影 | 不反向绑定特定云平台（如 Azure Digital Twins） |
| **GS1 EPCIS 2.0 / CBV 2.0** | 供应链、物流与装配转化事件（如 `TransformationEvent`）的兼容投影口径 | 作为非破坏式导出投影，不反向替换内部主键或主模型 |

## ISA-95 与 ISA-88 的 6W 互补分工

参照行业实践及 `docs/Manufacturing AI/`（第 7 章）的口径划分，两者在 CDM 中分工如下：
- **ISA-95 管运营与企业协同（Where / Who / What）**：界定 `Enterprise → Site → Area → WorkCenter → WorkUnit` 物理与逻辑范围、人员角色与资质，以及工单、物料消耗、检验结果与设备状态等跨系统交换对象。
- **ISA-88（含 PackML）管工艺过程与设备内部控制（Why / How / When）**：界定工序/工步的执行目的、模块化步骤结构（`Unit / Operation / Phase`）、步骤转换时序，以及单机标准运行状态枚举（`Idle / Starting / Execute / Holding / Held / Aborting / Stopped` 等）。
- **结构保真原则**：在 CDM 建模与后续特征工程中保留制造范围层级与工艺工步上下文，**不得把层级与工步强行打平为丧失工艺意图的普通宽表**。

## 标准映射元数据强制约定

所有 CDM 对象、规范关系与事件 Schema 在注册表中均须显式声明以下 3 个映射字段，确保「哪里用标准、哪里是企业扩展」可核查：
- `sourceStandard`：来源标准标识（如 `ISA-95 Part 2/4`、`ISA-88 / PackML`、`OPC UA`、`CloudEvents 1.0`、`EnterpriseExtension`）；
- `standardEntity`：对应标准中的实体或模型名称；
- `mappingType`：受控枚举——`direct`（语义直接复用）、`profile_subset`（按标准裁剪的轻量 JSON Profile）、`enterprise_extension`（标准缺口上的受控企业扩展）。

## 外部工业工程参考映射

- [DIAMOND 参考映射边界与 Simio 仿真导出最小字段清单](diamond-reference-mapping.md)：基于 `docs/Simplan/`（德国 DIAMOND 研究项目指南、IDTA 子模型边界、运维/组件/物流仿真子模型及 PPR 耦合流程）梳理与 `CDM_UNS` 的上下游接力边界、8 个 IDTA 子模型取舍、以及从实测账本向 Simio 离散事件仿真导出的 5 张最小字段表和 3 项外围补充。
- [资产主锚点与专业外挂视图分离原则及校验落地设计](asset-view-separation-principles.md)：针对 `Facility` 中 `station_spec.json` 出现的专业字段混写现象，给出禁止混写的 5 条硬原则及写入 `core/validator.py` 的具体实现机制（含 `allOf` 下 `unevaluatedProperties` / Python 键白名单并集封口修正）。
- [专业应用通用接入规范（R1–R6）](app-integration-contract.md)：固化 `VSMTool`、`Layout`、`Anylo`、`DFactory` 及未来新应用接入 `CDM_UNS` 的六条硬规则（单一契约依赖、四类交互模式、外部编号映射、专业视图白名单、分视图哈希回执、6 项准入验收门禁）、`viewDomain` 注册清单与跨仓接入任务单标准模板。

> 说明：具体标准条款与版本在正式启用前须保存本地摘录快照并注明来源日期与版本号；`docs/Simplan/` 目录为只读外部参考资料，严禁改动原文件。
