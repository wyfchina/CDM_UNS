# 候选版 UI 对齐开发交付说明（审核交接）

- 项目目录：`C:\AI\CDM_UNS`
- 分支：`main`
- 状态：本交接文档已纳入版本控制，提交后工作区干净；本地 `main` 领先 `origin/main` 5 个提交，尚未推送到 GitHub 远程仓库
- 交付提交：
  - `61c5f71` `feat(ui): align candidate workbench with v0.5 UI spec`
  - `45312df` `fix(workbench): make sample work order import idempotent`
  - `a734f41` `fix(ui): improve select contrast and modal scrolling`
  - `a18eed5` `fix(review): enforce import revision conflict and workbench identity headers`
  - 本交接文档同步提交（文档与仓库状态对齐）
- 需求依据：`docs/specs/v0.5_candidate_ui_alignment_spec.md`（该文件的既有修改已随 `61c5f71` 保留提交）

## 1. 交付背景

本交付基于 `docs/specs/v0.5_candidate_ui_alignment_spec.md`，补齐 PC-0～PC-7 产品候选版界面，并将新增后端能力接入前端；同时按反馈修复了样例导入、连接器展示、下拉框对比度与弹窗滚动问题。

本轮不包含 v0.4 3D/Blender 设计，也不改变 PC-0～PC-7 已形成的底层业务规则与审计边界。

## 2. 更改内容

### 2.1 候选版 UI 对齐（`61c5f71`）

#### 身份与统一错误处理

- 新增 `control_plane/static/identity.js`：
  - 顶栏支持 8 个角色切换；
  - 提供“范围”弹层展示当前角色可操作动作；
  - 使用 `cdm_uns_identity_v1` 保存本地身份；
  - 派发 `cdm:actor-changed` 事件通知当前页面刷新。
- `control_plane/static/app.js`：
  - `apiJson` 统一附加 `X-Actor-Id`、`X-Actor-Role` 请求头；
  - 捕获响应头 `X-Request-Id`；
  - 归一化 `{errorCode, detail, report}`、`{error}`、422 `validation/errors/issues`、502 `result.batch` 等错误体；
  - 403 根据 `report.issues[].context.action` 提示应切换的角色；
  - `renderApiErrorBox` 支持按请求编号跳转运维日志定位。
- 新增 `control_plane/static/candidate-ui.js`，提供转义、状态徽标、技术详情折叠、候选版边界声明等公共 UI 工具。

#### 新增/重写业务页面

- `control_plane/static/closed_loop.js`
  - 场景与连接器摘要、运行表单、运行历史、步骤明细、续跑恢复；
  - 来源修订与异步事件放入高级折叠区；
  - 写操作前二次确认，不存储或展示凭据明文。
- `control_plane/static/traceability.js`
  - 产品下拉/快捷芯片、制造履历查询、404 专属提示；
  - 工单快照隔离提示、全链路溯源标记、单件实装谱系、工序时间轴；
  - 参数超差、时间质量异常、检验不合格与待确认标识；
  - 未关闭不合格项提示与单件质量包导出。
- `control_plane/static/lot_impact.js`
  - 批次列表与场景引导；
  - 同步、评估、处置、围堵、关闭及幂等键复用；
  - 三段式缺口阻断说明、数量平衡与受影响单件表；
  - “事件重算”子页签与事件处理结果展示。
- `control_plane/static/deployment.js`
  - 改造为运维页签下的“部署与安全 / 备份与日志”两个子面板；
  - 展示部署编号、版本、环境、企业/站点、当前场景、存活/就绪状态、验证状态及存储说明；
  - 凭据管理不保存/不回显 secret，输入使用 password；
  - 轮换/吊销凭据增加二次确认。
- `control_plane/static/governance-integration-v2.js`
  - PC-1 变更单列表、新建、详情、审批、应用、激活、回滚及冲突/失效处理；
  - PC-3 六个子页签：连接器与健康、调用与对账、数据集与同步、映射工作台、候选与隔离、接入即分析；
  - 接入真实 `/api/v1/integrations/*` 接口，验证 422 映射校验问题展示；
  - 候选只读声明与不可直接进入正式事实提示。

