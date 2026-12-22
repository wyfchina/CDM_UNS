# PC-5 门禁记录：完成独立部署的安全和运维基线

| 项目 | 内容 |
| --- | --- |
| 基线 commit | `0517cb5`（PC-4 完成：贯通首个可配置单件制造闭环并保留履历凭据） |
| 日期 | 2026-12-21 |
| 环境 | Windows 11；Python 3.10.11；pytest 9.2.0；Docker Compose 服务 EMQX 5.8（healthy）+ Apache IoTDB 1.3.3（healthy）+ simulator 独立容器（healthy） |
| 依据 | [产品候选版开发计划](../product-candidate-development-plan.md) PC-5；[ADR 0001](../adr/0001-product-candidate-validation-boundary.md) Q11/Q12/Q13；[ADR 0002](../adr/0002-candidate-technical-baseline.md) B1–B6；[独立部署与运维手册](../operations/deployment-operations.md) |
| 结论 | **PC-5 通过**：客户独立部署配置支持工厂/站点并严格使用单 SQLite 实例账本；干净环境可安装、重复安装与重复升级幂等、降级/身份冲突被拒；角色授权扩展并覆盖越权默认拒绝；连接器凭据加密存储，明文不落库/不落审计/不落日志/不落备份，缺失/过期/吊销/主密钥缺失/密文篡改均 fail closed；健康检查、结构化日志与敏感字段打码可用；部署级备份可恢复到原根与干净根并重新可用。非 Docker 65 passed + Docker 集成 5 passed（合计 70/70）；契约测试报告 13/13 passed |

## 1. 交付物与代码变更

| 任务 | 变更文件 | 内容摘要 |
| --- | --- | --- |
| PC-5-01 每客户独立部署配置 | `profiles/deployment/customer-a-deployment.example.json`、`control_plane/deployment.py` | 新增部署配置 schema `deployment-profile/v1`：部署/客户身份、`storage.engine=sqlite` 与 `singleInstance=true` 强校验、多工厂多站点配置路径解析与站点配置校验、默认站点校验；示例含 `factory-a/site-x` 与 `factory-demo/site-alpha`，站点切换复用同一 SQLite 账本并写 `ACTIVATE_SITE_CONFIG` 审计 |
| PC-5-02 干净环境安装与升级流程 | `scripts/deploy.py`、`control_plane/deployment.py`、`control_plane/version.py` | 新增安装/升级/状态/站点切换/备份/恢复/校验 CLI（`install`/`upgrade`/`status`/`activate-site`/`backup`/`restore`/`verify`）；安装在干净根生成主密钥、物化站点配置、初始化账本、激活默认站点并写 `INSTALL_DEPLOYMENT` 审计；升级拒绝降级、升级前自动备份、执行迁移与 `UPGRADE_DEPLOYMENT` 审计；`verify_deployment` 校验账本完整性、审计链、站点配置 sha256、主密钥指纹、单 SQLite 实例与迁移完整性 |
| PC-5-03 连接器凭据保护 | `control_plane/credentials.py`、`ledger/migrations.py`、`control_plane/closed_loop.py`、`control_plane/app.py` | 迁移 5 `pc5_security_ops` 新建 `connector_credentials`；纯标准库加密信封（PBKDF2-HMAC-SHA256 120000 次 + HMAC-SHA256 CTR + encrypt-then-MAC）、主密钥文件/环境变量加载与指纹、存储/列表/解析/轮换/吊销/过期校验与审计（不含明文密文）；闭环 `credentialRef` 从保险库解析 API Key，凭据错误在 `setup` 步骤失败且不发起外部调用；新增凭据管理 HTTP 接口 |
| PC-5-04 越权/凭据缺失/失效测试扩展 | `profiles/authorization/role_action_matrix.json`、`control_plane/app.py`、`tests/test_pc5_deployment_security.py` | 角色矩阵新增 `platform-admin` 并扩展 operator/team-lead/quality-engineer/governance-approver/auditor 动作；管理接口和闭环路由按 `X-Actor-Id`/`X-Actor-Role` 鉴权（未知角色/缺失/越权 403）；测试覆盖 6+1 类角色、未认证/越权、凭据缺失/过期/吊销/连接器不匹配/主密钥缺失/密文篡改/错误主密钥、外部过期 API Key 拒绝 |
| PC-5-05 重复安装与升级 | `control_plane/deployment.py`、`tests/test_pc5_deployment_security.py` | 同版本重复安装返回 `ALREADY_INSTALLED` 且 `installCount` 不增、不改数据；同版本升级返回 `UP_TO_DATE`；升级后数据与凭据保留；降级 `E_DEPLOYMENT_DOWNGRADE`；不同客户/部署身份冲突 `E_DEPLOYMENT_IDENTITY_CONFLICT`；均覆盖测试与 CLI 冒烟 |
| PC-5-06 健康检查与结构化日志 | `control_plane/observability.py`、`control_plane/service.py`、`control_plane/app.py` | `APP_VERSION=0.2.0`；`GET /api/v1/health` 聚合数据库完整性/迁移/审计链/SQLite 单实例/日志检查并返回 `status/version/deployment/configuration`；新增 `/api/v1/health/live` 与 `/api/v1/health/ready`（降级 503）；JSONL 结构化访问与操作日志，`X-Request-Id` 回显/生成，敏感字段自动打码 `***`，`GET /api/v1/ops/logs` 查询 |
| PC-5-07 备份恢复演练 | `control_plane/deployment.py`、`control_plane/app.py`、`tests/test_pc5_deployment_security.py` | 部署级 `backup_deployment` 先写 `BACKUP_DEPLOYMENT` 审计再在线备份 SQLite，并复制清单/活动配置/站点配置，不包含主密钥；`restore_deployment` 恢复前校验备份账本完整性、身份冲突、主密钥必需与指纹匹配，恢复后 `verify_deployment` 与健康检查；测试覆盖同根恢复（破坏数据与凭据后恢复）与干净根恢复（必须显式提供主密钥，缺失 `E_DEPLOYMENT_MASTER_KEY_REQUIRED`，损坏备份 `E_DEPLOYMENT_BACKUP_CORRUPT` 拒绝）；新增应用内 `POST /api/v1/ops/ledger-backups`（`BACKUP_LEDGER` 审计） |
| 回归适配 | `tests/test_pc1_consistency.py`、`tests/test_pc3_semantics.py`、`tests/test_pc4_closed_loop.py`、`tests/test_pc4_simulator_integration.py` | 迁移断言更新为 `[1,2,3,4,5]` 与 `migrationCount=5`；PC-4 HTTP 路由测试补充新增的 `X-Actor-Id`/`X-Actor-Role` 请求头 |
| 运维文档 | `docs/operations/deployment-operations.md` | 记录部署形态、目录结构、安装/升级/站点切换、凭据保护与角色表、健康检查/日志、备份恢复演练步骤与已知限制 |

