# 交接包：W2-01

- 分支：`agent/w2-01-isa88-asset-hierarchy`
- 基准提交：`285792a63aa9acc3a43303ee7dcd80b18a3c12ba`（`origin/main`，Wave 2 batch 1 派发提交）→ 实现与测试提交：`f4f6c0da3ba57674078dff11d54d062b55ca22f2`（本交接包随后以独立文档提交入库，分支最终 HEAD 以推送回报为准）
- 实际改动文件列表（全部位于 Owned Paths：`profiles/schemas/objects/PhysicalAsset.schema.json`、`core/asset_hierarchy.py`、`tests/test_isa88_asset_tree.py`、`docs/reviews/handoffs/W2-01-handoff.md`）：
  - `profiles/schemas/objects/PhysicalAsset.schema.json`（新增可选 `isa88Level` 受控枚举与 `parentAssetRef` 的 `IdentityRef` 引用；原 3 项必填与顶层 `unevaluatedProperties: false` 不变；未在任何 `allOf` 子分支写 `additionalProperties: false`）
  - `core/asset_hierarchy.py`（新增纯规则模块：4 个暂存错误码、`ISA88_LEVEL_ORDER`、`validate_asset_hierarchy()`、`get_asset_ancestors()`、`get_asset_descendants()`；仅依赖标准库、`core.identity`、`core.report`）
  - `tests/test_isa88_asset_tree.py`（新增 11 条测试：模块隔离与常量、Schema 正反例、4 层树与旧版扁平资产、祖先/子树查询、自环、3 跳环、层级倒挂/同级挂接、非法父类型与动态修订别名、悬空父引用开关）
  - `docs/reviews/handoffs/W2-01-handoff.md`（新增，本交接包）
- 需主审集中收口的共享文件变更：无（未修改 `packages/sc_cdm_core/**`、`profiles/schemas/objects/Operation*.schema.json`、`profiles/schemas/extensions/**`、`control_plane/`、`adapters/`、`data/`、`docs/Manufacturing AI/`、`docs/Simplan/` 及任何锁文件）
- 待 `W2-04` 收口（高频单写锁文件，本任务未触碰）：
  - 将 4 个暂存错误码迁入 `core/errors.py`：`E_ASSET_HIERARCHY_CYCLE = "E_ASSET_HIERARCHY_CYCLE"`、`E_ASSET_HIERARCHY_INVALID_PARENT = "E_ASSET_HIERARCHY_INVALID_PARENT"`、`E_ASSET_HIERARCHY_LEVEL_ORDER = "E_ASSET_HIERARCHY_LEVEL_ORDER"`、`E_ASSET_HIERARCHY_MISSING_PARENT = "E_ASSET_HIERARCHY_MISSING_PARENT"`
  - 在 `profiles/canonical_relations.json` 建议新增 `ASSET_CONTAINS_SUBASSET` 关系（父 `PhysicalAsset` 包含子 `PhysicalAsset`）
  - 可选：在 `control_plane/governance_catalog.py` 的 `FIELD_ZH_DOCS` 补充 `isa88Level`、`parentAssetRef` 中文栏目名与释义（本任务禁改 `control_plane/`，新增字段暂置于 Schema 顶层 `properties` 以保持既有 `test_governance_studio.py` 零退化）

## 自检结果

