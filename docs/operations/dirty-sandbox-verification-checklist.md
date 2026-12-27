# 多库脏数据沙盘验证对照表（可累加维护）

| 项目 | 内容 |
| --- | --- |
| 状态 | 可累加执行清单（v0.7 多库脏数据沙盘） |
| 更新日期 | 2026-12-27 |
| 执行环境 | Windows PowerShell 5.1；工作目录 `C:\AI\CDM_UNS` |
| 数据隔离说明 | 全部演练数据与临时台账均落在 `output\dirty_sandbox*` 下，不改动 `output\runtime` 主运行台账或 `data\` 只读基线 |
| 验证边界声明 | 本表仅用于「多库脏数据压力沙盘验证」，不等价于客户真实工厂联调、真实系统接入或生产就绪 |
| 关联文档 | [v0.7 沙盘规格](../specs/v0.7_dirty_multisource_db_sandbox_spec.md)、[v0.7 交接说明](../reviews/dirty-sandbox-handoff.md)、[v0.7 验证改动清单](../reviews/v0.7-validation-action-items.md) |

> **累加维护约定**：后续每增加一批验证项，在下方对应阶段或「第五步：后续待累加验证项」按 `阶段号-序号`（如 `5-1`、`5-2`、`6-1`）继续追加，统一填写「业务目的（人话）」「执行指令（PowerShell）」「预期结果（怎么看懂、算通过）」「验证状态 / 备注」，并在文末「验证轮次记录表」登记每次执行结果。

---

## 一、正式主体与可抛弃演练层的物理边界

| 分类 | 文件 / 目录 | 说明 |
| :--- | :--- | :--- |
| **可随时抛弃的纯演练层** | `simulator\dirty_db_sandbox.py`<br>`scripts\run_dirty_sandbox.py`<br>`tests\test_dirty_multisource_sandbox.py`<br>`output\dirty_sandbox\`（运行生成物） | 5 套脏库生成器、D01–D15 编排压测器与沙盘测试；验证结束后可整组删除，不影响主体程序运行和既有回归测试。 |
| **建议保留的主体可复用能力** | `adapters\sql_readonly.py`<br>`control_plane\integration.py`（游标防漏读与 `sourceLocation` 透传）<br>`core\errors.py`、`control_plane\static\i18n.js` | 通用只读 SQL 视图连接器与隔离定位增强，未来接入真实工厂 ERP/PLM/MES 只读视图可直接复用。 |
| **正式交付包打包提醒** | `control_plane\release_package.py` | 若保留演练脚本在仓库但不想打进客户交付包，需把上述 3 个纯演练文件加入 `EXCLUDED_RELEASE_PATHS`（详见 [改动清单 §2.2](../reviews/v0.7-validation-action-items.md)）。 |

---

## 二、分阶段并排验证对照表

### 第一步：全量“15 类常见脏病”自动体检

| 编号 | 业务目的（人话） | 执行指令（PowerShell） | 预期结果（怎么看懂、算通过） | 验证状态 / 备注 |
| :--- | :--- | :--- | :--- | :--- |
| **1-1** | **核对主体平台没被演练代码污染**：确认正式核心规则与权责表本身健康、无反向依赖。 | `.venv\Scripts\python.exe scripts\validate_contracts.py` | 输出 `overall_passed=True`，**8/8 项全为 `[PASS]`**（重点看 `core_dependency_isolation` 与 `authority_matrix_static_gate`）。 | 已通过（2026-12-25 实测 8/8 PASS） |
| **1-2** | **一键灌入 5 套模拟旧系统脏数据并体检**：清空旧沙盘，自动跑完 15 类高频脏病（D01–D15），验证“脏单必拦、好单不连坐、修完重传不重账”。 | `.venv\Scripts\python.exe scripts\run_dirty_sandbox.py --reset` | 返回 JSON 中：<br>• `overallPassed: true`、`failedScenarios: []`<br>• `dirtyLeakCount: 0`（脏数据零漏网）<br>• `ledgerPollutionCount: 0`（正式台账零污染）<br>• `falseQuarantineCount: 0`（好数据零误杀）<br>• `duplicateSideEffects: 0`（重跑不重账）<br>同步生成 `output\dirty_sandbox\sandbox_report.json`。 | 历史已通过（`c62d1b4` 实测） |
| **1-3** | **复核连接器防改库与沙盘单项细节**：逐项检验只读防写、防跳号游标、时区/单位/公差解析与 15 类剧本。 | `.venv\Scripts\python.exe -m pytest tests\test_dirty_multisource_sandbox.py -v` | **29 passed，0 failed**（含新增的 3 项 v0.7 §2.3/§2.4 用例）。 | 已通过（2026-12-27 复跑 29 passed） |
| **1-4** | **复核正式平台原有功能零退化**：确保加上验证层后，原工单防错、多源拼装、批次影响、安全备份全部正常。 | `.venv\Scripts\python.exe -m pytest tests -m "not integration and not e2e" -q` | 预期 **176 passed, 11 deselected**，0 失败，无编码线程警告。 | 2026-12-27 清除 `PYTHONUTF8`/`PYTHONIOENCODING`/`NO_PROXY` 后实测 176 passed |

### 第二步：突击抽查（核对“绝不篡改旧系统” + 人工塞偏题怪数据）

| 编号 | 业务目的（人话） | 执行指令（PowerShell） | 预期结果（怎么看懂、算通过） | 验证状态 / 备注 |
| :--- | :--- | :--- | :--- | :--- |
| **2-1** | **记录 5 套模拟旧系统的“体检前指纹”**：留存接入前的字节校验值，用于证明平台绝不改写外部旧库。 | `Get-FileHash output\dirty_sandbox\*_raw.db -Algorithm SHA256` | 打印 5 个源库（`erp/plm/mes/wms/qms_raw.db`）的 SHA-256 指纹，留作 `2-2` 对比。 | 待执行记录 |
| **2-2** | **用只读连接器拉取源库并复核指纹**：模拟真实工厂只读视图读取，验证“只读不改源库”红线。 | `.venv\Scripts\python.exe -c "from pathlib import Path; from adapters.sql_readonly import SqlReadonlyConnectorPlugin; p=SqlReadonlyConnectorPlugin(Path('output/dirty_sandbox/erp_raw.db'), queries={'read_wo':{'sql':'SELECT MO_NO, ITEM_CD, QTY_PLAN, VER_NO FROM MO_HDR','sourceTable':'MO_HDR','recordIdColumn':'MO_NO','sourceVersionColumn':'VER_NO'}}, allowed_tables={'MO_HDR':['MO_NO','ITEM_CD','QTY_PLAN','VER_NO']}); print('读到条数:', len(p.read('read_wo')['items']))"; Get-FileHash output\dirty_sandbox\erp_raw.db -Algorithm SHA256` | 打印 `读到条数: 25`，且 `erp_raw.db` 的 **SHA-256 指纹与 `2-1` 逐字一致**（源库一字节未改）。 | 已修正参数并通过（2026-12-25 实测 `读到条数: 25`） |
| **2-3** | **验证恶意写语句被直接拒之门外**：故意配一条改库 SQL（`UPDATE`），验证平台在加载阶段就强制拦死。 | `.venv\Scripts\python.exe -c "from pathlib import Path; from adapters.sql_readonly import SqlReadonlyConnectorPlugin; SqlReadonlyConnectorPlugin(Path('output/dirty_sandbox/erp_raw.db'), queries={'bad':{'sql':'UPDATE MO_HDR SET QTY_PLAN=999','sourceTable':'MO_HDR','recordIdColumn':'MO_NO'}}, allowed_tables={'MO_HDR':['MO_NO','QTY_PLAN']})"` | 立即拦截并报错退出：`SqlReadonlyConfigError: 查询 SQL 禁止使用写/管理关键字: UPDATE`，绝对不允许执行成功。 | 已修正参数并通过（2026-12-25 实测拦截） |
| **2-4** | **往独立副本塞“计划外怪数据”做突击抽查**：在不改默认沙盘的前提下，由业务侧自己插入倒挂公差（下限 35 > 上限 30）、负数量工单（`-10`）或含换行符单号，再走读取校验。 | `Copy-Item -Recurse -Force output\dirty_sandbox output\dirty_sandbox_manual` <br>（复制后往 `output\dirty_sandbox_manual\erp_raw.db` 或 `plm_raw.db` 插入怪数据并回放；待改动清单 §2.4 落地后改为一键测试命令） | 计划外怪数据必须全部被拦进隔离区并给出明确字段定位，不得写入 `cdm_objects` 正式表，也不得抛出未捕获 500 崩溃。 | 待执行（已列入 [改动清单 §2.4](../reviews/v0.7-validation-action-items.md)） |

### 第三步：临时界面实操（业务人员亲自看报错、测权限、走审批）

> 统一点击路径：`http://127.0.0.1:8099`（建议 `Ctrl+F5` 强制刷新）→ **「标准与门禁治理」→「专业系统接入」→「候选与隔离」→「多源拼装进度与血缘」→ 点击行右侧「查看血缘与冲突」**。看完按 `Ctrl+C` 停止临时服务。

