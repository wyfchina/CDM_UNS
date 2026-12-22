# 通用外部系统模拟器与连接器契约 v1（冻结稿）

| 项目 | 内容 |
| --- | --- |
| 契约版本 | `simulator-contract/v1.0`（冻结） |
| 状态 | `PC-2-01 契约冻结；PC-2-02～08 已实现并通过 PC-2 门禁` |
| 关联决策 | [ADR 0001](../adr/0001-product-candidate-validation-boundary.md) Q2/Q4/Q6/Q7/Q8/Q10；[ADR 0002](../adr/0002-candidate-technical-baseline.md) B3/B6 |
| 关联计划 | [产品候选版开发计划](../product-candidate-development-plan.md) PC-2、PC-3 |
| 适用范围 | 控制面连接器插件、通用外部系统模拟器（ERP/MES/PLM/QMS/WMS）、连接器契约测试集 |

## 1. 目标、边界与非目标

**目标**：冻结控制面连接器插件协议、模拟器对外 REST/MQTT 最小业务操作集、调用状态与错误分类、故障注入与重置语义、仿真来源标记和权威归属矩阵格式，使 PC-3 的连接/映射/同步实现和 PC-4 的首个制造闭环有稳定契约可依。

**非目标（本契约不做）**：

- 不定义任何客户专有 ERP/MES/PLM/QMS 的真实接口、字段映射或鉴权方案；客户环境通过同一契约测试集的可配置入口验证。
- 不实现生产级高可用、消息重放存储或跨客户 SaaS 租户隔离（属客户环境阶段或明确排除）。
- 不改变既有 UNS Topic 命名与 CloudEvents 1.0 基础信封（治理扩展 `schemaversion="0.3.0"`）；模拟器只作为受控发布者复用既有 Topic 契约。
- 不把模拟器数据或模拟契约通过结果表述为“客户系统已连通”或“现场验收完成”（Q14）。

## 2. 总体交互模型

```
控制面（FastAPI / IntegrationService / 连接器插件）
   │  ① REST 同步读写（连接器契约测试 / 真实系统 / 模拟器）
   │  ② MQTT 异步事件（EMQX；模拟器发布，控制面管道消费）
   ▼
外部系统或通用模拟器（独立服务，Docker Compose 中与 EMQX、IoTDB 并列）
   ├─ REST：固定样例读取、分页/增量、业务动作写入、健康检查
   ├─ MQTT：业务事件发布（重复/迟到/乱序等可控故障）
   └─ 管理面：重置样例数据、故障注入配置
```

控制面与外部系统之间只通过上述两类通道交互；权威归属、写入边界和版本语义由第 7 节权威归属矩阵配置约束。

## 3. 通用连接器契约

### 3.1 插件协议与能力声明

连接器插件必须实现下列协议中的**至少一项真实方法**；控制面只声明插件实际实现的能力，未实现的能力不得出现在能力目录中：

| 能力标识 | 绑定条件 | 处理器要求 |
| --- | --- | --- |
| `read` | 插件存在可调用的 `read(operation, payload, *, page=1, page_size=100)` | 执行读取/查询类操作；返回值可为任意 JSON 值 |
| `write` | 插件存在可调用的 `write(operation, payload)` | 执行写入/动作类操作；必须获得外部系统权威确认后才返回成功 |
| `incremental` | 插件存在可调用的 `incremental(operation, cursor, payload)` | 按游标读取增量变更；返回新游标或下批游标 |
| `pagination` | `read` 签名含 `page` 与 `page_size`（或接受 `**kwargs`） | 支持分页参数并返回分页信息 |
| `health` | 插件存在可调用的 `health_check()` | 返回真实探测结果（状态、时间、错误原因） |

**操作名路由约定**（`IntegrationService.register_plugin` 的插件分发器）：

| 操作名前缀/形式 | 路由处理器 | 未实现时行为 |
| --- | --- | --- |
| `write`、`write-*`、`write_*`、`write.*` | `write` | 抛出 `NotImplementedError`，调用记为 `FAILED` |
| 含 `incremental` | `incremental`（从 `payload.cursor` 取游标） | 同上 |
| `read`、`read-*`、`read_*`、`read.*` | `read` | 同上 |
| 其他操作名 | 有 `read` 走 `read`，否则有 `write` 走 `write` | 抛出 `NotImplementedError` |

