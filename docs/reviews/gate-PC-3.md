# PC-3 门禁记录：使连接、映射和同步具备真实可执行语义

| 项目 | 内容 |
| --- | --- |
| 基线 commit | `d885364`（PC-2 完成：独立模拟器、故障注入、EMQX 接入与契约测试集） |
| 日期 | 2026-12-21 |
| 环境 | Windows 11；Python 3.10.11；pytest 9.2.0；Docker Compose 服务 EMQX 5.8（healthy）+ Apache IoTDB 1.3.3（healthy）+ simulator 独立容器（healthy） |
| 依据 | [产品候选版开发计划](../product-candidate-development-plan.md) PC-3；[ADR 0001](../adr/0001-product-candidate-validation-boundary.md) Q4/Q6/Q9/Q10/Q13/Q14；[模拟器与连接器契约 v1](../specs/simulator-contract-v1.md)；[权威归属矩阵示例](../../profiles/authority/authority-matrix.example.json) |
| 结论 | **PC-3 通过**：数据集幂等身份/同步批次/游标、错误分类与退避重试、外部调用状态与人工对账、映射校验/确认审计/转换执行/权威归属矩阵边界/接入即分析只读候选、模拟器 REST 连接器插件全部交付；非 Docker 51 passed + Docker 集成 4 passed（合计 55/55）；契约测试报告 13/13 passed；DEF-012～DEF-015 关闭 |

## 1. 交付物与代码变更

| 任务 | 变更文件 | 内容摘要 |
| --- | --- | --- |
| PC-3-01 数据集幂等身份 | `ledger/migrations.py`（迁移 3 `pc3_integration_execution`）、`control_plane/integration.py` | `integration_datasets` 增加 `source_version`、`sync_batch_id`、`source_cursor`、`payload_sha256`、`identity_status`，建立 `UNIQUE(connector_id, source_record_id, source_version)`；旧库升级按同身份保留最早记录；`ingest_dataset()` 同身份重复返回 `duplicate=true` 且返回原 `datasetId`；载荷摘要不一致标记 `CONFLICT` 并写入隔离区 `E_DATASET_VERSION_CONFLICT` |
| PC-3-02 同步批次、接收时间与增量游标 | `ledger/migrations.py`、`control_plane/integration.py`、`control_plane/app.py` | 新增 `integration_sync_batches`（开始/结束时间、状态、游标前后、接收/创建/重复/拒绝计数、错误信息）与 `integration_sync_cursors`；`begin_sync_batch`/`finish_sync_batch`/`sync_records`/`sync_incremental` 及查询接口；自动接收也生成批次；增量同步读取游标、写回 `nextCursor` 并记录同步审计 |
| PC-3-03 错误分类与重试策略 | `control_plane/integration.py`、`adapters/simulator_rest.py` | `IntegrationCallError` + `_classify_external_error` 区分 `AUTHENTICATION`/`AUTHORIZATION`/`VALIDATION`/`BUSINESS_REJECTED`/`TIMEOUT`/`TRANSIENT_ERROR`/`NOT_IMPLEMENTED`，解析模拟器错误包络与 HTTP 状态；不可重试错误立即终止；可重试错误指数退避（默认 base 50ms、max 200ms、maxElapsed 2s，可配置）；最大总耗时到达后停止重试并记录 `backoffSkipped=MAX_ELAPSED_EXCEEDED`；写操作强制幂等键并注入外部请求 |
| PC-3-04 外部调用状态、幂等续传与人工对账 | `ledger/migrations.py`、`control_plane/integration.py`、`control_plane/app.py` | `integration_calls` 增加错误码/类别/可重试/操作类型/重试历史/操作人/更新时间/对账状态；状态覆盖 `SUCCEEDED`/`FAILED`/`REJECTED`/`PENDING`/`NEEDS_RECONCILIATION`；写超时或写连接中断进入 `NEEDS_RECONCILIATION` 不自动成功；`PENDING` 不显示成功，可 `resume_call()` 以原幂等键续传；`reconcile_call()` 人工裁定成功/失败/拒绝并记录 `integration_call_reconciliations` 与审计；新增调用查询、续传、对账 HTTP 路由 |
| PC-3-05 映射治理、执行与权威归属边界 | `control_plane/integration.py`、`control_plane/app.py`、`ledger/migrations.py` | `validate_mapping_definition()` 校验连接器注册、源路径语法、目标对象/字段（来自权威矩阵字段与写作用域）、转换规则（trim/upper/lower/number/integer/boolean/required/default/prefix/suffix/replace）与 enumMap；保存与确认写审计 `SAVE_INTEGRATION_MAPPING`/`CONFIRM_INTEGRATION_MAPPING`，确认复核规则并持久化校验结果；`execute_mapping()` 驱动转换生成 `READ_ONLY_CANDIDATE`，缺失/类型/枚举/必填错误进入 `integration_quarantine`（同步记 `issue_queue`），重复执行不产生重复候选；`promote_candidate()` 按对象字段来源与动作 writeScope 校验权威边界，越权进入隔离区并持久化（不在回滚中丢失），T06 下模拟/合成来源对象保持 `candidate_not_approved`，写正式对象并记审计 |
| PC-3-05 接入即分析只读候选 | `control_plane/integration.py` | `instant_analysis()` 升级为 `heuristic_candidate_v2`：识别嵌套对象（WorkOrder/ProductSN/MaterialLot/ManufacturingRole 等）、关系边与引用，输出 `sourceCounts`、`objects`（含 `basis`、来源记录）、`relationEdges`、`relationEdgeCount`、`evidenceBasis`、`candidateCount`，显式声明 `writesOfficialFacts=false`、`isCompleteOntologyAnalysis=false`；保留 `mode=read_only_candidate`、`objectCounts` 等兼容字段；不写入 `cdm_objects` |
| PC-3 模拟器 REST 连接器插件 | `adapters/simulator_rest.py` | `SimulatorRestConnector` 实现 `read`/`write`/`incremental`/`health_check`，声明 `read/write/pagination/incremental/health`；映射模拟器 `/sim/v1` 读与 7 类写动作；解析成功/错误包络为统一结果或 `IntegrationCallError`；写操作携带 `Idempotency-Key` 与 `idempotencyKey`；凭据仅在插件内存，不进入数据集/映射/候选；健康检查返回真实探测结果与数据集哈希 |
| 回归与迁移测试 | `tests/test_pc3_semantics.py`、`tests/test_pc3_simulator_integration.py`、`tests/test_pc1_consistency.py` | 新增 7 项非 Docker 测试（数据集幂等/冲突/批次/游标、错误分类/退避/最大总耗时/PENDING 续传/人工对账、映射校验/确认审计/执行/隔离/重复执行/候选提升/T06/权威矩阵与动作写作用域、嵌套对象与关系边只读分析、模拟器连接器本地往返与故障包络分类、HTTP 路由、旧库升级迁移 3）；新增 1 项 Docker 集成测试（真实模拟器服务故障注入分类与连接器→数据集→映射→只读候选→经校验正式对象全链路）；`tests/test_pc1_consistency.py` 迁移/备份断言随迁移 3 更新为 `[1,2,3]`/`migrationCount=3` |
| 接口扩展 | `control_plane/app.py` | 扩展 `POST /api/v1/integrations/call` 返回错误分类与状态码（`SUCCEEDED` 200、`PENDING`/`NEEDS_RECONCILIATION` 202、`REJECTED` 409、`FAILED` 502）；新增 `/integrations/calls`、`/calls/{id}`、`/calls/{id}/resume`、`/calls/{id}/reconcile`、`/mappings/validate`、`/mappings/execute`、`/candidates`、`/candidates/{id}/promote`、`/quarantine`、`/datasets` 查询、`/sync/batches`、`/sync/cursors`、`/sync/incremental`；原路由保持兼容 |