| 编号 | 业务目的（人话） | 执行指令（PowerShell） | 预期结果（怎么看懂、算通过） | 验证状态 / 备注 |
| :--- | :--- | :--- | :--- | :--- |
| **3-1** | **挂起未裁决“同版暗改冲突”临时界面**：独立端口 `8099` 演示未裁决冲突现场，核验来源系统、字段差异、三段式提示与权限审批（不碰 `8092` 主环境）。 | `.venv\Scripts\python.exe -c "import shutil, uvicorn; from pathlib import Path; from control_plane.app import create_app; from control_plane.service import ControlPlaneService; from tests.e2e.support import seed_layout_scenario; rt=Path('output/dirty_sandbox/ui_conflict_demo'); shutil.rmtree(rt, ignore_errors=True); svc=ControlPlaneService(runtime_dir=rt, initial_env='test'); seed_layout_scenario(svc.integrations); svc.close(); uvicorn.run(create_app(runtime_dir=rt, initial_env='test'), host='127.0.0.1', port=8099)"` | 1. 拼装面板看到 `wo-e2e-conflict-keep` 处于「存在冲突待裁决」；<br>2. 隔离区「来源连接器」与「原因」能直接看清来源系统（ERP）、字段组及具体差异（不再只写「未登记连接器」）；<br>3. 红色裁决框含「冲突来源系统 / 字段组 / 版本号 / 逐字段前后值差异表」与「什么时候触发 → 系统会做什么 → 现场怎么处理」三段中文说明；<br>4. 顶栏切「操作员」点裁决被拦；切回「治理审批人」可保留原版本或填理由生成新修订，老版本不动且审计留痕。 | 2026-12-25 已修复来源系统与差异展示（待浏览器 `Ctrl+F5` 复核） |
| **3-2** | **挂起未裁决“生产与仿真混拼红线”临时界面**：核验红线在界面上明确提示且强行放行按钮真被锁死。 | `.venv\Scripts\python.exe -c "import shutil, uvicorn; from pathlib import Path; from control_plane.app import create_app; from control_plane.assembly import AssemblyPromoteError; from control_plane.service import ControlPlaneService; from tests.e2e.support import seed_origin_mix_scenario; rt=Path('output/dirty_sandbox/ui_origin_mix_demo'); shutil.rmtree(rt, ignore_errors=True); svc=ControlPlaneService(runtime_dir=rt, initial_env='test'); cid=seed_origin_mix_scenario(svc.integrations)['plm']; act='governance-approver'; exec('try:\n svc.integrations.promote_candidate(cid, actor=act)\nexcept AssemblyPromoteError:\n pass'); svc.close(); uvicorn.run(create_app(runtime_dir=rt, initial_env='test'), host='127.0.0.1', port=8099)"` | 1. 红色裁决框内三处明确提示「生产数据与仿真演示数据禁止混拼」并标出「来源差异」；<br>2. 底部右侧「**确认以本次片段生成新修订（须填写裁决理由）**」按钮呈灰色禁用态（无法点击），只能点左侧「保留现有有效版本（驳回本次冲突片段）」。 | 待执行复核 |
| **3-3** | **挂起“同批好坏混杂（D11）”临时界面**：核验 10 张单据里坏 2 张时，8 张好单正常生效、2 张坏单精准隔离。 | `.venv\Scripts\python.exe -c "import uvicorn; from pathlib import Path; from control_plane.app import create_app; uvicorn.run(create_app(runtime_dir=Path('output/dirty_sandbox/runtime/D11'), initial_env='test'), host='127.0.0.1', port=8099)"` | 1. 8 条正常工单状态为「已拼齐生效」；<br>2. 隔离区能看到被拦截的坏单记录与中文原因，不会连累 8 条好单。 | 待执行复核 |

