# sc-cdm-core（共享轻量 CDM 主锚点包）

`sc-cdm-core` 是供应链网络规划、价值流诊断、产线布局、排程仿真与车间执行五套工具共同使用的 L0 共享轻量主锚点规范包。包内只包含 Draft 2020-12 JSON Schema 与纯函数来源映射，零消息中间件、零数据库、零求解器、零仓库上层模块依赖，运行期仅依赖 `jsonschema>=4.20,<5.0`。

## 目录清单

```text
packages/sc_cdm_core/
├── __init__.py                 # 包入口：Schema 路径、目录清单与加载函数
├── origin_mapping.py           # 外部来源枚举 -> (dataOrigin, authorityStatus)
├── pyproject.toml              # 独立可打包配置（仅依赖 jsonschema）
├── README.md
└── schemas/
    ├── common/metadata.schema.json
    └── anchors/
        ├── Site.schema.json
        ├── ManufacturingRole.schema.json
        ├── PhysicalAsset.schema.json
        ├── MaterialDefinition.schema.json
        ├── BOMDefinition.schema.json
        ├── BOPRoute.schema.json
        ├── OperationDefinition.schema.json
        ├── CalendarProfile.schema.json
        ├── OrderDemand.schema.json
        └── WorkOrder.schema.json
```

## 元数据信封

`schemas/common/metadata.schema.json` 定义：

- `BusinessCode`：1–128 字符，禁止 `\x00-\x1F`/`\x7F` 控制字符，首尾不允许空白；
- `IdentityRef`：`kind + id + revision`，显式拒绝 `latest`/`current`/`head`/`newest`/`default`/`draft-latest`/`LATEST` 等动态别名；
- `DataOrigin`：`production` / `synthetic_demo` / `simulation`；
- `AuthorityStatus`：`approved` / `field_verified` / `candidate_not_approved`；
- `TemporalGroup`：`historical_current_state` / `planned_future` / `projected_suggestion`；
- `BaseEntity`：所有 L0 主锚点共用的治理信封（对象身份、来源、权威状态、时间态与标准映射）。

## 共享主锚点（8 类共 10 份）

| 主锚点 | 对应公共主档 | 本包边界 |
| --- | --- | --- |
| `Site` | 工厂地点/站点 | 只收站点编码、名称、类型、时区、区域编码 |
| `ManufacturingRole` | 制造角色/稳定工位角色 | 支持 L0 按层级选填 `workCenter`/`workUnit`，可选空间类别与能力标签 |
| `PhysicalAsset` | 物理资产/设备工装 | 资产序列号、类别、档案编码、厂商型号与校准静态状态 |
| `MaterialDefinition` | 物料主档/独立物料规格 | 只收公共静态物料属性；`materialClass` 为受控枚举，重量/体积/每托数量按上游实据可选，禁止计划产量、货值、日需求、混料比例、主观权重等视图字段 |
| `BOMDefinition` | 物料清单 | 父项物料引用与组成物料清单（`componentMaterialRef`/`qtyPerParent`/`uom`，可选 `standardScrapRate`） |
| `BOPRoute` | 工艺路线 | 物料引用与有序工序引用 |
| `OperationDefinition` | 工序定义 | 能力要求、标准节拍/换型/良率；`standardRefs` 可选，L0 规划期允许为空或省略 |
| `CalendarProfile` | 班次日历 | 时区、每周工作日、班次（`startHHMM`/`endHHMM`/`breakMinutes`）、日有效工时与例外日历（`date`/`kind`） |
| `OrderDemand` | 需求订单 | 追踪号、客户站点、物料、数量、单位与交期 |
| `WorkOrder` | 生产工单 | 工单号、追踪号、站点/物料引用、计划数量、采用路线/BOM 引用、时间窗与优先级 |

所有锚点 Schema 统一采用 `allOf: [BaseEntity, { properties: ... }]`，顶层设置 `"unevaluatedProperties": false` 拦截未声明字段（如 `vcCatalogAsset`、`plannedVolumePerPeriod`、`conceptualTolerance`），不在 `allOf` 子分支内使用 `additionalProperties: false`。

## 来源映射说明

- `metadata.schema.json` 的 `BusinessCode`、`IdentityRef`、`DataOrigin`、`AuthorityStatus`、`TemporalGroup` 口径与 `CDM_UNS` v0.8 审计整改后的 `profiles/schemas/common/metadata.schema.json` 对齐；`WorkOrder` 保留 L0 过渡字段 `plannedQty`、`materialRef`、`adoptedBopRef`/`adoptedBomRef`，与既有生产对象字段的兼容映射由 Wave 1 兼容任务处理。
- 主锚点字段边界参考 UMDA 第 4 章、ISA-95/ISA-88 分工及 `docs/standards/diamond-reference-mapping.md`；画布坐标、排程结果、仿真参数与情景假设不得进入本包。
- `origin_mapping.map_external_origin(system, raw_value)` 显式登记外部来源枚举：

| 外部系统 | 原始枚举 | 映射结果 `(dataOrigin, authorityStatus)` |
| --- | --- | --- |
| `VSMTool` | `system_export` | 默认 `("production", "candidate_not_approved")`；仅当显式传入 `connector_approved=True` 时返回 `("production", "approved")` |
| `VSMTool` | `stopwatch` | `("production", "field_verified")` |
| `VSMTool` | `estimate` | `("simulation", "candidate_not_approved")` |

未知系统或未知枚举一律抛出 `ValueError`，不得静默默认为 `production`；`system_export` 默认保持未批准候选态，只有显式声明已批准通道（`connector_approved=True`）才会升级为 `approved`。

## 使用示例

```python
import sys
from pathlib import Path

sys.path.insert(0, str(Path("packages").resolve()))
from sc_cdm_core import load_schema, map_external_origin

metadata_schema = load_schema("common/metadata.schema.json")
site_schema = load_schema("anchors/Site.schema.json")
origin, authority = map_external_origin("VSMTool", "stopwatch")
```

将锚点 Schema 落入 JSON Schema 校验器时，请把 `common/metadata.schema.json` 与所需 `anchors/*.schema.json` 一并注册到同一 Registry，以解析 `urn:sc-cdm-core:schema:...` 引用。