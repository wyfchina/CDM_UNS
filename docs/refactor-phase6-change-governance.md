# 第六阶段：变更与治理中心

本阶段已建立变更单、影响分析、审批和受控生效的基础闭环。

本次继续完成了四项治理增强。影响分析增加依赖关系图和契约兼容性检查。审批增加审批角色校验。支持未来生效时间，审批后的变更可进入 `SCHEDULED` 状态，并通过激活接口生效。已生效变更支持指定备份回滚并记录 `ROLLED_BACK` 状态。

新增接口：

- `GET /api/v1/governance/change-requests`
- `POST /api/v1/governance/change-requests`
- `GET /api/v1/governance/change-requests/{change_id}`
- `POST /api/v1/governance/change-requests/{change_id}/approve`
- `POST /api/v1/governance/change-requests/{change_id}/apply`
- `POST /api/v1/governance/change-requests/{change_id}/activate`
- `POST /api/v1/governance/change-requests/{change_id}/rollback`

变更单会保存申请人、目标版本、状态、影响范围、风险等级、审批人、审批时间和生效时间。影响分析目前覆盖连接、点位绑定、角色映射、边缘规则、治理策略和设备模板，并提示在制工单、历史版本和发布校验的检查事项。

只有 `SUBMITTED` 变更单可以审批，只有 `APPROVED` 变更单可以生效。生效过程复用现有配置校验、自动备份、DAG/Pipeline 刷新和审计链，历史事实仍保留原版本引用。

## 未完成能力规划

当前仍有三类能力未完成。第一类是基于企业组织目录的动态审批角色矩阵，需要按照变更类型、工厂、业务域、风险等级和数据权威自动确定审批人。第二类是跨多个站点的统一调度器，需要按站点时区和维护窗口自动激活 `SCHEDULED` 变更，并支持失败重试、暂停和恢复。第三类是跨系统自动补偿，需要对 MES、PLM、QMS、设备网关和下游订阅者记录补偿步骤、重试次数、人工接管点和最终一致性结果。

这些能力依赖企业组织目录、站点运行日历、外部系统事务接口和补偿语义。在这些条件具备前，平台继续使用固定审批角色、人工激活和显式备份回滚，避免把局部成功误标为全局成功。
