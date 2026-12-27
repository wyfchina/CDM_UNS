# CDM_UNS 独立第三方全面验证报告

- 验证对象：C:\AI\CDM_UNS
- 验证基线：工作区 main，提交 c62d1b45678532a3cddd0e3decf248ef54d1be17
- 验证日期：2026-12-27
- 验证原则：只依据本轮源码阅读、命令输出和独立对抗脚本，不采信仓库自评“通过”
- 工作区约束：未修改业务代码、配置、测试、data 和 docs/Manufacturing AI/，未执行 Git 状态变更命令。对抗脚本和运行产物写入 output/third_party_audit/

## 1. 总体裁定与适用边界

### 1.1 总体裁定

当前系统可判定为产品候选版，已具备模拟契约和本地容器闭环能力。在设置本地 HTTP 客户端绕过代理，并设置 UTF-8 子进程环境后，全量测试为 139 passed、2 warnings。这证明了现有测试覆盖的模拟场景、控制面、单机账本、前端回归和本地 EMQX/IoTDB/模拟器闭环可以运行。

当前仍不能判定为生产就绪。本轮主动构造的对抗数据发现了业务校验和来源信任缺口，默认 Windows 环境下的标准离线命令也存在编码依赖。当前发布包中的状态标签明确写为“模拟契约已验证”，边界是“仅在通用模拟器契约环境验证，不代表客户真实系统已连通或现场验收完成”。

### 1.2 现在可以使用的任务

1. 使用固定 Schema、关系白名单和治理门禁做离线数据校验。
2. 在本地单机 SQLite 账本中执行工单字段组拼装、候选提升、冲突隔离、版本和血缘记录。
3. 通过本地模拟器、EMQX 和 IoTDB 进行已覆盖的契约测试、现场闭环演练和前端 E2E 回归。
4. 使用只读 SQL 连接器读取显式白名单表列，执行分页、复合游标和只读哈希校验。
5. 作为产品候选版进入客户接入前的技术演示、映射设计和客户环境适配准备。

### 1.3 现在不能直接承担的任务

1. 不能把报文自带的 dataOrigin=production 当作可信生产来源。
2. 不能依赖当前校验保证公差上下限逻辑正确。倒挂公差已被实测提升为正式工单。
3. 不能把当前版本作为已完成真实 ERP、PLM、MES、QMS、WMS 或真实设备联调的产品。
4. 不能用当前测试结果证明生产负载、并发、多实例、高可用、SLA、现场网络安全或客户身份系统兼容性。
5. 不能把当前发布包规则视为已完成排除所有验证演练文件。若被删除的脏数据沙盘文件恢复，打包函数会把它们纳入包。

### 1.4 最优先修复项

1. P1 来源信任锚点。连接器必须配置不可被报文覆盖的 dataOrigin，冲突时隔离。
2. P1 工单公差语义校验。增加 lowerLimit <= upperLimit、目标值位于上下限等业务约束，阻断倒挂公差。
3. P1 身份一致性。请求头与请求体的 actor/role 不一致时应拒绝，不能静默使用请求头覆盖请求体。
4. P2 发布包排除规则。在 EXCLUDED_RELEASE_PATHS 中明确排除脏数据沙盘脚本和专用测试。
5. P2 Windows 与代理环境兼容性。部署 CLI 和 HTTP 连接器应消除对调用者编码、代理和 NO_PROXY 配置的隐式依赖。

## 2. 验证范围与实测矩阵

