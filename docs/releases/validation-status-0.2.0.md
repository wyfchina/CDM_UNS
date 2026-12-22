# 产品候选版 0.2.0 分级验证状态报告

| 项目 | 内容 |
| --- | --- |
| 产品候选版版本 | `0.2.0` |
| 状态清单 | `profiles/validation/candidate-validation-v1.json`（`schemaVersion=candidate-validation-status/v1`） |
| 界面/接口入口 | `GET /api/v1/validation/status`；前端顶栏“模拟契约已验证”徽标、运维页“候选版分级验证状态”卡片与验证状态弹窗 |
| 日期 | 2026-12-22 |
| 结论 | **模拟契约已验证**；客户测试环境已验证=未执行；现场验收已完成=未执行 |

## 1. 三级验证状态（Q14）

| 级别 | 当前状态 | 范围与说明 | 证据 |
| --- | --- | --- | --- |
| 模拟契约已验证 | **已验证** | 仅表示在本地通用外部系统模拟器与模拟协议契约环境完成契约测试、两个业务场景闭环、部署安全与运维回归、候选版总验收 | [PC-7 门禁记录](../reviews/gate-PC-7.md)、`docs/evidence/PC-7/` |
| 客户测试环境已验证 | 未执行 | 未对任何客户真实 MES/ERP/PLM/QMS/WMS 执行；需客户提供系统版本、测试账号、接口文档、网络与安全约束后按[客户接入验收清单](../operations/customer-integration-acceptance-checklist.md)执行 | 客户接入阶段形成 |
| 现场验收已完成 | 未执行 | 未执行现场 FAT/SAT；本候选版不代表特定客户现场已验收或生产就绪 | 客户现场阶段形成 |

界面与交付文档必须原样保留边界声明：“模拟契约已验证”不代表任何客户真实系统已连通，不代表客户测试环境已验证，也不代表现场验收已完成。

## 2. 验证环境

- 平台：Windows 11；Python 3.10.11；pytest 9.2.0。
- 模拟器：通用外部系统模拟器独立服务/TestClient（`source=simulated` 强制标记）。
- 容器服务：Docker Compose 中 EMQX 5.8（healthy）、Apache IoTDB 1.3.3（healthy）、simulator 独立容器（healthy）。
- 环境属性：`customerEnvironment=false`、`productionEnvironment=false`；当前隔离环境编码由运行实例返回（`test` / `demo` / `vc`）。

## 3. 场景、协议与用例

### 3.1 首场景：拧紧与氦检漏单件制造闭环（`pilot-tightening-helium`）

协议：REST、MQTT。验证环境：本地模拟器 REST 契约 + Docker Compose EMQX 5.8 MQTT 契约。

| 用例编号 | 覆盖内容 | 协议 | 证据 |
| --- | --- | --- | --- |
| `PC4-E2E` | 工单/产品/工艺读取、映射确认、接收、消耗、检验、放行与单件履历 14 步闭环；重复请求幂等 | REST、MQTT | `tests/test_pc4_closed_loop.py` |
| `PC4-FAULT` | 超时需对账与显式续传、业务拒绝、认证失败、异步重复/迟到/冲突隔离 | REST、MQTT | `tests/test_pc4_closed_loop.py` |
| `PC4-TRACE` | 单件制造履历返回源记录/版本/形成动作/责任主体/审计证据；源修订不覆盖既有履历 | REST | `tests/test_pc4_closed_loop.py` |
| `PC4-DOCKER` | 经 Docker Compose 真实模拟器容器实跑闭环与 HTTP 履历追溯 | REST | `tests/test_pc4_simulator_integration.py` |

场景证据：`docs/reviews/gate-PC-4.md`、`docs/evidence/PC-7/non-docker.txt`、`docs/evidence/PC-7/docker.txt`。

### 3.2 第二场景：物料批次影响分析与隔离处置（`material-lot-impact`）

协议：REST。验证环境：本地第二套模拟样例 `simulator/sample_dataset_lot_impact_v1.json` 与模拟器 REST 契约。

