# 交接包：W1-01

- 分支：`agent/w1-01-sc-cdm-core-schemas`
- 基准提交：`ff523072f40d8557c81e692379af02210c478a07` → 最新提交：`36233a50b544ae0f8a22587897d047679895bd94`（实现与测试提交；本交接包随后以独立文档提交入库，分支最终 HEAD 以推送回报为准）
- 实际改动文件列表（全部位于 Owned Paths：`packages/sc_cdm_core/**`、`tests/test_sc_cdm_core_schemas.py`、`docs/reviews/handoffs/W1-01-handoff.md`）：
  - `packages/sc_cdm_core/pyproject.toml`（新增，仅声明运行依赖 `jsonschema>=4.20,<5.0`）
  - `packages/sc_cdm_core/README.md`（新增，包定位、目录清单与来源映射说明）
  - `packages/sc_cdm_core/__init__.py`（新增，Schema 目录、锚点清单与安全加载入口）
  - `packages/sc_cdm_core/origin_mapping.py`（新增，`map_external_origin(system, raw_value)` 纯函数）
  - `packages/sc_cdm_core/schemas/common/metadata.schema.json`（新增，Draft 2020-12 通用元数据信封）
  - `packages/sc_cdm_core/schemas/anchors/Site.schema.json`（新增）
  - `packages/sc_cdm_core/schemas/anchors/ManufacturingRole.schema.json`（新增）
  - `packages/sc_cdm_core/schemas/anchors/PhysicalAsset.schema.json`（新增）
  - `packages/sc_cdm_core/schemas/anchors/MaterialDefinition.schema.json`（新增，未声明任何规划/货值/主观权重字段）
  - `packages/sc_cdm_core/schemas/anchors/BOMDefinition.schema.json`（新增）
  - `packages/sc_cdm_core/schemas/anchors/BOPRoute.schema.json`（新增）
  - `packages/sc_cdm_core/schemas/anchors/OperationDefinition.schema.json`（新增，`standardRefs` 可选且允许空数组）
  - `packages/sc_cdm_core/schemas/anchors/CalendarProfile.schema.json`（新增）
  - `packages/sc_cdm_core/schemas/anchors/OrderDemand.schema.json`（新增）
  - `packages/sc_cdm_core/schemas/anchors/WorkOrder.schema.json`（新增）
  - `tests/test_sc_cdm_core_schemas.py`（新增，37 条用例）
  - `docs/reviews/handoffs/W1-01-handoff.md`（新增，本交接包）
- 需主审集中收口的共享文件变更：无

## 自检结果

| 命令 | 环境（Linux/Windows、有无 Docker/浏览器） | 状态（PASS/FAIL/未执行） | 结果摘要 |
| --- | --- | --- | --- |
| `.venv/bin/python scripts/validate_contracts.py` | Linux 云电脑 `vm`（无 Docker，无浏览器） | PASS | `overall_passed=True`，8/8 项全部 PASS：`core_dependency_isolation`、`json_schema_registry`、`authority_matrix_static_gate`、`isolated_site_configs`、`positive_16_cdm_objects`、`positive_runtime_and_relations`、`negative_golden_interceptions`、`controlled_excel_csv_import` |
| `.venv/bin/python -m pytest tests/test_sc_cdm_core_schemas.py -v -o addopts=""` | Linux 云电脑 `vm`（无 Docker，无浏览器） | PASS | 37 passed；覆盖 11 份 Schema Draft 2020-12 元校验、10 份锚点正例、`allOf` 子分支无 `additionalProperties:false`、动态 `revision` 别名拒绝、顶层未声明字段 `unevaluatedProperties:false` 拦截、`BusinessCode` 负例、未知来源枚举拒绝、来源映射正反例、pyproject 运行依赖约束、`sc_cdm_core` AST 静态扫描零上层模块导入 |
| `.venv/bin/python -m pytest tests -m "not integration and not e2e" -q -o addopts=""` | Linux 云电脑 `vm`（无 Docker，无浏览器） | PASS | 213 passed，11 deselected，1 warning（`fastapi.testclient` 的 StarletteDeprecationWarning），耗时 100.38s；未发现既有测试退化 |
| 独立打包冒烟：`.venv/bin/pip wheel --no-deps -w /tmp/sc_cdm_core_wheel packages/sc_cdm_core` | Linux 云电脑 `vm`（隔离 build backend） | PASS | 生成 `sc_cdm_core-0.1.0-py3-none-any.whl`，wheel 内含 `__init__.py`、`origin_mapping.py`、`common/metadata.schema.json` 与 10 份锚点 Schema；构建产生的 `build/`、`*.egg-info/` 与临时 wheel 已清理，未入库 |
| Docker / 真实浏览器 E2E / 集成测试 | Linux 云电脑 `vm`（无 Docker，无浏览器） | 未执行 | 环境无 Docker 与浏览器二进制，且任务边界不涉及控制面/适配器；未伪造执行结果 |

## 已知边界与风险说明

- **环境依赖补齐说明**：仓库 `requirements.txt` 未包含 `playwright`，首次执行离线全量命令时 `tests/e2e/test_multi_source_e2e.py` 在收集阶段因 `ModuleNotFoundError: No module named 'playwright'` 失败；仅在本地 `.venv` 补装 `playwright>=1.50,<2.0` Python 包（未下载浏览器、未改依赖文件）后重跑得到 213 passed。CI 若仅安装基础 `requirements.txt` 也可能遇到同一收集问题，因 `tests/e2e/**` 不在本任务 Owned Paths 未作修改，建议主审收口或确认 CI 镜像已预装该依赖。
- **Schema 子结构口径**：任务单未细化 `BOMDefinition.components[]`（`materialRef`/`qty`/`uom`）、`CalendarProfile.shifts[]`（`shiftCode`/`startTime`/`endTime`）与 `exceptions[]`、`ManufacturingRole.hierarchyScope`（`enterprise`/`site`/`area`/`productionLine`/`level`/`workCenter`/`workUnit`）等内部字段；当前按最小业务语义补齐并保持向内兼容，若主审对照 L0 原稿认为需要调整字段名或类型，可在 `packages/sc_cdm_core/schemas/anchors/**` 内收敛。
- **`BaseEntity` 必填集合**：沿用 CDM_UNS 既有 metadata 信封治理字段（含 `standardMapping` 等），未放宽既有 `BusinessCode`、动态修订别名与 `IdentityRef` 防线；锚点使用绝对 URN `$id`，校验时需将 `common/metadata.schema.json` 与锚点 Schema 注册到同一 Registry。
- **`origin_mapping` 的 `estimate` 映射**：当前显式映射为 `("simulation", "candidate_not_approved")`（符合任务单 `simulation/synthetic_demo` 二者之一的口径，且不会默认成 `production`）。
- **未执行范围**：本环境无 Docker 与浏览器，未执行 integration、e2e 与真实浏览器验证；代码未触碰 `profiles/`、`core/`、`control_plane/`、`adapters/`、`data/`、`docs/Manufacturing AI/`、`docs/Simplan/` 及任何锁文件。