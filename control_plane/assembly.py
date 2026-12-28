"""v0.6 多源字段受控拼装引擎（Migration v7 之上）。

职责：
1. 字段组片段的版本序/内容冲突/来源隔离校验与暂存；
2. 必需组齐全后的确定性拼装、Schema 校验、严格递增修订落库；
3. 确定型白名单计算字段求值与五类可复算哈希；
4. 既有正式对象基线接管与冲突隔离；
5. 受控动作（AdoptWorkOrder）后的血缘与拼装状态同步。

本模块不直接创建表；所有表结构由 ``ledger/migrations.py`` 的 Migration v7 管理。
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from core.business_rules import validate_business_code, validate_work_order_business_rules
from core.errors import (
    E_ASSEMBLY_BASELINE_CONFLICT,
    E_ASSEMBLY_COMPUTED_EVAL_FAILED,
    E_ASSEMBLY_COMPUTED_FIELD_READONLY,
    E_ASSEMBLY_CONFLICT_UNRESOLVED,
    E_ASSEMBLY_GROUP_INCOMPLETE,
    E_ASSEMBLY_GROUP_VIOLATION,
    E_ASSEMBLY_ORIGIN_MIX_FORBIDDEN,
    E_ASSEMBLY_STALE_SOURCE_VERSION,
    E_ASSEMBLY_TERMINAL_STATE_BLOCKED,
    E_ASSEMBLY_VERSION_CONTENT_CONFLICT,
    E_SCHEMA_VALIDATION_FAILED,
)
from core.governance import validate_governance
from core.identity import compare_revisions, validate_identity
from core.phase_rules import validate_operation_phases
from core.report import ValidationReport
from core.schema_loader import SchemaRegistryValidator
from ledger.audit import write_audit_record

_REPO_ROOT = Path(__file__).resolve().parents[1]
_PACKAGES_DIR = _REPO_ROOT / "packages"

_VERSION_PATTERNS = {
    "integer": re.compile(r"^[0-9]+$"),
    "rev_dash": re.compile(r"^rev-([0-9]+)$"),
    "v_prefix": re.compile(r"^v([0-9]+)$"),
}
_PLACEHOLDER_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")


def _anchor_validation_messages(kind: str, obj: dict[str, Any]) -> list[str]:
    """按需加载 sc_cdm_core 校验锚点 Schema 对象（发布包未携带 packages/ 时优雅降级）。"""
    if _PACKAGES_DIR.is_dir() and str(_PACKAGES_DIR) not in sys.path:
        sys.path.insert(0, str(_PACKAGES_DIR))
    try:
        from sc_cdm_core import validate_anchor
    except ImportError as exc:
        return [f"缺少 sc_cdm_core 锚点校验模块: {exc}"]
    try:
        return list(validate_anchor(obj, kind=kind))
    except ValueError as exc:
        return [str(exc)]


_BASE_META_FIELDS = frozenset(
    {
        "kind",
        "id",
        "revision",
        "externalVersion",
        "mappingRef",
        "dataOrigin",
        "authorityStatus",
        "sourceSystem",
        "sourceRecordId",
        "sourceLocation",
        "sourceVersion",
        "contentSha256",
        "occurredAt",
        "receivedAt",
        "recordedAt",
        "temporalGroup",
        "standardMapping",
    }
)
_AUTHORITY_RANK = {
    "candidate_not_approved": 0,
    "field_verified": 1,
    "approved": 2,
}
_STANDARD_MAPPINGS: dict[str, dict[str, str]] = {
    "WorkOrder": {
        "sourceStandard": "ISA-95",
        "standardEntity": "JobOrder",
        "mappingType": "profile_subset",
    },
    "MaterialDefinition": {
        "sourceStandard": "ISA-95",
        "standardEntity": "MaterialDefinition",
        "mappingType": "direct",
    },
    "ManufacturingRole": {
        "sourceStandard": "ISA-95",
        "standardEntity": "HierarchyScope",
        "mappingType": "profile_subset",
    },
    "BOPRoute": {
        "sourceStandard": "ISA-95",
        "standardEntity": "WorkMaster",
        "mappingType": "profile_subset",
    },
    "OperationDefinition": {
        "sourceStandard": "ISA-95",
        "standardEntity": "OperationsSegment",
        "mappingType": "profile_subset",
    },
    "CalendarProfile": {
        "sourceStandard": "ISA-95",
        "standardEntity": "CalendarProfile",
        "mappingType": "direct",
    },
    "Site": {
        "sourceStandard": "ISA-95",
        "standardEntity": "Site",
        "mappingType": "direct",
    },
    "BOMDefinition": {
        "sourceStandard": "ISA-95",
        "standardEntity": "BOMDefinition",
        "mappingType": "direct",
    },
    "OrderDemand": {
        "sourceStandard": "ISA-95",
        "standardEntity": "OrderDemand",
        "mappingType": "direct",
    },
    "PhysicalAsset": {
        "sourceStandard": "ISA-95",
        "standardEntity": "PhysicalAsset",
        "mappingType": "direct",
    },
}
_BUSINESS_CODE_FIELDS_BY_KIND: dict[str, tuple[str, ...]] = {
    "MaterialDefinition": ("materialCode",),
    "ManufacturingRole": ("roleCode",),
    "BOPRoute": ("routeCode", "productCode"),
    "OperationDefinition": ("operationCode",),
    "CalendarProfile": ("calendarCode",),
    "Site": ("siteCode",),
    "BOMDefinition": ("bomCode",),
    "OrderDemand": ("traceId",),
    "PhysicalAsset": ("assetSerialNumber",),
}
_IDENTITY_ALIASES: dict[str, frozenset[str]] = {
    "WorkOrder": frozenset({"workOrderId"}),
    "ProductSN": frozenset({"productSnId", "productSn"}),
}
_OPERATOR_NAMES = frozenset(
    {
        "array_length",
        "distinct_extract",
        "canonical_sha256",
        "add",
        "sub",
        "mul",
        "safe_ratio",
        "duration_sec",
        "template_concat",
    }
)


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def canonical_sha256(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def _json_loads(value: str | None, default: Any = None) -> Any:
    if value in (None, ""):
        return default
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


class ComputedEvalError(ValueError):
    """计算字段求值失败。"""

    def __init__(self, message: str, *, code: str = E_ASSEMBLY_COMPUTED_EVAL_FAILED) -> None:
        super().__init__(message)
        self.code = code


class AssemblyPromoteError(ValueError):
    """多源拼装提升被拒（携带错误码、隔离区与拼装状态，供服务层和 HTTP 层复用）。"""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        quarantine_id: str | None = None,
        assembly: dict[str, Any] | None = None,
        stage: str | None = None,
    ) -> None:
        suffix = f"（隔离区 {quarantine_id}）" if quarantine_id else ""
        super().__init__(f"{code}: {message}{suffix}")
        self.error_code = code
        self.message = message
        self.quarantine_id = quarantine_id
        self.assembly = assembly
        self.stage = stage


class _InnerReject(Exception):
    """内层保存点回滚信号：在外层记录隔离与候选状态后再抛出 AssemblyPromoteError。"""

    def __init__(self, code: str, message: str, stage: str, payload: Any = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.stage = stage
        self.payload = payload


def parse_source_version(fmt: str, value: Any) -> int:
    raw = "" if value is None else str(value).strip()
    pattern = _VERSION_PATTERNS.get(fmt)
    if pattern is None:
        raise ValueError(f"未知 sourceVersionFormat: {fmt!r}")
    if fmt == "integer":
        if not pattern.match(raw):
            raise ValueError(f"sourceVersion {raw!r} 不符合 integer 格式族")
        return int(raw)
    match = pattern.match(raw)
    if not match:
        raise ValueError(f"sourceVersion {raw!r} 不符合 {fmt} 格式族")
    return int(match.group(1))


def _as_number(value: Any, op: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ComputedEvalError(f"算子 {op} 的输入必须为数值，收到 {type(value).__name__}")
    return value


def _apply_operator(name: str, values: list[Any], params: dict[str, Any], named: dict[str, Any]) -> Any:
    if name not in _OPERATOR_NAMES:
        raise ComputedEvalError(f"未知计算算子: {name}", code="E_COND_CUSTOM_SCRIPT_FORBIDDEN")
    if name == "array_length":
        if not isinstance(values[0], list):
            raise ComputedEvalError("array_length 输入必须为数组")
        return len(values[0])
    if name == "distinct_extract":
        arr = values[0]
        if not isinstance(arr, list):
            raise ComputedEvalError("distinct_extract 输入必须为数组")
        item_field = params.get("itemField")
        if not isinstance(item_field, str) or not item_field:
            raise ComputedEvalError("distinct_extract 缺少 itemField 参数")
        seen: dict[str, Any] = {}
        for item in arr:
            if not isinstance(item, dict) or item_field not in item:
                raise ComputedEvalError(f"distinct_extract 数组元素缺少字段 {item_field}")
            value = item[item_field]
            seen.setdefault(canonical_json(value), value)
        result = list(seen.values())
        if params.get("sort", True):
            try:
                result.sort()
            except TypeError:
                result.sort(key=lambda item: canonical_json(item))
        return result
    if name == "canonical_sha256":
        return canonical_sha256(values[0])
    if name in ("add", "sub", "mul"):
        nums = [_as_number(v, name) for v in values]
        if name == "add":
            result = sum(nums)
        elif name == "sub":
            result = nums[0]
            for num in nums[1:]:
                result -= num
        else:
            result = 1
            for num in nums:
                result *= num
        if "roundDigits" in params:
            result = round(result, int(params["roundDigits"]))
        return result
    if name == "safe_ratio":
        a = _as_number(values[0], name)
        b = _as_number(values[1], name)
        if b == 0:
            if params.get("zeroPolicy", "error") == "null":
                return None
            raise ComputedEvalError("safe_ratio 分母为 0")
        result = a / b
        if "roundDigits" in params:
            result = round(result, int(params["roundDigits"]))
        return result
    if name == "duration_sec":
        stamps: list[datetime] = []
        for raw in values:
            if not isinstance(raw, str):
                raise ComputedEvalError("duration_sec 输入必须为 RFC 3339 字符串")
            text = raw.replace("Z", "+00:00")
            try:
                parsed = datetime.fromisoformat(text)
            except ValueError as exc:
                raise ComputedEvalError(f"duration_sec 时间格式非法: {raw}") from exc
            if parsed.tzinfo is None:
                raise ComputedEvalError(f"duration_sec 时间缺少时区: {raw}")
            stamps.append(parsed)
        return (stamps[0] - stamps[1]).total_seconds()
    if name == "template_concat":
        template = params.get("template")
        if not isinstance(template, str):
            raise ComputedEvalError("template_concat 缺少 template 参数")

        def replace(match: re.Match[str]) -> str:
            key = match.group(1)
            if key not in named:
                raise ComputedEvalError(f"template_concat 引用了未声明输入 {key}")
            value = named[key]
            if value is None or isinstance(value, (dict, list)):
                raise ComputedEvalError(f"template_concat 仅允许拼接标量，{key} 非法")
            return str(value)

        return _PLACEHOLDER_RE.sub(replace, template)
    raise ComputedEvalError(f"未实现算子: {name}")


def _topological_computed_order(specs: dict[str, dict[str, Any]]) -> list[str]:
    state: dict[str, int] = {}
    order: list[str] = []

    def visit(name: str, stack: list[str]) -> None:
        if state.get(name) == 2:
            return
        if state.get(name) == 1:
            raise ComputedEvalError(
                f"计算字段存在循环依赖: {' -> '.join(stack + [name])}",
                code="E_ASSEMBLY_COMPUTED_CYCLE_DETECTED",
            )
        state[name] = 1
        spec = specs[name]
        for dep in spec.get("inputs") or []:
            if dep in specs:
                visit(dep, stack + [name])
        state[name] = 2
        order.append(name)

    for field_name in specs:
        visit(field_name, [])
    return order


def evaluate_computed_fields(specs: dict[str, dict[str, Any]], base_fields: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """按拓扑序执行计算字段白名单算子，返回 (computedFields, computedProvenance)。"""
    if not specs:
        return {}, {}
    order = _topological_computed_order(specs)
    computed: dict[str, Any] = {}
    provenance: dict[str, Any] = {}
    for name in order:
        spec = specs[name]
        op = str(spec.get("operator") or "")
        inputs = list(spec.get("inputs") or [])
        params = spec.get("params") if isinstance(spec.get("params"), dict) else {}
        values: list[Any] = []
        named: dict[str, Any] = {}
        for input_name in inputs:
            if input_name in computed:
                value = computed[input_name]
            elif input_name in base_fields:
                value = base_fields[input_name]
            else:
                raise ComputedEvalError(f"计算字段 {name} 缺少声明输入 {input_name}")
            if value is None and spec.get("nullPolicy", "error_if_missing") == "error_if_missing":
                raise ComputedEvalError(f"计算字段 {name} 的输入 {input_name} 为空")
            values.append(value)
            named[input_name] = value
        result = _apply_operator(op, values, params, named)
        inputs_sha = canonical_sha256({input_name: named[input_name] for input_name in inputs})
        computed[name] = result
        provenance[name] = {
            "operator": op,
            "formulaVersion": str(spec.get("formulaVersion") or "v1"),
            "category": str(spec.get("category") or "assembly_computed"),
            "storageTarget": str(spec.get("storageTarget") or "revision_computed_extension"),
            "inputs": inputs,
            "params": params,
            "inputsSha256": inputs_sha,
        }
    return computed, provenance


def provenance_sha256(
    assembly_mode: str,
    group_hashes: dict[str, str],
    computed_provenance: dict[str, dict[str, Any]],
) -> str:
    return canonical_sha256(
        {
            "assemblyMode": assembly_mode,
            "groupHashes": group_hashes,
            "computedHashes": {
                key: str(value.get("inputsSha256") or "")
                for key, value in computed_provenance.items()
            },
        }
    )


def object_content_sha256(obj: dict[str, Any]) -> str:
    return canonical_sha256(
        {key: value for key, value in obj.items() if key not in ("contentSha256", "recordedAt")}
    )


def _present(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, dict)):
        return len(value) > 0
    return True


def _object_schema_declares_field(target_kind: str, field_name: str) -> bool:
    """判断 profiles/schemas/objects/{kind}.schema.json 是否声明指定顶层字段。"""
    schema_path = _REPO_ROOT / "profiles" / "schemas" / "objects" / f"{target_kind}.schema.json"
    if not schema_path.exists():
        return False
    try:
        doc = json.loads(schema_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False

    def has_field(node: Any) -> bool:
        if not isinstance(node, dict):
            return False
        properties = node.get("properties")
        if isinstance(properties, dict) and field_name in properties:
            return True
        return any(has_field(child) for child in node.get("allOf") or [])

    return has_field(doc)


def _validate_business_code_fields(
    target_kind: str,
    obj: dict[str, Any],
    *,
    path: str = "$.object",
) -> ValidationReport:
    """按 target_kind 分发通用业务编码文本规则，不触发 WorkOrder 专用公差校验。"""
    report = ValidationReport()
    for field_name in _BUSINESS_CODE_FIELDS_BY_KIND.get(target_kind, ()):
        if field_name not in obj:
            continue
        field_path = f"{path}.{field_name}"
        for error_code, _issue_path, message in validate_business_code(
            obj.get(field_name), field=field_name, path=field_path
        ):
            report.add_error(error_code, message, path=field_path)
    return report


class AssemblyEngine:
    """面向单个 IntegrationService 的拼装引擎。"""

    def __init__(self, integration: Any) -> None:
        self.integration = integration
        self.ledger = integration.ledger
        self.conn = integration.ledger.conn
        self.matrix = integration._matrix
        self.schema_validator = getattr(integration, "schema_validator", None) or SchemaRegistryValidator(
            Path(__file__).resolve().parents[1] / "profiles" / "schemas"
        )

    # ------------------------------------------------------------------
    # 配置与公共读取
    # ------------------------------------------------------------------
    def assembly_config(self, target_kind: str) -> dict[str, Any]:
        return self.integration._assembly_config(target_kind)

    def computed_config(self, target_kind: str) -> dict[str, Any]:
        return self.integration._computed_fields_config(target_kind)

    def _groups(self, target_kind: str) -> dict[str, dict[str, Any]]:
        groups = self.assembly_config(target_kind).get("fieldGroups")
        return groups if isinstance(groups, dict) else {}

    def _required_groups(self, target_kind: str) -> list[str]:
        return sorted(
            group_id
            for group_id, group in self._groups(target_kind).items()
            if group.get("requiredForPromotion") is True
        )

    def _group_fields(self, group: dict[str, Any]) -> list[str]:
        return list(dict.fromkeys([*(group.get("requiredFields") or []), *(group.get("optionalFields") or [])]))

    def _all_group_fields(self, target_kind: str) -> set[str]:
        fields: set[str] = set()
        for group in self._groups(target_kind).values():
            fields.update(self._group_fields(group))
        return fields

    def _group_for_field(self, target_kind: str) -> dict[str, str]:
        mapping: dict[str, str] = {}
        for group_id, group in self._groups(target_kind).items():
            for field_name in self._group_fields(group):
                mapping[field_name] = group_id
        return mapping

    def _row_to_state(self, row: dict[str, Any] | None) -> dict[str, Any] | None:
        if row is None:
            return None
        return {
            "targetKind": row["target_kind"],
            "targetId": row["target_id"],
            "assemblyMode": row["assembly_mode"],
            "status": row["status"],
            "presentGroups": _json_loads(row.get("present_groups_json"), []) or [],
            "missingRequiredGroups": _json_loads(row.get("missing_required_groups_json"), []) or [],
            "activeContributions": _json_loads(row.get("active_contributions_json"), {}) or {},
            "conflictQuarantineId": row.get("conflict_quarantine_id"),
            "conflictReason": row.get("conflict_reason"),
            "lastPromotedRevision": row.get("last_promoted_revision"),
            "provenanceSha256": row.get("provenance_sha256"),
            "updatedAt": row["updated_at"],
            "updatedBy": row["updated_by"],
        }

    def _row_to_contribution(self, row: dict[str, Any]) -> dict[str, Any]:
        return {
            "contributionId": row["contribution_id"],
            "targetKind": row["target_kind"],
            "targetId": row["target_id"],
            "groupId": row["group_id"],
            "sourceSystem": row["source_system"],
            "connectorId": row.get("connector_id"),
            "candidateId": row.get("candidate_id"),
            "datasetId": row.get("dataset_id"),
            "sourceRecordId": row["source_record_id"],
            "sourceVersion": row["source_version"],
            "dataOrigin": row["data_origin"],
            "authorityStatus": row["authority_status"],
            "originMode": row["origin_mode"],
            "fields": _json_loads(row.get("fields_json"), {}) or {},
            "contentSha256": row["content_sha256"],
            "status": row["status"],
            "observedAt": row["observed_at"],
            "recordedAt": row["recorded_at"],
            "recordedBy": row["recorded_by"],
        }

    def public_assembly(self, target_kind: str, target_id: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM object_assembly_states WHERE target_kind = ? AND target_id = ?",
            (target_kind, target_id),
        ).fetchone()
        return self._row_to_state(dict(row) if row else None)

    def list_assemblies(self, *, target_kind: str | None = None, status: str | None = None) -> dict[str, Any]:
        sql = "SELECT * FROM object_assembly_states WHERE 1=1"
        params: list[Any] = []
        if target_kind:
            sql += " AND target_kind = ?"
            params.append(target_kind)
        if status:
            sql += " AND status = ?"
            params.append(status)
        sql += " ORDER BY updated_at DESC, target_id ASC"
        rows = self.conn.execute(sql, params).fetchall()
        items = [self._row_to_state(dict(row)) for row in rows]
        counts = {"incomplete": 0, "promoted": 0, "conflicted": 0}
        all_rows = self.conn.execute(
            "SELECT status, COUNT(*) AS n FROM object_assembly_states GROUP BY status"
        ).fetchall()
        for row in all_rows:
            key = str(row["status"]).lower()
            if key in counts:
                counts[key] = int(row["n"])
        return {"items": items, "summary": counts}

    def get_assembly(self, target_kind: str, target_id: str) -> dict[str, Any]:
        assembly = self.public_assembly(target_kind, target_id)
        if assembly is None:
            raise KeyError(f"拼装状态不存在: {target_kind}:{target_id}")
        rows = self.conn.execute(
            """SELECT * FROM object_field_contributions
               WHERE target_kind = ? AND target_id = ?
               ORDER BY recorded_at DESC, rowid DESC""",
            (target_kind, target_id),
        ).fetchall()
        latest_prov_row = self._latest_provenance_row(target_kind, target_id)
        latest_prov = self._public_provenance(latest_prov_row) if latest_prov_row else None
        return {
            "assembly": assembly,
            "contributions": [self._row_to_contribution(dict(row)) for row in rows],
            "latestProvenance": latest_prov,
            "latestComputedFields": latest_prov.get("computedFields", {}) if latest_prov else {},
            "latestOfficialObject": self._current_official(target_kind, target_id),
        }

    def _latest_provenance_row(self, target_kind: str, target_id: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM object_revision_provenance WHERE target_kind = ? AND target_id = ? "
            "ORDER BY rowid DESC LIMIT 1",
            (target_kind, target_id),
        ).fetchone()
        return dict(row) if row else None

    def _get_provenance_row(self, target_kind: str, target_id: str, revision: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM object_revision_provenance WHERE target_kind = ? AND target_id = ? AND revision = ?",
            (target_kind, target_id, revision),
        ).fetchone()
        return dict(row) if row else None

    def _public_provenance(self, row: dict[str, Any]) -> dict[str, Any]:
        group_hashes = _json_loads(row.get("group_hashes_json"), {}) or {}
        computed_prov = _json_loads(row.get("computed_provenance_json"), {}) or {}
        return {
            "targetKind": row["target_kind"],
            "targetId": row["target_id"],
            "revision": row["revision"],
            "assemblyMode": row["assembly_mode"],
            "fieldProvenance": _json_loads(row.get("field_provenance_json"), {}) or {},
            "groupHashes": group_hashes,
            "computedFields": _json_loads(row.get("computed_fields_json"), {}) or {},
            "computedProvenance": computed_prov,
            "contributionIds": _json_loads(row.get("contribution_ids_json"), []) or [],
            "provenanceSha256": provenance_sha256(row["assembly_mode"], group_hashes, computed_prov),
            "sourceAction": row["source_action"],
            "recordedBy": row["recorded_by"],
            "recordedAt": row["recorded_at"],
        }

    def get_revision_provenance(self, target_kind: str, target_id: str, revision: str) -> dict[str, Any]:
        row = self._get_provenance_row(target_kind, target_id, revision)
        if row is None:
            raise KeyError(f"修订血缘不存在: {target_kind}:{target_id}@{revision}")
        return self._public_provenance(row)

    def _current_official(self, target_kind: str, target_id: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            """SELECT c.payload_json FROM current_object_revisions r
               JOIN cdm_objects c ON c.kind = r.kind AND c.id = r.id AND c.revision = r.latest_revision
               WHERE r.kind = ? AND r.id = ?""",
            (target_kind, target_id),
        ).fetchone()
        return _json_loads(row["payload_json"], {}) if row else None

    def _state_row(self, target_kind: str, target_id: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM object_assembly_states WHERE target_kind = ? AND target_id = ?",
            (target_kind, target_id),
        ).fetchone()
        return dict(row) if row else None

    def _active_contributions(self, target_kind: str, target_id: str) -> list[dict[str, Any]]:
        group_order = list(self._groups(target_kind).keys())
        rows = self.conn.execute(
            """SELECT * FROM object_field_contributions
               WHERE target_kind = ? AND target_id = ? AND status = 'ACTIVE'""",
            (target_kind, target_id),
        ).fetchall()
        result = [dict(row) for row in rows]
        result.sort(key=lambda r: (group_order.index(r["group_id"]) if r["group_id"] in group_order else 999, r["recorded_at"]))
        return result

    # ------------------------------------------------------------------
    # 拒绝/隔离工具
    # ------------------------------------------------------------------
    def _quarantine_candidate(
        self,
        candidate_row: dict[str, Any],
        candidate_obj: dict[str, Any],
        *,
        stage: str,
        error_code: str,
        message: str,
        payload: Any,
    ) -> dict[str, Any]:
        quarantine = self.integration._record_quarantine(
            connector_id=candidate_row["connector_id"],
            dataset_id=candidate_row["dataset_id"],
            mapping_version=candidate_row["mapping_version"],
            source_record_id=candidate_row["source_record_id"],
            source_version=candidate_row["source_version"],
            stage=stage,
            error_code=error_code,
            message=message,
            payload=payload,
        )
        self.conn.execute(
            "UPDATE integration_candidates SET status = 'QUARANTINED' WHERE candidate_id = ?",
            (candidate_row["candidate_id"],),
        )
        write_audit_record(
            self.conn,
            tx_id=f"tx-assembly-{uuid.uuid4().hex[:16]}",
            action="PROMOTE_INTEGRATION_CANDIDATE_REJECTED",
            actor=str(candidate_row.get("_actor") or "data-steward"),
            target_kind="IntegrationCandidate",
            target_id=candidate_row["candidate_id"],
            target_revision=str(candidate_obj.get("revision") or "v1"),
            before_state={"status": candidate_row["status"]},
            after_state={
                "status": "QUARANTINED",
                "errorCode": error_code,
                "stage": stage,
                "quarantineId": quarantine["quarantineId"],
            },
            recorded_at=utc_now(),
        )
        return quarantine

    def _raise_error(
        self,
        candidate_row: dict[str, Any],
        candidate_obj: dict[str, Any],
        *,
        stage: str,
        error_code: str,
        message: str,
        payload: Any,
    ) -> None:
        quarantine = self._quarantine_candidate(
            candidate_row,
            candidate_obj,
            stage=stage,
            error_code=error_code,
            message=message,
            payload=payload,
        )
        raise AssemblyPromoteError(
            error_code,
            message,
            quarantine_id=quarantine["quarantineId"],
            assembly=self.public_assembly(candidate_row["target_kind"], candidate_row["target_id"]),
            stage=stage,
        )

    def _candidate_response(
        self,
        candidate_id: str,
        outcome: str,
        *,
        object_payload: dict[str, Any] | None = None,
        already_promoted: bool = False,
    ) -> dict[str, Any]:
        candidate = self.integration.get_candidate(candidate_id)
        candidate["outcome"] = outcome
        candidate["assembly"] = self.public_assembly(candidate["targetKind"], candidate["targetId"])
        candidate["alreadyPromoted"] = already_promoted
        if object_payload is not None:
            candidate["object"] = object_payload
        return candidate

    # ------------------------------------------------------------------
    # 片段与状态写入
    # ------------------------------------------------------------------
    def _insert_contribution(
        self,
        *,
        target_kind: str,
        target_id: str,
        group_id: str,
        source_system: str,
        connector_id: str | None,
        candidate_id: str | None,
        dataset_id: str | None,
        source_record_id: str,
        source_version: str,
        data_origin: str,
        authority_status: str,
        origin_mode: str,
        fields: dict[str, Any],
        content_sha256: str,
        status: str,
        observed_at: str,
        recorded_at: str,
        recorded_by: str,
    ) -> str:
        contribution_id = f"ofc-{uuid.uuid4().hex[:12]}"
        self.conn.execute(
            """INSERT INTO object_field_contributions (
                   contribution_id, target_kind, target_id, group_id, source_system,
                   connector_id, candidate_id, dataset_id, source_record_id, source_version,
                   data_origin, authority_status, origin_mode, fields_json, content_sha256,
                   status, observed_at, recorded_at, recorded_by
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                contribution_id,
                target_kind,
                target_id,
                group_id,
                source_system,
                connector_id,
                candidate_id,
                dataset_id,
                source_record_id,
                source_version,
                data_origin,
                authority_status,
                origin_mode,
                canonical_json(fields),
                content_sha256,
                status,
                observed_at,
                recorded_at,
                recorded_by,
            ),
        )
        return contribution_id

    def _promote_participating_candidates(
        self,
        *,
        active: list[dict[str, Any]],
        actor: str,
        now: str,
        revision: str,
        current_candidate_id: str | None = None,
    ) -> None:
        participant_ids = [current_candidate_id] if current_candidate_id else []
        for item in active:
            if item.get("candidate_id"):
                participant_ids.append(item["candidate_id"])
        for cid in list(dict.fromkeys(participant_ids)):
            existing = self.conn.execute(
                "SELECT status FROM integration_candidates WHERE candidate_id = ?", (cid,)
            ).fetchone()
            if existing is None:
                continue
            if cid == current_candidate_id or existing["status"] == "STAGED_IN_ASSEMBLY":
                self.conn.execute(
                    """UPDATE integration_candidates
                       SET status = 'PROMOTED', promoted_at = ?, promoted_by = ?, official_revision = ?
                       WHERE candidate_id = ?""",
                    (now, actor, revision, cid),
                )

    def _upsert_state(
        self,
        *,
        target_kind: str,
        target_id: str,
        assembly_mode: str,
        status: str,
        present_groups: list[str],
        missing_required_groups: list[str],
        active_contributions: dict[str, str],
        conflict_quarantine_id: str | None,
        conflict_reason: str | None,
        last_promoted_revision: str | None,
        provenance_sha256_value: str | None,
        actor: str,
        updated_at: str,
    ) -> None:
        self.conn.execute(
            """INSERT INTO object_assembly_states (
                   target_kind, target_id, assembly_mode, status,
                   present_groups_json, missing_required_groups_json, active_contributions_json,
                   conflict_quarantine_id, conflict_reason, last_promoted_revision,
                   provenance_sha256, updated_at, updated_by
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(target_kind, target_id) DO UPDATE SET
                   assembly_mode = excluded.assembly_mode,
                   status = excluded.status,
                   present_groups_json = excluded.present_groups_json,
                   missing_required_groups_json = excluded.missing_required_groups_json,
                   active_contributions_json = excluded.active_contributions_json,
                   conflict_quarantine_id = excluded.conflict_quarantine_id,
                   conflict_reason = excluded.conflict_reason,
                   last_promoted_revision = excluded.last_promoted_revision,
                   provenance_sha256 = excluded.provenance_sha256,
                   updated_at = excluded.updated_at,
                   updated_by = excluded.updated_by""",
            (
                target_kind,
                target_id,
                assembly_mode,
                status,
                json.dumps(present_groups, ensure_ascii=False),
                json.dumps(missing_required_groups, ensure_ascii=False),
                json.dumps(active_contributions, ensure_ascii=False, sort_keys=True),
                conflict_quarantine_id,
                conflict_reason,
                last_promoted_revision,
                provenance_sha256_value,
                updated_at,
                actor,
            ),
        )

    def _mark_conflict(
        self,
        *,
        target_kind: str,
        target_id: str,
        assembly_mode: str,
        quarantine_id: str,
        reason: str,
        last_promoted_revision: str | None,
        actor: str,
        now: str,
    ) -> None:
        active = self._active_contributions(target_kind, target_id)
        present = [row["group_id"] for row in active]
        required = self._required_groups(target_kind)
        missing = [gid for gid in required if gid not in present]
        existing_state = self._state_row(target_kind, target_id)
        existing_sha = existing_state.get("provenance_sha256") if existing_state else None
        self._upsert_state(
            target_kind=target_kind,
            target_id=target_id,
            assembly_mode=assembly_mode,
            status="CONFLICTED",
            present_groups=present,
            missing_required_groups=missing,
            active_contributions={row["group_id"]: row["contribution_id"] for row in active},
            conflict_quarantine_id=quarantine_id,
            conflict_reason=reason,
            last_promoted_revision=last_promoted_revision,
            provenance_sha256_value=existing_sha,
            actor=actor,
            updated_at=now,
        )

    def _write_provenance(
        self,
        *,
        target_kind: str,
        target_id: str,
        revision: str,
        assembly_mode: str,
        field_provenance: dict[str, Any],
        group_hashes: dict[str, str],
        computed_fields: dict[str, Any],
        computed_provenance: dict[str, Any],
        contribution_ids: list[str],
        source_action: str,
        actor: str,
        now: str,
    ) -> None:
        self.conn.execute(
            """INSERT OR REPLACE INTO object_revision_provenance (
                   target_kind, target_id, revision, assembly_mode,
                   field_provenance_json, group_hashes_json,
                   computed_fields_json, computed_provenance_json,
                   contribution_ids_json, source_action, recorded_by, recorded_at
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                target_kind,
                target_id,
                revision,
                assembly_mode,
                canonical_json(field_provenance),
                canonical_json(group_hashes),
                canonical_json(computed_fields),
                canonical_json(computed_provenance),
                json.dumps(contribution_ids, ensure_ascii=False),
                source_action,
                actor,
                now,
            ),
        )

    def _temporal_group_for_contribution(self, contribution: dict[str, Any], baseline_obj: dict[str, Any] | None) -> str:
        if contribution.get("origin_mode") == "EXISTING_OFFICIAL_BASELINE":
            return str((baseline_obj or {}).get("temporalGroup") or "historical_current_state")
        candidate_id = contribution.get("candidate_id")
        if candidate_id:
            row = self.conn.execute(
                "SELECT candidate_json FROM integration_candidates WHERE candidate_id = ?", (candidate_id,)
            ).fetchone()
            if row:
                candidate_obj = _json_loads(row["candidate_json"], {}) or {}
                return str(candidate_obj.get("temporalGroup") or "historical_current_state")
        return "historical_current_state"

    # ------------------------------------------------------------------
    # 提升主流程
    # ------------------------------------------------------------------
    def promote(
        self,
        candidate_row: dict[str, Any],
        candidate_obj: dict[str, Any],
        mapped_fields: dict[str, Any],
        *,
        actor: str,
        extra_fields: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        row = dict(candidate_row)
        row["_actor"] = actor
        candidate_id = row["candidate_id"]
        target_kind = row["target_kind"]
        target_id = row["target_id"]
        assembly = self.assembly_config(target_kind)
        assembly_mode = str(assembly.get("mode") or "multi_source_disjoint")
        groups = self._groups(target_kind)
        computed_cfg = self.computed_config(target_kind)
        now = utc_now()

        # 1. 候选状态前置检查
        if row["status"] == "PROMOTED":
            return self._candidate_response(
                candidate_id,
                "IDEMPOTENT_REPLAY",
                object_payload=self._current_official(target_kind, target_id),
                already_promoted=True,
            )
        if row["status"] == "STAGED_IN_ASSEMBLY":
            linked = self.conn.execute(
                "SELECT 1 FROM object_field_contributions WHERE candidate_id = ? AND status = 'ACTIVE' LIMIT 1",
                (candidate_id,),
            ).fetchone()
            if linked:
                return self._candidate_response(
                    candidate_id,
                    "IDEMPOTENT_REPLAY",
                    object_payload=self._current_official(target_kind, target_id),
                    already_promoted=False,
                )
        elif row["status"] in ("QUARANTINED", "REJECTED"):
            raise ValueError(f"候选状态 {row['status']} 不允许提升: {candidate_id}")

        # 2. 计算字段只读拦截
        readonly = sorted(field for field in mapped_fields if field in computed_cfg)
        if readonly:
            self._raise_error(
                row,
                candidate_obj,
                stage="ASSEMBLY_COMPUTED_READONLY",
                error_code=E_ASSEMBLY_COMPUTED_FIELD_READONLY,
                message=f"候选包含系统计算字段（只读），禁止外部写入: {','.join(readonly)}",
                payload={"candidate": candidate_obj, "readonlyFields": readonly},
            )

        # 3. 权威矩阵字段级校验
        connector_meta = self.integration._connectors.get(row["connector_id"], {})
        connector_system = str(connector_meta.get("systemKind") or "UNKNOWN")
        allowed, violations, authority_details = self.integration._authority_decision(
            target_kind=target_kind,
            mapped_fields=mapped_fields,
            connector_system=connector_system,
            action=None,
        )
        if not allowed:
            self._raise_error(
                row,
                candidate_obj,
                stage="PROMOTION_AUTHORITY",
                error_code="E_AUTHORITY_VIOLATION",
                message="候选字段越界，被权威归属矩阵拒绝: " + "; ".join(violations),
                payload={"candidate": candidate_obj, "authority": authority_details},
            )

        # 4. 字段组归属与组内完整性校验
        inbound_groups = [
            (gid, group)
            for gid, group in groups.items()
            if group.get("writeMode") == "inbound_contribution" and group.get("ownerSystem") == connector_system
        ]
        if len(inbound_groups) != 1:
            self._raise_error(
                row,
                candidate_obj,
                stage="ASSEMBLY_AUTHORITY",
                error_code=E_ASSEMBLY_GROUP_VIOLATION,
                message=f"连接器系统 {connector_system} 未唯一匹配到 {target_kind} 的入站字段组",
                payload={"candidate": candidate_obj, "connectorSystem": connector_system},
            )
        group_id, group = inbound_groups[0]
        group_fields = self._group_fields(group)
        group_field_set = set(group_fields)
        identity_aliases = _IDENTITY_ALIASES.get(target_kind, frozenset())
        outside = sorted(
            field
            for field in mapped_fields
            if field not in group_field_set and field not in identity_aliases
        )
        if outside:
            self._raise_error(
                row,
                candidate_obj,
                stage="ASSEMBLY_AUTHORITY",
                error_code=E_ASSEMBLY_GROUP_VIOLATION,
                message=f"候选包含不属于字段组 {group_id} 的业务字段: {','.join(outside)}",
                payload={"candidate": candidate_obj, "groupId": group_id, "outsideFields": outside},
            )
        fields_to_store: dict[str, Any] = {}
        for field_name in group_fields:
            if field_name in mapped_fields:
                fields_to_store[field_name] = mapped_fields[field_name]
        # 同组内若包含主键别名（如 WorkOrder.workOrderCode），按业务字段保留；身份别名本身不入片段。
        missing_required = [
            field_name
            for field_name in (group.get("requiredFields") or [])
            if not _present(fields_to_store.get(field_name))
        ]
        if missing_required:
            self._raise_error(
                row,
                candidate_obj,
                stage="ASSEMBLY_GROUP_INCOMPLETE",
                error_code=E_ASSEMBLY_GROUP_INCOMPLETE,
                message=f"字段组 {group_id} 缺少组内必填字段: {','.join(missing_required)}",
                payload={"candidate": candidate_obj, "groupId": group_id, "missingRequiredFields": missing_required},
            )
        content_sha = canonical_sha256(fields_to_store)
        source_version = str(row.get("source_version") or candidate_obj.get("sourceVersion") or "")
        data_origin = str(row.get("data_origin") or candidate_obj.get("dataOrigin") or "synthetic_demo")
        authority_status = "candidate_not_approved"
        if data_origin == "production":
            raw_auth = row.get("authority_status") or candidate_obj.get("authorityStatus")
            if raw_auth in _AUTHORITY_RANK:
                authority_status = str(raw_auth)
        observed_at = str(candidate_obj.get("occurredAt") or candidate_obj.get("receivedAt") or now)

        # 5. 未决冲突锁
        state_row = self._state_row(target_kind, target_id)
        if state_row is not None and state_row["status"] == "CONFLICTED":
            self._raise_error(
                row,
                candidate_obj,
                stage="ASSEMBLY_CONFLICT_LOCK",
                error_code=E_ASSEMBLY_CONFLICT_UNRESOLVED,
                message=f"对象 {target_kind}:{target_id} 存在未决冲突 {state_row.get('conflict_quarantine_id')}，需授权人仲裁后方可继续拼装",
                payload={"candidate": candidate_obj, "conflictQuarantineId": state_row.get("conflict_quarantine_id")},
            )

        # 6. 终态保护
        latest_official = self._current_official(target_kind, target_id)
        latest_rev = str(latest_official.get("revision")) if latest_official else None
        terminal_states = set(assembly.get("terminalStates") or [])
        if latest_official and latest_official.get("orderStatus") in terminal_states:
            self._raise_error(
                row,
                candidate_obj,
                stage="ASSEMBLY_TERMINAL_STATE",
                error_code=E_ASSEMBLY_TERMINAL_STATE_BLOCKED,
                message=f"工单已处于终态 {latest_official.get('orderStatus')}，禁止再写入或自动改版",
                payload={"candidate": candidate_obj, "orderStatus": latest_official.get("orderStatus")},
            )

        # 7. 版本格式校验（必须先于基线接管与版本序比较）
        version_format = str(group.get("sourceVersionFormat") or "integer")
        try:
            incoming_version_key = parse_source_version(version_format, source_version)
        except ValueError as exc:
            self._raise_error(
                row,
                candidate_obj,
                stage="ASSEMBLY_VERSION_FORMAT",
                error_code=E_ASSEMBLY_STALE_SOURCE_VERSION,
                message=str(exc),
                payload={"candidate": candidate_obj, "groupId": group_id, "sourceVersion": source_version},
            )

        # 8. 既有正式对象首次基线比对
        if state_row is None and latest_official is not None:
            baseline_adoption_result = self._handle_baseline(
                row=row,
                candidate_obj=candidate_obj,
                actor=actor,
                target_kind=target_kind,
                target_id=target_id,
                assembly_mode=assembly_mode,
                group_id=group_id,
                group=group,
                fields_to_store=fields_to_store,
                content_sha=content_sha,
                source_system=connector_system,
                source_version=source_version,
                data_origin=data_origin,
                authority_status=authority_status,
                observed_at=observed_at,
                now=now,
                baseline=latest_official,
            )
            if baseline_adoption_result["done"]:
                return baseline_adoption_result["response"]
            state_row = self._state_row(target_kind, target_id)

        # 9. 版本序与内容冲突
        prev_row = self.conn.execute(
            """SELECT * FROM object_field_contributions
               WHERE target_kind = ? AND target_id = ? AND group_id = ? AND status = 'ACTIVE'
               LIMIT 1""",
            (target_kind, target_id, group_id),
        ).fetchone()
        prev = dict(prev_row) if prev_row else None
        if prev is not None and prev.get("origin_mode") != "EXISTING_OFFICIAL_BASELINE":
            try:
                prev_key = parse_source_version(version_format, prev["source_version"])
            except ValueError:
                prev_key = -1
            if incoming_version_key < prev_key:
                self._raise_error(
                    row,
                    candidate_obj,
                    stage="ASSEMBLY_STALE_VERSION",
                    error_code=E_ASSEMBLY_STALE_SOURCE_VERSION,
                    message=f"字段组 {group_id} 收到旧版本 {source_version}（当前生效 {prev['source_version']}），保留现有片段不变",
                    payload={"candidate": candidate_obj, "groupId": group_id, "currentVersion": prev["source_version"]},
                )
            if incoming_version_key == prev_key:
                if content_sha == prev["content_sha256"]:
                    if state_row and state_row["status"] == "PROMOTED" and state_row.get("last_promoted_revision"):
                        self.conn.execute(
                            """UPDATE integration_candidates
                               SET status = 'PROMOTED', promoted_at = ?, promoted_by = ?, official_revision = ?
                               WHERE candidate_id = ?""",
                            (now, actor, state_row["last_promoted_revision"], candidate_id),
                        )
                    else:
                        self.conn.execute(
                            "UPDATE integration_candidates SET status = 'STAGED_IN_ASSEMBLY' WHERE candidate_id = ?",
                            (candidate_id,),
                        )
                    write_audit_record(
                        self.conn,
                        tx_id=f"tx-assembly-{uuid.uuid4().hex[:16]}",
                        action="ASSEMBLY_IDEMPOTENT_REPLAY",
                        actor=actor,
                        target_kind="IntegrationCandidate",
                        target_id=candidate_id,
                        target_revision=str(candidate_obj.get("revision") or "v1"),
                        before_state={"status": row["status"]},
                        after_state={"status": "IDEMPOTENT_REPLAY", "groupId": group_id, "sourceVersion": source_version},
                        recorded_at=now,
                    )
                    return self._candidate_response(
                        candidate_id,
                        "IDEMPOTENT_REPLAY",
                        object_payload=latest_official,
                    )
                contribution_id = self._insert_contribution(
                    target_kind=target_kind,
                    target_id=target_id,
                    group_id=group_id,
                    source_system=connector_system,
                    connector_id=row["connector_id"],
                    candidate_id=candidate_id,
                    dataset_id=row["dataset_id"],
                    source_record_id=row["source_record_id"],
                    source_version=source_version,
                    data_origin=data_origin,
                    authority_status=authority_status,
                    origin_mode="INBOUND_CONTRIBUTION",
                    fields=fields_to_store,
                    content_sha256=content_sha,
                    status="CONFLICTED",
                    observed_at=observed_at,
                    recorded_at=now,
                    recorded_by=actor,
                )
                prev_fields = _json_loads(prev.get("fields_json"), {}) or {}
                differences: dict[str, dict[str, Any]] = {}
                for field_name in sorted(set(prev_fields.keys()) | set(fields_to_store.keys())):
                    old_val = prev_fields.get(field_name)
                    new_val = fields_to_store.get(field_name)
                    if canonical_sha256(old_val) != canonical_sha256(new_val):
                        differences[field_name] = {"active": old_val, "incoming": new_val}
                message = f"字段组 {group_id} 同版本 {source_version} 但内容不同，已隔离待仲裁"
                quarantine = self._quarantine_candidate(
                    row,
                    candidate_obj,
                    stage="ASSEMBLY_CONTENT_CONFLICT",
                    error_code=E_ASSEMBLY_VERSION_CONTENT_CONFLICT,
                    message=message,
                    payload={
                        "candidate": candidate_obj,
                        "sourceSystem": connector_system,
                        "groupId": group_id,
                        "contributionId": contribution_id,
                        "existingContributionId": prev["contribution_id"],
                        "incomingContentSha256": content_sha,
                        "activeContentSha256": prev["content_sha256"],
                        "differences": differences,
                    },
                )
                self._mark_conflict(
                    target_kind=target_kind,
                    target_id=target_id,
                    assembly_mode=assembly_mode,
                    quarantine_id=quarantine["quarantineId"],
                    reason=E_ASSEMBLY_VERSION_CONTENT_CONFLICT,
                    last_promoted_revision=(state_row.get("last_promoted_revision") if state_row else latest_rev),
                    actor=actor,
                    now=now,
                )
                raise AssemblyPromoteError(
                    E_ASSEMBLY_VERSION_CONTENT_CONFLICT,
                    message,
                    quarantine_id=quarantine["quarantineId"],
                    assembly=self.public_assembly(target_kind, target_id),
                    stage="ASSEMBLY_CONTENT_CONFLICT",
                )

        # 10. 来源隔离交叉检查（同组旧 ACTIVE 即将被替换，不计入交叉对象）
        other_active = [
            dict(item)
            for item in self.conn.execute(
                """SELECT * FROM object_field_contributions
                   WHERE target_kind = ? AND target_id = ? AND status = 'ACTIVE'
                     AND group_id <> ?""",
                (target_kind, target_id, group_id),
            ).fetchall()
        ]
        mixed = next((item for item in other_active if item["data_origin"] != data_origin), None)
        if mixed is not None:
            contribution_id = self._insert_contribution(
                target_kind=target_kind,
                target_id=target_id,
                group_id=group_id,
                source_system=connector_system,
                connector_id=row["connector_id"],
                candidate_id=candidate_id,
                dataset_id=row["dataset_id"],
                source_record_id=row["source_record_id"],
                source_version=source_version,
                data_origin=data_origin,
                authority_status=authority_status,
                origin_mode="INBOUND_CONTRIBUTION",
                fields=fields_to_store,
                content_sha256=content_sha,
                status="CONFLICTED",
                observed_at=observed_at,
                recorded_at=now,
                recorded_by=actor,
            )
            message = (
                f"来源隔离阻断：接入片段 dataOrigin={data_origin}，现有片段 "
                f"{mixed['group_id']} dataOrigin={mixed['data_origin']}，禁止混拼"
            )
            quarantine = self._quarantine_candidate(
                row,
                candidate_obj,
                stage="ASSEMBLY_ORIGIN_MIX",
                error_code=E_ASSEMBLY_ORIGIN_MIX_FORBIDDEN,
                message=message,
                payload={
                    "candidate": candidate_obj,
                    "sourceSystem": connector_system,
                    "groupId": group_id,
                    "conflictContributionId": contribution_id,
                    "existingGroupId": mixed["group_id"],
                    "incomingDataOrigin": data_origin,
                    "existingDataOrigin": mixed["data_origin"],
                },
            )
            self._mark_conflict(
                target_kind=target_kind,
                target_id=target_id,
                assembly_mode=assembly_mode,
                quarantine_id=quarantine["quarantineId"],
                reason=E_ASSEMBLY_ORIGIN_MIX_FORBIDDEN,
                last_promoted_revision=(state_row.get("last_promoted_revision") if state_row else latest_rev),
                actor=actor,
                now=now,
            )
            raise AssemblyPromoteError(
                E_ASSEMBLY_ORIGIN_MIX_FORBIDDEN,
                message,
                quarantine_id=quarantine["quarantineId"],
                assembly=self.public_assembly(target_kind, target_id),
                stage="ASSEMBLY_ORIGIN_MIX",
            )

        # 11. 内层保存点：暂存片段、凑齐判定、计算求值与原子升版
        try:
            with self.conn:
                return self._stage_and_maybe_promote(
                    row=row,
                    candidate_obj=candidate_obj,
                    actor=actor,
                    target_kind=target_kind,
                    target_id=target_id,
                    assembly_mode=assembly_mode,
                    group_id=group_id,
                    group=group,
                    fields_to_store=fields_to_store,
                    content_sha=content_sha,
                    connector_system=connector_system,
                    source_version=source_version,
                    data_origin=data_origin,
                    authority_status=authority_status,
                    observed_at=observed_at,
                    now=now,
                    prev=prev,
                    latest_official=latest_official,
                    state_row=state_row,
                    extra_fields=extra_fields,
                )
        except _InnerReject as exc:
            self._raise_error(
                row,
                candidate_obj,
                stage=exc.stage,
                error_code=exc.code,
                message=exc.message,
                payload=exc.payload if exc.payload is not None else {"candidate": candidate_obj},
            )
            raise  # pragma: no cover

    # ------------------------------------------------------------------
    # 基线接管 / 冲突
    # ------------------------------------------------------------------
    def _handle_baseline(
        self,
        *,
        row: dict[str, Any],
        candidate_obj: dict[str, Any],
        actor: str,
        target_kind: str,
        target_id: str,
        assembly_mode: str,
        group_id: str,
        group: dict[str, Any],
        fields_to_store: dict[str, Any],
        content_sha: str,
        source_system: str,
        source_version: str,
        data_origin: str,
        authority_status: str,
        observed_at: str,
        now: str,
        baseline: dict[str, Any],
    ) -> dict[str, Any]:
        baseline_origin = str(baseline.get("dataOrigin") or data_origin)
        if data_origin != baseline_origin:
            contribution_id = self._insert_contribution(
                target_kind=target_kind,
                target_id=target_id,
                group_id=group_id,
                source_system=source_system,
                connector_id=row["connector_id"],
                candidate_id=row["candidate_id"],
                dataset_id=row["dataset_id"],
                source_record_id=row["source_record_id"],
                source_version=source_version,
                data_origin=data_origin,
                authority_status=authority_status,
                origin_mode="INBOUND_CONTRIBUTION",
                fields=fields_to_store,
                content_sha256=content_sha,
                status="CONFLICTED",
                observed_at=observed_at,
                recorded_at=now,
                recorded_by=actor,
            )
            message = (
                f"来源隔离阻断：接入片段 dataOrigin={data_origin}，现有正式基线 "
                f"dataOrigin={baseline_origin}，禁止混拼"
            )
            quarantine = self._quarantine_candidate(
                row,
                candidate_obj,
                stage="ASSEMBLY_ORIGIN_MIX",
                error_code=E_ASSEMBLY_ORIGIN_MIX_FORBIDDEN,
                message=message,
                payload={
                    "candidate": candidate_obj,
                    "sourceSystem": source_system,
                    "groupId": group_id,
                    "conflictContributionId": contribution_id,
                    "baselineRevision": baseline["revision"],
                    "incomingDataOrigin": data_origin,
                    "existingDataOrigin": baseline_origin,
                },
            )
            self._mark_conflict(
                target_kind=target_kind,
                target_id=target_id,
                assembly_mode=assembly_mode,
                quarantine_id=quarantine["quarantineId"],
                reason=E_ASSEMBLY_ORIGIN_MIX_FORBIDDEN,
                last_promoted_revision=str(baseline["revision"]),
                actor=actor,
                now=now,
            )
            raise AssemblyPromoteError(
                E_ASSEMBLY_ORIGIN_MIX_FORBIDDEN,
                message,
                quarantine_id=quarantine["quarantineId"],
                assembly=self.public_assembly(target_kind, target_id),
                stage="ASSEMBLY_ORIGIN_MIX",
            )

        differences: dict[str, dict[str, Any]] = {}
        for field_name in fields_to_store:
            if field_name in baseline:
                if canonical_sha256(fields_to_store[field_name]) != canonical_sha256(baseline[field_name]):
                    differences[field_name] = {
                        "baseline": baseline[field_name],
                        "incoming": fields_to_store[field_name],
                    }
        if differences:
            contribution_id = self._insert_contribution(
                target_kind=target_kind,
                target_id=target_id,
                group_id=group_id,
                source_system=source_system,
                connector_id=row["connector_id"],
                candidate_id=row["candidate_id"],
                dataset_id=row["dataset_id"],
                source_record_id=row["source_record_id"],
                source_version=source_version,
                data_origin=data_origin,
                authority_status=authority_status,
                origin_mode="INBOUND_CONTRIBUTION",
                fields=fields_to_store,
                content_sha256=content_sha,
                status="CONFLICTED",
                observed_at=observed_at,
                recorded_at=now,
                recorded_by=actor,
            )
            message = (
                f"首次拼装与既有正式工单 {baseline['revision']} 基线冲突，差异字段: "
                f"{','.join(sorted(differences))}"
            )
            quarantine = self._quarantine_candidate(
                row,
                candidate_obj,
                stage="ASSEMBLY_BASELINE_CONFLICT",
                error_code=E_ASSEMBLY_BASELINE_CONFLICT,
                message=message,
                payload={
                    "candidate": candidate_obj,
                    "sourceSystem": source_system,
                    "groupId": group_id,
                    "contributionId": contribution_id,
                    "baselineRevision": baseline["revision"],
                    "differences": differences,
                },
            )
            self._mark_conflict(
                target_kind=target_kind,
                target_id=target_id,
                assembly_mode=assembly_mode,
                quarantine_id=quarantine["quarantineId"],
                reason=E_ASSEMBLY_BASELINE_CONFLICT,
                last_promoted_revision=str(baseline["revision"]),
                actor=actor,
                now=now,
            )
            raise AssemblyPromoteError(
                E_ASSEMBLY_BASELINE_CONFLICT,
                message,
                quarantine_id=quarantine["quarantineId"],
                assembly=self.public_assembly(target_kind, target_id),
                stage="ASSEMBLY_BASELINE_CONFLICT",
            )

        incoming_contribution_id = self._insert_contribution(
            target_kind=target_kind,
            target_id=target_id,
            group_id=group_id,
            source_system=source_system,
            connector_id=row["connector_id"],
            candidate_id=row["candidate_id"],
            dataset_id=row["dataset_id"],
            source_record_id=row["source_record_id"],
            source_version=source_version,
            data_origin=data_origin,
            authority_status=authority_status,
            origin_mode="INBOUND_CONTRIBUTION",
            fields=fields_to_store,
            content_sha256=content_sha,
            status="ACTIVE",
            observed_at=observed_at,
            recorded_at=now,
            recorded_by=actor,
        )
        groups = self._groups(target_kind)
        required_groups = self._required_groups(target_kind)
        active = self._active_contributions(target_kind, target_id)
        present_groups = [item["group_id"] for item in active]
        missing_groups = [gid for gid in required_groups if gid not in present_groups]
        baseline_fill_ok = True
        for gid in missing_groups:
            other_group = groups[gid]
            if any(not _present(baseline.get(name)) for name in (other_group.get("requiredFields") or [])):
                baseline_fill_ok = False
                break
        if missing_groups and not baseline_fill_ok:
            self._upsert_state(
                target_kind=target_kind,
                target_id=target_id,
                assembly_mode=assembly_mode,
                status="INCOMPLETE",
                present_groups=present_groups,
                missing_required_groups=missing_groups,
                active_contributions={item["group_id"]: item["contribution_id"] for item in active},
                conflict_quarantine_id=None,
                conflict_reason=None,
                last_promoted_revision=str(baseline["revision"]),
                provenance_sha256_value=None,
                actor=actor,
                updated_at=now,
            )
            self.conn.execute(
                "UPDATE integration_candidates SET status = 'STAGED_IN_ASSEMBLY' WHERE candidate_id = ?",
                (row["candidate_id"],),
            )
            write_audit_record(
                self.conn,
                tx_id=f"tx-assembly-{uuid.uuid4().hex[:16]}",
                action="STAGE_ASSEMBLY_CONTRIBUTION",
                actor=actor,
                target_kind=target_kind,
                target_id=target_id,
                target_revision=str(baseline["revision"]),
                before_state={"baselineRevision": baseline["revision"]},
                after_state={"groupId": group_id, "contributionId": incoming_contribution_id, "missingGroups": missing_groups},
                recorded_at=now,
            )
            return {"done": True, "response": self._candidate_response(row["candidate_id"], "STAGED_INCOMPLETE")}

        existing_group_ids = {item["group_id"] for item in active}
        for other_id in missing_groups:
            if other_id in existing_group_ids:
                continue
            other_group = groups[other_id]
            other_fields = {
                name: copy.deepcopy(baseline[name])
                for name in self._group_fields(other_group)
                if name in baseline
            }
            other_sha = canonical_sha256(other_fields)
            self._insert_contribution(
                target_kind=target_kind,
                target_id=target_id,
                group_id=other_id,
                source_system=str(baseline.get("sourceSystem") or "UNKNOWN"),
                connector_id=None,
                candidate_id=None,
                dataset_id=None,
                source_record_id=str(baseline.get("sourceRecordId") or target_id),
                source_version=str(baseline.get("sourceVersion") or baseline.get("externalVersion") or "0"),
                data_origin=str(baseline.get("dataOrigin") or data_origin),
                authority_status=str(baseline.get("authorityStatus") or "candidate_not_approved"),
                origin_mode="EXISTING_OFFICIAL_BASELINE",
                fields=other_fields,
                content_sha256=other_sha,
                status="ACTIVE",
                observed_at=str(baseline.get("occurredAt") or now),
                recorded_at=now,
                recorded_by=actor,
            )
        active = self._active_contributions(target_kind, target_id)
        group_hashes = {item["group_id"]: item["content_sha256"] for item in active}
        controlled_map = self._group_for_field(target_kind)
        for gid, g in groups.items():
            if g.get("writeMode") != "controlled_action_only":
                continue
            sub = {name: baseline[name] for name in self._group_fields(g) if name in baseline}
            group_hashes[gid] = canonical_sha256(sub)
        field_provenance: dict[str, Any] = {}
        for item in active:
            fields = _json_loads(item["fields_json"], {}) or {}
            for field_name in fields:
                field_provenance[field_name] = {
                    "groupId": item["group_id"],
                    "sourceSystem": item["source_system"],
                    "sourceRecordId": item["source_record_id"],
                    "sourceVersion": item["source_version"],
                    "contributionId": item["contribution_id"],
                    "originMode": item["origin_mode"],
                    "contentSha256": item["content_sha256"],
                    "observedAt": item["observed_at"],
                    "recordedAt": item["recorded_at"],
                }
        for field_name, value in baseline.items():
            if field_name in _BASE_META_FIELDS or field_name in field_provenance:
                continue
            group_for_field = controlled_map.get(field_name)
            field_provenance[field_name] = {
                "groupId": group_for_field,
                "sourceSystem": str(baseline.get("sourceSystem") or "UNKNOWN"),
                "sourceRecordId": baseline.get("sourceRecordId"),
                "sourceVersion": str(baseline.get("sourceVersion") or baseline.get("externalVersion") or "0"),
                "originMode": "EXISTING_OFFICIAL_BASELINE",
                "observedAt": baseline.get("occurredAt"),
                "recordedAt": now,
            }
        computed_cfg = self.computed_config(target_kind)
        try:
            computed_fields, computed_prov = evaluate_computed_fields(computed_cfg, baseline)
        except ComputedEvalError:
            computed_fields, computed_prov = {}, {}
        prov_sha = provenance_sha256(assembly_mode, group_hashes, computed_prov)
        contribution_ids = [item["contribution_id"] for item in active]
        self._write_provenance(
            target_kind=target_kind,
            target_id=target_id,
            revision=str(baseline["revision"]),
            assembly_mode=assembly_mode,
            field_provenance=field_provenance,
            group_hashes=group_hashes,
            computed_fields=computed_fields,
            computed_provenance=computed_prov,
            contribution_ids=contribution_ids,
            source_action="BASELINE_ADOPTED",
            actor=actor,
            now=now,
        )
        present = [item["group_id"] for item in active]
        for gid in groups:
            if gid not in present and gid in group_hashes:
                present.append(gid)
        self._upsert_state(
            target_kind=target_kind,
            target_id=target_id,
            assembly_mode=assembly_mode,
            status="PROMOTED",
            present_groups=present,
            missing_required_groups=[],
            active_contributions={item["group_id"]: item["contribution_id"] for item in active},
            conflict_quarantine_id=None,
            conflict_reason=None,
            last_promoted_revision=str(baseline["revision"]),
            provenance_sha256_value=prov_sha,
            actor=actor,
            updated_at=now,
        )
        self.conn.execute(
            """UPDATE integration_candidates
               SET status = 'PROMOTED', promoted_at = ?, promoted_by = ?, official_revision = ?
               WHERE candidate_id = ?""",
            (now, actor, baseline["revision"], row["candidate_id"]),
        )
        write_audit_record(
            self.conn,
            tx_id=f"tx-assembly-{uuid.uuid4().hex[:16]}",
            action="BASELINE_ADOPT_OBJECT",
            actor=actor,
            target_kind=target_kind,
            target_id=target_id,
            target_revision=str(baseline["revision"]),
            before_state={"baselineRevision": baseline["revision"]},
            after_state={"outcome": "BASELINE_ADOPTED", "contributionId": incoming_contribution_id, "groupHashes": group_hashes},
            recorded_at=now,
        )
        return {
            "done": True,
            "response": self._candidate_response(
                row["candidate_id"],
                "BASELINE_ADOPTED",
                object_payload=baseline,
            ),
        }

    # ------------------------------------------------------------------
    # 暂存与晋升（内层保存点内）
    # ------------------------------------------------------------------
    def _stage_and_maybe_promote(
        self,
        *,
        row: dict[str, Any],
        candidate_obj: dict[str, Any],
        actor: str,
        target_kind: str,
        target_id: str,
        assembly_mode: str,
        group_id: str,
        group: dict[str, Any],
        fields_to_store: dict[str, Any],
        content_sha: str,
        connector_system: str,
        source_version: str,
        data_origin: str,
        authority_status: str,
        observed_at: str,
        now: str,
        prev: dict[str, Any] | None,
        latest_official: dict[str, Any] | None,
        state_row: dict[str, Any] | None,
        extra_fields: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if prev is not None:
            self.conn.execute(
                "UPDATE object_field_contributions SET status = 'SUPERSEDED' WHERE contribution_id = ?",
                (prev["contribution_id"],),
            )
        self._insert_contribution(
            target_kind=target_kind,
            target_id=target_id,
            group_id=group_id,
            source_system=connector_system,
            connector_id=row["connector_id"],
            candidate_id=row["candidate_id"],
            dataset_id=row["dataset_id"],
            source_record_id=row["source_record_id"],
            source_version=source_version,
            data_origin=data_origin,
            authority_status=authority_status,
            origin_mode="INBOUND_CONTRIBUTION",
            fields=fields_to_store,
            content_sha256=content_sha,
            status="ACTIVE",
            observed_at=observed_at,
            recorded_at=now,
            recorded_by=actor,
        )
        active = self._active_contributions(target_kind, target_id)
        present_groups = [item["group_id"] for item in active]
        required_groups = self._required_groups(target_kind)
        missing_groups = [gid for gid in required_groups if gid not in present_groups]
        active_map = {item["group_id"]: item["contribution_id"] for item in active}
        if missing_groups:
            state_row_current = self._state_row(target_kind, target_id)
            last_promoted = (
                state_row_current.get("last_promoted_revision")
                if state_row_current and state_row_current.get("last_promoted_revision") is not None
                else (latest_official.get("revision") if latest_official else None)
            )
            self._upsert_state(
                target_kind=target_kind,
                target_id=target_id,
                assembly_mode=assembly_mode,
                status="INCOMPLETE",
                present_groups=present_groups,
                missing_required_groups=missing_groups,
                active_contributions=active_map,
                conflict_quarantine_id=None,
                conflict_reason=None,
                last_promoted_revision=last_promoted,
                provenance_sha256_value=None,
                actor=actor,
                updated_at=now,
            )
            self.conn.execute(
                "UPDATE integration_candidates SET status = 'STAGED_IN_ASSEMBLY' WHERE candidate_id = ?",
                (row["candidate_id"],),
            )
            write_audit_record(
                self.conn,
                tx_id=f"tx-assembly-{uuid.uuid4().hex[:16]}",
                action="STAGE_ASSEMBLY_CONTRIBUTION",
                actor=actor,
                target_kind=target_kind,
                target_id=target_id,
                target_revision=str(candidate_obj.get("revision") or "v1"),
                before_state={"status": row["status"]},
                after_state={
                    "groupId": group_id,
                    "sourceVersion": source_version,
                    "presentGroups": present_groups,
                    "missingRequiredGroups": missing_groups,
                },
                recorded_at=now,
            )
            return self._candidate_response(row["candidate_id"], "STAGED_INCOMPLETE")

        assembled = self._assemble_object(
            target_kind=target_kind,
            target_id=target_id,
            assembly_mode=assembly_mode,
            active=active,
            baseline=latest_official,
            actor=actor,
            now=now,
            extra_fields=extra_fields,
        )
        obj = assembled["object"]
        upsert_kwargs: dict[str, Any] = {
            "obj": obj,
            "actor": actor,
            "action": f"PROMOTE_ASSEMBLED_OBJECT:{target_kind}:{target_id}",
        }
        relation_registry = getattr(self.integration, "_relation_registry", None)
        site_config = getattr(self.integration, "_site_config", None)
        if target_kind == "WorkOrder" and obj.get("adoptedBopRouteRef") and relation_registry is not None:
            upsert_kwargs["canonical_edges"] = [
                {
                    "relationFamily": "WORK_ORDER_ADOPTS_BOP",
                    "source": {"kind": "WorkOrder", "id": target_id, "revision": obj["revision"]},
                    "target": obj["adoptedBopRouteRef"],
                }
            ]
            upsert_kwargs["relation_registry"] = relation_registry
            if site_config is not None:
                upsert_kwargs["site_config"] = site_config
        report = self.ledger.upsert_cdm_object_and_outbox(**upsert_kwargs)
        if not report.passed:
            raise _InnerReject(
                "E_PROMOTION_VALIDATION",
                "拼装对象写入统一账本被拒绝: " + "; ".join(issue.message for issue in report.issues[:3]),
                stage="ASSEMBLY_PROMOTION_VALIDATION",
                payload={"object": obj, "report": report.to_dict()},
            )
        computed_hashes = {
            key: str(value.get("inputsSha256") or "")
            for key, value in assembled["computedProvenance"].items()
        }
        prov_sha = canonical_sha256(
            {
                "assemblyMode": assembly_mode,
                "groupHashes": assembled["groupHashes"],
                "computedHashes": computed_hashes,
            }
        )
        self._write_provenance(
            target_kind=target_kind,
            target_id=target_id,
            revision=obj["revision"],
            assembly_mode=assembly_mode,
            field_provenance=assembled["fieldProvenance"],
            group_hashes=assembled["groupHashes"],
            computed_fields=assembled["computedFields"],
            computed_provenance=assembled["computedProvenance"],
            contribution_ids=[item["contribution_id"] for item in active],
            source_action="PROMOTE_ASSEMBLED_OBJECT",
            actor=actor,
            now=now,
        )
        present_all = list(dict.fromkeys([*present_groups, *assembled["controlledGroupIds"]]))
        self._upsert_state(
            target_kind=target_kind,
            target_id=target_id,
            assembly_mode=assembly_mode,
            status="PROMOTED",
            present_groups=present_all,
            missing_required_groups=[],
            active_contributions=active_map,
            conflict_quarantine_id=None,
            conflict_reason=None,
            last_promoted_revision=obj["revision"],
            provenance_sha256_value=prov_sha,
            actor=actor,
            updated_at=now,
        )
        self._promote_participating_candidates(
            active=active,
            actor=actor,
            now=now,
            revision=obj["revision"],
            current_candidate_id=row["candidate_id"],
        )
        write_audit_record(
            self.conn,
            tx_id=f"tx-assembly-{uuid.uuid4().hex[:16]}",
            action="PROMOTE_ASSEMBLED_OBJECT",
            actor=actor,
            target_kind=target_kind,
            target_id=target_id,
            target_revision=obj["revision"],
            before_state={"previousRevision": latest_official.get("revision") if latest_official else None},
            after_state={
                "revision": obj["revision"],
                "outcome": "PROMOTED",
                "groupHashes": assembled["groupHashes"],
                "computedFields": assembled["computedFields"],
                "provenanceSha256": prov_sha,
            },
            recorded_at=now,
        )
        result = self._candidate_response(
            row["candidate_id"],
            "PROMOTED",
            object_payload=obj,
        )
        result["assembly"] = self.public_assembly(target_kind, target_id)
        return result

    # ------------------------------------------------------------------
    # 对象合成
    # ------------------------------------------------------------------
    def _assemble_object(
        self,
        *,
        target_kind: str,
        target_id: str,
        assembly_mode: str,
        active: list[dict[str, Any]],
        baseline: dict[str, Any] | None,
        actor: str,
        now: str,
        extra_fields: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        assembly = self.assembly_config(target_kind)
        groups = self._groups(target_kind)
        computed_cfg = self.computed_config(target_kind)
        baseline_rev = str(baseline["revision"]) if baseline else None
        prev_prov_row = self._get_provenance_row(target_kind, target_id, baseline_rev) if baseline_rev else None
        prev_fp = _json_loads(prev_prov_row.get("field_provenance_json"), {}) if prev_prov_row else {}

        temporal_groups = {
            self._temporal_group_for_contribution(item, baseline) for item in active
        }
        if len(temporal_groups) > 1:
            raise _InnerReject(
                "E_PROMOTION_VALIDATION",
                f"参与拼装的片段 temporalGroup 不一致: {sorted(temporal_groups)}",
                stage="ASSEMBLY_PROMOTION_VALIDATION",
                payload={"temporalGroups": sorted(temporal_groups)},
            )
        temporal_group = next(iter(temporal_groups)) if temporal_groups else "historical_current_state"

        origins = {item["data_origin"] for item in active}
        if len(origins) > 1:
            raise _InnerReject(
                E_ASSEMBLY_ORIGIN_MIX_FORBIDDEN,
                f"参与拼装的片段来源不一致: {sorted(origins)}",
                stage="ASSEMBLY_ORIGIN_MIX",
                payload={"origins": sorted(origins)},
            )
        data_origin = next(iter(origins)) if origins else str((baseline or {}).get("dataOrigin") or "synthetic_demo")
        if data_origin != "production":
            authority_status = "candidate_not_approved"
        else:
            statuses = [str(item["authority_status"]) for item in active] or ["candidate_not_approved"]
            authority_status = min(statuses, key=lambda value: _AUTHORITY_RANK.get(value, -1))

        group_for_field = self._group_for_field(target_kind)
        controlled_group_ids = [
            gid for gid, group in groups.items() if group.get("writeMode") == "controlled_action_only"
        ]
        controlled_fields: list[str] = []
        for gid in controlled_group_ids:
            controlled_fields.extend(self._group_fields(groups[gid]))
        all_group_fields = self._all_group_fields(target_kind)
        computed_keys = set(computed_cfg.keys())
        reserved = set(_BASE_META_FIELDS) | all_group_fields | computed_keys

        obj: dict[str, Any] = {"kind": target_kind, "id": target_id}
        if baseline:
            for key, value in baseline.items():
                if key in reserved:
                    continue
                obj[key] = copy.deepcopy(value)
        if extra_fields:
            for key, value in extra_fields.items():
                if key not in reserved:
                    obj[key] = copy.deepcopy(value)

        field_provenance: dict[str, Any] = {}
        group_hashes: dict[str, str] = {}
        for item in active:
            fields = _json_loads(item["fields_json"], {}) or {}
            for key, value in fields.items():
                obj[key] = copy.deepcopy(value)
                field_provenance[key] = {
                    "groupId": item["group_id"],
                    "sourceSystem": item["source_system"],
                    "sourceRecordId": item["source_record_id"],
                    "sourceVersion": item["source_version"],
                    "contributionId": item["contribution_id"],
                    "originMode": item["origin_mode"],
                    "contentSha256": item["content_sha256"],
                    "observedAt": item["observed_at"],
                    "recordedAt": item["recorded_at"],
                }
            group_hashes[item["group_id"]] = item["content_sha256"]

        authority_cfg = (self.matrix.get("objectAuthorities") or {}).get(target_kind) or {}
        authoritative_system = authority_cfg.get("authoritativeSystem")
        auth_contrib = next((item for item in active if item["source_system"] == authoritative_system), None)
        if auth_contrib is None:
            auth_contrib = active[0]
        top_source_version = str(auth_contrib["source_version"])

        initial_defaults = assembly.get("initialControlledDefaults") or {}
        if baseline:
            for field_name in controlled_fields:
                if field_name == "receivedAt":
                    continue
                if field_name in baseline:
                    obj[field_name] = copy.deepcopy(baseline[field_name])
                    prior = prev_fp.get(field_name)
                    if isinstance(prior, dict):
                        field_provenance[field_name] = copy.deepcopy(prior)
                    else:
                        field_provenance[field_name] = {
                            "groupId": group_for_field.get(field_name),
                            "sourceSystem": str(baseline.get("sourceSystem") or "UNKNOWN"),
                            "sourceRecordId": baseline.get("sourceRecordId"),
                            "sourceVersion": str(baseline.get("sourceVersion") or baseline.get("externalVersion") or "0"),
                            "originMode": "EXISTING_OFFICIAL_BASELINE",
                            "observedAt": baseline.get("occurredAt"),
                            "recordedAt": now,
                        }
        for field_name, default_value in initial_defaults.items():
            if field_name not in obj:
                obj[field_name] = default_value
                field_provenance[field_name] = {
                    "groupId": group_for_field.get(field_name),
                    "sourceSystem": "CDM_UNS",
                    "sourceAction": "INITIAL_CONTROLLED_DEFAULT",
                    "originMode": "INITIAL_CONTROLLED_DEFAULT",
                    "actor": "CDM_UNS",
                    "recordedAt": now,
                }
        if baseline and baseline.get("receivedBy"):
            obj["receivedBy"] = copy.deepcopy(baseline["receivedBy"])
            obj["receivedAt"] = str(baseline.get("receivedAt") or now)
        else:
            obj["receivedAt"] = now
        for field_name in controlled_fields:
            if field_name in obj and field_name not in field_provenance:
                field_provenance[field_name] = {
                    "groupId": group_for_field.get(field_name),
                    "sourceSystem": "CDM_UNS",
                    "sourceAction": "ASSEMBLY_METADATA",
                    "originMode": "ASSEMBLY_METADATA",
                    "actor": actor,
                    "recordedAt": now,
                }
        for gid in controlled_group_ids:
            sub = {name: obj[name] for name in self._group_fields(groups[gid]) if name in obj}
            group_hashes[gid] = canonical_sha256(sub)
        for key in list(obj.keys()):
            if key in field_provenance or key in _BASE_META_FIELDS or key in computed_keys:
                continue
            field_provenance[key] = {
                "groupId": None,
                "sourceSystem": str((baseline or {}).get("sourceSystem") or "UNKNOWN"),
                "sourceRecordId": (baseline or {}).get("sourceRecordId"),
                "sourceVersion": str((baseline or {}).get("sourceVersion") or (baseline or {}).get("externalVersion") or "0"),
                "originMode": "EXISTING_OFFICIAL_BASELINE",
                "observedAt": (baseline or {}).get("occurredAt"),
                "recordedAt": now,
            }

        new_revision = "rev-001" if baseline is None else self.ledger._next_revision(str(baseline["revision"]))
        if baseline is not None and compare_revisions(new_revision, str(baseline["revision"])) <= 0:
            raise _InnerReject(
                "E_PROMOTION_VALIDATION",
                f"生成修订号 {new_revision} 未严格大于当前正式修订 {baseline['revision']}",
                stage="ASSEMBLY_PROMOTION_VALIDATION",
                payload={"candidateRevision": new_revision, "latestRevision": baseline["revision"]},
            )
        observed_values = [str(item["observed_at"]) for item in active if item.get("observed_at")]
        occurred_at = max(observed_values) if observed_values else str((baseline or {}).get("occurredAt") or now)
        configured_mapping = assembly.get("standardMapping")
        if configured_mapping is not None:
            if not isinstance(configured_mapping, dict):
                raise _InnerReject(
                    "E_CONFIG_INVALID",
                    f"{target_kind} 的 assembly.standardMapping 覆写配置必须为对象",
                    stage="ASSEMBLY_PROMOTION_VALIDATION",
                    payload={"targetKind": target_kind, "standardMapping": configured_mapping},
                )
            standard_mapping = copy.deepcopy(configured_mapping)
        else:
            standard_mapping = copy.deepcopy(_STANDARD_MAPPINGS.get(target_kind))
        if standard_mapping is None:
            raise _InnerReject(
                "E_CONFIG_INVALID",
                f"未配置 {target_kind} 多源合成 standardMapping 规范映射",
                stage="ASSEMBLY_PROMOTION_VALIDATION",
                payload={"targetKind": target_kind},
            )
        metadata_update: dict[str, Any] = {
            "revision": new_revision,
            "standardMapping": standard_mapping,
            "sourceSystem": "CDM_UNS",
            "sourceRecordId": f"assembly:{target_kind}:{target_id}:{new_revision}",
            "mappingRef": f"assembly:{self.matrix.get('matrixId') or 'authority-matrix'}:{target_kind}",
            "dataOrigin": data_origin,
            "authorityStatus": authority_status,
            "temporalGroup": temporal_group,
            "occurredAt": occurred_at,
            "receivedAt": obj.get("receivedAt") or now,
            "recordedAt": now,
        }
        if _object_schema_declares_field(target_kind, "sourceVersion"):
            metadata_update["sourceVersion"] = top_source_version
            obj.pop("externalVersion", None)
        else:
            metadata_update["externalVersion"] = top_source_version
            obj.pop("sourceVersion", None)
        obj.update(metadata_update)

        try:
            computed_fields, computed_provenance = evaluate_computed_fields(computed_cfg, obj)
        except ComputedEvalError as exc:
            raise _InnerReject(
                exc.code,
                str(exc),
                stage="ASSEMBLY_COMPUTED_EVAL",
                payload={"object": obj, "error": str(exc)},
            ) from exc
        for name, spec in computed_cfg.items():
            if spec.get("storageTarget") == "core_schema_field":
                obj[name] = computed_fields[name]
        obj["contentSha256"] = object_content_sha256(obj)

        report = ValidationReport()
        report.merge(validate_identity(obj, path="$.object"))
        report.merge(validate_governance(obj.get("dataOrigin"), obj.get("authorityStatus"), path="$.object"))
        object_schema_rel = f"objects/{target_kind}.schema.json"
        if object_schema_rel in self.schema_validator.schema_keys:
            report.merge(self.schema_validator.validate(object_schema_rel, obj, path_prefix="$.object"))
        else:
            for message in _anchor_validation_messages(target_kind, obj):
                report.add_error(
                    E_SCHEMA_VALIDATION_FAILED,
                    f"sc_cdm_core 锚点 Schema 校验失败: {message}",
                    path="$.object",
                    context={
                        "schemaSource": f"packages/sc_cdm_core/schemas/anchors/{target_kind}.schema.json",
                    },
                )
        if target_kind == "WorkOrder":
            business_report = validate_work_order_business_rules(obj, path="$.object")
        elif target_kind == "OperationDefinition":
            business_report = validate_operation_phases(obj, path="$.object")
        else:
            business_report = ValidationReport()
        business_report.merge(_validate_business_code_fields(target_kind, obj, path="$.object"))
        report.merge(business_report)
        if not report.passed:
            first_business = business_report.issues[0] if business_report.issues else None
            failure_code = first_business.code if first_business is not None else "E_PROMOTION_VALIDATION"
            failure_message = (
                "拼装对象业务校验失败: " + "; ".join(issue.message for issue in business_report.issues[:5])
                if first_business is not None
                else "拼装对象 Schema/治理校验失败: " + "; ".join(issue.message for issue in report.issues[:5])
            )
            raise _InnerReject(
                failure_code,
                failure_message,
                stage="ASSEMBLY_PROMOTION_VALIDATION",
                payload={"object": obj, "report": report.to_dict()},
            )

        return {
            "object": obj,
            "fieldProvenance": field_provenance,
            "groupHashes": group_hashes,
            "computedFields": computed_fields,
            "computedProvenance": computed_provenance,
            "contributionIds": [item["contribution_id"] for item in active],
            "controlledGroupIds": controlled_group_ids,
        }

    # ------------------------------------------------------------------
    # 受控动作同步（AdoptWorkOrder 等）
    # ------------------------------------------------------------------
    def sync_after_controlled_action(
        self,
        previous_obj: dict[str, Any],
        next_obj: dict[str, Any],
        *,
        action: str,
        action_id: str | None,
        actor: str,
        source_version: str | None,
        now: str,
    ) -> None:
        target_kind = str(next_obj.get("kind") or "")
        target_id = str(next_obj.get("id") or "")
        revision = str(next_obj.get("revision") or "")
        state_row = self._state_row(target_kind, target_id)
        if state_row is None or not revision:
            return
        assembly_mode = str(state_row.get("assembly_mode") or "multi_source_disjoint")
        previous_revision = str(previous_obj.get("revision") or "")
        prev_prov_row = self._get_provenance_row(target_kind, target_id, previous_revision) if previous_revision else None
        if prev_prov_row:
            field_provenance = _json_loads(prev_prov_row.get("field_provenance_json"), {}) or {}
            group_hashes = _json_loads(prev_prov_row.get("group_hashes_json"), {}) or {}
            computed_fields = _json_loads(prev_prov_row.get("computed_fields_json"), {}) or {}
            computed_provenance = _json_loads(prev_prov_row.get("computed_provenance_json"), {}) or {}
            contribution_ids = _json_loads(prev_prov_row.get("contribution_ids_json"), []) or []
        else:
            field_provenance, group_hashes, computed_fields, computed_provenance, contribution_ids = {}, {}, {}, {}, []

        groups = self._groups(target_kind)
        controlled_groups = [
            (gid, grp) for gid, grp in groups.items() if grp.get("writeMode") == "controlled_action_only"
        ]
        changed_fields: set[str] = set()
        action_version = str(source_version or next_obj.get("sourceVersion") or "1")
        field_sources = ((self.matrix.get("objectAuthorities") or {}).get(target_kind) or {}).get("fieldSources") or {}
        for gid, group in controlled_groups:
            for field_name in self._group_fields(group):
                if field_name in next_obj and next_obj.get(field_name) != previous_obj.get(field_name):
                    changed_fields.add(field_name)
                if field_name in next_obj:
                    source_system = (
                        field_sources.get(field_name, {}).get("system")
                        if isinstance(field_sources.get(field_name), dict)
                        else None
                    ) or "MES"
                    field_provenance[field_name] = {
                        "groupId": gid,
                        "sourceSystem": source_system,
                        "sourceSystemAction": "MES" if action == "AdoptWorkOrder" else source_system,
                        "sourceAction": action,
                        "actionId": action_id,
                        "actor": actor,
                        "sourceVersion": action_version,
                        "originMode": "CONTROLLED_ACTION",
                        "recordedAt": now,
                    }
            sub = {name: next_obj[name] for name in self._group_fields(group) if name in next_obj}
            new_hash = canonical_sha256(sub)
            for name in sub:
                if field_provenance.get(name, {}).get("groupId") == gid:
                    field_provenance[name]["groupHash"] = new_hash
            group_hashes[gid] = new_hash

        computed_cfg = self.computed_config(target_kind)
        needs_recompute = False
        if computed_cfg and changed_fields:
            if any(inp in changed_fields for spec in computed_cfg.values() for inp in (spec.get("inputs") or [])):
                needs_recompute = True
        if needs_recompute:
            try:
                computed_fields, computed_provenance = evaluate_computed_fields(computed_cfg, next_obj)
            except ComputedEvalError:
                pass

        prov_sha = provenance_sha256(assembly_mode, group_hashes, computed_provenance)
        self._write_provenance(
            target_kind=target_kind,
            target_id=target_id,
            revision=revision,
            assembly_mode=assembly_mode,
            field_provenance=field_provenance,
            group_hashes=group_hashes,
            computed_fields=computed_fields,
            computed_provenance=computed_provenance,
            contribution_ids=contribution_ids,
            source_action=action,
            actor=actor,
            now=now,
        )
        present_groups = _json_loads(state_row.get("present_groups_json"), []) or []
        missing_groups = _json_loads(state_row.get("missing_required_groups_json"), []) or []
        active_contributions = _json_loads(state_row.get("active_contributions_json"), {}) or {}
        status_after = state_row["status"]
        last_promoted = revision if status_after == "PROMOTED" else state_row.get("last_promoted_revision")
        self._upsert_state(
            target_kind=target_kind,
            target_id=target_id,
            assembly_mode=assembly_mode,
            status=status_after,
            present_groups=present_groups,
            missing_required_groups=missing_groups,
            active_contributions=active_contributions,
            conflict_quarantine_id=state_row.get("conflict_quarantine_id"),
            conflict_reason=state_row.get("conflict_reason"),
            last_promoted_revision=last_promoted,
            provenance_sha256_value=prov_sha,
            actor=actor,
            updated_at=now,
        )

    # ------------------------------------------------------------------
    # 人工冲突仲裁（ResolveAssemblyConflict）
    # ------------------------------------------------------------------
    def _insert_baseline_placeholders(
        self,
        *,
        target_kind: str,
        target_id: str,
        required_groups: list[str],
        groups: dict[str, Any],
        baseline: dict[str, Any],
        active_group_ids: set[str],
        actor: str,
        now: str,
    ) -> None:
        for gid in required_groups:
            if gid in active_group_ids:
                continue
            group = groups[gid]
            fields = {name: copy.deepcopy(baseline[name]) for name in self._group_fields(group) if name in baseline}
            if any(not _present(baseline.get(name)) for name in (group.get("requiredFields") or [])):
                continue
            self._insert_contribution(
                target_kind=target_kind,
                target_id=target_id,
                group_id=gid,
                source_system=str(baseline.get("sourceSystem") or "UNKNOWN"),
                connector_id=None,
                candidate_id=None,
                dataset_id=None,
                source_record_id=str(baseline.get("sourceRecordId") or target_id),
                source_version=str(baseline.get("sourceVersion") or baseline.get("externalVersion") or "0"),
                data_origin=str(baseline.get("dataOrigin") or "synthetic_demo"),
                authority_status=str(baseline.get("authorityStatus") or "candidate_not_approved"),
                origin_mode="EXISTING_OFFICIAL_BASELINE",
                fields=fields,
                content_sha256=canonical_sha256(fields),
                status="ACTIVE",
                observed_at=str(baseline.get("occurredAt") or now),
                recorded_at=now,
                recorded_by=actor,
            )

    def _baseline_provenance_payload(
        self,
        *,
        target_kind: str,
        target_id: str,
        baseline: dict[str, Any],
        active: list[dict[str, Any]],
        actor: str,
        now: str,
    ) -> tuple[str, dict[str, Any], dict[str, str], dict[str, Any], dict[str, Any]]:
        groups = self._groups(target_kind)
        controlled_map = self._group_for_field(target_kind)
        group_hashes = {item["group_id"]: item["content_sha256"] for item in active}
        for gid, group in groups.items():
            if group.get("writeMode") != "controlled_action_only":
                continue
            sub = {name: baseline[name] for name in self._group_fields(group) if name in baseline}
            group_hashes[gid] = canonical_sha256(sub)
        field_provenance: dict[str, Any] = {}
        for item in active:
            fields = _json_loads(item["fields_json"], {}) or {}
            for field_name in fields:
                field_provenance[field_name] = {
                    "groupId": item["group_id"],
                    "sourceSystem": item["source_system"],
                    "sourceRecordId": item["source_record_id"],
                    "sourceVersion": item["source_version"],
                    "contributionId": item["contribution_id"],
                    "originMode": item["origin_mode"],
                    "contentSha256": item["content_sha256"],
                    "observedAt": item["observed_at"],
                    "recordedAt": item["recorded_at"],
                }
        for field_name in baseline:
            if field_name in _BASE_META_FIELDS or field_name in field_provenance:
                continue
            field_provenance[field_name] = {
                "groupId": controlled_map.get(field_name),
                "sourceSystem": str(baseline.get("sourceSystem") or "UNKNOWN"),
                "sourceRecordId": baseline.get("sourceRecordId"),
                "sourceVersion": str(baseline.get("sourceVersion") or baseline.get("externalVersion") or "0"),
                "originMode": "EXISTING_OFFICIAL_BASELINE",
                "observedAt": baseline.get("occurredAt"),
                "recordedAt": now,
            }
        computed_cfg = self.computed_config(target_kind)
        try:
            computed_fields, computed_prov = evaluate_computed_fields(computed_cfg, baseline)
        except ComputedEvalError:
            computed_fields, computed_prov = {}, {}
        prov_sha = provenance_sha256("multi_source_disjoint", group_hashes, computed_prov)
        return prov_sha, field_provenance, group_hashes, computed_fields, computed_prov

    def resolve_conflict(
        self,
        target_kind: str,
        target_id: str,
        *,
        decision: str,
        contribution_id: str | None = None,
        reason: str = "",
        actor: str,
    ) -> dict[str, Any]:
        state_row = self._state_row(target_kind, target_id)
        if state_row is None:
            raise AssemblyPromoteError(
                E_ASSEMBLY_CONFLICT_UNRESOLVED,
                f"对象 {target_kind}:{target_id} 不存在拼装状态",
                stage="ASSEMBLY_RESOLVE_CONFLICT",
            )
        if decision not in ("KEEP_CURRENT_ACTIVE", "ACCEPT_INCOMING_AS_NEXT_REVISION"):
            raise ValueError(f"未知冲突裁决动作: {decision}")
        if decision == "ACCEPT_INCOMING_AS_NEXT_REVISION" and not str(reason or "").strip():
            raise ValueError("ACCEPT_INCOMING_AS_NEXT_REVISION 必须提供非空 reason")
        if state_row["status"] != "CONFLICTED":
            raise AssemblyPromoteError(
                E_ASSEMBLY_CONFLICT_UNRESOLVED,
                f"对象 {target_kind}:{target_id} 当前状态 {state_row['status']} 无待裁决冲突",
                assembly=self.public_assembly(target_kind, target_id),
                stage="ASSEMBLY_RESOLVE_CONFLICT",
            )

        quarantine_id = state_row.get("conflict_quarantine_id")
        quarantine_row = (
            self.conn.execute("SELECT * FROM integration_quarantine WHERE quarantine_id = ?", (quarantine_id,)).fetchone()
            if quarantine_id
            else None
        )
        payload = _json_loads(quarantine_row["payload_json"], {}) if quarantine_row else {}
        conflict_cid = contribution_id or payload.get("conflictContributionId") or payload.get("contributionId")
        conflict_row = None
        if conflict_cid:
            row = self.conn.execute(
                "SELECT * FROM object_field_contributions WHERE contribution_id = ? AND target_kind = ? AND target_id = ?",
                (conflict_cid, target_kind, target_id),
            ).fetchone()
            if row is not None:
                conflict_row = dict(row)
        if conflict_row is None:
            row = self.conn.execute(
                "SELECT * FROM object_field_contributions WHERE target_kind = ? AND target_id = ? AND status = 'CONFLICTED' "
                "ORDER BY recorded_at DESC, rowid DESC LIMIT 1",
                (target_kind, target_id),
            ).fetchone()
            conflict_row = dict(row) if row else None
        if conflict_row is None or conflict_row["status"] != "CONFLICTED":
            raise AssemblyPromoteError(
                E_ASSEMBLY_CONFLICT_UNRESOLVED,
                "未找到处于 CONFLICTED 状态的冲突片段，无法裁决",
                assembly=self.public_assembly(target_kind, target_id),
                stage="ASSEMBLY_RESOLVE_CONFLICT",
            )
        conflict_reason = str(state_row.get("conflict_reason") or "")
        if decision == "ACCEPT_INCOMING_AS_NEXT_REVISION" and conflict_reason == E_ASSEMBLY_ORIGIN_MIX_FORBIDDEN:
            raise AssemblyPromoteError(
                E_ASSEMBLY_ORIGIN_MIX_FORBIDDEN,
                "来源混拼（生产数据和仿真/演示数据）属于不可强接红线，禁止 ACCEPT_INCOMING_AS_NEXT_REVISION",
                assembly=self.public_assembly(target_kind, target_id),
                stage="ASSEMBLY_RESOLVE_CONFLICT",
            )

        now = utc_now()
        groups = self._groups(target_kind)
        required_groups = self._required_groups(target_kind)
        candidate_id = conflict_row.get("candidate_id")
        candidate_row = None
        if candidate_id:
            crow = self.conn.execute(
                "SELECT * FROM integration_candidates WHERE candidate_id = ?", (candidate_id,)
            ).fetchone()
            candidate_row = dict(crow) if crow else None

        if quarantine_row is not None:
            self.conn.execute(
                "UPDATE integration_quarantine SET status = 'RESOLVED', resolved_at = ?, resolved_by = ?, resolution_note = ? "
                "WHERE quarantine_id = ?",
                (now, actor, f"{decision}: {reason}".strip(), quarantine_id),
            )

        if decision == "KEEP_CURRENT_ACTIVE":
            self.conn.execute(
                "UPDATE object_field_contributions SET status = 'REJECTED' WHERE contribution_id = ?",
                (conflict_row["contribution_id"],),
            )
            if candidate_row is not None:
                self.conn.execute(
                    "UPDATE integration_candidates SET status = 'REJECTED' WHERE candidate_id = ?",
                    (candidate_row["candidate_id"],),
                )
            baseline = self._current_official(target_kind, target_id)
            last_promoted = state_row.get("last_promoted_revision") or (baseline.get("revision") if baseline else None)
            active = self._active_contributions(target_kind, target_id)
            present_groups = [item["group_id"] for item in active]
            missing_groups = [gid for gid in required_groups if gid not in present_groups]
            if baseline is not None and last_promoted == baseline.get("revision") and missing_groups:
                baseline_complete = True
                for gid in missing_groups:
                    grp = groups[gid]
                    if any(not _present(baseline.get(name)) for name in (grp.get("requiredFields") or [])):
                        baseline_complete = False
                        break
                if baseline_complete:
                    self._insert_baseline_placeholders(
                        target_kind=target_kind,
                        target_id=target_id,
                        required_groups=required_groups,
                        groups=groups,
                        baseline=baseline,
                        active_group_ids=set(present_groups),
                        actor=actor,
                        now=now,
                    )
                    active = self._active_contributions(target_kind, target_id)
                    present_groups = [item["group_id"] for item in active]
                    missing_groups = [gid for gid in required_groups if gid not in present_groups]
            if active and not missing_groups:
                if not conflict_reason or conflict_reason == E_ASSEMBLY_BASELINE_CONFLICT or not self._get_provenance_row(
                    target_kind, target_id, str(last_promoted or baseline.get("revision") if baseline else "rev-001")
                ):
                    if baseline is not None:
                        prov_sha, field_prov, group_hashes, computed_fields, computed_prov = self._baseline_provenance_payload(
                            target_kind=target_kind,
                            target_id=target_id,
                            baseline=baseline,
                            active=active,
                            actor=actor,
                            now=now,
                        )
                        self._write_provenance(
                            target_kind=target_kind,
                            target_id=target_id,
                            revision=str(baseline["revision"]),
                            assembly_mode=str(state_row["assembly_mode"]),
                            field_provenance=field_prov,
                            group_hashes=group_hashes,
                            computed_fields=computed_fields,
                            computed_provenance=computed_prov,
                            contribution_ids=[item["contribution_id"] for item in active],
                            source_action="KEEP_CURRENT_ACTIVE",
                            actor=actor,
                            now=now,
                        )
                    else:
                        prov_sha = state_row.get("provenance_sha256")
                else:
                    prov_sha = state_row.get("provenance_sha256")
                self._upsert_state(
                    target_kind=target_kind,
                    target_id=target_id,
                    assembly_mode=str(state_row["assembly_mode"]),
                    status="PROMOTED",
                    present_groups=present_groups,
                    missing_required_groups=[],
                    active_contributions={item["group_id"]: item["contribution_id"] for item in active},
                    conflict_quarantine_id=None,
                    conflict_reason=None,
                    last_promoted_revision=last_promoted,
                    provenance_sha256_value=prov_sha,
                    actor=actor,
                    updated_at=now,
                )
            else:
                self._upsert_state(
                    target_kind=target_kind,
                    target_id=target_id,
                    assembly_mode=str(state_row["assembly_mode"]),
                    status="INCOMPLETE",
                    present_groups=present_groups,
                    missing_required_groups=missing_groups,
                    active_contributions={item["group_id"]: item["contribution_id"] for item in active},
                    conflict_quarantine_id=None,
                    conflict_reason=None,
                    last_promoted_revision=last_promoted,
                    provenance_sha256_value=None,
                    actor=actor,
                    updated_at=now,
                )
            write_audit_record(
                self.conn,
                tx_id=f"tx-assembly-{uuid.uuid4().hex[:16]}",
                action="RESOLVE_ASSEMBLY_CONFLICT",
                actor=actor,
                target_kind=target_kind,
                target_id=target_id,
                target_revision=str(last_promoted or "unpublished"),
                before_state={"status": "CONFLICTED", "conflictQuarantineId": quarantine_id},
                after_state={"decision": decision, "reason": reason, "candidateId": candidate_id},
                recorded_at=now,
            )
            return {
                "passed": True,
                "outcome": "KEEP_CURRENT_ACTIVE",
                "assembly": self.public_assembly(target_kind, target_id),
                "candidate": self.integration.get_candidate(candidate_id) if candidate_id else None,
            }

        # ACCEPT_INCOMING_AS_NEXT_REVISION
        baseline = self._current_official(target_kind, target_id)
        conflict_group = conflict_row["group_id"]
        self.conn.execute(
            "UPDATE object_field_contributions SET status = 'SUPERSEDED' "
            "WHERE target_kind = ? AND target_id = ? AND group_id = ? AND status = 'ACTIVE' AND contribution_id <> ?",
            (target_kind, target_id, conflict_group, conflict_row["contribution_id"]),
        )
        self.conn.execute(
            "UPDATE object_field_contributions SET status = 'ACTIVE' WHERE contribution_id = ?",
            (conflict_row["contribution_id"],),
        )
        active = self._active_contributions(target_kind, target_id)
        present_groups = {item["group_id"] for item in active}
        missing_groups = [gid for gid in required_groups if gid not in present_groups]
        if baseline is not None and missing_groups:
            baseline_fill = []
            for gid in missing_groups:
                grp = groups[gid]
                if all(_present(baseline.get(name)) for name in (grp.get("requiredFields") or [])):
                    baseline_fill.append(gid)
            if len(baseline_fill) == len(missing_groups):
                self._insert_baseline_placeholders(
                    target_kind=target_kind,
                    target_id=target_id,
                    required_groups=required_groups,
                    groups=groups,
                    baseline=baseline,
                    active_group_ids=present_groups,
                    actor=actor,
                    now=now,
                )
                active = self._active_contributions(target_kind, target_id)
                present_groups = {item["group_id"] for item in active}
                missing_groups = [gid for gid in required_groups if gid not in present_groups]

        if missing_groups:
            last_promoted = state_row.get("last_promoted_revision") or (baseline.get("revision") if baseline else None)
            self._upsert_state(
                target_kind=target_kind,
                target_id=target_id,
                assembly_mode=str(state_row["assembly_mode"]),
                status="INCOMPLETE",
                present_groups=[item["group_id"] for item in active],
                missing_required_groups=missing_groups,
                active_contributions={item["group_id"]: item["contribution_id"] for item in active},
                conflict_quarantine_id=None,
                conflict_reason=None,
                last_promoted_revision=last_promoted,
                provenance_sha256_value=None,
                actor=actor,
                updated_at=now,
            )
            if candidate_id:
                self.conn.execute(
                    "UPDATE integration_candidates SET status = 'STAGED_IN_ASSEMBLY' WHERE candidate_id = ?",
                    (candidate_id,),
                )
            write_audit_record(
                self.conn,
                tx_id=f"tx-assembly-{uuid.uuid4().hex[:16]}",
                action="RESOLVE_ASSEMBLY_CONFLICT",
                actor=actor,
                target_kind=target_kind,
                target_id=target_id,
                target_revision=str(last_promoted or "unpublished"),
                before_state={"status": "CONFLICTED", "conflictQuarantineId": quarantine_id},
                after_state={"decision": decision, "reason": reason, "missingGroups": missing_groups},
                recorded_at=now,
            )
            return {
                "passed": True,
                "outcome": "ACCEPT_INCOMING_AS_NEXT_REVISION",
                "assembly": self.public_assembly(target_kind, target_id),
                "candidate": self.integration.get_candidate(candidate_id) if candidate_id else None,
            }

        try:
            assembled = self._assemble_object(
                target_kind=target_kind,
                target_id=target_id,
                assembly_mode=str(state_row["assembly_mode"]),
                active=active,
                baseline=baseline,
                actor=actor,
                now=now,
            )
        except _InnerReject as exc:
            raise AssemblyPromoteError(
                exc.code,
                exc.message,
                assembly=self.public_assembly(target_kind, target_id),
                stage=exc.stage,
            ) from exc
        obj = assembled["object"]
        upsert_kwargs: dict[str, Any] = {
            "obj": obj,
            "actor": actor,
            "action": f"RESOLVE_ASSEMBLY_CONFLICT:{target_kind}:{target_id}",
        }
        relation_registry = getattr(self.integration, "_relation_registry", None)
        site_config = getattr(self.integration, "_site_config", None)
        if target_kind == "WorkOrder" and obj.get("adoptedBopRouteRef") and relation_registry is not None:
            upsert_kwargs["canonical_edges"] = [
                {
                    "relationFamily": "WORK_ORDER_ADOPTS_BOP",
                    "source": {"kind": "WorkOrder", "id": target_id, "revision": obj["revision"]},
                    "target": obj["adoptedBopRouteRef"],
                }
            ]
            upsert_kwargs["relation_registry"] = relation_registry
            if site_config is not None:
                upsert_kwargs["site_config"] = site_config
        report = self.ledger.upsert_cdm_object_and_outbox(**upsert_kwargs)
        if not report.passed:
            raise AssemblyPromoteError(
                "E_PROMOTION_VALIDATION",
                "冲突裁决生成的新修订被账本拒绝: " + "; ".join(issue.message for issue in report.issues[:3]),
                assembly=self.public_assembly(target_kind, target_id),
                stage="ASSEMBLY_RESOLVE_CONFLICT",
            )
        computed_hashes = {k: str(v.get("inputsSha256") or "") for k, v in assembled["computedProvenance"].items()}
        prov_sha = canonical_sha256(
            {
                "assemblyMode": str(state_row["assembly_mode"]),
                "groupHashes": assembled["groupHashes"],
                "computedHashes": computed_hashes,
            }
        )
        self._write_provenance(
            target_kind=target_kind,
            target_id=target_id,
            revision=obj["revision"],
            assembly_mode=str(state_row["assembly_mode"]),
            field_provenance=assembled["fieldProvenance"],
            group_hashes=assembled["groupHashes"],
            computed_fields=assembled["computedFields"],
            computed_provenance=assembled["computedProvenance"],
            contribution_ids=[item["contribution_id"] for item in active],
            source_action="RESOLVE_ASSEMBLY_CONFLICT",
            actor=actor,
            now=now,
        )
        present_all = list(dict.fromkeys([*[item["group_id"] for item in active], *assembled["controlledGroupIds"]]))
        self._upsert_state(
            target_kind=target_kind,
            target_id=target_id,
            assembly_mode=str(state_row["assembly_mode"]),
            status="PROMOTED",
            present_groups=present_all,
            missing_required_groups=[],
            active_contributions={item["group_id"]: item["contribution_id"] for item in active},
            conflict_quarantine_id=None,
            conflict_reason=None,
            last_promoted_revision=obj["revision"],
            provenance_sha256_value=prov_sha,
            actor=actor,
            updated_at=now,
        )
        self._promote_participating_candidates(
            active=active,
            actor=actor,
            now=now,
            revision=obj["revision"],
            current_candidate_id=candidate_id,
        )
        write_audit_record(
            self.conn,
            tx_id=f"tx-assembly-{uuid.uuid4().hex[:16]}",
            action="RESOLVE_ASSEMBLY_CONFLICT",
            actor=actor,
            target_kind=target_kind,
            target_id=target_id,
            target_revision=obj["revision"],
            before_state={"status": "CONFLICTED", "conflictQuarantineId": quarantine_id},
            after_state={"decision": decision, "reason": reason, "revision": obj["revision"]},
            recorded_at=now,
        )
        return {
            "passed": True,
            "outcome": "ACCEPT_INCOMING_AS_NEXT_REVISION",
            "revision": obj["revision"],
            "object": obj,
            "assembly": self.public_assembly(target_kind, target_id),
            "candidate": self.integration.get_candidate(candidate_id) if candidate_id else None,
        }