| 命令 | 环境（Linux/Windows、有无 Docker/浏览器） | 状态（PASS/FAIL/未执行） | 结果摘要 |
| --- | --- | --- | --- |
| `.venv/bin/python scripts/validate_contracts.py` | Linux 云电脑 `vm`（无 Docker，无浏览器） | PASS | `overall_passed=True`，9/9 项全部 PASS（含 `core_dependency_isolation` 与 `object_schema_top_level_seal`） |
| `.venv/bin/python -m pytest tests/test_isa88_asset_tree.py -v -o addopts=""` | Linux 云电脑 `vm`（无 Docker，无浏览器） | PASS | 11 passed，耗时 0.29s；覆盖 4 层树、旧版扁平资产、Schema 顶层封口与反例、祖先链/子树查询、自环、3 跳环、倒挂/同级、非法父类型/动态别名、悬空父引用开关 |
| `env -u http_proxy -u https_proxy -u all_proxy -u no_proxy .venv/bin/python -m pytest tests --ignore=tests/e2e -m "not integration and not e2e" -q -o addopts=""` | Linux 云电脑 `vm`（无 Docker，无浏览器） | PASS | 355 passed，5 deselected，1 warning（`fastapi.testclient` 的 StarletteDeprecationWarning），耗时 106.50s；相对 W1-05 基线 344 passed 新增 11 条 W2-01 测试且零退化 |
| 直接执行必跑命令 `.venv/bin/python -m pytest tests --ignore=tests/e2e -m "not integration and not e2e" -q -o addopts=""` | Linux 云电脑 `vm`（平台注入空小写代理变量） | FAIL（环境干扰，与改动无关） | 既有 `tests/test_audit_remediation.py::test_r7_loopback_ignores_proxy_while_remote_still_uses_proxy` 因云电脑默认存在空字符串 `http_proxy`/`https_proxy`/`all_proxy`/`no_proxy` 导致 httpx 远端代理测试失败；unset 上述 4 个空变量后该用例通过且全量 355 passed（见上一行）；新增测试与 W2-01 路径全部通过 |
| Docker / 真实浏览器 E2E / 集成测试 | Linux 云电脑 `vm`（无 Docker，无浏览器） | 未执行 | 环境无 Docker 与浏览器二进制；未伪造执行结果 |
| GitHub Actions `offline-gates` | GitHub Actions（推送与 PR 触发） | 推送后确认 | 推送分支并创建指向 `main` 的 PR 后核对 `offline-gates` 状态 |

## 已知边界与风险说明

- **Schema 字段位置**：新增可选字段 `isa88Level`、`parentAssetRef` 放在 `PhysicalAsset.schema.json` 顶层 `properties`（与 `allOf` 组合并由顶层 `unevaluatedProperties: false` 统一封口），避免触发 `control_plane/service.py::get_readonly_models_view()` 对 `allOf` 分支字段缺少 `FIELD_ZH_DOCS` 映射的既有治理测试；两者均保持可选，旧版无层级/无父引用样本与 `data/golden/positive/cdm_16_objects.json` 的 `PhysicalAsset` 100% 兼容。
- **严格隔离**：`core/asset_hierarchy.py` 仅使用标准库 `collections`/`typing`、`core.identity.DYNAMIC_REVISION_ALIASES`、`core.report.ValidationReport`，未导入 `profiles`/`ledger`/`pipeline`/`adapters`/`control_plane`；4 个暂存错误码仅定义在模块顶部，未触碰 `core/errors.py` 与 `profiles/canonical_relations.json`。
- **环与父引用判定**：`validate_asset_hierarchy()` 拒绝指向自身完整身份或同 `id` 自身、拒绝多跳环（含 3 跳 `A→B→C→A`）、拒绝 `parentAssetRef.kind != "PhysicalAsset"` 与 `revision` 动态别名；`require_parent_present=True` 拒绝悬空父引用，`False` 时放行。多跳环每个环仅报 1 条 `E_ASSET_HIERARCHY_CYCLE`。
- **层级顺序**：仅当父子双方均声明合法 `isa88Level` 时强制 `level(parent) < level(child)`；缺层级标签的旧数据仅校验父引用关系，不强制补齐层级。`get_asset_ancestors()`/`get_asset_descendants()` 遇环抛 `ValueError`；祖先链自近到远，子树按广度优先并保持数组输入顺序的确定性排序。
- **未执行范围**：本环境无 Docker 与浏览器，未执行 integration、e2e 与真实浏览器验证；本分支仅改动 Owned Paths，未触碰禁止修改路径或锁文件。
