# 公共资源目录（`assets/`）

存放 CDM_UNS 项目的核心架构图（矢量源文件 `SVG` 与导出位图 `PNG`）及静态文档模板。

## 核心架构图清单

| 图表名称 | 矢量源文件（编辑主源） | 导出位图（`2400×1350`） | 用途与覆盖范围 |
| :--- | :--- | :--- | :--- |
| **工业 DataOps 底座（HighByte / UMH）与 CDM_UNS 业务闭环分工架构** | [architecture-hb-umh-cdm-uns.svg](architecture-hb-umh-cdm-uns.svg) | [architecture-hb-umh-cdm-uns.png](architecture-hb-umh-cdm-uns.png) | 清晰区分 HighByte 与 UMH 独立接入能力，展示进入 UNS 后按 `T1 → T5` 时序进入 CDM_UNS 行业语义、版本冻结、当站防错、事务一致性门禁与业务质量门放行的完整架构边界 |

## 维护与同步规范

1. **唯一编辑源**：所有架构图与流程图优先维护 `assets/*.svg` 矢量源文件，禁止仅修改 PNG 位图。
2. **字体与画布**：建议采用统一画布比例（如 `2400×1350`，16:9）与中文字体（如 `Microsoft YaHei`），导出 PNG 后目视检查文字无重叠、无截断。
3. **术语一致**：图内出现的对象名、命名空间层级与系统职责必须严格遵守 [术语表](../docs/glossary.md) 与 [UNS Topic 规范](../docs/uns-topic-spec.md)。
4. **阶段边界诚实标注**：尚未接入或归属后续阶段的模块（如真实 OpenMetadata/Neo4j/VC-Simio 联仿/生产 TLS-ACL）必须在图中显式标明阶段归属，不把未落地的目标蓝图画成当前已建成能力。
