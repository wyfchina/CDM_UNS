# 交接包：W2-03

- 分支：`agent/w2-03-program-recipe-ec030-031`
- 基准提交：`285792a63aa9acc3a43303ee7dcd80b18a3c12ba`（`origin/main`，提交 `285792a`）→ 实现与测试提交：`924156a5b0f710a7253da65cdeb1a359778d8cd8` → 审查整改提交：`b14cc4d0b5dfc9cab67af18fc4b2d80c1282bd07`（本交接包随后以独立文档提交入库，分支最终 HEAD 以推送回报为准）
- 实际改动文件列表（全部位于 Owned Paths）：
  - `profiles/schemas/extensions/isa88/ProgramPackage.schema.json`（新增，EC-030 受控程序包）
  - `profiles/schemas/extensions/isa88/ControlRecipe.schema.json`（新增，EC-031 参数配方）
  - `core/recipe_rules.py`（新增，纯函数校验与实测判定规则）
  - `tests/test_isa88_recipes.py`（新增，现 59 条专项测试）
  - `docs/reviews/handoffs/W2-03-handoff.md`（新增，本交接包）
- 需主审集中收口的共享文件变更（待 `W2-04` 收口）：
  - 本分支未修改 `core/errors.py`、`profiles/canonical_relations.json`、`control_plane/static/i18n.js` 及其他任务路径；以下 8 个暂存错误码当前仅定义在 `core/recipe_rules.py` 顶部，待 `W2-04` 通过单写锁迁入 `core/errors.py`：
    1. `E_PROGRAM_PACKAGE_INVALID_PATH = "E_PROGRAM_PACKAGE_INVALID_PATH"`
    2. `E_PROGRAM_PACKAGE_DUPLICATE_FILE = "E_PROGRAM_PACKAGE_DUPLICATE_FILE"`
    3. `E_PROGRAM_PACKAGE_EMPTY_RELEASE = "E_PROGRAM_PACKAGE_EMPTY_RELEASE"`
    4. `E_RECIPE_PARAM_INVALID_RANGE = "E_RECIPE_PARAM_INVALID_RANGE"`
    5. `E_RECIPE_PARAM_SETPOINT_OUT_OF_RANGE = "E_RECIPE_PARAM_SETPOINT_OUT_OF_RANGE"`
    6. `E_RECIPE_PARAM_INVALID_NUMBER = "E_RECIPE_PARAM_INVALID_NUMBER"`
    7. `E_RECIPE_PARAM_UNIT_MISSING = "E_RECIPE_PARAM_UNIT_MISSING"`
    8. `E_RECIPE_PARAM_DUPLICATE_POINT = "E_RECIPE_PARAM_DUPLICATE_POINT"`
  - 规范关系建议（交由 `W2-04` 统一更新 `profiles/canonical_relations.json` 与 `i18n.js`）：将 `EXECUTION_USES_PROGRAM_PACKAGE` 从 `writeStatus: "pendingReview"` 转为 `"approved"`（`OperationExecution` → `ProgramPackage`）；新增 `EXECUTION_USES_CONTROL_RECIPE`（`OperationExecution` → `ControlRecipe`，建议 `many_to_one`）。

## 审查整改记录

- **P2 必改（质量判定歧义）**：`evaluate_measurement_against_recipe()` 当 `len(candidates) > 1`（同一 `pointId` 在多个 `phaseCode` 下均有定义且未指定 `phase_code`，或异常配方重复测点）时不再取 `candidates[0]`，统一返回 `matched=False`、`resultCode="NA"`、`setpointValue`/`lowerLimit`/`upperLimit`/`engineeringUnit` 均为 `None`，`reason` 为“命中多条配方参数定义，必须指定 phase_code，禁止自动判定为 PASS”；传入具体 `phase_code` 时仍按对应工步精准判定。
- **P3 子项封口**：`ProgramPackage.schema.json` 的 `files.items` 与 `ControlRecipe.schema.json` 的 `parameters.items` 均补充 `"unevaluatedProperties": false`，拦截子项未声明字段。
- **P3 空参数防线**：`validate_control_recipe()` 对 `parameters` 缺失、非列表或空列表显式追加错误（复用既有暂存错误码 `E_RECIPE_PARAM_INVALID_RANGE`，未新增错误码常量，消息中写明缺失/不是列表/空列表原因）。
- **补充单测**：`tests/test_isa88_recipes.py` 新增 3 条测试（跨工步同名测点歧义与按工步精准判定、子项未声明键被 Schema 拦截、空/缺失/非列表 `parameters` 被规则拦截），专项测试由 56 条增至 59 条。

## 自检结果

