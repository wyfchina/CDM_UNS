# Phase 3 Wave 3A 阶段核查与实测验证报告

> **验证状态**：`Phase 3 Wave 3A 离线契约（7/7 PASS）、全量单元与本地容器集成回归（22/22 PASSED）、JS 语法检查（5/5 退出码 0）、MCP stdio 探针与浏览器只读实机巡检均已通过；Wave 3B/3C 与真实产线直连待后续推进`  
> **关联基线**：[v0.3 Phase 3 Wave 3A 开发规格书](../specs/v0.3_phase3_wave3a_spec.md)、[Phase 2 核查报告](phase2_check.md)、[分期建设路线](../phase-roadmap.md)、[术语与缩写辞典](../glossary.md)  
> **状态红线**：Wave 3A 全部验证数据与试点配置保持 `dataOrigin="synthetic_demo"` 与 `authorityStatus="candidate_not_approved"`，未接入真实车间 PLC / OPC UA 服务器、MES/PLM 生产接口或生产外部 OpenMetadata/Neo4j 实例。

---

## 1. Wave 3A 已实施交付清单

| 模块 | 文件路径 | 核心实现与边界约束 |
| :--- | :--- | :--- |
| **开发规格书** | [v0.3_phase3_wave3a_spec.md](../specs/v0.3_phase3_wave3a_spec.md) | 明确 Wave 3A 四项交付边界、Append-Only 触发器约束、单向只读边界与非目标，严守 `core/`、`profiles/`、`data/` 零改动 |
| **声明式设备模板与实例化** | [device_profiles.py](../../control_plane/device_profiles.py)<br>[device_profiles.js](../../control_plane/static/device_profiles.js) | 提供 2 套默认声明式设备模板（`dp-nutrunner-std`、`dp-helium-std`）、模板新建/校验（拦截脚本类键名）、物理资产引用删除拦截（`E_CONFIG_DELETE_BLOCKED` HTTP 409）及按 `{device}` 占位符一键实例化生成 `PhysicalAsset` + `ports` + `AssetConnection` + 备机 `assetRoleMappings` |
| **只追加反馈数据层（FDL）** | [schema.sql](../../ledger/schema.sql)<br>[store.py](../../ledger/store.py) | 统一账本新增 `fdl_feedback_records` 表（`record_type` 限 `PROPOSAL` / `DECISION` / `OUTCOME`，`source_actor_type` 限 `AI_AGENT` / `HUMAN` / `SYSTEM`）与 SQLite 物理触发器 `trg_fdl_no_update` / `trg_fdl_no_delete`（触发 `FDL_APPEND_ONLY_VIOLATION` 阻断改删）；实现 `append_fdl_record()`（同事务写入 SHA-256 哈希审计链 `APPEND_FDL_*`）与 `list_fdl_records()` |
| **单向只读本体投影适配器** | [ontology_projector.py](../../adapters/ontology_projector.py) | 实现只读单向 `project_ontology()`，支持 `graph_json`、`openmetadata` 与 `neo4j_cypher` 三种导出格式，统一输出 `projectionMeta`、`counts`（节点/规范边/IoTDB 时序指针/现场配置血缘）并保留 `dataOrigin` 与 `authorityStatus` |
| **只读 MCP 服务端** | [mcp_readonly.py](../../control_plane/mcp_readonly.py)<br>[run_readonly_mcp.py](../../scripts/run_readonly_mcp.py) | 提供 JSON-RPC 2.0 `ReadonlyMCPServer`（HTTP `POST /api/v1/mcp` 与 stdio 脚本），开放 6 个全部声明 `readOnlyHint=True`、`destructiveHint=False` 的只读工具（`cdm_list_standard_documents`、`cdm_get_canonical_relations`、`cdm_get_governance_gates`、`cdm_query_product_traceability`、`cdm_query_work_order_context`、`cdm_validate_candidate_payload`），未知或写操作工具返回 `-32601` |
| **双工作面接口与前端整合** | [governance_catalog.py](../../control_plane/governance_catalog.py)<br>[service.py](../../control_plane/service.py)<br>[app.py](../../control_plane/app.py)<br>[governance.js](../../control_plane/static/governance.js)<br>[i18n.js](../../control_plane/static/i18n.js)<br>[index.html](../../control_plane/static/index.html)<br>[app.js](../../control_plane/static/app.js) | 1）关系图谱连线新增中文关系动词与基数标签（支持焦点/全部切换）；2）代码对照表拆分为「企业主数据代码表（上游标准层）」与「设备型号模板专属代码表（接入层）」；3）工厂控制面新增「设备模板」页，治理面新增「本体投影与只读 MCP」与「反馈档案（FDL）」页；4）新增 REST 路由 `/api/v1/device-profiles`、`/api/v1/config/draft/device-profiles`、`/api/v1/config/draft/connections/instantiate`、`/api/v1/projection/ontology`、`/api/v1/mcp`、`/api/v1/mcp/tools`、`/api/v1/fdl/{records,proposals,decisions}` |
| **Wave 3A 自动化测试** | [test_phase3_wave3a.py](../../tests/test_phase3_wave3a.py) | 覆盖设备模板 CRUD/409 删除保护/一键实例化、三种格式本体投影（含 `counts` 一致性）、6 个只读 MCP 工具与写工具拦截、FDL 提案/审批入链及数据库触发器物理拦截 `UPDATE`/`DELETE` |

