# 通用外部系统模拟器使用说明（候选版 0.2.0）

| 项目 | 内容 |
| --- | --- |
| 关联契约 | [通用外部系统模拟器与连接器契约 v1](../specs/simulator-contract-v1.md)（`simulator-contract/v1.0`） |
| 关联门禁 | [PC-2 门禁记录](../reviews/gate-PC-2.md)、[PC-4 门禁记录](../reviews/gate-PC-4.md)、[PC-6 门禁记录](../reviews/gate-PC-6.md)、[PC-7 门禁记录](../reviews/gate-PC-7.md) |
| 边界 | 模拟器显式标记 `source=simulated`，模拟数据不得作为生产权威事实；不仿冒任何厂商接口 |

## 1. 启动方式

模拟器是平台以外的独立服务，可与平台通过 Docker Compose 启动（EMQX 5.8、Apache IoTDB 1.3.3、simulator）：

```powershell
docker compose up -d
docker ps --format "{{.Names}}\t{{.Status}}"
```

本地开发也可直接创建 FastAPI 应用（测试/诊断）：

```python
from fastapi.testclient import TestClient
from simulator.app import SimulatorSettings, create_simulator_app

app = create_simulator_app(settings=SimulatorSettings(
    api_keys=["sim-dev-key"], expired_keys=["expired-key"], mqtt_enabled=False,
))
client = TestClient(app, base_url="http://sim.test")
```

默认地址示例 `http://localhost:8080`，路径前缀 `/sim/v1`，认证 `Authorization: Bearer <credential>`（或 `X-Simulator-Api-Key`）。所有成功/失败响应顶层包含 `"source": "simulated"`；成功业务体在 `data` 包络内。

## 2. 样例数据与重置

| 样例 | 文件 | 用途 |
| --- | --- | --- |
| 首场景默认样例 | `simulator/sample_dataset_v1.json` | 单工单/单产品/单批次，服务 PCB 单件制造闭环；默认 `datasetSha256` 保持不变 |
| 第二场景样例 | `simulator/sample_dataset_lot_impact_v1.json` | 3 批次、4 产品、2 工单、4 消耗、3 实装谱系；含完整批次 `lot-sim-bolt-002` 与故意不完整批次 `lot-sim-seal-003` |

选择第二场景样例：设置环境变量 `SIMULATOR_DATASET_PATH=simulator/sample_dataset_lot_impact_v1.json`（或 `SimulatorSettings(dataset_path=...)`）。重置：

```powershell
# 将样例恢复到初始状态并清空幂等缓存/故障档
curl -X POST http://localhost:8080/sim/v1/admin/reset `
  -H "Authorization: Bearer sim-dev-key"
```

重置后应校验 `datasetSha256` 与样例文件一致；契约用例 `CT-REST-08` 覆盖该行为。

## 3. 业务接口与故障注入

- 读取接口：工单/工单增量、工单详情、工艺路线、工序定义、检验、产品单件、物料批次、物料消耗、实装谱系、质量放行、过程参数记录等（详见契约文档第 4 节与 `simulator/app.py`）。
- 写入接口：工单采用、产品确认、工序开始、物料消耗、检验请求、质量放行、不合格品处置、批次处置 `POST /sim/v1/qms/material-lots/{lot_id}/dispositions`（需 `Idempotency-Key` 或请求体 `idempotencyKey`，同键不同请求体返回 409 `E_IDEMPOTENCY_CONFLICT`）。
- 管理面：`GET /sim/v1/health`、`GET /sim/v1/admin/state`、`POST /sim/v1/admin/reset`、`POST/GET/DELETE /sim/v1/admin/fault-profiles`、`POST /sim/v1/admin/mqtt/publish`。
- 故障档类型：`TIMEOUT`、`BUSINESS_REJECT`、`AUTH_MISSING`、`AUTH_EXPIRED`、`DUPLICATE_DELIVERY`、`DELAY` 等；按 `match.system`/`match.operation`/`match.requestId` 命中，响应附 `X-Simulator-Fault-Profile` 与 `X-Simulator-Fault-Type`。
- 凭据失败：缺失 `401 E_AUTH_MISSING`、过期 `401 E_AUTH_EXPIRED`；失效凭据配置见 `SimulatorSettings(expired_keys=[...])` 或环境配置。

## 4. 运行契约测试集

同一套契约测试可对模拟器运行，未来切换客户测试环境只改配置不改测试代码：

```powershell
# 本地模拟器（含 MQTT）
.venv\Scripts\python.exe scripts\run_contract_tests.py `
  --env-file profiles\contract\environment.example.json `
  --with-mqtt --output docs\evidence\PC-7\contract-report.json

# 客户测试环境（凭据从环境变量读取，示例见 environment.customer.example.json）
$env:CDM_UNS_CONTRACT_API_KEY = "<customer-api-key>"
.venv\Scripts\python.exe scripts\run_contract_tests.py `
  --env-file profiles\contract\environment.customer.example.json `
  --output contract-report-customer.json
```

契约报告包含 `reportVersion`、环境配置摘要、`datasetSha256`、`startedAt`/`finishedAt`、`summary` 与逐用例 `caseId`/`protocol`/`scenario`/`status`/`details`；当前 13 项：`CT-REST-01..08`、`CT-CAP-01`、`CT-MQTT-01..04`。运行要求见契约文档与 PC-2 门禁记录；宿主机执行 MQTT 用例需可达 `localhost:1883` 与模拟器管理面。

## 5. 代理与环境变量说明

- 连接本机/回环或容器内地址（`127.0.0.1`、`localhost`、`::1`、Docker/K8s 单标签服务名如 `simulator`、`iotdb`）时，`SimulatorRestConnector` 与 `RestIoTDBClient` 默认设置 `trust_env=False`，不继承宿主机 `HTTP_PROXY` / `HTTPS_PROXY` / `ALL_PROXY`，避免本地请求被转发到不可达代理。
- 连接远端地址时默认保持环境代理继承；客户现场确需为本地连接器显式走代理时，可在连接器配置中设置 `trustEnv=true`（或 Python 构造参数 `trust_env=True`）覆盖默认行为。
- 若连接失败且检测到环境代理变量，错误信息会附加提示：「检测到环境代理变量，请核对 NO_PROXY 设置」。推荐在启动脚本或系统环境中配置 `NO_PROXY=localhost,127.0.0.1,::1,simulator,iotdb`（按实际服务名补充）。

## 6. 使用边界

- 模拟器样例与返回数据不得导入后标记为生产权威事实；数据保持 `dataOrigin=simulation/synthetic_demo`、`authorityStatus=candidate_not_approved`。
- 模拟器通过只表示“模拟契约已验证”，不代表客户真实系统已连通或现场验收完成。
- 修改默认样例或协议会改变 `datasetSha256`/契约基线，必须先评审并同步契约版本与证据。