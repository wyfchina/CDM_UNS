# 交接包：W1-02

- 分支：`agent/w1-02-anti-leakage-linter`
- 基准提交：`7d6870ad618c95e2b06407682417021ba730402b`（`origin/main`，包含 W1-01 与 W1-03）→ 实现与测试提交：`9bb0ddfbfcc25d8ecd68940f91ee06f2dbd1da44`（本交接包随后以独立文档提交入库，分支最终 HEAD 以推送回报为准）
- 实际改动文件列表（全部位于 Owned Paths：`packages/sc_cdm_core/{validator.py,linter.py,views.py,__init__.py,README.md}`、`tests/test_sc_cdm_core_linter.py`、`docs/reviews/handoffs/W1-02-handoff.md`）：
  - `packages/sc_cdm_core/validator.py`（新增：Draft 2020-12 + `referencing.Registry` 校验器、`get_anchor_allowed_keys`、`validate_anchor`、`validate_anchor_bundle`）
  - `packages/sc_cdm_core/linter.py`（新增：主锚点/外挂视图/假设文档双向防渗漏扫描器与规范常量）
  - `packages/sc_cdm_core/views.py`（新增：`canonical_sha256`、分域 `compute_input_hashes` 与 `verify_input_hashes` 回执校验）
  - `packages/sc_cdm_core/__init__.py`（更新：导出 W1-02 核心函数与常量）
  - `packages/sc_cdm_core/README.md`（更新：补充校验、防渗漏扫描与分视图哈希用法示例）
  - `tests/test_sc_cdm_core_linter.py`（新增：83 条单元测试）
  - `docs/reviews/handoffs/W1-02-handoff.md`（新增，本交接包）
- 需主审集中收口的共享文件变更：无（未修改 `packages/sc_cdm_core/schemas/**`、`origin_mapping.py`、`pyproject.toml`、`profiles/`、`core/`、`control_plane/`、`adapters/`、`data/`、`docs/Manufacturing AI/`、`docs/Simplan/` 及任何锁文件）

## 自检结果

| 命令 | 环境（Linux/Windows、有无 Docker/浏览器） | 状态（PASS/FAIL/未执行） | 结果摘要 |
| --- | --- | --- | --- |
| `.venv/bin/python scripts/validate_contracts.py` | Linux 云电脑 `vm`（无 Docker，无浏览器） | PASS | `overall_passed=True`，9/9 项全部 PASS：`core_dependency_isolation`、`json_schema_registry`、`object_schema_top_level_seal`、`authority_matrix_static_gate`、`isolated_site_configs`、`positive_16_cdm_objects`、`positive_runtime_and_relations`、`negative_golden_interceptions`、`controlled_excel_csv_import` |
| `.venv/bin/python -m pytest tests/test_sc_cdm_core_schemas.py tests/test_sc_cdm_core_linter.py -v -o addopts=""` | Linux 云电脑 `vm`（无 Docker，无浏览器） | PASS | 129 passed（既有 W1-01 Schema 测试 46 条 + W1-02 新增 83 条），耗时 4.58s；覆盖 10 份锚点正例、全部 24 个禁用前缀、非本域权威键、11 个合法视图域正反例、锚点引用与跨域前缀拦截、假设候选态强制、分视图哈希独立性、AST 零上层导入与独立 wheel 打包冒烟 |
| `.venv/bin/python -m pytest tests --ignore=tests/e2e -m "not integration and not e2e" -q -o addopts=""` | Linux 云电脑 `vm`（无 Docker，无浏览器） | PASS | 313 passed，5 deselected，1 warning（`fastapi.testclient` 的 StarletteDeprecationWarning），耗时 104.91s；零退化 |
| 独立 wheel 打包冒烟：`test_sc_cdm_core_independent_wheel_build_smoke`（复制包源码至 `tmp_path` 后 `pip wheel --no-deps --wheel-dir <tmp_path>/wheels`） | Linux 云电脑 `vm`（pip 隔离构建） | PASS | pytest 实测通过：生成 `sc_cdm_core-0.1.0-py3-none-any.whl`，内含 `validator.py`/`linter.py`/`views.py` 与 11 份 `.schema.json`；构建产物仅在 pytest 临时目录，未污染仓库 `build/` 与 `*.egg-info/` |
| Docker / 真实浏览器 E2E / 集成测试 | Linux 云电脑 `vm`（无 Docker，无浏览器） | 未执行 | 环境无 Docker 与浏览器二进制；任务边界不涉及控制面/适配器，未伪造执行结果 |
| GitHub Actions `offline-gates` | GitHub Actions（推送与 PR 触发） | 推送后确认 | 本地交接时尚未触发；推送分支并创建 PR 后核对 push 与 pull_request 两次 `offline-gates` 均为 success |

## 已知边界与风险说明

- **校验器口径**：`get_anchor_allowed_keys` 递归合并 `BaseEntity.properties` 与锚点 `allOf[1:]` 各分支（含嵌套 `allOf`）的顶层属性；`validate_anchor` 使用包内全部 11 份 Schema 构建 `Registry`，返回中文错误列表并校验显式 `kind` 与对象 `kind` 一致性；`validate_anchor_bundle` 按 `(kind, id, revision)` 检查重复身份。
- **主锚点防渗漏**：`scan_anchor_leakage` 同时拦截未在 Schema 声明的顶层键、任务单固化的 24 个禁用前缀（含嵌套字段）以及 `AUTHORITY_KEY_OWNER` 中不属于当前锚点类型的权威键；`allowed_keys` 显式传入时仅影响白名单判断，不绕过禁用前缀与权威键检查。
- **视图与假设防渗漏**：`scan_domain_view_leakage` 要求 `viewDomain` 属于 11 个合法域、每条记录 `targetRef.{kind,id,revision}` 命中 `anchor_index`，并递归拦截任何 `AUTHORITY_KEY_OWNER` 键及不属于当前视图域的前缀/专属字段；记录数组兼容 `records`/`items`/`entries`/`rows`/`objects` 或单条 `targetRef` 文档。`scan_assumptions` 强制每条假设记录（及文档顶层若声明）的 `authorityStatus == "candidate_not_approved"`。
- **分视图哈希边界**：`canonical_sha256` 对调用方传入的 JSON 载荷做稳定序列化（不先做 Schema 归一化）；`compute_input_hashes` 对已登记域名使用显式映射（如 `layout_2d -> layout2dViewSha256`、`vsm_canvas -> vsmCanvasSha256`、`network_gis_cost -> networkCostViewSha256`），未登记域名回退 `<camelDomain>Sha256`；`verify_input_hashes` 同时报告缺失、不匹配与预期外键。
- **未执行范围**：本环境无 Docker 与浏览器，未执行 integration、e2e 与真实浏览器验证；本分支仅改动 Owned Paths，未触碰任何禁止修改路径或锁文件。