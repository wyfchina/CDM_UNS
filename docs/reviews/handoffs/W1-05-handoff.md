# 交接包：W1-05

- 分支：`agent/w1-05-sc-cdm-core-v02`
- 基准提交：`8e59cc5ad133f048386e9c9afbdb4db1b3db3b50`（`origin/main`，包含 Wave 1 全部合并提交）→ 实现与测试提交：`e9d12c1c6c07dd67c542986d227d1845484f059e`（本交接包随后以独立文档提交入库，分支最终 HEAD 以推送回报为准）
- 实际改动文件列表（全部位于 Owned Paths：`packages/sc_cdm_core/**`、`core/business_rules.py` 仅 P3-2 的 1 处 `ValueError` 文案、`tests/test_sc_cdm_core_schemas.py`、`tests/test_sc_cdm_core_linter.py`、`tests/test_wave1_compat.py`、`docs/reviews/handoffs/W1-05-handoff.md`）：
  - `packages/sc_cdm_core/pyproject.toml`（包版本升级至 `0.2.0`）
  - `packages/sc_cdm_core/README.md`（补充 v0.2.0 变更说明、放宽字段边界、`layout_2d` 几何视图与哈希回执用法）
  - `packages/sc_cdm_core/linter.py`（`layout_2d` 原生几何结构安检；修复 P3-1 顶层禁用前缀重复报错）
  - `packages/sc_cdm_core/views.py`（新增 `HASH_SPEC_VERSION` 与 `build_hash_receipt()`）
  - `packages/sc_cdm_core/__init__.py`（导出 `HASH_SPEC_VERSION`、`build_hash_receipt`）
  - `packages/sc_cdm_core/schemas/anchors/CalendarProfile.schema.json`（`endHHMM` 支持 `24:00`；`timezone`/`exceptions` 改为可选）
  - `packages/sc_cdm_core/schemas/anchors/BOPRoute.schema.json`（新增可选 `productCode`、`operations[].parallelGroup` 与 `predecessorOperationRefs`）
  - `packages/sc_cdm_core/schemas/anchors/MaterialDefinition.schema.json`（`materialFamily`/`baseUnit` 改为可选，未新增任何规划/周期字段）
  - `packages/sc_cdm_core/schemas/anchors/ManufacturingRole.schema.json`（`siteRef` 改为可选）
  - `packages/sc_cdm_core/schemas/anchors/OperationDefinition.schema.json`（`standardCycleTimeSec`/`standardChangeoverSec`/`standardYieldRate`/`requiredRoleCapabilities` 改为可选）
  - `packages/sc_cdm_core/schemas/anchors/PhysicalAsset.schema.json`（必填收敛为 `assetSerialNumber`/`assetClass`/`calibrationStatus`）
  - `packages/sc_cdm_core/schemas/anchors/Site.schema.json`（`timezone`/`regionCode` 改为可选）
  - `core/business_rules.py`（仅更新 `to_shared_work_order_anchor()` 非法 `material_ref` 的 1 处 `ValueError` 文案）
  - `tests/test_sc_cdm_core_schemas.py`（补充 W1-05 Schema 正反例、可选字段与红线断言）
  - `tests/test_sc_cdm_core_linter.py`（补充 layout_2d 几何、P3-1 单条报错、`build_hash_receipt` 与 0.2.0 wheel 冒烟）
  - `tests/test_wave1_compat.py`（补充 P3-2 动态修订别名错误文案断言）
  - `docs/reviews/handoffs/W1-05-handoff.md`（新增，本交接包）
- 需主审集中收口的共享文件变更：无（未修改 `profiles/`、`control_plane/`、`adapters/`、`data/`、`docs/Manufacturing AI/`、`docs/Simplan/` 及任何锁文件）

## 自检结果

