# CDM_UNS 项目规则

> 本文件在 AI 助手于本项目下工作时自动加载（单文件上限 24KB），请保持精炼。

## 1. 项目简介
- 项目名称：CDM_UNS
- 项目目标：面向复杂离散制造构建统一的规范数据模型（CDM）与统一命名空间（UNS）架构基线及最小可运行参考实现，贯通「工程定义与配置 → 生产计划与工单采用 → 现场执行与设备采集 → 质量检验与实装追溯」。
- 来源继承与融合原则：本仓库以 `C:\Users\吴一帆\Documents\工厂数字化` 的历史成果为设计参考库（不直接搬运过程快照），采用 9–10 月沉淀的四层架构（核心层 / 专题包 / 现场配置 / 适配器）与 UNS Topic v0.3 作为技术底座，吸纳 7 月卫星 AIT Ontology 的制造执行与质量追溯对象/业务事件语义，借鉴 6 月开源 Demo 的 EMQX + IoTDB 本地验证底座，并吸收 `docs/Manufacturing AI/` 中 UMDA（CDM/UNS/UDL/EIH/FDL）、源头数据契约与 ISA-88/95 6W 互补分工原则。
- 当前阶段：`v0.1 草案（待确认首期范围）`，处于基线文档建库与范围拍板前夕，尚未部署生产 Broker 或接入真实 MES/PLM/OPC UA 系统。

## 2. 目录结构约定
```text
CDM_UNS/
├── GEMINI.md              # 本文件：AI 必读的项目规则（唯一编辑源）
├── CLAUDE.md              # Claude Code 入口（通过 @GEMINI.md 同步）
├── .gitignore             # 缓存、环境与输出忽略规则
├── .agents/
│   └── skills/            # 项目专用技能（<skill-name>/SKILL.md + references/ + scripts/）
├── docs/                  # 公共文档
│   ├── README.md          # 公共文档总导航
│   ├── solution-design.md # 总体方案设计（v0.1 草案）
│   ├── glossary.md        # 专业术语、缩写与口径统一辞典（v0.2，唯一术语口径）
│   ├── data-dictionary.md # CDM 数据字典与规范关系索引（v0.1 草案）
│   ├── uns-topic-spec.md  # UNS Topic 命名空间、消息契约与可靠性规范（v0.1 草案）
│   ├── phase-roadmap.md   # 分期建设路线与阶段门验收清单（v0.1 草案）
│   ├── standards/         # 行业标准参考摘录与映射边界
│   ├── specs/             # 后续各阶段/波次专项开发规格书（v0.x_<topic>_spec.md）
│   ├── audits/            # 阶段核查、离线校验与架构统一性审计记录
│   └── Manufacturing AI/  # UMDA 参考书（PDF 与 Markdown，只读参考，严禁修改）
├── data/                  # 公共输入数据、现场配置模板与 Golden Data 样例（只读基线）
├── assets/                # 架构图矢量源文件（SVG 主源）、导出位图（PNG）与静态模板
└── output/                # 校验报告、生成物与运行输出（内容不入库，仅保留 README）
```

## 3. 公共资料存放位置与文档索引
| 类型 | 路径 | 说明 |
| :--- | :--- | :--- |
| 业务/架构/规范文档 | `docs/` | 总体方案、术语表、数据字典、UNS 契约与路线图 |
| 标准参考与映射边界 | `docs/standards/` | ISA-95、ISA-88/PackML、MQTT 5.0、Sparkplug 3.0、OPC UA、CloudEvents 1.0、AAS、DTDL、EPCIS 口径摘录 |
| 专项开发规格 | `docs/specs/` | 分波次/专题包开发规格书（按需新增） |
| 审计与核查记录 | `docs/audits/` | 阶段门核查、离线契约检查与架构一致性报告 |
| 只读参考书资料 | `docs/Manufacturing AI/` | UMDA 参考书原稿（只读，不改动） |
| 公共数据与配置样例 | `data/` | 现场配置模板、Golden Data、正反例输入样本 |
| 架构图与静态模板 | `assets/` | SVG 为唯一编辑源，按需导出 PNG |
| AI 按需查阅的大型参考资料 | `.agents/skills/<技能名>/references/` | 大体积说明与操作手册，不直接堆入 `GEMINI.md` |
| 校验与运行生成物 | `output/` | 运行产物与机器报告 |