| 验证项 | 命令或方式 | 结果 | 状态 |
|---|---|---|---|
| 契约 8/8 门禁 | scripts/validate_contracts.py | overall_passed=True，8/8 PASS | 已实测通过 |
| PC5 部署安全测试 | 清除 PYTHONUTF8、PYTHONIOENCODING 后运行 test_pc5_deployment_security.py | 7 passed，2 个依赖库弃用警告 | 已实测通过 |
| v0.6 多源拼装和 UI 契约 | test_multi_source_assembly.py、test_ui_candidate_alignment.py | 28 passed | 已实测通过 |
| 前端 JS 语法 | node --check control_plane/static 下全部 JS | 12 个 JS 文件全部 exit 0 | 已实测通过 |
| 默认环境离线回归 | pytest tests -m "not integration and not e2e" -q | 127 passed、1 failed、11 deselected | 已实测发现 Windows GBK/UTF-8 回归 |
| UTF-8 环境离线回归 | 设置 PYTHONUTF8=1、PYTHONIOENCODING=utf-8 后同一命令 | 128 passed、2 warnings | 已实测通过，但证明存在环境依赖 |
| 前端 E2E | pytest tests/e2e -q | 6 passed | 已实测通过 |
| 集成测试，服务未启动 | pytest tests -m integration -q | 5 项失败 | 因环境限制未完成 |
| 启动服务后、未绕过代理 | 同一集成命令 | 3 项失败 | httpx 本地请求被代理环境返回 502/404 |
| 启动服务并设置 NO_PROXY=* | pytest tests -m integration -q | 5 passed、2 warnings | 已实测通过 |
| 全量回归，UTF-8 + NO_PROXY=* | pytest tests -q | 139 passed、2 warnings | 已实测通过，条件已明确 |
| 候选发布包 | scripts/package_release.py 生成到 output/third_party_audit/releases | 238 文件，2,161,552 字节，状态为模拟契约已验证 | 已实测通过，包边界仍有静态缺口 |
| 独立对抗脚本 | output/third_party_audit/adversarial_audit.py | 8 项通过，5 项发现问题 | 已实测发现缺陷 |
| 脏数据沙盘 D01–D15 | 任务书指定脚本已在当前工作区删除 | 未执行 | 因工作区文件删除且任务书禁止恢复 |

## 3. 缺陷与风险清单

### AUDIT-001

- 级别：P1
- 分类：安全 / 概念完整性
- 文件与行号：control_plane/integration.py:2880-2887
- 复现：使用仿真连接器提交包含 dataOrigin=production 的 WorkOrder 报文，运行对抗脚本 data_origin_self_report
- 实际现象：候选对象保留 dataOrigin=production
- 预期行为：来源环境应由连接器注册配置或受信通道决定，报文自报值冲突时进入隔离区
- 修复建议：增加 enforcedDataOrigin 或等效信任锚点。生产连接器收到仿真标记、仿真连接器收到生产标记时统一拒收或隔离
- 已知待办：是，对照 docs/reviews/v0.7-validation-action-items.md §2.1

### AUDIT-002

- 级别：P1
- 分类：正确性
- 文件与行号：profiles/schemas/objects/WorkOrder.schema.json:38-45，最终校验入口 control_plane/assembly.py:2081-2089
- 复现：构造 lowerLimit=35、upperLimit=30 的 frozenToleranceSpecs
- 实际现象：对象通过提升并写入 cdm_objects，正式状态为 PROMOTED
- 预期行为：倒挂公差应进入隔离区，不能形成正式工单版本
- 修复建议：在 Schema 或显式业务校验中增加上下限关系、目标值范围和单位规则，不能只检查字段类型
- 已知待办：部分属于 §2.4 计划外极端脏数据补强，倒挂公差本身未在现有已知限制中解决

### AUDIT-003

- 级别：P1
- 分类：安全 / 业务可用性
- 文件与行号：control_plane/app.py:109-120、382-394
- 复现：候选提升请求体设置 role=auditor，请求头设置 X-Actor-Role: governance-approver，候选 ID 使用不存在值
- 实际现象：返回 404 候选不存在，说明请求头角色通过授权检查，请求体角色不一致没有被拒绝
- 预期行为：身份来源冲突应返回 400/403，并记录冲突，不应静默选择一方
- 修复建议：明确唯一可信身份来源。同时提供请求体角色和请求头角色时必须一致，否则拒绝。生产环境需要接入可信身份系统，不能把可任意设置的请求头当成认证
- 已知待办：不是 known-limitations.md 已列项目

### AUDIT-004

- 级别：P2
- 分类：正确性 / 业务可用性
- 文件与行号：profiles/schemas/objects/WorkOrder.schema.json:21
- 复现：工单号设置为包含换行符的 WO\nBAD
- 实际现象：候选完成拼装并提升为正式对象
- 预期行为：业务主键和编码应拒绝控制字符、首尾空格和超长值，返回受控 4xx 或隔离
- 修复建议：为业务编码增加控制字符禁止、长度上限、规范化和唯一性校验
- 已知待办：与 §2.4 极端脏数据补强相关，当前未解决

### AUDIT-005

