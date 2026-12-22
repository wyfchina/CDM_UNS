---
name: business-friendly-ui
description: >-
  Enforces business-first, code-free default copy and layered technical disclosure
  when editing or creating UI pages, governance catalogs, relation graphs, side
  drawers, rule explanations, or i18n copy under control_plane/.
---

# 面向非技术业务用户的界面分层与人话表达规范

本技能用于保证 `CDM_UNS` 控制面与标准治理面对工艺、质量、生产、设备等非技术业务人员直观可读，同时完整保留供实施工程师与审计人员核查的技术契约。

## 适用范围与核心红线

- **何时必须使用**：新增或修改 `control_plane/` 下的前端页面、侧边抽屉、关系图谱标签、`governance_catalog.py` 文案、`i18n.js` 映射或用户可见提示语时。
- **不改底层契约（红线）**：`core/`、`profiles/`、`data/`、SQLite Schema、UNS Topic、错误码与 REST API 的真实英文标识保持严谨不变；分层只作用于**界面展示与说明文字的组织方式**，不得篡改或简化机器枚举与校验规则。

## 四步落地规范

### 1. 默认「业务视角」禁止直出清单
面向业务人员默认可见的标题、图谱标签、悬停气泡、列表单元格与正文叙述中，**禁止直接出现**：
1. **程序路径与路由**：如 `pipeline/runner.py::AUTO_TRIGGER_NCR`、`POST /api/v1/workbench/ncr/{ncr_id}/dispose`；
2. **英文变量名与代码表达式**：如 `ncrStatus != CLOSED`、`lowerLimit / upperLimit`、`autoNcrOnToleranceFail = true`、`calibrationStatus != VALID`；
3. **底层错误码与开发阶段代号**：如 `E_QUALITY_OPEN_NCR_BLOCKED`、`E_UNAUTHORIZED_PUBLISHER`、`T09/T10`、`RG-NCR-BLOCK-GATE`、`ACT-DISPOSE-CLOSE-NCR`、`DEC-04`、`Wave 3B`、`Stage 3/4`；
4. **数据库/中间件及基数行话**：如 `SQLite CHECK`、`IoTDB`、`Outbox`、`1:N` / `N:1` / `M:N`（图谱线条与默认标签只留直观中文动词，基数用「一对多 / 多对一」或放入详情/技术层）；
5. **未翻译的纯英文技术缩写主标题**：如 `JSON Schema`、`MCP`、`FDL`、`Append-Only`、`NCR` 孤立英文（主标题优先中文业务词，如「外部只读查询服务」「只增不改反馈档案」「不合格品处置单」）。

### 2. 业务与技术双视角分层模板
采用以下任一（或组合）结构，做到**默认无技术干扰、按需一键查全契约**：
- **默认收起折叠区**（推荐用于侧边抽屉与详情卡片）：
  - 主体全部展示业务人话与业务入口；
  - 底部提供默认闭合的 `<details class="tech-details">` 块，标题为 `▸ 查看技术契约（规范字段 / 接口路由 / 错误码 / 代码位置）`。
- **全局或页级视角切换**（可选）：
  - 顶栏或工具栏提供 `业务视角（默认） | 工程视角`，开启工程视角后同步展开技术字段、错误码与原始 JSON。

### 3. 规则、门禁与受控动作三段式表达
凡涉及规则判定、放行阻断或工作台动作，在默认业务视图中**严禁写程序实现步骤**，统一按三段短句展开：
1. **什么时候触发**：用现场工况描述条件（例如：“拧紧扭矩偏低或氦检漏超标，系统判为不合格时”）。
2. **系统会做什么**：说明系统自动结果（例如：“自动开出一条不合格品单，并暂时锁住这台产品的放行开关”）。
3. **现场怎么处理**：指明责任岗位与界面入口（例如：“质量工程师在「试点防错工作台 → 异常处置」填写复检结论并关闭异常单后，放行自动解锁”）。

### 4. 数据样例默认「业务单据化」
- 「数据样例」视图默认渲染**中文业务键值对单据卡**（中文栏目名 + 中文翻译后的业务值，如 `当前状态：已开立待处置`），避免第一眼展示英文 JSON 源码；
- 原始 JSON 样例放入「查看原始报文（JSON）」折叠区或工程视角。

## 改写参考案例

详细的「程序员表达 → 业务人话对照表」、三段式规则卡片范例及对象抽屉分层对照清单，见：
- [对照改写案例库](./references/rewrite-examples.md)

## 修改后自查与验证

1. **视觉扫雷**：通读修改后的页面、抽屉默认态、图谱默认态与悬浮气泡，确认无代码路径、无 `/api/` 路由、无 `!=`/`==` 表达式、无孤立 `RG-`/`ACT-`/`E_` 编号暴露在默认业务层。
2. **技术可追溯核查**：展开「查看技术契约」或切换工程视角，确认对应的英文 `kind`、字段名、接口、错误码与源码位置完整准确。
3. **执行标准检查命令**：
   - `node --check control_plane\static\governance.js`（以及其余修改的 `.js` 文件）
   - `.\.venv\Scripts\python.exe -m pytest tests\test_governance_studio.py -v`
   - `.\.venv\Scripts\python.exe scripts\validate_contracts.py`
