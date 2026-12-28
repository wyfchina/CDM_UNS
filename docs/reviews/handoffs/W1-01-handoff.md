# 交接包：W1-01

- 分支：`agent/w1-01-sc-cdm-core-schemas`
- 基准提交：`ff523072f40d8557c81e692379af02210c478a07` → 已合入 `origin/main@0f92243fa95e413f6a590166f6909dd4637161ec` → 最新整改提交：`c09d39ccdad01cf19150a740f6c08d689473cc5d`（第 1 轮整改实现与测试提交；本交接包随后以独立文档提交入库，分支最终 HEAD 以推送回报为准）
- 实际改动文件列表（全部位于 Owned Paths：`packages/sc_cdm_core/**`、`tests/test_sc_cdm_core_schemas.py`、`docs/reviews/handoffs/W1-01-handoff.md`）：
  - `packages/sc_cdm_core/pyproject.toml`（新增，仅声明运行依赖 `jsonschema>=4.20,<5.0`）
  - `packages/sc_cdm_core/README.md`（新增并随第 1 轮整改同步来源映射与子结构说明）
  - `packages/sc_cdm_core/__init__.py`（新增，Schema 目录、锚点清单与安全加载入口）
  - `packages/sc_cdm_core/origin_mapping.py`（新增，`map_external_origin(system, raw_value, connector_approved=False)` 纯函数）
  - `packages/sc_cdm_core/schemas/common/metadata.schema.json`（新增，Draft 2020-12 通用元数据信封）
  - `packages/sc_cdm_core/schemas/anchors/Site.schema.json`（新增，`siteType` 对齐受控枚举）
  - `packages/sc_cdm_core/schemas/anchors/ManufacturingRole.schema.json`（新增，`spaceClass` 对齐受控枚举）
  - `packages/sc_cdm_core/schemas/anchors/PhysicalAsset.schema.json`（新增，`calibrationValidUntil` 移出必填）
  - `packages/sc_cdm_core/schemas/anchors/MaterialDefinition.schema.json`（新增，`materialClass` 对齐受控枚举，重量/体积/每托数量改为可选，未声明任何规划/货值/主观权重字段）
  - `packages/sc_cdm_core/schemas/anchors/BOMDefinition.schema.json`（新增，`components[]` 对齐 `componentMaterialRef`/`qtyPerParent`/`uom` 与可选 `standardScrapRate`）
  - `packages/sc_cdm_core/schemas/anchors/BOPRoute.schema.json`（新增）
  - `packages/sc_cdm_core/schemas/anchors/OperationDefinition.schema.json`（新增，`standardRefs` 可选且允许空数组）
  - `packages/sc_cdm_core/schemas/anchors/CalendarProfile.schema.json`（新增，`shifts[]`/`exceptions[]` 对齐共享主锚点子结构）
  - `packages/sc_cdm_core/schemas/anchors/OrderDemand.schema.json`（新增）
  - `packages/sc_cdm_core/schemas/anchors/WorkOrder.schema.json`（新增）
  - `tests/test_sc_cdm_core_schemas.py`（新增并扩充至 46 条用例）
  - `docs/reviews/handoffs/W1-01-handoff.md`（新增，本交接包）
- 需主审集中收口的共享文件变更：无（任务单要求执行 `git fetch origin && git merge origin/main` 同步 `0f92243` 的 Playwright 离线收集修复，合并带入的 `.github/workflows/ci.yml` 与 `tests/e2e/support.py` 为上游既有提交内容，非本任务新增越界改动）

## 第 1 轮整改记录

- **P1 云端 CI 同步**：已合入 `origin/main@0f92243`，合并提交 `82b4b0a`，未额外修改上游文件。
- **P1 来源默认权威态收紧**：`origin_mapping.py` 中 `VSMTool/system_export` 默认返回 `("production", "candidate_not_approved")`；仅当显式传入 `connector_approved=True` 时返回 `("production", "approved")`；`stopwatch`/`estimate` 映射不受该开关影响，未知系统/枚举仍抛 `ValueError`。
- **P2 主锚点子结构与受控枚举对齐**：已更新 `BOMDefinition`、`CalendarProfile`、`Site`、`ManufacturingRole`、`MaterialDefinition` 五份锚点 Schema 与 README。
- **P2 `PhysicalAsset` 必填矛盾修复**：`calibrationValidUntil` 移出 `required`，保留可选 `date-time`；新增 `NOT_REQUIRED` 且省略 `calibrationValidUntil` 的正例测试。

