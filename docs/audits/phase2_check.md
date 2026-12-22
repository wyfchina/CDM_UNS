# Phase 2 阶段门核查与实测验证报告

> **验证状态**：`Phase 2 工程基线已全量离线 + 本地容器集成回归通过（pytest 20/20 PASSED）；业务四方签字确权待收回，扩展专题待排期`  
> **关联基线**：[v0.2 Phase 2 开发规格书](../specs/v0.2_phase2_control_plane_spec.md)、[Pilot 工位业务确权评审表](../reviews/pilot_business_review_sheet.md)、[HighByte Conditions 逆向分析](../../output/highbyte-conditions-analysis.md)、[Phase 1 核查报告](phase1_check.md)  
> **状态红线**：业务 Owner 尚未正式签字回传 `pilot_owner_review_template.xlsx`，所有试点配置与工作台记录保持 `dataOrigin="synthetic_demo"` 与 `authorityStatus="candidate_not_approved"`，**不代表**业务口径已批准或真实车间产线已连通。

---

## 1. 已实施交付清单

| 波次 / 模块 | 文件路径 | 核心内容 |
| :--- | :--- | :--- |
| **Wave 2A 业务评审包** | [pilot_business_review_sheet.md](../reviews/pilot_business_review_sheet.md)<br>[pilot_owner_review_template.xlsx](../../data/templates/pilot_owner_review_template.xlsx)<br>[generate_phase2_templates.py](../../scripts/generate_phase2_templates.py) | 基于 `phase0_check.md`（`DEC-01`–`DEC-04`）整理业务四方会签单与 4 工作表 Excel 填报模板，覆盖业务决策、主数据权威白名单、Pilot 拧紧/检漏真表字段映射与质量包必含证据清单 |
| **边缘增强与账本扩展** | [lookup_maps.py](../../pipeline/lookup_maps.py)<br>[store_and_forward.py](../../adapters/store_and_forward.py)<br>[store.py](../../ledger/store.py) | 只读静态码表映射（严禁用于公差判定）、采集连接级本地 SQLite 断网缓冲队列；账本新增运维只读聚合查询、`dispose_nonconformance()` 修订升级处置、`release_quality_gate_and_as_built()` QMS 白名单与未闭环 NCR 阻断门禁 |
| **轻量控制面后端** | [service.py](../../control_plane/service.py)<br>[app.py](../../control_plane/app.py)<br>[run_control_plane.py](../../scripts/run_control_plane.py) | FastAPI + 单条 `WS /ws/live` 实时通道：严格只读 CDM 模型与 UNS 契约拓扑视图、运行态配置隔离（落盘于 `output/runtime/`，不覆写 `data/`）、DAG 删除引用 HTTP 409 拦截、试点防错闭环接口 |
| **无构建轻量前端** | [index.html](../../control_plane/static/index.html)<br>[styles.css](../../control_plane/static/styles.css)<br>[app.js](../../control_plane/static/app.js) | 参照 HighByte Intelligence Hub 的信息架构做现代化收敛：深/亮双主题、中文分组导航；新增 [connections.js](../../control_plane/static/connections.js)（连接列表、2 步新建向导、详情页「概览 / 输入端口（列表+连线图）/ 统计 / 引用关系」）、[i18n.js](../../control_plane/static/i18n.js)（中文术语单一映射）、全局「待发布」条与独立的「配置变更与回滚」页；调研依据见 [highbyte-connections-analysis.md](../../output/highbyte-connections-analysis.md) |
| **连接模型（一条连接 = 一个物理资产）** | [connections.py](../../control_plane/connections.py)<br>[config_loader.py](../../core/config_loader.py) | 现场配置新增可选键 `assetConnections`（CDM 的 PhysicalAsset 不改）；受控协议仅 OPC UA TCP / MQTT / Modbus TCP / REST 客户端；核心校验补充连接唯一性、端口范围、明文密码拦截、端口标识与协议地址唯一、绑定协议须与连接协议一致（SIMULATOR 除外）；依赖图新增 资产→连接→点位绑定，删除被引用连接返回 409；连接状态由入账样本推导为 接收中 / 断流 / 无数据 |
| **Wave 2C 受控边缘预处理与端口校验收口** | [config_loader.py](../../core/config_loader.py)<br>[conditions.py](../../pipeline/conditions.py)<br>[errors.py](../../core/errors.py)<br>[test_phase2_wave2c.py](../../tests/test_phase2_wave2c.py) | 下沉 `PointBinding` 四项硬校验（`allowedRoles` 匹配、`assetRoleMappings` 挂接、`allowedAssetClasses` / `ports` 兼容、物理端口地址冲突阻断）；实现 `EdgeConditionEngine`（仅允许 `deadband` / 标量 `aggregate` / `Time` 看门狗，显式阻断 `condition.custom`），并覆盖草稿 Diff、自动备份回滚与 `Test Read` |
| **核心契约修复与 `vc` 隔离回放适配（三层隔离）** | **核心复用层**：[governance.py](../../core/governance.py)、[errors.py](../../core/errors.py)、[schema.sql](../../ledger/schema.sql)、[metric.schema.json](../../profiles/schemas/runtime/metric.schema.json)、[state.schema.json](../../profiles/schemas/runtime/state.schema.json)、[parameter.schema.json](../../profiles/schemas/runtime/parameter.schema.json)<br>**可变配置/适配器层**：[config.json](../../data/sites/vc/config.json)、[vc_replay.py](../../adapters/vc_replay.py)、[service.py](../../control_plane/service.py)、[app.py](../../control_plane/app.py)<br>**独立验证层**：[validate_contracts.py](../../scripts/validate_contracts.py)、[verify_vc_replay.py](../../scripts/verify_vc_replay.py)、[test_vc_replay_and_bugs.py](../../tests/test_vc_replay_and_bugs.py) | 修复 `BUG-CDM-001`（`parameter` 帧补齐来源/确权必填）、`BUG-CDM-002`（运行帧 `additionalProperties=false` 拦截 `sampledAt`/`observedAt`）与 `BUG-CDM-003`（`core/governance.py` 与 SQLite 表级 `CHECK` 同步阻断非生产来源标记 `field_verified`）；新增 `vc` 隔离站点配置、回放适配器（只读 `runtimeFrames` 入 4 段管道，忽略简化 `cloudEvents`）及控制面 `/api/v1/workbench/replay-vc-bundle` 接口，并通过 `core/` 静态 AST 隔离检查 |