| 命令 | 环境（Linux/Windows、有无 Docker/浏览器） | 状态（PASS/FAIL/未执行） | 结果摘要 |
| --- | --- | --- | --- |
| `python scripts/validate_contracts.py` | Linux 云电脑 `vm`（无 Docker，无浏览器） | PASS | `overall_passed=True`，9/9 项全部 PASS（含 `core_dependency_isolation`、`object_schema_top_level_seal`、`positive_16_cdm_objects`） |
| `pytest tests/test_isa88_recipes.py -v` | Linux 云电脑 `vm`（无 Docker，无浏览器） | PASS | 59 passed，耗时 1.36s；覆盖扩展 Schema 自动加载与 16 核心对象稳定、两份 Schema 正反例、子项未声明字段封口、路径穿越/重复文件/空发布拦截、有限数值/倒挂上下限/越界/缺单位/重复测点/空参数拦截、跨工步同名测点歧义 NA 与实测 PASS/FAIL/NA 判定 |
| `pytest tests --ignore=tests/e2e -m "not integration and not e2e" -q`（清理本机空代理环境变量后） | Linux 云电脑 `vm`（无 Docker，无浏览器） | PASS | 403 passed，5 deselected，3 warnings（Starlette/websockets 弃用告警），耗时 177.20s；整改后零退化 |
| 同上命令（原始 shell 环境，含空值 `http_proxy`/`https_proxy`/`all_proxy`） | Linux 云电脑 `vm`（无 Docker，无浏览器） | 环境因素失败 | 1 failed（既有 `tests/test_audit_remediation.py::test_r7_loopback_ignores_proxy_while_remote_still_uses_proxy`，与 W2-03 改动无关）：空小写代理变量使 `urllib.request.getproxies()` 不继承测试注入的 `HTTP_PROXY`；以 `env -u http_proxy -u https_proxy -u all_proxy -u HTTP_PROXY -u HTTPS_PROXY -u ALL_PROXY -u no_proxy -u NO_PROXY` 复跑后该用例与全量均 PASS |
| Docker / 真实浏览器 E2E / 集成测试 | Linux 云电脑 `vm`（无 Docker，无浏览器） | 未执行 | 环境无 Docker 与浏览器二进制；未伪造执行结果 |
| GitHub Actions `offline-gates` | GitHub Actions（推送与 PR 触发） | 推送后确认 | 本地交接时尚未触发；推送分支并创建 PR 后核对 push 与 pull_request 两次 `offline-gates` 结果 |

## 已知边界与风险说明

- **扩展层位置与 16 核心对象稳定**：两份新 Schema 均位于 `profiles/schemas/extensions/isa88/`，未放入 `profiles/schemas/objects/`；`objects/` 仍严格为 16 份 Schema，`SchemaRegistryValidator(Path("profiles/schemas"))` 通过 `rglob` 自动递归加载，`$ref` 使用完整 URN `urn:cdm-uns:schema:common/metadata.schema.json#/$defs/BaseEntity` 已验证可解析。
- **Schema 封口与分层**：两份扩展 Schema 顶层及嵌套子项（`ProgramPackage.files.items`、`ControlRecipe.parameters.items`）均 `"unevaluatedProperties": false`，`allOf` 分支未误写 `additionalProperties: false`；`ProgramPackage.files` 不设 `minItems`，由纯规则在 `packageStatus == "RELEASED"` 时强制至少 1 个文件（`DRAFT`/`OBSOLETE` 允许空清单），避免 Schema 与业务规则口径混淆。
- **路径安全边界**：`validate_program_package` 拒绝绝对路径（`/`、`\\`、Windows 盘符）、任意反斜杠、控制字符及含 `..` 的 `relativePath`，并按原始字符串检测重复路径；不修改入参对象。
- **配方语义边界**：`validate_control_recipe` 对 `parameters` 缺失、非列表或空列表显式报错（复用 `E_RECIPE_PARAM_INVALID_RANGE`）；对 `setpointValue`/`lowerLimit`/`upperLimit` 统一拒绝 `bool`、`NaN`、`±Infinity` 与非数值；同时存在上下限时校验 `lowerLimit <= upperLimit`，设定值越界按已声明单边或双边上下限均拦截；`engineeringUnit` 去空白校验；同 `(phaseCode, pointId)` 重复拦截，不同 `phaseCode` 的同一 `pointId` 允许。
- **实测判定口径**：`evaluate_measurement_against_recipe` 的 `matched` 表示是否唯一命中配方测点（含可选 `phaseCode` 过滤）；未命中测点或命中多条定义时返回 `matched=False`、`resultCode="NA"`；实测值或配方数值非法返回 `resultCode="NA"`，绝不误判 `PASS`；上下限采用闭区间判定，未声明上下限时按与设定值数值相等（`rel_tol=1e-9`）判定。
- **未执行范围**：本环境无 Docker 与浏览器，未执行 integration、e2e 与真实浏览器验证；本分支仅改动 Owned Paths，未触碰禁止修改路径、锁文件或只读基线目录。