### 3.2 注册元数据与健康检查

`list_connectors()` 每项至少返回：`connectorId`、`systemKind`、`connectorType`、`mappingVersion`、`environment`、`capabilities`。

`health_check(connectorId)` 返回：

```json
{
  "connectorId": "sim-mes",
  "status": "HEALTHY | DEGRADED | UNHEALTHY",
  "checkedAt": "<RFC3339>",
  "latencyMs": 12.3,
  "details": {},
  "error": "仅非 HEALTHY 且插件给出原因时出现"
}
```

- 插件未实现 `health_check`：返回 `UNHEALTHY`，`error` 说明未实现真实健康检查，不得返回 `registered` 之类的伪健康状态。
- 插件抛出异常：返回 `UNHEALTHY`，携带 `error` 与本次探测耗时。
- 仅通过 `register_connector` 绑定的简单处理器默认能力为 `["invoke"]`，`health_check` 返回 `UNHEALTHY`（未实现真实探测）。
- 控制面 HTTP 入口：`GET /api/v1/integrations/connectors/{connectorId}/health`，`HEALTHY` 返回 200，其他返回 503，未注册返回 404。

### 3.3 调用边界、幂等与状态语义

- 每次集成调用必须携带非空 `idempotencyKey`（HTTP 调用接口中为请求体字段）。
- 幂等身份 = `connectorId` + `operation` + 请求体规范化 SHA-256；同键不同 `connectorId`/`operation`/请求体必须拒绝（`ValueError`，提示“幂等键已用于不同的集成调用”）。
- 同键同请求重放返回首次持久化结果，且 `replayed=true`，不得再次调用外部系统。
- 调用状态至少区分：`PENDING`（已受理待外部确认）、`SUCCEEDED`（仅外部系统权威确认后）、`FAILED`（明确失败或重试耗尽）、`REJECTED`（业务/校验拒绝）、`NEEDS_RECONCILIATION`（外部结果未知需对账）。PC-1/当前 `IntegrationService` 先落 `SUCCEEDED`/`FAILED` 两态；PC-3 扩展其余状态时必须保持本语义。
- 外部未确认、超时、连接中断不得记为 `SUCCEEDED`。

### 3.4 错误分类与重试策略

外部调用错误统一分类如下；模拟器响应体与连接器适配器均使用同一错误码：

| 错误码 | 含义 | HTTP 映射（模拟器） | 默认可重试 | 控制面处理 |
| --- | --- | --- | --- | --- |
| `E_VALIDATION` | 请求字段/格式非法 | 400 / 422 | 否 | 记为拒绝/失败，不重试 |
| `E_AUTH_MISSING` | 缺失凭据 | 401 | 否 | 记为认证失败，提示配置凭据 |
| `E_AUTH_EXPIRED` | 凭据失效/过期 | 401 / 403 | 否 | 记为认证失败，提示刷新凭据 |
| `E_FORBIDDEN` | 凭据有效但无该操作权限 | 403 | 否 | 记为业务越权拒绝 |
| `E_NOT_FOUND` | 目标对象不存在 | 404 | 否 | 记为业务拒绝 |
| `E_BUSINESS_REJECTED` | 业务规则拒绝（如重复消耗、状态不允许） | 409 | 否 | 记为 `REJECTED`，不得重试成功 |
| `E_IDEMPOTENCY_CONFLICT` | 同一幂等键不同请求内容 | 409 | 否 | 拒绝并提示更换幂等键 |
| `E_TRANSIENT` | 暂时性故障（限流、下游不可用） | 503 / 429 | 是（退避有限次） | 重试耗尽后记为 `FAILED` |
| `E_TIMEOUT` | 外部响应超时/结果未知 | 504 或客户端超时 | 仅幂等安全读可重试；写操作进入待对账 | 不得记为成功 |

