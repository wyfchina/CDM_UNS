# 独立部署与运维手册（候选版 PC-5 基线）

| 项目 | 内容 |
| --- | --- |
| 适用范围 | CDM/UNS 产品候选版每客户独立部署（SQLite 单实例），含安装、升级、站点切换、凭据保护、健康检查、结构化日志与备份恢复演练 |
| 版本 | 候选版 `APP_VERSION=0.2.0`（`control_plane/version.py`） |
| 关联文档 | [产品候选版开发计划](../product-candidate-development-plan.md) PC-5、[ADR 0001](../adr/0001-product-candidate-validation-boundary.md) Q11–Q13、[ADR 0002](../adr/0002-candidate-technical-baseline.md) B1–B6、[PC-5 门禁记录](../reviews/gate-PC-5.md) |
| 边界 | 本文覆盖候选版部署运维基线；不承诺生产性能/SLA，不包含企业 SSO、集中式密钥管理（KMS）与客户真实系统接入 |

## 1. 部署形态与目录

每个客户部署对应一个独立部署根目录，根目录内只有一个活动 SQLite 账本；部署内可配置多个工厂与站点，站点切换复用同一账本并写审计。

典型部署根目录：

```text
<deployment-root>/
  deployment.json                 # 部署清单（身份、版本、活动站点、站点配置哈希、主密钥指纹）
  security/master.key             # 32 字节随机主密钥（0600；不在备份内）
  site_configs/<factory>/<site>/config.json
  runtime/
    test_ledger.db                # 唯一活动 SQLite 账本（含 WAL 文件）
    test_active_config.json       # 当前活动站点配置副本
    logs/control_plane.jsonl      # 结构化运行日志（JSONL）
    backups/ledger/...            # 应用内账本备份（POST /api/v1/ops/ledger-backups）
  backups/
    upgrades/<stamp>/             # 升级前自动账本备份
    ledger/<backupId>/            # 部署级备份（ledger.sqlite、deployment.json、active-config.json、site_configs/、backup-meta.json）
```

`profiles/deployment/customer-a-deployment.example.json` 给出示例：部署实例 `customer-a-local-01`，客户 `customer-a`，包含 `factory-a/site-x` 与 `factory-demo/site-alpha` 两个站点，默认站点为 `factory-a/site-x`。

部署配置强校验（`control_plane/deployment.py::load_deployment_profile`）：

- `schemaVersion` 必须为 `deployment-profile/v1`；
- 必须显式声明 `storage.engine=sqlite` 且 `storage.singleInstance=true`；
- 每个工厂至少一个站点，站点 `siteId` 在部署内唯一；
- 每个站点配置须通过站点配置校验，且 `enterprise==factoryId`、`site==siteId`，声明的 `environment`/`scenarioId` 与配置文件一致；
- 默认工厂/站点必须存在于配置中。

## 2. 环境准备

- Python 3.10+ 虚拟环境（仓库使用 `.venv\Scripts\python.exe`），运行控制面与部署 CLI 不需要新增第三方依赖。
- Windows PowerShell 7 或 Linux shell；SQLite 由 Python 标准库提供。
- 安装/升级/恢复会写部署根目录和账本，执行前确认目标目录权限正确；不要手工复制 `test_ledger.db` 作为备份（WAL 模式下必须使用 CLI/API 的在线备份）。

## 3. 安装、升级与站点切换

所有命令在仓库根目录执行：

```powershell
# 干净环境安装
.venv\Scripts\python.exe scripts\deploy.py install `
  --profile profiles\deployment\customer-a-deployment.example.json `
  --deployment-root output\deployments\customer-a-local-01 `
  --package-version 0.2.0

# 查看部署摘要与分层校验（账本/审计链/站点配置哈希/主密钥指纹/单 SQLite 实例/迁移）
.venv\Scripts\python.exe scripts\deploy.py status --deployment-root output\deployments\customer-a-local-01
.venv\Scripts\python.exe scripts\deploy.py verify --deployment-root output\deployments\customer-a-local-01

# 升级（先自动备份到 backups/upgrades/，再迁移并重新激活活动站点）
.venv\Scripts\python.exe scripts\deploy.py upgrade `
  --profile profiles\deployment\customer-a-deployment.example.json `
  --deployment-root output\deployments\customer-a-local-01 `
  --package-version 0.3.0

# 切换活动工厂/站点（复用同一 SQLite 账本）
.venv\Scripts\python.exe scripts\deploy.py activate-site `
  --deployment-root output\deployments\customer-a-local-01 `
  --factory-id factory-demo --site-id site-alpha
```

