# v0.7 多库异构源与脏数据压力沙盘开发交接说明

- 日期：2026-12-23
- 依据规格：`docs/specs/v0.7_dirty_multisource_db_sandbox_spec.md`
- 覆盖阶段：Stage 1～Stage 4
- 开发目录：`C:\AI\CDM_UNS`
- 结论：v0.7 沙盘实现与自动化验收完成，`run_dirty_sandbox.py --reset` 实测 `overallPassed=True`，全量离线回归通过；按协作约定尚未执行 Git 提交与推送，等待用户确认或独立复审。

> 边界声明：本沙盘仅用于“多库脏数据沙盘验证”，采用 5 套本地 SQLite 只读模拟源库与确定性种子数据，用于提前暴露跨表聚合、脏数据拦截、局部隔离与幂等恢复缺陷；**不等价于客户真实工厂验证、真实 ERP/PLM/MES/WMS/QMS 联调或生产就绪**。

## 1. 交付范围与文件清单

### Stage 1：通用只读 SQL 视图连接器

- 新增 `adapters/sql_readonly.py`
  - `SqlReadonlyConnectorPlugin`，`connector_type="sql-readonly"`，能力 `["read","incremental","health"]`。
  - 只读边界：`file:<绝对路径>?mode=ro` + `PRAGMA query_only=ON` + `PRAGMA trusted_schema=OFF`；加载期拒绝多语句、写/管理关键字与非 SELECT/WITH；SQLite authorizer 仅放行白名单函数、声明表白名单列与只读 SELECT；每次调用新建连接。
  - 查询配置：`sql`、`recordIdColumn`、`sourceTable`、`sourceVersionColumn`、`cursorTimeColumn`、`cursorIdColumn`、`cursorTimeFormat`（`local`/`utc`）、`cursorIdType`（`text`/`integer`）、`incremental`、`shape`（`items`/`item`）、`filters`、`hooks`/`normalize`、`maxRows`、`pageSize`、`timeoutMs`。
  - 复合游标：`"{cursor_ts}|{record_id}"`（首个子串为规范时间，记录键按首个 `|` 后内容处理）；增量调用先固定本轮 `MAX(cursor_time)` 高水位，再按 `(time > ? OR (time = ? AND id > ?)) ORDER BY time ASC, id ASC LIMIT ?` 分页读取；整数记录键按 `CAST AS INTEGER` 比较；游标时间、记录键空值/格式错误明确报 `E_VALIDATION`/`E_TIME_INVALID_FORMAT`。
  - 4 类白名单钩子：`trim`、`fullwidth_to_halfwidth`、`localize_to_utc`（支持 IANA 时区、`requireTz`、`dstPolicy=reject`；DST 歧义/不存在本地时间保留原值并标记 `E_TIME_MISSING_TZ`）、`parse_tolerance_text`（严格 `a±b unit` 解析，失败/未登记单位保留原值并标记 `E_MAPPING_VALIDATION`）。
  - 每个输出行附 `sourceLocation={sourceDb,sourceTable,sourceRecordId,sourceVersion,field}` 及顶层定位键；`shape="item"` 空结果抛 `E_NOT_FOUND`；超行数抛 `E_RESULT_LIMIT_EXCEEDED`；超时抛 `E_TIMEOUT`。
  - 白名单函数补充 `like`（D11 增量查询 `WHERE h.MO_NO LIKE 'WO-D11-%'` 使用）。
- 修改 `core/errors.py`：新增 `W_TIME_TRANSPORT_DELAY`、`E_RESULT_LIMIT_EXCEEDED`。

### Stage 2：5 套异构模拟源库与 D01–D15 剧本

