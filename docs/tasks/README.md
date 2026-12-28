# 云端 Agent 任务单目录（`docs/tasks/`）

存放由主架构与审查 Agent 派发给云端开发 Agent 的原子任务单。

## 命名与关联规范

- 任务单：`docs/tasks/<task-id>.md`（例如 `W1-01.md`）
- 对应分支：`agent/w<波次>-<序号>-<slug>`（例如 `agent/w1-01-sc-cdm-core-schemas`）
- 开发交接包：`docs/reviews/handoffs/<task-id>-handoff.md`
- 审查整改单：`docs/reviews/findings/<task-id>-review-r<N>.md`

详细协同流程、并发防冲突锁与审查红线见 [云端 GitHub 多 Agent 协同开发与审查机制](../operations/github-multi-agent-workflow.md)。
