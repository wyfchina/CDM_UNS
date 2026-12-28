# 交接包：W2-04

- 分支：`agent/w2-04-packml17-and-process-batch`
- 基准提交：`c71f77731b394501016fe92010300198a8b7ebff`（`origin/main`，包含 W2-01～W2-03 合并 `b50249e` 与任务单派发）→ 实现与测试提交：`2cfc3ea4314e44379e4096593239d38712d1db5f`（本交接包随后以独立文档提交入库，分支最终 HEAD 以推送回报为准）
- 实际改动文件列表（除下述 1 个必要门禁适配文件外，均严格位于 Owned Paths）：
  - `profiles/schemas/runtime/state.schema.json`（PackML 扩展为 17 态，新增可选 `unitMode` / `stateReasonCode` / `stateReasonText`；保持 10 项必需字段与 `additionalProperties: false` 不变）
  - `profiles/schemas/extensions/isa88/ProcessBatch.schema.json`（新增整炉/整槽批处理扩展 Schema，未在 `objects/` 新增第 17 个对象）
  - `profiles/schemas/objects/PhysicalAsset.schema.json`（将顶层 `isa88Level` / `parentAssetRef` 移回 `allOf[1].properties`）
  - `profiles/schemas/objects/OperationDefinition.schema.json`（删除 `$defs.OperationPhaseExtensions` 空壳与第 3 个 `allOf` 分支，将 `phases` 合并回 `allOf[1].properties`）
  - `profiles/schemas/objects/OperationExecution.schema.json`（删除 `$defs.PhaseExecutionExtensions` 空壳与第 3 个 `allOf` 分支，将 `phaseExecutions` 合并回 `allOf[1].properties`）
  - `profiles/canonical_relations.json`（`EXECUTION_USES_PROGRAM_PACKAGE` 转正并修正端点为 `OperationExecution -> ProgramPackage`；新增 4 条 approved 关系 `ASSET_CONTAINS_SUBASSET`、`EXECUTION_USES_CONTROL_RECIPE`、`BATCH_CONTAINS_PRODUCT_SN`、`BATCH_USES_CONTROL_RECIPE`）
  - `core/errors.py`（Wave 2 共 23 个错误码集中定义：W2-01 4 个、W2-02 5 个、W2-03 8 个、W2-04 6 个）
  - `core/asset_hierarchy.py`（4 个错误码改为从 `core.errors` 导入并保持同名导出）
  - `core/phase_rules.py`（5 个错误码改为从 `core.errors` 导入并保持同名导出；`validate_phase_executions` 收紧 `sequenceNo` 拒绝 `float` 与 `bool`）
  - `core/recipe_rules.py`（8 个错误码改为从 `core.errors` 导入并保持同名导出）
  - `core/batch_rules.py`（新增：`PACKML_17_STATES`、`PACKML_ABNORMAL_STATES`、`UNIT_MODES`、`validate_process_batch()`、`validate_packml_state_frame()`、`is_abnormal_packml_state()`）
  - `control_plane/governance_catalog.py`（`RELATION_VERB_ZH` 更新 `EXECUTION_USES_PROGRAM_PACKAGE` 并新增 4 条关系中文动词；`FIELD_ZH_DOCS` 新增 `isa88Level`、`parentAssetRef`、`phases`、`phaseExecutions` 中文栏目名与说明）
  - `control_plane/static/i18n.js`（`I18N_ZH.assemblyError` 补充全部 23 个错误码的纯中文业务说明）
  - `tests/test_core_rules.py`（`E_REL_NOT_APPROVED_FOR_OFFICIAL_WRITE` 用例改为深拷贝注册表注入显式 `pendingReview` 候选关系）
  - `tests/test_isa88_asset_tree.py`（同步 `PhysicalAsset` 字段移入 `allOf[1].properties` 的断言，并同步 `core/asset_hierarchy.py` 新增 `core.errors` 合法导入的隔离断言）
  - `tests/test_isa88_batch_packml.py`（新增 7 条测试：PackML 17 态与模式/原因码、ProcessBatch 自动加载与核心对象数量、批处理规则正反例、23 错误码收口与 i18n 覆盖、工步顺序号拒绝浮点/布尔、关系与治理目录及临时包装清理、单件机加→整炉热处理→拆回单件总装+子模块故障停机端到端闭环）
  - `docs/reviews/handoffs/W2-04-handoff.md`（新增，本交接包）
  - `scripts/validate_contracts.py`（**唯一超出 Owned Paths 的必要门禁适配**：只读 `data/golden/negative/negative_cases.json` 中 `REL_pending_review_official_write` 反例仍绑定已转正的 `EXECUTION_USES_PROGRAM_PACKAGE`，按任务对 `tests/test_core_rules.py` 同一口径，仅对该 pending 负例在深拷贝注册表中临时注入 `pendingReview` 后校验门禁；未修改 `data/` 只读基线，未弱化未审批阻断逻辑）
- 需主审集中收口的共享文件变更：已完成单写锁收口（`profiles/canonical_relations.json`、`core/errors.py`、`control_plane/static/i18n.js`）；未触碰 `docs/README.md` / `docs/specs/README.md`。请主审复核 `scripts/validate_contracts.py` 的 1 处必要适配是否可接受或指示改为只读反例的等价收口方式。

## 自检结果

