# CDM_UNS v0.8 第三方审计整改及 v0.7 遗留项交接报告

| 项目 | 内容 |
| --- | --- |
| 日期 | 2026-12-27 |
| 基准提交 | `c62d1b4`（`feat(v0.7): add dirty multi-source DB sandbox`） |
| 工作目录 | `C:\AI\CDM_UNS` |
| 规格依据 | [v0.8 审计整改规格](../specs/v0.8_audit_remediation_spec.md)、[第三方审计报告](third-party-audit-report.md)、[v0.7 验证改动清单](v0.7-validation-action-items.md) |
| 执行范围 | AUDIT-001～007（R1–R7）+ v0.7 §2.1 / §2.3 / §2.4 遗留项 + 全量回归 + 文档同步 |
| Git 状态 | **未执行 `git commit` / `git push`**，等待用户确认后提交 |

---

## 一、前置决策执行情况

1. **脏数据沙盘文件选 A（恢复留作内部体检、打包严格剔除）**
   - 仅对 3 个路径执行 `git restore scripts/run_dirty_sandbox.py simulator/dirty_db_sandbox.py tests/test_dirty_multisource_sandbox.py`，未使用 `git checkout -- .` 或 `git reset --hard`。
   - R5 在发布包中严格排除这 3 个路径及任何文件名含 `dirty_sandbox` 的路径，保留 `adapters/sql_readonly.py`。
   - 本轮审计整改回归用例全部独立写入 `tests/test_audit_remediation.py`，不依赖这 3 个沙盘文件。
2. **R1 来源信任锚点收紧并迁移旧测试**
   - 连接器配置 `enforcedDataOrigin` 成为唯一权威来源；未配置锚点时，报文自报 `production` 强制降级为 `synthetic_demo` 并标注 `originDowngraded=true`，未保留“报文自报即生产”的后门。
   - 迁移 `tests/test_multi_source_assembly.py` 与 `tests/e2e/support.py` 为“先注册 `enforcedDataOrigin="production"` 连接器再送生产数据”。

---

## 二、AUDIT-001～007 整改明细