**业务拒绝（4xx 确定拒绝）不重试**；**写操作超时/连接中断不得直接重试为成功**，必须保留幂等键与对账依据（PC-3 落地）。

## 4. 模拟器 REST 契约（最小操作集）

### 4.1 通用约定

- Base URL：由环境配置注入（示例 `http://simulator:8080`），控制面与连接器配置不得硬编码。
- 路径前缀：`/sim/v1`；`{system}` 取值 `erp | mes | plm | qms | wms`。
- 认证：`Authorization: Bearer <credential>`（或 `X-Simulator-Api-Key: <credential>`）；凭据由配置注入，缺失返回 `401 E_AUTH_MISSING`，失效返回 `401 E_AUTH_EXPIRED`。
- 请求头：`X-Request-Id`（可选，响应回显）、`Idempotency-Key`（写操作必填，也可放请求体 `idempotencyKey`，两者不一致返回 `400 E_VALIDATION`）。故障档由管理面创建并按 `match.system`/`match.operation`/`match.requestId` 命中，响应附 `X-Simulator-Fault-Profile` 与 `X-Simulator-Fault-Type` 响应头（见 6.2）。
- 所有响应（含错误）为 JSON，且**顶层必须含 `"source": "simulated"`**（成功与失败响应均同）。成功响应包络：

```json
{
  "source": "simulated",
  "system": "MES",
  "operation": "adopt-work-order",
  "requestId": "req-0001",
  "status": "SUCCEEDED",
  "replayed": false,
  "data": {},
  "meta": {
    "sourceSystem": "SIM-MES",
    "sourceRecordId": "WO-MES-2026-001",
    "sourceVersion": "1",
    "occurredAt": "2026-12-21T00:00:00Z",
    "receivedAt": "2026-12-21T00:00:01Z"
  },
  "error": null
}
```

错误响应包络：`status="REJECTED"` 或 `"FAILED"`，`data=null`，`error={"code":"E_...","message":"...","retryable":false,"details":{}}`；超时故障由模拟器延迟挂起至客户端超时或直接返回 504 `E_TIMEOUT`（由故障档指定）。

### 4.2 读取操作（同步 REST）

| 操作名（连接器） | 方法与路径 | 关键查询/响应字段 | 说明 |
| --- | --- | --- | --- |
| `read-health` | `GET /sim/v1/health` | `status`、`datasetVersion`、`source`、`timestamp` | 无需业务对象，返回模拟器健康与样例版本 |
| `read-work-orders` | `GET /sim/v1/erp/work-orders?page=1&page_size=20` | `items[]`（`workOrderId`、`workOrderCode`、`productCode`、`targetQuantity`、`orderStatus`、`assignedRoleId`、`adoptedBopRouteRef`、`sourceVersion`）、`page`、`pageSize`、`total`、`nextPage` | 分页；`page_size` 上限 100 |
| `read-work-order` | `GET /sim/v1/mes/work-orders/{workOrderId}` | 单条工单（含冻结公差、采用工艺路线与工序定义） | 不存在返回 404 `E_NOT_FOUND` |
| `read-bop-route` | `GET /sim/v1/plm/bop-routes/{routeId}` | `routeId`、`revision`、`operations[]`、`workPoints[]` | 供 PLM 工艺读取 |
| `read-inspection` | `GET /sim/v1/qms/inspections/{inspectionId}` | `inspectionId`、`productSnId`、`executionId`、`inspectionResult`、`inspectorId` | 检验结果查询 |
| `incremental-work-orders` | `GET /sim/v1/erp/work-orders/changes?cursor={cursor}&page_size=50` | `items[]`、`nextCursor`、`hasMore`、`sourceVersion` | 增量游标；空游标从初始样例开始；游标非法返回 400 `E_VALIDATION` |

### 4.3 写入/业务动作（同步 REST）