## 2. PC-5 通过条件核对

| 要求 | 实现与证据 | 状态 |
| --- | --- | --- |
| 每客户独立部署配置，部署内支持工厂和站点配置 | `profiles/deployment/customer-a-deployment.example.json` 定义独立 `deploymentId/customerId`、两个工厂两个站点及默认站点；`load_deployment_profile` 强校验身份、SQLite 单实例与站点配置一致性；`install_deployment` 物化 `site_configs/<factory>/<site>/config.json` 并在清单记录 sha256；`activate_deployment_site` 切换站点复用同一 `runtime/test_ledger.db` 并保留历史对象与审计；`test_pc5_clean_install_repeat_install_upgrade_and_downgrade_guard`、`test_pc5_site_switch_uses_single_sqlite_ledger_and_profile_validation` 覆盖 | 已满足 |
| 部署包可在干净环境安装并升级，重复安装与重复升级幂等且不丢数据 | `scripts/deploy.py install/upgrade` 在临时干净根完成安装、重复安装、升级、重复升级、降级拒绝、身份冲突与 CLI 冒烟；`test_pc5_clean_install_repeat_install_upgrade_and_downgrade_guard`、`test_pc5_deploy_cli_install_status_verify_and_upgrade` 验证 `INSTALLED`/`ALREADY_INSTALLED`/`UPGRADED`/`UP_TO_DATE`/`E_DEPLOYMENT_DOWNGRADE`/`E_DEPLOYMENT_IDENTITY_CONFLICT`，升级前后对象与凭据保留 | 已满足 |
| 角色授权与越权调用测试正确 | 角色矩阵新增 `platform-admin` 并扩展闭环相关动作；管理端点与闭环路由按请求头动作鉴权，未认证/未知角色/越权均 403；`test_pc5_api_role_authorization_health_and_structured_logs` 覆盖 operator/quality-engineer/equipment-engineer/governance-approver/auditor/platform-admin/未知角色及部署、凭据、日志、备份、闭环源修订/异步事件接口 | 已满足 |
| 连接器凭据加密保护，凭据缺失/失效测试正确 | `CredentialVault` 加密信封落库，列表/审计/日志/备份均无明文或密文外泄；测试覆盖存储、轮换、吊销、过期、连接器不匹配、主密钥缺失（503）、密文篡改、错误主密钥（`E_CREDENTIAL_DECRYPT_FAILED`）；闭环 `credentialRef` 在未知/过期/吊销/缺字段时于 `setup` 失败且不发起外部调用，外部过期 API Key 在读取步骤失败且不新增产品对象；`test_pc5_credential_vault_encryption_lifecycle_and_no_plaintext_leak`、`test_pc5_closed_loop_credential_ref_fail_closed_on_missing_expired_revoked_and_external_reject` 覆盖 | 已满足 |
| 备份可恢复到可用状态（恢复演练） | `backup_deployment` 在线备份并排除主密钥；`restore_deployment` 对同根与干净根恢复后校验健康、审计链与数据/凭据可用；缺失主密钥、主密钥不匹配、损坏备份均明确拒绝；`test_pc5_deployment_backup_restore_drill_same_and_clean_root` 与 CLI `backup`/`restore` 冒烟覆盖 | 已满足 |
| 健康检查与结构化日志可用 | `/api/v1/health`、`/health/live`、`/health/ready` 返回数据库/迁移/审计链/存储/日志检查；访问日志写入 JSONL 并带 `X-Request-Id`，敏感字段（`secret`/`apiKey` 等）打码为 `***`；`test_pc5_api_role_authorization_health_and_structured_logs` 验证响应、日志字段、脱敏与查询接口 | 已满足 |
| 性能/SLA 不预设 | 未引入性能指标承诺；部署手册明确不承诺生产性能/SLA 与多实例并发写入，符合 ADR 0001 Q13 | 已满足 |