| 用例编号 | 覆盖内容 | 协议 | 证据 |
| --- | --- | --- | --- |
| `PC6-ISOLATION` | 第二场景独立配置/站点/部署 profile 与角色权限隔离；首场景不启用第二场景适配器 | REST | `tests/test_pc6_lot_impact.py` |
| `PC6-COMPLETE` | 完整批次反向影响闭包、消耗入账、数量平衡、单件履历复用与幂等重放 | REST | `tests/test_pc6_lot_impact.py` |
| `PC6-INCOMPLETE` | 缺失实装谱系/源版本时显式报告 gaps 与 `impactScopeComplete=false`，并阻止围堵 | REST | `tests/test_pc6_lot_impact.py` |
| `PC6-EVENTS` | 处置/消耗事件驱动重算、事件幂等、同 id 冲突拒绝、隔离后拒绝继续消耗 | REST | `tests/test_pc6_lot_impact.py` |
| `PC6-HTTP` | 批次影响 HTTP 接口鉴权/越权/处置/围堵/关闭/事件与 PC-4 履历路由复用 | REST | `tests/test_pc6_lot_impact.py` |

场景证据：`docs/reviews/gate-PC-6.md`、`docs/evidence/PC-7/non-docker.txt`。

### 3.3 协议契约测试集（13/13）

测试命令：`.venv\Scripts\python.exe scripts\run_contract_tests.py --env-file profiles\contract\environment.example.json --with-mqtt --output docs\evidence\PC-7\contract-report.json`。

| 协议 | 状态 | 用例编号 | 覆盖内容 | 证据 |
| --- | --- | --- | --- | --- |
| REST | 模拟契约已验证 | `CT-REST-01`～`CT-REST-08` | 分页读取、增量游标、写动作幂等重放/冲突、TIMEOUT/BUSINESS_REJECT/AUTH 故障档、reset 后数据集哈希校验 | `docs/evidence/PC-7/contract-report.json` |
| MQTT | 模拟契约已验证 | `CT-MQTT-01`～`CT-MQTT-04` | 正常事件信封与模拟来源标记、重复 eventId、乱序旧 sourceVersion、重复投递/延迟故障档 | `docs/evidence/PC-7/contract-report.json` |
| CONTROL_PLANE | 模拟契约已验证 | `CT-CAP-01` | 连接器插件能力声明只包含真实处理器，健康检查返回真实探测结果 | `docs/evidence/PC-7/contract-report.json` |

契约报告摘要：`total=13, passed=13, failed=0, skipped=0`；`datasetSha256` 与 PC-2～PC-6 一致（`f7895921bd71dbcb71ec42de993e8bd156161b4f0da74403bd352b9899e096ea`）。

## 4. 证据清单

| 证据 | 路径 |
| --- | --- |
| PC-7 门禁记录 | `docs/reviews/gate-PC-7.md` |
| 非 Docker 全量回归 | `docs/evidence/PC-7/non-docker.txt`、`docs/evidence/PC-7/non-docker.xml` |
| Docker 集成回归 | `docs/evidence/PC-7/docker.txt`、`docs/evidence/PC-7/docker.xml`、`docs/evidence/PC-7/docker-services.txt` |
| 契约测试报告 | `docs/evidence/PC-7/contract-report.json`、`docs/evidence/PC-7/contract-report.txt` |
| 验证状态接口快照 | `docs/evidence/PC-7/validation-status.json` |
| 发布包清单 | `docs/evidence/PC-7/release-package-manifest.json` |

## 5. 未验证范围

- 未连接任何客户真实 MES/ERP/PLM/QMS/WMS，未验证客户厂商接口、字段、数据语义、认证、网络与安全策略。
- 未完成客户测试环境契约测试与数据语义确认。
- 未执行现场 FAT/SAT、容量测试、失败补偿演练与生产投运。
- 具体客户环境结论必须在客户接入阶段单独形成，并只适用于明确记录的系统版本与环境。