| 审计项 | 规格项 | 实现与改动文件 | 关键行为 |
| --- | --- | --- | --- |
| AUDIT-001 | R1 来源信任锚点 | `control_plane/integration.py`、`core/errors.py`、`control_plane/static/i18n.js`、`scripts/run_dirty_sandbox.py`、`tests/test_multi_source_assembly.py`、`tests/e2e/support.py`、`tests/e2e/test_multi_source_e2e.py` | 支持 `enforcedDataOrigin`（`production` / `synthetic_demo` / `simulation`），`register_connector` / `register_plugin` 同时兼容 `enforced_data_origin` 别名；已配置时强制取配置，报文自带不一致则隔离并报 `E_GOV_ORIGIN_OVERRIDE_FORBIDDEN`；未配置时仅允许降级并标 `originDowngraded=true`；非生产维持 `candidate_not_approved`。`i18n.js` 已补中文业务映射。 |
| AUDIT-002 | R2 公差语义校验 | 新增 `core/business_rules.py`；`control_plane/integration.py`、`control_plane/assembly.py`、`core/errors.py`、`control_plane/static/i18n.js` | 纯函数校验 `lowerLimit <= upperLimit`、`targetValue` 落界内、拒绝 `NaN`/`Infinity`/布尔、`engineeringUnit` 去空白非空、同工单 `pointId` 不重复；接入 `validate_mapping_definition` 预检、单源 `promote_candidate` 路径与 `assembly.py` 最终合成校验；错误码 `E_TOLERANCE_*` 均有中文映射。 |
| AUDIT-003 | R3 身份一致性 | `control_plane/app.py`、`docs/releases/known-limitations.md`、`tests/test_audit_remediation.py`、`tests/test_ui_candidate_alignment.py` | 所有带 `actor`/`role` 写请求模型字段改为 `Optional[str] = None`；`_resolve_identity_parts` / `_resolve_request_identity` / `_require_api_action` 共享解析；只头或只体沿现状，两者同时提供且不一致返回 `400 E_IDENTITY_CONFLICT`，并写结构化日志 `identity_conflict` 与审计 `IDENTITY_CONFLICT_BLOCKED`。前端 `app.js` 请求头与请求体同源已核对，未改动。既有越权用例改为断言 `400 E_IDENTITY_CONFLICT`（规格明确行为变化，非静默放宽）。`known-limitations.md` 已声明请求头身份仅为候选版最小角色切换，不等同企业认证（SSO/OIDC）。 |
| AUDIT-004 | R4 业务编码规范 | `profiles/schemas/common/metadata.schema.json`、`profiles/schemas/objects/*.schema.json`（9 个对象）、`control_plane/integration.py`、`core/errors.py`、`control_plane/static/i18n.js`、`core/business_rules.py` | `BusinessCode` 定义（1–128 字符、无 `\x00-\x1F`/`\x7F` 控制字符、首尾无空白）应用于 `BaseEntity.id` 及 WorkOrder/MaterialLot/ProductSN/BOPRoute/OperationDefinition/OperationExecution/PhysicalAsset/Nonconformance/QualityGateRelease 的业务编码字段；摄取 `_validate_field_value` 同步拒绝并隔离为 `E_BUSINESS_CODE_INVALID`。既有正例与 `data/` 样本通过 `validate_contracts.py` 8/8。边界说明：映射定义显式配置的 `trim` 等清洗规则属于既有数据规范化（如既有 PC-3 正例 `" wo-001 "` 经 `trim+uppercase` 归一为 `"WO-001"`）；未经清洗或直接校验的原始字段首尾空格会被拒绝，Schema 与纯函数校验亦拒绝首尾空白。 |
| AUDIT-005 | R5 发布包排除 | `control_plane/release_package.py` | `EXCLUDED_RELEASE_PATHS` 增加 3 个沙盘路径，并增加文件名含 `dirty_sandbox` 的通配排除；保留 `adapters/sql_readonly.py` 及其通用测试。 |
| AUDIT-006 | R6 CLI 输出编码 | `scripts/deploy.py`、`tests/test_pc7_candidate_acceptance.py`、`tests/test_pc5_deployment_security.py`（保留既有本地修复） | `deploy.py` 3 处 `json.dumps` 改为 `ensure_ascii=True`，保留 `reconfigure` 附加防护；`test_pc7` 子进程显式 `encoding="utf-8"` 并传 `PYTHONUTF8=1`；全仓 `subprocess.run(..., text=True)` 核对后均已有 UTF-8 约束。 |
| AUDIT-007 | R7 本地连接器代理隔离 | 新增 `adapters/network_policy.py`；`adapters/iotdb_writer.py`、`adapters/simulator_rest.py`、`docs/operations/simulator-usage.md` | 回环/本机/容器内地址（`127.0.0.1`、`localhost`、`::1`、Docker 单标签服务名）默认 `trust_env=False`，非本机地址保持环境代理继承；支持连接器配置 `trustEnv`/`trust_env` 覆盖；连接失败错误信息补充“检测到环境代理变量，请核对 NO_PROXY 设置”；使用文档补充代理说明。 |

---

## 三、v0.7 遗留项闭环

1. **§2.1 生产 PLM 只读视图生命周期过滤说明**
   - `adapters/sql_readonly.py` 使用规范中明确生产 PLM 只读视图必须显式过滤生命周期状态（如 `STATE = 'RELEASED'` / 批产冻结版本）。
   - 新增 `docs/operations/sql-readonly-connector-guide.md`，提供客户接入示例配置与过滤条件说明。
2. **§2.3 未裁决冲突快照**
   - `scripts/run_dirty_sandbox.py` 新增 `--keep-conflict-snapshots`；D06、D09 在自动裁决前通过 SQLite backup 复制账本并保留配置，生成 `output/dirty_sandbox/runtime/D06_pending`、`output/dirty_sandbox/runtime/D09_pending`，场景明细与 `sandbox_report.json` 的 `conflictSnapshots` 记录路径。
   - 实测快照内 `integration_quarantine` 冲突记录的隔离载荷含 `sourceSystem` 与逐字段 `differences`。
