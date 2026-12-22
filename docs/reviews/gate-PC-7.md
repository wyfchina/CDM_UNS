# PC-7 门禁记录：候选版总验收与交付

| 项目 | 内容 |
| --- | --- |
| 基线 commit | `2ee7fc7`（PC-6 完成：第二场景复用验证通过） |
| 日期 | 2026-12-22 |
| 环境 | Windows 11；Python 3.10.11；pytest 9.2.0；Docker Compose 服务 EMQX 5.8（healthy）+ Apache IoTDB 1.3.3（healthy）+ simulator 独立容器（healthy） |
| 依据 | [产品候选版开发计划](../product-candidate-development-plan.md) PC-7；[ADR 0001](../adr/0001-product-candidate-validation-boundary.md) Q1–Q15；[ADR 0002](../adr/0002-candidate-technical-baseline.md)；[ADR 0003](../adr/0003-scenario-2-decision.md)；[PC-0 缺陷优先级表](../baselines/PC-0-defect-register.md) |
| 结论 | **PC-7 通过，可称 CDM/UNS 产品候选版 0.2.0**：Q1–Q15 逐项评审满足；P1/P2 缺陷与 DEF-011～DEF-015 全部关闭，DEF-016～DEF-018 按 P4 记录豁免；两个场景闭环通过；契约测试 13/13、非 Docker 76 passed + Docker 集成 5 passed（合计 81/81）；干净安装/升级、授权、凭据保护、备份恢复通过；UI 与交付文档显示“模拟契约已验证”并列出环境、场景、协议、用例和证据范围，明确不表示客户系统已连通或现场验收完成；版本化部署包、配置示例、契约/模拟器/备份恢复/测试缺陷/已知限制/客户接入验收清单齐备。**边界：仅模拟契约已验证，不代表任何客户真实系统已连通、客户测试环境已验证或现场验收完成。** |

## 1. Q1–Q15 逐项评审

| Q | 评审结论 | 实现与验收证据 |
| --- | --- | --- |
| Q1 产品候选版定位 | **满足** | 候选版 `0.2.0` 可部署、可配置、经通用模拟器与两个场景验收；发布说明、验证状态接口/UI、已知限制均明确不得宣称客户生产就绪、特定厂商兼容或现场验收完成；见 [发布说明](../releases/product-candidate-0.2.0.md) 第 5 节、`/api/v1/validation/status` 与 `test_pc7_validation_status_endpoint_ui_and_version_guards` |
| Q2 通用外部系统模拟器 | **满足** | 独立通用模拟器覆盖 ERP/MES/PLM/QMS/WMS 正常/故障响应、固定样例、重置、故障档与 `source=simulated` 标记；见 [契约 v1](../specs/simulator-contract-v1.md)、[模拟器使用说明](../operations/simulator-usage.md)、PC-2 门禁 |
| Q3 至少一个完整制造闭环 | **满足** | 首场景 `pilot-tightening-helium` 14 步闭环、故障路径与单件履历通过；`tests/test_pc4_closed_loop.py` 与 Docker `tests/test_pc4_simulator_integration.py`；PC-4 门禁 |
| Q4 权威归属按客户配置 | **满足** | `profiles/authority/authority-matrix.example.json` 表达对象/字段来源、动作权威、读取方向、写作用域与版本语义，映射/写入边界按配置执行；PC-2/PC-3 门禁与回归通过 |
| Q5 高优先级缺陷修复 | **满足** | DEF-001～DEF-015 全部关闭（P1/P2/P3 候选版前置），逐项测试映射见 [测试与缺陷报告](test-and-defect-report.md) 第 2 节与 PC-1/PC-3 门禁 |
| Q6 同步与异步交互 | **满足** | REST 闭环与 MQTT 事件契约 13/13；MQTT `CT-MQTT-01..04` 覆盖信封/模拟来源标记/重复/乱序/延迟；见契约报告 `docs/evidence/PC-7/contract-report.json` |
| Q7 模拟器独立部署 | **满足** | `docker-compose.yml` 独立 simulator 容器（healthy）+ EMQX + IoTDB；支持固定样例初始化、`/sim/v1/admin/reset` 重置与可控故障注入；PC-2 门禁、模拟器使用说明 |
| Q8 可复用契约测试集 | **满足** | 同一 `scripts/run_contract_tests.py` 与 `contract_tests/suite.py`，本地模拟器配置与客户环境示例只改配置不改代码，报告含协议/场景/用例/环境/哈希；PC-2/PC-7 证据 |
| Q9 保留源版本与制造历史 | **满足** | 正式事实保留来源系统/源版本/发生时间/形成动作/审计证据；源修订生成新修订不覆盖既有履历；PC-4 履历/源修订隔离测试与第二场景履历复用测试 |
| Q10 外部未确认不得报成功 | **满足** | 调用超时进入 `NEEDS_RECONCILIATION`、业务拒绝 `REJECTED`、认证失败 `FAILED`，未确认不写正式事实、同幂等键续传复用原调用；PC-1/PC-3/PC-4 测试与 Docker 集成 |
| Q11 每客户独立部署 | **满足** | 独立 `customer-a` / `customer-a-lot-impact` 部署 profile、多工厂/站点配置、单 SQLite 账本、升级保留数据；PC-5/PC-6/PC-7 发布包解压安装测试 |
| Q12 最小安全基线 | **满足** | 角色授权矩阵覆盖操作员/班组长/质量/设备/治理审批/审计/平台管理员及第二场景批次控制员；越权 403、凭据加密库加密存储，缺失/过期/吊销/篡改 fail closed，明文不落库/审计/日志/备份；PC-5 测试与发布回归 |
| Q13 基本部署运维能力 | **满足** | 干净安装、重复安装/升级幂等、降级拒绝、站点切换、健康/就绪检查、JSONL 结构化日志与脱敏、部署级备份同根/干净根恢复；PC-5 测试、[备份恢复手册](../operations/backup-recovery.md) |
| Q14 显示分级验证状态 | **满足** | `GET /api/v1/validation/status` 与前端顶栏徽标/运维页卡片/弹窗显示三级验证状态（仅“模拟契约已验证”为真，客户测试环境/现场验收未执行），列出环境、场景、协议、用例与证据清单，并显示边界声明与已知限制；`test_pc7_validation_status_endpoint_ui_and_version_guards` 覆盖 |
| Q15 第二场景复用 | **满足** | `material-lot-impact` 独立场景/站点/部署配置与场景局部表，反向影响闭包/数量平衡/缺口报告/事件重算复用核心账本、规范关系、业务动作与单件履历读模型；未复制核心实现、未改首场景边界；PC-6 8 项测试与 PC-7 回归通过 |