## 自检结果

| 命令 | 环境（Linux/Windows、有无 Docker/浏览器） | 状态（PASS/FAIL/未执行） | 结果摘要 |
| --- | --- | --- | --- |
| `.venv/bin/python scripts/validate_contracts.py` | Linux 云电脑 `vm`（无 Docker，无浏览器） | PASS | `overall_passed=True`，8/8 项全部 PASS：`core_dependency_isolation`、`json_schema_registry`、`authority_matrix_static_gate`、`isolated_site_configs`、`positive_16_cdm_objects`、`positive_runtime_and_relations`、`negative_golden_interceptions`、`controlled_excel_csv_import` |
| `.venv/bin/python -m pytest tests/test_sc_cdm_core_schemas.py -v -o addopts=""` | Linux 云电脑 `vm`（无 Docker，无浏览器） | PASS | 46 passed，耗时 0.50s；新增覆盖受控枚举正反例、BOM/Calendar 子结构断言、`MaterialDefinition` 可选物理属性省略正例、`PhysicalAsset NOT_REQUIRED` 无校准有效期正例、来源默认候选态与显式 `connector_approved=True` 正反例 |
| `.venv/bin/python -m pytest tests --ignore=tests/e2e -m "not integration and not e2e" -q -o addopts=""` | Linux 云电脑 `vm`（无 Docker，无浏览器） | PASS | 222 passed，5 deselected，1 warning（`fastapi.testclient` 的 StarletteDeprecationWarning），耗时 99.39s；零退化 |
| 独立打包冒烟：`.venv/bin/pip wheel --no-deps -w /tmp/sc_cdm_core_wheel_r1 packages/sc_cdm_core` | Linux 云电脑 `vm`（隔离 build backend） | PASS | 第 1 轮整改后重新验证生成 `sc_cdm_core-0.1.0-py3-none-any.whl`，wheel 共 17 个条目、含 11 份 Schema（`common/metadata.schema.json` 与 10 份锚点 Schema）；构建产物已清理，未入库 |
| Docker / 真实浏览器 E2E / 集成测试 | Linux 云电脑 `vm`（无 Docker，无浏览器） | 未执行 | 环境无 Docker 与浏览器二进制，且任务边界不涉及控制面/适配器；未伪造执行结果 |
| GitHub Actions `offline-gates` | GitHub Actions（push run `52212785336`；PR #2 pull_request run `52213006961`） | PASS | 两次 `CDM_UNS CI / offline-gates` 均 success：`validate_contracts.py`、离线 pytest（`--ignore=tests/e2e`）、JS 语法检查全绿；PR run 同时通过只读目录未改动检查 |

## 已知边界与风险说明

- **云端 CI 修复同步**：已合入 `origin/main@0f92243` 的 Playwright 离线收集保护；主审指定的离线回归命令额外排除 `tests/e2e` 目录并执行 `-m "not integration and not e2e"`，实测 222 passed、零退化。
- **Schema 子结构口径**：第 1 轮已按主审意见对齐 `BOMDefinition.components[]`、`CalendarProfile.shifts[]`/`exceptions[]`、受控枚举与 `MaterialDefinition` 可选物理属性；`ManufacturingRole.hierarchyScope` 仍按 L0 规划期允许按层级选填 `workCenter`/`workUnit` 等字段，不强制五级必填。
- **`BaseEntity` 必填集合**：沿用 CDM_UNS 既有 metadata 信封治理字段（含 `standardMapping` 等），未放宽既有 `BusinessCode`、动态修订别名与 `IdentityRef` 防线；锚点使用绝对 URN `$id`，校验时需将 `common/metadata.schema.json` 与锚点 Schema 注册到同一 Registry。
- **`origin_mapping` 治理防线**：`system_export` 默认保持 `candidate_not_approved`；只有显式布尔 `connector_approved=True` 且来源为 `VSMTool/system_export` 才升级为 `approved`（`is True` 严格判断，非布尔真值不升级）；`estimate` 显式映射为 `("simulation", "candidate_not_approved")`。
- **未执行范围**：本环境无 Docker 与浏览器，未执行 integration、e2e 与真实浏览器验证；本分支直接改动未触碰 `profiles/`、`core/`、`control_plane/`、`adapters/`、`data/`、`docs/Manufacturing AI/`、`docs/Simplan/` 及任何锁文件。