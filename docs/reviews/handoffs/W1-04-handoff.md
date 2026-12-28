# 交接包：W1-04 扩充公共规范关系并集中收口 `W1-03` 锁文件遗留项

- 分支：`agent/w1-04-relations-and-lock-closure`
- 基准提交：`7d6870a`（`7d6870a` 为当前 `origin/main` HEAD，包含 `W1-01`、`W1-03` 合并）→ 最新提交：`95fca6d72d9f204f0140eb1ed6029ecc5c677395`（本交接包随后追加文档提交）
- 实际改动文件列表（全部在 `Owned Paths` 内）：
  - `profiles/canonical_relations.json`
  - `core/errors.py`
  - `core/business_rules.py`
  - `core/governance.py`
  - `control_plane/governance_catalog.py`
  - `control_plane/service.py`（仅修改 `get_readonly_models_view()` 中 `allOf` 属性分支遍历逻辑）
  - `control_plane/static/i18n.js`
  - `docs/data-dictionary.md`
  - `tests/test_wave1_relations.py`（新增）
  - `docs/reviews/handoffs/W1-04-handoff.md`（本文件，新增）
- 需主审集中收口的共享文件变更：无（本任务已按授权处理单写锁文件，仅修改上述 Owned Paths；未触碰 `packages/sc_cdm_core/**`、`data/`、`docs/Manufacturing AI/`、`docs/Simplan/`、`docs/README.md`、`docs/specs/README.md`）

## 自检结果

| 命令 | 环境（Linux/Windows、有无 Docker/浏览器） | 状态（PASS/FAIL/未执行） | 结果摘要 |
| --- | --- | --- | --- |
| `.venv/bin/python scripts/validate_contracts.py` | Linux 云主机 `vm`（无 Docker、无浏览器） | PASS | `overall_passed=True`，9/9 项全 PASS，含 `core_dependency_isolation` 与 `object_schema_top_level_seal` |
| `node --check control_plane/static/i18n.js` | Linux 云主机 `vm` | PASS | 退出码 0，静态语法检查通过 |
| `.venv/bin/pytest tests/test_wave1_relations.py -v` | Linux 云主机 `vm` | PASS | `15 passed`（含 4 条关系注册/端点/文档校验、错误码与 i18n、模型目录合并遍历、来源映射正反例、动态修订别名负例 8 组与合法修订正例） |
| `env -u ALL_PROXY -u all_proxy -u HTTPS_PROXY -u https_proxy -u HTTP_PROXY -u http_proxy -u NO_PROXY -u no_proxy .venv/bin/pytest tests --ignore=tests/e2e -m "not integration and not e2e" -q` | Linux 云主机 `vm`；清除云主机注入的代理环境变量后执行 | PASS | `245 passed, 5 deselected, 1 warning`（零退化；warning 为既有 `fastapi.testclient` 的 `StarletteDeprecationWarning`） |
| 集成测试（Docker：EMQX/IoTDB） | Linux 云主机无 Docker | 未执行 | 未执行（原因：云端无 Docker），不伪造结果 |
| E2E 测试（Playwright/Edge 浏览器） | Linux 云主机无浏览器 | 未执行 | 未执行（原因：云端无浏览器），且本任务未修改页面交互脚本 |
| GitHub Actions `offline-gates` | GitHub Actions（推送后由 PR 检查确认） | — | 推送后以 PR 检查/最终回报记录为准 |

> 环境说明：云主机注入了 `ALL_PROXY`/`all_proxy`/`HTTP_PROXY`/`HTTPS_PROXY`/`NO_PROXY` 等变量，既有 R7 代理隔离测试在保留变量时受 `httpx` 环境代理影响；按上表命令清除变量后复跑得到上述 `245 passed`。该现象为云端环境固有，非本次改动引入。

## 一、交付要求逐条完成情况

