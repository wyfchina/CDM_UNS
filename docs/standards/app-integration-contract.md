# 专业应用通用接入规范（R1–R6）

| 项目 | 内容 |
| --- | --- |
| 文档状态 | v1.0（2026-12-29 建立，对应 `BL-006` Phase 1） |
| 适用范围 | `VSMTool`、`Layout`、`Anylo`、`DFactory` 及后续所有新接入 `CDM_UNS` 底座的专业应用 |
| 关联规格 | [v1.0 专业应用通用接入规范与跨工具边界适配专项规格](../specs/v1.0_app_integration_contract_spec.md) |
| 核心依赖 | 独立包 `packages/sc_cdm_core`（`sc-cdm-core` v0.3.0，仅依赖 `jsonschema>=4.20,<5.0`） |

---

## 业务视角：为什么需要统一接入规范

在复杂制造数字化体系中，价值流分析、工厂布局、物流仿真、产线排产仿真以及后续新增的专业软件，各自解决不同业务问题，内部数据结构和计算引擎差异很大。如果每两套工具之间都单独拉一条点对点连线，新增一套软件就要改遍周围所有软件，最终必然变成难以维护的网状耦合。

本规范把所有应用对接 `CDM_UNS` 的方式统一为「**内部不动、边界对齐**」：

- 各专业软件继续保留自己原有的数据库、计算逻辑和界面，不做推倒重构；
- 每套软件只在自己仓库的独立边界适配目录（如 `integrations/cdm_uns/`）内按同一套六条硬规则（R1–R6）完成主档消费、实绩校准读取、编号映射与防渗漏安检；
- 中心底座无需针对每套新软件反复改动核心主档模型；未来再接第 5 套、第 6 套专业应用，只需声明交互模式、套用标准任务单并通过 6 项统一准入门禁即可进场。

---

## 工程视角：六条通用接入硬规则（R1–R6）

### R1：单一契约依赖

1. 外部应用仅允许依赖两类公共契约：
   - 独立打包的 `sc-cdm-core` wheel（`>=0.3.0`，零消息中间件、零数据库、零 Web 框架依赖）；
   - `CDM_UNS` 对外暴露的 HTTP 只读/受控接口。
2. **禁止行为**：
   - 严禁直连 `CDM_UNS` 的 SQLite 账本文件或任何内部存储表；
   - 严禁导入 `CDM_UNS` 仓库内部的 `core/`、`ledger/`、`control_plane/`、`adapters/` 模块。
3. 所有适配代码统一收拢在应用仓库的独立边界目录（推荐 `integrations/cdm_uns/`），不得散落写入核心计算引擎或数据库迁移文件。

### R2：四类交互模式按需声明

应用接入前必须显式声明自己扮演的一个或多个交互角色，未声明的模式不得越权调用：

| 交互模式 | 业务语义 | 标准接口 / 写入通道 | 强制约束 |
| :--- | :--- | :--- | :--- |
| **模式 A：消费主档** | 拉取冻结的工厂主锚点快照（站点、工位角色、物料、BOM、工艺路线、工序、班次日历、工单等） | `GET /api/v1/anchor-bundle` + 本地离线验签 | 默认 `allowNonProduction=false`；导入前必须校验 `hashReceipt` 与 Schema |
| **模式 B：消费实绩** | 拉取指定时间窗口内的实测节拍、换型、良率、故障间隔/修复统计（FDL 校准包） | `GET /api/v1/fdl/calibration` | 只读查询，不修改现场原始记录；注意 `operationDefId` 过滤时保留设备级换型桶（`operationDefId=None`） |
| **模式 C：主档贡献** | 作为某类主锚点指定字段组的权威来源，向底座提交候选片段 | 在 `profiles/authority/authority-matrix.example.json`（或现场矩阵）注册字段组，经多源拼装受控入账 | 禁止绕过拼装与冲突仲裁直写正式表；必须显式声明来源系统与可信级别 |
| **模式 D：仿真 / 建议回流** | 将布局方案、仿真预测、排产建议或假设推演写回给下游审阅 | 产出物强制标记 `dataOrigin="simulation"` 与 `authorityStatus="candidate_not_approved"`（或写入后续 FDL 建议端点） | 严禁以 `production` 或 `approved` 标签直接写入正式生产账本 |