3. **§2.4 极端脏数据用例**
   - `control_plane/integration.py` 的 `_validate_field_value` 补齐 `targetQuantity <= 0` 拒绝；`tests/test_dirty_multisource_sandbox.py` 新增：
     - `test_extra_non_positive_qty_plan_is_quarantined`（`-10`、`0` 隔离，无候选，`E_MAPPING_VALIDATION`）
     - `test_extra_incremental_half_batch_partial_cursor_and_idempotent_resume`（10 条第 5 条脏数据返回 `PARTIAL`、游标停留旧位；修复重跑后幂等去重并推进游标）
     - `test_keep_conflict_snapshots_retains_unresolved_ledgers`（快照存在、隔离载荷字段完整）
   - 同步在 `_record_quarantine` 的 `json.dumps` 中增加 `default=str`，保证脏数据包含不可 JSON 序列化值（如 SQLite BLOB）时仍能落隔离记录而不是让整批同步崩溃。
4. **既有 6 个本地修复文件核查**
   - 以下改动均已保留并通过全量回归复核：
     - `control_plane/assembly.py`（隔离载荷 `sourceSystem` 与逐字段 `differences`，另接入 R2 最终校验）
     - `control_plane/static/governance-integration-v2.js`（来源系统中文兜底显示与冲突差异表）
     - `control_plane/static/index.html`（脚本缓存版本更新）
     - `scripts/deploy.py`（UTF-8 `reconfigure` 防护，另加 R6 `ensure_ascii=True`）
     - `tests/test_multi_source_assembly.py`（冲突差异与前端契约断言，另完成 R1 迁移）
     - `tests/test_pc5_deployment_security.py`（子进程 UTF-8 环境变量）

---

## 四、本轮改动文件清单（相对仓库根目录）

**新增**

- `core/business_rules.py`
- `adapters/network_policy.py`
- `docs/operations/sql-readonly-connector-guide.md`
- `tests/test_audit_remediation.py`
- `docs/reviews/audit-remediation-handoff.md`（本报告）

**修改**

- 核心与适配器：`core/errors.py`、`adapters/iotdb_writer.py`、`adapters/simulator_rest.py`、`adapters/sql_readonly.py`
- 控制面：`control_plane/app.py`、`control_plane/assembly.py`、`control_plane/integration.py`、`control_plane/release_package.py`、`control_plane/static/governance-integration-v2.js`、`control_plane/static/i18n.js`、`control_plane/static/index.html`
- 契约 Schema：`profiles/schemas/common/metadata.schema.json`、`profiles/schemas/objects/{BOPRoute,MaterialLot,Nonconformance,OperationDefinition,OperationExecution,PhysicalAsset,ProductSN,QualityGateRelease,WorkOrder}.schema.json`
- 脚本与部署：`scripts/deploy.py`、`scripts/run_dirty_sandbox.py`
- 测试：`tests/test_audit_remediation.py`（新增）、`tests/e2e/support.py`、`tests/e2e/test_multi_source_e2e.py`、`tests/test_dirty_multisource_sandbox.py`、`tests/test_multi_source_assembly.py`、`tests/test_pc5_deployment_security.py`、`tests/test_pc7_candidate_acceptance.py`、`tests/test_ui_candidate_alignment.py`
- 文档：`docs/operations/dirty-sandbox-verification-checklist.md`、`docs/operations/simulator-usage.md`、`docs/releases/known-limitations.md`、`docs/operations/sql-readonly-connector-guide.md`（新增）、`docs/reviews/audit-remediation-handoff.md`（新增）

