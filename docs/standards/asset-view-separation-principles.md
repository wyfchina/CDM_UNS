# 资产主锚点与专业外挂视图分离原则及校验落地设计

> **文档状态**：`v0.1 跨仓库架构约束参考（供 Facility 后续多工位 / 多仿真工具演进落地）`  
> **适用对象**：`C:\AI\Facility`（产线数字化与多工具仿真验证基础设施）  
> **上位约束**：[CDM 数据字典](../data-dictionary.md)、[行业标准参考目录](README.md) 与 [DIAMOND 参考映射边界](diamond-reference-mapping.md)。  
> **说明**：本文档仅作为后续演进的设计基线；不直接修改 `C:\AI\Facility` 已验收的 Phase 1 试点文件，也不改动 `C:\AI\CDM_UNS` 核心 16 对象冻结契约。

---

## 1. 问题溯源：`station_spec.json` 中的专业混写是如何产生的

以 `C:\AI\Facility\data\tightening_station\station_spec.json` 为例，在当前单工位试点文件中已经出现明显的多专业字段混写现象：

- **文件位置与来源**：`station_spec.json` 第 7–11 行显式注明 `sourceBaseline` 参考自 `C:\AI\CDM_UNS\data\sites\test\config.json`，是在 `Facility` Phase 1 启动 V1–V2 时手工编制的试点基线，同时供给离线校验脚本 `scripts/validate_v1_v2.py` 与 VC 5.1 场景构建命令使用。
- **混写落点 1（三维字段混入上游资产对象）**：第 26–59 行在 `PhysicalAsset` 对象（如 `asset-nutrunner-07`、`asset-nutrunner-08`、`asset-helium-02`）中，同时写入了上游规范字段（`kind`、`id`、`revision`、`assetSerialNumber`、`assetClass`、`calibrationStatus`）和 Visual Components 专属字段（`vcRole`、`vcCatalogAsset`、`substitutionType`）。
- **混写落点 2（未冻结公差假设混入测点语义）**：第 114–162 行在 `DataPointDefinition` 中夹带了 `conceptualTolerance`（例如 `pt-helium-leak-rate` 写了 `upperLimit: 1.0e-7`），与上游 `CDM_UNS` 工单冻结公差口径产生了 20 倍差异。
- **混写被现有代码反向固化的原因**：在 `C:\AI\Facility\core\validator.py` 第 201–209 行的 `validate_station_spec_facility_rules()` 中，当前规则直接把 `vcCatalogAsset` 和 `substitutionType` 当作 `physicalAssets[*]` 的**必填项**校验，且未调用上游 `profiles/schemas/objects/*.schema.json` 对主对象做多余键封口，导致“往规范资产里夹带工具私货”反而成了通过校验的前提。

---

## 2. 禁止「专业字段混写」的 5 条硬原则

只靠人工约定无法阻断后续接入 Simio、PLC/I/O 或多供应商表格时的字段回流，必须同时确立以下 5 条结构与门禁原则：

1. **主对象「白名单封口」原则**：凡对齐 `CDM_UNS` 核心模型的对象（`ManufacturingRole`、`PhysicalAsset`、`DataPointDefinition`、`PointBinding`），在主锚点层只允许出现上游 Schema 允许的字段，严禁夹带任何三维、仿真、电气或临时假设键。
2. **专业字段「独立外挂 + 单向锚点引用」原则**：不同工程工具或专业域的专属字段必须拆分到独立外挂视图文件（例如 `views/vc_3d.json`、`views/io_uns.json`、`views/des_sim.json`），每条记录仅通过 `targetRef: { kind, id, revision }` 单向关联主锚点，禁止互相写入字段。
3. **权威属性「单一落脚点」原则**：由上游权威源管理的属性（工程单位 `engineeringUnit`、校准状态 `calibrationStatus`、协议地址 `protocolAddress`、公差上下限 `lowerLimit`/`upperLimit` 等）全库只能在一个归属位置定义，严禁在其他视图或测点定义中抄写副本。仿真前期的待确权假定值（如 `conceptualTolerance`）必须放入独立的 `assumptions.json`，并强制标注 `authorityStatus: "candidate_not_approved"`。
4. **双向命名空间禁区扫描原则（Anti-Leakage Linter）**：对主锚点与所有专业视图执行正向与反向关键字扫描——主锚点禁止出现工具前缀键，各专业视图禁止重定义其他专业前缀键或非本域权威键。
5. **验证回执「分视图算哈希」原则**：V3/V4/V5 机器可读回执必须按视图拆分输入摘要（如 `anchorSha256`、`vcViewSha256`、`ioViewSha256`、`desViewSha256`），确保修改某一专业视图时只使对应专业验证失效，从审计层倒逼物理拆分。

### 目标文件拆分形态示意