## 2. 交付物与代码变更

| 交付任务 | 变更文件 | 内容摘要 |
| --- | --- | --- |
| PC-7-02 分级验证状态接口 | `profiles/validation/candidate-validation-v1.json`、`control_plane/validation.py`、`control_plane/app.py` | 版本化验证清单声明三级验证状态、环境、两个场景、REST/MQTT/CONTROL_PLANE 协议、13 项契约用例与场景用例、证据与已知限制；`build_validation_status` 按当前运行环境/场景/清单版本生成状态，未纳入验证的场景或版本不匹配时不得宣称已验证；新增 `GET /api/v1/validation/status` |
| PC-7-02 UI 分级验证状态展示 | `control_plane/static/index.html`、`control_plane/static/app.js` | 顶栏“模拟契约已验证”徽标（点击打开详情弹窗）、治理边界弹窗中增加分级验证状态说明、运维页新增“候选版分级验证状态”卡片及完整弹窗；展示总体状态、环境、当前场景、三级状态表、两场景用例/协议/证据、契约测试摘要、证据存在性、已知限制与原始 JSON |
| PC-7 版本化部署包 | `control_plane/release_package.py`、`scripts/package_release.py` | 生成 `cdm-uns-product-candidate-0.2.0.zip`、`<zip>.manifest.json`（版本/文件清单/逐文件 SHA-256/包 SHA-256/边界声明）、`<zip>.sha256`；排除 `.git`/`.venv`/`output`/缓存/数据库/密钥/`.env`；包内 `RELEASE_MANIFEST.json` 记录版本与哈希清单 |
| PC-7 自动化验收测试 | `tests/test_pc7_candidate_acceptance.py` | 3 项测试：验证状态接口/UI/三级状态/版本保护/未验证场景；发布包生成/哈希/排除敏感文件/解压后干净安装；交付文档与已知限制完整性 |
| PC-7 发布与验证文档 | `docs/releases/product-candidate-0.2.0.md`、`docs/releases/validation-status-0.2.0.md`、`docs/releases/known-limitations.md` | 候选版发布说明（版本化包与配置示例、安装命令、范围与边界）；分级验证状态报告（环境/场景/协议/用例/证据）；已知限制与 DEF-016～DEF-018 豁免记录 |
| PC-7 运维与客户接入文档 | `docs/operations/simulator-usage.md`、`docs/operations/backup-recovery.md`、`docs/operations/customer-integration-acceptance-checklist.md` | 模拟器启动/样例/故障注入/契约运行说明；备份与恢复手册（命令、校验、失败码、演练）；客户接入验收清单（前置、部署安全、契约、数据语义、业务演练、容量/恢复/FAT/SAT、结论模板） |
| PC-7 测试缺陷与门禁文档 | `docs/reviews/test-and-defect-report.md`、`docs/reviews/gate-PC-7.md`、`docs/README.md`、`docs/baselines/PC-0-q-traceability.md`、`docs/baselines/PC-0-defect-register.md` | 测试与缺陷报告（81/81、13/13、缺陷关闭/豁免）；门禁记录与 Q1–Q15 总评审；文档导航、Q 追踪与缺陷状态 PC-7 更新 |