---

## 2. 实测验证结果

| 验证类型 | 执行命令 | 实测结果与观察结论 |
| :--- | :--- | :--- |
| **前端脚本语法** | `node --check control_plane\static\{i18n,connections,governance,app}.js` | 全部退出码 `0`，无语法错误 |
| **Phase 1 契约零退化与三层隔离审计** | `.venv\Scripts\python.exe scripts\validate_contracts.py` | 退出码 `0`，7/7 检查全 PASS（[contract_validation_report.json](../../output/contract_validation_report.json)），覆盖 `core/` 零反向依赖/零仿真硬编码检查及 `demo` / `test` / `vc` 三套隔离站点配置 |
| **独立 `vc` 仿真回放核验 CLI** | `.venv\Scripts\python.exe scripts\verify_vc_replay.py` | 退出码 `0`，5/5 检查全 PASS（[vc_replay_verification_report.json](../../output/vc_replay_verification_report.json)），验证 `BUG-CDM-001..003` 拦截、`NORMAL`（`PASS` + 连接切为 `RECEIVING`）、`TORQUE_OUT_OF_TOLERANCE`（`FAIL` + 自动建 NCR）与 `ASSET_SWAP_08`（先报错后按 `DEC-04` 切换主备通过） |
| **Phase 1 + Phase 2 全量回归（离线 + 真实容器集成）** | `.venv\Scripts\python.exe -m pytest tests -m "not integration" -v`<br>`.venv\Scripts\python.exe -m pytest tests -v` | **离线 19/19 PASSED**；**全量含真实 `cdm-uns-emqx`（5.8.6）+ `cdm-uns-iotdb`（1.3.3）容器 20/20 PASSED**（18.48s），覆盖 `T01–T10` 全矩阵闭环、Phase 2 控制面/工作台/边缘规则/连线、`vc` 隔离回放及上游治理多视图/两层门禁测试，Phase 1 回归零退化 |
| **浏览器实机渲染检查** | 浏览器代理访问 `http://127.0.0.1:8090`（只读检查，未发布/回滚/删除） | 连接列表、详情四页签、连线图选择与兼容预检、引用关系表/图、新建向导必填校验与协议字段联动、深/亮主题切换均正常渲染；全程未捕获 JS 报错。仅主机确认最终一张截图，其余为代理文字回报；已据其反馈修复统计时间戳折行与引用关系图文字重叠，第二轮实机复查确认已修复，并确认草稿条、差异跳转、测试读取与丢弃草稿流程可用；其后「配置变更与回滚」页差异区中文化（新增/修改/移除、连接等）与备份原因中文化仅通过脚本语法检查，未再实机复看 |
| **当地 Uvicorn 服务实时访问** | 本地启动 `control_plane.app:app`（`127.0.0.1:8090`） | 两轮治理面浏览器检查后，追加了防静态缓存头（`Cache-Control: no-store` + `?v=`）与关系图谱连线「中文关系动词 · 基数标签」；该增量变更已通过 `node --check` 与 `test_governance_studio.py` 单测断言，尚未再次派发浏览器截图复查 |
| **真实 Uvicorn 服务探测** | 本地启动 `control_plane.app:app` 并由 `httpx`（`trust_env=False`）请求核心路由与静态资源 | `/`、`/static/styles.css`、`/static/app.js`、`/api/v1/health`、`/api/v1/config`、`/api/v1/conditions`、`/api/v1/connections/status` 全部返回 `200 OK`；返回页面含侧边栏、主题切换与显式端口结构 |
| **`Facility` 4 场景定稿包 `vc` 隔离回放 + EMQX V5 实测** | `.venv\Scripts\python.exe scripts\verify_vc_replay.py --bundle-dir C:\AI\Facility\output\tightening_station --publish-emqx --report-out output\facility_v4_vc_emqx_report.json` | 退出码 `0`，**8/8 检查全 PASS**（离线报告 [facility_v4_vc_replay_report.json](../../output/facility_v4_vc_replay_report.json)，含 EMQX 报告 [facility_v4_vc_emqx_report.json](../../output/facility_v4_vc_emqx_report.json)）：覆盖 `uns_export_NORMAL_1797479522846550500.json`（6 帧全过）、`uns_export_TORQUE_OUT_OF_TOLERANCE_1797479461457792200.json`（5 帧全过，35.8 N·m 建 NCR）、`uns_export_CLAMP_TIMEOUT_FAULT_1797479500624476700.json`（2 帧全过，停机状态接入）、`uns_export_ASSET_SWAP_08_1797479552293031600.json`（6 帧全过，DEC-04 切换前检出不一致、发布切换后归属 `asset-nutrunner-08` 与 `asset-helium-02`）；全部 25 次 `vc/uns/...` MQTT 5.0 投递均被 `cdm-uns-emqx` 鉴权接收（0 失败），账本累计 11 条 `ProcessParameterRecord`、4 条 `Nonconformance`、16 条 `event_outbox`，18 条哈希审计链校验有效；同时识别 3 项跨项目工程发现：1）氦检漏 20 倍口径差（仿真 4.2e-8 低于仿真上限 1e-7，对照样例工单上限 5e-9 触发拦截并自动建 NCR）；2）`pt-angle-deg=180.2 deg` 因样例工单未配置转角公差按默认兜底；3）`CLAMP_TIMEOUT_FAULT` 目前仅输出 `Stopped` 状态帧与简化事件，未带规范 `alarm` 运行帧故未自动建夹紧超时 NCR |
| **HighByte 视觉统一重构 + 上游「标准与门禁治理」双工作面** | `node --check control_plane\static\{i18n,connections,governance,app}.js`<br>`.venv\Scripts\python.exe scripts\validate_contracts.py`<br>`.venv\Scripts\python.exe -m pytest tests -m "not integration" -v`<br>浏览器实机两轮只读验收 `http://127.0.0.1:8090` | 1）移出工厂控制面「配置」下旧「只读模型与码表」页签、移除占高度的顶部「治理声明」长横幅，全站对齐 HighByte Intelligence Hub v4.5.8 极简深/亮双主题风格；2）新增顶栏双工作面切换器（「工厂控制面」⇄「标准与门禁治理」）及后台接口 [governance_catalog.py](../../control_plane/governance_catalog.py)、`/api/v1/governance/overview`、`/api/v1/config/draft/policies` 与 [governance.js](../../control_plane/static/governance.js)，落地 4 域 16 对象中文多视图详情、SVG 交互式业务主线关系图谱、结构化中文代码对照表、第一层 6 条硬红线透明审计与第二层策略草稿调整（未改动 `core/`、`profiles/`、`data/`）；3）JS 4 文件语法 0 报错、`validate_contracts.py` 7/7 PASS、`pytest` **19/19 PASSED**（含新增 [test_governance_studio.py](../../tests/test_governance_studio.py)），浏览器两轮实机核查确认全量中文展示无 `[object Object]` 与控制台报错 |

