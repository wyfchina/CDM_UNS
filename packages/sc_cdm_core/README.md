# sc-cdm-core（共享轻量 CDM 主锚点包）

`sc-cdm-core` 是供应链网络规划、价值流诊断、产线布局、排程仿真与车间执行五套工具共同使用的 L0 共享轻量主锚点规范包。包内包含 Draft 2020-12 JSON Schema、主锚点校验器、双向命名空间防渗漏扫描器、分视图哈希回执与纯函数来源映射，零消息中间件、零数据库、零求解器、零仓库上层模块依赖，运行期仅依赖 `jsonschema>=4.20,<5.0`。


## v0.3.0 变更说明（`BL6-01`）

- 包版本升级至 `0.3.0`，运行时依赖保持仅 `jsonschema>=4.20,<5.0`，不引入任何新的第三方包。
- 正式将 `planning_scenario` 纳入 `ALLOWED_VIEW_DOMAINS`（允许前缀 `planning_` / `scenario_` / `solver_` / `pareto_` / `conceptual_` / `draft_`）与 `DOMAIN_VIEW_HASH_KEYS`（`planningScenarioSha256`）；`ANCHOR_FORBIDDEN_KEY_PREFIXES` 补充 `"planning_"`、`"scenario_"`。
- 新增零三方依赖客户端模块 `sc_cdm_core/client.py`，提供：
  - `verify_anchor_bundle_local(bundle)`：纯本地离线验签（结构、Schema、防渗漏、假设、外部映射与分视图哈希）；
  - `ExternalIdLookup`：外部编号映射双向查表、冲突与动态修订别名拦截；
  - `is_loopback_url(url)` 与 `CdmUnsReadonlyClient`：封装 5 条只读 UDL/FDL HTTP 接口，本地回环默认通过 `ProxyHandler({})` 绕开系统代理；
  - `run_app_integration_gates(...)`：供各工具仓复用的 R6 门禁 G2–G5 自动化验真函数。

## v0.2.0 变更说明

- 包版本升级至 `0.2.0`，新增跨产品规范哈希协议版本常量 `HASH_SPEC_VERSION = "sc-cdm-canonical-json/v1"` 与 `build_hash_receipt()`（保留 `compute_input_hashes()` 向后兼容）。
- `layout_2d` 外挂视图原生支持几何结构（`coordinateSystem`/`floorBoundary`/`obstacles`/`placements`/`aisleGraph`/`flowOverrides`），逐条校验 `placements[].targetRef`，并递归拦截上游权威属性与跨专业前缀键；修复主锚点顶层禁用前缀重复报错。
- `CalendarProfile`：班次终点 `endHHMM` 支持双班制 `24:00`（`startHHMM` 仍限定 `00:00`–`23:59`），`timezone` 与 `exceptions` 改为可选。
- `BOPRoute`：新增可选 `productCode`，`operations[]` 支持可选 `parallelGroup` 与 `predecessorOperationRefs` 表达并行/合流 DAG 拓扑。
- 按上游实据放宽非核心必填项：`MaterialDefinition.materialFamily`/`baseUnit`、`ManufacturingRole.siteRef`、`OperationDefinition` 标准能力与节拍/换型/良率、`PhysicalAsset.profileCode`/`manufacturer`/`modelName`、`Site.timezone`/`regionCode` 改为可选。
- 红线不变：`MaterialDefinition` 仍不声明 `plannedVolumePerPeriod`/`periodUnit`/`daily_demand`/`unit_value` 等视图字段；8 类共享主锚点不引入布局专用对象（`HandlingEquipmentProfile`、`MaterialFlowSpec`、`SpatialConstraintRule`、`ZoneObservation`、`EvaluatorProfile`）。

## 目录清单

