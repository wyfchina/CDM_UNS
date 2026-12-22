# PC-2 门禁记录：冻结通用集成契约并建设独立模拟器

| 项目 | 内容 |
| --- | --- |
| 基线 commit | `454ebaf`（PC-1 完成，含 PC-2 契约冻结稿与权威归属矩阵示例） |
| 日期 | 2026-12-21 |
| 环境 | Windows 11；Python 3.10.11；pytest 9.2.0；Docker Compose 服务 EMQX 5.8（healthy）+ Apache IoTDB 1.3.3（healthy）+ simulator 独立容器（healthy，`python:3.9-slim`，fastapi 0.128.8 / uvicorn 0.39.0 / paho-mqtt 2.2.0） |
| 依据 | [产品候选版开发计划](../product-candidate-development-plan.md) PC-2；[ADR 0001](../adr/0001-product-candidate-validation-boundary.md) Q2/Q4/Q6/Q7/Q8/Q10/Q14；[ADR 0002](../adr/0002-candidate-technical-baseline.md) B1/B6；[模拟器与连接器契约 v1](../specs/simulator-contract-v1.md) |
| 结论 | **PC-2 通过**：契约冻结、独立模拟器与故障注入、EMQX 接入、契约测试集与客户环境配置入口全部交付；非 Docker 44 passed + Docker 集成 3 passed（合计 47/47）；契约测试报告 13/13 passed；重启后 reset 数据集哈希一致 |

## 1. 交付物与代码变更