```text
data/<station_id>/
├── anchors.json         # 纯 CDM_UNS 主锚点：ManufacturingRole、PhysicalAsset、DataPointDefinition、PointBinding（白名单封口）
├── assumptions.json     # 未获上游工单冻结前的仿真假设参数（如 conceptualTolerance），强制 candidate_not_approved
└── views/
    ├── vc_3d.json       # VC 三维与机构视图：仅含 targetRef + vcRole / vcCatalogAsset / substitutionType / 位姿边界
    ├── io_uns.json      # 信号与故障注入视图：仅含 targetRef + PackML 映射 / 故障触发边界
    └── des_sim.json     # 离散事件仿真视图（随 DEC-F02 启用）：仅含 targetRef + 时间闭包边界 / 缓冲与资源参数
```

---

## 3. 5 条原则如何逐条写入 `core/validator.py`（核心技术机制）

`Facility` 采用双模块协作校验（`core/cdm_uns_bridge.py` 只读桥接 `C:\AI\CDM_UNS`，`core/validator.py` 执行本地规则与缺口防护）。将 5 条原则写入校验器时，有一个关键的 JSON Schema 技术细节必须先纠正：

> **重要修正：`allOf` 结构下不能直接简单写 `additionalProperties: false`**  
> 实查 `C:\AI\CDM_UNS\profiles\schemas\objects\PhysicalAsset.schema.json`，核心对象 Schema 采用 JSON Schema Draft 2020-12 的 `allOf: [ { "$ref": "common/metadata.schema.json#/$defs/BaseEntity" }, { "properties": {...} } ]` 组合写法。如果在第二个子分支里直接加 `"additionalProperties": false`，校验器会把继承自 `BaseEntity` 的 `id`、`revision`、`dataOrigin` 等公共字段全部误判为“多余字段”而报错。  
> **正确写法只有两种**（在不修改只读上游 Schema 文件的前提下）：
> 1. **在 `cdm_uns_bridge.py` 衍生内存副本时使用 Draft 2020-12 关键字 `"unevaluatedProperties": false`**（放在与 `allOf` 同级的顶层对象上，它会同时放行 `BaseEntity` 与专有属性分支已评估的键，只拦截两分支均未声明的夹带键）；
> 2. **在 Python 中计算键白名单并集**：从上游 Schema 抽取 `BaseEntity.properties ∪ <Kind>.allOf[1].properties` 作为 `allowed_keys`，在 `validator.py` 直接检查 `extra = set(obj.keys()) - allowed_keys`。该方式不依赖运行时改写 Schema，报错提示最直观，建议与 `unevaluatedProperties` 配合或优先使用。

下表先给出 5 条原则在 `core/validator.py` 与 `core/cdm_uns_bridge.py` 中的函数落点与拦截条件对照：

| 对应原则 | `validator.py` / `cdm_uns_bridge.py` 落点 | 核心校验逻辑 | 违规拦截输出示例 |
| :--- | :--- | :--- | :--- |
| **原则 1：主对象白名单封口** | `cdm_uns_bridge.py`：`get_object_allowed_keys(kind)`<br>`validator.py`：`validate_anchor_object_whitelist()` | 从只读 `CDM_UNS` Schema 读取 `BaseEntity` 与对象分支属性并集，对 `anchors.json` 中每个对象检查 `set(obj) - allowed_keys`；同时用 Draft 2020-12 `unevaluatedProperties: false` 校验 | `anchors.physicalAssets[0]: 禁止混入未在 PhysicalAsset.schema.json 声明的字段 ['vcCatalogAsset', 'vcRole', 'substitutionType']` |
| **原则 2：外挂视图单向引用** | `validator.py`：`validate_domain_view_refs(view_doc, anchor_index)` | 校验 `viewDomain` 属于 `{"vc_3d", "io_uns", "des_sim"}`；调用 `validate_via_cdm_uns_identity(item["targetRef"])` 检查 `kind + id + revision`；断言该三元组存在于 `anchors.json` 已登记索引集合 | `views/vc_3d.json[0].targetRef: 引用的 ('PhysicalAsset', 'asset-nutrunner-99', 'rev-001') 未在 anchors.json 登记` |
| **原则 3：权威属性单一落脚点** | `validator.py`：`validate_single_authority_ownership()` | 维护静态归属表 `AUTHORITY_KEY_OWNER`（如 `engineeringUnit -> DataPointDefinition`、`calibrationStatus -> PhysicalAsset`、`protocolAddress -> PointBinding`、`lowerLimit/upperLimit -> ProcessStandard/assumptions`），递归扫描非归属对象与所有专业视图；同时强制 `assumptions.json` 含 `authorityStatus == "candidate_not_approved"` | `anchors.dataPoints[0].conceptualTolerance: 禁止在 DataPointDefinition 夹带公差字段，请移入 assumptions.json` |
| **原则 4：双向禁区扫描** | `validator.py`：`scan_cross_domain_leakage()` | **正向禁区**：锚点对象禁止出现 `("vc", "simio", "plc", "cad", "eplan", "conceptual")` 前缀键；**反向禁区**：每类 `viewDomain` 只允许自身声明的白名单字段或白名单前缀，禁止跨专业键混入 | `views/des_sim.json[0]: 仿真视图禁止夹带 VC 三维键 'vcCatalogAsset'` |
| **原则 5：回执分视图哈希** | `validator.py`：`validate_receipt()`（升级现有函数） | 保留现有 `*Sha256` 64 位十六进制正则校验，当存在 `artifacts.inputHashes` 时校验必须区分 `anchorSha256` 与对应视图哈希（如 `vcViewSha256`），并与磁盘真实文件 SHA-256 核对 | `receipt.artifacts.inputHashes: 缺少 anchorSha256 或与 anchors.json 实算摘要不一致` |