1. **公共规范关系注册表扩充**：`profiles/canonical_relations.json` 新增 4 个 `writeStatus: "approved"` 关系族：
   - `ROLE_LOCATED_IN_SITE`：`ManufacturingRole → Site`（`many_to_one`）；
   - `ROLE_USES_CALENDAR`：`ManufacturingRole → CalendarProfile`、`Site → CalendarProfile`（`many_to_one`）；
   - `BOM_CONSUMES_MATERIAL`：`BOMDefinition → MaterialDefinition`（`many_to_many`）；
   - `WORK_ORDER_FULFILLS_DEMAND`：`WorkOrder → OrderDemand`（`many_to_many`）。
   同时在 `control_plane/governance_catalog.py` 的 `RELATION_VERB_ZH` 补充 4 条中文关系动词；`docs/data-dictionary.md` 新增 §3.1 四条规范关系表与 §3.2 L0 共享主锚点补充清单说明。
2. **W1-03 错误码与中文映射收口**：
   - `core/errors.py` 新增正式常量 `E_OPERATION_STANDARD_REFS_REQUIRED`、`E_ROLE_HIERARCHY_SCOPE_INCOMPLETE`；
   - `core/business_rules.py` 删除本地暂存常量，改为从 `core.errors` 导入（对外导出名保持不变）；
   - `control_plane/static/i18n.js` 的 `I18N_ZH` 错误映射补充两条业务化中文说明，不含代码路径/错误码字面量。
3. **`WorkOrder` 6 个运行期兼容字段释义与模型视图合并遍历**：
   - `control_plane/governance_catalog.py` 的 `FIELD_ZH_DOCS` 补齐 `productSnId`、`productSn`、`sourceVersion`、`receivedBy`、`formedByAction`、`externalConfirmation` 的中文栏目名与业务说明；
   - `control_plane/service.py` 的 `get_readonly_models_view()` 改为合并遍历 `allOf` 中全部本地含 `properties`/`required` 的分支（排除 `common/metadata.schema.json#/$defs/BaseEntity` 公共分支），`requiredFields` 同步取合并后的本地必填集合；现状 16 对象字段目录完整展示 `WorkOrder` 第 3 个可选兼容分支的 6 个字段，且不重复堆砌基类字段。
4. **来源枚举映射对齐**：`core/governance.py` 新增只读纯函数 `map_external_data_origin(system, raw_value, *, connector_approved=False)`，严格按 `sc-cdm-core` 口径映射 `vsmtool/system_export`（默认 `candidate_not_approved`，仅 `connector_approved is True` 才 `approved`）、`stopwatch`、`estimate`，未知系统/枚举/非字符串/空值抛 `ValueError`；零跨包反向导入，`core_dependency_isolation` 保持 PASS。
5. **QA 两项 P3 顺手收口（在 `core/business_rules.py` 与 `tests/test_wave1_relations.py`）**：
   - `_is_valid_material_definition_ref()` 复用 `core.identity.DYNAMIC_REVISION_ALIASES`，拒绝 `latest`/`current`/`head`/`newest`/`default`/`draft-latest`/`LATEST`（含 `main`）等动态修订别名，并新增负例单测；
   - `to_shared_work_order_anchor()` docstring 明确标注：仅做既有字段别名适配，不裁剪执行侧字段，也不补齐共享锚点其余必填项（完整投影归属 Wave 3 `AnchorBundle`）。
6. **单元测试**：`tests/test_wave1_relations.py` 共 15 条用例全部通过，见上表。

## 已知边界与风险说明

- **关系图谱节点范围**：`build_relation_graph()` 仍只渲染 4 域 16 个核心对象节点，4 条新关系的补充主锚点端点（`Site`、`CalendarProfile`、`MaterialDefinition`、`BOMDefinition`、`OrderDemand`）不在这 16 个核心节点内，因此不会新增到现有 `relationGraph.edges` 渲染中；但其关系族已进入 `canonicalRelations` 目录与注册表白名单，且 `RELATION_VERB_ZH` 已备好中文动词，未来若扩展图谱节点可直接复用。
- **模型目录遍历口径**：`get_readonly_models_view()` 仅合并本地 `allOf` 属性分支并排除 `BaseEntity` 公共分支；非对象 Schema（如无 `allOf`）回落为文档本身 `properties`，保持兼容。
- **来源映射口径**：`connector_approved` 使用 `is True` 严格判断，非布尔真值不升级为 `approved`；`stopwatch`/`estimate` 不受该开关影响，保持与 `v0.8 R1` 及 `sc-cdm-core/origin_mapping.py` 一致。
- **未执行范围**：云主机无 Docker 与浏览器，integration、e2e 与真实浏览器验证未执行；未修改任何禁止路径文件。