| 命令 | 环境（Linux/Windows、有无 Docker/浏览器） | 状态（PASS/FAIL/未执行） | 结果摘要 |
| --- | --- | --- | --- |
| `.venv/bin/python scripts/validate_contracts.py` | Linux 云电脑 `vm`（无 Docker，无浏览器） | PASS | `overall_passed=True`，9/9 项全部 PASS（含 `core_dependency_isolation`、`json_schema_registry`、`object_schema_top_level_seal`、`negative_golden_interceptions`） |
| `.venv/bin/python -m pytest tests/test_isa88_asset_tree.py tests/test_isa88_phases.py tests/test_isa88_recipes.py tests/test_isa88_batch_packml.py tests/test_core_rules.py tests/test_governance_studio.py -q -o addopts=""` | Linux 云电脑 `vm`（无 Docker，无浏览器） | PASS | 95 passed，耗时 3.31s |
| `env -u http_proxy -u https_proxy -u all_proxy -u no_proxy .venv/bin/python -m pytest tests --ignore=tests/e2e -m "not integration and not e2e" -q -o addopts=""` | Linux 云电脑 `vm`（无 Docker，无浏览器） | PASS | 433 passed，5 deselected，1 warning（`fastapi.testclient` 的 StarletteDeprecationWarning），耗时 121.19s；相对 W2-01 基线 355 passed 新增 W2-02/W2-03/W2-04 等测试并零退化 |
| 直接执行必跑命令 `.venv/bin/python -m pytest tests --ignore=tests/e2e -m "not integration and not e2e" -q -o addopts=""` | Linux 云电脑 `vm`（平台注入空小写代理变量） | FAIL（环境干扰，与改动无关） | 既有 `tests/test_audit_remediation.py::test_r7_loopback_ignores_proxy_while_remote_still_uses_proxy` 受云电脑默认空字符串 `http_proxy`/`https_proxy`/`all_proxy`/`no_proxy` 影响失败；按任务单要求清除 4 个空变量后全量 433 passed（见上一行） |
| `node --check control_plane/static/i18n.js` | Linux 云电脑 `vm`（Node.js） | PASS | 语法检查通过 |
| Docker / 真实浏览器 E2E / 集成测试 | Linux 云电脑 `vm`（无 Docker，无浏览器） | 未执行 | 环境无 Docker 与浏览器二进制；未伪造执行结果 |
| GitHub Actions `offline-gates` | GitHub Actions（推送与 PR 触发） | 推送后确认 | 推送分支并创建指向 `main` 的 PR 后核对 push 与 pull_request 两次 `offline-gates` |

## 已知边界与风险说明

- **只读反例与关系转正冲突处理**：`PROFILES` 中 `EXECUTION_USES_PROGRAM_PACKAGE` 已按要求转正为 `approved` 且端点修正为 `OperationExecution -> ProgramPackage`；`data/golden/negative/negative_cases.json` 的旧 `REL_pending_review_official_write` 反例仍使用该关系指向旧端点 `OperationDefinition`，若不处理会在 `validate_contracts.py` 中报 `E_REL_ENDPOINT_MISMATCH` 而非 `E_REL_NOT_APPROVED_FOR_OFFICIAL_WRITE`。因 `data/` 禁止修改且 PR 流水线会校验只读目录未变，本分支仅在 `scripts/validate_contracts.py` 对该类 pending 负例使用深拷贝注册表临时注入 `pendingReview` 以继续验证未审批门禁（等价于任务要求对 `tests/test_core_rules.py` 的调整）；生产校验逻辑 `core/relations.py` 与 `data/` 基线均未修改。
- **PackML 17 态**：保留原有 12 态并追加 `Resetting`、`Stopping`、`Unholding`、`Unsuspending`、`Clearing`，旧版 12 态运行帧 100% 兼容；`stateReasonCode` 去空白后必须非空，`unitMode` 仅允许 6 种受控模式，未声明顶层键继续由 `additionalProperties: false` 拦截。
- **ProcessBatch 边界**：Schema 位于 `profiles/schemas/extensions/isa88/` 并由 `SchemaRegistryValidator` 自动递归加载，`profiles/schemas/objects/` 仍恰好 16 份；核心对象契约与 `/api/v1/models` 的 16 对象断言保持稳定。规则层严格只依赖标准库、`core.errors`、`core.identity`、`core.report`，时间解析兼容 Python 3.10 末尾 `Z`/`z`。
- **临时 Schema 包装清理**：`PhysicalAsset` 两个可选层级字段及 `OperationDefinition.phases` / `OperationExecution.phaseExecutions` 均已回归 `allOf[1].properties`；`FIELD_ZH_DOCS` 已齐全，`test_governance_studio.py` 与新增治理目录断言均通过。
- **工步顺序号收紧**：`validate_phase_executions` 对 `sequenceNo` 显式拒绝 `float`（如 `1.0`）与 `bool`，避免 Python 中 `1.0 == 1`/`True == 1` 绕过定义一致性校验。
- **未执行范围**：本环境无 Docker 与浏览器，未执行 integration、e2e 与真实浏览器验证；除上述 `scripts/validate_contracts.py` 1 处必要适配外未触碰禁止修改路径，未修改 `packages/sc_cdm_core/**`、`adapters/`、`data/`、`docs/Manufacturing AI/`、`docs/Simplan/`。