行为约定：

| 场景 | 结果 | 数据影响 |
| --- | --- | --- |
| 干净根安装 | `INSTALLED` | 生成主密钥、物化站点配置、初始化账本并激活默认站点，写 `INSTALL_DEPLOYMENT` 审计 |
| 同版本重复安装 | `ALREADY_INSTALLED`，`installCount` 不增 | 不改账本与配置，只做校验 |
| 已安装但版本不同再执行 install | `E_DEPLOYMENT_ALREADY_INSTALLED`（409） | 提示改用 `upgrade` |
| 部署根已有其他 `deploymentId`/`customerId` | `E_DEPLOYMENT_IDENTITY_CONFLICT`（409） | 拒绝混用账本 |
| 同版本升级 | `UP_TO_DATE` | 不写升级审计、不重复迁移 |
| 目标版本高于当前版本 | `UPGRADED`，先备份再迁移 | 账本数据、凭据与历史保留；写 `UPGRADE_DEPLOYMENT` 审计 |
| 目标版本低于当前版本 | `E_DEPLOYMENT_DOWNGRADE`（409） | 拒绝执行，当前版本与数据不变 |
| 未知站点切换 | `E_DEPLOYMENT_SITE_NOT_FOUND`（404） | 拒绝执行 |
| 切换站点 | `ACTIVATED` | 账号/配置切到新站点，账本路径不变，历史对象仍在同一账本，写 `ACTIVATE_SITE_CONFIG` 审计 |

## 4. 连接器凭据保护

### 4.1 主密钥

- 部署安装在 `<deployment-root>/security/master.key` 生成 32 字节随机主密钥（尽量设置 0600；Windows 上该 POSIX 权限位不生效，需通过目录 ACL 控制访问）。
- 独立运行（未使用部署 CLI）时默认密钥路径为 `<runtime>/security/master.key`；也可通过环境变量指定：
  - `CDM_UNS_MASTER_KEY`：64 位十六进制或 urlsafe base64 的 32 字节密钥；
  - `CDM_UNS_MASTER_KEY_FILE`：主密钥文件路径。
- 主密钥不进入部署备份、日志、审计或数据库；丢失主密钥将无法解密已有凭据，必须单独离线保管。

### 4.2 凭据保险库

- 表：`connector_credentials`（迁移 5 `pc5_security_ops`）。
- 加密：纯标准库实现——PBKDF2-HMAC-SHA256（120000 次）派生加密/认证密钥，HMAC-SHA256 CTR 密钥流加密，HMAC-SHA256 encrypt-then-MAC；密文信封格式 `v1$salt$nonce$ciphertext$tag`。
- 元数据列表（`GET /api/v1/security/credentials`）只返回 `credentialId`、`connectorId`、`systemKind`、`credentialType`、`label`、状态、过期时间、主密钥指纹等，不返回明文或密文；审计只记录元数据。
- 闭环运行通过 `credentialRef` 引用凭据，由 `CredentialVault.resolve_credential` 在启动连接器前解析 API Key；解析或凭据失败时闭环在 `setup` 步骤失败，不发起外部调用。
- 错误码：`E_CREDENTIAL_MASTER_KEY_MISSING`（503）、`E_CREDENTIAL_MASTER_KEY_INVALID`、`E_CREDENTIAL_MISSING`（空引用 400 / 未找到 404）、`E_CREDENTIAL_CONNECTOR_MISMATCH`、`E_CREDENTIAL_REVOKED`、`E_CREDENTIAL_EXPIRED`、`E_CREDENTIAL_DECRYPT_FAILED`（密文被篡改或主密钥不匹配）。

示例（HTTP 管理接口，需 `X-Actor-Id` / `X-Actor-Role` 请求头）：

```json
POST /api/v1/security/credentials
X-Actor-Id: platform-1
X-Actor-Role: platform-admin
{
  "credentialId": "sim-cred",
  "connectorId": "simulator",
  "systemKind": "MES",
  "credentialType": "api_key",
  "label": "simulator",
  "secret": {"apiKey": "sim-dev-key"},
  "expiresAt": "2999-01-01T00:00:00Z"
}
```

