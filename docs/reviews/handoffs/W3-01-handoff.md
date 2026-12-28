# 交接包：W3-01

- 分支：`agent/w3-01-anchor-bundle-external-map`
- 基准提交：`6346e6d03ef2b2b433482bea1249865df84604ff`（`origin/main`，包含 Wave 2 结项提交 `b6cd198` 与 Wave 3 第一批任务单派发 `e98f974`）→ 实现与测试提交：`3eadd50814a4b8022bb15fcae801d2075e233bdf`（本交接包随后以独立文档提交入库，分支最终 HEAD 以推送回报为准）
- 实际改动文件列表（全部位于 Owned Paths 内，零越界）：
  - `control_plane/anchor_bundle.py`（新增）
  - `tests/test_anchor_bundle_and_external_map.py`（新增）
  - `docs/reviews/handoffs/W3-01-handoff.md`（新增，本交接包）
- 需主审集中收口的共享文件变更：无（未修改 `core/errors.py`、`control_plane/static/i18n.js`、`profiles/**`、`packages/sc_cdm_core/**`、`control_plane/app.py` 等禁止路径）

## 实现摘要

1. **复用 `sc_cdm_core 0.2.0`**：模块顶部仅将仓库 `packages/` 插入 `sys.path` 后导入现成 `sc_cdm_core`，未改动其源码、Schema 或打包配置。
2. **`build_anchor_bundle()`**：
   - 校验 `site_id` 去空白非空、`temporal_group` 受控枚举、`as_of` 带时区 RFC3339（兼容 Python 3.10 末尾 `Z`/`z`）；
   - 按 `temporalGroup` 与 `recordedAt <= as_of` 切片；`allow_non_production=False` 时对 `dataOrigin != "production"` 或 `authorityStatus == "candidate_not_approved"` 的待打包锚点显式抛 `E_ANCHOR_BUNDLE_INVALID`，禁止静默混入正式快照；
   - 调用 `validate_anchor_bundle()` 与 `scan_anchor_leakage()`；主锚点夹带 `canvas_x`、`plannedVolumePerPeriod` 等越界键以 `E_ANCHOR_BUNDLE_LEAKAGE` 拒绝；
   - 提供 `domain_views` / `assumptions` 时分别调用 `scan_domain_view_leakage()` / `scan_assumptions()`，违规报 `E_ANCHOR_BUNDLE_LEAKAGE`；
   - 关系仅保留 `source` / `target` 双端 `(kind, id, revision)` 均命中本次导出锚点集合的边并确定性排序；
   - `external_id_maps` 经 `validate_external_id_map_batch()` 校验后确定性排序写入 `externalIdMaps`；
   - 输出 `bundleVersion="anchor-bundle/v1"`、`siteId`、`temporalGroup`、`asOf`、`anchors`（按 `kind`、`id`、`revision` 确定性排序）、`relations`、`externalIdMaps`、`hashReceipt`（来自 `sc_cdm_core.build_hash_receipt()`）；`domainViews` / `assumptions` 仅在提供时作为可选随包回执置于顶层，绝不混入 `anchors`，用于复验时独立重算对应哈希。
3. **`export_anchor_bundle_from_ledger()`**：严格只读，仅对 `ledger.conn` 执行 `SELECT` 读取 `cdm_objects` 中属于 `ANCHOR_SCHEMA_NAMES` 的对象与 `canonical_relations` 规范关系，再委托 `build_anchor_bundle()` 切片打包；不执行任何写库或事务提交。
4. **`verify_anchor_bundle()`**：复验 `bundleVersion`/字段基本契约、主锚点 Schema 与防渗漏、可选视图/假设防渗漏、关系端点是否悬空、内嵌 `externalIdMaps` 合法性与冲突；调用 `build_hash_receipt()` 与 `verify_input_hashes()` 重算回执，摘要不一致报 `E_ANCHOR_BUNDLE_HASH_MISMATCH`。
5. **`ExternalIdMap` 与 `ExternalIdMapRegistry`**：
   - `validate_external_id_map_record()` 校验 `externalSystem`/`externalId` 非空、`targetRef` 为合法 `{kind, id, revision}` 且禁止 `latest`/`LATEST`/`current` 等动态修订别名（大小写不敏感）、存在 `externalVersion` 时强制 `mappingRef` 非空、`status` 仅允许 `ACTIVE`/`DEPRECATED`；
   - `validate_external_id_map_batch()` 按 `(externalSystem, externalId, externalVersion)`（缺省归一化为 `None`）检测同键指向不同 `targetRef` 的冲突并报 `E_EXTERNAL_ID_MAP_CONFLICT`；
   - `ExternalIdMapRegistry` 提供 `add()`、`resolve_external(external_system, external_id, external_version=None)`、`find_by_target(target_ref)` 双向确定性查询，`add()` 对非法/冲突记录抛带错误码的 `AnchorBundleError`。

## 待 `W3-04` 收口

### 暂存错误码（待迁入 `core/errors.py` 与 `control_plane/static/i18n.js`）

以下 5 个常量已按任务单暂定于 `control_plane/anchor_bundle.py` 顶部，未修改 `core/errors.py` 与 `control_plane/static/i18n.js`：