核心文档索引：
- 总体方案设计：`docs/solution-design.md`（v0.1 草案，含四层架构、历史继承剥离对照、首期范围建议与最小技术栈）
- 术语与缩写辞典：`docs/glossary.md`（v0.2，汇入全量专业名词与 A–Z 缩写解释、UMDA/标准/安全/AI 术语与禁用词）
- CDM 数据字典：`docs/data-dictionary.md`（v0.1 草案，含通用元数据、首期 4 域 16 个核心对象与规范关系规则）
- UNS Topic 规范：`docs/uns-topic-spec.md`（v0.1 草案，含三类命名空间、8 类运行 `dataClass` 与 T01–T10 可靠性矩阵）
- 分期路线与阶段门：`docs/phase-roadmap.md`（v0.1 草案，Phase 0–3 目标、交付物、门禁与非目标）

## 4. 核心治理红线与术语约束
1. **唯一术语口径**：所有文档、Schema 与代码命名严格遵守 `docs/glossary.md`，禁止混用已废止或口径冲突的旧表达。
2. **路由与权威源分离**：UNS Topic 只承担路由与事件分发，不替代工程账本、MES/PLM/QMS 权威事实库及历史时序存储；Broker 留存不作为长期历史权威。
3. **统一对象身份**：规范对象引用强制采用 `kind + id + revision`；外部专业版本或供应商版本独立保存为 `externalVersion`，禁止静默把 `version` 当作 `revision` 或使用 `latest` 等动态别名。
4. **来源与仿真隔离**：`synthetic_demo` 与 `simulation` 数据不得发布为 `approved` 生产事实或基线批准事实；`demo`/`test`/`prod`/`vc`/`sim` 必须严格环境隔离。
5. **命名空间前缀隔离**：本项目定义的工程事件、业务事件与运行数据 Topic 均把 `{environment}` 放在第一段；Eclipse Sparkplug 原生路径（`spBv1.0/...`）保持原生规范结构，不前置环境段，改由独立 Broker/桥接边界隔离。

## 5. 工作规范
- 所有文档、说明与代码注释默认使用**中文**编写，采用平实克制的技术表达。
- 修改任何既有文件前先阅读相关上下文，保持现有格式与口径一致；不得改动 `C:\Users\吴一帆\Documents\工厂数字化`、`docs/Manufacturing AI/` 与其他参考项目的原文件。
- 不得删除或覆盖 `data/` 中的原始基线样本；所有生成结果、报告与运行临时产物统一写入 `output/`。
- **界面文案中文化**：`control_plane/static/` 所有界面文案（表头、按钮、状态、提示）一律使用中文，对照见 `docs/glossary.md` §8（如 Receiving→接收中、Stale→断流、No Data→无数据）；机器枚举值、字段名、Schema、Topic、错误码保持英文原值，仅在展示层映射为中文；前端术语集中在 `control_plane/static/i18n.js` 的 `I18N_ZH`，不得散写英文。连接状态不得使用「已连通 / Connected」（本项目不连真实设备）。
- **业务人话默认视图与技术分层**：面向业务人员的页面、图谱标签、侧边抽屉与规则解释默认采用去程序化中文业务表达，英文字段、接口路由、错误码、代码落点与原始 JSON 收入「查看技术细节」折叠区或工程视角；修改 `control_plane/` 页面、治理目录或 `i18n.js` 前须先阅读并严格执行项目技能 `.agents/skills/business-friendly-ui/SKILL.md`。
- 重要变更完成后，简要列出修改或新增的文件及原因。
- 严格校准验证范围：区分「设计草案」「离线结构/Schema 校验」「本地容器闭环实测」与「现场系统联调」，未经实际运行验证不得宣称运行通过或业务已确权。

## 6. 技能使用
- 项目专用技能存放于 `.agents/skills/<技能名>/SKILL.md`；执行与技能匹配的任务前，须先阅读对应 `SKILL.md`。
- 大篇幅标准文本、导入指南与辅助脚本放入对应技能的 `references/` 或 `scripts/`，保持 `SKILL.md` 与 `GEMINI.md` 精炼。

## 7. 校验与启动命令（Phase 1–2 已实装）
- 离线契约与双环境配置全量校验：`.venv\Scripts\python.exe scripts\validate_contracts.py`（输出 `output/contract_validation_report.json`）
- 离线单元与 Phase 2 控制面/工作台测试：`.venv\Scripts\python.exe -m pytest tests -m "not integration" -v`；前端 JS 语法检查：`node --check control_plane\static\app.js`
- 启动本地验证容器栈（EMQX 5.8 + Apache IoTDB 1.3.3）：`docker compose up -d`
- 本地容器 T01–T10 集成测试与实跑报告：`.venv\Scripts\python.exe -m pytest tests -m integration -v`；`.venv\Scripts\python.exe scripts\run_local_e2e.py`（输出 `output/phase1_e2e_report.json`）
- 启动 Phase 2 轻量配置运维控制面与试点防错工作台（本地 `127.0.0.1:8092`）：`.venv\Scripts\python.exe scripts\run_control_plane.py`（注意：需由用户浏览器打开时须在沙箱外运行）
