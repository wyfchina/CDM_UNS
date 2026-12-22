# 第四阶段完成说明：统一业务动作与现场工作台

## 完成内容

新增 `control_plane/business_actions.py` 作为工作台写操作的统一动作边界。每次动作记录动作标识、动作名称、责任主体、发生时间、配置版本和请求摘要。通过 SQLite 持久化幂等键及成功结果。同一幂等键重复提交相同请求会返回原结果，重用该键提交不同动作或请求会被拒绝。

NCR处置和质量放行接口已改为经统一动作服务执行，并继续复用账本既有的对象版本更新、规范关系、Outbox 和审计链。接口可选接收 `idempotencyKey`。未提供时系统生成唯一键，调用方若需跨重试去重应稳定传入该字段。

质量放行已增加重复有效放行阻断，提示调用方先完成撤销动作，避免重复生成有效签发记录。

本阶段剩余动作现已补齐，统一入口如下：

- `POST /api/v1/workbench/actions/adopt-work-order`
- `POST /api/v1/workbench/actions/confirm-product`
- `POST /api/v1/workbench/actions/start-operation`
- `POST /api/v1/workbench/actions/consume-material`
- `POST /api/v1/workbench/actions/request-inspection`
- `POST /api/v1/workbench/actions/revoke-quality-release`

工单采用会冻结并推进工单状态，产品确认写入 ProductSN，工序开始写入 OperationExecution 和规范关系，物料消耗要求真实 MaterialLot 且数量大于零，检验请求写入 InspectionRecord，放行撤销写入 BLOCKED 修订。所有动作沿用幂等、配置版本和审计机制。

## 验证

第四阶段相关测试通过，覆盖工作台闭环、异常处置、质量放行、VC回放及动作幂等行为。

## 阶段边界

模拟工位接口继续作为测试和演示适配器使用。真实 MES、ERP、PLM、QMS 和设备系统的调用由第五阶段集成层负责，业务动作本身仍由本阶段动作服务负责。