## 3. PC-7 通过条件核对

| 要求 | 实现与证据 | 状态 |
| --- | --- | --- |
| 按 Q1–Q15 逐项评审 | 第 1 节逐项给出满足结论与证据；全部 Q1–Q15 满足 | 已满足 |
| PC-1 高优先级缺陷全部关闭 | DEF-001～DEF-004、TE-001～TE-004（P1）与 DEF-005～DEF-010、DEF-011（P2/P3）全部关闭；DEF-012～DEF-015（P3）在 PC-3 关闭；[测试与缺陷报告](test-and-defect-report.md) 与既有 PC-1/PC-3 门禁 | 已满足 |
| 两个场景闭环通过 | 首场景 `pilot-tightening-helium` PC-4 非 Docker 7 项 + Docker 集成覆盖；第二场景 `material-lot-impact` PC-6 8 项覆盖完整/不完整批次、事件重算、HTTP 与场景隔离；PC-7 全量回归通过 | 已满足 |
| 模拟契约测试与业务回归通过 | 非 Docker 76 passed + Docker 集成 5 passed（81/81）；契约测试 13/13 passed；证据 `docs/evidence/PC-7/` | 已满足 |
| 安装升级、授权、凭据保护、备份恢复通过 | PC-5 7 项测试回归通过；PC-7 发布包解压后在干净部署根 `scripts/deploy.py install` 成功并 `verification.ok=true`；授权越权/凭据生命周期/同根与干净根恢复测试通过 | 已满足 |
| UI 和交付文档按 Q14 显示“模拟契约已验证”，明确环境、场景、协议、用例和证据，不显示客户系统已连通或现场验收完成 | `/api/v1/validation/status` 返回三级验证状态与场景/协议/用例/证据；UI 顶栏徽标、运维卡片、验证弹窗、治理弹窗与 `docs/releases/validation-status-0.2.0.md`、`product-candidate-0.2.0.md`、`known-limitations.md` 均显示边界声明；测试断言 UI/接口/文档包含“模拟契约已验证”“客户测试环境已验证”“现场验收已完成”及“不代表客户真实系统已连通” | 已满足 |
| 交付物齐备：版本化部署包、配置示例、连接器契约说明、模拟器使用说明、测试和缺陷报告、备份恢复手册、已知限制、客户接入验收清单 | 发布包由 `scripts/package_release.py` 生成并带清单/哈希；配置示例在 `profiles/` 与 `data/`；契约说明 `docs/specs/simulator-contract-v1.md`；模拟器使用 `docs/operations/simulator-usage.md`；测试与缺陷 `docs/reviews/test-and-defect-report.md`；备份恢复 `docs/operations/backup-recovery.md`；已知限制 `docs/releases/known-limitations.md`；客户清单 `docs/operations/customer-integration-acceptance-checklist.md` | 已满足 |
| 记录 DEF-016～DEF-018 豁免与已知限制 | `docs/releases/known-limitations.md` 第 1 节记录三项 P4 豁免理由、边界与后续；`docs/reviews/test-and-defect-report.md` 第 2.2 节汇总；验证状态接口 `knownLimitations` 返回 | 已满足 |
| 可称“产品候选版”，不能称特定客户生产可用 | 发布说明、验证状态、UI 与门禁均明确边界；未对任何客户真实系统或现场作出验证结论 | 已满足 |