### `core/validator.py` 关键校验骨架（供后续重构直接参考）

以下示意代码展示如何不改动 `C:\AI\CDM_UNS` 上游文件，在 `Facility` 侧把前 4 条原则做成零妥协的自动红灯门禁：

```python
ANCHOR_FORBIDDEN_KEY_PREFIXES = ("vc", "simio", "plc", "cad", "eplan", "conceptual")

AUTHORITY_KEY_OWNER = {
    "engineeringUnit": "DataPointDefinition",
    "calibrationStatus": "PhysicalAsset",
    "calibrationValidUntil": "PhysicalAsset",
    "protocolAddress": "PointBinding",
    "lowerLimit": "assumptions",
    "upperLimit": "assumptions",
    "targetValue": "assumptions",
}

VIEW_ALLOWED_KEYS = {
    "vc_3d": {"targetRef", "vcRole", "vcCatalogAsset", "substitutionType", "resetPose", "frameMap"},
    "io_uns": {"targetRef", "signalBindings", "faultModes", "packmlStates"},
    "des_sim": {"targetRef", "timeClosureBoundary", "bufferCapacity", "mtbfSec", "mttrSec"},
}


def check_anchor_and_view_isolation(
    anchors: dict[str, list[dict]],
    domain_views: dict[str, list[dict]],
    allowed_keys_by_kind: dict[str, set[str]],
) -> ValidationResult:
    res = ValidationResult()
    anchor_index: set[tuple[str, str, str]] = set()

    # 1 + 3 + 4：锚点层白名单封口 + 禁用工具前缀 + 权威键越界拦截
    for section, items in anchors.items():
        for idx, obj in enumerate(items):
            kind = obj.get("kind", "")
            allowed = allowed_keys_by_kind.get(kind, set())
            extra = sorted(set(obj.keys()) - allowed)
            if extra:
                res.add_error(f"anchors.{section}[{idx}]: 违反主对象白名单封口，含未声明字段 {extra}")
            for k in obj:
                if k.startswith(ANCHOR_FORBIDDEN_KEY_PREFIXES):
                    res.add_error(f"anchors.{section}[{idx}].{k}: 主锚点禁止夹带工具/假设前缀字段")
                owner = AUTHORITY_KEY_OWNER.get(k)
                if owner and owner != kind:
                    res.add_error(f"anchors.{section}[{idx}].{k}: 权威属性应归属 {owner}，禁止在 {kind} 复制")
            if all(obj.get(x) for x in ("kind", "id", "revision")):
                anchor_index.add((obj["kind"], obj["id"], obj["revision"]))

    # 2 + 3 + 4：外挂视图单向锚点检查 + 领域键隔离
    for domain, entries in domain_views.items():
        allowed_view_keys = VIEW_ALLOWED_KEYS.get(domain, set())
        for idx, entry in enumerate(entries):
            ref = entry.get("targetRef") or {}
            triple = (ref.get("kind"), ref.get("id"), ref.get("revision"))
            if triple not in anchor_index:
                res.add_error(f"views.{domain}[{idx}].targetRef: 引用了不存在的锚点 {triple}")
            for k in entry:
                if k in AUTHORITY_KEY_OWNER:
                    res.add_error(f"views.{domain}[{idx}].{k}: 专业视图禁止重定义上游权威属性")
                if k not in allowed_view_keys:
                    res.add_error(f"views.{domain}[{idx}].{k}: 不属于 {domain} 允许的外挂字段集合")
    return res
```

---

## 4. `Facility/GEMINI.md` 与 `core/validator.py` 的分工及启用时机

- **职责分工**：
  - `Facility/GEMINI.md`（规则文档层）：写入“**先查再放，禁止混写**”的研发纪律（新建字段前必须先判断属于主锚点、哪一个专业外挂视图，还是待确权假设），约定文件目录结构与启用触发条件。
  - `core/validator.py` + `core/cdm_uns_bridge.py`（程序硬门禁层）：把上述 5 条变成每次运行 V1/V2 校验和 CI 检查的必过断言，并同步写进负例单元测试（故意在 `PhysicalAsset` 塞入 `vcCatalogAsset`、在 `DataPointDefinition` 塞入 `conceptualTolerance`、或在 `des_sim` 视图塞入 VC 字段，全部必须报错拦截）。
- **建议落地时机**：当前 `Facility` Phase 1 单工位试点已通过 V1–V5 验收且 `DEC-F02`（Simio 联算）处于暂缓状态，暂不为了重构去破坏已归档模型哈希；建议在满足以下任一条件时作为正式重构前置动作上线：
  1. 重启 `DEC-F02`，正式接入 Simio 或第二套仿真工具；
  2. 试点扩展至 2 个以上工位或整条产线；
  3. 需要直接读取多供应商分别提供的布局表、I/O 表与工艺表做自动化冲突核查。
