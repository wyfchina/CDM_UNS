# 交接包：W2-02 ISA-88 有序工步（`phases[]`）与工步执行明细

- 分支：`agent/w2-02-isa88-phases-execution`
- 基准提交：`285792a`（`origin/main`，Merge pull request #8 from wyfchina/chore/dispatch-wave2-batch1）→ 实现提交：`f60695b3678331d38ffbd7a4bef9d309b98cdcb1` → Python 3.10 时间戳兼容修复：`65ef9f52cf8ca11c4c9566a8dbc9ee4a937dd64a`（本交接包随后追加文档提交）
- 实际改动文件列表（全部在 `Owned Paths` 内）：
  - `profiles/schemas/objects/OperationDefinition.schema.json`
  - `profiles/schemas/objects/OperationExecution.schema.json`
  - `core/phase_rules.py`（新增）
  - `tests/test_isa88_phases.py`（新增）
  - `docs/reviews/handoffs/W2-02-handoff.md`（本文件，新增）
- 需主审集中收口的共享文件变更：无（未直接修改 `core/errors.py`、`profiles/canonical_relations.json`、`control_plane/static/i18n.js`、`control_plane/` 等禁止/锁文件路径；待 `W2-04` 收口项见下文）

## 自检结果

| 命令 | 环境（Linux/Windows、有无 Docker/浏览器） | 状态（PASS/FAIL/未执行） | 结果摘要 |
| --- | --- | --- | --- |
| `.venv/bin/python scripts/validate_contracts.py` | Linux 云主机 `vm`（Python 3.12.11；无可用 Docker） | PASS | `overall_passed=True`，9/9 项全 PASS，含 `core_dependency_isolation` 与 `object_schema_top_level_seal` |
| `.venv/bin/pytest tests/test_isa88_phases.py -v` | Linux 云主机 `vm` | PASS | `12 passed`（2 条带工步正例 + 旧版无工步样本兼容 + 顶层封口/枚举/重复编码/重复顺序/非法数值/定义外工步/顺序号不一致/时间倒挂/缺时区/带偏移时间戳/缺省集合） |
| `env -u ALL_PROXY -u all_proxy -u HTTPS_PROXY -u https_proxy -u HTTP_PROXY -u http_proxy -u NO_PROXY -u no_proxy .venv/bin/pytest tests --ignore=tests/e2e -m "not integration and not e2e" -q` | Linux 云主机 `vm`；清除云主机注入的代理环境变量后执行 | PASS | `356 passed, 5 deselected, 1 warning`（零退化；warning 为既有 `fastapi.testclient` 的 `StarletteDeprecationWarning`） |
| 集成测试（Docker：EMQX/IoTDB） | Linux 云主机无可运行 Docker | 未执行 | 未执行（原因：云主机 cgroup 只读/嵌套容器限制，`docker run` 不可用；不伪造结果） |
| E2E 测试（Playwright/Chromium） | Linux 云主机已安装 Playwright Chromium，但本任务未改动页面交互且 E2E 非本任务必跑项 | 未执行 | 未执行（原因：本任务交付聚焦 Schema 与纯规则，不涉及页面交互） |
| GitHub Actions `offline-gates` | GitHub Actions（推送后由 PR 检查确认） | — | 推送后以 PR 检查结果与最终回报为准 |

> 环境说明：云主机注入了 `ALL_PROXY`/`all_proxy`/`HTTP_PROXY`/`HTTPS_PROXY`/`NO_PROXY` 等变量，既有 R7 代理隔离测试在保留变量时受 `httpx` 环境代理影响；按上表命令清除变量后执行得到 `356 passed, 5 deselected`。该现象为云端环境固有，非本次改动引入。

## 一、交付要求逐条完成情况

1. **`OperationDefinition.schema.json` 升级**：
   - 保持必填集合 `["operationCode", "operationName", "requiredRoleCapabilities"]`、既有 `standardRefs`/`workPointTemplates` 与顶层 `"unevaluatedProperties": false` 不变；
   - 新增可选 `phases` 数组，项对象必填 `phaseCode`（复用 `BusinessCode`）、`sequenceNo`（`integer`, `minimum: 1`）、`phaseName`（`string`, `minLength: 1`）；可选 `phaseType`（`SETUP/PROCESS/INSPECT/HOLD/CLEAN/TRANSFER`）、`expectedDurationSec`（number, min 0）、`standardChangeoverSec`（number, min 0）、`standardYieldRate`（number, min 0/max 1）、`requiredEquipmentModuleCapabilities`（string 数组）、`standardRefs`（`IdentityRef` 数组）；项对象另加 `unevaluatedProperties: false` 防止夹带未声明子字段。