> 说明：工作区中 `docs/README.md`、`docs/specs/README.md`、`docs/backlog.md`、`docs/reviews/third-party-audit-report.md`、`docs/reviews/v0.7-validation-action-items.md`、`docs/specs/v0.8_audit_remediation_spec.md` 为开工前已有未提交/未跟踪文件，本轮未改写其内容。

---

## 五、交付前验证与实测结果

以下均在工作目录 `C:\AI\CDM_UNS` 使用 `.venv\Scripts\python.exe`（Python 3.10.11，pytest 9.2.0）执行；原始输出均来自本轮最终代码实跑。

| 序号 | 验证项 | 环境/边界 | 实测结果摘要 |
| --- | --- | --- | --- |
| 1 | `.venv\Scripts\python.exe scripts\validate_contracts.py` | 沙箱外，未改 `data/` | `Contract validation overall_passed=True`，8/8 全部 `[PASS]`（含 `core_dependency_isolation`、`authority_matrix_static_gate`、`positive_16_cdm_objects`、`negative_golden_interceptions`、`controlled_excel_csv_import`）；报告写入 `output/contract_validation_report.json`。 |
| 2 | 清除 `PYTHONUTF8`、`PYTHONIOENCODING`、`NO_PROXY` 后 `.venv\Scripts\python.exe -m pytest tests -m "not integration and not e2e" -q` | 默认中文 Windows 环境，沙箱内临时目录 | **176 passed, 11 deselected, 2 warnings in 153.43s**；0 failed，无 `PytestUnhandledThreadExceptionWarning`。 |
| 3 | `.venv\Scripts\python.exe -m pytest tests\test_audit_remediation.py -v` | 沙箱内（tmp 目录 + 本地 HTTP/SQLite/代理桩），不依赖 3 个沙盘文件 | **19 passed in 9.62s**（R1-a/b/c 3 项、R2-a/b/c 8 项、R3-a/b 2 项、R4-a/b 2 项、R5 1 项、R6 1 项、R7 2 项；无失败）。 |
| 4a | `.venv\Scripts\python.exe scripts\run_dirty_sandbox.py --reset --keep-conflict-snapshots` | 沙箱演练层，产物在 `output/dirty_sandbox/` | `overallPassed=true`、`failedScenarios=[]`、`dirtyLeakCount=0`、`ledgerPollutionCount=0`、`falseQuarantineCount=0`、`legalPassRate=1.0(32/32)`、`dirtyCatchRate=1.0(25/25)`、`recoveryAndIdempotency=23/23`；`sandbox_report.json` 的 `conflictSnapshots` 含 `D06_pending`、`D09_pending`，两目录与 `test_ledger.db` 均存在。 |
| 4b | `.venv\Scripts\python.exe -m pytest tests\test_dirty_multisource_sandbox.py -v` | 沙箱演练层 | **29 passed in 26.83s**（含原有 26 项 + 3 项新增 §2.3/§2.4 用例），0 failed。 |
| 5 | Docker 服务已在线（`cdm-uns-iotdb`、`cdm-uns-emqx`、`cdm-uns-simulator` 均 Up healthy），**不设置 `NO_PROXY`** 运行 `.venv\Scripts\python.exe -m pytest tests -m integration -q` | 沙箱外 Docker 集成环境；本轮未重启容器，仅复用已健康服务 | **5 passed, 182 deselected in 45.38s**，验证 R7 本机地址不受环境代理影响。 |
| 6 | `.venv\Scripts\python.exe -m pytest tests\e2e -q`（含增强后的冲突卡片断言） | 真实浏览器 E2E | **6 passed in 40.35s**（最终代码复跑；含 `test_conflict_quarantine_notice_authorization_and_resolution_linkage` 对“冲突来源系统 / 企业资源计划系统 / 冲突字段组 / 当前生效值 / 本次传入值”的断言）。覆盖前端冲突卡片三段式、来源系统与差异表、隔离区提示、权限与裁决联动。 |
| 7 | `.venv\Scripts\python.exe scripts\package_release.py --output-dir output\releases --version 0.2.0` 并核对 manifest 与 zip | 产物在 `output/releases/` | 生成 `cdm-uns-product-candidate-0.2.0.zip`（2,191,297 bytes，sha256 `a76c7244…72165ce`，244 文件）及 manifest；核对结果 `manifest_dirty=[]`、`zip_dirty=[]`、`sql_readonly=['adapters/sql_readonly.py']`；3 个沙盘文件均未进入发布包。 |
| 8 | 复跑 `output\third_party_audit\adversarial_audit.py` | 第三方原始脚本，未修改 | 脚本返回 **10 PASS / 3 FAIL**：`data_origin_self_report` PASS（候选 `dataOrigin=synthetic_demo`）；`identity_header_body_split` PASS（400 `E_IDENTITY_CONFLICT`）；`release_package_exclusion` PASS（`leaked=[]`）。3 条 FAIL 均为脚本对“已抛错拦截/已隔离无候选”的判定口径限制，**实际行为均为已拦截**：`dirty_reversed_tolerance` 抛出 `AssemblyPromoteError(E_TOLERANCE_INVALID_RANGE…)`；`dirty_negative_quantity` 已隔离为 `E_MAPPING_VALIDATION`（字段 targetQuantity 必须 >0）；`dirty_newline_code` 已隔离为 `E_BUSINESS_CODE_INVALID`。脚本的 PASS 分支只接受“生成候选后由后续环节拦截”或特定错误码，因此把前置抛错/前置隔离记录为 FAIL；未改动第三方脚本。 |

