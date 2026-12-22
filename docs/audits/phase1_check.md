# Phase 1 阶段门核查与实测验证报告

> **验证状态**：`离线结构与反例校验通过` + `本地测试环境闭环验证通过（模拟数据源）`  
> **关联基线**：[Phase 1 核心闭环开发规格书](../specs/v0.1_phase1_core_spec.md)、[UNS Topic 规范](../uns-topic-spec.md)、[分期建设路线](../phase-roadmap.md)、[Phase 0 工作基线纪要](phase0_check.md)  
> **状态红线**：本报告所有容器实测均基于本地 Docker + 模拟/受控样例数据源（`dataOrigin="synthetic_demo"`），**不代表**真实生产设备连通、FAT/SAT 完成或业务 Owner 已签字确权。

---

## 1. 已实施交付清单

| 分层 | 模块路径 | 交付内容 |
| :--- | :--- | :--- |
| **第 1 层 Core** | `core/`（9 个模块） | 唯一可执行规则源：`errors.py`、`report.py`、`identity.py`（`kind+id+revision`、`externalVersion` 分离、修订序比较）、`governance.py`（T06 来源/权威门禁、RFC 3339 三时间戳与 T10 时钟偏差）、`uns_rules.py`（UNS v0.3 + Sparkplug 原生保护 T04/T05/T07/T08/T09）、`envelope.py`、`relations.py`（规范关系五铁律）、`schema_loader.py`、`config_loader.py`（配置校验 + 内存依赖 DAG 删除检查） |
| **第 2 层 Profiles** | `profiles/` | `canonical_relations.json`、`tolerance.py`（确定性公差判定函数）、32 个 Draft 2020-12 JSON Schema（2 个通用规范 + 4 域 16 个核心对象 + 6 类事件 + 8 类运行帧） |
| **第 3 层 Site & Golden** | `data/` | 两套完全隔离现场配置 `data/sites/demo/config.json` 与 `data/sites/test/config.json`；16 对象正例、8 运行帧+关系正例、19 条正反例拦截样例，以及受控 Excel/CSV 样本 |
| **统一账本与管道** | `ledger/`, `pipeline/` | 统一 SQLite DDL `ledger/schema.sql`（含 `event_outbox` 三重 T06 `CHECK` 硬约束）、`audit.py`（`BEFORESTATE`/`AFTERSTATE` + 链式 SHA-256 防篡改）、`store.py`（事务 Outbox/Inbox/Checkpoint/质量包）、4 段固定管道（`MergeRead` → 去重/缓冲 → Core 校验 → 同事务落库） |
| **第 4 层 Adapters & Docker** | `adapters/`, `docker/` | 受控 Excel/CSV 导入（`sourceLocation` + SHA-256）、EMQX MQTT 5.0 Outbox Relay & 持久消费 Worker、Apache IoTDB REST v2（`/rest/v2/insertTablet` & `/query`）客户端、工位模拟器与 `docker-compose.yml`（`emqx/emqx:5.8` + `apache/iotdb:1.3.3-standalone`） |

---

## 2. 验证一：离线结构、双配置与单元测试结果

| 验证命令 | 检查范围与结果 | 机器产物 |
| :--- | :--- | :--- |
| `.venv\Scripts\python.exe scripts\validate_contracts.py` | **7/7 检查全部 PASS**：<br>1. `core/` 零反向依赖与零现场硬编码（violations = 0）<br>2. 加载并元校验 32 个 JSON Schema<br>3. `demo` 与 `test` 两套隔离配置及内存 DAG 删除保护全部通过<br>4. 4 域 16 个核心对象正例全过<br>5. 8 类运行帧与规范关系批次全过<br>6. 19 条反例（T04/T05/T06/T07/T08/T09/身份/规范关系）全部命中预期错误码<br>7. 受控 CSV（4 行）与 Excel（1 工单 2 条公差）导入通过 | [contract_validation_report.json](../../output/contract_validation_report.json) |
| `.venv\Scripts\python.exe -m pytest tests -m "not integration" -v` | **8/8 测试全部 PASSED**：<br>覆盖身份修订比较、T04/T05/T06/T07/T08/T09/T10 规则、规范关系 5 铁律、配置 DAG 删除保护、SQLite `CHECK` 约束绕过拦截（T06）、T02 迟到旧版本拒绝、链式审计篡改检出、受控 Excel → MergeRead → 超差联动 NCR → IoTDB 幂等 → 单件质量包与换机刷新全流程 | 终端退出码 0 |