#### 导航、样式与国际化

- `control_plane/static/index.html`
  - 顶栏增加身份胶囊；
  - 工厂导航保留闭环、履历、批次影响分析；
  - 移除独立 `ops-deploy` 导航，在运维页签内增加三个子页签；
  - 静态资源版本统一更新。
- `control_plane/static/styles.css`
  - 补充身份切换、范围弹层、错误框、三段式说明、时间轴、表单控件、响应式及 1280/1360px 顶栏适配样式。
- `control_plane/static/i18n.js`
  - 补齐角色、审计动作、状态、来源系统、集成操作等枚举映射；
  - 未知枚举保留原值并标注“（未识别）”。
- 删除废弃的 `control_plane/static/governance-integration.js`。

#### 后端辅助接口与测试

- `control_plane/app.py`
  - `GET /api/v1/authorization/roles`
  - `GET /api/v1/closed-loop/runs`
  - `GET /api/v1/lot-impact/lots`
  - `GET /api/v1/traceability/products`
- `control_plane/closed_loop.py`：新增 `list_runs(limit=20)`。
- `control_plane/lot_impact.py`：新增 `list_lots(limit=50)`。
- 新增 `tests/test_ui_candidate_alignment.py`，覆盖：
  - 角色接口及 8 个角色范围；
  - 身份请求头授权与无权 403；
  - 只读辅助接口；
  - `index.html` 入口与脚本引用；
  - 前端静态契约、i18n 映射、凭据不落 secret 等约束。

### 2.2 样例工单导入幂等与连接器展示修复（`45312df`）

- `adapters/excel_importer.py`：
  - 已存在同一工单对象及全部规范关系边时，重复导入直接视为成功；
  - 对象已存在但缺少部分关系边时，仅补齐缺失关系，不重复写入 Outbox；
  - 已存在 ProductSN 时不重复 upsert；
  - 解决重复点击“导入样例工单”返回 400（`E_REL_DUPLICATE_EDGE`）的问题。
- `control_plane/static/i18n.js`：
  - 补充 `DEVICE_GATEWAY`（设备接入网关）、`TIME_SERIES`（时序数据库）、`EXCEL_ADAPTER`（受控表格导入）等名称映射。
- `tests/test_ui_candidate_alignment.py`：
  - 新增首次导入与重复导入均返回 200 的幂等测试。

### 2.3 下拉框对比度与弹窗滚动修复（`a734f41`）

- `control_plane/static/styles.css`：
  - 深色主题启用 `color-scheme: dark`，浅色主题启用 `color-scheme: light`；
  - 原生 `select option` 显式设置主题背景与文字颜色；
  - 顶栏下拉框统一使用深色选项背景/浅色文字；
  - 弹窗增加 `max-height: calc(100vh - 40px)`、`overflow-y: auto`；
  - 遮罩层支持纵向滚动并启用 `overscroll-behavior: contain`；
  - 验证状态弹窗最大宽度调整为 940px，内部表格增加横向滚动容器。
- `control_plane/static/app.js`：
  - 验证状态弹窗内的表格改为 `.table-wrap` 包裹，避免窄列挤压换行。
- `control_plane/static/index.html`：
  - 静态资源版本号更新为 `?v=20261222b`。

### 2.4 审核问题修复（`a18eed5`）

- **P1 样例工单同修订内容冲突拦截**：
  - `core/errors.py` 新增统一错误码 `E_REV_CONTENT_CONFLICT`；
  - `adapters/excel_importer.py` 对已存在的 `WorkOrder` 同 `id + revision` 比对排除时间戳与导入溯源后的核心业务字段（如 `targetQuantity`、`frozenToleranceSpecs`、`productSnId`、`productSn`、`adoptedBopRouteRef` 等）；
  - 内容一致才按幂等返回已存在工单；内容不同时拒绝静默覆盖，返回 `E_REV_CONTENT_CONFLICT` 并在 `context.conflictFields` 列出冲突字段；
  - `control_plane/app.py` 将修订冲突导入响应映射为 HTTP `409`，并提供顶层 `errorCode`；提升 `revision` 后的新工单可正常导入。