## 2. PC-3 通过条件核对

| 要求 | 实现与证据 | 状态 |
| --- | --- | --- |
| 连接器 → 数据集 → 映射 → 只读候选 → 经校验正式对象/动作可流转 | `test_pc3_mapping_validation_confirm_execute_quarantine_and_authority_boundary`：ERP 连接器数据集经已确认映射生成只读候选，提升为 `WorkOrder` 正式对象；`test_pc3_simulator_rest_connector_roundtrip_and_fault_classification` 与 Docker `test_pc3_live_simulator_connector_faults_and_mapping_flow` 从真实模拟器 REST 读取工单，经数据集、映射、候选提升写入 `cdm_objects`，且模拟来源对象保持 `candidate_not_approved` | 已满足 |
| 重复同步不产生重复事实 | 同 `connector_id + source_record_id + source_version` 重复接收返回同一 `datasetId` 且 `duplicate=true`；`UNIQUE` 索引 + 迁移 3 旧库去重；`test_pc3_dataset_idempotency_conflict_sync_batch_and_cursor` 覆盖同载荷重复、载荷摘要冲突进入隔离、不同 `sourceVersion` 新版本、增量同步两次不重复新增；映射重复执行 `duplicateCandidateCount=2` 且候选总数不变 | 已满足 |
| 未确认外部操作不显示成功 | `PENDING` 与 `NEEDS_RECONCILIATION` 状态均非 `SUCCEEDED`，HTTP 返回 202 且 `passed=false`；写超时/写连接中断 attempts=1 进入 `NEEDS_RECONCILIATION`；`PENDING` 续传成功后才变为 `SUCCEEDED`；人工对账写入记录与审计；`test_pc3_error_classification_retry_pending_and_reconciliation` 覆盖登录失败、业务拒绝、暂时故障退避、读超时重试、写超时需对账、最大总耗时、续传与人工裁定、幂等重放 | 已满足 |
| 能力目录与接口行为一致 | 插件按实际实现方法声明能力（`read/write/pagination/incremental/health`）；`writeonly` 插件读操作返回 `FAILED` 且 `errorCategory=NOT_IMPLEMENTED`；`SimulatorRestConnector` 实际提供全部声明能力并经健康检查；连接器健康检查返回真实探测、延迟、详情与错误原因 | 已满足 |
| DEF-012 关闭判据 | 错误分类、`retryable` 标志、指数退避 `backoffMs=[50,100]`、最大总耗时约束；认证/业务/校验/未实现不重试；写操作要求幂等键并注入外部请求 | 已关闭 |
| DEF-013 关闭判据 | 数据集唯一约束与重复同步测试；同步批次包含接收时间与计数、游标持久化与推进；重复同步不新增数据集/候选 | 已关闭 |
| DEF-014 关闭判据 | 保存/确认校验连接器、源字段路径、目标对象/字段、转换规则与 enumMap；确认写 `CONFIRM_INTEGRATION_MAPPING` 审计；确认映射执行转换并生成只读候选与经校验正式对象；失败进入隔离区 | 已关闭 |
| DEF-015 关闭判据 | 接入即分析输出嵌套对象、关系边、来源数量与识别依据，显式只读候选、不写入正式事实、不宣称完整 Ontology 分析；保留原有 `objectCounts` 兼容输出 | 已关闭 |