**附加静态检查**

- `node --check control_plane\static\governance-integration-v2.js`、`node --check control_plane\static\i18n.js`、`node --check control_plane\static\app.js`：均 exit 0。
- `tests/test_multi_source_assembly.py`：**23 passed**（R1 迁移后）。
- 清单第五步精确命令复核：R1 3 passed、R2/R4 10 passed、v0.7 §2.4 补充 2 passed、5-2 核对输出 `manifest_dirty=[]` / `zip_dirty=[]` / `sql_readonly=['adapters/sql_readonly.py']`、5-3 快照与 runner 测试 4 passed。

---

## 六、未执行项与边界说明

1. **Docker 服务启动方式**：本轮检查时 `cdm-uns-iotdb`、`cdm-uns-emqx`、`cdm-uns-simulator` 容器已处于 Up healthy 状态，直接复用执行集成测试；未执行容器重建或 `docker compose up`。
2. **发布包解压后的 `scripts\deploy.py install` / `verify`**：本轮未执行解压安装现场演练；已完成打包、manifest/zip 排除核对及离线/集成/E2E 回归。
3. **人工浏览器挂载 `D06_pending` / `D09_pending`**：未通过 8099 端口人工逐页点验；已通过自动测试核验快照存在、隔离载荷含 `sourceSystem`/`differences`，并通过 E2E 验证冲突面板与隔离区展示逻辑。
4. **R4 映射清洗边界**：业务编码字段若在映射定义中显式配置 `trim` 等清洗转换，会先归一化再去校验（这是既有 ERP 映射对前后空格的清洗约定，也是既有 PC-3 正例 `" wo-001 "` → `"WO-001"` 能通过回归的原因）；未配置 `trim` 或直接调用校验/写 Schema 时首尾空格、控制字符、超长编码均拒绝。若客户要求“源端带空格也直接隔离”，应在该连接器映射中移除 `trim` 并依赖 `BusinessCode` 校验。
5. **第三方对抗脚本判定限制**：如第 8 项所述，3 条 FAIL 是脚本口径与“前置拦截”不匹配，不代表未拦截；实际均已按 `E_TOLERANCE_INVALID_RANGE` / `E_MAPPING_VALIDATION` / `E_BUSINESS_CODE_INVALID` 拦截或隔离。AUDIT-001～005 的实际防线均已闭环。
6. **Git 提交**：按要求未执行 `git add` / `git commit` / `git push`；当前工作区改动与既有未跟踪文档保持原状，等待用户确认后再按逐路径暂存规则提交。