- **P2 试点工作台 NCR 处置与质量门放行授权一致**：
  - `control_plane/app.py` 的 `dispose_ncr`、`release_quality_gate` 新增统一身份解析：优先读取 `X-Actor-Id` / `X-Actor-Role` 请求头，缺失时回退请求体/历史默认值；
  - `QualityGateReleaseRequest` 增加可选 `actor` 字段，供请求体同步身份；
  - `control_plane/static/app.js` 两处请求体补入当前 `actor` 与 `role`，与 `_syncJsonBodyWithIdentity()`、请求头身份保持一致；
  - 顶栏切换为 `auditor`、`operator` 等无权限角色后，NCR 处置与质量门放行均返回 403，不再沿用硬编码默认质量角色。
- **P3 轻量收口**：
  - `control_plane/static/candidate-ui.js` 删除 `refreshTechDetails()` 中无返回值却被当作副作用调用的冗余 `renderTechDetails()` 语句；
  - `control_plane/static/deployment.js` 凭据表首列有标签时优先显示 `label`，将 `credentialId` 收入 `.tech-only`；无标签时回退显示 `credentialId`；凭据操作面板标题同步优先显示标签；
  - `control_plane/static/index.html` 静态资源版本更新为 `?v=20261222c`；
  - `GEMINI.md` §7 本地控制面启动端口口径由 `127.0.0.1:8090` 更正为 `127.0.0.1:8092`。

## 3. 验证结果

### 3.1 自动化测试

在当前 HEAD `a18eed5` 执行：

```powershell
Set-Location "C:\AI\CDM_UNS"
.\.venv\Scripts\python.exe -m pytest tests -q
```

结果：

```text
86 passed, 2 warnings in 93.59s (0:01:33)
```

- 相较上一版 84 项，本轮新增 2 项回归测试并通过：
  - `test_reimport_rejects_same_revision_with_changed_business_content`：同修订修改 `target_quantity` / `lower_limit` 返回 409 和 `E_REV_CONTENT_CONFLICT`，原记录与 Outbox 不被污染，提升为 `rev-002` 后可正常导入；
  - `test_workbench_ncr_and_quality_gate_enforce_identity_headers`：请求头角色优先于伪造请求体，`auditor` / `operator` 处置 NCR 或质量门放行返回 403，质量角色正常放行并记录 `qa-1` 审计。
- 全量 86 项包含 5 个 Docker/模拟器集成测试，本次全部通过。
- 5 个 Docker/模拟器集成测试用例：
  - `test_integration_t01_t10.py::test_real_emqx_and_iotdb_t01_to_t10_closure`
  - `test_pc2_simulator_integration.py::test_pc2_contract_suite_all_cases_against_docker_stack`
  - `test_pc2_simulator_integration.py::test_control_plane_consumer_accepts_simulator_event_and_ignores_duplicate`
  - `test_pc3_simulator_integration.py::test_pc3_live_simulator_connector_faults_and_mapping_flow`
  - `test_pc4_simulator_integration.py::test_pc4_live_simulator_closed_loop_and_http_traceability`
- 仅有 FastAPI/Starlette 依赖弃用警告，不影响结果。

### 3.2 静态检查

- 修改后的 `control_plane/static/*.js` 全部通过 `node --check`。
- `.\.venv\Scripts\python.exe scripts\validate_contracts.py`：7/7 PASS（`output/contract_validation_report.json`）。

### 3.3 浏览器实测

- 8092 端口页面可加载新版页面；
- 工作台展示样例工单、实测记录、异常处置队列；
- 点击“导入样例工单”成功且控制台无报错；
- 设备连接页显示 3 条连接；
- 专业系统接入页显示 3 个连接器；
- 验证状态弹窗可纵向滚动（内容高度约 2449px，容器可视高度约 657px，`overflow-y: auto`）；
- 身份下拉选项计算样式：背景 `rgb(30, 40, 48)`、文字 `rgb(238, 242, 245)`。

