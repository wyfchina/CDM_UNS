# v0.6 多源字段拼装：真实浏览器 E2E 回归与排版联动报告

- 日期：2026-12-22
- 开发目录：`C:\AI\CDM_UNS`
- 相关规格：`docs/specs/v0.6_multi_source_field_assembly_spec.md`
- 交接文档：`docs/reviews/multi-source-assembly-handoff.md`
- 测试实现：`tests/e2e/test_multi_source_e2e.py`、`tests/e2e/support.py`、`tests/e2e/conftest.py`

## 1. 背景

v0.6 Stage 0～Stage 5 已完成后端自动化与前端静态契约验证，但此前缺少真实浏览器端到端回归和视觉排版实测，无法确认：

- 候选提升、候选状态、拼装面板与血缘详情能否真实联动；
- 冲突隔离、隔离编号提示与裁决交互是否可用；
- 角色切换是否与后端授权一致；
- 桌面 1440 / 1280 与移动窄屏 390 下顶栏、侧栏、表格、卡片和弹窗是否溢出或无法滚动。

本轮新增基于 Playwright + 本机 Microsoft Edge 的 E2E 套件，每个用例启动独立临时运行目录与随机端口控制面，避免污染本机 8092 运行数据。

## 2. 测试环境与运行方式

### 依赖

`pyproject.toml` 增加可选依赖：

```toml
[project.optional-dependencies]
e2e = ["playwright>=1.50,<2.0"]
```

同时注册 pytest marker `e2e`。测试优先使用本机 Edge / Chrome 可执行文件，不强制下载 Playwright 浏览器；无 Playwright 或无可用浏览器时自动 skip。

本次实际环境：

- Python：`C:\AI\CDM_UNS\.venv\Scripts\python.exe`
- Playwright：`1.66.1`（已安装到项目 venv）
- 浏览器：`C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe`
- 控制面：每个用例启动独立 `uvicorn` 实例，`initial_env="test"`，随机端口

### 常用命令

```powershell
# 安装 E2E 可选依赖（已完成）
.\.venv\Scripts\python.exe -m pip install -e ".[e2e]"

# 运行全部浏览器 E2E
.\.venv\Scripts\python.exe -m pytest tests\e2e -q

# 同时输出截图到指定目录（可选）
$env:CDM_E2E_ARTIFACT_DIR = (Resolve-Path docs\reviews\e2e).Path
.\.venv\Scripts\python.exe -m pytest tests\e2e -q

# 离线回归（排除集成与浏览器 E2E）
.\.venv\Scripts\python.exe -m pytest tests -m "not integration and not e2e" -q
```

## 3. 用例覆盖

| 用例 | 覆盖内容 |
| :--- | :--- |
| `test_promotion_stages_then_completes_and_links_provenance_panel` | 操作员提升被拒 → 切治理审批人 → ERP 先到显示「待拼齐」与缺失字段组 → PLM 补齐生成 `rev-001` → 拼装血缘详情展示字段来源与自动计算字段 → 业务视角隐藏技术编码、工程视角展开技术契约 |
| `test_conflict_quarantine_notice_authorization_and_resolution_linkage` | 同版本不同内容返回 409 → 展示业务化冲突提示、隔离编号与隔离记录 → 拼装面板显示「存在冲突待裁决」→ 只读审计角色裁决被拒 → 治理审批人「保留现有有效版本」→ 未填理由接受新修订被拦 → 填写理由后生成 `rev-002` 且计划数量更新为 777 |
| `test_origin_mix_redline_blocks_accept_in_ui` | 生产 ERP 已暂存、仿真 PLM 补齐 → 展示生产/仿真混拼红线 →「确认生成新修订」按钮禁用，「保留现有有效版本」可用 |
| `test_layout_linkage_and_horizontal_scroll_by_viewport`（3 个参数） | 1440×1000、1280×900、390×844 三种视口：文档无横向溢出、顶栏工作面与身份控件可见、主内容区有可用宽度、卡片不超出主区域、表格在 `table-wrap` 内横向滚动、裁决控件可见、分级验证弹窗在视口内且内容可内部滚动 |

## 4. E2E 发现并修复的问题

1. **候选提升失败后详情卡片与隔离编号丢失**
   - 位置：`control_plane/static/governance-integration-v2.js` `renderCandidateDetail()`
   - 原因：`state.candidateError` 存在时直接提前返回错误卡片，导致 `selectedCandidate` 详情、提升按钮和 `quarantineNotice` 全部不可见；角色切换后也无法直接重试。
   - 修复：错误框改为嵌入候选详情卡片内，保留候选信息、失败后的隔离编号提示和重试按钮。

