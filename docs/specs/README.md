# 专项开发规格目录（`docs/specs/`）

存放各阶段或各专题包进入详细实现前编写的专项开发规格书。

## 命名与编写约定

- 文件命名：`v0.x_<topic>_spec.md`（例如 `v0.1_core_rules_and_envelope_spec.md`、`v0.2_outbox_and_emqx_closure_spec.md`）。
- 每份规格书需明确：
  1. 目标与变更范围（关联 `docs/phase-roadmap.md` 对应阶段）；
  2. 涉及的核心对象、Schema 或 Topic 列表；
  3. 明确不做的边界（非目标）与依赖前置项；
  4. 离线结构校验与运行时实测的验收标准。
