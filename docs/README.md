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

## 架构决策、开发计划与审查文档

| 文档 | 当前状态 | 用途 |
| :--- | :--- | :--- |
| [ADR 0001：以通用系统契约模拟界定产品候选版](adr/0001-product-candidate-validation-boundary.md) | `已接受（v1.0）` | 界定产品候选版定位、Q1–Q15 产品决策，以及模拟验收与客户环境验收的边界 |
| [ADR 0002：候选版技术基线](adr/0002-candidate-technical-baseline.md) | `已接受（v1.2）` | 确定候选版 SQLite 单机存储、不引入重型中间件、单写者事务语义、统一迁移入口、备份恢复与最小权限切片 |
| [ADR 0003：第二场景决策](adr/0003-scenario-2-decision.md) | `已接受（v1.1，PC-6 已实现）` | 锁定第二场景为物料批次影响分析，记录与首场景的结构差异判据、PC-6 复用约束与实现状态 |
| [待开发功能与演进清单（Backlog）](backlog.md) | `持续维护` | 统一登记已评审暂缓实施的待开发项目、设计要点与启动前置条件（含 VSM 4.0 风格数据归属与通道流向图等） |
| [v0.9–v1.x 统一数据底座四波次升级方案与推进计划](specs/v0.9_data_foundation_upgrade_plan.md) | `已拍板定稿（Wave 1 派发中）` | 收敛 L0 共享轻量主锚点、L1 ISA-88 精简扩展、L2 专业外挂视图与四波次原子任务拆分（W1–W4） |
| [云端 GitHub 多 Agent 协同开发与审查机制](operations/github-multi-agent-workflow.md) | `试行规范（v1.0）` | 约定独立云电脑开发 Agent、GitHub 分支异步交付、并发目录锁、CI 离线门禁与 8 项审查红线 |
| [产品候选版开发计划](product-candidate-development-plan.md) | `v1.0（PC-1～PC-7 完成）` | 把 ADR 0001 的 Q1–Q15 转换为 PC-0 至 PC-7 工作包、依赖关系与验收门 |
| [CDM/UNS 制造运营平台改造开发方案](refactor-development-plan.md) | `v1.0` | 六个工作区、总体架构与第二至第八阶段长期规划（执行口径以产品候选版开发计划为准） |
| [已完成事项业务逻辑完备性与一致性审查](business-logic-consistency-review.md) | `审查记录（快照 commit 9f6c87d 前）` | 记录既有实现的一致性缺口与修复优先级，是 Q5 与 PC-1 的基线依据 |
| [PC-0 基线测试报告](baselines/PC-0-baseline.md) | `PC-0 完成（commit 637cba4）` | 记录候选版开发起点的环境、命令、逐文件测试结果与证据位置 |
| [PC-0 Q1–Q15 追踪表](baselines/PC-0-q-traceability.md) | `PC-0 完成` | ADR 0001 每项决策的当前状态、实现任务与验收证据 |
| [PC-0 缺陷优先级表](baselines/PC-0-defect-register.md) | `PC-0 完成` | DEF/TE 编号缺陷、优先级、归属工作包与关闭判据 |
| [PC-0 工作包依赖图与任务清单](baselines/PC-0-work-package-dependency.md) | `PC-0 完成` | PC-0–PC-7 依赖关系、任务拆分、外部前置与风险 |
| [PC-1 回归与门禁记录](reviews/gate-PC-1.md) | `PC-1 完成` | PC-1 缺陷关闭情况、测试结果、证据位置与门禁结论 |
| [PC-2 回归与门禁记录](reviews/gate-PC-2.md) | `PC-2 完成` | 独立模拟器、故障注入、EMQX 接入、契约测试集/报告与客户环境配置入口的交付核对、测试结果与门禁结论 |
| [PC-3 回归与门禁记录](reviews/gate-PC-3.md) | `PC-3 完成` | 数据集幂等与同步游标、错误分类与对账、映射校验/执行/权威边界、接入即分析只读候选与模拟器 REST 连接器的交付核对、测试结果与门禁结论 |
| [PC-4 回归与门禁记录](reviews/gate-PC-4.md) | `PC-4 完成` | 可配置单件制造闭环、故障路径与续传、源修订隔离、单件制造履历与形成凭据、ADR 0003 场景决策的交付核对、测试结果与门禁结论 |
| [PC-5 回归与门禁记录](reviews/gate-PC-5.md) | `PC-5 完成` | 每客户独立部署配置、干净安装/升级/重复安装与降级保护、角色授权扩展与越权测试、凭据加密保护、健康检查与结构化日志、备份恢复演练的交付核对、测试结果与门禁结论 |
| [PC-6 回归与门禁记录](reviews/gate-PC-6.md) | `PC-6 完成` | 物料批次影响分析第二场景配置与状态/字段映射、反向影响闭包与批次数量平衡、缺口报告与围堵阻断、事件驱动重算与场景隔离的全量回归、复用边界核对与门禁结论 |
| [PC-7 回归与门禁记录](reviews/gate-PC-7.md) | `PC-7 完成（产品候选版 0.2.0）` | Q1–Q15 逐项总评审、缺陷关闭与豁免、两场景/契约/部署安全回归、分级验证状态接口与 UI、版本化部署包与交付物核对、门禁结论 |
| [测试与缺陷报告](reviews/test-and-defect-report.md) | `PC-7 完成` | 候选版 0.2.0 测试汇总（非 Docker 76 + Docker 5 = 81/81，契约 13/13）、缺陷关闭/豁免与证据完整性 |
| [产品候选版 0.2.0 发布说明](releases/product-candidate-0.2.0.md) | `候选版发布（模拟契约已验证）` | 候选版范围、版本化部署包与校验、配置示例、安装命令、交付文档与边界声明 |
| [分级验证状态报告 0.2.0](releases/validation-status-0.2.0.md) | `模拟契约已验证` | Q14 三级验证状态、环境、两场景/协议/用例与证据清单，明确客户环境与现场验收未执行 |
| [已知限制与豁免记录](releases/known-limitations.md) | `PC-7 豁免记录` | DEF-016～DEF-018 豁免理由与候选版边界、运维/部署/验证/UI 等已知限制 |
| [独立部署与运维手册](operations/deployment-operations.md) | `PC-5 完成（PC-7 候选版交付）` | 独立部署目录、安装升级站点切换、凭据保护与角色表、健康检查/日志、备份恢复演练与已知限制 |
| [模拟器使用说明](operations/simulator-usage.md) | `PC-7 交付文档` | 模拟器启动/样例/重置/故障注入/第二场景样例与契约测试运行方式 |
| [备份与恢复手册](operations/backup-recovery.md) | `PC-7 交付文档` | 部署级备份内容、备份/恢复命令、恢复后验证、演练步骤与失败码处理 |
| [客户接入与验收清单](operations/customer-integration-acceptance-checklist.md) | `PC-7 交付文档（模板）` | 客户测试环境准入、部署安全、契约测试、数据语义、业务演练、容量/恢复/FAT/SAT 与结论模板 |
| [多库脏数据沙盘验证对照表](operations/dirty-sandbox-verification-checklist.md) | `可累加执行清单（v0.7）` | 面向业务与验证人员的并排对照表：业务目的、PowerShell 指令、预期结果、状态记录与后续待累加扩展区 |
| [v0.7 脏数据沙盘验证与交流改动清单](reviews/v0.7-validation-action-items.md) | `待复核与实施` | 记录已本地修复的 6 个文件与待开发者实施的 4 项改进（信任锚点、发布包排除、未裁决快照、极端脏数据） |
| [通用外部系统模拟器与连接器契约 v1](specs/simulator-contract-v1.md) | `v1.0 冻结（PC-2 已实施）` | 连接器插件协议、模拟器 REST/MQTT 契约、故障注入、仿真来源标记与契约测试映射 |

