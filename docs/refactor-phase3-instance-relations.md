# 第三阶段完成说明：业务对象实例和关系生成服务

## 1. 完成目标

第三阶段将业务对象实例和规范关系的生成从分散业务代码中抽出，形成统一的实例关系服务。关系不再只有端点和关系族，还会记录形成动作、责任主体、来源系统、来源记录、发生时间和证据引用。

## 2. 已实现内容

`core/instance_service.py` 新增 `InstanceRelationService`。该服务负责按当前场景校验对象类型，构造带形成凭据的关系边，并调用统一账本原子写入实例、关系、Outbox 和审计记录。

`ledger/schema.sql` 新增 `relation_provenance` 表。每条规范关系边都对应一条形成凭据。`ledger/store.py` 在写入关系时自动生成边身份并保存关系凭据，同时提供 `list_relation_provenance()` 查询接口。

`pipeline/runner.py` 已接入实例关系服务。过程参数记录现在通过统一服务生成 `PARAMETER_CHECKED_BY_STANDARD` 和 `PARAMETER_FOR_EXECUTION` 关系，自动异常通过统一服务生成 `NCR_TRIGGERED_BY_PARAMETER` 关系。既有规范关系注册、关系端点校验、重复关系和基数校验继续有效。

## 3. 关系形成凭据

关系凭据至少包含 `action`、`actor`、`sourceSystem`、`sourceRecordId`、`occurredAt`、`formedAt` 和 `evidenceRefs`。例如过程参数与工艺标准的关系，会记录该关系由 `RECORD_PROCESS_PARAMETER` 动作形成，由哪个操作者或服务负责，来源记录是什么，以及引用的点位或执行实例证据。

## 4. 兼容性策略

没有传入场景定义的历史运行器仍保持兼容，不强制历史调用声明对象需求。接入场景后，场景声明的必需对象类型会被校验。现有 `UnifiedLedgerStore.upsert_cdm_object_and_outbox()` 保持原有调用方式，旧关系边没有额外凭据时会自动使用对象来源和当前动作补齐关系凭据。

## 5. 验证结果

新增了场景和关系凭据测试。IoTDB/EMQX 容器已启动，真实 `T01-T10` 集成测试通过。完整测试集结果为 **26 项通过**。

## 6. 尚未完成的部分

第三阶段目前已将参数记录和自动异常路径接入统一实例关系服务。质量放行、实装谱系、NCR人工处置和外部专业系统同步仍有部分关系构造逻辑直接位于 `ledger/store.py` 或适配器中，下一阶段应将这些路径统一迁移到业务动作服务，并增加跨系统动作的请求、响应和补偿状态。