- 级别：P2
- 分类：交付边界
- 文件与行号：control_plane/release_package.py:24-35、60-65
- 复现：在临时根目录创建同名三个文件，调用 _iter_package_files
- 实际现象：scripts/run_dirty_sandbox.py、simulator/dirty_db_sandbox.py、tests/test_dirty_multisource_sandbox.py 均被纳入文件清单
- 预期行为：正式交付包应排除纯演练脚本和专用脏数据测试
- 修复建议：将三个路径加入 EXCLUDED_RELEASE_PATHS，并增加包清单断言
- 已知待办：是，对照 docs/reviews/v0.7-validation-action-items.md §2.2
- 备注：当前工作区这三个文件已删除，因此当前生成的 238 文件包没有实际泄漏它们。该结论是对未来文件恢复时打包规则的可复现实测

### AUDIT-006

- 级别：P2
- 分类：业务可用性 / 交付边界
- 文件与行号：scripts/deploy.py:38-42、tests/test_pc7_candidate_acceptance.py:172-182
- 复现：清除 PYTHONUTF8 和 PYTHONIOENCODING，运行任务书要求的离线回归
- 实际现象：PC7 发布包安装子进程返回码为 0，但父进程以 GBK 解码 UTF-8 输出失败，proc.stdout 变成 None，测试抛出 TypeError，并产生 PytestUnhandledThreadExceptionWarning
- 预期行为：中文 Windows 默认环境下 CLI 输出应可被标准调用方稳定解析
- 修复建议：测试和调用方显式指定 UTF-8，或 CLI 输出机器 JSON 到文件/字节流并由调用者显式解码。deploy.py 自身的 reconfigure 不能改变父进程对管道的解码方式
- 已知待办：已知限制记录提到 Windows ACL 和部署边界，但未明确解决该编码问题

### AUDIT-007

- 级别：P2
- 分类：交付边界 / 业务可用性
- 文件与行号：adapters/iotdb_writer.py:78-83、adapters/simulator_rest.py:63
- 复现：容器健康后，直接执行默认 httpx 请求
- 实际现象：当前执行环境中默认 httpx 返回 IoTDB 502、模拟器 404。设置 NO_PROXY=* 或 trust_env=False 后同样请求返回 200，集成测试由失败变为 5 passed
- 预期行为：本地验证连接器不应隐式依赖调用环境代理配置
- 修复建议：对本地容器连接器明确 trust_env=False，或在部署检查中显式校验并设置 NO_PROXY，同时在连接错误中提示代理影响
- 已知待办：不是现有已知限制中的明确条目

## 4. 对抗性测试专项结果

### 4.1 SQL 只读连接器

已通过以下测试：

- 源库 SHA-256 前后完全一致，证明查询未写入源库。
- 多语句、注释后写操作和 ATTACH DATABASE 被拒绝。
- 未声明列读取被 authorizer 拒绝。
- 同一秒多记录的复合游标返回记录 1、2、3，未漏读。
- 注释中的 PRAGMA 文本被接受，但只是注释，不会执行。

### 4.2 业务脏数据

- 计划数量 -10 被 E_PROMOTION_VALIDATION 阻断，未写入正式对象。
- 倒挂公差被提升为正式对象，发现业务校验缺口。
- 含换行符的工单号被提升为正式对象，发现编码约束缺口。
- 本轮未观察到未捕获 500 堆栈进入正式 API 响应。由于脏数据沙盘专用脚本已被删除，D01–D15 不能作为本轮实测证据。

### 4.3 角色和来源

- 请求头与请求体角色不一致时，系统静默采用请求头角色，未拒绝身份分裂。
- 报文自填 dataOrigin=production 时，候选保留生产来源，发现来源信任锚点缺失。

## 5. 架构与业务落地客观评价

“双工作面”分工在静态契约、对象 Schema、关系白名单和本地回归中基本成立。只读 SQL 连接器的表列白名单、authorizer、复合游标和源库不写入保护也有实测证据。多源拼装的候选、隔离、版本和字段血缘路径已经具备产品候选版的结构。

当前距离真实工厂生产仍有三个关键差距。第一，来源信任和业务语义校验仍不足，倒挂公差和自报生产来源会直接影响正式对象可信度。第二，身份和运行环境的外部依赖没有完全封装，角色请求头和本地代理配置都可能改变结果。第三，客户系统、客户身份、真实设备、生产负载和现场安全边界没有进入本轮证据，因此不能外推为客户现场可用。

最终判断是：可以作为受控模拟环境和客户接入前的产品候选版继续推进，不能直接作为生产制造系统或质量裁定系统投入现场。