## 4. 测试结果

| 测试集 | 命令 | 结果 | 证据 |
| --- | --- | --- | --- |
| 非 Docker 全量回归 | `.venv\Scripts\python.exe -m pytest -m "not integration" -q --junitxml docs\evidence\PC-7\non-docker.xml` | **76 passed, 5 deselected** | [non-docker.txt](../evidence/PC-7/non-docker.txt)、[non-docker.xml](../evidence/PC-7/non-docker.xml) |
| Docker 集成 | `.venv\Scripts\python.exe -m pytest -m "integration" -q --junitxml docs\evidence\PC-7\docker.xml` | **5 passed, 76 deselected** | [docker.txt](../evidence/PC-7/docker.txt)、[docker.xml](../evidence/PC-7/docker.xml)、[docker-services.txt](../evidence/PC-7/docker-services.txt) |
| 契约测试集（独立脚本，含 MQTT） | `.venv\Scripts\python.exe scripts\run_contract_tests.py --env-file profiles\contract\environment.example.json --with-mqtt --output docs\evidence\PC-7\contract-report.json` | **13 passed, 0 failed, 0 skipped** | [contract-report.json](../evidence/PC-7/contract-report.json)、[contract-report.txt](../evidence/PC-7/contract-report.txt) |
| 发布包生成 | `.venv\Scripts\python.exe scripts\package_release.py --output-dir output\releases --version 0.2.0` | 生成 zip + manifest + sha256；校验清单 `fileCount` 与包哈希 | [release-package-result.json](../evidence/PC-7/release-package-result.json)、[release-package-manifest.json](../evidence/PC-7/release-package-manifest.json) |
| 验证状态快照 | 由 PC-7 验收测试与证据导出脚本采集 | 状态 `simulated_contract_verified`（模拟契约已验证）；客户测试环境/现场验收 `not_executed` | [validation-status.json](../evidence/PC-7/validation-status.json) |
| 合计 | — | **81/81 自动化测试通过，0 失败；契约 13/13 通过** | — |

- 非 Docker 76 项 = PC-6 的 73 项 + PC-7 新增 3 项（`tests/test_pc7_candidate_acceptance.py`）。
- Docker 集成 5 项沿用既有场景与模拟容器验证无回归。
- 契约报告 `datasetSha256` 与 PC-2～PC-6 一致；证据与发布包不包含凭据明文或主密钥。

## 5. 豁免与已知限制

| 编号 | 优先级 | 处理 | 说明 |
| --- | --- | --- | --- |
| DEF-016 | P4 | 候选版记录豁免，不阻塞 PC-7 | 影响分析为配置区段级粒度，缺字段级/关系级差异、在制工单实例与跨系统影响清单；见 [known-limitations](../releases/known-limitations.md) |
| DEF-017 | P4 | 候选版记录豁免，不阻塞 PC-7 | 兼容性检查未覆盖字段类型、枚举收缩、必填新增、映射版本与订阅者兼容；见 [known-limitations](../releases/known-limitations.md) |
| DEF-018 | P4 | 候选版已知限制（ADR Q12 已裁决） | 审批固定角色 `governance-approver`，未接企业组织/岗位/代理审批；客户环境阶段接入 |
| TE-005 | P3 | 不阻塞门禁 | 测试分类标记改进为可选事项；当前以 `integration` marker 区分 Docker 集成 |

其他边界：第二场景未提供独立专用业务操作页面（提供 HTTP 接口/评估 JSON 且统一验证状态 UI 可见）；未承诺生产性能/SLA/高可用；单 SQLite 单实例；未内置企业 SSO、集中式 KMS、定时备份调度、日志轮转与告警；客户真实系统接入与现场 FAT/SAT 未执行，归客户环境阶段。

## 6. 门禁结论

PC-7 的 Q1–Q15 总评审、缺陷关闭与豁免记录、两场景回归、模拟契约测试、安装升级/授权/凭据保护/备份恢复验证、分级验证状态接口与 UI、版本化部署包及全部交付文档均已完成；非 Docker 76 passed + Docker 集成 5 passed（81/81），契约报告 13/13 passed。满足 [产品候选版开发计划](../product-candidate-development-plan.md) PC-7 通过条件，可称为 **CDM/UNS 产品候选版 0.2.0**；**仅模拟契约已验证**，不得表述为任何特定客户生产可用、客户真实系统已连通、客户测试环境已验证或现场验收完成。