轮换：`POST /api/v1/security/credentials/{credentialId}/rotate`（同样需要 `platform-admin`，写入 `ROTATE_CREDENTIAL` 审计）；吊销：`POST /api/v1/security/credentials/{credentialId}/revoke`（写入 `REVOKE_CREDENTIAL` 审计，随后解析返回 `E_CREDENTIAL_REVOKED`）。闭环请求增加 `credentialRef` 字段后不再需要在内联参数传 API Key。

### 4.3 最小角色与接口鉴权

角色矩阵见 `profiles/authorization/role_action_matrix.json`（`platform-admin` 为 PC-5 新增，其他角色按需扩展闭环/源修订动作）。HTTP 管理接口统一读取 `X-Actor-Id`、`X-Actor-Role`，缺失/未知角色/未授权动作返回 403（`E_AUTH_ROLE_FORBIDDEN` 或 `E_AUTH_ROLE_UNKNOWN`），默认拒绝。

| 接口 | 所需动作 | 允许角色（最小集） |
| --- | --- | --- |
| `GET /api/v1/deployment/overview` | `ViewDeployment` | `platform-admin`、`auditor` |
| `GET /api/v1/security/credentials` | `ViewSecurity` | `platform-admin`、`auditor` |
| `POST /api/v1/security/credentials`、`.../rotate`、`.../revoke` | `ManageCredentials` | `platform-admin` |
| `POST /api/v1/ops/ledger-backups` | `BackupLedger` | `platform-admin` |
| `GET /api/v1/ops/logs` | `ViewDeployment` | `platform-admin`、`auditor` |
| `POST /api/v1/closed-loop/run`、`.../resume` | `RunClosedLoop` / `ResumeClosedLoop` | `operator`、`team-lead`、`platform-admin` |
| `POST /api/v1/closed-loop/source-revisions` | `ApplySourceRevision` | `governance-approver`、`platform-admin` |
| `POST /api/v1/closed-loop/async-events` | `IngestAsyncEvent` | `operator`、`team-lead`、`quality-engineer`、`platform-admin` |

## 5. 健康检查与结构化日志

- 存活：`GET /api/v1/health/live` → `200 {"status":"ok","version":"0.2.0","check":"liveness"}`。
- 就绪：`GET /api/v1/health/ready` → 健康时 200，降级时 503，返回 `status`、`version`、`checks`。
- 详细健康：`GET /api/v1/health` → 聚合状态、版本、环境、数据来源/权威状态、部署上下文、配置摘要与检查项：
  - `database`：`PRAGMA integrity_check`、迁移总数/最新迁移/待应用迁移；
  - `auditChain`：审计哈希链校验结果；
  - `storage`：SQLite 单实例与账本路径；
  - `logs`：日志路径可写性。
  任一项失败整体 `status=degraded`。
- 结构化日志：`<runtime>/logs/control_plane.jsonl` 每行一个 JSON，访问日志事件 `http_request` 含 `timestamp`、`level`、`event`、`service`、`requestId`、`method`、`path`、`statusCode`、`durationMs`、`environment`、`deploymentId`、`actor`、`role`；响应头 `X-Request-Id` 回显或生成。敏感字段名（含 `secret`/`password`/`token`/`apiKey`/`authorization`/`ciphertext`/`cookie` 等）自动打码为 `***`。
- 查询日志：`GET /api/v1/ops/logs?limit=500`（`platform-admin` 或 `auditor`，limit 1–1000）。
- 已知限制：日志不内置轮转/归档，生产部署需由外部日志采集或定时归档管理磁盘占用。

## 6. 部署级备份与恢复演练

### 6.1 备份

```powershell
.venv\Scripts\python.exe scripts\deploy.py backup `
  --deployment-root output\deployments\customer-a-local-01 --label drill