2. **`OperationExecution.schema.json` 升级**：
   - 保持既有必填集合 `["executionCode", "workOrderRef", "productSnRef", "operationDefRef", "roleRef", "executionState"]` 与顶层 `"unevaluatedProperties": false` 不变；
   - 新增可选 `phaseExecutions` 数组，项对象必填 `phaseCode`（复用 `BusinessCode`）、`sequenceNo`（`integer`, `minimum: 1`）、`executionState`（`READY/RUNNING/HOLD/COMPLETED/ABORTED`）；可选 `startedAt`/`completedAt`（string, `format: "date-time"`）、`physicalAssetRef`（`IdentityRef`）、`resultCode`（`PASS/FAIL/WAIVED/SKIPPED/NA`）、`notes`（string, maxLength 500）；项对象另加 `unevaluatedProperties: false`。
   - 为兼容本任务 Owned Paths 约束（`control_plane/governance_catalog.py` 禁止修改且 `FIELD_ZH_DOCS` 暂无新字段中文释义），两份 Schema 的新字段声明在同文件 `$defs` 中，并通过第三个 `allOf` 本地 `$ref` 分支引入。JSON Schema Draft 2020-12 组合校验与顶层封口均已实测生效；现有 `test_governance_studio` 遍历本地属性分支时保持零退化。待 `W2-04` 集中收口时将新字段合并回主 `properties` 并补齐中文释义。
3. **新增纯规则模块 `core/phase_rules.py`**：
   - 严格隔离：仅导入标准库（`math`、`datetime`、`typing`）与 `core.report.ValidationReport`，未导入 `profiles`/`ledger`/`pipeline`/`adapters`/`control_plane`，`core_dependency_isolation` 检查 PASS；
   - 顶部定义 5 个暂存错误码：`E_PHASE_DUPLICATE_CODE`、`E_PHASE_DUPLICATE_SEQUENCE`、`E_PHASE_NOT_IN_DEFINITION`、`E_PHASE_SEQUENCE_MISMATCH`、`E_PHASE_INVALID_TIME_RANGE`；
   - `validate_operation_phases(operation_def, *, path="$.object")`：无 `phases` 直接通过；存在时校验 `phaseCode` 唯一、`sequenceNo` 唯一且严格正整数、可选数值非 `bool`/有限并满足非负与收率 `[0, 1]` 约束；结构性/数值非法沿用既有 `E_SCHEMA_VALIDATION_FAILED` 码，避免新增第 6 个待收口码；
   - `validate_phase_executions(execution, operation_def=None, *, path="$.object")`：无 `phaseExecutions` 直接通过；校验 `startedAt`/`completedAt` 带时区 RFC3339 且 `completedAt >= startedAt`；传入 `operation_def` 且包含 `phases` 时校验执行工步 `phaseCode` 必须存在且 `sequenceNo` 与定义一致。
4. **单元测试 `tests/test_isa88_phases.py`**：共 12 条用例覆盖 4 步有序工步（夹紧 → 预拧紧 → 终拧紧 → 保压检漏）正例、旧版无 `phases`/`phaseExecutions` 样本兼容、顶层未声明键被 `unevaluatedProperties` 封口拦截、非法 `phaseType`/`resultCode`/`executionState` 被拒、`phaseCode` 重复、`sequenceNo` 重复、非 bool/非有限数值、定义外工步、`sequenceNo` 与定义不一致、`completedAt < startedAt`、缺时区/非法时间戳、带时区偏移正例及缺省集合通过。

## 二、待 `W2-04` 收口

1. **5 个暂存错误码迁入 `core/errors.py`**：`E_PHASE_DUPLICATE_CODE`、`E_PHASE_DUPLICATE_SEQUENCE`、`E_PHASE_NOT_IN_DEFINITION`、`E_PHASE_SEQUENCE_MISMATCH`、`E_PHASE_INVALID_TIME_RANGE`；建议同步将 `core/phase_rules.py` 改为从 `core.errors` 导入并在 `control_plane/static/i18n.js` 补充中文错误映射。
2. **`control_plane/governance_catalog.py` 中文释义与模型视图展示**：`FIELD_ZH_DOCS` 尚无 `phases`、`phaseExecutions` 的中文栏目名/业务说明；因 `control_plane/` 属本任务禁止修改路径，当前新字段以同文件 `$defs` + `allOf` 本地 `$ref` 分支声明以保持 `test_governance_studio` 零退化。建议 `W2-04` 补齐两条 `FIELD_ZH_DOCS` 条目后，将 `phases`/`phaseExecutions` 合并回各自主 `properties`，使 `/api/v1/models` 字段目录完整展示。
3. **`docs/data-dictionary.md`**：如需对外登记 `phases[]`/`phaseExecutions[]` 字段口径，建议随 `W2-04` 数据字典收口统一补充（本任务 Owned Paths 未包含该文件，未触碰）。

## 三、已知边界与风险说明

- 当前 `phases`/`phaseExecutions` 的 Schema 校验与顶层封口完整生效，但因 `control_plane/governance_catalog.py` 锁定，模型只读目录暂不展示这两个新字段；已在「待 `W2-04` 收口」登记，待补齐中文释义后合并展示。
- `validate_operation_phases` 仅对工步列表的编码唯一性、顺序号唯一性/正整性与数值有限性做纯规则校验；字段类型/枚举/结构完整性由 Schema 校验负责，两者职责互补。
- `validate_phase_executions` 仅校验 `startedAt`/`completedAt` 的时区完整性与先后顺序；工步间串行衔接、状态机合法迁移等更复杂时序约束不在本任务范围。
- 未修改任何 `data/`、`packages/sc_cdm_core/**`、`control_plane/**`、`adapters/**` 或高频锁文件。
- **CI Python 3.10 兼容**：GitHub Actions `offline-gates` 使用 Python 3.10，`datetime.fromisoformat` 不识别末尾 `Z`，已在 `core/phase_rules.py` 将 `Z`/`z` 归一化为 `+00:00` 后解析，本地复跑全部通过。