## 3. 测试结果

| 测试集 | 命令 | 结果 | 证据 |
| --- | --- | --- | --- |
| 非 Docker 全量回归 | `.venv\Scripts\python.exe -m pytest -m "not integration" -q --junitxml="docs\evidence\PC-3\non-docker.xml"` | **51 passed, 4 deselected**（11.27s） | [non-docker.txt](../evidence/PC-3/non-docker.txt)、[non-docker.xml](../evidence/PC-3/non-docker.xml) |
| Docker 集成 | `.venv\Scripts\python.exe -m pytest -m "integration" -q --junitxml="docs\evidence\PC-3\docker.xml"` | **4 passed, 51 deselected**（33.66s） | [docker.txt](../evidence/PC-3/docker.txt)、[docker.xml](../evidence/PC-3/docker.xml)、[docker-services.txt](../evidence/PC-3/docker-services.txt) |
| 契约测试集（独立脚本，含 MQTT） | `.venv\Scripts\python.exe scripts\run_contract_tests.py --env-file profiles\contract\environment.example.json --with-mqtt --output docs\evidence\PC-3\contract-report.json` | **13 passed, 0 failed, 0 skipped** | [contract-report.json](../evidence/PC-3/contract-report.json)、[contract-report.txt](../evidence/PC-3/contract-report.txt) |
| 合计 | — | **55/55 自动化测试通过，0 失败；契约报告 13/13 通过** | — |

- 非 Docker 51 项 = PC-0 基线 31 项 + PC-1 新增 9 项 + PC-2 新增 4 项 + PC-3 新增 7 项。
- Docker 集成 4 项 = 既有 EMQX/IoTDB T01–T10 闭环 1 项 + PC-2 契约全量实跑 1 项 + PC-2 控制面 MQTT 消费/幂等 1 项 + PC-3 模拟器 REST 连接器/故障分类/映射提升全链路 1 项。
- 契约报告 `datasetSha256=f7895921bd71dbcb71ec42de993e8bd156161b4f0da74403bd352b9899e096ea`，环境为 `local-simulator`，报告不包含 API 凭据与 MQTT 密码。

## 4. 未关闭事项与后续归属

| 事项 | 状态 | 归属 |
| --- | --- | --- |
| 连接器凭据加密存储、最小权限与失效扩展测试 | 不在 PC-3 范围；当前模拟器插件凭据仅保存在进程内存，不写入数据集/管理记录；凭据持久化保护仍归 PC-5-03/04（Q12） | PC-5 |
| 每客户独立部署、干净环境安装升级与恢复演练 | 未开始 | PC-5 |
| 完整制造闭环、第二场景隔离与全量回归 | 未开始；PC-3 已提供“连接器→数据集→映射→只读候选→正式对象/动作”的输入语义 | PC-4 / PC-6 |
| 客户环境真实执行 | 仅交付配置入口与示例，未对客户系统执行；不得表述为客户系统已连通或现场验收完成（Q14） | 客户环境阶段 / PC-7 交付说明 |
| 接入即分析完整本体推理/语义对齐 | 非候选版权限；当前明确为 `heuristic_candidate_v2` 只读候选，不宣称完整 Ontology 分析；后续治理增强跟踪 | 候选版后 / 已知限制 |
| 外部动作真实回写与多系统联合提升（如 ERP+PLM 字段联合组装工单） | 当前候选提升按单一连接器来源与权威矩阵校验，非权威字段进入隔离区；跨系统联合装配/审批流在 PC-4 闭环阶段按场景配置验证 | PC-4 |
| 模拟器控制面 UI 分级验证状态展示 | 未开始 | PC-7-02 |

## 5. 门禁结论

PC-3 的连接器真实执行语义、数据集幂等身份、同步批次与游标、外部调用错误分类/退避/状态/续传/人工对账、映射校验/确认审计/转换执行/权威归属边界/接入即分析只读候选、模拟器 REST 连接器插件与对应迁移、测试和证据均已完成；满足 [产品候选版开发计划](../product-candidate-development-plan.md) PC-3 通过条件，DEF-012～DEF-015 关闭。允许进入 **PC-4：用模拟器打通至少一个完整制造闭环并验证故障路径与单件追溯**。