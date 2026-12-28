# 云端 GitHub 多 Agent 协同开发与审查机制

| 项目 | 内容 |
| --- | --- |
| 文档状态 | 试行规范（v1.0，2026-12-28 建立） |
| 适用仓库 | `https://github.com/wyfchina/CDM_UNS.git`（远端 `origin`） |
| 协同模式 | 独立云电脑开发 Agent + GitHub 分支异步交付 + 主审 Agent 独立复核 |
| 依赖边界 | 仅依赖标准 Git 与 GitHub Actions，不强绑 `gh` CLI 或特定 IDE 插件 |

---

## 一、可行性与运行基线

当前仓库已连通 GitHub 远端 `origin`（`main` 分支与远端对齐，最新基准提交为 `03164c4`）。主审侧已安装 GitHub 插件并连通 `gh` CLI（账号 `wyfchina`，具备 `repo`、`read:org`、`gist`、`workflow` 权限），可直接在线查看 PR、Checks 与 Actions 运行日志；云端开发侧依然只需标准 Git，不强绑任何额外工具或插件。因此采用**“仓库内文件契约（任务单 / 交接包 / 整改单） + 独立功能分支 + GitHub Actions 离线门禁”**的异步协同机制：

- 不依赖额外命令行工具或插件即可立即运行；
- 所有派发要求、开发交接证据、审查整改意见全部沉淀在 Git 历史中，可追溯、可复盘；
- 配合 [ci.yml](../../.github/workflows/ci.yml) 在每次推送到 `agent/**` 或发起 PR 到 `main` 时自动执行离线契约与测试门禁，减少人工漏查。

> 建议：若后续需要在 GitHub 网页侧防止误操作，可由仓库管理员在 GitHub Settings 开启 `main` 分支保护（要求 PR + CI 检查通过后再合并，禁止强推）。

---

## 二、三方角色与权限边界

| 角色 | 职责 | 权限与禁止项 |
| :--- | :--- | :--- |
| **用户（项目负责人）** | 拍板架构与范围决策（如 D1/D2）、批准合并节奏与对外发布 | 拥有最终业务裁决权与推送/发布放行权 |
| **主架构与审查 Agent（本会话）** | 编写规格与原子任务单、拉取云端分支进行源码审查与独立复测、出具结构化整改单、通过后合入 `main` | 不直接替开发 Agent 隐性吞掉大面积返工；审查未达标不得放行合入 `main` |
| **云端开发 Agent（独立云电脑）** | 从最新 `origin/main` 拉出专属任务分支，在 `Owned Paths` 范围内编码、自检并提交交接包，按整改单追加提交修复 | **严禁直推 `main`**、**严禁强推（`git push --force`）**、**严禁越界修改未授权路径或只读基线** |

---

## 三、分支、任务编号与并发防冲突规约

### 3.1 任务编号与分支命名
- **任务编号**：`W<波次>-<两位序号>`，例如 `W1-01`、`W1-02`、`W2-01`。
- **分支命名**：`agent/w<波次>-<序号>-<简短英文slug>`，例如：
  - `agent/w1-01-sc-cdm-core-schemas`
  - `agent/w1-02-anti-leakage-linter`
  - `agent/w2-01-isa88-asset-hierarchy`
- **提交信息格式**：`<type>(<task-id>): <简明说明>`，例如 `feat(W1-01): add 8 core anchor schemas and metadata envelope`。

### 3.2 目录所有权隔离（`Owned Paths`）
并发派发多个云端开发 Agent 时，每个任务单必须显式划定允许修改的文件/目录白名单（`Owned Paths`），不同并发分支的白名单不得重叠。

以下 **4 个高频共享文件实行单写锁**——同一时间只允许 1 个分支修改，其余任务如需变更应在交接包中列出“待主审集中收口项”，由主审在合并阶段统一落盘：
1. `profiles/canonical_relations.json`
2. `core/errors.py`
3. `control_plane/static/i18n.js`
4. `docs/README.md`（及 `docs/specs/README.md`）

