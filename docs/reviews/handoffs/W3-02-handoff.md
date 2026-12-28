# 交接包：W3-02

- 分支：`agent/w3-02-generic-multisource-assembly`
- 基准提交：`6346e6d03ef2b2b433482bea1249865df84604ff`（`origin/main`，提交 `6346e6d`，已含 `docs/tasks/W3-02.md`）→ 实现提交：`5a33b8e0c8bd9a68d8de0f3ecbdce9ced6d97034` → 映射校验补齐提交：`73df6931c6e2e7e5be9bca3b3fb6503fb8366966`（本交接包随后以独立文档提交入库，分支最终 HEAD 以推送回报为准）
- 实际改动文件列表（全部位于 Owned Paths）：
  - `control_plane/assembly.py`（泛化拼装引擎：`_STANDARD_MAPPINGS` 覆盖 10 类对象、`assembly.standardMapping` 覆写、双源 Schema 校验回退、按 `target_kind` 分发业务规则、L0/L1 元字段兼容、WorkOrder 专有规范关系边保持条件化）
  - `control_plane/integration.py`（`_core_schema_facts` 双源解析、`validate_authority_matrix` 校验 `assembly.standardMapping` 覆写、结构化字段映射校验白名单补齐）
  - `tests/test_generic_multisource_assembly.py`（新增，25 条专项测试）
  - `docs/reviews/handoffs/W3-02-handoff.md`（新增，本交接包）
- 需主审集中收口的共享文件变更：无（未修改 `packages/sc_cdm_core/**`、`profiles/**`、`core/**`、`ledger/**`、`control_plane/app.py`、`control_plane/service.py`、`control_plane/static/**`、`adapters/**`、`data/` 等禁止路径）

## 自检结果

| 命令 | 环境（Linux/Windows、有无 Docker/浏览器） | 状态（PASS/FAIL/未执行） | 结果摘要 |
| --- | --- | --- | --- |
| `python scripts/validate_contracts.py` | Linux 云电脑 `vm`（无 Docker，无浏览器） | PASS | `overall_passed=True`，9/9 项全部 PASS |
| `pytest tests/test_generic_multisource_assembly.py tests/test_dirty_multisource_sandbox.py -v` | Linux 云电脑 `vm`（无 Docker，无浏览器） | PASS | 54 passed，耗时 56.98s；覆盖 5 类对象的暂存/升版/血缘/冲突裁决/越权组拦截/来源混拼拦截，以及既有 WorkOrder 多源拼装与脏数据沙盒回归 |
| `pytest tests --ignore=tests/e2e -m "not integration and not e2e" -q`（`env -u http_proxy -u https_proxy -u all_proxy -u HTTP_PROXY -u HTTPS_PROXY -u ALL_PROXY -u no_proxy -u NO_PROXY` 后执行） | Linux 云电脑 `vm`（无 Docker，无浏览器） | PASS | 458 passed，5 deselected，3 warnings（Starlette/websockets 弃用告警），耗时 155.60s；零退化 |
| 云主机原始 shell 空小写代理变量说明 | Linux 云电脑 `vm` | 环境说明 | 云主机注入空值 `http_proxy`/`https_proxy`/`all_proxy` 会使 `urllib.request.getproxies()` 覆盖测试注入的代理，导致既有 R7 用例 `test_r7_loopback_ignores_proxy_while_remote_still_uses_proxy` 环境性失败；按约定以 `env -u` 清理代理变量后执行全量回归，全部 PASS |
| Docker / 真实浏览器 E2E / 集成测试 | Linux 云电脑 `vm`（无 Docker，无浏览器） | 未执行 | 环境无 Docker 与浏览器二进制；未伪造执行结果 |
| GitHub Actions `offline-gates` | GitHub Actions（推送与 PR 触发） | 推送后确认 | 本地交接时尚未触发；推送分支并创建 PR 后核对 push 与 pull_request 两次 `offline-gates` 结果 |

## 5 类对象拼装示例配置口径

测试内通过自定义 `authority-matrix`（基于 `profiles/authority/authority-matrix.example.json` 内存副本构造，不修改仓库基线文件）覆盖以下 5 类对象：