- `E_ANCHOR_BUNDLE_INVALID = "E_ANCHOR_BUNDLE_INVALID"`
- `E_ANCHOR_BUNDLE_HASH_MISMATCH = "E_ANCHOR_BUNDLE_HASH_MISMATCH"`
- `E_ANCHOR_BUNDLE_LEAKAGE = "E_ANCHOR_BUNDLE_LEAKAGE"`
- `E_EXTERNAL_ID_MAP_INVALID = "E_EXTERNAL_ID_MAP_INVALID"`
- `E_EXTERNAL_ID_MAP_CONFLICT = "E_EXTERNAL_ID_MAP_CONFLICT"`

### 建议在 `control_plane/app.py` 暴露的只读路由签名

- `GET /api/v1/anchor-bundle`：查询参数建议 `siteId`（必填）、`temporalGroup`（默认 `historical_current_state`）、`asOf`（可选带时区 RFC3339，缺省取当前时刻）、`allowNonProduction`（默认 `false`）；内部仅调用 `export_anchor_bundle_from_ledger()` / `build_anchor_bundle()`，返回只读快照包与 `hashReceipt`；
- `POST /api/v1/anchor-bundle/verify`：请求体为已导出的 `AnchorBundle`（JSON），调用 `verify_anchor_bundle()` 返回 `ValidationReport.to_dict()`，不写库；
- 可选：`GET /api/v1/external-id-maps` 只读查询已有映射簿（或 `POST /api/v1/external-id-maps/validate` 校验映射批次），供上游工具有选择地获取映射记录。

## 自检结果

| 命令 | 环境（Linux/Windows、有无 Docker/浏览器） | 状态（PASS/FAIL/未执行） | 结果摘要 |
| --- | --- | --- | --- |
| `.venv/bin/python scripts/validate_contracts.py` | Linux 云电脑 `vm`（无 Docker，无浏览器） | PASS | `overall_passed=True`，9/9 项全部 PASS（含 `core_dependency_isolation`、`json_schema_registry`、`object_schema_top_level_seal`、`negative_golden_interceptions`） |
| `.venv/bin/python -m pytest tests/test_anchor_bundle_and_external_map.py -v -o addopts=""` | Linux 云电脑 `vm`（无 Docker，无浏览器） | PASS | 7 passed，耗时 2.47s |
| 直接执行 `.venv/bin/python -m pytest tests --ignore=tests/e2e -m "not integration and not e2e" -q -o addopts=""` | Linux 云电脑 `vm`（平台注入空字符串小写代理变量） | FAIL（环境干扰，与改动无关） | 439 passed，1 failed，5 deselected；唯一失败为既有 `tests/test_audit_remediation.py::test_r7_loopback_ignores_proxy_while_remote_still_uses_proxy`，受云电脑默认空 `http_proxy`/`https_proxy`/`all_proxy`/`no_proxy` 影响 |
| `env -u http_proxy -u https_proxy -u all_proxy -u no_proxy .venv/bin/python -m pytest tests --ignore=tests/e2e -m "not integration and not e2e" -q -o addopts=""` | Linux 云电脑 `vm`（清理空小写代理变量后） | PASS | 440 passed，5 deselected，1 warning（`fastapi.testclient` 的 StarletteDeprecationWarning），耗时 177.34s；相对 W2-04 基线 433 passed 新增 W3-01 7 条测试且零退化 |
| Docker / 真实浏览器 E2E / 集成测试 | Linux 云电脑 `vm`（无 Docker，无浏览器） | 未执行 | 环境无 Docker 与浏览器二进制；未伪造执行结果 |
| GitHub Actions `offline-gates` | GitHub Actions（推送与 PR 触发） | 推送后确认 | 推送分支并创建指向 `main` 的 PR 后核对 push 与 pull_request 两次 `offline-gates` |

## 已知边界与风险说明

- **生产来源红线**：`build_anchor_bundle(allow_non_production=False)` 对时间切片后待打包锚点执行来源/权威状态双检查；`simulation`、`synthetic_demo` 与 `candidate_not_approved` 一律以 `E_ANCHOR_BUNDLE_INVALID` 明确拒绝，仅当显式传入 `allow_non_production=True` 才允许打包。
- **视图与假设隔离**：`domainViews` / `assumptions` 不写入 `anchors`，仅作为顶层可选随包回执以支持独立哈希复验；修改 `vsm_canvas`、`layout_2d` 或 `assumptions` 均不改变 `anchorSha256`。
- **账本只读导出**：读取 `cdm_objects` 全量符合 `ANCHOR_SCHEMA_NAMES` 的行后交由 `build_anchor_bundle()` 按时间态与 `as_of` 切片；`canonical_relations` 全量读取后由打包函数裁剪悬空端点；临时 SQLite 测试验证导出前后全部表行数/内容摘要及主数据库文件字节一致。
- **映射记录 `mappingRef` 口径**：按任务单「存在 `externalVersion` 时强制 `mappingRef` 非空」实现为条件必填；未带 `externalVersion` 且未提供 `mappingRef` 的记录允许通过，提供了 `mappingRef` 则必须非空；`externalSystem`/`externalId` 与 `targetRef` 三要素始终必填。
- **未修改范围**：未改动 `packages/sc_cdm_core/**`、`profiles/**`、`core/**`、`ledger/**`、`control_plane/app.py`、`control_plane/service.py`、`control_plane/static/**`、`adapters/**`、`data/`、`docs/Manufacturing AI/`、`docs/Simplan/` 及任何锁文件；`scripts/validate_contracts.py` 仅执行未修改。