## 3. 测试结果

| 测试集 | 命令 | 结果 | 证据 |
| --- | --- | --- | --- |
| 非 Docker 全量回归 | `.venv\Scripts\python.exe -m pytest -m "not integration" -q --junitxml docs\evidence\PC-5\non-docker.xml` | **65 passed, 5 deselected**（38.82s） | [non-docker.txt](../evidence/PC-5/non-docker.txt)、[non-docker.xml](../evidence/PC-5/non-docker.xml) |
| Docker 集成 | `.venv\Scripts\python.exe -m pytest -m "integration" -q --junitxml docs\evidence\PC-5\docker.xml` | **5 passed, 65 deselected**（43.11s） | [docker.txt](../evidence/PC-5/docker.txt)、[docker.xml](../evidence/PC-5/docker.xml)、[docker-services.txt](../evidence/PC-5/docker-services.txt) |
| 契约测试集（独立脚本，含 MQTT） | `.venv\Scripts\python.exe scripts\run_contract_tests.py --env-file profiles\contract\environment.example.json --with-mqtt --output docs\evidence\PC-5\contract-report.json` | **13 passed, 0 failed, 0 skipped** | [contract-report.json](../evidence/PC-5/contract-report.json)、[contract-report.txt](../evidence/PC-5/contract-report.txt) |
| 合计 | — | **70/70 自动化测试通过，0 失败；契约报告 13/13 通过** | — |

- 非 Docker 65 项 = PC-0 基线 31 项 + PC-1 新增 9 项 + PC-2 新增 4 项 + PC-3 新增 7 项 + PC-4 新增 7 项 + PC-5 新增 7 项。
- PC-5 新增 7 项均位于 `tests/test_pc5_deployment_security.py`：干净安装/重复安装/升级/降级保护；站点切换与 profile 校验；凭据保险库加密与生命周期；闭环凭据引用 fail closed；API 角色授权/健康检查/结构化日志；部署备份恢复演练；部署 CLI 冒烟。
- Docker 集成 5 项沿用 PC-4 场景与模拟器容器，验证新增 HTTP 鉴权头下的闭环实时路径与既有集成能力无回归。
- 契约报告 `datasetSha256` 与 PC-3/PC-4 一致；报告与备份/日志证据不包含凭据明文。
- 证据目录：`docs/evidence/PC-5/`。

## 4. 未关闭事项与后续归属

| 事项 | 状态 | 归属 |
| --- | --- | --- |
| 第二场景（物料批次影响分析）配置、模拟器样例、批次状态/围堵模型与反向影响查询 | ADR 0003 已接受，第二场景未实现 | PC-6-01～PC-6-03 |
| 候选版总验收、UI 与交付文档分级验证状态展示 | 未开始 | PC-7 |
| 客户端真实系统接入与现场验收 | 仅模拟契约验证；未对客户系统执行，不得表述为客户系统已连通或现场验收完成（Q14） | 客户环境阶段 / PC-7 交付说明 |
| 定时备份调度、日志轮转/采集与告警推送 | 未内置；部署手册说明由运维侧调度采集 | 客户环境运维 / 后续 |
| Windows 主密钥 POSIX 0600 不生效 | 已记录于运维手册；需通过部署目录 ACL 限制访问 | 客户环境部署配置 |
| `docker-compose.yml` 模拟器开发用 API Key 明文环境变量 | 仅本地开发/契约环境使用，不属于独立部署凭据保险库配置；已写入运维手册边界说明 | 本地开发环境 / 客户环境部署配置 |

## 5. 门禁结论

PC-5 的每客户独立部署配置与多工厂/站点配置、干净环境安装与升级、重复安装/重复升级幂等与降级保护、角色授权扩展与越权测试、连接器凭据加密保护与失效测试、健康检查与结构化日志、部署级备份恢复演练、迁移 5、运维手册、测试与证据均已完成；满足 [产品候选版开发计划](../product-candidate-development-plan.md) PC-5 通过条件，允许进入 **PC-6：用第二个不同场景验证复用**。