## 商业与交付规划文档

| 文档 | 当前状态 | 用途 |
| :--- | :--- | :--- |
| [UMDA 产品目录（一页总览）](product-catalog.md) | `v0.1 草案` | 面向底层 UDMA 建设的 5 大产品包、三层复用报价边界与分波次节奏 |
| [UMDA 底层建设技术方案骨架](technical-proposal-outline.md) | `v0.1 草案` | 售前交流与招投标技术方案 8 章骨架、验收指标与边界声明 |

## 子目录索引

| 子目录 | 存放内容 |
| :--- | :--- |
| [架构决策记录（ADR）目录](adr/README.md) | 已接受的架构与产品决策（[ADR 0001：以通用系统契约模拟界定产品候选版](adr/0001-product-candidate-validation-boundary.md)、[ADR 0002：候选版技术基线](adr/0002-candidate-technical-baseline.md)、[ADR 0003：第二场景决策](adr/0003-scenario-2-decision.md)） |
| [基线报告目录](baselines/PC-0-baseline.md) | 各工作包基线的测试与环境记录（当前：[PC-0 基线测试报告](baselines/PC-0-baseline.md)、[Q1–Q15 追踪表](baselines/PC-0-q-traceability.md)、[缺陷优先级表](baselines/PC-0-defect-register.md)、[工作包依赖图](baselines/PC-0-work-package-dependency.md)） |
| [专项开发规格目录](specs/README.md) | 各阶段专项规格书（[Phase 1 核心规格](specs/v0.1_phase1_core_spec.md)、[Phase 2 控制面与工作台规格](specs/v0.2_phase2_control_plane_spec.md)、[模拟器与连接器契约 v1](specs/simulator-contract-v1.md)、[v0.4 单件 3D 履历与质量报告自动出图设计](specs/v0.4_visual_trace_and_quality_report_spec.md)、[v0.5 候选版界面补齐与前端接入设计](specs/v0.5_candidate_ui_alignment_spec.md)） |
| [候选版发布与验证目录](releases/product-candidate-0.2.0.md) | 产品候选版发布说明、分级验证状态报告与已知限制/豁免（当前：[0.2.0 发布说明](releases/product-candidate-0.2.0.md)、[验证状态报告](releases/validation-status-0.2.0.md)、[已知限制](releases/known-limitations.md)） |
| [验收证据目录](evidence/) | 各工作包门禁对应的原始测试输出（当前：`docs/evidence/PC-0/`、`docs/evidence/PC-1/`、`docs/evidence/PC-2/`、`docs/evidence/PC-3/`、`docs/evidence/PC-4/`、`docs/evidence/PC-5/`、`docs/evidence/PC-6/`、`docs/evidence/PC-7/`） |
| [标准参考目录](standards/README.md) | ISA-95/IEC 62264、ISA-88/PackML、MQTT 5.0、Sparkplug 3.0、OPC UA、CloudEvents 1.0、AAS、DTDL、EPCIS 口径摘录，以及 [DIAMOND 参考映射与 Simio 仿真导出最小字段清单](standards/diamond-reference-mapping.md) |
| [专项开发规格目录](specs/README.md) | 各阶段专项规格书（[Phase 1 核心规格](specs/v0.1_phase1_core_spec.md)、[Phase 2 控制面与工作台规格](specs/v0.2_phase2_control_plane_spec.md)） |
| [核查与审计记录目录](audits/README.md) | 阶段核查记录（[Phase 0 纪要](audits/phase0_check.md)、[Phase 1 报告](audits/phase1_check.md)、[Phase 2 报告](audits/phase2_check.md)）与 [Pilot 业务确权评审表](reviews/pilot_business_review_sheet.md) |
| [Manufacturing AI 参考书](Manufacturing%20AI/manifest.csv) | 外部只读参考书章节与 PDF（UMDA / CDM / UNS / UDL / EIH / FDL 参考资料，严禁改动原文件） |