| 操作名（连接器） | 方法与路径 | 请求体关键字段 | 成功响应关键字段 |
| --- | --- | --- | --- |
| `write-adopt-work-order` | `POST /sim/v1/mes/work-orders/{workOrderId}/adopt` | `actor`、`idempotencyKey` | `data`: `workOrderId`、`orderStatus="IN_PROGRESS"`、`receivedBy`、`receivedAt`、`sourceVersion` |
| `write-confirm-product` | `POST /sim/v1/mes/product-units/{productSnId}/confirm` | `workOrderId`、`actor`、`idempotencyKey` | `data`: `productSnId`、`workOrderId`、`lifecycleState="IN_PROCESS"` |
| `write-start-operation` | `POST /sim/v1/mes/operations/{executionCode}/start` | `productSnId`、`roleId`、`operationDefId`、`actor`、`idempotencyKey` | `data`: `executionCode`、`executionState="RUNNING"`、`workOrderRef` |
| `write-consume-material` | `POST /sim/v1/mes/material-consumptions` | `productSnId`、`materialLotId`、`quantity`、`unitOfMeasure`、`workPointCode`、`actor`、`idempotencyKey` | `data`: `consumptionId`、`consumedQuantity`、`remainingQuantity` |
| `write-request-inspection` | `POST /sim/v1/qms/inspections` | `inspectionId`、`executionId`、`productSnId`、`inspectionType`、`inspectorId`、`inspectionResult`、`summaryNote`、`idempotencyKey` | `data`: `inspectionId`、`inspectionResult`、`executionRef`、`productSnRef` |
| `write-quality-release` | `POST /sim/v1/qms/quality-releases` | `gateCode`、`productSnId`、`approverId`、`publisherId`、`evidenceRefs[]`、`idempotencyKey` | `data`: `gateReleaseId`、`decision="RELEASED"`、`asBuiltRelationIds[]` |
| `write-dispose-ncr` | `POST /sim/v1/qms/nonconformances/{ncrId}/dispose` | `disposition`、`ncrStatus`、`summaryNote`、`actor`、`idempotencyKey` | `data`: `ncrId`、`ncrStatus`、`disposition` |

**写操作幂等规则**：同 `Idempotency-Key` 且请求体一致 → 返回首次结果（`replayed=true`，不重复变更样例状态）；同键不同请求体 → `409 E_IDEMPOTENCY_CONFLICT`；缺失幂等键 → `400 E_VALIDATION`。

### 4.4 样例数据要求

- 固定样例以版本化 JSON 存放（`datasetVersion`，例如 `sim-dataset-v1`），至少包含：1 条 RELEASED 工单（产品 `sn-thruster-0009` 或契约测试专用 SN）、对应工艺路线/工序定义、1 个制造角色、2 个物料批次（AVAILABLE 与 QUARANTINED 各一）、检验记录与质量放行样例。
- 样例全部携带 `source:"simulated"`、`dataOrigin:"simulation"`、`authorityStatus:"candidate_not_approved"`、`sourceSystem`（`SIM-ERP`/`SIM-MES`/`SIM-PLM`/`SIM-QMS`/`SIM-WMS`）、`sourceRecordId`、`sourceVersion`。
- 重置语义见第 6 节。

## 5. MQTT 异步事件契约

### 5.1 Broker 与发布身份

- Broker 复用 Docker Compose 中 EMQX 5.8（测试默认 `mqtt://localhost:1883`）。
- 模拟器 MQTT clientId 固定格式 `sim-{system}-{instanceId}`；`publisherId` 使用 `simulator_mes` / `simulator_qms` 等，部署到站点时必须在对应 `topicContracts[*].publishers` 白名单登记（不得冒用 `mes_publisher` 等正式系统身份）。
- QoS 1，业务事件 `retained=false`；事件编码 UTF-8 JSON，主题复用既有 UNS 命名空间：

| 事件类型 | Topic（以 test 站点为例） | 方向 | 触发操作 |
| --- | --- | --- | --- |
| `WorkOrderReleased` | `test/uns/factory-a/site-x/business/production/WorkOrderReleased/v1` | 模拟器 → 控制面 | 工单发布/样例初始化或 `write-adopt-work-order` 后的状态事件 |
| `InspectionCompleted` | `test/uns/factory-a/site-x/business/quality/InspectionCompleted/v1` | 模拟器 → 控制面 | `write-request-inspection` 完成后 |
| `QualityGateReleased` | `test/uns/factory-a/site-x/business/quality/QualityGateReleased/v1` | 模拟器 → 控制面 | `write-quality-release` 完成后 |
| `NonconformanceCreated` | `test/uns/factory-a/site-x/business/quality/NonconformanceCreated/v1` | 模拟器 → 控制面 | 业务拒绝/检验 FAIL 场景可选事件 |

