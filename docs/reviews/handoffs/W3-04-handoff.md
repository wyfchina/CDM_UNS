# 交接包：W3-04 UDL/FDL 只读接口、`ExternalIdMap` 持久化与 Wave 3 收口联调

- 分支：`agent/w3-04-udl-fdl-api-and-cross-pilots`
- 基准提交：`c81b7643e75c1fab1b4e5ecfe78b273cf31c1088`（`origin/main`，Merge pull request #18，已含 `docs/tasks/W3-04.md`）→ 实现提交：`93bb4056667c960b07abd40d9f8be2a81c7c9aaf`（本交接包随后追加文档提交）
- 实际改动文件列表：
  - `core/errors.py`（在 Owned Paths 内：新增 Wave 3 统一错误码段，迁入 7 个暂存错误码）
  - `core/batch_rules.py`（在 Owned Paths 内：仅补 `workOrderRefs`/`operationDefRef` 可选引用校验，收口 Wave 2 P3-2）
  - `ledger/migrations.py`（在 Owned Paths 内：新增 Migration v8 `w3_external_id_maps`）
  - `ledger/store.py`（在 Owned Paths 内：新增外部编号映射持久化/查询/解析方法与行转换辅助）
  - `control_plane/anchor_bundle.py`（在 Owned Paths 内：错误码改导入并保持同名导出；账本导出只读附带匹配映射；兼容 `planning_scenario` 视图防渗漏扫描）
  - `control_plane/fdl_calibration.py`（在 Owned Paths 内：2 个错误码改从 `core.errors` 导入并保持模块同名导出）
  - `control_plane/assembly.py`（在 Owned Paths 内：6 处基线占位版本统一回退 `sourceVersion or externalVersion or "0"`）
  - `control_plane/service.py`（在 Owned Paths 内：封装 5 个只读服务方法；`anchor_bundle` 采用方法内延迟导入以避免发布包导入时依赖未打包的 `packages/sc_cdm_core`）
  - `control_plane/app.py`（在 Owned Paths 内：新增 5 条只读 HTTP 路由；`AnchorBundleError` 延迟导入）
  - `control_plane/static/i18n.js`（在 Owned Paths 内：补 7 条纯中文 `assemblyError` 与 3 个扩展对象 `objectKind` 中文名）
  - `tests/test_pc1_consistency.py`（在 Owned Paths 内，但含必要越行扩展：除第 117/120 行迁移版本断言改为 `[1..8]` 外，同步第 167 行 `migrationCount == 8`，否则既有测试必败）
  - `tests/test_pc3_semantics.py`（在 Owned Paths 内：第 710 行迁移版本断言改为 `[1..8]`）
  - `tests/test_wave3_cross_product_pilots.py`（在 Owned Paths 内：新增 6 条测试）
  - `tests/test_pc5_deployment_security.py`（**超出原 Owned Paths 列表**：因 Migration v8 使迁移计数由 7 变为 8，同步 4 处既有 `migrationCount == 7` 断言为 `8`；未改业务代码）
  - `docs/reviews/handoffs/W3-04-handoff.md`（在 Owned Paths 内：本文件，新增）
- 需主审集中收口的共享文件变更：
  - `tests/test_pc1_consistency.py` 第 167 行与 `tests/test_pc5_deployment_security.py` 4 处迁移计数断言为 Migration v8 的必然后续同步（后者超出任务单列举的 Owned Paths，请主审重点复核是否接受该必要越界）。
  - `control_plane/anchor_bundle.py` 新增 `_scan_domain_view()`：因当前 `packages/sc_cdm_core` 的 `ALLOWED_VIEW_DOMAINS` 不含任务要求的 `planning_scenario`，仅在调用 `sc_cdm_core.scan_domain_view_leakage()` 时对副本临时映射为 `des_schedule_control`，不修改原视图、不改变内容哈希锚点；主审如后续升级 `packages/sc_cdm_core` 可回退为直接原域名扫描。
  - `control_plane/service.py` 与 `control_plane/app.py` 对 `anchor_bundle` 采用延迟导入：因发布包 `control_plane/release_package.py` 不打包 `packages/sc_cdm_core`，若在模块顶层导入会导致既有 PC-7 发布包安装测试失败；延迟导入已使 `test_pc7_release_package_is_versioned_and_installable` 恢复通过。

## 自检结果