### 3.3 基线同步与增量审查规则
- 开工前必须执行 `git fetch origin && git checkout -b agent/... origin/main`。
- **审查整改阶段**：在**原分支直接追加新 commit**，禁止 `rebase` 或 `git push --force` 改写已送审历史，以便主审直接用 `git diff <prev-sha>..<new-sha>` 核对整改增量。
- 若 `origin/main` 已前进导致 PR 冲突，仅在主审通知后执行 `git merge origin/main` 解冲突并重跑验证。

---

## 四、云电脑环境初始化与跨平台验证 SOP

每个云端开发 Agent 启动后按以下顺序初始化与自检（兼容 Linux 与 Windows）：

1. **拉取仓库并核对基线**：
   - `git clone https://github.com/wyfchina/CDM_UNS.git`（或已有仓库 `git fetch origin`）
   - 核对基准 commit SHA 与任务单一致。
2. **安装依赖（Python 3.10+）**：
   - Linux：`python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`
   - Windows：`.venv\Scripts\python.exe -m pip install -r requirements.txt`
3. **环境变量与编码规范**：
   - 涉及子进程输出解析或 CLI 测试时，必须在无 `PYTHONUTF8`、`PYTHONIOENCODING`、`NO_PROXY` 干扰下也能正确运行（沿用 v0.8 R6/R7 标准）。
4. **必跑验证与诚实降级申报**：
   - **必跑离线检查**（所有云电脑都必须执行并附结果摘要）：
     - `python scripts/validate_contracts.py`（预期 8/8 PASS）
     - `pytest tests -m "not integration and not e2e" -q`
     - 若改动 `control_plane/static/*.js`，执行 `node --check <改动脚本>`
   - **受环境限制的可选检查**：若云电脑无 Docker（EMQX/IoTDB）或无 Playwright 浏览器，**禁止伪造通过结论**，须在交接包中如实标注「未执行（原因：云端无 Docker/浏览器）」，由主审在本地环境补跑。
5. **禁区与严禁入库文件**：
   - 严禁修改：`docs/Manufacturing AI/`、`docs/Simplan/`、`data/` 原始基线样本。
   - 严禁提交：`output/` 产物、`*.db`、`master.key`、`.env`、任何真实凭据或密钥。

---

## 五、标准 5 步异步协同闭环

```text
Step 1 主审派发          Step 2 云端开发          Step 3 主审复核
docs/tasks/<id>.md  -->  agent/<id>-<slug>  -->  git fetch + diff + 独立实跑
(含 Owned Paths)          提交代码 + handoff       (核对 CI + 8 项审查红线)
                                                        |
Step 5 合并收口          Step 4 整改意见                v
合入 main + 归档    <--  findings/<id>-review-r<N>.md
(删分支 / 更索引)        (APPROVE / CHANGES_REQUESTED / BLOCKED)
```

1. **派发**：主审在 `docs/tasks/<task-id>.md` 写清任务目标、基准 SHA、`Owned Paths`、共享文件锁说明、验收用例与禁止项，推送至 `origin/main` 后由用户转发指令给云端 Agent。
2. **开发与交接**：云端 Agent 在专属分支完成后，新增 `docs/reviews/handoffs/<task-id>-handoff.md`，推送分支（`git push -u origin agent/...`）并发起 PR 或回报分支名 + 最新 commit SHA。
3. **主审独立审查**：主审拉取该分支（`git fetch origin <branch>`），对比 `git diff origin/main...origin/<branch>`，检查 CI 结果并在本地独立复跑关键测试与补跑 Docker/E2E（如适用）。
4. **出具整改单**：主审写入 `docs/reviews/findings/<task-id>-review-r<N>.md`，结论严格采用以下三选一枚举：
   - `APPROVE`：满足验收标准，无 P0/P1/P2 阻断问题，可合入 `main`；
   - `CHANGES_REQUESTED`：存在阻断缺陷、越界修改、测试缺口或文档失实，云端 Agent 须按清单逐条修复并在原分支追加 commit 后复审（`r2`、`r3`…）；
   - `BLOCKED`：触发架构前提冲突或需用户裁决范围变化，暂停编码交回用户拍板。