### 第四步：撤场与可分离验收（证明演练层随时可干净抛开）

| 编号 | 业务目的（人话） | 执行指令（PowerShell） | 预期结果（怎么看懂、算通过） | 验证状态 / 备注 |
| :--- | :--- | :--- | :--- | :--- |
| **4-1** | **日常清现场（保留演练代码，只清假数据）**：演练完清空所有模拟库和临时台账。 | `Remove-Item -Recurse -Force output\dirty_sandbox, output\dirty_sandbox_manual -ErrorAction SilentlyContinue` | `output\dirty_sandbox*` 全部消失；主运行目录 `output\runtime` 完好无损。 | 按需执行 |
| **4-2** | **确认零耦合（查源码与配置依赖）**：递归扫描主体后端、前端脚本、SQL 迁移、适配器和配置文件，确认零引用演练沙盘。 | `$hits = Get-ChildItem -Path control_plane, core, ledger, pipeline, adapters, profiles -Recurse -File -Include *.py,*.js,*.json,*.sql \| Select-String -Pattern "dirty_db_sandbox\|dirty_sandbox"; Write-Output ("匹配条数: " + @($hits).Count); $hits` | 输出 **`匹配条数: 0`**（证明正式主体与演练层 0 耦合）。 | 已通过（2026-12-25 实测 `匹配条数: 0`） |
| **4-3** | **彻底抛开演练层（未来正式交付前执行）**：将 3 个纯演练文件连同假数据目录整组移走后，重新给正式平台做自检。 | 移走 `simulator\dirty_db_sandbox.py`、`scripts\run_dirty_sandbox.py`、`tests\test_dirty_multisource_sandbox.py` 及 `output\dirty_sandbox\` 后执行：<br>`.venv\Scripts\python.exe scripts\validate_contracts.py`<br>`.venv\Scripts\python.exe -m pytest tests -m "not integration and not e2e" -q` | `validate_contracts.py` 仍 **8/8 PASS**，主体剩余测试全部通过（预期 128 passed），证明抛开演练层后正式平台零报错、零退化。 | 正式交付前执行 |

### 第五步：后续待累加验证项（预留扩展区）

对应 [v0.7-validation-action-items.md](../reviews/v0.7-validation-action-items.md) 中 4 项待开发者改动，以及 v0.8 审计整改（AUDIT-001～007 / R1–R7）；以下指令均已按最终代码实跑验证，执行前请确认工作目录为 `C:\AI\CDM_UNS`：

| 编号 | 业务目的（人话） | 执行指令（PowerShell） | 预期结果（怎么看懂、算通过） | 验证状态 / 备注 |
| :--- | :--- | :--- | :--- | :--- |
| **5-1** | **防止外部报文伪造生产/仿真来源身份**：确认 `dataOrigin` 由连接器配置强制盖章，不信任报文自报；生产 PLM 只读视图显式过滤生命周期状态。 | `.venv\Scripts\python.exe -m pytest tests\test_audit_remediation.py -v -k "r1_"`<br>`.venv\Scripts\python.exe -m pytest tests\test_multi_source_assembly.py -q`<br>`.venv\Scripts\python.exe output\third_party_audit\adversarial_audit.py`（仅看 `data_origin_self_report` 一条） | R1 三条全部 PASS：`simulation` 连接器传入 `production` 报文被隔离为 `E_GOV_ORIGIN_OVERRIDE_FORBIDDEN`；未配置锚点的报文声明 `production` 降级为 `synthetic_demo` 且 `originDowngraded=true`；`production` 连接器传入 `simulation` 报文同样隔离。多源拼装专项全部通过；对抗脚本 `data_origin_self_report` 为 PASS。客户只读 SQL 示例已注明生产 PLM 必须过滤 `STATE = 'RELEASED'` 等生命周期状态（见 `docs/operations/sql-readonly-connector-guide.md`）。 | 已通过（2026-12-27 实测 R1 3 passed、`data_origin_self_report` PASS） |
| **5-2** | **确认客户发布包不含纯脏数据演练文件**：生成发布包并核对清单，确保 3 个纯沙盘文件及任何含 `dirty_sandbox` 的路径未打入交付物，但 `sql_readonly.py` 正常保留。 | `.venv\Scripts\python.exe scripts\package_release.py --output-dir output\releases --version 0.2.0`<br>`.venv\Scripts\python.exe -c "import json, zipfile, pathlib; z=zipfile.ZipFile('output/releases/cdm-uns-product-candidate-0.2.0.zip'); names=z.namelist(); m=json.loads(pathlib.Path('output/releases/cdm-uns-product-candidate-0.2.0.zip.manifest.json').read_text(encoding='utf-8')); files=[x.get('path') for x in m.get('files', [])]; print('manifest_dirty=', [p for p in files if p and 'dirty_sandbox' in p]); print('zip_dirty=', [n for n in names if 'dirty_sandbox' in n]); print('sql_readonly=', [n for n in names if n.endswith('sql_readonly.py')])"` | 输出 `manifest_dirty= []`、`zip_dirty= []`、`sql_readonly= ['adapters/sql_readonly.py']`；3 个纯沙盘文件（`simulator/dirty_db_sandbox.py`、`scripts/run_dirty_sandbox.py`、`tests/test_dirty_multisource_sandbox.py`）均不在 manifest 与 zip 中。 | 已通过（2026-12-27 实测 manifest 244 个文件、零 `dirty_sandbox`、保留 `adapters/sql_readonly.py`）；未执行解压后的 `deploy.py install/verify` 现场演练 |
| **5-3** | **一键保留未裁决冲突快照供业务演练**：无需额外脚本拼装，直接挂载 `D06_pending` / `D09_pending` 查看未裁决红色裁决框。 | `.venv\Scripts\python.exe scripts\run_dirty_sandbox.py --reset --keep-conflict-snapshots`<br>`.venv\Scripts\python.exe -m pytest tests\test_dirty_multisource_sandbox.py -v -k "keep_conflict_snapshots or dirty_sandbox_runner"` | 沙盘报告 `overallPassed=true`、`dirtyLeakCount=0`、`ledgerPollutionCount=0`、`falseQuarantineCount=0`，且 `conflictSnapshots` 包含 `D06`、`D09` 路径；`output\dirty_sandbox\runtime\D06_pending`、`D09_pending` 均存在 `test_ledger.db`，隔离载荷含 `sourceSystem` 与逐字段 `differences`；对应 pytest 全部通过。挂载快照后前端冲突卡片来源系统/字段差异展示由 E2E 用例覆盖。 | 已通过（2026-12-27 实测 `conflictSnapshots` 两路径存在、`test_keep_conflict_snapshots_retains_unresolved_ledgers` PASS） |
| **5-4** | **计划外极端脏数据自动化回归**：覆盖倒挂公差（`LSL > USL`）、`targetValue` 越界/`NaN`/`Infinity`/布尔/缺单位/重复测点、负数或零计划数量、含换行符/制表符/首尾空格/超长业务编码、半批失败游标防跳号。 | `.venv\Scripts\python.exe -m pytest tests\test_audit_remediation.py -v -k "r2_ or r4_"`<br>`.venv\Scripts\python.exe -m pytest tests\test_dirty_multisource_sandbox.py -v -k "extra_non_positive or extra_incremental"` | R2/R4 共 10 条全部 PASS：倒挂公差/越界/非法数值/缺单位/重复测点均隔离并标 `E_TOLERANCE_*`，无限修订；非法业务编码隔离并标 `E_BUSINESS_CODE_INVALID`，无 500；`QTY_PLAN=-10/0` 隔离为 `E_MAPPING_VALIDATION`；半批 10 条第 5 条脏数据返回 `PARTIAL` 且游标留在旧位，修复重跑后前 9 条幂等去重、第 5 条补齐并推进游标，共 11 条数据集无重复。 | 已通过（2026-12-27 实测 R2/R4 10 passed、v0.7 §2.4 补充 2 项 passed） |

---

## 三、验证轮次记录表

| 日期 | 基准提交 / 本地改动 | 执行人 | 通过范围与关键结论 | 发现问题与跟踪链接 |
| :--- | :--- | :--- | :--- | :--- |
| 2026-12-25 | `c62d1b4` + 本地 6 文件修复 | 用户 / 协作助手 | `1-1`（8/8）、`1-3`（26/26）、PC-5（7/7）、`2-2`（只读 25 条）、`2-3`（拦截 `UPDATE`）、`4-2`（`匹配条数: 0`）、v0.6+UI+沙盘回归（54/54）实测通过 | 发现并记录 GBK 编码、隔离区来源系统与差异展示、来源信任锚点、发布包排除、未裁决快照与极端脏数据 6 项（见 [v0.7-validation-action-items.md](../reviews/v0.7-validation-action-items.md)） |
| 2026-12-27 | `c62d1b4` + v0.7 遗留项 + v0.8 审计整改（R1–R7）本地改动 | 协作助手 | `validate_contracts.py` 8/8 PASS；离线回归 176 passed（清除编码/代理变量）；`test_audit_remediation.py` 19 passed；沙盘 `overallPassed=true`、脏数据/台账/误杀计数均为 0；`test_dirty_multisource_sandbox.py` 29 passed；未设 `NO_PROXY` 的 Docker 集成测试 5 passed；E2E 6 passed；发布包 244 文件且零 `dirty_sandbox`、保留 `adapters/sql_readonly.py`；第三方对抗脚本 10 PASS / 3 FAIL（3 条 FAIL 均为脚本对“已抛错拦截/已隔离无候选”的判定口径限制，实际均已拦截） | 详见 [审计整改交接报告](../reviews/audit-remediation-handoff.md) |