### 5.2 事件信封与仿真来源标记

事件信封必须遵循既有 CloudEvents 1.0 契约（`core/envelope.py`，`schemaversion="0.3.0"`）与对应事件 schema，信封顶层治理扩展字段使用小写，并显式包含 `dataorigin="simulation"`、`authoritystatus="candidate_not_approved"`：

```json
{
  "specversion": "1.0",
  "id": "<全局唯一 eventId，例如 sim-evt-...>",
  "source": "simulator_mes",
  "type": "cdm.uns.business.production.WorkOrderReleased",
  "datacontenttype": "application/json",
  "time": "<RFC3339 occurredAt>",
  "subject": "WorkOrder/wo-sim-2026-001",
  "dataorigin": "simulation",
  "authoritystatus": "candidate_not_approved",
  "schemaversion": "0.3.0",
  "idempotencykey": "WorkOrderReleased:wo-sim-2026-001:1",
  "environment": "test",
  "data": {
    "eventType": "WorkOrderReleased",
    "source": "simulated",
    "dataOrigin": "simulation",
    "authorityStatus": "candidate_not_approved",
    "sourceSystem": "SIM-MES",
    "sourceRecordId": "wo-sim-2026-001",
    "sourceVersion": "1",
    "occurredAt": "<RFC3339>",
    "receivedAt": "<RFC3339>",
    "workOrder": {}
  }
}
```

- `source` 必须使用已登记的模拟器发布身份 `simulator_mes`（生产类事件）或 `simulator_qms`（质量类事件），并按第 5.1 节在站点 `topicContracts[*].publishers` 白名单登记；禁止冒用 `mes_publisher` 等正式系统身份，也禁止在客户生产环境启用模拟身份。
- `data.source` 必须等于 `"simulated"`；`dataorigin` 与 `data.dataOrigin`、`authoritystatus` 与 `data.authorityStatus` 不得互相矛盾（T06 门禁会阻断 simulation 标记为 approved/field_verified）。
- `occurredAt` 与 `time` 一致；`sourceVersion` 单调递增，用于源修订不覆盖履历与 T02 旧修订识别。
- 事件载荷对象放在 `data.workOrder`（`WorkOrderReleased`）/`data.inspectionRecord`（`InspectionCompleted`）/`data.qualityGateRelease`（`QualityGateReleased`）/`data.nonconformance`（`NonconformanceCreated`）。
- 消费端去重依据 `id`/`idempotencykey`；重复投递必须被 `consumer_inbox` 忽略且不产生重复事实。

### 5.3 MQTT 故障用例（由故障档控制）

| 用例 | 行为 | 预期控制面结果 |
| --- | --- | --- |
| 重复投递 | 同一 `eventId`/`idempotencyKey` 连续发布 2 次 | 首次处理，第二次 `DUPLICATE_IGNORED`，事实计数不增 |
| 迟到事件 | `occurredAt` 早于已记录版本且 `sourceVersion` 更小 | T02 拒收并进入 `issue_queue`，不改写当前状态 |
| 乱序事件 | 同一对象先发 `sourceVersion=2` 再发 `1` | 旧版被拒收，保留新版 |
| 事件延迟 | 延迟 N 毫秒发布 | 仍在 SLA 内则处理；超出治理阈值进入 stale 判定 |
| 断开重连 | 发布前/后断开 broker 连接，恢复后重发 | QoS 1 重投，按幂等键只生成一次事实 |

## 6. 故障注入、重置与运行管理契约

### 6.1 管理面 REST（仅测试/模拟环境启用）

