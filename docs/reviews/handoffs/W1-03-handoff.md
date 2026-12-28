# 交接包：W1-03 既有 `CDM_UNS` 对象 Schema 封口与兼容映射

- 分支：`agent/w1-03-schema-compat-and-seal`
- 基准提交：`0f92243fa95e413f6a590166f6909dd4637161ec` → 实现提交：`2752a39b42172edab7ee7d4a366d830b8e198309` → 第 1 轮整改提交：`b8fe3861e2d52623a3053c9dbc6ff0a5ecb3785e`（各交接包文档随后追加提交）
- 实际改动文件列表（全部在 `Owned Paths` 内）：
  - `core/business_rules.py`
  - `scripts/validate_contracts.py`
  - `tests/test_wave1_compat.py`（新增）
  - `profiles/schemas/common/metadata.schema.json`
  - `profiles/schemas/objects/*.schema.json`（全部 16 份）
  - `docs/reviews/handoffs/W1-03-handoff.md`（本文件）
- 需主审集中收口的共享文件变更：未直接修改任何锁文件；待收口清单见下文「待主审集中收口」。

## 自检结果

| 命令 | 环境（Linux/Windows、有无 Docker/浏览器） | 状态（PASS/FAIL/未执行） | 结果摘要 |
| --- | --- | --- | --- |
| `.venv/bin/python scripts/validate_contracts.py` | Linux 云主机（Python 3.12.11；无 Docker/浏览器） | PASS | `overall_passed=True`，共 9 项检查全 PASS，含新增 `object_schema_top_level_seal`（16 份对象 Schema 均通过静态封口检查） |
| `.venv/bin/pytest tests/test_wave1_compat.py -v` | Linux 云主机 | PASS | `8 passed` |
| `env -u ALL_PROXY -u all_proxy -u HTTPS_PROXY -u https_proxy -u HTTP_PROXY -u http_proxy -u NO_PROXY -u no_proxy .venv/bin/pytest tests --ignore=tests/e2e -m "not integration and not e2e" -q` | Linux 云主机；清除云主机注入的代理环境变量（第 1 轮整改后复跑） | PASS | `184 passed, 5 deselected`（既有基线 176 项 + 新增 8 项，零退化） |
| 集成测试（Docker：EMQX/IoTDB） | Linux 云主机无 Docker | 未执行 | 未执行（原因：云端无 Docker） |
| E2E 测试（Playwright/Edge） | Linux 云主机无浏览器 | 未执行 | 未执行（原因：云端无浏览器） |

> 环境说明：本云主机环境注入了 `ALL_PROXY`/`all_proxy`/`HTTP_PROXY`/`HTTPS_PROXY`/`NO_PROXY` 等变量。既有 R7 代理隔离测试在继承这些变量时（即使在本次改动前的基线）也会因 `httpx` 读取 `ALL_PROXY` 而失败；使用 `env -u ALL_PROXY -u all_proxy -u HTTPS_PROXY -u https_proxy -u HTTP_PROXY -u http_proxy -u NO_PROXY -u no_proxy .venv/bin/pytest tests -m "not integration and not e2e" -q` 复跑得到上述 `184 passed`（基线同样为 `176 passed`）。

## 一、交付要求逐条完成情况

1. **16 份对象 Schema 顶层封口**：`profiles/schemas/objects/` 下全部 16 份 Schema 顶层（与 `allOf` 同级）已加入 `"unevaluatedProperties": false`；`allOf` 各子分支内无 `additionalProperties: false`，顶层也未误写 `additionalProperties: false`。
2. **`temporalGroup` 元数据**：`common/metadata.schema.json` 的 `$defs.TemporalGroup` 为 `historical_current_state | planned_future | projected_suggestion`，`BaseEntity.properties.temporalGroup` 引用该定义；按第 1 轮审查意见（P1），`temporalGroup` 已还原并保持在 `BaseEntity.required` 中（与基线及 L0 `sc-cdm-core` 一致），Schema 强制必填且枚举受控。
3. **两处阶段性必填放宽与规则层兜底**：
   - `OperationDefinition.schema.json`：`standardRefs` 移出 `required`，保留 `type: array` 与 `items: IdentityRef` 结构校验，`minItems` 调整为 `0`（规划期可省略或空数组）；
   - `ManufacturingRole.schema.json`：`hierarchyScope.required` 收敛为 `["enterprise", "site", "area"]`，`workCenter` / `workUnit` 改为可选；
   - `core/business_rules.py`：新增纯函数 `validate_operation_for_execution(obj)`（执行冻结期至少 1 项有效 `standardRefs`，含 `kind/id/revision` 非空校验）与 `validate_role_for_uns_boundary(role_obj)`（UNS 采集边界强制五级层级齐全），均返回 `ValidationReport`，不反向导入 `control_plane`/`adapters`/`ledger`。
