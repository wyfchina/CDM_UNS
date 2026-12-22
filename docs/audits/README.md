# 核查与审计记录目录（`docs/audits/`）

存放阶段门核查记录、架构统一性审查与契约/配置验证汇总结论。

## 命名与记录约定

- 文件命名：`phase<N>_check.md`（例如 `phase0_check.md`、`phase1_check.md`）或 `<topic>_audit.md`（例如 `architecture_unity_audit.md`）。
- 每份核查记录必须区分并如实列明：
  - **验证类型**：静态结构检查 / 离线反例测试 / 本地容器联调实测 / 现场接入实测；
  - **输入与版本范围**：被检查的 Schema、配置与样本版本或摘要；
  - **已覆盖与未覆盖项**：明确未验证边界（例如 TLS/ACL、真实 PLC/MES 连接、业务 Owner 确权状态），禁止用一个“通过”笼统覆盖不同验证阶段。