| 任务 | 变更文件 | 内容摘要 |
| --- | --- | --- |
| PC-2-01 通用连接器与模拟业务契约 | `docs/specs/simulator-contract-v1.md` | 冻结连接器插件协议、REST 最小操作集、写操作幂等规则、MQTT 四类业务事件、故障注入与重置语义、错误分类映射、契约测试编号；本轮按实际基础契约修正 CloudEvents 1.0 信封样例（`schemaversion="0.3.0"`、小写治理扩展、`source=simulator_mes/simulator_qms`、载荷对象键）并同步管理面响应结构 |
| PC-2-02 独立模拟器服务与样例数据 | `simulator/__init__.py`、`simulator/sample_dataset_v1.json`、`simulator/state.py`、`simulator/app.py` | 独立 FastAPI 服务 `/sim/v1`：健康检查、ERP 工单分页、PLM 工艺路线、MES 工单、QMS 检验、ERP 增量游标；7 类写动作（工单接收、产品确认、工序开始、物料消耗、检验请求、质量放行、NCR 处置）；固定样例 `sim-dataset-v1` 全对象带 `source="simulated"`、`dataOrigin="simulation"`、`authorityStatus="candidate_not_approved"`；确定性 `datasetSha256`；`Authorization: Bearer` / `X-Simulator-Api-Key` 认证区分缺失 `E_AUTH_MISSING` 与失效 `E_AUTH_EXPIRED`；成功/错误包络顶层均为 `source="simulated"`；写操作 `Idempotency-Key`/`idempotencyKey` 同键同请求重放 `replayed=true`、同键异请求 `409 E_IDEMPOTENCY_CONFLICT`、缺键 `400 E_VALIDATION` |
| PC-2-03 故障注入、重置与运行管理 | `simulator/state.py`、`simulator/app.py` | 管理面 `/sim/v1/admin/reset`（清空幂等缓存/故障档/变更日志并重载样例）、`/state`、`/fault-profiles`（POST/GET/DELETE）；支持 `TIMEOUT`、`TRANSIENT_ERROR`、`BUSINESS_REJECT`、`AUTH_MISSING`、`AUTH_EXPIRED`、`DUPLICATE_DELIVERY`、`DELAY`、`RATE_LIMIT`；按 `match.system/operation/requestId` 匹配、`remainingCount` 递减、`ttlMs` 过期；命中响应附 `X-Simulator-Fault-Profile`/`X-Simulator-Fault-Type` 响应头；错误包络按契约区分 `FAILED`（超时/暂时故障）与 `REJECTED`（业务拒绝/认证失败）及 `retryable` |
| PC-2-04 权威归属矩阵契约 | `profiles/authority/authority-matrix.example.json`（PC-1 已提交，本轮核对） | 表达对象/字段来源、读取方向、权威系统、控制面写入白名单、动作权威/角色/确认方式、源版本与陈旧/迟到/冲突策略、模拟器覆盖项（仅模拟环境、`source="simulated"`） |
| PC-2-05 MQTT 异步事件与管道消费 | `simulator/events.py`、`simulator/mqtt_publisher.py`、`docker/emqx/acl.conf`、`data/sites/test/config.json` | 四类业务事件：`WorkOrderReleased`（`simulator_mes`）、`InspectionCompleted`/`QualityGateReleased`/`NonconformanceCreated`（`simulator_qms`）；CloudEvents 1.0 信封（`specversion=1.0`、`schemaversion=0.3.0`、`dataorigin=simulation`、`authoritystatus=candidate_not_approved`、`data.source=simulated`），载荷对象字段 `workOrder`/`inspectionRecord`/`qualityGateRelease`/`nonconformance`；MQTTv5 QoS 1 发布；EMQX ACL 仅允许两个模拟身份向对应模拟业务主题发布；测试站点四个业务主题 `publishers` 白名单登记模拟身份；管理面 `/sim/v1/admin/mqtt/publish` 支持指定 `eventId` 与 `duplicate`，写动作成功后自动发布对应事件 |
| PC-2-06 模拟器独立部署与健康检查 | `simulator/Dockerfile`、`docker-compose.yml`、`docker/emqx/acl.conf` | 新增独立 `simulator` Compose 服务（非与控制面合并进程），端口 8080，基于本地 `python:3.9-slim` 构建，容器健康检查访问 `/sim/v1/health`；依赖 EMQX healthy；EMQX 重启加载更新 ACL；重启容器后 reset 数据集哈希一致 |
| PC-2-07 契约测试集与可导出报告 | `contract_tests/__init__.py`、`contract_tests/suite.py`、`scripts/run_contract_tests.py` | 同一套用例覆盖 `CT-REST-01..08`、`CT-CAP-01`、`CT-MQTT-01..04`；支持独立模拟器与客户环境配置；JSON 报告含报告版本、套件版本、环境（脱敏、不含凭据）、数据集哈希、协议、场景、用例编号、通过/失败/跳过、耗时与详情；失败退出码非 0；非管理环境自动跳过故障注入/reset 用例；MQTT 用例可在未启用时跳过 |
| PC-2-08 客户测试环境配置入口 | `profiles/contract/environment.example.json`、`profiles/contract/environment.customer.example.json`、`scripts/run_contract_tests.py` | 配置文件定义 Base URL、认证头/方案、凭据及环境变量引用（`apiKeyEnv`/`expiredApiKeyEnv`/`passwordEnv`，不把真实凭据写入仓库）、管理面开关、MQTT Broker/订阅身份/Topic 前缀与客户站点配置路径；CLI 支持 `--env-file`、`--base-url`、`--api-key`、`--no-admin`、`--with-mqtt`、`--site-config`、`--output` 覆盖项，切换环境不改用例代码 |
| 回归测试 | `tests/test_pc2_contract.py`、`tests/test_pc2_simulator_integration.py` | 新增 4 项非 Docker 测试（完整业务写流程/幂等冲突、认证与 8 类故障/重置确定性/错误校验、MQTT 信封与自动事件/重复投递、契约套件本地实跑与客户配置入口解析）；新增 2 项 Docker 集成测试（全量 13 条契约用例针对 Compose 栈实跑；控制面 `MqttConsumerWorker` 消费模拟事件且重复投递 `DUPLICATE_IGNORED`） |

## 2. PC-2 契约要求核对

