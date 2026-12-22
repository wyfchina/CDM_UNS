# 备份与恢复手册（候选版 0.2.0）

| 项目 | 内容 |
| --- | --- |
| 适用范围 | 每客户独立部署（单 SQLite 实例账本）的部署级备份、校验与恢复 |
| 关联文档 | [独立部署与运维手册](deployment-operations.md)、[PC-5 门禁记录](../reviews/gate-PC-5.md)、[PC-7 门禁记录](../reviews/gate-PC-7.md) |
| 边界 | 备份不包含主密钥 `security/master.key`；主密钥与备份必须分开离线保管 |

## 1. 备份内容

部署级备份目录包含：`ledger.sqlite`（SQLite backup API 在线备份）、`deployment.json`、`active-config.json`、`site_configs/`、`backup-meta.json`（身份、版本、时间、备份信息）。备份前写 `BACKUP_DEPLOYMENT` 审计，主密钥不进入备份。应用内账本备份 `POST /api/v1/ops/ledger-backups`（动作 `BackupLedger`，需 `platform-admin`）仅备份账本并写 `BACKUP_LEDGER` 审计，不替代完整部署备份。

## 2. 备份步骤

```powershell
# 完整部署备份（账本 + 清单 + 站点配置）
.venv\Scripts\python.exe scripts\deploy.py backup `
  --deployment-root output\deployments\customer-a-local-01 `
  --label manual

# 查看备份目录与备份目（返回的 backupPath）
Get-ChildItem output\deployments\customer-a-local-01\backups\ledger
```

- 备份文件默认位于 `<deployment-root>/backups/ledger/<backupId>/`。
- 建议运营侧按需调度备份、定期校验备份可读，并将备份与主密钥分开离线保管。
- 不要手工复制 `runtime/test_ledger.db` 作为备份（WAL 模式下必须使用 SQLite 在线备份命令/API）。

## 3. 恢复步骤

```powershell
# 同根恢复：目标部署根已存在且主密钥指纹匹配
.venv\Scripts\python.exe scripts\deploy.py restore `
  --backup <backup-dir> `
  --deployment-root output\deployments\customer-a-local-01

# 干净根恢复：必须显式提供与备份匹配的主密钥文件
.venv\Scripts\python.exe scripts\deploy.py restore `
  --backup <backup-dir> `
  --deployment-root output\deployments\restored-root `
  --master-key-file <path-to-master.key>
```

恢复流程：读取并校验 `backup-meta.json` → 对备份账本执行 `verify_database`（损坏则 `E_DEPLOYMENT_BACKUP_CORRUPT` 拒绝）→ 身份冲突拒绝（`E_DEPLOYMENT_IDENTITY_CONFLICT`）→ 先校验目标主密钥存在（缺失 `E_DEPLOYMENT_MASTER_KEY_REQUIRED`）或 `--master-key-file` 指纹匹配（不匹配 `E_DEPLOYMENT_MASTER_KEY_MISMATCH`），校验失败不改动目标账本 → `restore_database` 覆盖目标账本 → 恢复活动配置与站点配置并落盘所需主密钥 → 写回部署清单 → `verify_deployment` 与重新打开服务做健康检查。

## 4. 恢复后验证

```powershell
.venv\Scripts\python.exe scripts\deploy.py verify --deployment-root output\deployments\customer-a-local-01
.venv\Scripts\python.exe scripts\deploy.py status --deployment-root output\deployments\customer-a-local-01
```

确认 `verification.ok=true`、审计链完整、站点配置哈希与主密钥指纹匹配、仅有单 SQLite 实例、健康检查 `/api/v1/health/ready` 返回 200，并抽查恢复后的对象数据与连接器凭据可解析（不打印凭据明文）。

## 5. 演练步骤（建议每季度或重大升级前执行）

1. 安装并写入核查数据（对象/凭据）；
2. 执行 `backup` 并记录 `backupId`；
3. 在测试部署根删除/破坏数据或直接执行干净根恢复（提供原主密钥）；
4. 运行 `verify` 与 `status`，确认 `verification.ok=true`；
5. 通过 `GET /api/v1/health/ready` 或 `status` 确认健康；尝试解析一条凭据/查询恢复的数据对象。

## 6. 失败处理与注意事项

| 错误码 | 处理 |
| --- | --- |
| `E_DEPLOYMENT_BACKUP_CORRUPT` | 备份账本完整性校验失败，停止恢复并改用另一份已验证备份 |
| `E_DEPLOYMENT_IDENTITY_CONFLICT` | 备份属于其他 `deploymentId`/`customerId`，禁止混用；改用匹配部署根或新部署根 |
| `E_DEPLOYMENT_MASTER_KEY_REQUIRED` | 干净根恢复未提供主密钥；提供原部署 `security/master.key` 的副本后重试 |
| `E_DEPLOYMENT_MASTER_KEY_MISMATCH` | 主密钥与备份指纹不匹配；核对主密钥来源，不得强行覆盖 |

主密钥丢失无法恢复加密凭据（需重新录入客户端凭据并验证外部调用）；备份目录权限应按客户安全策略限制访问；Windows 上需通过目录 ACL 限制 `security/master.key` 读取。