**现有四套专业工具与未来新应用的模式映射**：

| 应用 | 模式 A（消费主档） | 模式 B（消费实绩） | 模式 C（主档贡献） | 模式 D（仿真/建议回流） | 说明 |
| :--- | :---: | :---: | :---: | :---: | :--- |
| `VSMTool` | 是 | 是 | 按需 | 是 | 导出类主锚点与 `vsm_canvas`/`vsm4_info`/`field_evidence` 视图；读取 FDL 校准实测节拍与停机 |
| `Layout` | 是 | 否（按需） | 否 | 是 | 导入冻结主档；将 `plannedVolumePerPeriod` 与 `periodUnit` 严格剥离到 `planning_scenario` 视图与未批准假设 |
| `Anylo` | 是 | 是 | 否 | 是 | 拉取冻结主档与 FDL 分布参数；仿真输出强制标 `dataOrigin="simulation"` |
| `DFactory` | 是 | 是 | 否 | 是 | 拉取冻结主档与 FDL 校准统计；排产/推演结果与正式生产数据严格隔离 |
| 未来新应用 | 按需 | 按需 | 按需 | 按需 | 按本表声明角色，套用下方标准任务单模板进场 |

### R3：外部编号映射隔离

1. 应用内部主键与 `CDM_UNS` 规范对象引用之间，必须通过 `ExternalIdMap` 完成双向映射：
   - 外部键三元组：`(externalSystem, externalId, externalVersion?)`；
   - 内部目标引用：`targetRef = {kind, id, revision}`；
   - 状态枚举：`status ∈ {"ACTIVE", "DEPRECATED"}`。
2. **版本隔离硬规则**：
   - 当提供非空 `externalVersion` 时，**必须**同时提供非空 `mappingRef`，防止把外部软件版本或供应商版本误当作规范对象的 `revision`；
   - 同一外部键三元组指向不同 `targetRef` 时必须报冲突（`E_EXTERNAL_ID_MAP_CONFLICT`）并拒绝覆盖。
3. **动态别名禁用**：任何交换报文、映射记录或校验参数中的 `revision` 均严禁使用 `latest`、`current`、`head`、`active`、`default`、`draft`（不区分大小写）等动态别名。

### R4：专业视图与假设白名单

1. 主锚点对象只允许保留 `sc-cdm-core` 对应 Schema 声明的字段，严禁夹带工具专有前缀（如 `canvas_`、`svg_`、`dxf_`、`vsm_`、`simio_`、`anylogic_`、`planning_`、`scenario_`、`conceptual_`、`draft_` 等）或他域权威属性（如 `engineeringUnit`、`calibrationStatus`、`lowerLimit`、`upperLimit` 等）。
2. 工具专有字段必须拆分到独立视图文件，仅通过 `targetRef` 单向引用主锚点；未冻结的规划情景参数（如 `plannedVolumePerPeriod`、`periodUnit`、需求倍率等）必须放入 `planning_scenario` 视图或 `assumptions` 列表，且显式标注 `authorityStatus="candidate_not_approved"`。
3. **已登记 `viewDomain` 白名单（`sc-cdm-core` v0.3.0）**：