- 新增 `simulator/dirty_db_sandbox.py`
  - 固定随机种子 `20261223`；`output/dirty_sandbox/` 下 5 个 SQLite 源库：`erp_raw.db`、`plm_raw.db`、`mes_raw.db`、`wms_raw.db`、`qms_raw.db`。
  - 表结构：ERP `MO_HDR`/`MO_DTL`/`ITEM_MST`；PLM `ROUTING_REV`/`OP_STEP`/`SPEC_PARAM`；MES `SHOP_EXEC_LOG`/`TOOL_MEAS_RAW`（含 `GW_RCV_TS_UTC`）；WMS `LOT_STOCK`/`MAT_ISSUE_TX`；QMS `INSP_SHEET`/`NCR_CASE`。
  - 种子数据与场景补丁覆盖 D01–D15，包含 `reset_sandbox_dbs`、`apply_d06_in_place_patch`、`apply_d07_late_rev1`、`apply_d09_simulation_rev2`、`apply_d10_erp_ver2`、`apply_fix`。
  - 业务辅助：`canonicalize_work_order_ref`、`evaluate_measurement_time_quality`、`aggregate_material_consumptions`、`map_inspection_sheet`、`source_input_digest`。
  - 按已确认口径落实：
    - **D04 时间质量**：`TOOL_MEAS_RAW` 增加 `GW_RCV_TS_UTC`；`DEV_TS_UTC` 对 `GW_RCV_TS_UTC` 判设备时钟偏差，`GW_RCV_TS_UTC` 对 `RCV_TS_UTC` 判采集/传输延迟；默认沿用 T10 的 `5s`，可显式覆盖（测试覆盖 15s 覆盖生效，不静默漂移）；格式错误/缺时区分别返回 `E_TIME_INVALID_FORMAT`/`E_TIME_MISSING_TZ`；传输延迟新增 `W_TIME_TRANSPORT_DELAY` 并留痕，不扩展对象 schema 的 `timeQualityStatus` 枚举（仍仅 `OK`/`CLOCK_SKEW_EXCEEDED`）。
    - **隔离定位**：不新增 Migration；隔离定位写入 `payload_json.sourceLocation`，`list_quarantine` / API 返回顶层 `sourceLocation`，字段优先取失败字段路径。
    - **D11**：10 条 ERP 增量中 8 条好工单全部生成候选并配齐 PLM 组后晋升 `rev-001`，2 条坏数据（`ITEM_CD` 空白、`QTY_PLAN="ABC"`）精准隔离，零连坐。
    - **D14**：SQL 连接器提供 `read-material-lot`（`shape=item`）/`read-material-consumptions`；`ISSUE` 正数量、`RETURN` 负数量抵扣；显式换算表 `g` 基准、`kg→g ×1000`；未知/缺失单位不静默相加。
    - **D15**：通过现有 `InspectionRecord`、`Nonconformance`、`release_quality_gate_and_as_built` 服务链路验证空壳 `PENDING`、未闭环 NCR 返回 `E_QUALITY_OPEN_NCR_BLOCKED`、关闭后放行；空壳检验单不写正式 `InspectionRecord`（schema `inspectionResult` 无 `PENDING` 枚举）。

### Stage 3：一键压测运行器、自动化验收与交接

- 新增 `scripts/run_dirty_sandbox.py`
  - 命令：`.venv\Scripts\python.exe scripts\run_dirty_sandbox.py --reset`，产物固定写入 `output/dirty_sandbox/`（5 个 `.db` + `runtime/<Dxx>/` 临时账本 + `sandbox_report.json`）。
  - 每个场景使用独立 `ControlPlaneService(runtime_dir=output/dirty_sandbox/runtime/<Dxx>, initial_env="test")`，场景间零串扰。
  - 报告顶层包含 `disclaimer`、`overallPassed`、`metrics`、`scenarios`（D01–D15 逐条预期/实际动作、实际/预期错误码、隔离定位键、受影响对象、账本变化、前置/恢复细节）、`version`、`randomSeed`、`inputDataDigest`、`generatedAt`/`finishedAt`/`runtimeMs`、`thresholds`、失败详情。
  - `overallPassed` 由逐场景断言与总门槛共同计算。
- 新增 `tests/test_dirty_multisource_sandbox.py`（26 条测试）
  - 覆盖 SQL 连接器只读/写语句/多语句阻断、未授权表列 authorizer 拒绝、`like` 与只读 CTE、只读 URI 与健康检查、超行数/单对象形状、4 类钩子与 DST 歧义/`requireTz`、同秒多记录复合游标与整数 ID 排序、超时保护、`PARTIAL` 不推进游标。
  - 覆盖沙盘确定性、5 库表结构与脏数据、D04/D14/D15 辅助、报告产物与三条红线、i18n 新错误码覆盖。
