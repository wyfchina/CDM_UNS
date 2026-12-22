# v0.6 多源字段受控拼装开发交接说明

- 日期：2026-12-22
- 依据规格：`docs/specs/v0.6_multi_source_field_assembly_spec.md`
- 覆盖阶段：Stage 2（已提交 `415a68e`）+ 本轮 Stage 3～Stage 5
- 开发目录：`C:\AI\CDM_UNS`

## 1. 交付范围与变更摘要

### Stage 3：API、权限与冲突仲裁

1. 角色矩阵 `profiles/authorization/role_action_matrix.json`
   - 为 `governance-approver` 与 `platform-admin` 增加 `PromoteIntegrationCandidate`、`ResolveAssemblyConflict`。
   - 其余 6 个角色保持默认拒绝。
2. HTTP 接口 `control_plane/app.py`
   - `POST /api/v1/integrations/candidates/{candidate_id}/promote`：强制读取 `X-Actor-Id` / `X-Actor-Role`，执行 `PromoteIntegrationCandidate` 鉴权；成功返回 `{"passed": true, "outcome", "candidate", "assembly"}`；409 返回 `errorCode / error / quarantineId / assembly`。
   - `GET /api/v1/integrations/assemblies`：按 `targetKind`、`status` 过滤拼装列表与汇总计数。
   - `GET /api/v1/integrations/assemblies/{target_kind}/{target_id}`：查询单对象拼装状态、贡献片段、最新血缘与计算字段。
   - `POST /api/v1/integrations/assemblies/{target_kind}/{target_id}/resolve-conflict`：经 `BusinessActionService` 执行 `ResolveAssemblyConflict`，支持幂等键持久化、角色鉴权与审计。
   - `GET /api/v1/ledger/objects/{target_kind}/{target_id}/revisions/{revision}/provenance`：查询指定正式修订的字段血缘与哈希。
3. 服务层 `control_plane/integration.py`
   - `promote_candidate(..., role=None, enforce_authorization=False)`：服务层支持强制角色鉴权；HTTP 路由固定传 `enforce_authorization=True`。
   - 新增 `resolve_assembly_conflict(...)`。
4. 冲突裁决引擎 `control_plane/assembly.py`
   - `KEEP_CURRENT_ACTIVE`：冲突片段与候选置 `REJECTED`，隔离记录置已处置，清理冲突锁；有正式修订时恢复 `PROMOTED`（首次基线冲突会补齐 `EXISTING_OFFICIAL_BASELINE` 占位贡献并写基线血缘），缺失必需组时恢复 `INCOMPLETE`。
   - `ACCEPT_INCOMING_AS_NEXT_REVISION`：要求非空 `reason`，将冲突片段置 `ACTIVE`、原同组活跃片段置 `SUPERSEDED`，补建基线其余必需组占位贡献，齐备时原子生成下一严格递增正式修订并置候选 `PROMOTED`，缺组时置 `INCOMPLETE` 与 `STAGED_IN_ASSEMBLY`。
   - `E_ASSEMBLY_ORIGIN_MIX_FORBIDDEN` 来源混拼红线禁止强行接受（409）。
   - 裁决成功/拒绝均写审计；冲突裁决错误优先级先校验动作合法性，再校验当前是否存在待裁决冲突。

### Stage 4：前端控制面与业务人话对齐

1. `control_plane/static/governance-integration-v2.js`
   - 仅 `READ_ONLY_CANDIDATE` 展示提升按钮，移除 `!candidate.promotedAt` 兜底。
   - 提升成功按 `outcome` 分支提示：`STAGED_INCOMPLETE`（列出缺失组中文名）、`BASELINE_ADOPTED`、`IDEMPOTENT_REPLAY`、`PROMOTED`；失败保留候选详情卡片、统一错误框与 `quarantineId` 隔离提示，并刷新隔离记录与拼装面板。
   - 在候选区与隔离区之间新增「多源拼装进度与血缘」面板：状态徽标、字段组就绪芯片、最新正式修订号。
   - 新增逐字段来源与计算口径表：默认业务视角区分外部系统权威写入、现场受控动作写入、系统自动计算（只读）；技术字段统一收敛到技术契约折叠区。
   - 新增冲突裁决三段式卡片（什么时候触发 → 系统会做什么 → 现场怎么处理）：保留现有有效版本 / 填写理由后确认生成新修订；来源混拼红线禁用后者；请求走全局 `apiJson` 并携带 `idempotencyKey`。