| `viewDomain` | 对应回执哈希键 | 允许前缀 | 典型归属工具 / 领域 |
| :--- | :--- | :--- | :--- |
| `network_gis_cost` | `networkCostViewSha256` | `canvas_`, `svg_`, `dxf_`, `wmf_`, `pos_`, `color_` | 网络选址与 GIS 成本视图 |
| `layout_2d` | `layout2dViewSha256` | `canvas_`, `svg_`, `dxf_`, `wmf_`, `pos_`, `heatmap_`, `color_` | `Layout` 二维布局几何 |
| `heatmap_viz` | `heatmapVizSha256` | `heatmap_`, `canvas_`, `svg_`, `pos_`, `color_` | 热力图与可视化叠加 |
| `solver_opt` | `solverOptSha256` | `solver_`, `pareto_`, `canvas_`, `color_` | 运筹求解与帕累托结果 |
| `planning_scenario` | `planningScenarioSha256` | `planning_`, `scenario_`, `solver_`, `pareto_`, `conceptual_`, `draft_` | 计划情景与需求预测参数（如 `plannedVolumePerPeriod`） |
| `vsm_canvas` | `vsmCanvasSha256` | `vsm_`, `vsm4_`, `canvas_`, `svg_`, `pos_`, `color_` | `VSMTool` 价值流画布布局 |
| `vsm4_info` | `vsm4InfoSha256` | `vsm4_`, `vsm_`, `canvas_`, `svg_`, `color_` | `VSMTool` VSM 4.0 信息流视图 |
| `field_evidence` | `fieldEvidenceSha256` | `pos_`, `canvas_`, `svg_`, `color_` | 现场观察与实测取证视图 |
| `des_schedule_control` | `desScheduleControlSha256` | `simio_`, `plantsim_`, `anylogic_`, `alx_`, `solver_`, `pareto_`, `canvas_`, `color_` | `Anylo` / `DFactory` / Simio 离散仿真与控制视图 |
| `vc_3d` | `vc3dSha256` | `vc_`, `blender_`, `gltf_`, `usd_`, `color_`, `pos_` | 三维产线 / 虚拟调试场景 |
| `io_uns` | `ioUnsSha256` | `plc_`, `opcua_`, `mqtt_`, `color_` | OT / UNS 点位通道视图 |
| `ot_binding_quality` | `otBindingQualitySha256` | `plc_`, `opcua_`, `mqtt_`, `pos_`, `color_` | 测点绑定与质量附加视图 |

4. 导出或接收任意交换包前，必须通过四项安检：`validate_anchor_bundle`、`scan_anchor_leakage`、`scan_domain_view_leakage`、`scan_assumptions`（可统一调用 `sc_cdm_core.verify_anchor_bundle_local()`）。

### R5：分视图哈希回执

1. 每次导入、导出或计算回执必须携带 `sc_cdm_core.build_hash_receipt()` 生成的摘要结构：
   - `hashSpecVersion`：固定为 `"sc-cdm-canonical-json/v1"`；
   - `canonicalization`：固定为 `"json-utf8-sort-keys-compact"`；
   - `inputHashes`：包含 `anchorSha256`，并按实际携带内容分别记录 `assumptionsSha256` 与各 `<viewDomain>Sha256`。
2. 禁止用原始文件字节 SHA-256 冒充规范 JSON 摘要，以免不同操作系统换行符或键序差异导致回执无法互验。
3. 局部变更原则：只改动某个专业视图或规划假设时，仅对应视图/假设的哈希变化，`anchorSha256` 与其余视图哈希必须严格保持不变。

### R6：统一 6 项准入验收门禁（G1–G6）

任何应用在合并 `CDM_UNS` 接入 PR 前，必须逐项通过以下 6 项门禁（其中 G2–G5 可直接调用 `sc_cdm_core.run_app_integration_gates()` 辅助验真）：

| 门禁 | 检验内容 | 通过判据 |
| :--- | :--- | :--- |
| **G1** | 目录与依赖隔离 | 适配代码全部位于 `integrations/cdm_uns/`（或独立等效目录）；应用原有内部库表与核心引擎零破坏；不依赖 `CDM_UNS` 内部 `core/` / `ledger/` 模块 |
| **G2** | 篡改指纹拦截 | 导入任意篡改过内容的 `AnchorBundle`，本地验签与远端 `/api/v1/anchor-bundle/verify` 均判定失败并报哈希不匹配 |
| **G3** | 映射冲突与别名拦截 | `ExternalIdMap` 同键异目标必拒；`latest`/`current` 等动态别名必拒；含 `externalVersion` 缺 `mappingRef` 必拒 |
| **G4** | 主锚点防渗漏拦截 | 向主锚点注入本工具专属字段或规划假设字段（如 `plannedVolumePerPeriod`），导出/导入安检必拒 |
| **G5** | 分视图哈希独立性 | 仅修改本工具专属视图或规划假设时，`anchorSha256` 与其他无关视图哈希严格不变，仅目标视图哈希变化 |
| **G6** | 来源与确权隔离 | 默认拒绝非生产数据混入生产导出；仿真/推演输出强制带 `dataOrigin="simulation"` 且不得标为 `approved` 生产事实 |