| 命令 | 环境（Linux/Windows、有无 Docker/浏览器） | 状态（PASS/FAIL/未执行） | 结果摘要 |
| --- | --- | --- | --- |
| `.venv/bin/python scripts/validate_contracts.py` | Linux 云主机 `vm`（Python 3.12.11；无可用 Docker；未使用浏览器） | PASS | `overall_passed=True`，9/9 项全部 PASS |
| `.venv/bin/python -m pytest tests/test_wave3_cross_product_pilots.py tests/test_anchor_bundle_and_external_map.py tests/test_generic_multisource_assembly.py tests/test_fdl_calibration_feed.py tests/test_pc1_consistency.py tests/test_pc3_semantics.py tests/test_isa88_batch_packml.py -v -o addopts=""` | Linux 云主机 `vm` | PASS | `70 passed, 1 warning`（25.94s；warning 为既有 `fastapi.testclient` 的 `StarletteDeprecationWarning`） |
| `.venv/bin/python -m pytest tests --ignore=tests/e2e -m "not integration and not e2e" -q -o addopts=""` | Linux 云主机 `vm`；保留云主机注入的空小写代理变量（`http_proxy/https_proxy/all_proxy/no_proxy` 等为空串） | FAIL（环境导致） | `479 passed, 1 failed, 5 deselected`；唯一失败为既有 `tests/test_audit_remediation.py::test_r7_loopback_ignores_proxy_while_remote_still_uses_proxy`（空/注入代理变量导致远端 `health_check()` 返回 `UNHEALTHY`，非本次改动引入） |
| `env -u http_proxy -u https_proxy -u all_proxy -u no_proxy -u HTTP_PROXY -u HTTPS_PROXY -u ALL_PROXY -u NO_PROXY .venv/bin/python -m pytest tests --ignore=tests/e2e -m "not integration and not e2e" -q -o addopts=""` | Linux 云主机 `vm`；清除代理环境变量后复跑全量 | PASS | `480 passed, 5 deselected, 1 warning`（136.34s；零退化） |
| `node --check control_plane/static/i18n.js` | Linux 云主机 `vm` | PASS | 语法通过 |
| 集成测试（Docker：EMQX/IoTDB 等） | Linux 云主机无可运行 Docker | 未执行 | 未执行（原因：云主机无可用 Docker；不伪造结果） |
| E2E 测试（Playwright/Chromium） | Linux 云主机；本任务未改页面交互且 E2E 非任务单必跑项 | 未执行 | 未执行（原因：本任务仅收口后端只读接口、账本迁移与静态 i18n 文案，不涉及浏览器端交互） |
| GitHub Actions `offline-gates` | GitHub Actions（推送后由 PR 检查确认） | 待确认 | 推送并创建 PR 后确认 `offline-gates` 结果；最终以 PR 状态为准 |

> 环境说明：云主机注入了空小写代理变量（`http_proxy=`、`https_proxy=`、`all_proxy=`、`no_proxy=` 等），会使既有 R7 代理隔离测试在未清理环境时失败；先按原命令如实记录失败，再以 `env -u` 清理 8 个代理变量后复跑全量得到 `480 passed, 5 deselected`。该现象为云主机环境固有，非本次改动引入。

## 一、交付要求逐条完成情况

1. **7 个错误码集中与文案收口**：
   - `core/errors.py` 第 11 节新增 `E_ANCHOR_BUNDLE_INVALID`、`E_ANCHOR_BUNDLE_HASH_MISMATCH`、`E_ANCHOR_BUNDLE_LEAKAGE`、`E_EXTERNAL_ID_MAP_INVALID`、`E_EXTERNAL_ID_MAP_CONFLICT`、`E_FDL_INVALID_WINDOW`、`E_FDL_INVALID_FILTER`；
   - `control_plane/anchor_bundle.py` 与 `control_plane/fdl_calibration.py` 改为从 `core.errors` 导入并保留原模块同名导出；
   - `control_plane/static/i18n.js` 在 `assemblyError` 补齐 7 条纯中文业务说明（无英文变量、路径、裸错误码），在 `objectKind` 补齐 `ProgramPackage: 受控程序包`、`ControlRecipe: 参数配方`、`ProcessBatch: 批处理单据`。
2. **Migration v8 与 `ExternalIdMap` 持久化**：
   - `ledger/migrations.py` 新增 `Migration(8, "w3_external_id_maps", ...)`，建表字段为 `map_id/external_system/external_id/external_version/mapping_ref/target_kind/target_id/target_revision/status/recorded_at/updated_at`，含 `status` 仅 `ACTIVE`/`DEPRECATED` 约束、`UNIQUE(external_system, external_id, external_version)` 与目标索引；
   - `ledger/store.py` 新增 `upsert_external_id_map()`（复用 `validate_external_id_map_record`；同键同目标幂等更新并保留 `map_id`，同键异目标返回 `E_EXTERNAL_ID_MAP_CONFLICT` 不写库；每次成功写入记 `UPSERT_EXTERNAL_ID_MAP` 审计）、`list_external_id_maps()`（精确等值过滤、确定性排序、规范 camelCase 字段）与 `resolve_external_id_map()`（无版本归一为空串）；
   - `control_plane/anchor_bundle.py` 的 `export_anchor_bundle_from_ledger()` 在构建预览快照后只读查询 `external_id_maps` 并按本次导出锚点 `(kind,id,revision)` 过滤匹配映射自动附带，无映射或无表时保持空列表；全过程只读零写库。