| 方法路径 | 作用 | 请求/响应要点 |
| --- | --- | --- |
| `POST /sim/v1/admin/reset` | 重置全部样例数据与故障档到初始确定状态 | 请求 `{datasetVersion?}`；响应包络 `data` 含 `{source:"simulated", reset:true, datasetVersion, datasetSha256, resetAt}` |
| `GET /sim/v1/admin/state` | 查看当前样例版本、对象计数、已用幂等键摘要、活动故障档 | 响应包络 `data` 含 `datasetVersion`、`datasetSha256`、`resetCount`、`idempotencyKeyCount`、`faultProfileCount`、`changeLogCount`、`counts`；不含凭据 |
| `POST /sim/v1/admin/fault-profiles` | 创建/替换故障档 | 见 6.2 |
| `GET /sim/v1/admin/fault-profiles` | 列出故障档 | 响应包络 `data.items[]` |
| `DELETE /sim/v1/admin/fault-profiles/{profileId}` | 删除故障档 | 删除后恢复默认正常行为 |

### 6.2 故障档格式

```json
{
  "profileId": "timeout-adopt-1",
  "match": {"system": "MES", "operation": "write-adopt-work-order", "requestId": "*"},
  "fault": {
    "type": "TIMEOUT | TRANSIENT_ERROR | BUSINESS_REJECT | AUTH_MISSING | AUTH_EXPIRED | DUPLICATE_DELIVERY | DELAY | RATE_LIMIT",
    "remainingCount": 1,
    "ttlMs": 60000,
    "delayMs": null,
    "httpStatus": 504,
    "errorCode": "E_TIMEOUT",
    "message": "模拟外部响应超时",
    "mqttTopic": null
  }
}
```

- 匹配顺序按创建时间优先；`remainingCount` 每次命中递减，为 0 自动失效；`ttlMs` 到期自动失效；两者都为空表示持续生效直至删除或 `reset`。
- 被命中的响应必须带 `X-Simulator-Fault-Profile: <profileId>` 和 `X-Simulator-Fault-Type: <type>`，便于测试断言。
- 必需故障类型：`TIMEOUT`（挂起或 504，写操作不得判成功）、`TRANSIENT_ERROR`（503 `E_TRANSIENT`，可重试）、`BUSINESS_REJECT`（409 `E_BUSINESS_REJECTED`，不重试）、`AUTH_MISSING`（401 `E_AUTH_MISSING`）、`AUTH_EXPIRED`（401 `E_AUTH_EXPIRED`）、`DUPLICATE_DELIVERY`（MQTT 同事件重发）、`DELAY`（延迟发布/响应）。

### 6.3 重置与重启一致性

- 模拟器启动时若数据目录为空，自动装载固定样例并计算 `datasetSha256`；重启后调用 `POST /sim/v1/admin/reset` 必须回到与初始装载相同的 `datasetVersion` 与 `datasetSha256`（确定性排序、固定时间基准或可配置冻结时钟）。
- `reset` 同时清空幂等键缓存、活动故障档与 MQTT 发布游标；reset 本身幂等。
- 独立部署要求（PC-2-06）：以独立服务加入 `docker-compose.yml`，默认端口 8080（可配），提供健康检查；不得与控制面进程合并部署。

## 7. 权威归属矩阵契约（Q4）

实现入口示例见 [profiles/authority/authority-matrix.example.json](../../profiles/authority/authority-matrix.example.json)，PC-3 写入边界执行校验以本结构为准。矩阵必须至少表达：

