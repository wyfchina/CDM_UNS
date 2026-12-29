"""连接器注册、映射治理、同步批次与外部调用执行。

PC-3 起，本模块承担四类可执行语义：
1. 数据集按 connector_id + source_record_id + source_version 幂等接收，
   并保存同步批次、接收时间与增量游标；
2. 外部调用按错误类别区分可重试性，使用指数退避与最大总耗时约束，
   写操作在结果不明确时进入 NEEDS_RECONCILIATION，等待人工对账；
3. 映射保存/确认时校验连接器、源字段、目标字段与转换规则并写审计，
   确认后的映射驱动只读候选生成；候选提升遵守权威归属矩阵与 T06 治理规则；
4. 接入即分析输出带来源数量与识别依据的只读候选，覆盖嵌套对象与关系边，
   明确不写入正式事实，也不宣称完整 Ontology 分析。
"""

from __future__ import annotations

import copy
import hashlib
import inspect
import json
import re
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

from control_plane.assembly import AssemblyEngine, AssemblyPromoteError
from control_plane.authorization import authorize_action
from core.business_rules import (
    validate_business_code_value,
    validate_tolerance_specs,
    validate_work_order_business_rules,
)
from core.errors import (
    E_ASSEMBLY_COMPUTED_CYCLE_DETECTED,
    E_ASSEMBLY_COMPUTED_FIELD_READONLY,
    E_ASSEMBLY_INCOMPLETE,
    E_BUSINESS_CODE_INVALID,
    E_COND_CUSTOM_SCRIPT_FORBIDDEN,
    E_CONFIG_INVALID,
    E_GOV_ORIGIN_OVERRIDE_FORBIDDEN,
)
from core.governance import AuthorityStatus, DataOrigin, validate_governance
from core.identity import compare_revisions, validate_identity
from core.report import ValidationReport
from ledger.audit import write_audit_record

_ALLOWED_ASSEMBLY_MODES = frozenset({"single_source", "multi_source_disjoint"})
_ALLOWED_WRITE_MODES = frozenset({"inbound_contribution", "controlled_action_only"})
_ALLOWED_SOURCE_VERSION_FORMATS = frozenset({"integer", "rev_dash", "v_prefix"})
_ALLOWED_MERGE_STRATEGIES = frozenset(
    {
        "SINGLE_AUTHORITY_ONLY",
        "DISJOINT_FIELD_MERGE",
        "CONTROLLED_ACTION_APPEND",
        "CONFLICT_QUARANTINE",
    }
)
_ALLOWED_COMPUTED_STORAGE_TARGETS = frozenset({"core_schema_field", "revision_computed_extension"})
_BASE_ENTITY_METADATA_FIELDS = frozenset(
    {
        "kind",
        "id",
        "revision",
        "dataOrigin",
        "authorityStatus",
        "sourceSystem",
        "sourceRecordId",
        "occurredAt",
        "receivedAt",
        "recordedAt",
        "temporalGroup",
        "standardMapping",
    }
)
_PLATFORM_CONTROLLED_STATE_FIELDS = frozenset(
    {"orderStatus", "receivedBy", "receivedAt", "lifecycleState", "executionState", "decision", "ncrStatus"}
)
_BUILTIN_COMPUTED_OPERATORS: dict[str, dict[str, Any]] = {
    "array_length": {"params": {}, "minInputs": 1, "maxInputs": 1},
    "distinct_extract": {
        "params": {"itemField": {"required": True, "type": str}, "sort": {"type": bool}},
        "minInputs": 1,
        "maxInputs": 1,
    },
    "canonical_sha256": {"params": {}, "minInputs": 1, "maxInputs": 1},
    "add": {"params": {"roundDigits": {"type": int}}, "minInputs": 2, "maxInputs": None},
    "sub": {"params": {"roundDigits": {"type": int}}, "minInputs": 2, "maxInputs": None},
    "mul": {"params": {"roundDigits": {"type": int}}, "minInputs": 2, "maxInputs": None},
    "safe_ratio": {
        "params": {"roundDigits": {"type": int}, "zeroPolicy": {"type": str, "enum": ("error", "null")}},
        "minInputs": 2,
        "maxInputs": 2,
    },
    "duration_sec": {"params": {}, "minInputs": 2, "maxInputs": 2},
    "template_concat": {"params": {"template": {"required": True, "type": str}}, "minInputs": 1, "maxInputs": None},
}
_TEMPLATE_PLACEHOLDER_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
_TEMPLATE_ALLOWED_RE = re.compile(r"^(?:[^{}()\[\]=+*/;`$]|\{[A-Za-z_][A-Za-z0-9_]*\})*$")
_ALLOWED_STANDARD_MAPPING_TYPES = frozenset({"direct", "profile_subset", "enterprise_extension"})
_SC_CDM_CORE_ANCHORS_DIR = (
    Path(__file__).resolve().parents[1] / "packages" / "sc_cdm_core" / "schemas" / "anchors"
)


def _resolve_schema_path(kind: str, schemas_root: Path) -> Path | None:
    """解析对象 Schema：优先 profiles/schemas/objects，缺失时回退 sc_cdm_core anchors。"""
    object_schema = schemas_root / "objects" / f"{kind}.schema.json"
    if object_schema.exists():
        return object_schema
    anchor_schema = _SC_CDM_CORE_ANCHORS_DIR / f"{kind}.schema.json"
    if anchor_schema.exists():
        return anchor_schema
    return None