---

## 3. 验证二：本地 Docker（EMQX 5.8 + Apache IoTDB 1.3.3）T01–T10 实跑结果

运行环境：`cdm-uns-emqx`（`emqx/emqx:5.8`，`healthy`）+ `cdm-uns-iotdb`（`apache/iotdb:1.3.3-standalone`，通过 `docker/iotdb/iotdb-system.properties` 开启 REST v2 18080 端口，`healthy`）。

- `pytest tests -m integration -v`：**1/1 PASSED**（10.42s）。
- `.venv\Scripts\python.exe scripts\run_local_e2e.py`：**10/10 全部 PASS**，实测产物落盘于 [phase1_e2e_report.json](../../output/phase1_e2e_report.json)：

| 编号 | 实测场景 | 本地容器实测观察结论 | 结果 |
| :--- | :--- | :--- | :---: |
| **T01** | 重复投递相同 `eventId` | `consumer_inbox` 捕获重复并拦截，IoTDB 实测测点计数保持不变（`iotdbPointsBefore=5`, `iotdbPointsAfter=5`） | `PASS` |
| **T02** | 同一对象旧 `revision` 报文迟到 | `rev-002` 已存在时收到 `rev-001` 拒绝覆写（`E_REV_STALE_REVISION`）并落入 `issue_queue` | `PASS` |
| **T03** | 消费者断线重启并恢复 | 消费者断开期间 Outbox Relay 发往 EMQX；以同 `client_id` + `clean_start=False` 重连后按持久会话补齐且 `consumer_checkpoint` 推进 | `PASS` |
| **T04** | 非法 Topic（空段/空格/通配符/`$`） | 共享 `uns_rules` 在发布前直接拒绝（`E_TOPIC_WILDCARD_FORBIDDEN` 等） | `PASS` |
| **T05** | 不匹配的 `schemaVersion` 发往 `v1` | `E_SCHEMA_VERSION_MISMATCH` 阻断发布 | `PASS` |
| **T06** | `synthetic_demo`/`simulation` 冒充 `approved` 或发基线事件 | `core.governance` 门禁与 SQLite `event_outbox` `CHECK` 约束双层强制拦截 | `PASS` |
| **T07** | 未授权发布者越权发布 | `iotdb_writer` 向 `WorkOrderReleased/v1` 发布被 EMQX 5.8 `acl.conf` 实测拒收，MQTTv5 PUBACK 返回 `Not authorized` | `PASS` |
| **T08** | Sparkplug `spBv1.0/...` 路径误加 `{env}/` 或 `/v1` | 校验精确拦截（`E_TOPIC_SPARKPLUG_ENV_PREFIX` / `E_TOPIC_SPARKPLUG_VERSION_SUFFIX`） | `PASS` |
| **T09** | `metric` 帧携带未登记 `pointId` | 管道 Stage 3 拦截并记入 `issue_queue`（`E_POINT_UNREGISTERED`） | `PASS` |
| **T10** | 发生时间与接收时间偏差超阈值 | 保留两端原始时间戳并标为 `CLOCK_SKEW_EXCEEDED`（实测 `clockSkewMs=10000`） | `PASS` |

---

## 4. 明确未覆盖边界（留待 Phase 2–3）

1. **业务确权待签署**：`DEC-01` 至 `DEC-04` 及 4 域 16 对象属性级 SoR 仍为技术团队工作基线，待工艺/生产/质量/设备 Owner 正式签署。
2. **真实工业连接未接入**：未连接真实车间 PLC、OPC UA 服务器、生产 MES/PLM/QMS 或生产 PostgreSQL/SQL Server 实例。
3. **生产级安全未启用**：本地 EMQX 仅启用文件级 `acl.conf` 权限验证，尚未启用 TLS 加密、客户端双向证书认证与集中密钥托管。
4. **控制面与工作台未建**：Web 轻量配置运维控制面、2D 资产端口连线与试点防错前端工作台按路线图归属 Phase 2，本阶段按非目标保持无 UI 内核。