---

## 2. 实测验证结果

| 验证类型 | 执行命令 / 方式 | 实测结果与观察结论 |
| :--- | :--- | :--- |
| **离线契约与三层隔离审计** | `.venv\Scripts\python.exe scripts\validate_contracts.py` | 退出码 `0`，**7/7 PASS**（`core_dependency_isolation`、`json_schema_registry`、`isolated_site_configs`、`positive_16_cdm_objects`、`positive_runtime_and_relations`、`negative_golden_interceptions`、`controlled_excel_csv_import`），报告输出至 [contract_validation_report.json](../../output/contract_validation_report.json) |
| **全量单元测试与本地容器集成回归** | `.venv\Scripts\python.exe -m pytest tests -v` | 修复 `OpenMetadata` 缺失 `counts` 后重跑，**22/22 PASSED**（0 failed，0 skipped，耗时 `16.68s`），包含 `tests/test_phase3_wave3a.py` 与本地健康运行的 `cdm-uns-emqx`（5.8.6）+ `cdm-uns-iotdb`（1.3.3）容器 `test_real_emqx_and_iotdb_t01_to_t10_closure` |
| **离线单元测试（不含容器）** | `.venv\Scripts\python.exe -m pytest tests -m "not integration" -v` | **21/21 PASSED**（1 deselected，耗时 `7.64s`） |
| **前端脚本语法检查** | `node --check control_plane\static\{i18n,connections,device_profiles,governance,app}.js` | 5 个 JS 文件全部退出码 `0`，无语法错误 |
| **只读 MCP stdio 探测** | `'{"jsonrpc":"2.0","id":1,"method":"initialize"}' \| .\.venv\Scripts\python.exe scripts\run_readonly_mcp.py --env test` | 退出码 `0`，返回 `serverInfo.name = "cdm-uns-readonly-mcp"`、`version = "0.3.0"`、`capabilities.tools.listChanged = false` |
| **浏览器实机只读验收（两轮）** | 浏览器子代理访问 `http://127.0.0.1:8090`（只读巡检，未提交破坏性写入/发布/删除） | **首轮巡检**：确认「工厂控制面 → 设备模板」列表与新建/实例化中文表单、顶栏治理面「关系图谱」连线动词+基数标签、「代码对照表」双层分组、只读 MCP 工具试调返回 `16` 张单据与 `"readonly": true`、「反馈档案（FDL）」界面渲染正常且控制台 `0` 报错；同时发现切换 `OpenMetadata` 时 4 张 KPI 卡片显示 `0 / 0 / 0 / 0`。<br>**修复与第二轮复核**：在 [ontology_projector.py](../../adapters/ontology_projector.py) 的 `_to_openmetadata_payload()` 补齐 `"counts": base["counts"]` 并重启本地服务后，浏览器子代理复核确认 `OpenMetadata` 4 张 KPI 卡片与 `GraphJSON` 一致显示为 `21 / 39 / 15 / 5`，预览 JSON 正确切换，控制台保持 `0` 条 JS 报错（主机宿主已核验最终截图与无阻断访问）。 |

---

## 3. 明确未覆盖边界（留待 Wave 3B / 3C 与现场条件就绪）

1. **只读基线未变更**：`core/`、`profiles/`、`data/` 保持只读，未改变核心 16 个 CDM 对象结构与既有 UNS Topic 契约。
2. **未对接真实设备与外部生产本体系统**：尚无真实车间 PLC / OPC UA Browse 地址空间浏览、MES/PLM 生产库直连或外部线上 OpenMetadata / Neo4j 实例自动推送流水线（当前以单向 JSON / Cypher 导出与只读本地试调为准）。
3. **高阶专题与生产级加固留待后续波次**：`EC-030/031`（NC/机器人程序包）、物流 `HandlingUnit`/`BinSlot` 与 EPCIS 2.0 投影、生产 TLS/双向证书、RBAC 多角色权限、GitOps 发布流及 PostgreSQL 账本切换仍属 Wave 3B / 3C 范围。
4. **浏览器巡检覆盖边界**：设备模板创建提交、一键实例化落盘、FDL 表单实际追加写入等写操作均由后端 `tests/test_phase3_wave3a.py` 自动化用例验证；浏览器端仅执行只读展开、切页、工具试调与取消收起验证，未污染本地运行态配置。