- 新增 `docs/reviews/dirty-sandbox-handoff.md`（本文件）。
- 修改 `control_plane/integration.py`
  - `_CANDIDATE_META_KEYS` 增加 `sourceLocation`；映射候选透传 `payload.sourceLocation`。
  - 新增 `_attach_source_location` 统一把隔离定位收敛到 `payload_json.sourceLocation`；`_row_to_quarantine` 返回顶层 `sourceLocation`。
  - `sync_incremental` 游标提交契约：仅当整批全部成功入账（`rejected == 0`）时推进并持久化游标；`FAILED` 保持旧游标；`PARTIAL` 保留旧游标（本次返回 `cursor=current_cursor`、保留 `nextCursor` 供诊断），下一次同步从旧游标重放，已成功记录依靠数据集幂等去重，未成功记录不会因游标前移而丢失。
- 修改 `control_plane/static/i18n.js`
  - `assemblyError` 词典补充 v0.7 涉及的中文业务映射：`E_MAPPING_VALIDATION`、`E_AUTHORITY_VIOLATION`、`E_UNIT_MISSING`、`E_UNIT_UNREGISTERED`、`E_POINT_UNREGISTERED`、`E_QUALITY_OPEN_NCR_BLOCKED`、`E_TIME_INVALID_FORMAT`、`E_TIME_MISSING_TZ`、`E_DATASET_VERSION_CONFLICT`、`W_TIME_CLOCK_SKEW`、`W_TIME_TRANSPORT_DELAY`、`E_RESULT_LIMIT_EXCEEDED`。
- 更新 `docs/specs/README.md`：v0.7 状态更新为已实施待复核。

## 2. 增量同步与跨表一致性契约（规格 §7 落地说明）

1. **变更捕获**：增量源表为可更新快照表（ERP `MO_HDR`、PLM `ROUTING_REV`、MES `SHOP_EXEC_LOG`、QMS `INSP_SHEET`/`NCR_CASE`），更新同一业务记录时 `UPD_TS_LOCAL` 推进；无版本列的表使用规范化行内容 SHA-256 前 16 位作为 `content:<hex>` 来源版本。
2. **高水位与分页**：连接器每次 `incremental` 调用先固定 `MAX(cursor_time)`，分页仅读取 `<= watermark` 的记录，再按 `(cursor_time, cursor_id)` 升序推进；`cursorTimeFormat=local` 严格 `YYYY-MM-DD HH:MM:SS`，`utc` 强制 `...Z`；复合游标两列空值或格式错误明确报错。
3. **父子表一致性**：ERP `MO_HDR` 查询附带 `detail_count` 子查询，D05A 主表已读但无 `MO_DTL` 时在映射前隔离 `E_ASSEMBLY_GROUP_INCOMPLETE`，不生成候选；PLM `ROUTING_REV`/`OP_STEP`/`SPEC_PARAM` 按 `(routeId, revNo)` 聚合，PLM 缺 `frozenToleranceSpecs` 时拼装层返回 `E_ASSEMBLY_GROUP_INCOMPLETE` 且不标组就绪；父子版本不一致或迟到旧版由拼装层 `E_ASSEMBLY_STALE_SOURCE_VERSION` 拦截。
4. **恢复与幂等**：`sync_incremental` 仅在整批成功时提交游标，`PARTIAL`/`FAILED` 不推进；数据集按 `connector_id + source_record_id + source_version` 幂等，重复投递/重放不新增业务副作用；D13 通过显式批次重放验证幂等，并保留两条独立返工履历。
5. **源库元数据**：每张表主键即稳定记录键，`sourceTable`/`sourceRecordId`/`sourceVersion`/`sourceLocation` 随行输出；D06 原地修改同版内容由拼装层 `E_ASSEMBLY_VERSION_CONTENT_CONFLICT` 拦截。

## 3. 验证结果（2026-12-23 实测）

