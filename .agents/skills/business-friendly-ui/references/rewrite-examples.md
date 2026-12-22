# `business-friendly-ui` 改写对照案例库

> 归档 `CDM_UNS` 治理面、关系图谱、规则门禁与侧边抽屉的真实前后改写对照，作为后续所有前端与目录文案修改的直接基准。

---

## 一、常见程序员表达 → 业务人话对照表

| 场景 | 原程序化表达（禁止直接露在默认业务层） | 业务默认表达（前台直接展示） | 收入「查看技术契约」折叠区的内容 |
| :--- | :--- | :--- | :--- |
| **公差判定与建单** | 实测值对照 `ProcessStandard`（`lowerLimit / upperLimit`）判 `FAIL`，且开启 `autoNcrOnToleranceFail`；Stage 4 自动生成 `Nonconformance (CREATED)` | 只要实测值超出工单锁定的合格范围，系统就判为不合格，并自动开出一条不合格品单 | 判定函数：`profiles/tolerance.py::evaluate_parameter()`；开关：`autoNcrOnToleranceFail`；状态：`CREATED` |
| **质量门放行阻断** | 同 `ProductSN` 名下存在 `ncrStatus != CLOSED`，返回 `E_QUALITY_OPEN_NCR_BLOCKED` 硬阻断 `QualityGateRelease` | 这台产品还有没处理完的不合格品单时，质量门不允许放行 | 阻断位置：`ledger/store.py::release_quality_gate_and_as_built`；错误码：`E_QUALITY_OPEN_NCR_BLOCKED` |
| **授权签核检验** | `QualityGateReleased` 必须由 `qms_publisher` 签发，越权返回 `E_UNAUTHORIZED_PUBLISHER`（T05） | 只有经过授权的质量放行角色才能签字放行，其他系统或人员无权代签 | 白名单：`topicContracts.publishers`（仅 `qms_publisher`）；错误码：`E_UNAUTHORIZED_PUBLISHER`；规则：`T05` |
| **测点接入拦截** | `pointId` 未命中注册表在 Stage 3 被 T09 拒收；时差超 `maxClockSkewMs` 标 `CLOCK_SKEW_EXCEEDED` | 没在标准库登记的测点信号会被直接挡在门外；采集时间延迟过大时会打上时钟偏斜提醒，但保留原始记录 | 规则：`T09` / `T10`；校验：`core/uns_rules.py`；参数：`maxClockSkewMs`（默认 `5000 ms`） |
| **现场操作入口** | `POST /api/v1/workbench/ncr/{ncr_id}/dispose`、`POST /api/v1/workbench/import-excel` | 前往「试点防错工作台 → 异常处置」；前往「试点防错工作台 → 导入样例工单」 | 接口路由：`POST /api/v1/workbench/ncr/{ncr_id}/dispose`、`POST /api/v1/workbench/import-excel` |
| **主备设备切换** | 按 `DEC-04` 切换 `assetRoleMappings.active=true` 并保持 `role-tightening-03` 不变 | 在现场「连接」或「工作台」把当前工位从故障设备切到备用设备，看板和工单路径不用改名 | 决策项：`DEC-04`；接口：`POST /api/v1/config/draft/role-mappings/active` |
| **内部编号与波次** | `RG-NCR-BLOCK-GATE`、`ACT-AUTO-CREATE-NCR`、`Wave 3B 候选扩展` | 图上与标题用中文短名（`未闭环禁放行`、`超差自动建单`）；规划项标为 `后续规划` | 规则编号：`RG-NCR-BLOCK-GATE`；动作编号：`ACT-AUTO-CREATE-NCR`；规划波次：`Wave 3B` |
| **图谱关系基数** | `按标准判公差 · N:1`、`消耗装入批次 · M:N` | 图谱连线与气泡只保留中文动词（`按标准判公差`、`消耗装入批次`）；一对多/多对多在侧边详情说明 | 规范关系族：`PARAMETER_CHECKED_BY_STANDARD`；基数枚举：`many_to_one` (`N:1`) |
| **平台专业术语** | `JSON Schema`、`只读 MCP 服务`、`FDL（Append-Only）` | 主标题：`标准数据模板`、`外部只读查询服务`、`只增不改反馈档案` | 英文与协议标准：`JSON Schema Draft 2020-12`、`MCP JSON-RPC 2.0`、`FDL` |