```text
packages/sc_cdm_core/
├── __init__.py                 # 包入口：导出校验、防渗漏、哈希回执与来源映射 API
├── origin_mapping.py           # 外部来源枚举 -> (dataOrigin, authorityStatus)
├── validator.py                # 主锚点 JSON Schema 校验与白名单键并集计算
├── linter.py                   # 主锚点 / 外挂视图（含 layout_2d 几何）/ 假设双向防渗漏扫描
├── views.py                    # 分视图规范 SHA-256、哈希协议版本与回执比对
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
| `Site` | 工厂地点/站点 | 站点编码、名称、类型必填；时区与区域编码按上游实据可选 |
| `ManufacturingRole` | 制造角色/稳定工位角色 | `siteRef`、空间类别与能力标签可选；支持 L0 按层级选填 `workCenter`/`workUnit` |
| `PhysicalAsset` | 物理资产/设备工装 | 最小必填 `assetSerialNumber`/`assetClass`/`calibrationStatus`；档案编码、厂商型号与校验有效期按上游实据可选 |
| `MaterialDefinition` | 物料主档/独立物料规格 | 只收公共静态物料属性；必填 `materialCode`/`displayName`/`materialClass`，`materialFamily`/`baseUnit` 与重量/体积/每托数量按上游实据可选，禁止计划产量、周期单位、货值、日需求、混料比例、主观权重等视图字段 |
| `BOMDefinition` | 物料清单 | 父项物料引用与组成物料清单（`componentMaterialRef`/`qtyPerParent`/`uom`，可选 `standardScrapRate`） |
| `BOPRoute` | 工艺路线 | 必填 `materialRef` 与有序工序引用，可选 `productCode`；`operations[]` 支持 `parallelGroup`/`predecessorOperationRefs` 表达并行/合流 DAG |
| `OperationDefinition` | 工序定义 | 必填工序编码与名称；能力要求、标准节拍/换型/良率与 `standardRefs` 均按上游实据可选，L0 规划期允许为空或省略 |
| `CalendarProfile` | 班次日历 | 每周工作日、班次（`startHHMM`/`endHHMM`/`breakMinutes`，`endHHMM` 支持 `24:00`）与日有效工时必填；时区与例外日历（`date`/`kind`）按上游实据可选 |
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


## 校验、防渗漏与分视图哈希（W1-02）

### 1. 主锚点校验器（`validator.py`）

- `get_anchor_allowed_keys(kind)`：动态合并 `BaseEntity.properties` 与目标锚点 `allOf[1:]` 各分支属性，得到字段白名单；
- `validate_anchor(obj, kind=None)`：使用 Draft 2020-12 与包内 `Registry` 校验并执行顶层 `unevaluatedProperties: false`，返回中文错误列表（空列表表示通过）；
- `validate_anchor_bundle(anchors)`：批量校验 `{kind: [锚点对象, ...]}`，同时拦截重复的 `(kind, id, revision)` 身份三元组。

### 2. 双向防渗漏扫描（`linter.py`）

- `ANCHOR_FORBIDDEN_KEY_PREFIXES`：固化 24 个主锚点禁用工具/假设前缀（`canvas_`、`svg_`、`simio_`、`vsm_`、`vc_`、`plc_`、`conceptual_`、`draft_` 等）；
- `AUTHORITY_KEY_OWNER`：权威属性单一落脚点表（如 `engineeringUnit -> DataPointDefinition`、`calibrationStatus -> PhysicalAsset`、`lowerLimit -> ProcessStandard`）；
- `ALLOWED_VIEW_DOMAINS`：11 个专业外挂视图域（`network_gis_cost`、`layout_2d`、`heatmap_viz`、`solver_opt`、`vsm_canvas`、`vsm4_info`、`field_evidence`、`des_schedule_control`、`vc_3d`、`io_uns`、`ot_binding_quality`）；
- `scan_anchor_leakage(obj, allowed_keys=None)`：拦截未声明键、禁用前缀键及非本域权威键；
- `scan_domain_view_leakage(view_doc, anchor_index)`：校验 `viewDomain` 合法、每条记录 `targetRef: {kind, id, revision}` 命中已登记锚点索引、不重定义上游权威属性、不夹带其他专业前缀或专属字段；`layout_2d` 不含 `records/items/...` 列表键但包含 `placements` 时，原生遍历几何结构顶层（`coordinateSystem`/`floorBoundary`/`obstacles`/`placements`/`aisleGraph`/`flowOverrides` 等），逐条校验 `placements[].targetRef` 并递归拦截权威属性与跨专业前缀键；
- `scan_assumptions(assumptions_doc)`：强制所有未批准假设记录 `authorityStatus == "candidate_not_approved"`。

外挂视图与假设文档示例：

```python
domain_view = {
    "viewDomain": "layout_2d",
    "records": [
        {
            "targetRef": {"kind": "PhysicalAsset", "id": "asset-cnc-001", "revision": "rev-001"},
            "canvas_x": 120,
            "canvas_y": 80,
        }
    ],
}
assumptions_doc = {
    "assumptions": [
        {
            "assumptionId": "AS-001",
            "authorityStatus": "candidate_not_approved",
            "conceptualTolerance": 0.1,
        }
    ]
}
```

### 3. 分视图哈希回执（`views.py`）

- `canonical_sha256(payload)`：UTF-8、`sort_keys=True`、`separators=(",", ":")`、`ensure_ascii=False` 的 64 位小写十六进制摘要；
- `HASH_SPEC_VERSION = "sc-cdm-canonical-json/v1"`：跨产品唯一互认的规范 JSON 哈希协议版本；
- `compute_input_hashes(anchors, assumptions=None, domain_views=None)`：输出 `anchorSha256`，存在假设时输出 `assumptionsSha256`，并按视图域分别输出哈希键（如 `layout2dViewSha256`、`vsmCanvasSha256`、`networkCostViewSha256`、`vc3dSha256`；未登记域名回退 `<camelDomain>Sha256`）；
- `build_hash_receipt(anchors, assumptions=None, domain_views=None)`：返回 `{"hashSpecVersion": HASH_SPEC_VERSION, "canonicalization": "json-utf8-sort-keys-compact", "inputHashes": compute_input_hashes(...)}`；
- `verify_input_hashes(expected, actual)`：返回缺失、变更/不匹配或预期外哈希键及中文说明。

```python
from sc_cdm_core import (
    HASH_SPEC_VERSION,
    build_hash_receipt,
    compute_input_hashes,
    scan_anchor_leakage,
    scan_domain_view_leakage,
    validate_anchor,
    verify_input_hashes,
)

errors = validate_anchor(anchor)
if not errors:
    errors += scan_anchor_leakage(anchor)
anchor_index = {(anchor["kind"], anchor["id"], anchor["revision"])}
errors += scan_domain_view_leakage(domain_view, anchor_index)

hashes = compute_input_hashes(
    {"PhysicalAsset": [anchor]},
    domain_views={"layout_2d": domain_view, "vsm_canvas": vsm_view},
)
receipt = build_hash_receipt(
    {"PhysicalAsset": [anchor]},
    domain_views={"layout_2d": domain_view, "vsm_canvas": vsm_view},
)
assert receipt["hashSpecVersion"] == HASH_SPEC_VERSION
changed = verify_input_hashes(hashes, recomputed_hashes)
```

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