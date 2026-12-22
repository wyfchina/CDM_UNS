# 公共数据目录（`data/`）

存放项目公共的输入数据、现场配置模板、Golden Data 正反例样本与点位目录样例。

## 使用红线

- **严禁覆盖或篡改原始基线样本**：需要衍生转换或测试生成的结果统一输出至 `output/`。
- **来源与性质必须显式标识**：所有样例配置与事件样本必须按 `docs/glossary.md` 标明 `dataOrigin`（如 `synthetic_demo`、`simulation`）与 `authorityStatus`（如 `candidate_not_approved`），严禁将测试夹具伪装为现场已核实或已批准生产事实。
- **配置与核心规则分离**：后续现场配置（如 `demo-a`、`demo-b`）应集中放置于受控配置路径，换配置不得修改核心校验代码。