def _core_schema_facts(kind: str, schemas_root: Path) -> tuple[set[str], set[str]] | None:
    """读取核心对象 Schema 顶层及 allOf 分支的 required/properties（不递归进入属性子结构）。

    双源解析：优先 ``profiles/schemas/objects/{kind}.schema.json``，缺失时回退至
    ``packages/sc_cdm_core/schemas/anchors/{kind}.schema.json``。
    """
    schema_path = _resolve_schema_path(kind, schemas_root)
    if schema_path is None:
        return None
    try:
        doc = json.loads(schema_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    required: set[str] = set()
    properties: set[str] = set()

    def collect(node: Any) -> None:
        if not isinstance(node, dict):
            return
        raw_req = node.get("required")
        if isinstance(raw_req, list):
            required.update(item for item in raw_req if isinstance(item, str))
        raw_props = node.get("properties")
        if isinstance(raw_props, dict):
            properties.update(key for key in raw_props if isinstance(key, str))
        for sub in node.get("allOf") or []:
            collect(sub)

    collect(doc)
    return required, properties


def validate_authority_matrix(
    matrix: dict[str, Any],
    *,
    schemas_root: str | Path | None = None,
) -> ValidationReport:
    """v0.6 §2.2 权威矩阵 12 条加载期静态强校验；返回 ValidationReport。"""
    report = ValidationReport()
    if not isinstance(matrix, dict):
        report.add_error(E_CONFIG_INVALID, "权威归属矩阵必须为 JSON 对象", path="$")
        return report
    root = Path(schemas_root) if schemas_root is not None else (
        Path(__file__).resolve().parents[1] / "profiles" / "schemas"
    )
    systems = matrix.get("systems") if isinstance(matrix.get("systems"), dict) else {}
    authorities = matrix.get("objectAuthorities") if isinstance(matrix.get("objectAuthorities"), dict) else {}

    for kind, authority in authorities.items():
        if not isinstance(authority, dict):
            continue
        assembly = authority.get("assembly")
        if assembly is None:
            continue
        base_path = f"$.objectAuthorities.{kind}.assembly"
        if not isinstance(assembly, dict):
            report.add_error(E_CONFIG_INVALID, "assembly 必须为对象", path=base_path)
            continue

        mode = assembly.get("mode", "single_source")
        if mode not in _ALLOWED_ASSEMBLY_MODES:
            report.add_error(E_CONFIG_INVALID, f"不支持的拼装模式: {mode!r}", path=f"{base_path}.mode")

        merge_strategy = assembly.get("mergeStrategy")
        if mode == "multi_source_disjoint" and merge_strategy is None:
            report.add_error(E_CONFIG_INVALID, "multi_source_disjoint 必须声明 mergeStrategy", path=f"{base_path}.mergeStrategy")
        if merge_strategy is not None and merge_strategy not in _ALLOWED_MERGE_STRATEGIES:
            report.add_error(E_CONFIG_INVALID, f"不支持的合并策略: {merge_strategy!r}", path=f"{base_path}.mergeStrategy")

        standard_mapping = assembly.get("standardMapping")
        if standard_mapping is not None:
            mapping_path = f"{base_path}.standardMapping"
            if not isinstance(standard_mapping, dict):
                report.add_error(E_CONFIG_INVALID, "standardMapping 必须为对象", path=mapping_path)
            else:
                for field_name in ("sourceStandard", "standardEntity", "mappingType"):
                    value = standard_mapping.get(field_name)
                    if not isinstance(value, str) or not value.strip():
                        report.add_error(
                            E_CONFIG_INVALID,
                            f"standardMapping.{field_name} 必须为非空字符串",
                            path=f"{mapping_path}.{field_name}",
                        )
                mapping_type = standard_mapping.get("mappingType")
                if isinstance(mapping_type, str) and mapping_type and mapping_type not in _ALLOWED_STANDARD_MAPPING_TYPES:
                    report.add_error(
                        E_CONFIG_INVALID,
                        f"不支持的 standardMapping.mappingType: {mapping_type!r}",
                        path=f"{mapping_path}.mappingType",
                    )

        field_sources = authority.get("fieldSources") if isinstance(authority.get("fieldSources"), dict) else {}
        groups = assembly.get("fieldGroups")
        if groups is None:
            groups = {}
        if not isinstance(groups, dict):
            report.add_error(E_CONFIG_INVALID, "fieldGroups 必须为对象", path=f"{base_path}.fieldGroups")
            groups = {}

        all_group_fields: dict[str, str] = {}
        inbound_fields: set[str] = set()
        controlled_fields: set[str] = set()
        required_union: set[str] = set()

        for group_id, group in groups.items():
            group_path = f"{base_path}.fieldGroups.{group_id}"
            if not isinstance(group, dict):
                report.add_error(E_CONFIG_INVALID, "字段组定义必须为对象", path=group_path)
                continue
            owner = group.get("ownerSystem")
            if not isinstance(owner, str) or owner not in systems:
                report.add_error(E_CONFIG_INVALID, f"字段组 ownerSystem 未在 systems 中声明: {owner!r}", path=f"{group_path}.ownerSystem")
            write_mode = group.get("writeMode")
            if write_mode not in _ALLOWED_WRITE_MODES:
                report.add_error(E_CONFIG_INVALID, f"不支持的字段组 writeMode: {write_mode!r}", path=f"{group_path}.writeMode")
            if write_mode == "inbound_contribution":
                fmt = group.get("sourceVersionFormat", "integer")
                if fmt not in _ALLOWED_SOURCE_VERSION_FORMATS:
                    report.add_error(E_CONFIG_INVALID, f"不支持的 sourceVersionFormat: {fmt!r}", path=f"{group_path}.sourceVersionFormat")
            req_fields = group.get("requiredFields", [])
            opt_fields = group.get("optionalFields", [])
            if not isinstance(req_fields, list) or not isinstance(opt_fields, list):
                report.add_error(E_CONFIG_INVALID, "requiredFields/optionalFields 必须为数组", path=group_path)
                req_fields, opt_fields = [], []
            seen_in_group: set[str] = set()
            for raw_field in req_fields + opt_fields:
                if not isinstance(raw_field, str) or not raw_field.strip():
                    report.add_error(E_CONFIG_INVALID, f"字段组字段名非法: {raw_field!r}", path=group_path)
                    continue
                field = raw_field
                if field in seen_in_group:
                    report.add_error(E_CONFIG_INVALID, f"同一字段在组内重复出现: {field}", path=group_path)
                    continue
                seen_in_group.add(field)
                if field == "sourceVersion":
                    report.add_error(E_CONFIG_INVALID, "sourceVersion 只能作为片段版本元数据，禁止列入字段组业务字段", path=group_path)
                    continue
                if field in all_group_fields:
                    report.add_error(
                        E_CONFIG_INVALID,
                        f"字段 {field} 同时归属多个字段组: {all_group_fields[field]} 与 {group_id}",
                        path=group_path,
                    )
                    continue
                all_group_fields[field] = group_id
                source = field_sources.get(field)
                if not isinstance(source, dict):
                    report.add_error(E_CONFIG_INVALID, f"字段组字段 {field} 未在 fieldSources 中声明", path=group_path)
                    continue
                if write_mode == "inbound_contribution":
                    inbound_fields.add(field)
                    if source.get("system") != owner:
                        report.add_error(
                            E_CONFIG_INVALID,
                            f"入站字段 {field} 的 fieldSources.system={source.get('system')!r} 与字段组 ownerSystem={owner!r} 不一致",
                            path=group_path,
                        )
                elif write_mode == "controlled_action_only":
                    controlled_fields.add(field)
            if write_mode == "inbound_contribution" and group.get("requiredForPromotion") is True:
                required_union.update(item for item in req_fields if isinstance(item, str))

        defaults = assembly.get("initialControlledDefaults")
        if defaults is None:
            defaults = {}
        if not isinstance(defaults, dict):
            report.add_error(E_CONFIG_INVALID, "initialControlledDefaults 必须为对象", path=f"{base_path}.initialControlledDefaults")
            defaults = {}
        for key in defaults:
            if key in inbound_fields:
                report.add_error(
                    E_CONFIG_INVALID,
                    f"initialControlledDefaults 禁止覆盖入站权威字段: {key}",
                    path=f"{base_path}.initialControlledDefaults.{key}",
                )
            elif key not in controlled_fields and key not in _PLATFORM_CONTROLLED_STATE_FIELDS:
                report.add_error(
                    E_CONFIG_INVALID,
                    f"initialControlledDefaults 字段 {key} 不属于 controlled_action_only 组或平台受控状态字段",
                    path=f"{base_path}.initialControlledDefaults.{key}",
                )

        computed = assembly.get("computedFields")
        if computed is None:
            computed = {}
        if not isinstance(computed, dict):
            report.add_error(E_CONFIG_INVALID, "computedFields 必须为对象", path=f"{base_path}.computedFields")
            computed = {}
        for field_name in computed:
            if field_name in all_group_fields:
                report.add_error(
                    E_CONFIG_INVALID,
                    f"计算字段 {field_name} 与字段组字段重叠",
                    path=f"{base_path}.computedFields.{field_name}",
                )

        schema_facts = _core_schema_facts(kind, root)
        if schema_facts is None:
            report.add_error(E_CONFIG_INVALID, f"未找到对象 {kind} 的核心 Schema", path=base_path)
            schema_required: set[str] = set()
            schema_properties: set[str] = set()
        else:
            schema_required, schema_properties = schema_facts

        core_computed_fields: set[str] = set()
        computed_names = set(computed.keys())
        for field_name, spec in computed.items():
            spec_path = f"{base_path}.computedFields.{field_name}"
            if not isinstance(spec, dict):
                report.add_error(E_CONFIG_INVALID, "计算字段定义必须为对象", path=spec_path)
                continue
            storage_target = spec.get("storageTarget")
            if storage_target not in _ALLOWED_COMPUTED_STORAGE_TARGETS:
                report.add_error(E_CONFIG_INVALID, f"不支持的 storageTarget: {storage_target!r}", path=f"{spec_path}.storageTarget")
            elif storage_target == "core_schema_field":
                if field_name not in schema_properties:
                    report.add_error(
                        E_CONFIG_INVALID,
                        f"storageTarget=core_schema_field 的字段 {field_name} 未在核心 Schema properties 中声明",
                        path=f"{spec_path}.storageTarget",
                    )
                else:
                    core_computed_fields.add(field_name)
            inputs = spec.get("inputs")
            if not isinstance(inputs, list) or not inputs or not all(isinstance(i, str) for i in inputs):
                report.add_error(E_CONFIG_INVALID, "computedField.inputs 必须为非空字符串数组", path=f"{spec_path}.inputs")
                inputs = []
            for input_name in inputs:
                if input_name not in all_group_fields and input_name not in computed_names:
                    report.add_error(E_CONFIG_INVALID, f"计算字段引用未声明输入: {input_name}", path=f"{spec_path}.inputs")
            op = spec.get("operator")
            if not isinstance(op, str) or op not in _BUILTIN_COMPUTED_OPERATORS:
                if isinstance(op, str) and op and op.strip() == op and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", op):
                    code = E_CONFIG_INVALID
                else:
                    code = E_COND_CUSTOM_SCRIPT_FORBIDDEN
                report.add_error(code, f"计算字段算子不在内置白名单或疑似脚本表达式: {op!r}", path=f"{spec_path}.operator")
                continue
            op_meta = _BUILTIN_COMPUTED_OPERATORS[op]
            if len(inputs) < op_meta["minInputs"] or (op_meta["maxInputs"] is not None and len(inputs) > op_meta["maxInputs"]):
                report.add_error(
                    E_CONFIG_INVALID,
                    f"算子 {op} 的 inputs 数量不合法: {len(inputs)}",
                    path=f"{spec_path}.inputs",
                )
            params = spec.get("params")
            if params is None:
                params = {}
            if not isinstance(params, dict):
                report.add_error(E_CONFIG_INVALID, "算子 params 必须为对象", path=f"{spec_path}.params")
                params = {}
            allowed_params = op_meta["params"]
            for param_key in params:
                if param_key not in allowed_params:
                    report.add_error(E_CONFIG_INVALID, f"算子 {op} 不支持参数 {param_key}", path=f"{spec_path}.params.{param_key}")
            for param_key, param_meta in allowed_params.items():
                if param_key not in params:
                    if param_meta.get("required"):
                        report.add_error(E_CONFIG_INVALID, f"算子 {op} 缺少必填参数 {param_key}", path=f"{spec_path}.params")
                    continue
                value = params[param_key]
                expected_type = param_meta["type"]
                valid = isinstance(value, expected_type) and not (expected_type is int and isinstance(value, bool))
                if expected_type is int and valid and value < 0:
                    valid = False
                if valid and "enum" in param_meta and value not in param_meta["enum"]:
                    valid = False
                if not valid:
                    report.add_error(E_CONFIG_INVALID, f"算子 {op} 参数 {param_key} 取值非法", path=f"{spec_path}.params.{param_key}")
            if op == "template_concat" and isinstance(params.get("template"), str):
                template = params["template"]
                if not _TEMPLATE_ALLOWED_RE.match(template):
                    report.add_error(
                        E_COND_CUSTOM_SCRIPT_FORBIDDEN,
                        "template_concat 仅允许简单 {field} 占位符，禁止表达式求值",
                        path=f"{spec_path}.params.template",
                    )
                else:
                    for placeholder in _TEMPLATE_PLACEHOLDER_RE.findall(template):
                        if placeholder not in inputs:
                            report.add_error(E_CONFIG_INVALID, f"template_concat 占位符 {placeholder} 未在 inputs 中声明", path=f"{spec_path}.params.template")

        if mode == "multi_source_disjoint":
            domain_required = schema_required - _BASE_ENTITY_METADATA_FIELDS
            covered = set(required_union) | set(defaults.keys()) | core_computed_fields
            missing = sorted(domain_required - covered)
            if missing:
                report.add_error(
                    E_CONFIG_INVALID,
                    f"必需字段组 + 受控初值 + 核心存储计算字段未覆盖 Schema 领域必填项: {missing}",
                    path=base_path,
                )

        # 计算依赖 DAG 无环校验
        state: dict[str, int] = {}

        def visit(node: str, trail: list[str]) -> None:
            if node in state:
                if state[node] == 1:
                    cycle = trail[trail.index(node):] + [node] if node in trail else trail + [node]
                    report.add_error(
                        E_ASSEMBLY_COMPUTED_CYCLE_DETECTED,
                        f"computedFields 存在循环依赖: {' -> '.join(cycle)}",
                        path=f"{base_path}.computedFields",
                    )
                return
            state[node] = 1
            spec = computed.get(node)
            if isinstance(spec, dict) and isinstance(spec.get("inputs"), list):
                for dep in spec["inputs"]:
                    if isinstance(dep, str) and dep in computed_names:
                        visit(dep, trail + [node])
            state[node] = 2

        for node in sorted(computed_names):
            visit(node, [])

    return report


class AuthorityMatrixValidationError(ValueError):
    """权威归属矩阵静态校验失败。"""

    def __init__(self, report: ValidationReport) -> None:
        self.report = report
        detail = "; ".join(f"{issue.code}: {issue.message}" for issue in report.issues)
        super().__init__(f"权威归属矩阵静态校验失败: {detail}")

DEFAULT_RETRY_POLICY: dict[str, float] = {
    "baseDelaySec": 0.05,
    "maxDelaySec": 0.2,
    "maxElapsedSec": 2.0,
}

# 模拟器 / PC-2 契约错误码到控制面错误类别的统一映射。
ERROR_CATEGORY_BY_CODE: dict[str, str] = {
    "E_AUTH_MISSING": "AUTHENTICATION",
    "E_AUTH_EXPIRED": "AUTHENTICATION",
    "E_FORBIDDEN": "AUTHORIZATION",
    "E_VALIDATION": "VALIDATION",
    "E_NOT_FOUND": "BUSINESS_REJECTED",
    "E_BUSINESS_REJECTED": "BUSINESS_REJECTED",
    "E_IDEMPOTENCY_CONFLICT": "BUSINESS_REJECTED",
    "E_TRANSIENT": "TRANSIENT_ERROR",
    "E_TIMEOUT": "TIMEOUT",
    "E_NOT_IMPLEMENTED": "NOT_IMPLEMENTED",
    "E_AUTHORITY_VIOLATION": "AUTHORITY_VIOLATION",
    "E_MAPPING_VALIDATION": "VALIDATION",
}

_NON_RETRYABLE_CATEGORIES = frozenset(
    {
        "AUTHENTICATION",
        "AUTHORIZATION",
        "VALIDATION",
        "BUSINESS_REJECTED",
        "NOT_IMPLEMENTED",
        "AUTHORITY_VIOLATION",
    }
)
_AMBIGUOUS_WRITE_CATEGORIES = frozenset({"TIMEOUT", "TRANSIENT_ERROR"})

_HTTP_STATUS_TO_CODE: dict[int, str] = {
    400: "E_VALIDATION",
    401: "E_AUTH_EXPIRED",
    403: "E_FORBIDDEN",
    404: "E_NOT_FOUND",
    409: "E_BUSINESS_REJECTED",
    422: "E_VALIDATION",
    429: "E_TRANSIENT",
    500: "E_TRANSIENT",
    502: "E_TRANSIENT",
    503: "E_TRANSIENT",
    504: "E_TIMEOUT",
}

SUPPORTED_TRANSFORMS: dict[str, tuple[type, ...]] = {
    "trim": (bool,),
    "uppercase": (bool,),
    "lowercase": (bool,),
    "number": (bool,),
    "integer": (bool,),
    "boolean": (bool,),
    "required": (bool,),
    "default": (str, int, float, bool),
    "prefix": (str,),
    "suffix": (str,),
    "replace": (dict, list),
}

_NUMERIC_FIELDS = frozenset(
    {
        "targetQuantity",
        "quantity",
        "consumedQuantity",
        "sampleSize",
        "sampleCount",
        "defectCount",
        "sequenceNo",
        "sequence",
        "versionNumber",
        "nominalValue",
        "upperLimit",
        "lowerLimit",
        "measuredValue",
    }
)
_STRING_FIELDS = frozenset(
    {
        "workOrderCode",
        "productCode",
        "productSn",
        "lotNumber",
        "assignedRoleId",
        "roleCode",
        "orderStatus",
        "status",
        "operationCode",
        "routeCode",
        "bopRouteId",
        "inspectionId",
        "gateReleaseId",
        "ncrId",
        "receivedBy",
        "receivedAt",
        "sourceVersion",
        "materialCode",
        "unit",
        "uom",
        "owner",
    }
)
_DATE_FIELDS = frozenset({"receivedAt", "occurredAt", "recordedAt", "plannedStartAt", "plannedEndAt", "completedAt"})
_BUSINESS_CODE_FIELDS = frozenset(
    {
        "id",
        "workOrderCode",
        "productCode",
        "productSn",
        "lotNumber",
        "materialCode",
        "routeCode",
        "operationCode",
        "executionCode",
        "roleCode",
        "assetSerialNumber",
        "ncrNumber",
        "gateCode",
    }
)

# 目标对象主键字段及可回退的载荷主键字段。
_PRIMARY_ID_FIELDS: dict[str, tuple[str, ...]] = {
    "WorkOrder": ("workOrderId", "workOrderCode"),
    "ProductSN": ("productSnId", "productSn"),
    "OperationExecution": ("executionCode", "executionId"),
    "MaterialLot": ("materialLotId", "lotNumber"),
    "InspectionRecord": ("inspectionId",),
    "QualityGateRelease": ("gateReleaseId",),
    "Nonconformance": ("ncrId", "nonconformanceId"),
    "ProcessParameterRecord": ("recordId", "parameterRecordId"),
}

# 嵌套分析可识别的对象类型。
_ANALYSIS_KINDS: dict[str, tuple[str, ...]] = {
    **_PRIMARY_ID_FIELDS,
    "BOPRoute": ("routeId", "bopRouteId"),
    "OperationDefinition": ("operationDefId", "operationDefinitionId"),
    "ManufacturingRole": ("roleId", "roleCode"),
}

_REFERENCE_FIELD_TO_KIND: dict[str, str] = {
    "workOrderId": "WorkOrder",
    "workOrderRef": "WorkOrder",
    "productSn": "ProductSN",
    "productSnId": "ProductSN",
    "productUnitRef": "ProductSN",
    "executionCode": "OperationExecution",
    "executionId": "OperationExecution",
    "executionRef": "OperationExecution",
    "materialLotId": "MaterialLot",
    "materialLotRef": "MaterialLot",
    "inspectionId": "InspectionRecord",
    "inspectionRef": "InspectionRecord",
    "gateReleaseId": "QualityGateRelease",
    "gateReleaseRef": "QualityGateRelease",
    "ncrId": "Nonconformance",
    "ncrRef": "Nonconformance",
    "bopRouteId": "BOPRoute",
    "bopRouteRef": "BOPRoute",
    "routeId": "BOPRoute",
    "operationDefId": "OperationDefinition",
    "operationDefinitionRef": "OperationDefinition",
    "roleId": "ManufacturingRole",
    "assignedRoleId": "ManufacturingRole",
    "roleRef": "ManufacturingRole",
}

_REF_ONLY_KEYS = frozenset({"kind", "id", "revision", "mappingRef", "externalVersion"})
_CANDIDATE_META_KEYS = frozenset(
    {
        "kind",
        "id",
        "revision",
        "dataOrigin",
        "authorityStatus",
        "temporalGroup",
        "source",
        "sourceSystem",
        "sourceRecordId",
        "sourceVersion",
        "occurredAt",
        "receivedAt",
        "recordedAt",
        "mappingRef",
        "connectorId",
        "mappingVersion",
        "candidateStatus",
        "sourceLocation",
        "originDowngraded",
    }
)


def _utc_now() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _json_loads(value: str | None, default: Any = None) -> Any:
    if value is None or value == "":
        return default
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def _mask_secrets(payload: dict[str, Any]) -> dict[str, Any]:
    """避免凭据字段出现在数据集、请求快照与错误详情中。"""
    secret_markers = ("secret", "password", "token", "apikey", "api_key", "authorization", "credential")
    masked: dict[str, Any] = {}
    for key, value in payload.items():
        lower = str(key).lower()
        if any(marker in lower for marker in secret_markers):
            masked[key] = "***"
        elif isinstance(value, dict):
            masked[key] = _mask_secrets(value)
        else:
            masked[key] = value
    return masked


def _operation_kind(operation: str) -> str:
    normalized = str(operation or "").strip().lower()
    write_prefixes = (
        "write", "create", "update", "delete", "adopt", "confirm", "start",
        "consume", "dispose", "approve", "request", "revoke", "rollback", "apply",
    )
    if normalized.startswith(write_prefixes):
        return "write"
    return "read"


@dataclass
class ErrorClassification:
    code: str
    category: str
    message: str
    retryable: bool
    ambiguous: bool = False
    http_status: int | None = None
    details: Any = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class IntegrationCallError(Exception):
    """带有可分类错误语义的外部调用异常。"""

    def __init__(
        self,
        message: str,
        *,
        code: str = "E_TRANSIENT",
        category: str | None = None,
        retryable: bool | None = None,
        ambiguous: bool = False,
        http_status: int | None = None,
        details: Any = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.category = category or ERROR_CATEGORY_BY_CODE.get(code, "TRANSIENT_ERROR")
        self.message = message
        self.retryable = retryable if retryable is not None else self.category not in _NON_RETRYABLE_CATEGORIES
        self.ambiguous = ambiguous
        self.http_status = http_status
        self.details = details

    def classification(self, *, operation_kind: str = "read") -> ErrorClassification:
        ambiguous = self.ambiguous
        retryable = self.retryable
        if self.category == "TIMEOUT":
            ambiguous = True
            if operation_kind == "write":
                retryable = False
        if self.category == "TRANSIENT_ERROR" and operation_kind == "write" and ambiguous:
            retryable = False
        if self.category in _NON_RETRYABLE_CATEGORIES:
            retryable = False
        return ErrorClassification(
            code=self.code,
            category=self.category,
            message=self.message,
            retryable=retryable,
            ambiguous=ambiguous,
            http_status=self.http_status,
            details=self.details,
        )


def _classify_external_error(exc: Exception, *, operation_kind: str = "read") -> ErrorClassification:
    """将外部异常映射为认证/授权、校验、业务拒绝、超时、暂时故障等类别。"""
    import httpx

    if isinstance(exc, IntegrationCallError):
        return exc.classification(operation_kind=operation_kind)
    if isinstance(exc, NotImplementedError):
        return ErrorClassification(
            code="E_NOT_IMPLEMENTED",
            category="NOT_IMPLEMENTED",
            message=str(exc) or "操作未实现",
            retryable=False,
        )

    status: int | None = None
    body_code: str | None = None
    body_message: str | None = None
    body_retryable: bool | None = None
    body_details: Any = None
    if isinstance(exc, httpx.HTTPStatusError):
        response = exc.response
        status = response.status_code
        try:
            body = response.json()
        except Exception:
            body = None
        if isinstance(body, dict):
            err = body.get("error") if isinstance(body.get("error"), dict) else {}
            body_code = err.get("code") or body.get("code")
            body_message = err.get("message") or body.get("message")
            if isinstance(err.get("retryable"), bool):
                body_retryable = err.get("retryable")
            body_details = err.get("details")
        message = body_message or str(exc)
        code = body_code or _HTTP_STATUS_TO_CODE.get(status, "E_TRANSIENT")
        category = ERROR_CATEGORY_BY_CODE.get(code, "TRANSIENT_ERROR")
        if category == "TRANSIENT_ERROR" and status in (400, 401, 403, 404, 409, 422):
            category = "BUSINESS_REJECTED"
        ambiguous = code == "E_TIMEOUT" or status in (502, 504)
        retryable = body_retryable if body_retryable is not None else (category == "TRANSIENT_ERROR")
        if category == "TIMEOUT":
            ambiguous = True
            retryable = operation_kind != "write"
        if category in _NON_RETRYABLE_CATEGORIES:
            retryable = False
        if operation_kind == "write" and ambiguous and category in _AMBIGUOUS_WRITE_CATEGORIES:
            retryable = False
        return ErrorClassification(
            code=code,
            category=category,
            message=message,
            retryable=retryable,
            ambiguous=ambiguous,
            http_status=status,
            details=body_details,
        )

    if isinstance(exc, (httpx.TimeoutException, TimeoutError)):
        return ErrorClassification(
            code="E_TIMEOUT",
            category="TIMEOUT",
            message=str(exc) or "外部调用超时",
            retryable=operation_kind != "write",
            ambiguous=True,
        )
    if isinstance(exc, (httpx.ConnectError, httpx.TransportError, ConnectionError, OSError)):
        ambiguous = operation_kind == "write"
        return ErrorClassification(
            code="E_TRANSIENT",
            category="TRANSIENT_ERROR",
            message=str(exc) or "外部连接中断",
            retryable=operation_kind != "write",
            ambiguous=ambiguous,
        )
    if isinstance(exc, ValueError):
        return ErrorClassification(
            code="E_VALIDATION",
            category="VALIDATION",
            message=str(exc) or "请求校验失败",
            retryable=False,
        )

    message = str(exc) or exc.__class__.__name__
    # 未细分的普通异常保持 PC-1 兼容：视为暂时性故障并按策略重试。
    # 超时需由 TimeoutError / httpx.TimeoutException / 显式错误码 E_TIMEOUT 或 HTTP 504 表达。
    return ErrorClassification(
        code="E_TRANSIENT",
        category="TRANSIENT_ERROR",
        message=message,
        retryable=True,
        ambiguous=False,
    )


@dataclass
class IntegrationCallResult:
    connector_id: str
    operation: str
    status: str
    attempts: int
    replayed: bool
    response: dict[str, Any] | None
    call_id: str | None = None
    error_code: str | None = None
    error_category: str | None = None
    retryable: bool = False
    error_message: str | None = None
    operation_kind: str = "read"
    retry_history: list[dict[str, Any]] = field(default_factory=list)
    reconciliation_status: str | None = None


class IntegrationService:
    def __init__(
        self,
        ledger: Any,
        *,
        environment: str,
        config_version: str,
        authority_matrix: dict[str, Any] | None = None,
        authority_matrix_path: str | Path | None = None,
        retry_policy: dict[str, Any] | None = None,
    ) -> None:
        self.ledger = ledger
        self.environment = environment
        self.config_version = config_version
        self._connectors: dict[str, dict[str, Any]] = {}
        self._mapping_save_audit_events: set[str] = set()
        default_matrix_path = (
            Path(__file__).resolve().parents[1] / "profiles" / "authority" / "authority-matrix.example.json"
        )
        matrix_file = Path(authority_matrix_path) if authority_matrix_path else default_matrix_path
        if authority_matrix is not None:
            self._matrix = authority_matrix
        elif matrix_file.exists():
            self._matrix = json.loads(matrix_file.read_text(encoding="utf-8"))
        else:
            self._matrix = {"schemaVersion": "authority-matrix/v1", "systems": {}, "objectAuthorities": {}, "actionAuthorities": {}}
        matrix_report = validate_authority_matrix(self._matrix)
        if not matrix_report.passed:
            raise AuthorityMatrixValidationError(matrix_report)
        self._retry_policy = {**DEFAULT_RETRY_POLICY, **(retry_policy or {})}

    @property
    def authority_matrix(self) -> dict[str, Any]:
        """只读返回当前加载的权威归属矩阵拷贝。"""
        return copy.deepcopy(self._matrix)

    # ------------------------------------------------------------------
    # 连接器注册与健康检查
    # ------------------------------------------------------------------
    def register_connector(
        self,
        connector_id: str,
        *,
        system_kind: str,
        connector_type: str,
        handler: Callable[..., Any],
        mapping_version: str,
        capabilities: list[str] | set[str] | None = None,
        health_handler: Callable[[], Any] | None = None,
        enforced_data_origin: str | None = None,
        **compat_kwargs: Any,
    ) -> dict[str, Any]:
        enforced_origin = self._resolve_enforced_origin(enforced_data_origin, compat_kwargs)
        caps = list(capabilities) if capabilities is not None else ["invoke"]
        record = {
            "connectorId": connector_id,
            "systemKind": system_kind,
            "connectorType": connector_type,
            "handler": handler,
            "healthHandler": health_handler,
            "capabilities": caps,
            "mappingVersion": mapping_version,
            "enforcedDataOrigin": enforced_origin,
        }
        self._connectors[connector_id] = record
        return self._public_connector(record)

    @staticmethod
    def _resolve_enforced_origin(value: str | None, compat_kwargs: dict[str, Any]) -> str | None:
        if "enforcedDataOrigin" in compat_kwargs:
            alias_value = compat_kwargs.pop("enforcedDataOrigin")
            if value is not None and alias_value is not None and value != alias_value:
                raise ValueError("enforcedDataOrigin 与 enforced_data_origin 不一致")
            value = alias_value if value is None else value
        if compat_kwargs:
            raise TypeError(f"register_connector 收到未识别参数: {sorted(compat_kwargs)}")
        if value is None:
            return None
        if value not in ("production", "synthetic_demo", "simulation"):
            raise ValueError("enforcedDataOrigin 必须为 production、synthetic_demo 或 simulation")
        return str(value)

    @staticmethod
    def _supports_pagination(read_method: Callable[..., Any]) -> bool:
        try:
            params = inspect.signature(read_method).parameters
        except (TypeError, ValueError):
            return False
        if "page" in params and "page_size" in params:
            return True
        return any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())

    def register_plugin(
        self,
        connector_id: str,
        plugin: Any,
        *,
        system_kind: str,
        connector_type: str,
        mapping_version: str = "unmapped",
        capabilities: list[str] | set[str] | None = None,
        enforced_data_origin: str | None = None,
        **compat_kwargs: Any,
    ) -> dict[str, Any]:
        """注册连接器插件，兼容统一 read/write/incremental/health_check 协议与自定义 invoke 插件。"""
        if enforced_data_origin is None and "enforcedDataOrigin" not in compat_kwargs:
            enforced_data_origin = getattr(plugin, "enforcedDataOrigin", None) or getattr(
                plugin, "enforced_data_origin", None
            )
        enforced_origin = self._resolve_enforced_origin(enforced_data_origin, compat_kwargs)
        explicit_capabilities = capabilities if capabilities is not None else getattr(plugin, "capabilities", None)
        read_method = getattr(plugin, "read", None)
        read_method = read_method if callable(read_method) else None
        write_method = getattr(plugin, "write", None)
        write_method = write_method if callable(write_method) else None
        incremental_method = getattr(plugin, "incremental", None)
        incremental_method = incremental_method if callable(incremental_method) else None
        health_method = getattr(plugin, "health_check", None) or getattr(plugin, "health", None)
        health_method = health_method if callable(health_method) else None
        generic_invoke = getattr(plugin, "invoke", None)
        generic_invoke = generic_invoke if callable(generic_invoke) else None

        if generic_invoke is not None and read_method is None and write_method is None and incremental_method is None:
            handler = generic_invoke
            declared = list(explicit_capabilities or [])
        else:
            def dispatch(operation: str, payload: dict[str, Any]) -> Any:
                normalized = str(operation or "").strip().lower()
                if normalized in ("write", "w") or normalized.startswith(("write-", "write_", "write.", "adopt-", "confirm-", "start-", "create-", "update-", "dispose-", "request-", "approve-")):
                    if write_method is None:
                        raise NotImplementedError(f"连接器 {connector_id} 未实现 write")
                    return write_method(operation, payload)
                if "incremental" in normalized:
                    if incremental_method is None:
                        raise NotImplementedError(f"连接器 {connector_id} 未实现 incremental")
                    cursor = payload.get("cursor") if isinstance(payload, dict) else None
                    return incremental_method(operation, cursor, payload)
                if normalized in ("read", "r") or normalized.startswith(("read-", "read_", "read.")):
                    if read_method is None:
                        raise NotImplementedError(f"连接器 {connector_id} 未实现 read")
                    return read_method(operation, payload)
                if read_method is not None:
                    return read_method(operation, payload)
                if write_method is not None:
                    return write_method(operation, payload)
                raise NotImplementedError(f"连接器 {connector_id} 未实现任何可调用操作方法")

            handler = dispatch
            declared = (
                list(explicit_capabilities)
                if explicit_capabilities is not None
                else [
                    *(["read"] if read_method is not None else []),
                    *(["write"] if write_method is not None else []),
                    *(["pagination"] if read_method is not None and self._supports_pagination(read_method) else []),
                    *(["incremental"] if incremental_method is not None else []),
                    *(["health"] if health_method is not None else []),
                ]
            )
        record = {
            "connectorId": connector_id,
            "systemKind": system_kind,
            "connectorType": connector_type,
            "handler": handler,
            "healthHandler": health_method,
            "capabilities": declared,
            "mappingVersion": mapping_version if mapping_version and mapping_version != "unmapped" else (getattr(plugin, "mapping_version", None) or getattr(plugin, "mappingVersion", None) or mapping_version or "v1"),
            "plugin": plugin,
            "enforcedDataOrigin": enforced_origin,
        }
        self._connectors[connector_id] = record
        return self._public_connector(record)

    def _public_connector(self, record: dict[str, Any]) -> dict[str, Any]:
        return {
            "connectorId": record["connectorId"],
            "systemKind": record["systemKind"],
            "connectorType": record["connectorType"],
            "capabilities": list(record.get("capabilities") or []),
            "supportsPagination": "pagination" in (record.get("capabilities") or []),
            "mappingVersion": record.get("mappingVersion") or "v1",
            "enforcedDataOrigin": record.get("enforcedDataOrigin"),
            "registered": True,
        }

    def list_connectors(self) -> list[dict[str, Any]]:
        return [self._public_connector(record) for record in self._connectors.values()]

    def health_check(self, connector_id: str) -> dict[str, Any]:
        record = self._connectors.get(connector_id)
        if not record:
            raise KeyError(f"未注册连接器: {connector_id}")
        checked_at = _utc_now()
        health = record.get("healthHandler")
        if health is None:
            return {
                "connectorId": connector_id,
                "status": "UNHEALTHY",
                "checkedAt": checked_at,
                "capabilities": list(record.get("capabilities") or []),
                "error": "连接器未实现 health_check，无法确认外部系统可用性",
            }
        started = time.perf_counter()
        try:
            raw = health()
        except Exception as exc:  # noqa: BLE001 - 健康检查错误必须显式上报
            return {
                "connectorId": connector_id,
                "status": "UNHEALTHY",
                "checkedAt": _utc_now(),
                "latencyMs": round((time.perf_counter() - started) * 1000, 3),
                "capabilities": list(record.get("capabilities") or []),
                "error": str(exc),
            }
        latency_ms = round((time.perf_counter() - started) * 1000, 3)
        if isinstance(raw, dict):
            if raw.get("status"):
                status = str(raw["status"]).upper()
            elif "healthy" in raw:
                status = "HEALTHY" if raw["healthy"] else "UNHEALTHY"
            else:
                status = "HEALTHY"
            details = raw
        elif isinstance(raw, bool):
            status = "HEALTHY" if raw else "UNHEALTHY"
            details = {"healthy": raw}
        elif isinstance(raw, str):
            status = raw.strip().upper() or "UNHEALTHY"
            details = {"message": raw}
        elif raw is None:
            status = "UNHEALTHY"
            details = {}
        else:
            status = "HEALTHY"
            details = {"result": raw}
        result: dict[str, Any] = {
            "connectorId": connector_id,
            "status": status,
            "checkedAt": _utc_now(),
            "latencyMs": latency_ms,
            "capabilities": list(record.get("capabilities") or []),
            "details": details,
        }
        if status != "HEALTHY":
            if isinstance(raw, dict) and raw.get("error"):
                result["error"] = str(raw["error"])
            elif "error" not in result:
                result["error"] = "健康检查未返回 HEALTHY"
        return result

    # ------------------------------------------------------------------
    # 外部调用：错误分类、退避重试、幂等续传与人工对账
    # ------------------------------------------------------------------
    def _build_request_hash(self, operation: str, payload: dict[str, Any]) -> str:
        return hashlib.sha256(
            json.dumps({"operation": operation, "payload": payload}, sort_keys=True, ensure_ascii=False).encode()
        ).hexdigest()

    def _effective_payload(self, payload: dict[str, Any], *, operation_kind: str, idempotency_key: str) -> dict[str, Any]:
        effective = copy.deepcopy(payload)
        if operation_kind == "write" and "idempotencyKey" not in effective:
            effective["idempotencyKey"] = idempotency_key
        return effective

    def _call_with_policy(
        self,
        handler: Callable[..., Any],
        operation: str,
        payload: dict[str, Any],
        *,
        operation_kind: str,
        max_attempts: int,
        policy: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """按错误分类执行一次外部调用及有限重试，返回结构化执行结果。"""
        merged = {**self._retry_policy, **(policy or {})}
        base_delay = max(0.0, float(merged.get("baseDelaySec", 0.05)))
        max_delay = max(base_delay, float(merged.get("maxDelaySec", 0.2)))
        max_elapsed = max(0.0, float(merged.get("maxElapsedSec", 2.0)))
        attempts_limit = max(1, int(max_attempts))
        history: list[dict[str, Any]] = []
        status = "FAILED"
        response: Any = None
        error_code: str | None = None
        error_category: str | None = None
        error_message: str | None = None
        retryable = False
        reconciliation_status: str | None = None
        started = time.monotonic()
        attempts = 0

        for attempt in range(1, attempts_limit + 1):
            attempts = attempt
            attempt_at = _utc_now()
            try:
                response = handler(operation, copy.deepcopy(payload))
            except Exception as exc:  # noqa: BLE001 - 外部调用异常统一分类
                classification = _classify_external_error(exc, operation_kind=operation_kind)
                error_code = classification.code
                error_category = classification.category
                error_message = classification.message
                retryable = classification.retryable
                entry = {
                    "attempt": attempt,
                    "at": attempt_at,
                    "outcome": "ERROR",
                    "errorCode": classification.code,
                    "errorCategory": classification.category,
                    "retryable": classification.retryable,
                    "ambiguous": classification.ambiguous,
                    "message": classification.message,
                }
                history.append(entry)
                if operation_kind == "write" and classification.ambiguous and classification.category in _AMBIGUOUS_WRITE_CATEGORIES:
                    status = "NEEDS_RECONCILIATION"
                    reconciliation_status = "NEEDS_RECONCILIATION"
                    entry["finalStatus"] = status
                    break
                if not classification.retryable or attempt >= attempts_limit:
                    if classification.category in ("BUSINESS_REJECTED", "VALIDATION"):
                        status = "REJECTED"
                    else:
                        status = "FAILED"
                    entry["finalStatus"] = status
                    break
                delay = min(base_delay * (2 ** (attempt - 1)), max_delay)
                elapsed = time.monotonic() - started
                if elapsed + delay > max_elapsed:
                    entry["backoffSkipped"] = "MAX_ELAPSED_EXCEEDED"
                    entry["finalStatus"] = "FAILED"
                    status = "FAILED"
                    break
                entry["backoffMs"] = int(delay * 1000)
                time.sleep(delay)
                continue

            # 成功或进入待确认状态
            if isinstance(response, dict) and (
                response.get("confirmed") is False
                or str(response.get("status") or "").upper() == "PENDING"
                or response.get("pendingConfirmation") is True
            ):
                status = "PENDING"
                reconciliation_status = "AWAITING_CONFIRMATION"
                history.append({"attempt": attempt, "at": attempt_at, "outcome": "PENDING"})
            else:
                status = "SUCCEEDED"
                error_code = None
                error_category = None
                error_message = None
                retryable = False
                history.append({"attempt": attempt, "at": attempt_at, "outcome": "SUCCEEDED"})
            break

        return {
            "status": status,
            "attempts": attempts,
            "response": response if isinstance(response, dict) else ({"result": response} if response is not None else None),
            "error_code": error_code,
            "error_category": error_category,
            "error_message": error_message,
            "retryable": retryable,
            "operation_kind": operation_kind,
            "retry_history": history,
            "reconciliation_status": reconciliation_status,
        }

    def invoke(
        self,
        connector_id: str,
        operation: str,
        payload: dict[str, Any],
        *,
        actor: str = "integration-operator",
        idempotency_key: str | None = None,
        max_attempts: int = 3,
        retry_policy: dict[str, Any] | None = None,
    ) -> IntegrationCallResult:
        record = self._connectors.get(connector_id)
        if not record:
            raise KeyError(f"未注册连接器: {connector_id}")
        caps = set(record.get("capabilities") or [])
        enforced_caps = caps - {"invoke", "health", "pagination"}
        operation_kind = _operation_kind(operation)
        if not idempotency_key:
            raise ValueError("外部调用必须提供幂等键 idempotencyKey")
        payload = payload if isinstance(payload, dict) else {}
        request_hash = self._build_request_hash(operation, payload)
        with self.ledger.conn:
            previous = self.ledger.conn.execute(
                "SELECT * FROM integration_calls WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
            if previous is not None:
                row = dict(previous)
                if row["connector_id"] != connector_id or row["request_sha256"] != request_hash:
                    raise ValueError("幂等键已用于不同的集成调用")
                return self._row_to_result(row, replayed=True)

        capability_violation: str | None = None
        normalized_operation = str(operation).strip().lower()
        if operation_kind == "write" and enforced_caps and "write" not in enforced_caps:
            capability_violation = f"连接器 {connector_id} 未声明 write 能力，禁止执行写操作 {operation}"
        elif (
            operation_kind == "read"
            and enforced_caps
            and "read" not in enforced_caps
            and normalized_operation.startswith(("read", "orders"))
        ):
            capability_violation = f"连接器 {connector_id} 未声明 read 能力，禁止执行读操作 {operation}"
        if capability_violation:
            now = _utc_now()
            effective_payload = self._effective_payload(payload, operation_kind=operation_kind, idempotency_key=idempotency_key)
            outcome = {
                "status": "FAILED",
                "attempts": 0,
                "response": None,
                "error_code": "E_NOT_IMPLEMENTED",
                "error_category": "NOT_IMPLEMENTED",
                "error_message": capability_violation,
                "retryable": False,
                "operation_kind": operation_kind,
                "retry_history": [
                    {
                        "attempt": 0,
                        "at": now,
                        "outcome": "ERROR",
                        "errorCode": "E_NOT_IMPLEMENTED",
                        "errorCategory": "NOT_IMPLEMENTED",
                        "retryable": False,
                        "message": capability_violation,
                        "finalStatus": "FAILED",
                    }
                ],
                "reconciliation_status": None,
            }
        else:
            effective_payload = self._effective_payload(payload, operation_kind=operation_kind, idempotency_key=idempotency_key)
            outcome = self._call_with_policy(
                record["handler"],
                operation,
                effective_payload,
                operation_kind=operation_kind,
                max_attempts=max_attempts,
                policy=retry_policy,
            )
        call_id = f"call-{uuid.uuid4().hex[:12]}"
        now = _utc_now()
        with self.ledger.conn:
            self.ledger.conn.execute(
                """
                INSERT INTO integration_calls (
                    call_id, connector_id, operation, idempotency_key, request_sha256,
                    request_json, response_json, status, attempts, error_message,
                    recorded_at, mapping_version, environment,
                    error_code, error_category, retryable, operation_kind, retry_history_json,
                    actor, updated_at, reconciliation_status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    call_id,
                    connector_id,
                    operation,
                    idempotency_key,
                    request_hash,
                    json.dumps(_mask_secrets(effective_payload), ensure_ascii=False, sort_keys=True),
                    json.dumps(outcome["response"], ensure_ascii=False, sort_keys=True) if outcome["response"] is not None else None,
                    outcome["status"],
                    outcome["attempts"],
                    outcome["error_message"],
                    now,
                    record.get("mappingVersion") or "v1",
                    self.environment,
                    outcome["error_code"],
                    outcome["error_category"],
                    1 if outcome["retryable"] else 0,
                    operation_kind,
                    json.dumps(outcome["retry_history"], ensure_ascii=False),
                    actor,
                    now,
                    outcome["reconciliation_status"],
                ),
            )
            write_audit_record(
                self.ledger.conn,
                tx_id=f"tx-integ-{uuid.uuid4().hex[:16]}",
                action="INTEGRATION_CALL",
                actor=actor,
                target_kind="IntegrationCall",
                target_id=call_id,
                target_revision="v1",
                before_state=None,
                after_state={
                    "connectorId": connector_id,
                    "operation": operation,
                    "status": outcome["status"],
                    "attempts": outcome["attempts"],
                    "errorCode": outcome["error_code"],
                    "errorCategory": outcome["error_category"],
                    "operationKind": operation_kind,
                },
                recorded_at=now,
            )
        with self.ledger.conn:
            row = self.ledger.conn.execute("SELECT * FROM integration_calls WHERE call_id = ?", (call_id,)).fetchone()
        return self._row_to_result(dict(row), replayed=False)

    def _row_to_result(self, row: dict[str, Any], *, replayed: bool) -> IntegrationCallResult:
        return IntegrationCallResult(
            connector_id=row["connector_id"],
            operation=row["operation"],
            status=row["status"],
            attempts=int(row["attempts"] or 0),
            replayed=replayed,
            response=_json_loads(row.get("response_json"), None),
            call_id=row["call_id"],
            error_code=row.get("error_code"),
            error_category=row.get("error_category"),
            retryable=bool(row.get("retryable")),
            error_message=row.get("error_message"),
            operation_kind=row.get("operation_kind") or "read",
            retry_history=_json_loads(row.get("retry_history_json"), []) or [],
            reconciliation_status=row.get("reconciliation_status"),
        )

    def _row_to_call_dict(self, row: dict[str, Any]) -> dict[str, Any]:
        return {
            "callId": row["call_id"],
            "connectorId": row["connector_id"],
            "operation": row["operation"],
            "idempotencyKey": row["idempotency_key"],
            "status": row["status"],
            "attempts": int(row["attempts"] or 0),
            "errorCode": row.get("error_code"),
            "errorCategory": row.get("error_category"),
            "retryable": bool(row.get("retryable")),
            "errorMessage": row.get("error_message"),
            "operationKind": row.get("operation_kind") or "read",
            "retryHistory": _json_loads(row.get("retry_history_json"), []) or [],
            "actor": row.get("actor"),
            "reconciliationStatus": row.get("reconciliation_status"),
            "request": _json_loads(row.get("request_json"), {}),
            "response": _json_loads(row.get("response_json"), None),
            "createdAt": row.get("recorded_at") or row.get("created_at"),
            "updatedAt": row.get("updated_at") or row.get("recorded_at") or row.get("created_at"),
        }

    def get_call(self, *, call_id: str | None = None, idempotency_key: str | None = None) -> Any:
        if call_id is None and idempotency_key is None:
            raise ValueError("必须提供 call_id 或 idempotency_key")
        with self.ledger.conn:
            if call_id is not None:
                row = self.ledger.conn.execute("SELECT * FROM integration_calls WHERE call_id = ?", (call_id,)).fetchone()
            else:
                row = self.ledger.conn.execute(
                    "SELECT * FROM integration_calls WHERE idempotency_key = ?", (idempotency_key,)
                ).fetchone()
            if row is None:
                raise KeyError(f"集成调用不存在: {call_id or idempotency_key}")
            record = self._row_to_call_dict(dict(row))
            reconciliations = [
                dict(item)
                for item in self.ledger.conn.execute(
                    "SELECT * FROM integration_call_reconciliations WHERE call_id = ? ORDER BY recorded_at, rowid",
                    (record["callId"],),
                ).fetchall()
            ]
            record["reconciliations"] = [
                {
                    "reconciliationId": item["reconciliation_id"],
                    "callId": item["call_id"],
                    "action": item["action"],
                    "actor": item["actor"],
                    "previousStatus": item["previous_status"],
                    "newStatus": item["new_status"],
                    "note": item["note"],
                    "response": _json_loads(item.get("response_json"), None),
                    "recordedAt": item["recorded_at"],
                }
                for item in reconciliations
            ]
        if idempotency_key is not None and call_id is None:
            return self._row_to_call_dict(dict(row))
        return record

    def list_calls(
        self,
        *,
        status: str | None = None,
        connector_id: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        sql = "SELECT * FROM integration_calls WHERE 1=1"
        params: list[Any] = []
        if status:
            sql += " AND status = ?"
            params.append(status)
        if connector_id:
            sql += " AND connector_id = ?"
            params.append(connector_id)
        sql += " ORDER BY recorded_at DESC, rowid DESC LIMIT ?"
        params.append(int(limit))
        with self.ledger.conn:
            rows = self.ledger.conn.execute(sql, params).fetchall()
        return [self._row_to_call_dict(dict(row)) for row in rows]

    def _record_reconciliation(
        self,
        *,
        call_id: str,
        idempotency_key: str,
        action: str,
        actor: str,
        previous_status: str,
        new_status: str,
        note: str,
        response: Any,
        recorded_at: str,
    ) -> str:
        reconciliation_id = f"rec-{uuid.uuid4().hex[:12]}"
        self.ledger.conn.execute(
            """
            INSERT INTO integration_call_reconciliations (
                reconciliation_id, call_id, idempotency_key, action, actor,
                previous_status, new_status, note, response_json, recorded_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                reconciliation_id,
                call_id,
                idempotency_key,
                action,
                actor,
                previous_status,
                new_status,
                note,
                json.dumps(response, ensure_ascii=False, sort_keys=True) if response is not None else None,
                recorded_at,
            ),
        )
        return reconciliation_id

    def resume_call(self, call_id: str, *, actor: str, note: str = "") -> dict[str, Any]:
        """以原幂等键对可续传调用再次执行外部调用，并保留人工接管记录。"""
        with self.ledger.conn:
            row = self.ledger.conn.execute("SELECT * FROM integration_calls WHERE call_id = ?", (call_id,)).fetchone()
            if row is None:
                raise KeyError(f"集成调用不存在: {call_id}")
            current = dict(row)
            if current["status"] not in ("PENDING", "NEEDS_RECONCILIATION", "FAILED"):
                raise ValueError(f"调用状态 {current['status']} 不允许续传")
            record = self._connectors.get(current["connector_id"])
            if not record:
                raise KeyError(f"未注册连接器: {current['connector_id']}")
            original_payload = _json_loads(current.get("request_json"), {}) or {}
            operation_kind = current.get("operation_kind") or _operation_kind(current["operation"])
            effective_payload = self._effective_payload(
                original_payload, operation_kind=operation_kind, idempotency_key=current["idempotency_key"]
            )
            outcome = self._call_with_policy(
                record["handler"],
                current["operation"],
                effective_payload,
                operation_kind=operation_kind,
                max_attempts=1,
            )
            now = _utc_now()
            combined_history = (_json_loads(current.get("retry_history_json"), []) or []) + [
                {**entry, "resumed": True} for entry in outcome["retry_history"]
            ]
            attempts = int(current.get("attempts") or 0) + outcome["attempts"]
            new_status = outcome["status"]
            reconciliation_status = (
                "AWAITING_CONFIRMATION"
                if new_status == "PENDING"
                else ("NEEDS_RECONCILIATION" if new_status == "NEEDS_RECONCILIATION" else (outcome["reconciliation_status"] or current.get("reconciliation_status")))
            )
            if new_status == "SUCCEEDED":
                reconciliation_status = None
            response_json = (
                json.dumps(outcome["response"], ensure_ascii=False, sort_keys=True)
                if outcome["response"] is not None
                else current.get("response_json")
            )
            self.ledger.conn.execute(
                """
                UPDATE integration_calls
                SET status = ?, attempts = ?, response_json = ?, error_message = ?, error_code = ?,
                    error_category = ?, retryable = ?, retry_history_json = ?, updated_at = ?,
                    reconciliation_status = ?, actor = ?
                WHERE call_id = ?
                """,
                (
                    new_status,
                    attempts,
                    response_json,
                    outcome["error_message"],
                    outcome["error_code"],
                    outcome["error_category"],
                    1 if outcome["retryable"] else 0,
                    json.dumps(combined_history, ensure_ascii=False),
                    now,
                    reconciliation_status,
                    actor,
                    call_id,
                ),
            )
            self._record_reconciliation(
                call_id=call_id,
                idempotency_key=current["idempotency_key"],
                action="RESUME",
                actor=actor,
                previous_status=current["status"],
                new_status=new_status,
                note=note,
                response=outcome["response"],
                recorded_at=now,
            )
            write_audit_record(
                self.ledger.conn,
                tx_id=f"tx-integ-{uuid.uuid4().hex[:16]}",
                action="INTEGRATION_CALL_RESUME",
                actor=actor,
                target_kind="IntegrationCall",
                target_id=call_id,
                target_revision="v1",
                before_state={"status": current["status"], "attempts": current.get("attempts")},
                after_state={
                    "status": new_status,
                    "attempts": attempts,
                    "errorCode": outcome["error_code"],
                    "note": note,
                },
                recorded_at=now,
            )
        return self.get_call(call_id=call_id)

    def reconcile_call(
        self,
        call_id: str,
        *,
        actor: str,
        resolution: str,
        note: str = "",
        response: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """人工接管：把待确认/需对账调用明确裁定为成功、失败或拒绝。"""
        resolution = str(resolution or "").upper()
        if resolution not in ("SUCCEEDED", "FAILED", "REJECTED"):
            raise ValueError("resolution 只能是 SUCCEEDED、FAILED 或 REJECTED")
        with self.ledger.conn:
            row = self.ledger.conn.execute("SELECT * FROM integration_calls WHERE call_id = ?", (call_id,)).fetchone()
            if row is None:
                raise KeyError(f"集成调用不存在: {call_id}")
            current = dict(row)
            if current.get("reconciliation_status") == "RESOLVED_MANUALLY":
                raise ValueError("调用已完成人工对账，不能重复裁定")
            if current["status"] == "SUCCEEDED" and resolution == "SUCCEEDED":
                raise ValueError("调用已成功，无需重复对账")
            if current["status"] == "REJECTED" and resolution == "REJECTED":
                raise ValueError("调用已拒绝，无需重复对账")
            now = _utc_now()
            response_json = (
                json.dumps(response, ensure_ascii=False, sort_keys=True)
                if response is not None
                else current.get("response_json")
            )
            error_code = None if resolution == "SUCCEEDED" else (current.get("error_code") or "E_MANUAL_RECONCILED")
            error_category = None if resolution == "SUCCEEDED" else (current.get("error_category") or "MANUAL_RECONCILIATION")
            self.ledger.conn.execute(
                """
                UPDATE integration_calls
                SET status = ?, response_json = ?, error_code = ?, error_category = ?,
                    error_message = ?, retryable = 0, updated_at = ?, reconciliation_status = ?,
                    actor = ?
                WHERE call_id = ?
                """,
                (
                    resolution,
                    response_json,
                    error_code,
                    error_category,
                    None if resolution == "SUCCEEDED" else (note or current.get("error_message") or "人工对账裁定"),
                    now,
                    "RESOLVED_MANUALLY",
                    actor,
                    call_id,
                ),
            )
            self._record_reconciliation(
                call_id=call_id,
                idempotency_key=current["idempotency_key"],
                action="MANUAL_RECONCILE",
                actor=actor,
                previous_status=current["status"],
                new_status=resolution,
                note=note,
                response=response,
                recorded_at=now,
            )
            write_audit_record(
                self.ledger.conn,
                tx_id=f"tx-integ-{uuid.uuid4().hex[:16]}",
                action="INTEGRATION_CALL_RECONCILE",
                actor=actor,
                target_kind="IntegrationCall",
                target_id=call_id,
                target_revision="v1",
                before_state={"status": current["status"], "reconciliationStatus": current.get("reconciliation_status")},
                after_state={"status": resolution, "note": note, "reconciliationStatus": "RESOLVED_MANUALLY"},
                recorded_at=now,
            )
        return self.get_call(call_id=call_id)

    # ------------------------------------------------------------------
    # 数据集幂等身份、同步批次与增量游标
    # ------------------------------------------------------------------
    @staticmethod
    def _normalize_source_version(payload: dict[str, Any], source_version: Any = None) -> str:
        if source_version is not None and str(source_version).strip() != "":
            return str(source_version).strip()
        for key in ("sourceVersion", "source_version", "revision"):
            if payload.get(key) is not None and str(payload.get(key)).strip() != "":
                return str(payload.get(key)).strip()
        return "1"

    def begin_sync_batch(
        self,
        connector_id: str,
        *,
        operation: str = "sync",
        cursor_before: str | None = None,
    ) -> dict[str, Any]:
        if not connector_id or not str(connector_id).strip():
            raise ValueError("connectorId 不能为空")
        sync_batch_id = f"sb-{uuid.uuid4().hex[:12]}"
        now = _utc_now()
        if cursor_before is None:
            cursor_before = self.get_sync_cursor(connector_id).get("cursor")
        with self.ledger.conn:
            self.ledger.conn.execute(
                """
                INSERT INTO integration_sync_batches (
                    sync_batch_id, connector_id, operation, environment, started_at, finished_at,
                    status, cursor_before, cursor_after, records_received, records_created,
                    records_duplicate, records_rejected, error_message
                ) VALUES (?, ?, ?, ?, ?, NULL, 'RUNNING', ?, NULL, 0, 0, 0, 0, NULL)
                """,
                (sync_batch_id, connector_id, operation, self.environment, now, cursor_before),
            )
        return {
            "syncBatchId": sync_batch_id,
            "connectorId": connector_id,
            "operation": operation,
            "environment": self.environment,
            "status": "RUNNING",
            "startedAt": now,
            "finishedAt": None,
            "cursorBefore": cursor_before,
            "cursorAfter": None,
            "recordsReceived": 0,
            "recordsCreated": 0,
            "recordsDuplicate": 0,
            "recordsRejected": 0,
            "errorMessage": None,
        }

    def finish_sync_batch(
        self,
        sync_batch_id: str,
        *,
        status: str = "SUCCEEDED",
        cursor_after: str | None = None,
        error_message: str | None = None,
    ) -> dict[str, Any]:
        if status not in ("SUCCEEDED", "FAILED", "PARTIAL"):
            raise ValueError("同步批次状态只能是 SUCCEEDED、FAILED 或 PARTIAL")
        now = _utc_now()
        with self.ledger.conn:
            exists = self.ledger.conn.execute(
                "SELECT sync_batch_id FROM integration_sync_batches WHERE sync_batch_id = ?", (sync_batch_id,)
            ).fetchone()
            if exists is None:
                raise KeyError(f"同步批次不存在: {sync_batch_id}")
            self.ledger.conn.execute(
                "UPDATE integration_sync_batches SET status = ?, finished_at = ?, cursor_after = ?, error_message = ? WHERE sync_batch_id = ?",
                (status, now, cursor_after, error_message, sync_batch_id),
            )
        return self.get_sync_batch(sync_batch_id)

    def _row_to_sync_batch(self, row: dict[str, Any]) -> dict[str, Any]:
        return {
            "syncBatchId": row["sync_batch_id"],
            "connectorId": row["connector_id"],
            "operation": row["operation"],
            "environment": row.get("environment"),
            "status": row["status"],
            "startedAt": row["started_at"],
            "finishedAt": row.get("finished_at"),
            "cursorBefore": row.get("cursor_before"),
            "cursorAfter": row.get("cursor_after"),
            "recordsReceived": int(row.get("records_received") or 0),
            "recordsCreated": int(row.get("records_created") or 0),
            "recordsDuplicate": int(row.get("records_duplicate") or 0),
            "recordsRejected": int(row.get("records_rejected") or 0),
            "errorMessage": row.get("error_message"),
        }

    def get_sync_batch(self, sync_batch_id: str) -> dict[str, Any]:
        with self.ledger.conn:
            row = self.ledger.conn.execute(
                "SELECT * FROM integration_sync_batches WHERE sync_batch_id = ?", (sync_batch_id,)
            ).fetchone()
        if row is None:
            raise KeyError(f"同步批次不存在: {sync_batch_id}")
        return self._row_to_sync_batch(dict(row))

    def list_sync_batches(self, connector_id: str | None = None, *, limit: int = 100) -> list[dict[str, Any]]:
        sql = "SELECT * FROM integration_sync_batches WHERE 1=1"
        params: list[Any] = []
        if connector_id:
            sql += " AND connector_id = ?"
            params.append(connector_id)
        sql += " ORDER BY started_at DESC, rowid DESC LIMIT ?"
        params.append(int(limit))
        with self.ledger.conn:
            rows = self.ledger.conn.execute(sql, params).fetchall()
        return [self._row_to_sync_batch(dict(row)) for row in rows]

    def get_sync_cursor(self, connector_id: str) -> dict[str, Any]:
        with self.ledger.conn:
            row = self.ledger.conn.execute(
                "SELECT * FROM integration_sync_cursors WHERE connector_id = ?", (connector_id,)
            ).fetchone()
        if row is None:
            return {"connectorId": connector_id, "cursor": None, "sourceCursor": None, "updatedAt": None, "lastBatchId": None}
        return {
            "connectorId": row["connector_id"],
            "cursor": row["cursor"],
            "sourceCursor": row["source_cursor"],
            "updatedAt": row["updated_at"],
            "lastBatchId": row["last_batch_id"],
        }

    def _set_sync_cursor(self, connector_id: str, *, cursor: str | None, last_batch_id: str | None, source_cursor: str | None = None) -> None:
        if cursor is None:
            return
        now = _utc_now()
        self.ledger.conn.execute(
            """
            INSERT INTO integration_sync_cursors (connector_id, cursor, updated_at, last_batch_id, source_cursor)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(connector_id) DO UPDATE SET
                cursor = excluded.cursor,
                updated_at = excluded.updated_at,
                last_batch_id = excluded.last_batch_id,
                source_cursor = COALESCE(excluded.source_cursor, integration_sync_cursors.source_cursor)
            """,
            (connector_id, cursor, now, last_batch_id, source_cursor),
        )

    def _row_to_dataset(self, row: dict[str, Any]) -> dict[str, Any]:
        payload = _json_loads(row.get("payload_json"), {}) or {}
        return {
            "datasetId": row["dataset_id"],
            "connectorId": row["connector_id"],
            "sourceRecordId": row["source_record_id"],
            "sourceVersion": row.get("source_version") or "1",
            "syncBatchId": row.get("sync_batch_id"),
            "sourceCursor": row.get("source_cursor"),
            "receivedAt": row["received_at"],
            "payloadSha256": row.get("payload_sha256"),
            "identityStatus": row.get("identity_status") or "ACCEPTED",
            "payload": payload,
        }

    def _record_quarantine(
        self,
        *,
        connector_id: str,
        dataset_id: str | None,
        mapping_version: str | None,
        source_record_id: str | None,
        source_version: str | None,
        stage: str,
        error_code: str,
        message: str,
        payload: Any,
    ) -> dict[str, Any]:
        quarantine_id = f"qtn-{uuid.uuid4().hex[:12]}"
        now = _utc_now()
        # UNIQUE(dataset_id, mapping_version, error_code) 下重复错误不新增重复隔离记录
        existing = self.ledger.conn.execute(
            """
            SELECT * FROM integration_quarantine
            WHERE COALESCE(dataset_id, '') = COALESCE(?, '')
              AND COALESCE(mapping_version, '') = COALESCE(?, '')
              AND error_code = ?
            """,
            (dataset_id, mapping_version, error_code),
        ).fetchone()
        if existing is not None:
            return self._row_to_quarantine(dict(existing), duplicate=True)
        payload, _source_location = self._attach_source_location(
            payload,
            source_record_id=source_record_id,
            source_version=source_version,
        )
        self.ledger.conn.execute(
            """
            INSERT INTO integration_quarantine (
                quarantine_id, connector_id, dataset_id, mapping_version, source_record_id,
                source_version, stage, error_code, message, payload_json, status, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'OPEN', ?)
            """,
            (
                quarantine_id,
                connector_id,
                dataset_id,
                mapping_version,
                source_record_id,
                source_version,
                stage,
                error_code,
                message,
                json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str),
                now,
            ),
        )
        row = self.ledger.conn.execute(
            "SELECT * FROM integration_quarantine WHERE quarantine_id = ?", (quarantine_id,)
        ).fetchone()
        result = self._row_to_quarantine(dict(row), duplicate=False)
        try:
            self.ledger.record_issue(
                test_rule_code=f"INTEGRATION_{stage}",
                error_code=error_code,
                summary=message,
                payload={
                    "connectorId": connector_id,
                    "datasetId": dataset_id,
                    "mappingVersion": mapping_version,
                    "sourceRecordId": source_record_id,
                    "payload": payload,
                },
            )
        except Exception:
            # 隔离区已保留主记录；issue_queue 兼容性失败不阻断隔离落盘
            pass
        return result

    def _attach_source_location(
        self,
        payload: Any,
        *,
        source_record_id: str | None = None,
        source_version: str | None = None,
    ) -> tuple[Any, dict[str, Any] | None]:
        """把来源定位收敛到 payload_json.sourceLocation，兼容嵌套候选/载荷结构。"""
        if not isinstance(payload, dict):
            return payload, None
        location: dict[str, Any] | None = None
        for candidate in (payload.get("sourceLocation"), payload.get("payload"), payload.get("candidate")):
            if isinstance(candidate, dict) and isinstance(candidate.get("sourceLocation"), dict):
                location = dict(candidate["sourceLocation"])
                break
        if location is None and any(
            payload.get(key) for key in ("sourceDb", "sourceTable")
        ):
            location = {
                "sourceDb": payload.get("sourceDb"),
                "sourceTable": payload.get("sourceTable"),
                "sourceRecordId": payload.get("sourceRecordId") or source_record_id,
                "sourceVersion": payload.get("sourceVersion") or source_version,
                "field": payload.get("field") or payload.get("fieldPath"),
            }
        if location is None:
            return payload, None
        # 字段路径必须指向实际失败字段；跨字段/记录级错误使用对象级路径 "$"。
        errors = payload.get("errors")
        if not location.get("field") and isinstance(errors, list) and errors:
            first = errors[0] if isinstance(errors[0], dict) else {}
            location["field"] = first.get("sourcePath") or first.get("field") or "$"
        if not location.get("field"):
            location["field"] = payload.get("field") or payload.get("fieldPath") or "$"
        if not location.get("sourceRecordId"):
            location["sourceRecordId"] = source_record_id
        if not location.get("sourceVersion"):
            location["sourceVersion"] = payload.get("sourceVersion") or source_version
        normalized = {
            "sourceDb": location.get("sourceDb"),
            "sourceTable": location.get("sourceTable"),
            "sourceRecordId": location.get("sourceRecordId") or source_record_id,
            "field": location.get("field") or "$",
            "sourceVersion": location.get("sourceVersion") or source_version,
        }
        enriched = dict(payload)
        enriched["sourceLocation"] = normalized
        return enriched, normalized

    def _row_to_quarantine(self, row: dict[str, Any], *, duplicate: bool = False) -> dict[str, Any]:
        payload = _json_loads(row.get("payload_json"), {})
        source_location = None
        if isinstance(payload, dict):
            raw_location = payload.get("sourceLocation")
            if isinstance(raw_location, dict):
                source_location = {
                    "sourceDb": raw_location.get("sourceDb"),
                    "sourceTable": raw_location.get("sourceTable"),
                    "sourceRecordId": raw_location.get("sourceRecordId") or row.get("source_record_id"),
                    "field": raw_location.get("field") or "$",
                    "sourceVersion": raw_location.get("sourceVersion") or row.get("source_version"),
                }
            else:
                source_location = self._attach_source_location(
                    payload,
                    source_record_id=row.get("source_record_id"),
                    source_version=row.get("source_version"),
                )[1]
        return {
            "quarantineId": row["quarantine_id"],
            "connectorId": row["connector_id"],
            "datasetId": row.get("dataset_id"),
            "mappingVersion": row.get("mapping_version"),
            "sourceRecordId": row.get("source_record_id"),
            "sourceVersion": row.get("source_version"),
            "sourceLocation": source_location,
            "stage": row["stage"],
            "errorCode": row["error_code"],
            "message": row["message"],
            "payload": payload,
            "status": row["status"],
            "createdAt": row["created_at"],
            "resolvedAt": row.get("resolved_at"),
            "resolvedBy": row.get("resolved_by"),
            "resolutionNote": row.get("resolution_note"),
            "duplicate": duplicate,
        }

    def list_quarantine(self, *, connector_id: str | None = None, status: str | None = None) -> list[dict[str, Any]]:
        sql = "SELECT * FROM integration_quarantine WHERE 1=1"
        params: list[Any] = []
        if connector_id:
            sql += " AND connector_id = ?"
            params.append(connector_id)
        if status:
            sql += " AND status = ?"
            params.append(status)
        sql += " ORDER BY created_at DESC, rowid DESC"
        with self.ledger.conn:
            rows = self.ledger.conn.execute(sql, params).fetchall()
        return [self._row_to_quarantine(dict(row)) for row in rows]

    def ingest_dataset(
        self,
        connector_id: str,
        source_record_id: str,
        payload: dict[str, Any],
        *,
        source_version: str | None = None,
        sync_batch_id: str | None = None,
        cursor: str | None = None,
        received_at: str | None = None,
    ) -> dict[str, Any]:
        if not connector_id or not str(connector_id).strip():
            raise ValueError("connectorId 不能为空")
        if not source_record_id or not str(source_record_id).strip():
            raise ValueError("sourceRecordId 不能为空")
        payload = payload if isinstance(payload, dict) else {}
        normalized_version = self._normalize_source_version(payload, source_version)
        payload_sha = hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()
        now = received_at or _utc_now()
        auto_batch = sync_batch_id is None
        batch_id = sync_batch_id or f"sb-{uuid.uuid4().hex[:12]}"
        with self.ledger.conn:
            if auto_batch:
                self.ledger.conn.execute(
                    """
                    INSERT INTO integration_sync_batches (
                        sync_batch_id, connector_id, operation, environment, started_at, finished_at,
                        status, cursor_before, cursor_after, records_received, records_created,
                        records_duplicate, records_rejected, error_message
                    ) VALUES (?, ?, 'ingest_dataset', ?, ?, NULL, 'RUNNING', NULL, NULL, 0, 0, 0, 0, NULL)
                    """,
                    (batch_id, connector_id, self.environment, now),
                )
            else:
                batch_row = self.ledger.conn.execute(
                    "SELECT * FROM integration_sync_batches WHERE sync_batch_id = ?", (batch_id,)
                ).fetchone()
                if batch_row is None:
                    raise KeyError(f"同步批次不存在: {batch_id}")
                if batch_row["connector_id"] != connector_id:
                    raise ValueError("同步批次与 connectorId 不匹配")

            existing_row = self.ledger.conn.execute(
                """
                SELECT * FROM integration_datasets
                WHERE connector_id = ? AND source_record_id = ? AND source_version = ?
                """,
                (connector_id, source_record_id, normalized_version),
            ).fetchone()
            if existing_row is not None:
                existing = dict(existing_row)
                payload_conflict = existing.get("payload_sha256") != payload_sha
                duplicate = True
                created = False
                dataset_id = existing["dataset_id"]
                if payload_conflict:
                    conflict_payload = {"incomingPayload": payload}
                    self._record_quarantine(
                        connector_id=connector_id,
                        dataset_id=dataset_id,
                        mapping_version=None,
                        source_record_id=source_record_id,
                        source_version=normalized_version,
                        stage="DATASET_IDENTITY",
                        error_code="E_DATASET_VERSION_CONFLICT",
                        message="相同 connector_id + source_record_id + source_version 的载荷摘要不一致，保留首次记录并隔离冲突",
                        payload=conflict_payload,
                    )
                    self.ledger.conn.execute(
                        "UPDATE integration_datasets SET identity_status = 'CONFLICT' WHERE dataset_id = ?",
                        (dataset_id,),
                    )
                    existing["identity_status"] = "CONFLICT"
                self.ledger.conn.execute(
                    """
                    UPDATE integration_sync_batches
                    SET records_received = records_received + 1,
                        records_duplicate = records_duplicate + 1
                    WHERE sync_batch_id = ?
                    """,
                    (batch_id,),
                )
                result = self._row_to_dataset(existing)
                result.update(
                    {
                        "duplicate": True,
                        "created": False,
                        "payloadConflict": payload_conflict,
                        "syncBatchId": batch_id,
                    }
                )
            else:
                dataset_id = f"ds-{uuid.uuid4().hex[:12]}"
                self.ledger.conn.execute(
                    """
                    INSERT INTO integration_datasets (
                        dataset_id, connector_id, source_record_id, payload_json, received_at,
                        source_version, sync_batch_id, source_cursor, payload_sha256, identity_status
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'ACCEPTED')
                    """,
                    (
                        dataset_id,
                        connector_id,
                        source_record_id,
                        json.dumps(_mask_secrets(payload), ensure_ascii=False, sort_keys=True),
                        now,
                        normalized_version,
                        batch_id,
                        cursor,
                        payload_sha,
                    ),
                )
                self.ledger.conn.execute(
                    """
                    UPDATE integration_sync_batches
                    SET records_received = records_received + 1,
                        records_created = records_created + 1,
                        cursor_after = COALESCE(?, cursor_after)
                    WHERE sync_batch_id = ?
                    """,
                    (cursor, batch_id),
                )
                row = self.ledger.conn.execute(
                    "SELECT * FROM integration_datasets WHERE dataset_id = ?", (dataset_id,)
                ).fetchone()
                result = self._row_to_dataset(dict(row))
                result.update({"duplicate": False, "created": True, "payloadConflict": False})
                created = True

            if auto_batch:
                self.ledger.conn.execute(
                    "UPDATE integration_sync_batches SET status = ?, finished_at = ?, cursor_after = ? WHERE sync_batch_id = ?",
                    ("SUCCEEDED", _utc_now(), cursor, batch_id),
                )
        return result

    def list_datasets(
        self,
        *,
        connector_id: str | None = None,
        source_record_id: str | None = None,
        source_version: str | None = None,
    ) -> list[dict[str, Any]]:
        sql = "SELECT * FROM integration_datasets WHERE 1=1"
        params: list[Any] = []
        for column, value in (
            ("connector_id", connector_id),
            ("source_record_id", source_record_id),
            ("source_version", source_version),
        ):
            if value is not None:
                sql += f" AND {column} = ?"
                params.append(value)
        sql += " ORDER BY received_at DESC, rowid DESC"
        with self.ledger.conn:
            rows = self.ledger.conn.execute(sql, params).fetchall()
        return [self._row_to_dataset(dict(row)) for row in rows]

    def sync_records(
        self,
        connector_id: str,
        records: list[dict[str, Any]],
        *,
        operation: str = "sync",
        cursor: str | None = None,
        actor: str = "integration-operator",
    ) -> dict[str, Any]:
        """将外部记录列表写入同步批次并执行数据集幂等接收。"""
        batch = self.begin_sync_batch(connector_id, operation=operation)
        created = duplicate = rejected = 0
        results: list[dict[str, Any]] = []
        for index, item in enumerate(records):
            if isinstance(item, dict) and isinstance(item.get("payload"), dict) and (
                "sourceRecordId" in item or "source_record_id" in item
            ):
                payload = item["payload"]
                source_record_id = str(item.get("sourceRecordId") or item.get("source_record_id"))
                source_version = item.get("sourceVersion") or item.get("source_version")
            else:
                payload = item if isinstance(item, dict) else {"value": item}
                source_record_id = str(
                    payload.get("sourceRecordId")
                    or payload.get("workOrderId")
                    or payload.get("id")
                    or f"record-{index + 1}"
                )
                source_version = None
            try:
                result = self.ingest_dataset(
                    connector_id,
                    source_record_id,
                    payload,
                    source_version=source_version,
                    sync_batch_id=batch["syncBatchId"],
                    cursor=cursor,
                )
                results.append(result)
                if result["created"]:
                    created += 1
                else:
                    duplicate += 1
            except Exception as exc:  # noqa: BLE001
                rejected += 1
                with self.ledger.conn:
                    self._record_quarantine(
                        connector_id=connector_id,
                        dataset_id=None,
                        mapping_version=None,
                        source_record_id=source_record_id,
                        source_version=str(source_version or "1"),
                        stage="DATASET_INGEST",
                        error_code="E_DATASET_REJECTED",
                        message=str(exc),
                        payload=payload,
                    )
                    self.ledger.conn.execute(
                        "UPDATE integration_sync_batches SET records_received = records_received + 1, records_rejected = records_rejected + 1 WHERE sync_batch_id = ?",
                        (batch["syncBatchId"],),
                    )
        if cursor is not None:
            with self.ledger.conn:
                self._set_sync_cursor(connector_id, cursor=cursor, last_batch_id=batch["syncBatchId"])
        final_status = "PARTIAL" if rejected else "SUCCEEDED"
        finished = self.finish_sync_batch(batch["syncBatchId"], status=final_status, cursor_after=cursor)
        with self.ledger.conn:
            write_audit_record(
                self.ledger.conn,
                tx_id=f"tx-sync-{uuid.uuid4().hex[:16]}",
                action="INTEGRATION_SYNC_BATCH",
                actor=actor,
                target_kind="IntegrationSyncBatch",
                target_id=batch["syncBatchId"],
                target_revision="v1",
                before_state=None,
                after_state={
                    "connectorId": connector_id,
                    "operation": operation,
                    "status": final_status,
                    "recordsCreated": created,
                    "recordsDuplicate": duplicate,
                    "recordsRejected": rejected,
                    "cursor": cursor,
                },
                recorded_at=_utc_now(),
            )
        return {
            "batch": finished,
            "records": results,
            "created": created,
            "duplicate": duplicate,
            "rejected": rejected,
            "cursor": cursor,
        }

    def sync_incremental(
        self,
        connector_id: str,
        *,
        operation: str = "incremental-work-orders",
        payload: dict[str, Any] | None = None,
        cursor: str | None = None,
        actor: str = "integration-operator",
    ) -> dict[str, Any]:
        """调用连接器增量读接口，按游标幂等接收记录并推进游标。"""
        record = self._connectors.get(connector_id)
        if not record:
            raise KeyError(f"未注册连接器: {connector_id}")
        caps = set(record.get("capabilities") or []) - {"invoke", "health", "pagination"}
        if caps and "incremental" not in caps and "read" not in caps:
            raise ValueError(f"连接器 {connector_id} 未声明 incremental 或 read 能力")
        current_cursor = cursor if cursor is not None else self.get_sync_cursor(connector_id).get("cursor")
        batch = self.begin_sync_batch(connector_id, operation=operation, cursor_before=current_cursor)
        call_payload = copy.deepcopy(payload or {})
        if current_cursor is not None:
            call_payload.setdefault("cursor", current_cursor)
        try:
            response = record["handler"](operation, call_payload)
        except Exception as exc:  # noqa: BLE001
            classification = _classify_external_error(exc, operation_kind="read")
            finished = self.finish_sync_batch(
                batch["syncBatchId"],
                status="FAILED",
                error_message=f"{classification.category}: {classification.message}",
            )
            return {
                "batch": finished,
                "records": [],
                "created": 0,
                "duplicate": 0,
                "rejected": 0,
                "cursor": current_cursor,
                "errorCode": classification.code,
                "errorCategory": classification.category,
            }
        if isinstance(response, list):
            items = response
            next_cursor = None
        elif isinstance(response, dict):
            items = response.get("items")
            if items is None:
                items = response.get("records")
            if items is None:
                items = response.get("data") if isinstance(response.get("data"), list) else []
            next_cursor = response.get("nextCursor") or response.get("next_cursor") or response.get("cursor")
        else:
            items = []
            next_cursor = None
        created = duplicate = rejected = 0
        results: list[dict[str, Any]] = []
        for index, item in enumerate(items or []):
            if isinstance(item, dict) and isinstance(item.get("payload"), dict) and (
                "sourceRecordId" in item or "source_record_id" in item
            ):
                inner_payload = item["payload"]
                source_record_id = str(item.get("sourceRecordId") or item.get("source_record_id") or f"item-{index + 1}")
                source_version = item.get("sourceVersion") or item.get("source_version")
            else:
                inner_payload = item if isinstance(item, dict) else {"value": item}
                source_record_id = str(
                    inner_payload.get("sourceRecordId")
                    or inner_payload.get("workOrderId")
                    or inner_payload.get("id")
                    or f"item-{index + 1}"
                )
                source_version = inner_payload.get("sourceVersion") or inner_payload.get("source_version")
            try:
                result = self.ingest_dataset(
                    connector_id,
                    source_record_id,
                    inner_payload,
                    source_version=source_version,
                    sync_batch_id=batch["syncBatchId"],
                    cursor=next_cursor or current_cursor,
                )
                results.append(result)
                if result["created"]:
                    created += 1
                else:
                    duplicate += 1
            except Exception as exc:  # noqa: BLE001
                rejected += 1
                with self.ledger.conn:
                    self._record_quarantine(
                        connector_id=connector_id,
                        dataset_id=None,
                        mapping_version=None,
                        source_record_id=source_record_id,
                        source_version=str(source_version or "1"),
                        stage="SYNC_INGEST",
                        error_code="E_SYNC_ITEM_REJECTED",
                        message=str(exc),
                        payload=inner_payload,
                    )
                    self.ledger.conn.execute(
                        "UPDATE integration_sync_batches SET records_received = records_received + 1, records_rejected = records_rejected + 1 WHERE sync_batch_id = ?",
                        (batch["syncBatchId"],),
                    )
        # 游标提交契约（v0.7 §7）：仅当整批全部成功入账时才推进并持久化游标。
        # PARTIAL（存在拒收记录）时保留旧游标，下一次同步会从旧游标重放；
        # 已成功记录依靠数据集幂等身份去重，未成功记录不会因游标前移而丢失。
        if rejected == 0:
            effective_cursor = next_cursor if next_cursor is not None else current_cursor
            if effective_cursor is not None:
                with self.ledger.conn:
                    self._set_sync_cursor(
                        connector_id,
                        cursor=effective_cursor,
                        last_batch_id=batch["syncBatchId"],
                        source_cursor=next_cursor,
                    )
        else:
            effective_cursor = current_cursor
        final_status = "PARTIAL" if rejected else "SUCCEEDED"
        finished = self.finish_sync_batch(batch["syncBatchId"], status=final_status, cursor_after=effective_cursor)
        with self.ledger.conn:
            write_audit_record(
                self.ledger.conn,
                tx_id=f"tx-sync-{uuid.uuid4().hex[:16]}",
                action="INTEGRATION_SYNC_BATCH",
                actor=actor,
                target_kind="IntegrationSyncBatch",
                target_id=batch["syncBatchId"],
                target_revision="v1",
                before_state=None,
                after_state={
                    "connectorId": connector_id,
                    "operation": operation,
                    "status": final_status,
                    "recordsCreated": created,
                    "recordsDuplicate": duplicate,
                    "recordsRejected": rejected,
                    "cursorBefore": current_cursor,
                    "cursorAfter": effective_cursor,
                },
                recorded_at=_utc_now(),
            )
        return {
            "batch": finished,
            "records": results,
            "created": created,
            "duplicate": duplicate,
            "rejected": rejected,
            "cursor": effective_cursor,
            "nextCursor": next_cursor,
        }

    # ------------------------------------------------------------------
    # 映射校验、确认审计、转换执行、候选与权威边界
    # ------------------------------------------------------------------
    _SOURCE_PATH_SEGMENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\[\d+\])*$")

    def _allowed_target_fields(self, target_kind: str) -> set[str]:
        authority = self._matrix.get("objectAuthorities", {}).get(target_kind)
        if not authority:
            return set()
        identity_fields = {"id", "revision", *_PRIMARY_ID_FIELDS.get(target_kind, ())}
        return set((authority.get("fieldSources") or {}).keys()) | set(authority.get("writeScope") or []) | identity_fields

    def _assembly_config(self, target_kind: str) -> dict[str, Any]:
        authority = self._matrix.get("objectAuthorities", {}).get(target_kind)
        if not isinstance(authority, dict):
            return {}
        assembly = authority.get("assembly")
        return assembly if isinstance(assembly, dict) else {}

    def _computed_fields_config(self, target_kind: str) -> dict[str, Any]:
        computed = self._assembly_config(target_kind).get("computedFields")
        return computed if isinstance(computed, dict) else {}

    def _required_domain_fields(self, target_kind: str) -> set[str]:
        facts = _core_schema_facts(
            target_kind,
            Path(__file__).resolve().parents[1] / "profiles" / "schemas",
        )
        if facts is None:
            return set()
        return facts[0] - _BASE_ENTITY_METADATA_FIELDS

    def _assembly_mode(self, target_kind: str) -> str:
        return str(self._assembly_config(target_kind).get("mode") or "single_source")

    def _validate_source_path(self, source_path: str) -> list[str]:
        errors: list[str] = []
        if not isinstance(source_path, str) or not source_path.strip():
            return ["sourcePath 必须为非空字符串"]
        segments = source_path.split(".")
        for segment in segments:
            if not self._SOURCE_PATH_SEGMENT_RE.match(segment):
                errors.append(f"sourcePath 段非法: {segment!r}")
        return errors

    def validate_mapping_definition(
        self,
        connector_id: str,
        source_path: str,
        target_kind: str,
        target_field: str,
        *,
        mapping_version: str = "v1",
        transform: dict[str, Any] | None = None,
        enum_map: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        errors: list[dict[str, Any]] = []

        def add(field: str, message: str) -> None:
            errors.append({"field": field, "message": message})

        if not connector_id or connector_id not in self._connectors:
            add("connectorId", f"连接器未注册: {connector_id!r}")
        if not mapping_version or not str(mapping_version).strip():
            add("mappingVersion", "mappingVersion 不能为空")
        for message in self._validate_source_path(source_path):
            add("sourcePath", message)
        authorities = self._matrix.get("objectAuthorities", {})
        if target_kind not in authorities:
            add("targetKind", f"目标对象类型不在权威归属矩阵中: {target_kind!r}")
            allowed_fields: set[str] = set()
        else:
            allowed_fields = self._allowed_target_fields(target_kind)
            computed_fields = self._computed_fields_config(target_kind)
            if target_field in computed_fields:
                errors.append(
                    {
                        "field": "targetField",
                        "code": E_ASSEMBLY_COMPUTED_FIELD_READONLY,
                        "message": f"目标字段 {target_field!r} 是系统自动计算字段（只读），禁止外部连接器映射写入",
                    }
                )
            elif target_field not in allowed_fields:
                add("targetField", f"目标字段 {target_field!r} 不属于 {target_kind} 的权威字段或控制面写作用域")
        if transform is None:
            transform = {}
        if not isinstance(transform, dict):
            add("transform", "transform 必须为对象")
            transform = {}
        else:
            for key, value in transform.items():
                if key not in SUPPORTED_TRANSFORMS:
                    add(f"transform.{key}", f"不支持的转换规则: {key!r}")
                    continue
                expected = SUPPORTED_TRANSFORMS[key]
                if not isinstance(value, expected) or (expected == (bool,) and not isinstance(value, bool)):
                    add(f"transform.{key}", f"转换规则 {key!r} 的值类型非法")
                if key == "replace":
                    if isinstance(value, dict):
                        if not isinstance(value.get("old"), str) or not isinstance(value.get("new"), str):
                            add("transform.replace", "replace 对象必须包含字符串 old 与 new")
                    elif isinstance(value, list):
                        if len(value) != 2 or not all(isinstance(v, str) for v in value):
                            add("transform.replace", "replace 列表必须为 [old, new] 两个字符串")
        if target_kind == "WorkOrder" and target_field == "frozenToleranceSpecs" and "default" in transform:
            tolerance_report = validate_tolerance_specs(
                transform.get("default"),
                path="$.mapping.transform.default",
            )
            for issue in tolerance_report.issues:
                errors.append(
                    {
                        "field": "transform.default",
                        "code": issue.code,
                        "message": issue.message,
                    }
                )
        if enum_map is None:
            enum_map = {}
        if not isinstance(enum_map, dict):
            add("enumMap", "enumMap 必须为对象")
        else:
            for key, value in enum_map.items():
                if not isinstance(key, str) or not key.strip():
                    add("enumMap", "enumMap 的键必须为非空字符串")
                if isinstance(value, (dict, list)) or value is None:
                    add(f"enumMap.{key}", "enumMap 的值必须为标量")
        return {
            "passed": not errors,
            "errors": errors,
            "connectorId": connector_id,
            "mappingVersion": mapping_version,
            "sourcePath": source_path,
            "targetKind": target_kind,
            "targetField": target_field,
            "transform": transform,
            "enumMap": enum_map,
        }

    def save_mapping(
        self,
        *,
        connector_id: str,
        source_path: str,
        target_kind: str,
        target_field: str,
        mapping_version: str = "v1",
        transform: dict[str, Any] | None = None,
        enum_map: dict[str, Any] | None = None,
        actor: str = "data-steward",
    ) -> dict[str, Any]:
        validation = self.validate_mapping_definition(
            connector_id,
            source_path,
            target_kind,
            target_field,
            mapping_version=mapping_version,
            transform=transform,
            enum_map=enum_map,
        )
        if not validation["passed"]:
            parts = []
            for item in validation["errors"]:
                code_prefix = f"[{item['code']}] " if item.get("code") else ""
                parts.append(f"{item['field']}: {code_prefix}{item['message']}")
            message = "; ".join(parts)
            raise ValueError(f"映射校验失败: {message}")
        mapping_id = f"map-{uuid.uuid4().hex[:12]}"
        now = _utc_now()
        with self.ledger.conn:
            self.ledger.conn.execute(
                """
                INSERT INTO integration_mappings (
                    mapping_id, connector_id, source_path, target_kind, target_field,
                    mapping_version, transform_json, enum_map_json, status, created_at,
                    confirmed_by, confirmed_at, validation_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'DRAFT', ?, NULL, NULL, ?)
                """,
                (
                    mapping_id,
                    connector_id,
                    source_path,
                    target_kind,
                    target_field,
                    mapping_version,
                    json.dumps(transform or {}, ensure_ascii=False, sort_keys=True),
                    json.dumps(enum_map or {}, ensure_ascii=False, sort_keys=True),
                    now,
                    json.dumps(validation, ensure_ascii=False, sort_keys=True),
                ),
            )
            write_audit_record(
                self.ledger.conn,
                tx_id=f"tx-map-{uuid.uuid4().hex[:16]}",
                action="SAVE_INTEGRATION_MAPPING",
                actor=actor,
                target_kind="IntegrationMapping",
                target_id=mapping_id,
                target_revision=mapping_version,
                before_state=None,
                after_state={
                    "connectorId": connector_id,
                    "sourcePath": source_path,
                    "targetKind": target_kind,
                    "targetField": target_field,
                    "mappingVersion": mapping_version,
                    "status": "DRAFT",
                    "validationPassed": True,
                },
                recorded_at=now,
            )
        return self.get_mapping(mapping_id)

    def _row_to_mapping(self, row: dict[str, Any]) -> dict[str, Any]:
        return {
            "mappingId": row["mapping_id"],
            "connectorId": row["connector_id"],
            "sourcePath": row["source_path"],
            "targetKind": row["target_kind"],
            "targetField": row["target_field"],
            "mappingVersion": row["mapping_version"],
            "transform": _json_loads(row.get("transform_json"), {}) or {},
            "enumMap": _json_loads(row.get("enum_map_json"), {}) or {},
            "status": row["status"],
            "createdAt": row["created_at"],
            "confirmedBy": row.get("confirmed_by"),
            "confirmedAt": row.get("confirmed_at"),
            "validation": _json_loads(row.get("validation_json"), None),
        }

    def get_mapping(self, mapping_id: str) -> dict[str, Any]:
        with self.ledger.conn:
            row = self.ledger.conn.execute(
                "SELECT * FROM integration_mappings WHERE mapping_id = ?", (mapping_id,)
            ).fetchone()
        if row is None:
            raise KeyError(f"映射不存在: {mapping_id}")
        return self._row_to_mapping(dict(row))

    def list_mappings(
        self,
        connector_id: str | None = None,
        mapping_version: str | None = None,
        target_kind: str | None = None,
    ) -> list[dict[str, Any]]:
        sql = "SELECT * FROM integration_mappings WHERE 1=1"
        params: list[Any] = []
        for column, value in (
            ("connector_id", connector_id),
            ("mapping_version", mapping_version),
            ("target_kind", target_kind),
        ):
            if value is not None:
                sql += f" AND {column} = ?"
                params.append(value)
        sql += " ORDER BY created_at, rowid"
        with self.ledger.conn:
            rows = self.ledger.conn.execute(sql, params).fetchall()
        return [self._row_to_mapping(dict(row)) for row in rows]

    def confirm_mapping(self, mapping_id: str, *, actor: str = "data-steward") -> dict[str, Any]:
        with self.ledger.conn:
            row = self.ledger.conn.execute(
                "SELECT * FROM integration_mappings WHERE mapping_id = ?", (mapping_id,)
            ).fetchone()
            if row is None:
                raise KeyError(f"映射不存在: {mapping_id}")
            current = dict(row)
            if current["status"] == "CONFIRMED":
                return self._row_to_mapping(current)
            validation = self.validate_mapping_definition(
                current["connector_id"],
                current["source_path"],
                current["target_kind"],
                current["target_field"],
                mapping_version=current["mapping_version"],
                transform=_json_loads(current.get("transform_json"), {}) or {},
                enum_map=_json_loads(current.get("enum_map_json"), {}) or {},
            )
            if not validation["passed"]:
                message = "; ".join(f"{item['field']}: {item['message']}" for item in validation["errors"])
                raise ValueError(f"映射确认校验失败: {message}")
            now = _utc_now()
            self.ledger.conn.execute(
                """
                UPDATE integration_mappings
                SET status = 'CONFIRMED', confirmed_by = ?, confirmed_at = ?, validation_json = ?
                WHERE mapping_id = ?
                """,
                (actor, now, json.dumps(validation, ensure_ascii=False, sort_keys=True), mapping_id),
            )
            write_audit_record(
                self.ledger.conn,
                tx_id=f"tx-map-{uuid.uuid4().hex[:16]}",
                action="CONFIRM_INTEGRATION_MAPPING",
                actor=actor,
                target_kind="IntegrationMapping",
                target_id=mapping_id,
                target_revision=current["mapping_version"],
                before_state={"status": current["status"], "confirmedBy": current.get("confirmed_by")},
                after_state={
                    "status": "CONFIRMED",
                    "connectorId": current["connector_id"],
                    "targetKind": current["target_kind"],
                    "targetField": current["target_field"],
                    "mappingVersion": current["mapping_version"],
                    "validationPassed": True,
                },
                recorded_at=now,
            )
        return self.get_mapping(mapping_id)

    @staticmethod
    def _parse_source_path(source_path: str) -> list[str | int]:
        tokens: list[str | int] = []
        for segment in source_path.split("."):
            match = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)(.*)$", segment)
            if not match:
                raise ValueError(f"sourcePath 非法: {source_path!r}")
            tokens.append(match.group(1))
            for index_match in re.finditer(r"\[(\d+)\]", match.group(2) or ""):
                tokens.append(int(index_match.group(1)))
        return tokens

    _MISSING = object()

    def _extract_value(self, payload: Any, source_path: str) -> Any:
        current = payload
        for token in self._parse_source_path(source_path):
            if isinstance(token, int):
                if not isinstance(current, list) or token >= len(current):
                    return self._MISSING
                current = current[token]
            else:
                if not isinstance(current, dict) or token not in current:
                    return self._MISSING
                current = current[token]
        return current

    def _validate_field_value(self, target_field: str, value: Any) -> None:
        if target_field in _NUMERIC_FIELDS:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"字段 {target_field} 需要数值类型，得到 {type(value).__name__}")
            if target_field == "targetQuantity" and value <= 0:
                raise ValueError("字段 targetQuantity 必须为大于 0 的数值")
        elif target_field in _STRING_FIELDS:
            if not isinstance(value, str):
                raise ValueError(f"字段 {target_field} 需要字符串类型，得到 {type(value).__name__}")
        elif target_field in _DATE_FIELDS:
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"字段 {target_field} 需要非空日期时间字符串")
        if target_field in _BUSINESS_CODE_FIELDS:
            ok, message = validate_business_code_value(value, field=target_field)
            if not ok:
                raise ValueError(f"{E_BUSINESS_CODE_INVALID}: {message}")
        if isinstance(value, (dict, list)) and target_field not in (
            "evidenceRefs",
            "tags",
            "attributes",
            "parameters",
            "notes",
            "operations",
            "workPoints",
            "frozenToleranceSpecs",
            "adoptedProcessStandards",
            "adoptedBopRouteRef",
            "adoptedOperationRef",
            "capabilityTags",
            "hierarchyScope",
            "requiredRoleCapabilities",
            "standardRefs",
            "workPointTemplates",
            "phases",
            "shifts",
            "exceptions",
        ):
            raise ValueError(f"字段 {target_field} 不接受嵌套对象或数组作为标量值")

    def _apply_transform(self, value: Any, transform: dict[str, Any], enum_map: dict[str, Any], target_field: str) -> Any:
        if value is self._MISSING:
            if "default" in transform:
                value = copy.deepcopy(transform["default"])
            elif transform.get("required"):
                raise ValueError(f"必填字段缺失: {target_field}")
            else:
                return self._MISSING
        if value is None:
            if "default" in transform:
                value = copy.deepcopy(transform["default"])
            elif transform.get("required"):
                raise ValueError(f"必填字段为空: {target_field}")
            else:
                return None
        if transform.get("trim") and isinstance(value, str):
            value = value.strip()
        if transform.get("lowercase") and isinstance(value, str):
            value = value.lower()
        if transform.get("uppercase") and isinstance(value, str):
            value = value.upper()
        if "replace" in transform and isinstance(value, str):
            replacement = transform["replace"]
            if isinstance(replacement, dict):
                value = value.replace(replacement.get("old", ""), replacement.get("new", ""))
            elif isinstance(replacement, list) and len(replacement) == 2:
                value = value.replace(replacement[0], replacement[1])
        if enum_map:
            key = str(value) if not isinstance(value, str) else value
            if key in enum_map:
                value = enum_map[key]
            elif isinstance(value, str) and value.strip() in enum_map:
                value = enum_map[value.strip()]
            else:
                raise ValueError(f"枚举映射未命中: {target_field}={value!r}")
        if isinstance(value, str) and transform.get("prefix"):
            value = f"{transform['prefix']}{value}"
        if isinstance(value, str) and transform.get("suffix"):
            value = f"{value}{transform['suffix']}"
        if transform.get("number"):
            if isinstance(value, bool):
                raise ValueError(f"字段 {target_field} 无法转换为数值")
            try:
                number = float(value)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"字段 {target_field} 无法转换为数值: {value!r}") from exc
            value = int(number) if number.is_integer() else number
        if transform.get("integer"):
            if isinstance(value, bool):
                raise ValueError(f"字段 {target_field} 无法转换为整数")
            try:
                value = int(float(value)) if isinstance(value, str) else int(value)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"字段 {target_field} 无法转换为整数: {value!r}") from exc
        if transform.get("boolean"):
            if isinstance(value, bool):
                pass
            elif isinstance(value, str) and value.strip().lower() in ("true", "1", "yes", "y"):
                value = True
            elif isinstance(value, str) and value.strip().lower() in ("false", "0", "no", "n"):
                value = False
            else:
                raise ValueError(f"字段 {target_field} 无法转换为布尔值: {value!r}")
        if transform.get("required") and (value is None or value == ""):
            raise ValueError(f"必填字段转换后为空: {target_field}")
        self._validate_field_value(target_field, value)
        return value

    def _resolve_target_kind(self, dataset_payload: dict[str, Any], target_kinds: list[str]) -> str:
        declared_kind = dataset_payload.get("kind") or dataset_payload.get("objectKind")
        if declared_kind:
            if declared_kind in target_kinds:
                return str(declared_kind)
            if len(target_kinds) == 1:
                return target_kinds[0]
            raise ValueError(f"数据集声明的对象类型 {declared_kind!r} 与已确认映射目标类型不一致")
        if len(target_kinds) == 1:
            return target_kinds[0]
        if not target_kinds:
            raise ValueError("没有已确认的映射规则")
        raise ValueError(f"存在多个目标类型映射，数据集缺少 kind/objectKind 标识: {target_kinds}")

    def execute_mapping(
        self,
        connector_id: str,
        *,
        mapping_version: str = "v1",
        actor: str = "data-steward",
        dataset_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        """执行已确认映射，生成只读候选；校验失败的数据集进入隔离区。"""
        if connector_id not in self._connectors:
            raise KeyError(f"未注册连接器: {connector_id}")
        mappings = self.list_mappings(connector_id=connector_id, mapping_version=mapping_version)
        confirmed = [m for m in mappings if m["status"] == "CONFIRMED"]
        if not confirmed:
            raise ValueError("没有已确认的映射，不能执行转换")
        for mapping in confirmed:
            validation = self.validate_mapping_definition(
                mapping["connectorId"],
                mapping["sourcePath"],
                mapping["targetKind"],
                mapping["targetField"],
                mapping_version=mapping["mappingVersion"],
                transform=mapping["transform"],
                enum_map=mapping["enumMap"],
            )
            if not validation["passed"]:
                message = "; ".join(f"{item['field']}: {item['message']}" for item in validation["errors"])
                raise ValueError(f"已确认映射配置无效: {message}")
        datasets = self.list_datasets(connector_id=connector_id)
        if dataset_ids is not None:
            wanted = set(dataset_ids)
            datasets = [item for item in datasets if item["datasetId"] in wanted]
        execution_id = f"mex-{uuid.uuid4().hex[:12]}"
        executed_at = _utc_now()
        targets_by_kind: dict[str, list[dict[str, Any]]] = {}
        for mapping in confirmed:
            targets_by_kind.setdefault(mapping["targetKind"], []).append(mapping)
        candidate_ids: list[str] = []
        candidates: list[dict[str, Any]] = []
        quarantined: list[dict[str, Any]] = []
        duplicate_candidates = 0

        with self.ledger.conn:
            for dataset in datasets:
                dataset_id = dataset["datasetId"]
                source_record_id = dataset["sourceRecordId"]
                source_version = dataset["sourceVersion"]
                payload = dataset["payload"]
                try:
                    target_kind = self._resolve_target_kind(payload, list(targets_by_kind.keys()))
                except ValueError as exc:
                    quarantined.append(
                        self._record_quarantine(
                            connector_id=connector_id,
                            dataset_id=dataset_id,
                            mapping_version=mapping_version,
                            source_record_id=source_record_id,
                            source_version=source_version,
                            stage="MAPPING_TARGET_KIND",
                            error_code="E_MAPPING_TARGET_KIND_INVALID",
                            message=str(exc),
                            payload=payload,
                        )
                    )
                    continue
                mapping_rows = targets_by_kind[target_kind]
                candidate_fields: dict[str, Any] = {}
                errors: list[tuple[str, str, str]] = []
                for mapping in mapping_rows:
                    try:
                        raw_value = self._extract_value(payload, mapping["sourcePath"])
                        transformed = self._apply_transform(
                            raw_value,
                            mapping["transform"] or {},
                            mapping["enumMap"] or {},
                            mapping["targetField"],
                        )
                        if transformed is self._MISSING:
                            continue
                        candidate_fields[mapping["targetField"]] = transformed
                    except ValueError as exc:
                        errors.append((mapping["targetField"], mapping["sourcePath"], str(exc)))
                if errors:
                    quarantine_error_code = (
                        E_BUSINESS_CODE_INVALID
                        if any(msg.startswith(f"{E_BUSINESS_CODE_INVALID}:") for _f, _p, msg in errors)
                        else "E_MAPPING_VALIDATION"
                    )
                    quarantine = self._record_quarantine(
                        connector_id=connector_id,
                        dataset_id=dataset_id,
                        mapping_version=mapping_version,
                        source_record_id=source_record_id,
                        source_version=source_version,
                        stage="MAPPING_TRANSFORM",
                        error_code=quarantine_error_code,
                        message="; ".join(f"{field}<-{path}: {message}" for field, path, message in errors),
                        payload={"errors": [{"field": f, "sourcePath": p, "message": m} for f, p, m in errors], "payload": payload},
                    )
                    quarantined.append(quarantine)
                    continue
                primary_fields = _PRIMARY_ID_FIELDS.get(target_kind, ("id",))
                target_id = None
                if "id" in candidate_fields:
                    target_id = candidate_fields.pop("id")
                if target_id is None:
                    for field_name in primary_fields:
                        if candidate_fields.get(field_name) is not None:
                            target_id = candidate_fields[field_name]
                            break
                if target_id is None:
                    for field_name in primary_fields:
                        if payload.get(field_name) is not None:
                            target_id = payload.get(field_name)
                            break
                if target_id is None:
                    target_id = payload.get("id") or source_record_id
                target_id = str(target_id).strip()
                if not target_id:
                    quarantined.append(
                        self._record_quarantine(
                            connector_id=connector_id,
                            dataset_id=dataset_id,
                            mapping_version=mapping_version,
                            source_record_id=source_record_id,
                            source_version=source_version,
                            stage="MAPPING_IDENTITY",
                            error_code="E_MAPPING_TARGET_ID_MISSING",
                            message=f"无法为 {target_kind} 解析目标对象主键 id",
                            payload=payload,
                        )
                    )
                    continue

                connector_meta = self._connectors.get(connector_id, {})
                declared_origin = payload.get("dataOrigin") or payload.get("data_origin")
                enforced_origin = connector_meta.get("enforcedDataOrigin")
                origin_downgraded = False
                if enforced_origin:
                    if declared_origin is not None and declared_origin != enforced_origin:
                        quarantined.append(
                            self._record_quarantine(
                                connector_id=connector_id,
                                dataset_id=dataset_id,
                                mapping_version=mapping_version,
                                source_record_id=source_record_id,
                                source_version=source_version,
                                stage="MAPPING_GOVERNANCE",
                                error_code=E_GOV_ORIGIN_OVERRIDE_FORBIDDEN,
                                message="数据来源声明与连接器配置不一致，已隔离",
                                payload={
                                    "connectorId": connector_id,
                                    "enforcedDataOrigin": enforced_origin,
                                    "declaredDataOrigin": declared_origin,
                                    "sourceRecordId": source_record_id,
                                    "payload": _mask_secrets(payload) if isinstance(payload, dict) else payload,
                                },
                            )
                        )
                        continue
                    data_origin = enforced_origin
                elif declared_origin == "production":
                    # 未配置连接器级来源信任锚点时，报文不得自报升级为生产来源。
                    data_origin = "synthetic_demo"
                    origin_downgraded = True
                elif declared_origin in ("synthetic_demo", "simulation"):
                    data_origin = declared_origin
                else:
                    data_origin = (
                        "simulation"
                        if str(payload.get("source") or "").lower() == "simulated"
                        or str(payload.get("sourceSystem") or "").upper().startswith("SIM")
                        else "synthetic_demo"
                    )
                # T06 边界：模拟器/合成数据不得在候选阶段被标为 approved/field_verified。
                authority_status = "candidate_not_approved"
                if data_origin == "production":
                    requested_status = payload.get("authorityStatus")
                    if requested_status in ("approved", "field_verified", "candidate_not_approved"):
                        authority_status = requested_status
                revision = payload.get("revision") or f"rev-{source_version}"
                candidate_obj = {
                    "kind": target_kind,
                    "id": target_id,
                    "revision": str(revision),
                    "dataOrigin": data_origin,
                    "authorityStatus": authority_status,
                    "temporalGroup": payload.get("temporalGroup") or "historical_current_state",
                    "source": payload.get("source") or ("simulated" if data_origin == "simulation" else "integration"),
                    "sourceSystem": payload.get("sourceSystem") or connector_meta.get("systemKind") or "UNKNOWN",
                    "sourceRecordId": source_record_id,
                    "sourceVersion": source_version,
                    "occurredAt": payload.get("occurredAt") or payload.get("receivedAt") or dataset["receivedAt"],
                    "receivedAt": payload.get("receivedAt") or dataset["receivedAt"],
                    "recordedAt": executed_at,
                    "mappingRef": f"{connector_id}:{mapping_version}",
                    "connectorId": connector_id,
                    "mappingVersion": mapping_version,
                }
                if origin_downgraded:
                    candidate_obj["originDowngraded"] = True
                if isinstance(payload.get("sourceLocation"), dict):
                    candidate_obj["sourceLocation"] = payload["sourceLocation"]
                for key, value in candidate_fields.items():
                    if key not in _CANDIDATE_META_KEYS:
                        candidate_obj[key] = value
                validation_payload = {
                    "identity": validate_identity(candidate_obj, path="$.candidate").to_dict(),
                    "governance": validate_governance(data_origin, authority_status).to_dict(),
                    "mappedFields": sorted(k for k in candidate_fields if k not in _CANDIDATE_META_KEYS),
                    "mappingIds": [m["mappingId"] for m in mapping_rows],
                }
                if origin_downgraded:
                    validation_payload["originDowngraded"] = True
                if not validate_governance(data_origin, authority_status).passed:
                    quarantined.append(
                        self._record_quarantine(
                            connector_id=connector_id,
                            dataset_id=dataset_id,
                            mapping_version=mapping_version,
                            source_record_id=source_record_id,
                            source_version=source_version,
                            stage="MAPPING_GOVERNANCE",
                            error_code="E_MAPPING_GOVERNANCE_VIOLATION",
                            message="候选对象治理属性校验失败",
                            payload=candidate_obj,
                        )
                    )
                    continue
                existing_candidate = self.ledger.conn.execute(
                    """
                    SELECT * FROM integration_candidates
                    WHERE connector_id = ? AND mapping_version = ? AND dataset_id = ? AND target_kind = ?
                    """,
                    (connector_id, mapping_version, dataset_id, target_kind),
                ).fetchone()
                if existing_candidate is not None:
                    duplicate_candidates += 1
                    candidate_row = dict(existing_candidate)
                    candidate_ids.append(candidate_row["candidate_id"])
                    candidates.append(self._row_to_candidate(candidate_row, duplicate=True))
                    continue
                candidate_id = f"cand-{uuid.uuid4().hex[:12]}"
                self.ledger.conn.execute(
                    """
                    INSERT INTO integration_candidates (
                        candidate_id, connector_id, mapping_version, dataset_id, source_record_id,
                        source_version, target_kind, target_id, candidate_json, status, data_origin,
                        authority_status, validation_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'READ_ONLY_CANDIDATE', ?, ?, ?, ?)
                    """,
                    (
                        candidate_id,
                        connector_id,
                        mapping_version,
                        dataset_id,
                        source_record_id,
                        source_version,
                        target_kind,
                        target_id,
                        json.dumps(candidate_obj, ensure_ascii=False, sort_keys=True),
                        data_origin,
                        authority_status,
                        json.dumps(validation_payload, ensure_ascii=False, sort_keys=True),
                        executed_at,
                    ),
                )
                candidate_row = self.ledger.conn.execute(
                    "SELECT * FROM integration_candidates WHERE candidate_id = ?", (candidate_id,)
                ).fetchone()
                candidate_ids.append(candidate_id)
                candidates.append(self._row_to_candidate(dict(candidate_row), duplicate=False))

            status = "PARTIAL" if quarantined else "SUCCEEDED"
            result_summary = {
                "candidateIds": candidate_ids,
                "quarantineIds": [item["quarantineId"] for item in quarantined],
                "duplicateCandidates": duplicate_candidates,
            }
            self.ledger.conn.execute(
                """
                INSERT INTO integration_mapping_executions (
                    execution_id, connector_id, mapping_version, executed_by, executed_at,
                    status, dataset_count, candidate_count, quarantined_count, result_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    execution_id,
                    connector_id,
                    mapping_version,
                    actor,
                    executed_at,
                    status,
                    len(datasets),
                    len(candidates) - duplicate_candidates,
                    len(quarantined),
                    json.dumps(result_summary, ensure_ascii=False, sort_keys=True),
                ),
            )
            write_audit_record(
                self.ledger.conn,
                tx_id=f"tx-map-{uuid.uuid4().hex[:16]}",
                action="EXECUTE_INTEGRATION_MAPPING",
                actor=actor,
                target_kind="IntegrationMappingExecution",
                target_id=execution_id,
                target_revision=mapping_version,
                before_state=None,
                after_state={
                    "connectorId": connector_id,
                    "mappingVersion": mapping_version,
                    "status": status,
                    "datasetCount": len(datasets),
                    "candidateCount": len(candidates) - duplicate_candidates,
                    "quarantinedCount": len(quarantined),
                },
                recorded_at=executed_at,
            )
        return {
            "executionId": execution_id,
            "connectorId": connector_id,
            "mappingVersion": mapping_version,
            "executedBy": actor,
            "executedAt": executed_at,
            "status": status,
            "datasetCount": len(datasets),
            "candidateCount": len(candidates) - duplicate_candidates,
            "duplicateCandidateCount": duplicate_candidates,
            "quarantinedCount": len(quarantined),
            "candidates": candidates,
            "quarantined": quarantined,
        }

    def _row_to_candidate(self, row: dict[str, Any], *, duplicate: bool = False) -> dict[str, Any]:
        return {
            "candidateId": row["candidate_id"],
            "connectorId": row["connector_id"],
            "mappingVersion": row["mapping_version"],
            "datasetId": row["dataset_id"],
            "sourceRecordId": row["source_record_id"],
            "sourceVersion": row["source_version"],
            "targetKind": row["target_kind"],
            "targetId": row["target_id"],
            "candidate": _json_loads(row.get("candidate_json"), {}),
            "status": row["status"],
            "dataOrigin": row["data_origin"],
            "authorityStatus": row["authority_status"],
            "validation": _json_loads(row.get("validation_json"), None),
            "createdAt": row["created_at"],
            "promotedAt": row.get("promoted_at"),
            "promotedBy": row.get("promoted_by"),
            "officialRevision": row.get("official_revision"),
            "duplicate": duplicate,
        }

    def list_candidates(
        self,
        *,
        connector_id: str | None = None,
        status: str | None = None,
        target_kind: str | None = None,
    ) -> list[dict[str, Any]]:
        sql = "SELECT * FROM integration_candidates WHERE 1=1"
        params: list[Any] = []
        for column, value in (
            ("connector_id", connector_id),
            ("status", status),
            ("target_kind", target_kind),
        ):
            if value is not None:
                sql += f" AND {column} = ?"
                params.append(value)
        sql += " ORDER BY created_at DESC, rowid DESC"
        with self.ledger.conn:
            rows = self.ledger.conn.execute(sql, params).fetchall()
        return [self._row_to_candidate(dict(row)) for row in rows]

    def get_candidate(self, candidate_id: str) -> dict[str, Any]:
        with self.ledger.conn:
            row = self.ledger.conn.execute(
                "SELECT * FROM integration_candidates WHERE candidate_id = ?", (candidate_id,)
            ).fetchone()
        if row is None:
            raise KeyError(f"候选不存在: {candidate_id}")
        return self._row_to_candidate(dict(row))

    def _authority_decision(
        self,
        *,
        target_kind: str,
        mapped_fields: dict[str, Any],
        connector_system: str,
        action: str | None,
    ) -> tuple[bool, list[str], dict[str, Any]]:
        """按权威归属矩阵判断字段是否允许来自当前来源系统或控制面写动作。"""
        violations: list[str] = []
        authority = self._matrix.get("objectAuthorities", {}).get(target_kind) or {}
        if not authority:
            return False, [f"目标对象类型 {target_kind} 不在权威归属矩阵中"], {}
        field_sources = authority.get("fieldSources") or {}
        write_scope = set(authority.get("writeScope") or [])
        details: dict[str, Any] = {
            "authoritativeSystem": authority.get("authoritativeSystem"),
            "connectorSystem": connector_system,
            "writeScope": sorted(write_scope),
            "fields": {},
        }
        if action:
            action_auth = self._matrix.get("actionAuthorities", {}).get(action)
            if not action_auth:
                return False, [f"动作 {action} 不在权威归属矩阵中"], details
            if target_kind not in (action_auth.get("targetObjects") or []):
                violations.append(f"动作 {action} 不允许作用于 {target_kind}")
            if connector_system != action_auth.get("authoritativeSystem"):
                violations.append(
                    f"动作 {action} 的权威系统为 {action_auth.get('authoritativeSystem')}，当前连接器系统为 {connector_system}"
                )
            action_scope = action_auth.get("writeScope")
            effective_scope = set(action_scope) if action_scope is not None else write_scope
            for field_name in mapped_fields:
                if field_name in {"id", "revision", *_PRIMARY_ID_FIELDS.get(target_kind, ())} and field_name not in field_sources:
                    details["fields"][field_name] = {"decision": "allowed", "mode": "action_identity"}
                    continue
                decision = "allowed"
                if field_name not in effective_scope:
                    decision = "denied_not_in_action_write_scope"
                    violations.append(f"字段 {field_name} 不在动作 {action} 的 writeScope 内")
                details["fields"][field_name] = {"decision": decision, "mode": "action"}
            details["action"] = action
            return (not violations), violations, details

        for field_name in mapped_fields:
            source = field_sources.get(field_name)
            if source is None:
                # 对象主键/修订号属于身份字段，不在 fieldSources 中按业务字段重复声明
                if field_name in {"id", "revision", *_PRIMARY_ID_FIELDS.get(target_kind, ())}:
                    details["fields"][field_name] = {"decision": "allowed", "mode": "identity"}
                    continue
                violations.append(f"字段 {field_name} 未在 {target_kind} 的权威归属矩阵 fieldSources 中声明")
                details["fields"][field_name] = {"decision": "denied_undeclared"}
                continue
            inbound_ok = source.get("system") == connector_system and source.get("readDirection") in ("inbound", "bidirectional")
            # v0.6 止血：非动作路径禁止借 writableByControlPlane 绕过权威来源；受控写入只能走显式动作路径。
            allowed = inbound_ok
            details["fields"][field_name] = {
                "decision": "allowed" if allowed else "denied_authority_mismatch",
                "mode": "inbound" if inbound_ok else "denied",
                "expectedSystem": source.get("system"),
                "readDirection": source.get("readDirection"),
                "writableByControlPlane": bool(source.get("writableByControlPlane")),
            }
            if not allowed:
                violations.append(
                    f"字段 {field_name} 的权威来源/写入边界不允许由 {connector_system} 直接入站写入，受控字段须走显式动作"
                )
        return (not violations), violations, details

    def _fill_projection_defaults(self, kind: str, obj: dict[str, Any]) -> None:
        """仅补齐本地查询投影表要求的非身份字段；不伪造来源或覆盖已映射字段。"""
        if kind == "WorkOrder":
            obj.setdefault("workOrderCode", str(obj.get("id") or ""))
            obj.setdefault("productCode", "UNMAPPED")
            obj.setdefault("assignedRoleId", "unassigned")
            # 与 v0.6 受控初态一致：首次进入正式账本时由平台注入 RELEASED，而非外部 ERP 写 orderStatus。
            obj.setdefault("orderStatus", "RELEASED")
            obj.setdefault("adoptedBopRouteRef", None)
            obj.setdefault("frozenToleranceSpecs", [])
        elif kind == "ProcessParameterRecord":
            obj.setdefault("workOrderRef", {"kind": "WorkOrder", "id": "unmapped", "revision": "rev-001"})
            obj.setdefault("productSnRef", {"kind": "ProductSN", "id": "unmapped", "revision": "rev-001"})
            obj.setdefault("executionRef", {"kind": "OperationExecution", "id": "unmapped", "revision": "rev-001"})
            obj.setdefault("roleRef", {"kind": "ManufacturingRole", "id": "unmapped", "revision": "rev-001"})
            obj.setdefault("pointId", "unmapped")
            obj.setdefault("workPointCode", "unmapped")
            obj.setdefault("standardRef", {"kind": "ProcessStandard", "id": "unmapped", "revision": "rev-001"})
            obj.setdefault("measuredValue", 0.0)
            obj.setdefault("engineeringUnit", "")
            obj.setdefault("resultCode", "PASS")
            obj.setdefault("timeQualityStatus", "OK")
        elif kind == "InspectionRecord":
            obj.setdefault("productSnRef", {"kind": "ProductSN", "id": "unmapped", "revision": "rev-001"})
            obj.setdefault("executionRef", {"kind": "OperationExecution", "id": "unmapped", "revision": "rev-001"})
            obj.setdefault("inspectionResult", "PENDING")
        elif kind == "Nonconformance":
            obj.setdefault("triggerRef", {"kind": "InspectionRecord", "id": "unmapped", "revision": "rev-001"})
            obj.setdefault("ncrNumber", str(obj.get("id") or ""))
            obj.setdefault("productSnRef", {"kind": "ProductSN", "id": "unmapped", "revision": "rev-001"})
            obj.setdefault("ncrStatus", "OPEN")
        elif kind == "QualityGateRelease":
            obj.setdefault("productSnRef", {"kind": "ProductSN", "id": "unmapped", "revision": "rev-001"})
            obj.setdefault("decision", "PENDING")
            obj.setdefault("approverId", "unassigned")

    def promote_candidate(
        self,
        candidate_id: str,
        *,
        actor: str = "data-steward",
        action: str | None = None,
        assembly_extra_fields: dict[str, Any] | None = None,
        role: str | None = None,
        enforce_authorization: bool = False,
    ) -> dict[str, Any]:
        """将只读候选按权威矩阵校验后提升为经校验的正式对象。"""
        if enforce_authorization:
            auth_report = authorize_action(role, "PromoteIntegrationCandidate", actor=actor)
            if not auth_report.passed:
                detail = auth_report.issues[0].message if auth_report.issues else "未授权提升集成候选"
                raise PermissionError(f"E_AUTH_ROLE_FORBIDDEN: {detail}")
        # v0.6：多源互斥字段对象走受控拼装引擎（暂存/拼齐晋升/基线接管/内容与来源冲突隔离）。
        pre_row = self.ledger.conn.execute(
            "SELECT * FROM integration_candidates WHERE candidate_id = ?", (candidate_id,)
        ).fetchone()
        if pre_row is None:
            raise KeyError(f"候选不存在: {candidate_id}")
        pre_candidate_row = dict(pre_row)
        if self._assembly_mode(pre_candidate_row["target_kind"]) == "multi_source_disjoint" and action is None:
            pre_obj = _json_loads(pre_candidate_row.get("candidate_json"), {}) or {}
            pre_fields = {key: value for key, value in pre_obj.items() if key not in _CANDIDATE_META_KEYS}
            assembly_error: AssemblyPromoteError | None = None
            assembly_result: dict[str, Any] | None = None
            with self.ledger.conn:
                try:
                    assembly_result = AssemblyEngine(self).promote(
                        pre_candidate_row, pre_obj, pre_fields, actor=actor,
                        extra_fields=assembly_extra_fields,
                    )
                except AssemblyPromoteError as exc:
                    assembly_error = exc
            if assembly_error is not None:
                raise assembly_error
            assert assembly_result is not None
            return assembly_result

        error_to_raise: Exception | None = None
        result_payload: dict[str, Any] | None = None
        with self.ledger.conn:
            row = self.ledger.conn.execute(
                "SELECT * FROM integration_candidates WHERE candidate_id = ?", (candidate_id,)
            ).fetchone()
            if row is None:
                raise KeyError(f"候选不存在: {candidate_id}")
            candidate_row = dict(row)
            if candidate_row["status"] == "PROMOTED":
                existing = self._row_to_candidate(candidate_row, duplicate=False)
                existing["alreadyPromoted"] = True
                return existing
            if candidate_row["status"] in ("REJECTED", "QUARANTINED"):
                raise ValueError(f"候选状态 {candidate_row['status']} 不允许提升")
            candidate_obj = _json_loads(candidate_row.get("candidate_json"), {}) or {}
            mapped_fields = {
                key: value
                for key, value in candidate_obj.items()
                if key not in _CANDIDATE_META_KEYS
            }
            connector_meta = self._connectors.get(candidate_row["connector_id"], {})
            connector_system = connector_meta.get("systemKind", "UNKNOWN")
            target_kind = candidate_row["target_kind"]
            allowed, violations, authority_details = self._authority_decision(
                target_kind=target_kind,
                mapped_fields=mapped_fields,
                connector_system=connector_system,
                action=action,
            )
            if not allowed:
                quarantine = self._record_quarantine(
                    connector_id=candidate_row["connector_id"],
                    dataset_id=candidate_row["dataset_id"],
                    mapping_version=candidate_row["mapping_version"],
                    source_record_id=candidate_row["source_record_id"],
                    source_version=candidate_row["source_version"],
                    stage="PROMOTION_AUTHORITY",
                    error_code="E_AUTHORITY_VIOLATION",
                    message="; ".join(violations),
                    payload={"candidate": candidate_obj, "authority": authority_details},
                )
                self.ledger.conn.execute(
                    "UPDATE integration_candidates SET status = 'QUARANTINED' WHERE candidate_id = ?",
                    (candidate_id,),
                )
                write_audit_record(
                    self.ledger.conn,
                    tx_id=f"tx-promote-{uuid.uuid4().hex[:16]}",
                    action="PROMOTE_INTEGRATION_CANDIDATE_REJECTED",
                    actor=actor,
                    target_kind="IntegrationCandidate",
                    target_id=candidate_id,
                    target_revision=candidate_obj.get("revision") or "v1",
                    before_state={"status": candidate_row["status"]},
                    after_state={"status": "QUARANTINED", "violations": violations, "quarantineId": quarantine["quarantineId"]},
                    recorded_at=_utc_now(),
                )
                error_to_raise = ValueError("候选提升被权威归属矩阵拒绝: " + "; ".join(violations))
            else:
                object_payload = copy.deepcopy(candidate_obj)
                # T06 边界：模拟器/合成数据候选提升不得自动升级为 approved/field_verified；
                # 生产来源保留已声明的权威状态，否则以 candidate_not_approved 进入正式对象。
                if object_payload.get("dataOrigin") in ("simulation", "synthetic_demo"):
                    object_payload["authorityStatus"] = "candidate_not_approved"
                elif object_payload.get("authorityStatus") not in ("approved", "field_verified", "candidate_not_approved"):
                    object_payload["authorityStatus"] = "candidate_not_approved"
                object_payload.pop("candidateStatus", None)
                object_payload.pop("connectorId", None)
                object_payload.pop("mappingVersion", None)

                # v0.6 单源保护：已有正式对象时禁止用占位默认值覆盖；新修订必须严格大于当前最新修订。
                existing_rev_row = self.ledger.conn.execute(
                    "SELECT latest_revision FROM current_object_revisions WHERE kind = ? AND id = ?",
                    (target_kind, candidate_row["target_id"]),
                ).fetchone()
                pre_reject: tuple[str, str, str] | None = None
                if existing_rev_row is not None:
                    existing_rev = str(existing_rev_row["latest_revision"])
                    missing_fields = sorted(
                        field for field in self._required_domain_fields(target_kind) if object_payload.get(field) is None
                    )
                    if missing_fields:
                        pre_reject = (
                            "PROMOTION_VALIDATION",
                            E_ASSEMBLY_INCOMPLETE,
                            f"单源对象已有正式记录且候选缺少核心必填字段，禁止使用占位值覆盖: {','.join(missing_fields)}",
                        )
                    else:
                        candidate_rev = str(object_payload.get("revision") or "")
                        if not candidate_rev or compare_revisions(candidate_rev, existing_rev) <= 0:
                            pre_reject = (
                                "PROMOTION_VALIDATION",
                                "E_PROMOTION_VALIDATION",
                                f"单源对象已有正式修订 {existing_rev}，新修订必须严格大于当前最新修订（收到 {candidate_rev!r}）",
                            )
                else:
                    self._fill_projection_defaults(target_kind, object_payload)

                if pre_reject is not None:
                    stage, error_code, message = pre_reject
                    quarantine = self._record_quarantine(
                        connector_id=candidate_row["connector_id"],
                        dataset_id=candidate_row["dataset_id"],
                        mapping_version=candidate_row["mapping_version"],
                        source_record_id=candidate_row["source_record_id"],
                        source_version=candidate_row["source_version"],
                        stage=stage,
                        error_code=error_code,
                        message=message,
                        payload=object_payload,
                    )
                    self.ledger.conn.execute(
                        "UPDATE integration_candidates SET status = 'QUARANTINED' WHERE candidate_id = ?",
                        (candidate_id,),
                    )
                    error_to_raise = ValueError(f"候选提升校验失败（{error_code}），已进入隔离区 {quarantine['quarantineId']}: {message}")
                else:
                    identity_report = validate_identity(object_payload, path="$.object")
                    governance_report = validate_governance(object_payload.get("dataOrigin"), object_payload.get("authorityStatus"))
                    business_report = validate_work_order_business_rules(object_payload, path="$.object")
                    pre_report = ValidationReport()
                    pre_report.merge(identity_report)
                    pre_report.merge(governance_report)
                    pre_report.merge(business_report)
                    if not pre_report.passed:
                        first_business = next(
                            (issue for issue in business_report.issues if issue.code.startswith("E_TOLERANCE_")),
                            None,
                        )
                        quarantine_code = first_business.code if first_business is not None else "E_PROMOTION_VALIDATION"
                        quarantine_message = (
                            "候选对象业务校验失败: " + "; ".join(issue.message for issue in business_report.issues[:3])
                            if first_business is not None
                            else "候选对象身份或治理校验失败"
                        )
                        quarantine = self._record_quarantine(
                            connector_id=candidate_row["connector_id"],
                            dataset_id=candidate_row["dataset_id"],
                            mapping_version=candidate_row["mapping_version"],
                            source_record_id=candidate_row["source_record_id"],
                            source_version=candidate_row["source_version"],
                            stage="PROMOTION_VALIDATION",
                            error_code=quarantine_code,
                            message=quarantine_message,
                            payload=object_payload,
                        )
                        self.ledger.conn.execute(
                            "UPDATE integration_candidates SET status = 'QUARANTINED' WHERE candidate_id = ?",
                            (candidate_id,),
                        )
                        error_to_raise = ValueError(
                            f"候选提升校验失败（{quarantine_code}），已进入隔离区 {quarantine['quarantineId']}: {quarantine_message}"
                        )
                    else:
                        report = self.ledger.upsert_cdm_object_and_outbox(
                            obj=object_payload,
                            actor=actor,
                            action=f"PROMOTE_INTEGRATION_CANDIDATE:{candidate_id}",
                        )
                        if not report.passed:
                            first = report.to_dict()
                            quarantine = self._record_quarantine(
                                connector_id=candidate_row["connector_id"],
                                dataset_id=candidate_row["dataset_id"],
                                mapping_version=candidate_row["mapping_version"],
                                source_record_id=candidate_row["source_record_id"],
                                source_version=candidate_row["source_version"],
                                stage="PROMOTION_LEDGER",
                                error_code="E_PROMOTION_LEDGER_REJECTED",
                                message="账本拒绝写入候选对象",
                                payload={"object": object_payload, "report": first},
                            )
                            self.ledger.conn.execute(
                                "UPDATE integration_candidates SET status = 'QUARANTINED' WHERE candidate_id = ?",
                                (candidate_id,),
                            )
                            error_to_raise = ValueError(f"候选提升写入账本失败，已进入隔离区 {quarantine['quarantineId']}")
                        else:
                            now = _utc_now()
                            self.ledger.conn.execute(
                                """
                                UPDATE integration_candidates
                                SET status = 'PROMOTED', promoted_at = ?, promoted_by = ?, official_revision = ?
                                WHERE candidate_id = ?
                                """,
                                (now, actor, object_payload["revision"], candidate_id),
                            )
                            write_audit_record(
                                self.ledger.conn,
                                tx_id=f"tx-promote-{uuid.uuid4().hex[:16]}",
                                action="PROMOTE_INTEGRATION_CANDIDATE",
                                actor=actor,
                                target_kind="IntegrationCandidate",
                                target_id=candidate_id,
                                target_revision=object_payload["revision"],
                                before_state={"status": candidate_row["status"]},
                                after_state={
                                    "status": "PROMOTED",
                                    "targetKind": target_kind,
                                    "targetId": candidate_row["target_id"],
                                    "officialRevision": object_payload["revision"],
                                    "authority": authority_details,
                                },
                                recorded_at=now,
                            )
                            result_payload = {
                                "object": object_payload,
                                "authority": authority_details,
                            }
        if error_to_raise is not None:
            raise error_to_raise
        assert result_payload is not None
        result = self.get_candidate(candidate_id)
        result["object"] = result_payload["object"]
        result["authority"] = result_payload["authority"]
        result["alreadyPromoted"] = False
        return result

    # ------------------------------------------------------------------
    # v0.6 多源拼装：查询与审计读取
    # ------------------------------------------------------------------
    def list_assemblies(self, *, target_kind: str | None = None, status: str | None = None) -> dict[str, Any]:
        with self.ledger.conn:
            return AssemblyEngine(self).list_assemblies(target_kind=target_kind, status=status)

    def get_assembly(self, target_kind: str, target_id: str) -> dict[str, Any]:
        with self.ledger.conn:
            return AssemblyEngine(self).get_assembly(target_kind, target_id)

    def get_revision_provenance(self, target_kind: str, target_id: str, revision: str) -> dict[str, Any]:
        with self.ledger.conn:
            return AssemblyEngine(self).get_revision_provenance(target_kind, target_id, revision)

    def resolve_assembly_conflict(
        self,
        target_kind: str,
        target_id: str,
        *,
        decision: str,
        contribution_id: str | None = None,
        reason: str = "",
        actor: str = "governance-approver",
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """人工裁决拼装冲突：保留当前生效 or 接受新值作为下一正式修订。"""
        return AssemblyEngine(self).resolve_conflict(
            target_kind,
            target_id,
            decision=decision,
            contribution_id=contribution_id,
            reason=reason,
            actor=actor,
        )

    
    # ------------------------------------------------------------------
    # 接入即分析（只读候选；非完整 Ontology 分析）
    # ------------------------------------------------------------------
    @staticmethod
    def _detect_object(doc: dict[str, Any], *, allow_single: bool = False) -> tuple[str, str] | None:
        declared_kind = doc.get("kind") or doc.get("objectKind")
        if declared_kind in _ANALYSIS_KINDS:
            for field_name in _ANALYSIS_KINDS[declared_kind] + ("id",):
                value = doc.get(field_name)
                if isinstance(value, (str, int)) and str(value).strip():
                    return str(declared_kind), str(value)
            if isinstance(doc.get("id"), str) and doc["id"].strip():
                return str(declared_kind), str(doc["id"])
        for kind, id_fields in _ANALYSIS_KINDS.items():
            if kind == "WorkOrder" and "workOrderId" not in doc:
                continue
            for field_name in id_fields:
                value = doc.get(field_name)
                if isinstance(value, (str, int)) and str(value).strip():
                    # 防止把引用字段误判为完整对象：嵌套对象需带业务字段；顶层对象允许仅主键字段
                    if allow_single or set(doc.keys()) - _REF_ONLY_KEYS - {field_name}:
                        return kind, str(value)
        return None

    def instant_analysis(self, connector_id: str) -> dict[str, Any]:
        datasets = self.list_datasets(connector_id=connector_id)
        object_counts: dict[str, int] = {}
        identified_objects: list[dict[str, Any]] = []
        edges: list[dict[str, Any]] = []
        seen_edge_keys: set[tuple[Any, ...]] = set()
        seen_object_instances: set[tuple[Any, ...]] = set()
        source_counts: dict[str, int] = {}
        evidence_basis: dict[str, int] = {}

        def add_edge(source: tuple[str, str] | None, target_kind: str, target_id: str, relation: str, basis: str, source_record: str) -> None:
            if source is None:
                return
            key = (source[0], source[1], target_kind, target_id, relation, source_record)
            if key in seen_edge_keys:
                return
            seen_edge_keys.add(key)
            edges.append(
                {
                    "from": {"kind": source[0], "id": source[1]},
                    "to": {"kind": target_kind, "id": target_id},
                    "relationType": relation,
                    "basis": basis,
                    "sourceRecordId": source_record,
                    "readOnlyCandidate": True,
                }
            )

        for dataset in datasets:
            payload = dataset["payload"]
            source_counts[dataset["connectorId"]] = source_counts.get(dataset["connectorId"], 0) + 1
            dataset_objects: dict[tuple[str, str], dict[str, Any]] = {}

            def record_object(kind: str, obj_id: str, pointer: str, basis: str, parent: tuple[str, str] | None = None) -> tuple[str, str]:
                key = (kind, obj_id)
                instance_key = (dataset["datasetId"], kind, obj_id)
                if instance_key not in seen_object_instances:
                    seen_object_instances.add(instance_key)
                    object_counts[kind] = object_counts.get(kind, 0) + 1
                    evidence_basis[basis] = evidence_basis.get(basis, 0) + 1
                if key not in dataset_objects:
                    dataset_objects[key] = {
                        "kind": kind,
                        "id": obj_id,
                        "basis": basis,
                        "pointer": pointer,
                        "sourceRecordId": dataset["sourceRecordId"],
                        "sourceVersion": dataset["sourceVersion"],
                        "connectorId": dataset["connectorId"],
                        "readOnlyCandidate": True,
                    }
                    identified_objects.append(dataset_objects[key])
                if parent is not None and parent != key:
                    add_edge(parent, kind, obj_id, "contains", pointer, dataset["sourceRecordId"])
                return key

            def walk(node: Any, pointer: str, parent: tuple[str, str] | None) -> None:
                if isinstance(node, list):
                    for index, item in enumerate(node):
                        walk(item, f"{pointer}[{index}]", parent)
                    return
                if not isinstance(node, dict):
                    return
                is_ref_only = set(node.keys()) <= _REF_ONLY_KEYS and ("kind" in node or "id" in node) and "id" in node
                current = parent
                if is_ref_only:
                    ref_kind = node.get("kind")
                    if ref_kind in _ANALYSIS_KINDS and isinstance(node.get("id"), (str, int)):
                        add_edge(parent, str(ref_kind), str(node["id"]), "references", f"{pointer}.kind", dataset["sourceRecordId"])
                    return
                detected = self._detect_object(node, allow_single=parent is None)
                if detected is not None:
                    kind, obj_id = detected
                    basis = f"{pointer}.kind" if (node.get("kind") or node.get("objectKind")) else f"{pointer}.{_ANALYSIS_KINDS[kind][0]}"
                    current = record_object(kind, obj_id, pointer, basis, parent)
                elif parent is None and isinstance(node.get("id"), (str, int)) and str(node.get("id")).strip():
                    # 无已知类型的顶层对象按 declared kind 或 UnknownObject 识别
                    declared = str(node.get("kind") or node.get("objectKind") or "UnknownObject")
                    basis = f"{pointer}.kind" if (node.get("kind") or node.get("objectKind")) else f"{pointer}.id"
                    current = record_object(declared, str(node["id"]), pointer, basis, None)
                for key, value in node.items():
                    child_pointer = f"{pointer}.{key}"
                    ref_kind = _REFERENCE_FIELD_TO_KIND.get(key)
                    if ref_kind and isinstance(value, (str, int)) and str(value).strip():
                        add_edge(current, ref_kind, str(value), "references", child_pointer, dataset["sourceRecordId"])
                        continue
                    if ref_kind and isinstance(value, dict) and set(value.keys()) <= _REF_ONLY_KEYS and isinstance(value.get("id"), (str, int)):
                        target_kind = value.get("kind") if value.get("kind") in _ANALYSIS_KINDS else ref_kind
                        add_edge(current, str(target_kind), str(value["id"]), "references", f"{child_pointer}.id", dataset["sourceRecordId"])
                        continue
                    walk(value, child_pointer, current)

            walk(payload, "$", None)

        candidate_count = len(self.list_candidates(connector_id=connector_id))
        return {
            "connectorId": connector_id,
            "mode": "read_only_candidate",
            "analysisLevel": "heuristic_candidate_v2",
            "writesOfficialFacts": False,
            "isCompleteOntologyAnalysis": False,
            "disclaimer": "仅基于接入数据的启发式只读候选分析：不写入正式事实，也不等同于完整本体/语义推理分析。",
            "datasetCount": len(datasets),
            "sourceCounts": source_counts,
            "objectCounts": object_counts,
            "objects": identified_objects,
            "relationEdges": edges,
            "relationEdgeCount": len(edges),
            "evidenceBasis": evidence_basis,
            "candidateCount": candidate_count,
        }


def rest_json_handler(
    connector_id: str,
    operation: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    return {"connectorId": connector_id, "operation": operation, "accepted": True}