```

- 先写 `BACKUP_DEPLOYMENT` 审计，再用 SQLite backup API 生成一致性快照（不使用文件直接拷贝）。
- 备份目录含 `ledger.sqlite`、`deployment.json`、`active-config.json`、`site_configs/`、`backup-meta.json`；`masterKeyIncluded=false`，不复制 `security/master.key`。
- 应用内同时提供 `POST /api/v1/ops/ledger-backups`（`platform-admin`，需要 `BackupLedger`），仅备份账本到 `runtime/backups/ledger/` 并写 `BACKUP_LEDGER` 审计。

### 6.2 恢复

```powershell
# 同一部署根恢复（沿用部署根现有主密钥）
.venv\Scripts\python.exe scripts\deploy.py restore `
  --backup output\deployments\customer-a-local-01\backups\ledger\<backupId> `
  --deployment-root output\deployments\customer-a-local-01

# 干净部署根恢复（必须显式提供原主密钥文件）
.venv\Scripts\python.exe scripts\deploy.py restore `
  --backup <backupDir> `
  --deployment-root <new-root> `
  --master-key-file <old-root>\security\master.key
```

恢复流程：读取并校验 `backup-meta.json` → 对备份账本执行 `verify_database`（损坏则 `E_DEPLOYMENT_BACKUP_CORRUPT` 拒绝）→ 身份冲突拒绝（`E_DEPLOYMENT_IDENTITY_CONFLICT`）→ 先校验目标主密钥存在（缺失 `E_DEPLOYMENT_MASTER_KEY_REQUIRED`）或 --master-key-file 的指纹匹配（不匹配 `E_DEPLOYMENT_MASTER_KEY_MISMATCH`），校验失败不改动目标账本 → `restore_database` 覆盖目标账本 → 恢复活动配置与站点配置并落盘所需主密钥 → 写回部署清单 → `verify_deployment` 与重新打开服务做健康检查。恢复成功后原账本对象与加密凭据在提供正确主密钥的部署根上可正常读取。

### 6.3 演练建议步骤

1. 安装并写入核查数据（对象/凭据）；
2. 执行 `backup` 并记录 `backupId`；
3. 在测试部署根删除/破坏数据或直接执行干净根恢复（提供原主密钥）；
4. 运行 `verify` 与 `status`，确认 `verification.ok=true`；
5. 通过 `GET /api/v1/health/ready` 或 `status` 确认健康；尝试解析一条凭据/查询恢复的数据对象。

## 7. 已知限制与安全注意事项

- 候选版为单机 SQLite 单实例，同一账本只允许一个平台实例写入；多实例共享同一文件不属于候选版形态。
- 服务安全基线是静态角色矩阵 + 凭据加密文件库，不包含企业 SSO、组织目录、集中式 KMS、密钥轮换自动化或审计外部不可篡改存储。
- Windows 上 `master.key` 的 POSIX 0600 不生效，需由部署目录 ACL 限制访问；Linux 上生成时按 0600 尝试设置。
- 备份额外保管：备份不含主密钥；需将 `security/master.key` 与备份分开离线保管。
- `docker-compose.yml` 中的模拟器 API Key 仅用于本地开发/契约测试环境，不是独立部署的凭据保险库配置；客户部署必须通过凭据保险库和部署主密钥管理连接器凭据。
- 未内置定时备份、日志轮转与告警推送；由运维侧按需调度 `scripts/deploy.py backup` 并采集健康端点/日志。

## 8. 第二场景（PC-6）独立部署示例

物料批次影响分析场景使用独立部署 profile `profiles/deployment/customer-a-lot-impact.example.json`（`deploymentId=customer-a-lot-impact-01`，`scenarioId=material-lot-impact`，站点配置 `data/sites/lot-impact/config.json`），不与首场景共享站点配置或部署根目录：

```powershell
.venv\Scripts\python.exe scripts\deploy.py install `
  --profile profiles\deployment\customer-a-lot-impact.example.json `
  --deployment-root output\deployments\customer-a-lot-impact-01 `
  --package-version 0.2.0
```

- 独立运行模拟器时，通过环境变量 `SIMULATOR_DATASET_PATH` 指向第二套样例 `simulator/sample_dataset_lot_impact_v1.json`（或对应 `SimulatorSettings(dataset_path=...)`），默认样例保持不变。
- 第二场景通过独立角色 `lot-controller` 访问 `/api/v1/lot-impact/*` 接口与既有 `/api/v1/traceability/products/{product_sn_id}`；不得与首场景站点共用同一活动 SQLite 账本，避免场景配置、映射与权限边界互相覆盖。
- 第二场景评估结果与缺口为候选版辅助结论，不替代客户 QMS 正式质量裁定或召回流程。