2. `control_plane/static/i18n.js`
   - 补齐候选状态、拼装状态、贡献片段状态、字段组、字段中文名、来源模式、处理结果与全部 12 个 `E_ASSEMBLY_*` 错误码中文映射，并提供 `zhAssemblyStatus / zhAssemblyGroup / zhAssemblyField / zhAssemblyOriginMode / zhAssemblyOutcome / zhAssemblyError`。
3. `control_plane/static/identity.js`
   - 增加 `PromoteIntegrationCandidate` 与 `ResolveAssemblyConflict` 动作中文名称。
4. `control_plane/static/index.html`
   - 同步更新 `i18n.js`、`identity.js` 缓存版本号至 `20261222d`，`governance-integration-v2.js` 至 `20261222e`，`styles.css` 至 `20261222h`。

### Stage 5：测试与交接

- `tests/test_multi_source_assembly.py` 增加：
  - A11 冲突裁决闭环（`KEEP_CURRENT_ACTIVE`、`ACCEPT_INCOMING_AS_NEXT_REVISION`、来源混拼强接拒绝、基线冲突恢复、reason 与非法动作校验）
  - A19 HTTP 晋升/查询/裁决鉴权、409 结构、幂等重放与血缘查询
  - A21 前端业务文案、分支提示、12 个错误码词典与脚本缓存版本静态契约
- `tests/e2e/test_multi_source_e2e.py` 增加真实浏览器 E2E：候选提升、冲突裁决与角色授权、来源混拼红线、1440/1280/390 三视口排版联动；报告见 `docs/reviews/e2e-regression-report.md`。
- A12 由既有回归测试覆盖：`test_pc1_consistency.py`、`test_pc3_semantics.py`、`test_pc4_closed_loop.py`、`test_pc5_deployment_security.py` 等全部通过。

## 2. 验证结果（本轮实测）

| 验证项 | 命令 | 结果 |
| :--- | :--- | :--- |
| 离线契约与矩阵校验 | `.venv\Scripts\python.exe scripts\validate_contracts.py` | `overall_passed=True`，8/8 PASS（含 `authority_matrix_static_gate`） |
| 前端语法检查 | `node --check control_plane\static\i18n.js`、`identity.js`、`governance-integration-v2.js` | 全部通过（exit 0） |
| v0.6 专项测试 | `.venv\Scripts\python.exe -m pytest tests\test_multi_source_assembly.py -q` | 21 passed（覆盖 A01–A23 中全部自动化断言，含 A11/A19/A21） |
| 前端对齐回归 | `.venv\Scripts\python.exe -m pytest tests\test_ui_candidate_alignment.py -q` | 5 passed |
| 全量离线回归 | `.venv\Scripts\python.exe -m pytest tests -m "not integration and not e2e" -q` | **126 passed, 11 deselected** |
| 真实浏览器 E2E | `.venv\Scripts\python.exe -m pytest tests\e2e -q` | **6 passed**（见 `docs/reviews/e2e-regression-report.md`） |
| 集成 / 模拟器测试 | `.venv\Scripts\python.exe -m pytest tests -m integration -q` | **5 passed**（含 `test_pc2_simulator_integration.py`、`test_pc3_simulator_integration.py`、`test_pc4_simulator_integration.py`、`test_integration_t01_t10.py`，Docker 容器 `cdm-uns-simulator` / `cdm-uns-emqx` / `cdm-uns-iotdb` 均健康） |
| 关键阶段回归 | `pytest tests\test_pc1_consistency.py tests\test_pc3_semantics.py tests\test_pc4_closed_loop.py tests\test_pc5_deployment_security.py -q` | 全部通过 |

## 4. 未执行 / 遗留事项（如实说明）

1. **前端浏览器实测**：已完成，见 `docs/reviews/e2e-regression-report.md` 与 `docs/reviews/e2e/` 截图；`tests/e2e` 6 passed，三视口排版联动通过。
2. **提交与推送**：本轮 Stage 3～Stage 5 已提交；本轮 E2E 与排版修复以最新 Git 日志为准。