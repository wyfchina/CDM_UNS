# 交接包：W3-03 FDL 实绩窗口聚合只读接口（节拍/换型/良率/MTBF/MTTR）

- 分支：`agent/w3-03-fdl-calibration-feed`
- 基准提交：`6346e6d`（`origin/main`，Merge pull request #14 from wyfchina/chore/dispatch-wave3-batch1，已含 `docs/tasks/W3-03.md`）→ 实现提交：`fc81464bcc2bfe3c59f920c18e22d18483786776`（本交接包随后追加文档提交）
- 实际改动文件列表（全部在 `Owned Paths` 内，零越界）：
  - `control_plane/fdl_calibration.py`（新增）
  - `tests/test_fdl_calibration_feed.py`（新增）
  - `docs/reviews/handoffs/W3-03-handoff.md`（本文件，新增）
- 需主审集中收口的共享文件变更：无（未修改 `core/**`、`profiles/**`、`ledger/**`、`packages/sc_cdm_core/**`、`control_plane/app.py`、`control_plane/service.py`、`control_plane/static/**`、`adapters/**`、`data/**` 等任何禁止路径；待 `W3-04` 收口项见下文）

## 自检结果

| 命令 | 环境（Linux/Windows、有无 Docker/浏览器） | 状态（PASS/FAIL/未执行） | 结果摘要 |
| --- | --- | --- | --- |
| `.venv/bin/python scripts/validate_contracts.py` | Linux 云主机 `vm`（Python 3.12.11；无可用 Docker） | PASS | `overall_passed=True`，9/9 项全 PASS |
| `.venv/bin/pytest tests/test_fdl_calibration_feed.py -v` | Linux 云主机 `vm` | PASS | `9 passed`（节拍精确值/确定性指纹、换型前置工步与连续 Changeover 区间合并、良率与 `evaluatedCount == 0`、PackML 故障序列精确值、来源硬隔离、非法窗口/过滤负例、时间倒挂/缺时区/非有限实测样本、旧版无工步聚合、只读账本零篡改、过滤条件） |
| `env -u ALL_PROXY -u all_proxy -u HTTPS_PROXY -u https_proxy -u HTTP_PROXY -u http_proxy -u NO_PROXY -u no_proxy .venv/bin/pytest tests --ignore=tests/e2e -m "not integration and not e2e" -q` | Linux 云主机 `vm`；清除云主机注入的代理环境变量后执行 | PASS | `442 passed, 5 deselected, 1 warning`（零退化；warning 为既有 `fastapi.testclient` 的 `StarletteDeprecationWarning`） |
| 集成测试（Docker：EMQX/IoTDB） | Linux 云主机无可运行 Docker | 未执行 | 未执行（原因：云主机 cgroup 只读/嵌套容器限制，`docker run` 不可用；不伪造结果） |
| E2E 测试（Playwright/Chromium） | Linux 云主机已安装 Playwright Chromium，本任务未改动页面交互且 E2E 非必跑项 | 未执行 | 未执行（原因：本任务仅新增只读聚合模块与单元测试，不涉及浏览器端交互） |
| GitHub Actions `offline-gates` | GitHub Actions（推送后由 PR 检查确认） | — | 推送后以 PR 检查结果与最终回报为准 |

> 环境说明：云主机注入了 `ALL_PROXY`/`all_proxy`/`HTTP_PROXY`/`HTTPS_PROXY`/`NO_PROXY` 等变量，既有 R7 代理隔离测试在保留变量时受 `httpx` 环境代理影响；按上表命令清除变量后执行得到 `442 passed, 5 deselected`。该现象为云主机环境固有，非本次改动引入。

## 一、交付要求逐条完成情况

1. **暂存错误码**：`control_plane/fdl_calibration.py` 顶部定义 `E_FDL_INVALID_WINDOW = "E_FDL_INVALID_WINDOW"` 与 `E_FDL_INVALID_FILTER = "E_FDL_INVALID_FILTER"`；未触碰 `core/errors.py` 与 `control_plane/static/i18n.js`。
2. **窗口参数校验**：`validate_calibration_window_params(window_start, window_end, role_id=None, operation_def_id=None, *, path="$") -> ValidationReport` 校验时间戳必须为带时区 RFC3339（兼容 Python 3.10 末尾 `Z`/`z`）且 `window_end > window_start`，失败报 `E_FDL_INVALID_WINDOW`；可选过滤参数必须为去空白非空字符串，否则报 `E_FDL_INVALID_FILTER`。
3. **纯函数聚合引擎**：`aggregate_fdl_calibration_window(...) -> dict[str, Any]` 按任务单推荐签名实现：
   - 来源硬隔离：`allow_non_production=False` 时仅纳入 `dataOrigin == "production"` 且 `authorityStatus in ("approved", "field_verified")` 的执行/状态帧/参数记录，其余记录过滤并累计 `dataQualitySummary.excludedNonProductionCount`；`allow_non_production=True` 时全量纳入且 `isProductionCalibration=False`；
   - 分组维度 `(roleId, operationDefId, phaseCode, unitMode)`，旧版无 `phaseExecutions` 归入 `phaseCode=None`，无运行模式归入 `unitMode="UNKNOWN"`；
   - `cycleTimeSec` 输出 `sampleCount/min/p50/p90/mean/stdDev`（基于窗口内 `executionState == "COMPLETED"` 且时间合法不倒挂的工步/工序；总体标准差除以 `n`，分位数为线性插值 R-7/inclusive 口径）；时间倒挂、缺时区、非法时间戳及非有限数值计入 `invalidSampleCount`；
   - `changeoverTimeSec` 输出 `sampleCount/mean/p50/p90`，合并 `unitMode == "Changeover"` 的连续状态区间时长（跨窗口边界截断，连续帧合并为单一样本）与 `operation_definitions` 中 `phaseType == "SETUP"` 的已完成工步耗时样本；
   - `yieldMetrics` 输出 `passCount/failCount/evaluatedCount/firstPassYield`（仅统计工步/实测结论 `PASS`/`FAIL`，忽略 `NA`/`SKIPPED`/`WAIVED`，`evaluatedCount == 0` 时返回 `None`）；
   - `reliabilityByAsset` 复用 `core.batch_rules.is_abnormal_packml_state()`，按 `assetId` 排序并截断到窗口边界，输出 `executeSec`、`abnormalIncidentCount`、`totalDowntimeSec`、`recoveredIncidentCount`、`meanRecoverySec`/`mttrSec`、`mtbfSec`、`availability`、`topReasons`（按 `stateReasonCode` 聚合 `incidentCount`/`downtimeSec`，按停机秒数降序、次数降序、原因码升序确定性排序；0 故障时 `mtbfSec`/`mttrSec` 返回 `None`）；
   - 输出 `calibrationFeedVersion="fdl-calibration/v1"`、`windowStart`、`windowEnd`、`isProductionCalibration`、`dataQualitySummary`、`buckets`（确定性排序）、`reliabilityByAsset`（按 `assetId` 确定性排序）与 `feedSha256`（除自身外内容 UTF-8 稳定规范化 JSON SHA-256）。