| 维度 | 矩阵字段 | 语义 |
| --- | --- | --- |
| 对象/字段来源 | `objectAuthorities.<Kind>.fieldSources.<field>.system`、`.field`、`.readDirection` | 字段权威系统及来源字段；`readDirection`: `inbound`（外部→控制面）/`outbound`（控制面→外部）/`bidirectional` |
| 对象权威系统 | `objectAuthorities.<Kind>.authoritativeSystem` | 该对象主数据权威系统；无权威时填 `null` 并逐字段声明 |
| 写入允许范围 | `objectAuthorities.<Kind>.writeScope[]`、`fieldSources.<field>.writableByControlPlane`、`.writeActions[]` | 控制面允许写入的字段白名单与触发动作；未列出字段控制面不得改写 |
| 动作权威 | `actionAuthorities.<action>.authoritativeSystem`、`.allowedRoles[]`、`.targetObjects[]`、`.confirmation` | 动作最终确认系统、允许角色、写入目标与确认方式（`sync-response`/`async-event`/`manual`） |
| 版本语义 | `versionSemantics.sourceVersionField`、`.ordering`、`.stalePolicy`、`.lateEventPolicy`、`.conflictPolicy` | 源版本字段、排序规则、旧修订/迟到事件/冲突策略（`reject`/`quarantine`/`accept-as-proposal` 等） |
| 仿真覆盖 | `simulator.overrides` | 在模拟契约测试中以模拟器替代某系统权威时的覆盖项与来源标记 `source:"simulated"`；仅用于模拟环境，不得进入客户生产配置 |

**执行约束**：

- 未在矩阵声明的字段/动作写入必须默认拒绝（与 ADR 0002 B6 最小权限默认拒绝一致）。
- `source:"simulated"` 数据只能以 `dataOrigin:"simulation"`、`authorityStatus:"candidate_not_approved"` 接入；矩阵不得把模拟来源声明为正式 `approved` 权威。
- 动作结果与字段写入必须同时满足角色权限矩阵（`profiles/authorization/role_action_matrix.json`）与权威归属矩阵，两者取交集。

## 8. 契约测试集映射（PC-2-07 已实现）

实现入口：`contract_tests/suite.py` 与 `scripts/run_contract_tests.py`；模拟器环境配置示例 `profiles/contract/environment.example.json`，客户测试环境配置示例 `profiles/contract/environment.customer.example.json`（凭据通过环境变量注入，不写入仓库）。

| 用例编号 | 协议 | 场景 | 预期 |
| --- | --- | --- | --- |
| `CT-REST-01` | REST | 正常读取工单分页（page/page_size） | `SUCCEEDED`，`source="simulated"`，分页字段完整 |
| `CT-REST-02` | REST | 增量读取并推进游标 | 返回 `nextCursor`，重复调用无重复项 |
| `CT-REST-03` | REST | 写动作成功 + 相同幂等键重放 | 首次 `SUCCEEDED`，重放 `replayed=true`，样例状态只变更一次 |
| `CT-REST-04` | REST | 同幂等键不同请求体 | 409 `E_IDEMPOTENCY_CONFLICT` |
| `CT-REST-05` | REST | `TIMEOUT` 故障档 | 调用不得记为 `SUCCEEDED`，幂等键/调用记录可查 |
| `CT-REST-06` | REST | `BUSINESS_REJECT` 故障档 | 确定拒绝，不重试，状态 `REJECTED` |
| `CT-REST-07` | REST | `AUTH_MISSING` / `AUTH_EXPIRED` | 401，认证失败分类正确 |
| `CT-REST-08` | REST | `reset` 后比对 `datasetSha256`，重启后再 reset | 两次哈希一致，故障档与幂等缓存清空 |
| `CT-MQTT-01` | MQTT | 正常事件发布并被管道消费 | 事实生成一次，`data.source="simulated"`，审计完整 |
| `CT-MQTT-02` | MQTT | 重复投递同 `eventId` | 第二次 `DUPLICATE_IGNORED`，无重复事实 |
| `CT-MQTT-03` | MQTT | 迟到/乱序旧 `sourceVersion` | T02 拒收进入 `issue_queue`，当前状态不变 |
| `CT-MQTT-04` | MQTT | `DUPLICATE_DELIVERY`/`DELAY` 故障档 | 按 QoS 1 重投与延迟语义验证 |
| `CT-CAP-01` | 控制面 | 部分插件能力声明与健康检查 | 能力仅列真实实现；缺失 `health_check` 返回 `UNHEALTHY` |

测试报告必须导出协议（REST/MQTT/控制面）、场景、用例编号、通过/失败、环境与数据集哈希；切换客户测试环境仅替换 Base URL、凭据引用与站点配置，不改用例代码。