2. **冲突 409 后候选列表与拼装面板未刷新**
   - 位置：`control_plane/static/governance-integration-v2.js` `promoteCandidate()` catch 分支
   - 原因：提升失败后只渲染内存旧列表，未重新拉取 `candidates / quarantine / assemblies`，页面仍显示冲突前状态。
   - 修复：catch 分支增加 `loadIntegrationSection('candidates')` 与 `loadIntegrationSection('analysis')`，失败后立即同步隔离记录和冲突拼装行。

3. **业务视角暴露底层拼装错误字段**
   - 位置：`control_plane/static/governance-integration-v2.js` `promoteCandidate()` / `resolveAssemblyConflict()` catch 分支
   - 原因：主错误提示直接使用后端返回的 `dataOrigin=simulation`、`erp_plan` 等技术描述，不符合业务视角分层规范。
   - 修复：新增 `friendlyAssemblyError(err)`，按 `errorCode` 映射到 `I18N_ZH.assemblyError` 的业务化中文提示，技术错误码与请求明细仍保留在折叠的技术排查区。

4. **移动窄屏排版不可用**
   - 位置：`control_plane/static/styles.css`、`control_plane/static/index.html`
   - 原因：390px 视口下侧栏固定 220px、顶栏单行溢出遮挡工作面按钮、集成表格被压缩到约 118px 主区域。
   - 修复：≤760px 时顶栏改为双行（品牌/工作面一行，状态与身份区可横向滚动）、侧栏收窄为 56px 只保留图标、主内容区缩小内边距、表格保持 820px 最小宽度在 `table-wrap` 内横向滚动、首列不换行、弹窗适配视口。
   - 缓存版本同步更新：`styles.css?v=20261222h`、`governance-integration-v2.js?v=20261222e`（2026-12-23 审核收口后为 `20261223a`）。

5. **静态契约测试版本号同步**
   - 位置：`tests/test_multi_source_assembly.py` 的 `test_a21_frontend_business_copy_and_assembly_panels_contract`
   - 更新脚本与样式缓存版本断言，并补充 `friendlyAssemblyError`、`本次数据已进入隔离区` 契约检查。

## 5. 验证结果

| 验证项 | 命令 | 结果 |
| :--- | :--- | :--- |
| 前端语法检查 | `node --check` 检查 `governance-integration-v2.js`、`app.js`、`identity.js`、`i18n.js` | 全部通过（exit 0） |
| 浏览器 E2E | `.venv\Scripts\python.exe -m pytest tests\e2e -q` | **6 passed**（2026-12-23 复核重跑 67.91s） |
| 全量离线回归 | `.venv\Scripts\python.exe -m pytest tests -m "not integration and not e2e" -q` | **128 passed, 11 deselected**（2026-12-23 复核 68.84s） |
| v0.6 专项测试 | `.venv\Scripts\python.exe -m pytest tests\test_multi_source_assembly.py -q` | **23 passed**（2026-12-23 复核） |
| 契约与权威矩阵校验 | `.venv\Scripts\python.exe scripts\validate_contracts.py` | `overall_passed=True`，8/8 PASS |
| UI 静态契约 / 候选版对齐 | `.venv\Scripts\python.exe -m pytest tests\test_multi_source_assembly.py::test_a21_frontend_business_copy_and_assembly_panels_contract tests\test_ui_candidate_alignment.py -q` | **6 passed** |

2026-12-22 初版未改后端业务逻辑；2026-12-23 审核意见收口已修改后端边界（基线来源/版本校验、裁决候选同步、HTTP 身份回退）并重跑离线与 E2E，依赖 Docker 的 `integration` 集成测试本次未重跑。

## 6. 截图证据

存放目录：`docs/reviews/e2e/`

- `e2e-promotion-provenance-engineering.png`：拼装血缘详情（工程视角技术契约展开）
- `e2e-conflict-three-step-panel.png`：冲突三段式裁决面板
- `e2e-conflict-resolved-rev002.png`：完成裁决并生成 `rev-002` 后页面
- `e2e-origin-mix-redline.png`：来源混拼红线与接受按钮禁用
- `e2e-layout-desktop-1440.png`、`e2e-layout-desktop-1440-validation-modal.png`
- `e2e-layout-desktop-1280.png`、`e2e-layout-desktop-1280-validation-modal.png`
- `e2e-layout-mobile-390.png`、`e2e-layout-mobile-390-validation-modal.png`

## 7. 遗留事项与边界

1. 浏览器 E2E 依赖本机 Edge / Chrome 与 Playwright 可选依赖；未安装或找不到浏览器时自动 skip，不影响普通离线回归。
2. 移动端仅实测 390×844 典型窄屏，未覆盖更小屏幕或横屏；桌面实测 1440×1000 与 1280×900。
3. 本报告覆盖 E2E / 排版联动，不包含浏览器视觉像素对比（如截图 diff）与无障碍自动化审计；后续如需纳入 CI，可补充固定浏览器镜像与视觉基线。
4. 本机 8092 运行中实例未重启；本次 E2E 使用独立临时实例，不会修改本机运行数据。