| 要求 | 实现与证据 | 状态 |
| --- | --- | --- |
| 首版覆盖 REST 请求/响应与 MQTT 异步事件 | 契约第 4–5 节；模拟器 REST 路由与 MQTT 四类事件；契约报告含 `CT-REST-01..08` 与 `CT-MQTT-01..04`（均 PASS） | 已满足 |
| 可配置权威归属矩阵（Q4） | `profiles/authority/authority-matrix.example.json`：对象/字段来源、动作权威、读取方向、写入允许范围、版本语义、仿真覆盖项 | 已满足（PC-3-05 执行写入边界） |
| 模拟器作为独立服务纳入 Docker Compose | `docker compose ps` 显示 `cdm-uns-simulator` Up healthy，与 EMQX、IoTDB 并列；证据 [docker-services.txt](../evidence/PC-2/docker-services.txt) | 已满足 |
| 固定样例初始化、重置 | `/sim/v1/admin/reset` 连续两次 `datasetSha256=f7895921bd71dbcb71ec42de993e8bd156161b4f0da74403bd352b9899e096ea`（`sim-dataset-v1`）；重置清空幂等缓存与活动故障档 | 已满足 |
| 正常业务响应、分页/增量、业务动作 | `CT-REST-01`（分页）、`CT-REST-02`（增量推进游标无重复）、`CT-REST-03`（写动作成功与幂等重放）；`test_pc2_contract.py` 覆盖全部 7 类写动作与拒绝分支 | 已满足 |
| 可控故障：超时、重复投递、业务拒绝、凭据缺失/失效 | `CT-REST-05`（504 `E_TIMEOUT` 且样例状态未变更）、`CT-REST-06`（409 `E_BUSINESS_REJECTED` 不可重试）、`CT-REST-07`（401 `E_AUTH_MISSING`/`E_AUTH_EXPIRED`）、`CT-MQTT-04`（`DUPLICATE_DELIVERY`/`DELAY`）；单测另覆盖 `TRANSIENT_ERROR`、`RATE_LIMIT`、`AUTH_MISSING` 故障档 | 已满足 |
| 显式标注仿真来源 | 所有 REST 响应顶层 `source="simulated"`；样例对象与 MQTT 信封/载荷 `source="simulated"`、`dataOrigin="simulation"`、`authorityStatus="candidate_not_approved"`；`core.envelope.validate_cloudevent_envelope` 对契约事件校验通过；未出现 approved/field_verified 标记 | 已满足 |
| 服务重启后可重置到一致状态 | 重启 `simulator` 容器后健康接口 `datasetSha256` 与 reset 后一致（`consistent=true`，`idempotencyKeyCount=0`，`faultProfileCount=0`）；证据 [restart-reset.txt](../evidence/PC-2/restart-reset.txt) | 已满足 |
| 同一套契约测试集、可导出报告 | `scripts/run_contract_tests.py --env-file profiles/contract/environment.example.json --with-mqtt --output ...` 生成 13 条用例报告；报告字段含协议、场景、用例编号、通过/失败/跳过、环境与数据集哈希 | 已满足 |
| 客户测试环境配置入口 | `profiles/contract/environment.customer.example.json` + `apiKeyEnv`/`passwordEnv` 环境变量注入；`--no-admin` 跳过管理面用例；未对真实客户系统执行，不声明客户已连通（Q14） | 已满足（入口预留） |
| Docker MQTT 真实消费与幂等 | `test_control_plane_consumer_accepts_simulator_event_and_ignores_duplicate`：模拟器经 EMQX 发布同 `eventId` 两次，`MqttConsumerWorker` 处理 1 次、重复忽略 1 次、无拒收 | 已满足 |
| 冻结文档与实现一致 | 修正契约第 5.2 节为标准 CloudEvents 1.0 信封与模拟发布身份，同步管理面响应结构、请求头说明和测试集实现入口；`data/sites/test/config.json` 登记模拟发布者以供消费者白名单校验 | 已满足 |

## 3. 测试结果