| 命令 | 环境（Linux/Windows、有无 Docker/浏览器） | 状态（PASS/FAIL/未执行） | 结果摘要 |
| --- | --- | --- | --- |
| `.venv/bin/python scripts/validate_contracts.py` | Linux 云电脑 `vm`（无 Docker，无浏览器） | PASS | `overall_passed=True`，9/9 项全部 PASS |
| `.venv/bin/python -m pytest tests/test_sc_cdm_core_schemas.py tests/test_sc_cdm_core_linter.py tests/test_wave1_compat.py -v -o addopts=""` | Linux 云电脑 `vm`（无 Docker，无浏览器） | PASS | 153 passed，耗时 5.23s；覆盖 57 条 Schema 测试（含 `CalendarProfile` `24:00` 与负数边界、`BOPRoute` DAG、五类放宽必填正例、`plannedVolumePerPeriod`/`periodUnit` 防混写、Layout 独有对象禁区）+ 88 条 linter/views 测试（含 `layout_2d` 几何正反例、顶层禁用前缀仅 1 条报错、`build_hash_receipt` 协议版本与独立性）+ 8 条 Wave 1 兼容测试（含 P3-2 文案） |
| `.venv/bin/python -m pytest tests --ignore=tests/e2e -m "not integration and not e2e" -q -o addopts=""` | Linux 云电脑 `vm`（无 Docker，无浏览器） | PASS | 344 passed，5 deselected，1 warning（`fastapi.testclient` 的 StarletteDeprecationWarning），耗时 105.65s；零退化 |
| 独立 wheel 打包冒烟：`test_sc_cdm_core_independent_wheel_build_smoke`（复制包源码至 `tmp_path` 后 `pip wheel --no-deps --wheel-dir <tmp_path>/wheels`） | Linux 云电脑 `vm`（pip 隔离构建） | PASS | pytest 实测通过：生成 `sc_cdm_core-0.2.0-py3-none-any.whl`，内含 `validator.py`/`linter.py`/`views.py` 与 11 份 `.schema.json`；构建产物仅在 pytest 临时目录，未污染仓库 `build/` 与 `*.egg-info/` |
| Docker / 真实浏览器 E2E / 集成测试 | Linux 云电脑 `vm`（无 Docker，无浏览器） | 未执行 | 环境无 Docker 与浏览器二进制；未伪造执行结果 |
| GitHub Actions `offline-gates` | GitHub Actions（推送与 PR 触发） | 推送后确认 | 本地交接时尚未触发；推送分支并创建 PR 后核对 push 与 pull_request 两次 `offline-gates` 均为 success |

## 已知边界与风险说明

- **`layout_2d` 原生几何视图**：仅当 `viewDomain == "layout_2d"`、不含 `records/items/entries/rows/objects` 列表键且包含 `placements` 时切换到几何模式；逐条校验 `placements[].targetRef` 命中 `anchor_index`，缺失 `targetRef` 时按几何引用提示报错；允许 `coordinateSystem`/`floorBoundary`/`obstacles`/`placements`/`aisleGraph`/`flowOverrides` 等几何顶层键，同时递归拦截 `AUTHORITY_KEY_OWNER` 上游权威属性与跨专业非法前缀/专属字段；含标准记录数组键的视图仍走原有 `records[]` 路径，100% 兼容。
- **P3-1 修复**：`_iter_nested_keys()` 不再回报根对象顶层键，`scan_anchor_leakage()` 顶层禁用前缀键仅由顶层循环报 1 条；嵌套对象与数组元素内的禁用前缀仍递归拦截。
- **放宽后的 Schema 必填口径**：`CalendarProfile` 仍要求 `calendarCode`/`displayName`/`workdaysPerWeek`/`shifts`/`effectiveHoursPerDay`，`timezone`/`exceptions` 可选但原有格式校验保留；`endHHMM` 允许 `24:00` 而 `startHHMM` 仍禁止 `24:00`。`BOPRoute` 保留必填 `materialRef`，新增的 `productCode` 与 DAG 字段均可选。`PhysicalAsset` 最小必填仅 `assetSerialNumber`/`assetClass`/`calibrationStatus`。
- **防混写红线**：`MaterialDefinition` 未新增 `plannedVolumePerPeriod`/`periodUnit`/`daily_demand`/`unit_value` 等字段，仍由 `unevaluatedProperties: false` 拦截；8 类共享主锚点未引入 `HandlingEquipmentProfile`/`MaterialFlowSpec`/`SpatialConstraintRule`/`ZoneObservation`/`EvaluatorProfile` 等 Layout 独有对象。
- **哈希协议版本**：`HASH_SPEC_VERSION = "sc-cdm-canonical-json/v1"`；`build_hash_receipt()` 返回 `hashSpecVersion`/`canonicalization`/`inputHashes`，`compute_input_hashes()` 签名与返回结构保持不变，向后兼容。
- **P3-2 范围控制**：`core/business_rules.py` 仅修改传入 `material_ref` 参数的 1 处 `ValueError` 文案以包含「且 revision 不得为动态修订别名」，未改动任何校验逻辑或其他文件。
- **未执行范围**：本环境无 Docker 与浏览器，未执行 integration、e2e 与真实浏览器验证；本分支仅改动 Owned Paths，未触碰禁止修改路径或锁文件。