| 验证项 | 命令 | 结果 |
| :--- | :--- | :--- |
| 离线契约与矩阵校验 | `.venv\Scripts\python.exe scripts\validate_contracts.py` | `overall_passed=True`，8/8 PASS（含 `core_dependency_isolation`、`authority_matrix_static_gate`） |
| 一键脏数据沙盘压测 | `.venv\Scripts\python.exe scripts\run_dirty_sandbox.py --reset` | `overallPassed=True`，`failedScenarios=[]`；D01–D15 全部通过 |
| v0.7 专项测试 | `.venv\Scripts\python.exe -m pytest tests\test_dirty_multisource_sandbox.py -q` | **26 passed** |
| v0.6 专项回归 | `.venv\Scripts\python.exe -m pytest tests\test_multi_source_assembly.py -q` | **23 passed** |
| 前端对齐回归 | `.venv\Scripts\python.exe -m pytest tests\test_ui_candidate_alignment.py -q` | **5 passed** |
| 全量离线回归 | `.venv\Scripts\python.exe -m pytest tests -m "not integration and not e2e" -q` | **154 passed, 11 deselected** |
| 前端 JS 语法检查 | `node --check control_plane\static\governance-integration-v2.js`、`node --check control_plane\static\i18n.js` | 均 exit 0 |

### 沙盘报告关键指标（`output/dirty_sandbox/sandbox_report.json`）

- 预期动作符合率：15/15 = 1.0，`failedScenarios=[]`（按拒绝/隔离/告警/冲突/去重分类统计，未将告警/去重强行计作拒绝）。
- 合法数据通过率：32/32 = 1.0（含 D11 8 条合法工单全部晋升 rev-001、其余场景正常控制样本）。
- 脏数据拦截/捕获：25/25 = 1.0（分场景类别判定）。
- 误隔离数：0；脏数据漏网数：0；账本污染数：0。
- 隔离定位完整率：18/18 = 1.0（含 `sourceDb/sourceTable/sourceRecordId/field/sourceVersion` 与稳定错误码）。
- 恢复与幂等：修复后恢复成功 23/23；重复副作用数 0；已有成功记录重复创建数 0。
- 输入数据哈希 `inputDataDigest` 已写入报告；5 个源库 `.db` 与 15 个场景临时账本均已生成。

## 4. 构造说明与边界（如实记录）

1. **D06 构造**：`ingest_dataset` 对同 `connector_id + source_record_id + source_version` 的载荷变化会先报 `E_DATASET_VERSION_CONFLICT`，因此 D06 重放候选使用 `source_record_id="WO-D06#revision-replay"`、保持 `source_version="1"` 进入拼装层，命中期望的 `E_ASSEMBLY_VERSION_CONTENT_CONFLICT`。
2. **D10 终态前置**：正式工单晋升后通过 `ledger.upsert_cdm_object_and_outbox` 写入 `COMPLETED` 终态（`rev-002`）作为沙盘前置，再由 ERP `VER_NO=2` 验证 `E_ASSEMBLY_TERMINAL_STATE_BLOCKED`。
3. **D14 范围**：采用只读 SQL 连接器读取 + 等价数量平衡函数 `aggregate_material_consumptions` 验证；未改造既有 PC-6 `LotImpactService._ensure_connectors` 的 `SimulatorRestConnector` 硬编码连接器注入。
4. **D15 范围**：空壳检验单只在映射层维持 `PENDING`，不写正式 `InspectionRecord`；关闭 NCR 与回填检验结论通过现有账本/质量门服务链路验证。
5. **D07 迟到旧版**：PLM 路由读取需显式指定 `routeId=ROUTE-D07, rev=1` 回放；正常聚合查询按最大 `REV_NO` 选择最新路线。
6. **未重跑范围**：本轮未重跑 Docker 集成测试（原 5 条）与真实浏览器 E2E（原 6 条）；本次仅修改 `i18n.js` 静态映射与后端沙盘相关代码，未改动页面交互结构。真实 ERP/PLM/MES/WMS/QMS 联调、真实工厂现场数据与生产运维不在 v0.7 沙盘范围内。
7. **Git 状态**：按协作约定本轮未执行 `git add/commit/push`；工作区改动包含 `adapters/sql_readonly.py`、`simulator/dirty_db_sandbox.py`、`scripts/run_dirty_sandbox.py`、`tests/test_dirty_multisource_sandbox.py`、`docs/reviews/dirty-sandbox-handoff.md`、`docs/specs/README.md`、`control_plane/integration.py`、`control_plane/static/i18n.js`、`core/errors.py` 以及未提交的 `docs/specs/v0.7_dirty_multisource_db_sandbox_spec.md`。