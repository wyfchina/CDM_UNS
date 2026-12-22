# 公共文档目录（`docs/`）

存放 CDM_UNS 项目的总体方案、术语规范、数据字典、UNS Topic 契约、分期路线以及标准参考、专项规格与核查审计记录。

## 核心基线文档导航

| 文档 | 当前状态 | 用途 |
| :--- | :--- | :--- |
| [第一阶段高管 5 分钟汇报简报](executive-brief-phase1.md) | `Phase 1 阶段汇报` | 面向管理层的 5 分钟全局说明：痛点、整体架构、已完成实测、边界与待拍板事项 |
| [总体方案设计](solution-design.md) | `v0.1 草案（待确认首期范围）` | 四层架构、历史资产继承与剥离对照、首期范围建议与最小技术栈 |
| [术语、缩写与口径统一辞典](glossary.md) | `v0.2` | 唯一正式术语口径、A–Z 全量缩写速查与解释（含 UMDA/标准/安全/AI）及禁限词规范 |
| [CDM 数据字典与规范关系索引](data-dictionary.md) | `v0.1 草案（待确认首期范围）` | 全局通用元数据、首期 4 域 16 个核心对象、规范关系写入原则与前置决策 |
| [UNS Topic 命名空间、契约与可靠性规范](uns-topic-spec.md) | `v0.1 草案（待确认首期范围）` | 三类命名空间、标准边界、8 类运行 `dataClass`、首期 Topic 清单与 T01–T10 矩阵 |
| [分期建设路线与阶段门验收清单](phase-roadmap.md) | `v0.1 草案（待确认首期范围）` | Phase 0–3 目标、进入条件、交付物、门禁判据与显式非目标 |
| [边缘接入与轻量配置控制面建设规格建议](highbyte-reconstruction-plan.md) | `v0.1 草案` | 吸收 HighByte 工程模式后的 6 个受控模块、裁剪边界及 Phase 1–3 映射 |
| [HighByte Intelligence Hub 使用手册（参考）](HighByte-manual.md) | `静态解析参考` | 基于 v4.5.8 静态制品整理的对标工具操作手册（仅作设计参考） |

## 商业与交付规划文档

| 文档 | 当前状态 | 用途 |
| :--- | :--- | :--- |
| [UMDA 产品目录（一页总览）](product-catalog.md) | `v0.1 草案` | 面向底层 UDMA 建设的 5 大产品包、三层复用报价边界与分波次节奏 |
| [UMDA 底层建设技术方案骨架](technical-proposal-outline.md) | `v0.1 草案` | 售前交流与招投标技术方案 8 章骨架、验收指标与边界声明 |

## 子目录索引

| 子目录 | 存放内容 |
| :--- | :--- |
| [标准参考目录](standards/README.md) | ISA-95/IEC 62264、ISA-88/PackML、MQTT 5.0、Sparkplug 3.0、OPC UA、CloudEvents 1.0、AAS、DTDL、EPCIS 口径摘录，以及 [DIAMOND 参考映射与 Simio 仿真导出最小字段清单](standards/diamond-reference-mapping.md) |
| [专项开发规格目录](specs/README.md) | 各阶段专项规格书（[Phase 1 核心规格](specs/v0.1_phase1_core_spec.md)、[Phase 2 控制面与工作台规格](specs/v0.2_phase2_control_plane_spec.md)） |
| [核查与审计记录目录](audits/README.md) | 阶段核查记录（[Phase 0 纪要](audits/phase0_check.md)、[Phase 1 报告](audits/phase1_check.md)、[Phase 2 报告](audits/phase2_check.md)）与 [Pilot 业务确权评审表](reviews/pilot_business_review_sheet.md) |
| [Manufacturing AI 参考书](Manufacturing%20AI/manifest.csv) | 外部只读参考书章节与 PDF（UMDA / CDM / UNS / UDL / EIH / FDL 参考资料，严禁改动原文件） |