| 测试集 | 命令 | 结果 | 证据 |
| --- | --- | --- | --- |
| 非 Docker 全量回归 | `.venv\Scripts\python.exe -m pytest -m "not integration" -q --junitxml="docs\evidence\PC-2\non-docker.xml"` | **44 passed, 3 deselected**（15.25s） | [non-docker.txt](../evidence/PC-2/non-docker.txt)、[non-docker.xml](../evidence/PC-2/non-docker.xml) |
| Docker 集成 | `.venv\Scripts\python.exe -m pytest -m "integration" -q --junitxml="docs\evidence\PC-2\docker.xml"` | **3 passed, 44 deselected**（32.84s） | [docker.txt](../evidence/PC-2/docker.txt)、[docker.xml](../evidence/PC-2/docker.xml)、[docker-services.txt](../evidence/PC-2/docker-services.txt) |
| 契约测试集（独立脚本，含 MQTT） | `.venv\Scripts\python.exe scripts\run_contract_tests.py --env-file profiles\contract\environment.example.json --with-mqtt --output docs\evidence\PC-2\contract-report.json` | **13 passed, 0 failed, 0 skipped**（CT-REST-01..08、CT-CAP-01、CT-MQTT-01..04） | [contract-report.json](../evidence/PC-2/contract-report.json) |
| 重启与重置一致性 | 重启 `simulator` 容器后调用 `/sim/v1/health`、`/sim/v1/admin/reset`、`/sim/v1/admin/state` | `consistent=true`，哈希一致，幂等缓存与故障档清零 | [restart-reset.txt](../evidence/PC-2/restart-reset.txt) |
| 合计 | — | **47/47 自动化测试通过，0 失败；契约报告 13/13 通过** | — |

- 非 Docker 44 项 = PC-0 基线 31 项 + PC-1 新增 9 项 + PC-2 新增 4 项。
- Docker 集成 3 项 = 既有 EMQX/IoTDB T01–T10 闭环 1 项 + PC-2 契约全量实跑 1 项 + PC-2 控制面 MQTT 消费/幂等 1 项。
- 契约报告 `datasetSha256=f7895921bd71dbcb71ec42de993e8bd156161b4f0da74403bd352b9899e096ea`，环境为 `local-simulator`，报告不包含 API 凭据与 MQTT 密码。

## 4. 未关闭事项与后续归属

| 事项 | 状态 | 归属 |
| --- | --- | --- |
| 连接器真实执行、数据集幂等身份/同步游标、字段映射执行与接入即分析 | DEF-012～DEF-015 保持未关闭；PC-2 已提供模拟器与契约测试集作为输入 | PC-3-01～05 |
| 错误分类与外部调用 `PENDING`/`NEEDS_RECONCILIATION` 状态、重试历史与对账 | 契约已冻结错误码与语义，控制面执行未开始 | PC-3-03/04 |
| 控制面 T02 迟到/乱序旧版本拒收的模拟器端到端用例 | `CT-MQTT-03` 验证模拟器按序发布版本 2 后版本 1 及信封版本字段；控制面 T02 拒收已有账本/管道测试，模拟器事件接入闭环在 PC-3/PC-4 完成 | PC-3 / PC-4 |
| 客户测试环境真实执行 | 仅交付配置入口与示例，未对客户系统执行；不得表述为客户系统已连通或现场验收完成（Q14） | 客户环境阶段 / PC-7 交付说明 |
| 模拟器控制面 UI 分级验证状态展示 | 未开始 | PC-7-02 |

## 5. 门禁结论

PC-2 的契约冻结、独立模拟器服务、可控故障注入、MQTT 事件与 EMQX ACL/发布者白名单接入、独立部署与重启重置、同一套 REST/MQTT/控制面契约测试集、可导出报告和客户环境配置入口均已完成并有自动化与实跑证据，满足 [产品候选版开发计划](../product-candidate-development-plan.md) PC-2 通过条件；允许进入 **PC-3：使连接、映射和同步具备真实可执行语义**（以本门禁冻结契约为输入）。