---

## 二、规则与门禁「三段式人话卡片」范例

### 范例 1：测试超差自动开不合格品单
- **标题**：超差自动建不合格品单（`已生效`）
- **什么时候触发**：拧紧枪实测扭矩偏低/偏高，或氦检漏率超出工单设定的合格范围时。
- **系统会做什么**：立即把这条实测记为“不合格”，并自动开出一张待处理的不合格品单；在它没处理完之前，这台产品无法通过质量门放行。
- **现场怎么处理**：质量人员前往「试点防错工作台 → 异常处置」核对原因，填写复检或让步处置结论并关闭异常单，放行开关随即解锁。
- **▸ 查看技术契约（默认折叠）**：规则编号 `RG-TOLERANCE-NCR`；判定函数 `profiles/tolerance.py::evaluate_parameter()`；落库管道 `pipeline/runner.py::AUTO_TRIGGER_NCR`；策略开关 `autoNcrOnToleranceFail`。

### 范例 2：有未处理异常单时禁止放行
- **标题**：未闭环异常单禁放行（`已生效`）
- **什么时候触发**：质量人员点击质量门放行，但该产品序列号名下还有任意一张未关闭的不合格品单。
- **系统会做什么**：直接拦住放行操作，不生成出厂实装质量包，防止带着未处置隐患的产品流入下道或出厂。
- **现场怎么处理**：先完成名下所有异常单的评审与关闭，再回到「试点防错工作台 → 质量门放行」重新签核。
- **▸ 查看技术契约（默认折叠）**：规则编号 `RG-NCR-BLOCK-GATE`；守卫函数 `ledger/store.py::release_quality_gate_and_as_built`；错误码 `E_QUALITY_OPEN_NCR_BLOCKED`。

### 范例 3：设备异常与校准超期准入（后续规划）
- **标题**：设备健康与校准准入（`后续规划`）
- **什么时候触发**：设备上报严重异常（如氦质谱检漏仪抽真空超时）或计量校准已过期时。
- **系统会做什么**：设备毫秒级急停仍由设备控制器自己负责；管理平台在开工准入环节拦截接收新工序，并提示工位切换到已校准的备用设备。
- **现场怎么处理**：设备员或操作员更换/切换到备用设备（工位通道号保持不变），校准合格后再恢复派工。
- **▸ 查看技术契约（默认折叠）**：规则编号 `RG-ASSET-HEALTH-INTERLOCK`；规划波次 `Wave 3B`；设备告警码 `VACUUM_NOT_READY`；架构约束 `DEC-04`。

---

## 三、对象侧边四页签抽屉的内容分层准则

| 抽屉页签 | 默认业务视图展示内容 | 收进「▸ 查看技术契约」折叠区的内容 |
| :--- | :--- | :--- |
| **业务字段** | 中文栏目名、业务说明、是否必填、人类可读类型（文本 / 数字 / 日期 / 引用其他单据） | 英文规范字段名（如 `workOrderCode`）、JSON 类型与枚举原值、Schema 文件路径 |
| **数据样例** | 中文键值对业务单据卡（如 `工单号：WO-202612-001`、`当前状态：已下达`） | 原始 JSON 样例报文与通用元数据原文 |
| **关联与路由** | 相关上下游中文单据名与直观业务关系说明（可点击跳转对方单据） | 规范关系族英文标识（`WORK_ORDER_ADOPTS_BOP`）、基数（`N:1`）、UNS Topic 完整路径 |
| **规则与受控动作** | **动作名称**、**谁能操作**、**在哪里点**（中文界面路径）、**卡关条件（人话）**、**三段式规则卡片** | 动作编号（`ACT-*`）、规则编号（`RG-*`）、REST API 路由、错误码与源码文件名 |