4. **工单字段兼容映射**：`core/business_rules.py` 新增 `work_order_alias_map()` 与 `to_shared_work_order_anchor(legacy_obj, *, material_ref=None)`。`targetQuantity -> plannedQty`、`adoptedBopRouteRef -> adoptedBopRef` 直接确定性重命名；`productCode -> materialRef` 因共享主锚点 `materialRef` 为 `MaterialDefinition` 的 `IdentityRef` 对象，**不得**把字符串直接写入：传入合法 `material_ref` 时写入并移除 `productCode`（与既有 `materialRef` 冲突则抛 `ValueError`），未传 `material_ref` 且仅有 `productCode` 时抛出明确 `ValueError` 要求经外部映射提供 `MaterialDefinition` 的 `IdentityRef`；传入非法 `material_ref` 抛 `ValueError`。输入对象不被修改，其他字段原样保留，新旧字段冲突时抛出 `ValueError` 避免静默覆盖。未改动 `WorkOrder.schema.json` 既有必填字段与既有测试。
5. **契约门禁升级**：`scripts/validate_contracts.py` 新增静态检查函数 `check_object_schema_top_level_seal()` 与报告检查项 `object_schema_top_level_seal`，遍历全部对象 Schema 断言顶层 `unevaluatedProperties: false` 且顶层/`allOf` 分支未误写 `additionalProperties: false`。
6. **回归与负例测试**：`tests/test_wave1_compat.py` 覆盖顶层封口静态检查、16 份正例样本过封口、`PhysicalAsset.vcCatalogAsset` / `WorkOrder.conceptualTolerance` / 未知键负例拦截、`temporalGroup` 必填与枚举约束、`OperationDefinition` 规划期省略/空数组正例与执行冻结门禁负例、`ManufacturingRole` L0 正例与 UNS 五级边界负例、`work_order_alias_map` 与 `to_shared_work_order_anchor` 对既有合法 `WorkOrder` 样本在传入合法 `material_ref` 时的转换、未传/非法 `material_ref` 与字段冲突的 `ValueError` 负例。

## 一·补、第 1 轮审查整改记录（r1）

针对主审第 1 轮 `CHANGES_REQUESTED` 两项 P1，在原分支直接追加整改提交 `b8fe3861e2d52623a3053c9dbc6ff0a5ecb3785e`（未 rebase、未强推）：

1. **P1-1 `temporalGroup` 还原必填**：恢复 `profiles/schemas/common/metadata.schema.json` 中 `BaseEntity.required` 的 `"temporalGroup"` 行；同步更新 `tests/test_wave1_compat.py`，断言 `temporalGroup` 在 `required` 中、缺失时 Schema 校验失败、合法枚举通过、非法枚举被拒。
2. **P1-2 `productCode -> materialRef` 类型错配修正**：`to_shared_work_order_anchor(legacy_obj, *, material_ref=None)` 校验 `material_ref` 必须为 `kind == "MaterialDefinition"` 且 `id`/`revision` 非空的 `IdentityRef`；传入时写入 `materialRef` 并移除 `productCode`，未传且仅有 `productCode` 时抛明确 `ValueError`，原对象已有 `materialRef` 与传入不一致时抛 `ValueError`；保留 `work_order_alias_map()` 供调用方查看字段对应关系。测试补齐传入合法 `material_ref` 的正例及未传/非法 `material_ref`、既有字段冲突的负例。

第 1 轮整改后实测：`scripts/validate_contracts.py` 9/9 PASS；`pytest tests/test_wave1_compat.py -v` 8 passed；清除代理变量后 `pytest tests --ignore=tests/e2e -m "not integration and not e2e" -q` 为 `184 passed, 5 deselected`。

## 二、既有样本/测试暴露的未声明字段分类核查

新增顶层封口后，既有 `data/golden` 正例与既有测试暴露以下未声明字段；均**未**通过关闭封口或修改 `data/`/越界代码来迁就，而是逐条分类后在 `WorkOrder.schema.json` 中以**可选字段**显式声明（不改变既有必填契约）：

