# CDM/UNS 产品候选版 0.2.0 发布说明

| 项目 | 内容 |
| --- | --- |
| 发布标识 | CDM/UNS 产品候选版 `0.2.0`（`control_plane/version.py::APP_VERSION`） |
| 日期 | 2026-12-22 |
| 基线 | PC-6 完成 commit `2ee7fc7`（PC-7 验收与交付变更在其上） |
| 验证级别 | **模拟契约已验证**（仅通用模拟器契约环境；不代表客户真实系统已连通、不代表客户测试环境已验证、不代表现场验收已完成） |
| 关联文档 | [分级验证状态报告](validation-status-0.2.0.md)、[已知限制与豁免](known-limitations.md)、[验收门禁记录](../reviews/gate-PC-7.md)、[独立部署与运维手册](../operations/deployment-operations.md)、[模拟器使用说明](../operations/simulator-usage.md)、[备份恢复手册](../operations/backup-recovery.md)、[客户接入验收清单](../operations/customer-integration-acceptance-checklist.md) |

## 1. 候选版范围

本版本为可部署、可配置、经通用外部系统模拟器与两个业务场景验收的产品候选版：

- 首场景：`pilot-tightening-helium`（拧紧与氦检漏单件制造闭环，REST + MQTT，含故障路径、幂等续传、源修订隔离与单件履历）。
- 第二场景：`material-lot-impact`（物料批次影响分析与隔离处置，独立场景/站点/部署配置，反向影响闭包、数量平衡、缺口报告、事件驱动重算，复用核心账本/规范关系/业务动作与单件履历读模型）。
- 集成契约：通用外部系统模拟器与连接器契约 `simulator-contract/v1.0`（REST / MQTT / 控制面能力契约 13/13 通过）。
- 独立部署与运维安全基线：每客户独立部署配置、多工厂/站点切换、安装升级、角色授权、连接器凭据加密保护、健康检查、结构化日志、备份恢复。
- 分级验证状态展示：控制面 `GET /api/v1/validation/status`、前端顶栏徽标、运维页卡片与验证状态弹窗按 Q14 明确显示“模拟契约已验证 / 客户测试环境已验证 / 现场验收已完成”三级状态及环境、场景、协议、用例与证据范围。

不在本版本范围内：客户真实 MES/ERP/PLM/QMS/WMS 接入、客户专有身份/SSO、集中式 KMS、生产性能/SLA 承诺、现场 FAT/SAT、任何客户现场验收结论。

## 2. 版本化部署包与校验

打包命令（在仓库根目录执行）：

```powershell
.venv\Scripts\python.exe scripts\package_release.py --output-dir output\releases --version 0.2.0
```

生成文件：

| 文件 | 说明 |
| --- | --- |
| `output\releases\cdm-uns-product-candidate-0.2.0.zip` | 版本化部署包：运行代码、配置示例、数据/场景/模拟样例、契约测试集、测试与交付文档（含 `docs/evidence/PC-7/` 的测试/契约原始证据；包自身的清单、校验行与验证快照作为包外证据留存于仓库 `docs/evidence/PC-7/`） |
| `output\releases\cdm-uns-product-candidate-0.2.0.zip.manifest.json` | 包版本、构建时间、文件数量、逐文件 SHA-256、包 SHA-256 与验证边界声明 |
| `output\releases\cdm-uns-product-candidate-0.2.0.zip.sha256` | 标准 `sha256sum` 校验行 |

包内 `RELEASE_MANIFEST.json` 记录 `schemaVersion=cdm-uns-release-package/v1`、版本 `0.2.0`、逐文件哈希与“仅在通用模拟器契约环境验证”的边界声明；`profiles/validation/candidate-validation-v1.json` 提供 UI/接口使用的验证状态清单。打包排除 `.git`、`.venv`、`output/`、缓存、数据库、主密钥与 `.env` 等运行态/敏感文件。

校验示例：

```powershell
Get-FileHash output\releases\cdm-uns-product-candidate-0.2.0.zip -Algorithm SHA256
Get-Content output\releases\cdm-uns-product-candidate-0.2.0.zip.sha256
```

## 3. 安装与配置示例

部署包解压后在解压根目录执行：

```powershell
# 首场景独立部署（双工厂/双站点示例）
python scripts\deploy.py install `
  --profile profiles\deployment\customer-a-deployment.example.json `
  --deployment-root output\deployments\customer-a-local-01 `
  --package-version 0.2.0

# 第二场景独立部署（物料批次影响分析）
python scripts\deploy.py install `
  --profile profiles\deployment\customer-a-lot-impact.example.json `
  --deployment-root output\deployments\customer-a-lot-impact-01 `
  --package-version 0.2.0
```

交付配置示例：

| 配置 | 路径 | 用途 |
| --- | --- | --- |
| 部署配置（首场景） | `profiles/deployment/customer-a-deployment.example.json` | 客户独立部署、双工厂/双站点、单 SQLite 账本 |
| 部署配置（第二场景） | `profiles/deployment/customer-a-lot-impact.example.json` | 物料批次影响分析独立部署 |
| 场景定义 | `data/scenarios/pilot-tightening-helium.json`、`data/scenarios/material-lot-impact.json` | 首场景闭环与第二场景配置 |
| 站点配置 | `data/sites/test/config.json`、`data/sites/lot-impact/config.json` | 两个场景独立站点配置 |
| 权威归属矩阵示例 | `profiles/authority/authority-matrix.example.json` | 按客户/对象/字段/动作配置 SoR 与写入边界 |
| 角色动作矩阵 | `profiles/authorization/role_action_matrix.json` | 最小角色授权与场景动作隔离 |
| 契约测试环境配置 | `profiles/contract/environment.example.json`、`profiles/contract/environment.customer.example.json` | 模拟器运行入口与客户测试环境可替换入口 |
| 验证状态清单 | `profiles/validation/candidate-validation-v1.json` | 分级验证状态、环境、场景、协议、用例与证据范围 |
| 模拟样例 | `simulator/sample_dataset_v1.json`、`simulator/sample_dataset_lot_impact_v1.json` | 首场景与第二场景固定样例 |

## 4. 交付文档与证据

- 连接器契约说明：[通用外部系统模拟器与连接器契约 v1](../specs/simulator-contract-v1.md)。
- 模拟器使用说明：[simulator-usage.md](../operations/simulator-usage.md)。
- 部署与运维：[deployment-operations.md](../operations/deployment-operations.md)。
- 备份恢复手册：[backup-recovery.md](../operations/backup-recovery.md)。
- 测试与缺陷报告：[test-and-defect-report.md](../reviews/test-and-defect-report.md)。
- 已知限制与豁免：[known-limitations.md](known-limitations.md)。
- 客户接入验收清单：[customer-integration-acceptance-checklist.md](../operations/customer-integration-acceptance-checklist.md)。
- 分级验证状态报告：[validation-status-0.2.0.md](validation-status-0.2.0.md)。
- 原始验收证据：`docs/evidence/PC-7/`。

## 5. 验收结论与边界声明

PC-7 总验收通过（非 Docker 76 passed + Docker 集成 5 passed = 81/81；契约报告 13/13 passed），P1/P2 缺陷与 DEF-011～DEF-015 全部关闭，DEF-016～DEF-018 按候选版已知限制记录豁免。本版本可称为“CDM/UNS 产品候选版”，不得称为任何特定客户生产可用、客户系统已连通或现场验收完成；客户接入必须按[客户接入验收清单](../operations/customer-integration-acceptance-checklist.md)在客户测试环境重新执行并单独形成结论。