5. **合并与收口**：结论为 `APPROVE` 且 CI 全绿、用户确认合并后，主审将其合入 `main`（推荐 `--no-ff` 或 Squash 保留清晰任务节点），更新任务进度并清理已合并远端分支。

---

## 六、主审 8 项必查红线

每次审查云端分支必须逐条核验以下 8 项：

1. **越界改动检查**：`git diff --name-only` 全部落在该任务的 `Owned Paths` 内，未碰高频锁定文件（除非任务单明确授权）或只读目录。
2. **分层与依赖隔离**：`core/`（及未来的 `sc-cdm-core`）零反向依赖 `control_plane/`、`adapters/`、`ledger/` 或外部基础设施。
3. **主锚点防渗漏**：对象 Schema 保持 Draft 2020-12 合法结构（`allOf` 下严禁误写 `additionalProperties: false`），顶层使用 `unevaluatedProperties: false`，未夹带工具/假设私货字段。
4. **来源与治理防线**：不放宽 `enforcedDataOrigin`、公差语义、`BusinessCode`、身份一致性或发布包排除规则。
5. **测试防注水**：新增核心逻辑必须配套正反例测试；严禁删除、弱化或跳过既有测试以凑通过。
6. **实测范围诚实度**：交接包中的测试结果必须与实际可复现结果一致，未执行项如实写明原因。
7. **中文界面与业务视角规范**：涉及 `control_plane/static/` 改动时，严格执行 `i18n.js` 集中管理与 `.agents/skills/business-friendly-ui/SKILL.md` 默认业务视角规则。
8. **安全与仓库卫生**：零密钥、零 `output/` 运行产物、零 `*.db` 临时库入库；无残留调试代码。

---

## 七、即用模板

### 7.1 任务派发单模板（`docs/tasks/<task-id>.md`）

```markdown
# 任务单：<task-id> <任务简名>

- 所属波次：Wave X
- 基准提交：`origin/main@<sha>`
- 目标分支：`agent/w<x>-<nn>-<slug>`
- 允许修改路径（Owned Paths）：
  - `<path-1>`
  - `<path-2>`
- 锁定/禁止修改路径：`docs/Manufacturing AI/`、`docs/Simplan/`、`data/`、高频共享锁文件（除明确列出外）

## 一、业务目标
（用简明业务语言说明要解决什么问题、做到什么程度算有用）

## 二、工程交付要求
1. ...
2. ...

## 三、验收标准与必跑命令
- `python scripts/validate_contracts.py`（8/8 PASS）
- `pytest ...`
- 云电脑无 Docker/浏览器时如实标注未执行

## 四、交接输出
- 在分支新增 `docs/reviews/handoffs/<task-id>-handoff.md`
- 推送分支并回报分支名、最新 commit SHA、改动清单与实测摘要
```

### 7.2 云端交接包模板（`docs/reviews/handoffs/<task-id>-handoff.md`）

```markdown
# 交接包：<task-id>

- 分支：`agent/...`
- 基准提交：`<base-sha>` → 最新提交：`<head-sha>`
- 实际改动文件列表：（注明是否全部在 Owned Paths 内）
- 需主审集中收口的共享文件变更：（如无写「无」）

## 自检结果
| 命令 | 环境（Linux/Windows、有无 Docker/浏览器） | 状态（PASS/FAIL/未执行） | 结果摘要 |
| --- | --- | --- | --- |

## 已知边界与风险说明
- ...
```

### 7.3 主审整改单模板（`docs/reviews/findings/<task-id>-review-r<N>.md`）

```markdown
# 审查意见：<task-id>（第 N 轮）

- 审查对象：`agent/...` @ `<head-sha>`
- 审查结论：`APPROVE` | `CHANGES_REQUESTED` | `BLOCKED`
- CI 状态：PASS / FAIL / 未触发
- 主审本地复测：已执行项与结果；未执行项与原因

## 必改项（P0/P1/P2）
| 编号 | 级别 | 文件:行号 | 问题描述 | 整改要求 | 复核条件 |
| --- | --- | --- | --- | --- | --- |

## 非阻断建议（P3，可选）
- ...
```