| 对象 | 入站字段组（ownerSystem） | 关键字段/示例 | 冲突裁决字段 | 计算字段/备注 |
| --- | --- | --- | --- | --- |
| `MaterialDefinition`（L0 锚点） | `erp_material`（ERP）、`plm_spec`（PLM） | ERP：`materialCode`/`materialClass`/`baseUnit`/`unitsPerPallet`；PLM：`displayName`/`materialFamily`/`unitWeightKg`/`unitVolumeM3` | `unitsPerPallet`（ERP） | 额外验证 `storageTarget=core_schema_field` 计算字段与权威矩阵校验 |
| `ManufacturingRole`（L1 对象） | `plm_role`（PLM）、`mes_site_scope`（MES） | PLM：`roleCode`/`displayName`/`capabilityTags`；MES：`hierarchyScope` 五级层级 | `displayName`（PLM） | 结构化 `capabilityTags`/`hierarchyScope` 经正常映射路径进入候选 |
| `BOPRoute`（L1 对象） | `plm_route`（PLM）、`plan_route`（MES/规划侧） | PLM：`routeCode`/`operations`；规划侧：`productCode` | `operations`（PLM） | `assembly_computed` 计算字段 `operationCount`（`array_length`）求值并拒绝外部覆盖 |
| `OperationDefinition`（L1 对象） | `plm_operation`（PLM）、`qms_standard`（QMS） | PLM：`operationCode`/`operationName`/`requiredRoleCapabilities`/`phases[]`；QMS：`standardRefs`/`workPointTemplates` | `operationName`（PLM） | 复用 `core.phase_rules.validate_operation_phases()`，重复 `phaseCode` 被拦截 |
| `CalendarProfile`（L0 锚点） | `erp_calendar`（ERP）、`factory_calendar`（MES） | ERP：`calendarCode`/`displayName`/`workdaysPerWeek`/`shifts`/`effectiveHoursPerDay`；MES：`exceptions`/`timezone` | `effectiveHoursPerDay`（ERP） | `shifts`/`exceptions` 结构化字段经正常映射路径进入候选 |

每组字段组均配置 `writeMode: inbound_contribution`、`requiredForPromotion: true`、`sourceVersionFormat: integer`；本组对象均无 `controlled_action_only` 组，必需入站组补齐后直接升版。

## L0/L1 `sourceVersion` vs `externalVersion` 处理方式

- **L1 既有对象且 Schema 声明 `sourceVersion`（WorkOrder）**：沿用既有行为写入 `sourceVersion` 并保持 `mappingRef`，同时清理 `externalVersion`，既有 WorkOrder 拼装/脏数据演练断言零变化。
- **L1 既有 `profiles/schemas/objects/*.schema.json` 对象（ManufacturingRole/BOPRoute/OperationDefinition）**：其公共 `BaseEntity` 仅声明 `externalVersion` + `mappingRef`、未声明 `sourceVersion`；顶层 `unevaluatedProperties: false` 会拦截未声明键，因此按 Schema 声明探测结果写入 `externalVersion`（取权威主来源片段版本）+ `mappingRef`，不写 `sourceVersion`。
- **L0 `packages/sc_cdm_core/schemas/anchors/*.schema.json` 对象（MaterialDefinition/CalendarProfile 等）**：同样写入 `externalVersion` + `mappingRef`；对象校验优先查 `profiles/schemas/objects/{kind}.schema.json`，缺失时回退到 `packages/sc_cdm_core/schemas/anchors/{kind}.schema.json` 并复用 `sc_cdm_core.validate_anchor(kind, obj)`，错误统一汇总为 `E_SCHEMA_VALIDATION_FAILED`（提升失败最终错误码维持既有 `E_PROMOTION_VALIDATION` 口径）。

## 已知边界与风险说明

- **业务规则按 `target_kind` 分发**：`WorkOrder` 继续调用 `validate_work_order_business_rules()` 且 `adoptedBopRouteRef` 规范关系边仅在 `target_kind == "WorkOrder"` 时写入；`OperationDefinition` 调用 `validate_operation_phases()`；5 类对象统一补充业务编码文本校验，不再误调用 WorkOrder 公差校验。
- **`standardMapping` 覆盖**：`_STANDARD_MAPPINGS` 已覆盖 WorkOrder、MaterialDefinition、ManufacturingRole、BOPRoute、OperationDefinition、CalendarProfile、Site、BOMDefinition、OrderDemand、PhysicalAsset；单对象 `assembly.standardMapping` 覆写需通过 `validate_authority_matrix()` 字段与 `mappingType` 枚举校验。
- **结构化映射字段**：`control_plane/integration.py` 映射校验白名单补充 `capabilityTags`/`hierarchyScope`/`requiredRoleCapabilities`/`standardRefs`/`workPointTemplates`/`phases`/`shifts`/`exceptions`，5 类对象的复杂字段可经正常 `save_mapping` + `execute_mapping` 链路进入拼装，不再依赖测试注入候选 JSON。
- **sc_cdm_core 回退依赖**：`control_plane/assembly.py` 按需将 `packages/` 加入 `sys.path` 并导入 `sc_cdm_core.validate_anchor`；若发布包未携带 `packages/`，锚点对象校验会返回明确错误而非静默通过。
- **未执行范围**：本环境无 Docker 与浏览器，未执行 integration、e2e 与真实浏览器验证；本分支仅改动 Owned Paths，未触碰禁止修改路径或只读基线目录。