---

## 3. 明确未覆盖边界（Phase 2 后续收口与 Phase 3 范围）

1. **业务 Owner 正式签字未完成**：`pilot_owner_review_template.xlsx` 已准备好下发，但尚未收回工艺、生产、质量与设备负责人签署回执，当前不得移除 `candidate_not_approved` 标记，也不宣称总路线图 Phase 2 业务确权已结项。
2. **总路线图扩展专题延期边界**：`EC-030/031`（NC/机器人程序包哈希与加工参数集）、物流 `HandlingUnit`/`BinSlot` 与 EPCIS 2.0 投影、`SC Plan` 计划回传接口及只追加 `FDL` 反馈数据层原型尚未编码实现，按需列为 Phase 2.5 / Phase 3 扩展项（不阻塞当前试点防错与控制面工程冻结）。
3. **真实设备与上游系统未连接**：尚未接入车间真实 PLC / OPC UA 服务器、MES 工单接口或 PLM / QMS 生产库。
4. **连接界面未做项**：HighByte 的「复制连接」与 Browse（浏览设备地址空间）未实现，后者需真实 OPC UA 服务器；「断流次数」由账本相邻样本间隔推导，不是实时监控计数；状态只代表模拟器/回放样本，不代表真实设备连通。
5. **生产级安全治理未部署**：生产 TLS、客户端双向证书与多节点 GitOps 发布属于 Phase 3 建设范围。