| 字段 | 来源/暴露场景 | 分类 | 处理方式 |
| --- | --- | --- | --- |
| `productSnId`、`productSn` | `data/golden/excel/work_order_import.xlsx` 经 `adapters/excel_importer.py` 导入；v0.6 拼装规范明确列为“Excel 基线未分组字段” | **确有业务用途需补声明字段**（非笔误） | 在 `WorkOrder.schema.json` 兼容分支声明为可选字段（`productSnId` 非空字符串、`productSn` 复用 `BusinessCode`），`validate_contracts.py` 的 `controlled_excel_csv_import` 恢复 PASS |
| `sourceVersion` | `control_plane/assembly.py` 组装晋升时写入的合成对象顶层元数据；v0.6 规范 §2.1 明确列为其顶层元数据 | **确有业务用途需补声明字段**（系统元数据，非笔误） | 在 `WorkOrder.schema.json` 兼容分支声明为可选非空字符串；不修改 `metadata.schema.json` 的 `BaseEntity`（任务单限定仅允许改 `TemporalGroup`/`temporalGroup`） |
| `receivedBy` | `control_plane/service.py` `AdoptWorkOrder` 受控动作写入；权威矩阵 `WorkOrder.fieldSources` / `writeScope` 已登记 | **确有业务用途需补声明字段**（受控业务字段） | 同上，在 `WorkOrder.schema.json` 兼容分支声明为可选非空字符串 |
| `formedByAction`、`externalConfirmation` | `control_plane/service.py` 与 `ledger/store.py` 在受控动作形成对象时写入的动作血缘/外部确认元数据 | **确有业务用途需补声明字段**（系统动作元数据） | 在 `WorkOrder.schema.json` 兼容分支声明为可选字段；`externalConfirmation` 声明 `callId`/`system`/`confirmed`/`sourceVersion` 子结构 |

补充说明：上述 6 个兼容字段在 `WorkOrder.schema.json` 中以独立第三个 `allOf` 可选分支（`"description": "既有运行期系统字段兼容声明（可选，不改变既有必填契约）"`）声明，顶层 `unevaluatedProperties: false` 仍会对它们执行已评估校验，非法类型/额外未知键仍会被拦截。**未发现需归为“笔误字段”的样本字段**；未修改任何 `data/` 原始样本。

## 三、待主审集中收口

1. **`core/errors.py`（单写锁）**：本次新增两个阶段门禁错误码 `E_OPERATION_STANDARD_REFS_REQUIRED` 与 `E_ROLE_HIERARCHY_SCOPE_INCOMPLETE`，因锁文件禁止改动，暂以常量形式定义在 `core/business_rules.py` 顶部；建议主审收口时迁入 `core/errors.py` 并改为从 `core.errors` 导入。
2. **`control_plane/governance_catalog.py`（不在本任务 Owned Paths）**：`FIELD_ZH_DOCS` 尚无 `productSnId`、`productSn`、`sourceVersion`、`receivedBy`、`formedByAction`、`externalConfirmation` 的中文栏目名/释义；且 `get_readonly_models_view()` 当前只遍历 `allOf[1].properties`，不展示第三个兼容分支。本次为避免越界未修改该文件；建议主审收口时为这 6 个字段补充中文释义、将模型视图改为遍历全部 `allOf` 分支的 `properties` 并合并展示，届时可直接把兼容分支合并回主分支。
3. **其他对象的运行期系统字段（待裁决，不阻断本任务）**：`ProductSN`、`OperationExecution`、`InspectionRecord`、`QualityGateRelease`、`AsBuiltRelation`、`ProcessParameterRecord`、`MaterialLot`、`Nonconformance` 在受控动作链路中也会被写入 `formedByAction`/`externalConfirmation`/`sourceVersion`，但当前账本写入不经过对象 Schema 校验，未触发回归；是否统一在 `BaseEntity` 中声明这些系统元数据或为各对象增加兼容声明，建议主审在合并阶段统一裁定。
4. **i18n 文案**：未新增界面文案，未修改 `control_plane/static/i18n.js`。

## 四、已知边界与风险说明

- 顶层封口仅作用于对象根级属性（`unevaluatedProperties`），不改变嵌套对象既有的宽松策略；符合任务单“顶层封口”范围。
- `WorkOrder` 兼容字段声明在独立可选 `allOf` 分支，模型目录页暂不展示（见「待主审集中收口」第 2 条），但不影响 Schema 校验与封口拦截效果。
- 云主机代理环境变量会导致既有 R7 代理隔离测试误报，复跑请按上表命令清除代理变量；该现象在未改动的基线即存在，非本次引入。
- 本环境无 Docker 与浏览器，集成测试（11 项）与 E2E 测试未执行，需主审本地补跑。