---

## 新应用注册 `viewDomain` 变更清单

新应用进场时，优先复用上方表格中已有的 `viewDomain`。仅当确有新的专有字段前缀或独立哈希失效域时，才在 `CDM_UNS` 仓库提交一次轻量变更（无需修改 16 个核心对象 Schema）：

1. `packages/sc_cdm_core/linter.py`：在 `ALLOWED_VIEW_DOMAINS` 与 `VIEW_DOMAIN_ALLOWED_PREFIXES` 登记新域名与允许前缀；必要时将新工具专属前缀补入 `ANCHOR_FORBIDDEN_KEY_PREFIXES`；
2. `packages/sc_cdm_core/views.py`：在 `DOMAIN_VIEW_HASH_KEYS` 显式登记 `<domain> -> <camelKey>Sha256`；
3. `tests/test_sc_cdm_core_linter.py`（及 `tests/test_sc_cdm_core_client.py`）：补充新域名的正反例与防串味测试；
4. 本文档 `docs/standards/app-integration-contract.md`：更新 R4 白名单表与 R2 模式映射表，并同步升级 `sc-cdm-core` 补丁/次版本号。

---

## 跨仓应用接入任务单标准模板

派发 `VSMTool`、`Layout`、`Anylo`、`DFactory` 或未来任意新应用的接入任务时，可直接复制以下模板填表使用：

```markdown
# 任务单：<APP>-CDM-<NN> <应用名> 接入 CDM_UNS 统一底座

- 目标仓库：<repo-url>
- 目标分支：`agent/cdm-uns-adapter-<slug>`
- 依赖契约：`sc-cdm-core >= 0.3.0`（wheel）+ `CDM_UNS` HTTP 只读 API
- 声明交互模式（R2）：[ ] 模式 A 消费主档 / [ ] 模式 B 消费实绩 / [ ] 模式 C 主档贡献 / [ ] 模式 D 仿真建议回流
- 使用 `viewDomain`（R4）：`<view-domain-1>`, `<view-domain-2>`
- 允许修改路径（Owned Paths）：
  - `integrations/cdm_uns/**`
  - `tests/test_cdm_uns_adapter.py`
  - `docs/reviews/handoffs/<APP>-CDM-<NN>-handoff.md`
- 禁止修改路径：应用既有核心计算引擎、现有数据库表结构迁移、既有业务回归测试

## 一、业务目标
（说明本应用通过标准接口消费或输出哪些业务单据/统计，保留哪些原有工作流不变）

## 二、领域语义映射清单
- `ExternalIdMap` 命名空间：`externalSystem="<APP>"`
- 内部对象 → 共享主锚点映射表（注明 `externalVersion` 与 `mappingRef` 来源）
- 剥离到专业视图 / `assumptions` 的专有或未冻结字段清单

## 三、R1–R6 准入验收门禁（必测）
- [ ] G1：独立目录与依赖隔离（AST 检查零越界导入，既有回归零退化）
- [ ] G2：篡改 `AnchorBundle` 哈希必拒
- [ ] G3：`ExternalIdMap` 冲突、动态别名、缺 `mappingRef` 必拒
- [ ] G4：主锚点注入专属字段必拒
- [ ] G5：仅改本应用视图/假设时 `anchorSha256` 严格不变
- [ ] G6：非生产来源/确权标签隔离合规

## 四、交接输出
- 新增 `docs/reviews/handoffs/<APP>-CDM-<NN>-handoff.md`，推送分支并发起 PR，附全部测试命令实测摘要。
```