4. **只读账本查询适配**：`query_fdl_calibration_from_ledger(ledger, *, window_start, window_end, role_id=None, operation_def_id=None, allow_non_production=False)` 仅通过 `ledger.conn` 执行 `SELECT` 读取 `cdm_objects` 中最新修订的 `OperationExecution`/`OperationDefinition`/`ProcessParameterRecord`、`process_parameter_records`（为空时回退 `cdm_objects`）及可用运行时状态帧表（`state_frames`/`runtime_state_frames`/`packml_state_frames`，不存在时优雅退化为空列表）；无任何写库语句。基于临时 SQLite `UnifiedLedgerStore` 的测试对查询前后全部表行内容摘要做快照比对，严格一致。
5. **单元测试**：`tests/test_fdl_calibration_feed.py` 共 9 条用例全部通过，覆盖任务单要求的精确值复算、PackML 故障序列、来源隔离、负例与兼容、只读零篡改。

## 二、待 `W3-04` 收口

1. **2 个暂存错误码迁入 `core/errors.py` 与 `control_plane/static/i18n.js`**：
   - `E_FDL_INVALID_WINDOW`（窗口起止时间非法/缺时区/倒置）
   - `E_FDL_INVALID_FILTER`（`role_id` / `operation_def_id` 过滤参数非法）
   建议 `W3-04` 迁入 `core/errors.py` 并把 `control_plane/fdl_calibration.py` 改为从 `core.errors` 导入，同时在 `i18n.js` 补齐业务化中文说明。
2. **建议在 `control_plane/app.py` 暴露只读路由**：
   - `GET /api/v1/fdl/calibration`：查询参数建议 `windowStart`、`windowEnd`（必填，RFC3339 带时区）、`roleId`、`operationDefId`（可选）、`allowNonProduction`（可选，默认 `false`；仅显式开启时返回非正式校准并置 `isProductionCalibration=false`）；
   - 路由内部应只调用 `query_fdl_calibration_from_ledger(service.ledger, ...)`，对 `FDLCalibrationError` 返回 400 与结构化错误码，禁止任何写库动作。
3. **`docs/data-dictionary.md`**：如需对外登记 `fdl-calibration/v1` 输出字段口径（`buckets`/`reliabilityByAsset`/`topReasons` 等），建议随 `W3-04` 统一补充（本任务 Owned Paths 未包含该文件，未触碰）。

## 三、已知边界与风险说明

- **统计口径**：`stdDev` 为总体标准差（除以 `n`）；`p50`/`p90` 为线性插值分位数；窗口边界按闭区间 `[window_start, window_end]` 处理，状态区间按窗口边界截断。
- **`topReasons` 字段口径**：每条原因为 `{"stateReasonCode": str, "incidentCount": int, "downtimeSec": float}`；同一连续异常 episode 的停机时长按各帧 `stateReasonCode` 分段累计，`incidentCount` 归属 episode 起始异常帧原因码；缺少原因码时记为 `UNSPECIFIED`。
- **工序定义参考映射**：`operation_definitions` 仅用于 `phaseCode -> phaseType` 映射；若定义记录完全未携带 `dataOrigin`/`authorityStatus` 字段则按只读参考放行，一旦携带任一来源/确权字段则严格执行与事实记录相同的正式校准隔离过滤。
- **过程参数记录分组**：`parameter_records` 若携带可选 `phaseCode` 则归入对应工步桶，未携带则归入 `phaseCode=None` 的工序级桶；实测值若存在且为 `bool`/`NaN`/`Infinity` 计入 `invalidSampleCount` 并跳过。
- **未执行范围**：云主机无可用 Docker，集成测试未执行；E2E 非本任务必跑项且未改页面，未执行；未修改任何禁止路径文件。