## 4. 运行环境说明

- 8092 端口此前运行旧目录 `C:\AI\GPT\CDM_UNS` 下的旧进程，服务旧版页面且 `/api/v1/health`、`/api/v1/authorization/roles` 等接口返回 500，导致工作台空白、连接和示例数据不可见。
- 已停止旧进程并从 `C:\AI\CDM_UNS` 重新启动控制面服务；当前 8092 由新目录进程提供。
- 后续启动请使用 `C:\AI\CDM_UNS\CDM_UNS.bat`，不要使用旧目录启动脚本。
- 旧目录 `C:\AI\GPT\CDM_UNS` 未做修改。
- 本地持久化运行库已导入样例工单并包含示例实测/异常数据，属于本地运行态数据，不属于提交文件。
- 8092 端口当前运行的进程是在本轮 `a18eed5` 后端修复前启动的（`reload=False`），如需让 8092 实时进程加载最新授权与冲突校验逻辑，请重启本地控制面服务。

## 5. 遗留事项与文档位置

### 5.1 遗留/未覆盖项

1. 未执行自动化浏览器 E2E 或视觉回归测试，界面效果通过人工浏览器检查 + 静态契约测试验证。
2. Docker/模拟器集成测试依赖本地 `emqx`、`iotdb`、`simulator` 容器运行；本环境 5 项已通过，换环境需先启动 Docker Compose。
3. 本地 `main` 已提交全部改动，但领先 `origin/main` 5 个提交，尚未推送到 GitHub 远程仓库。
4. 本地运行服务为隐藏后台进程启动，重启机器后需重新通过 `C:\AI\CDM_UNS\CDM_UNS.bat` 启动；本轮修改后端后需重启该进程。
5. Docker/模拟器集成测试和本机浏览器人工核查仍依赖本机运行环境；云主机当前无 Docker 且无 GitHub 写凭证，不能直接替代本机全量验证。

### 5.2 背景、计划与证据文件位置

| 类型 | 路径 |
|---|---|
| UI 对齐规格 | `docs/specs/v0.5_candidate_ui_alignment_spec.md` |
| 长期重构路线 | `docs/refactor-development-plan.md` |
| 候选版开发计划 | `docs/product-candidate-development-plan.md` |
| ADR 0001 验证边界 | `docs/adr/0001-product-candidate-validation-boundary.md` |
| ADR 0002 技术基线 | `docs/adr/0002-candidate-technical-baseline.md` |
| ADR 0003 第二场景决策 | `docs/adr/0003-scenario-2-decision.md` |
| PC-7 门禁记录 | `docs/reviews/gate-PC-7.md` |
| PC-7 验证证据 | `docs/evidence/PC-7/` |
| 新增 UI 专项测试 | `tests/test_ui_candidate_alignment.py` |

## 6. 审核关注点建议

1. 核对 `v0.5_candidate_ui_alignment_spec.md` §4～§7 与新增页面实际交互、状态映射是否一致。
2. 核对身份请求头/请求体在 PC-1、PC-4、PC-5、PC-6 接口上的角色授权与 403/409 处理。
3. 核对样例工单幂等逻辑是否影响账本审计、Outbox 去重和规范关系边一致性；重点核对同 `id + revision` 业务内容冲突是否按 409 / `E_REV_CONTENT_CONFLICT` 拒绝，且提升修订号后可正常导入。
4. 核对凭据管理页面是否始终不回显/不持久化 secret 明文，以及有标签时是否优先显示业务标签。
5. 核对验证状态弹窗滚动、下拉框对比度等纯样式修复是否引入其他主题（浅色主题/响应式）回归。
6. 核对工作台 NCR 处置与质量门放行在顶栏切换为 `auditor` / `operator` 后是否均被 403 拒绝，且 `quality-engineer` 可正常执行。