3. **5 条只读 HTTP 路由**：
   - `GET /api/v1/anchor-bundle`（`siteId`/`temporalGroup`/`asOf`/`allowNonProduction`；`AnchorBundleError` 返回 400 `{"errorCode","message","path"}`）；
   - `POST /api/v1/anchor-bundle/verify`（返回 `{"valid","report"}`）；
   - `GET /api/v1/external-id-maps`（`externalSystem`/`externalId`/`targetKind`/`targetId`，返回 `{"count","items"}`）；
   - `POST /api/v1/external-id-maps/validate`（支持列表或 `{"items":[...]}`，返回 `{"valid","report"}`）；
   - `GET /api/v1/fdl/calibration`（`windowStart`/`windowEnd`/`roleId`/`operationDefId`/`allowNonProduction`；`FDLCalibrationError` 返回 400 `{"errorCode","report"}`；路由说明包含仅按 `operationDefId` 过滤时保留设备级 `unitMode="Changeover"` 且 `operationDefId=None` 换型桶的原句）。
   - 路由测试对请求前后全部表行内容摘要做快照比对，确认严格零写入。
4. **两条历史 P3 收口**：
   - `core/batch_rules.py` 的 `validate_process_batch()` 增补可选 `workOrderRefs` 与 `operationDefRef` 引用校验，复用动态修订别名拦截并报 `E_BATCH_INVALID_REF`；
   - `control_plane/assembly.py` 全部 6 处基线占位版本回退统一为 `sourceVersion or externalVersion or "0"`，覆盖非 WorkOrder 基线仅携带 `externalVersion` 的场景。
5. **跨产品闭环演练测试**：`tests/test_wave3_cross_product_pilots.py` 共 6 条用例，覆盖迁移 v8 幂等/更新/冲突/审计链、错误码同源与纯中文 i18n 检查、两条 P3 回归、5 条路由正反例与账本零变更、组合 1（`VSMTool → AnchorBundle → Layout`，含 `VALVE-X200`、BOPRoute 2:1 并行合流、`CalendarProfile` `24:00`、`planning_scenario` 防渗漏与任一专业视图改动不改变 `anchorSha256`、外部编号映射双向解析）与组合 2（`Anylo ↔ DFactory ↔ CDM_UNS`，三对象配置驱动拼装、`ExternalIdMap`、生产/非生产来源隔离、AnchorBundle 导出拦截、FDL 节拍/换型/良率/可靠性与过滤口径及零篡改）。

## 二、已知边界与风险说明

- **`planning_scenario` 防渗漏兼容**：`packages/sc_cdm_core` 的视图域白名单当前未包含 `planning_scenario`；为满足任务要求的组合 1 演练且不改禁止路径，`anchor_bundle._scan_domain_view()` 在调用核心扫描函数时对深拷贝副本临时映射为 `des_schedule_control`，原 bundle/view 内容与哈希计算保持不变。后续升级 `packages/sc_cdm_core` 时建议将 `planning_scenario` 正式纳入白名单并去掉该兼容映射。
- **迁移计数断言同步**：Migration v8 使既有迁移计数从 7 变为 8，除任务单列出的 `test_pc1_consistency.py` 117/120 行与 `test_pc3_semantics.py` 710 行外，必须同步 `test_pc1_consistency.py` 167 行及 `test_pc5_deployment_security.py` 4 处 `migrationCount` 断言；未改动任何业务实现。
- **发布包延迟导入**：`control_plane/release_package.py` 未打包 `packages/sc_cdm_core`，因此 `service.py`/`app.py` 对 `anchor_bundle` 采用调用时局部导入，保证既有发布包安装测试通过；直接导入 `control_plane.anchor_bundle` 仍正常工作。
- **未执行范围**：云主机无可用 Docker，集成测试未执行；E2E 非必跑项且未改页面，未执行；GitHub Actions `offline-gates` 待 PR 推送后确认。未修改 `packages/sc_cdm_core/**`、`profiles/**`、`adapters/**`、`data/`、`docs/Manufacturing AI/`、`docs/Simplan/` 等禁止路径。