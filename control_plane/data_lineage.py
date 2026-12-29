"""BL-001 数据归属与通道流向图（VSM 4.0 泳道矩阵）只读自动投影模块。

严格约束：
- 仅从权威归属矩阵、连接器注册表、多源拼装运行态、隔离队列与只读模型目录自动投影；
- 不打开数据库写事务，不写审计链，不修改内存状态；
- 前台默认文案全部采用中文业务语言，英文技术标识收入技术元数据字段供工程视角使用。
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from control_plane import governance_catalog as gov_cat

SCHEMA_VERSION = "cdm-uns-data-lineage-matrix/v1"

SYSTEM_DISPLAY_ZH: dict[str, str] = {
    "ERP": "企业资源计划",
    "PLM": "产品生命周期管理",
    "MES": "制造执行系统",
    "QMS": "质量管理系统",
    "WMS": "仓储管理系统",
    "CDM_UNS": "统一数据底座",
    "MANUAL_FALLBACK": "手工 / 表格兜底",
}

CHANNEL_BY_CONNECTOR_TYPE: dict[str, tuple[str, str]] = {
    "rest": ("api_sync", "接口同步"),
    "rest+mqtt": ("api_and_stream", "接口与消息流"),
    "mqtt": ("message_stream", "实时消息流"),
    "sql_readonly": ("readonly_view", "只读视图"),
    "internal": ("internal_compute", "平台内部受控计算"),
    "manual_excel": ("manual_excel", "人工表格导入"),
}

ORIGIN_LABEL_ZH: dict[str, str] = {
    "production": "生产数据",
    "simulation": "仿真数据",
    "synthetic_demo": "演示数据",
    "mixed": "存在混源",
}

WRITE_MODE_LABEL_ZH: dict[str, str] = {
    "inbound_contribution": "上游权威写入",
    "controlled_action_only": "现场受控动作更新",
    "computed_readonly": "系统自动计算（只读）",
    "inbound_readonly": "上游同步只读",
    "bidirectional_controlled": "双向受控协同",
    "manual_fallback": "人工表格兜底",
}

STATUS_LABEL_ZH: dict[str, str] = {
    "conflict": "冲突待裁决",
    "missing_authority": "缺少权威源",
    "manual_fallback": "手工兜底",
    "pending": "待拼齐",
    "active": "正常生效",
}

CONSUMER_LANES_SPEC: list[dict[str, Any]] = [
    {
        "laneId": "workbench",
        "displayNameZh": "试点防错工作台",
        "descriptionZh": "工单接单、锁定公差校验、异常建单与质量门签核",
        "technicalEndpoint": "/api/v1/workbench/*",
        "consumedKinds": {
            "WorkOrder",
            "ProductSN",
            "OperationExecution",
            "MaterialLot",
            "InspectionRecord",
            "QualityGateRelease",
            "Nonconformance",
            "ProcessParameterRecord",
            "BOPRoute",
            "OperationDefinition",
        },
    },
    {
        "laneId": "quality_package",
        "displayNameZh": "单件质量包与履历",
        "descriptionZh": "按单件序列号汇总冻结标准、实测记录、异常闭环与放行链条",
        "technicalEndpoint": "/api/v1/traceability/products/* & /api/v1/workbench/quality-package/*",
        "consumedKinds": {
            "WorkOrder",
            "ProductSN",
            "OperationExecution",
            "MaterialLot",
            "InspectionRecord",
            "QualityGateRelease",
            "Nonconformance",
            "ProcessParameterRecord",
            "BOPRoute",
            "OperationDefinition",
        },
    },
    {
        "laneId": "lot_impact",
        "displayNameZh": "物料批次影响分析",
        "descriptionZh": "按问题物料批次反查受影响单件、在制工单与放行状态",
        "technicalEndpoint": "/api/v1/lot-impact/*",
        "consumedKinds": {
            "MaterialLot",
            "ProductSN",
            "WorkOrder",
            "QualityGateRelease",
            "Nonconformance",
        },
    },
    {
        "laneId": "anchor_bundle",
        "displayNameZh": "跨应用主锚点导出",
        "descriptionZh": "向价值流、布局与仿真等专业工具提供只读冻结主档快照",
        "technicalEndpoint": "/api/v1/anchor-bundle",
        "consumedKinds": {
            "WorkOrder",
            "BOPRoute",
            "OperationDefinition",
            "MaterialLot",
        },
    },
    {
        "laneId": "fdl_calibration",
        "displayNameZh": "反馈档案与实绩校准",
        "descriptionZh": "汇总节拍、换型与良率实绩供仿真校准与只增不改复盘",
        "technicalEndpoint": "/api/v1/fdl/calibration & /api/v1/fdl/records",
        "consumedKinds": {
            "OperationExecution",
            "OperationDefinition",
            "ProcessParameterRecord",
            "InspectionRecord",
            "Nonconformance",
            "QualityGateRelease",
        },
    },
]

_STATUS_PRIORITY = {
    "conflict": 5,
    "missing_authority": 4,
    "manual_fallback": 3,
    "pending": 2,
    "active": 1,
}

_FIELD_EXTRA_ZH: dict[str, str] = {
    "assignedRoleId": "指派工位角色",
    "adoptedOperationRef": "采用标准工序",
    "adoptedProcessStandards": "采用工艺标准清单",
    "receivedBy": "接收责任人",
    "toleranceSpecCount": "冻结公差规则数",
    "governedPointIds": "受控防错测点清单",
    "frozenToleranceSha256": "冻结公差内容指纹",
    "lifecycleState": "单件生命周期状态",
    "workPoints": "作业工步清单",
    "requiredRoleId": "要求工位角色",
    "decision": "质量放行结论",
    "evidenceRefs": "放行证据清单",
}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _field_label_zh(field_name: str) -> str:
    if field_name in _FIELD_EXTRA_ZH:
        return _FIELD_EXTRA_ZH[field_name]
    meta = gov_cat.FIELD_ZH_DOCS.get(field_name)
    if meta:
        return meta[0]
    return "业务字段"


def _field_desc_zh(field_name: str) -> str:
    meta = gov_cat.FIELD_ZH_DOCS.get(field_name)
    if meta:
        return meta[1]
    return "由规范对象模板受控维护的业务栏目"


def _system_label_zh(system_code: str, systems_cfg: dict[str, Any]) -> str:
    if system_code in SYSTEM_DISPLAY_ZH:
        return SYSTEM_DISPLAY_ZH[system_code]
    info = systems_cfg.get(system_code) or {}
    return str(info.get("displayName") or system_code or "待确认来源系统")


def _resolve_channel(system_code: str, systems_cfg: dict[str, Any], connectors_by_system: dict[str, list[dict[str, Any]]]) -> tuple[str, str]:
    if system_code == "MANUAL_FALLBACK":
        return CHANNEL_BY_CONNECTOR_TYPE["manual_excel"]
    sys_conns = connectors_by_system.get(system_code) or []
    conn_types = {str(c.get("connectorType") or "").lower() for c in sys_conns}
    if any("sql" in ct for ct in conn_types):
        return CHANNEL_BY_CONNECTOR_TYPE["sql_readonly"]
    if any("excel" in ct or "csv" in ct for ct in conn_types):
        return CHANNEL_BY_CONNECTOR_TYPE["manual_excel"]
    info = systems_cfg.get(system_code) or {}
    declared = str(info.get("connectorType") or "").lower()
    if declared in CHANNEL_BY_CONNECTOR_TYPE:
        return CHANNEL_BY_CONNECTOR_TYPE[declared]
    if "mqtt" in declared:
        return CHANNEL_BY_CONNECTOR_TYPE["message_stream"]
    return CHANNEL_BY_CONNECTOR_TYPE["api_sync"]


def _resolve_origin_for_system(
    system_code: str,
    connectors_by_system: dict[str, list[dict[str, Any]]],
    default_origin: str,
) -> tuple[str, str]:
    if system_code == "MANUAL_FALLBACK":
        return default_origin, ORIGIN_LABEL_ZH.get(default_origin, "演示数据")
    origins = {
        str(c.get("enforcedDataOrigin"))
        for c in (connectors_by_system.get(system_code) or [])
        if c.get("enforcedDataOrigin")
    }
    if not origins:
        return default_origin, ORIGIN_LABEL_ZH.get(default_origin, "演示数据")
    if len(origins) == 1:
        code = next(iter(origins))
        return code, ORIGIN_LABEL_ZH.get(code, "来源待确认")
    return "mixed", ORIGIN_LABEL_ZH["mixed"]


def _build_alert_guide(status: str, *, object_name_zh: str, group_name_zh: str, owner_name_zh: str, conflict_count: int, quarantine_count: int) -> dict[str, str] | None:
    if status == "conflict":
        return {
            "triggerWhenZh": (
                f"「{object_name_zh}」的「{group_name_zh}」收到与当前生效版本不一致的数据，"
                f"或来自「{owner_name_zh}」的记录被隔离（冲突 {conflict_count} 条，隔离 {quarantine_count} 条）。"
            ),
            "systemActionZh": "系统自动冻结本次冲突片段并放入隔离区，保留当前已生效版本，不自动覆盖正式台账。",
            "siteHandlingZh": "治理审批人前往「标准与门禁治理 → 专业系统接入」查看冲突前后差异并选择保留现版或确认升版。",
        }
    if status == "missing_authority":
        return {
            "triggerWhenZh": f"「{object_name_zh}」的「{group_name_zh}」尚未登记权威来源系统。",
            "systemActionZh": "系统将此字段组标为缺少权威源预警，禁止在无授权来源的情况下静默写入。",
            "siteHandlingZh": "数据负责人补齐权威归属登记并完成变更审批后，该预警会自动解除。",
        }
    if status == "manual_fallback":
        return {
            "triggerWhenZh": f"「{object_name_zh}」的「{group_name_zh}」当前依赖手工表格兜底导入。",
            "systemActionZh": "系统仍执行模板字段校验与留痕，但在流向图中标出人工环节提醒。",
            "siteHandlingZh": "后续对接正式业务系统后，在专业系统接入中切换为自动接口或只读视图采集。",
        }
    return None


def _ordered_object_kinds(object_authorities: dict[str, Any]) -> list[str]:
    preferred = [
        "WorkOrder",
        "ProductSN",
        "OperationExecution",
        "MaterialLot",
        "InspectionRecord",
        "QualityGateRelease",
        "Nonconformance",
        "ProcessParameterRecord",
        "BOPRoute",
        "OperationDefinition",
    ]
    ordered = [k for k in preferred if k in object_authorities]
    for k in sorted(object_authorities):
        if k not in ordered:
            ordered.append(k)
    return ordered


def _pick_higher_status(current: str, candidate: str) -> str:
    return candidate if _STATUS_PRIORITY.get(candidate, 0) > _STATUS_PRIORITY.get(current, 0) else current


def _read_assemblies_safe(service: Any) -> list[dict[str, Any]]:
    try:
        resp = service.integrations.list_assemblies()
        if isinstance(resp, dict):
            return list(resp.get("items") or [])
        if isinstance(resp, list):
            return list(resp)
    except Exception:  # noqa: BLE001
        return []
    return []


def _read_quarantine_safe(service: Any) -> list[dict[str, Any]]:
    try:
        return [
            item
            for item in (service.integrations.list_quarantine() or [])
            if str(item.get("status") or "").upper() in {"OPEN", "PENDING", "QUARANTINED", ""}
        ]
    except Exception:  # noqa: BLE001
        return []


def _read_object_names_zh(service: Any) -> dict[str, str]:
    mapping: dict[str, str] = {}
    try:
        models_view = service.get_readonly_models_view()
        for obj in models_view.get("objects") or []:
            kind = str(obj.get("kind") or "")
            if kind:
                mapping[kind] = str(obj.get("displayName") or kind)
    except Exception:  # noqa: BLE001
        pass
    fallback = {
        "WorkOrder": "生产工单",
        "ProductSN": "单件产品",
        "OperationExecution": "工序执行记录",
        "MaterialLot": "物料批次",
        "InspectionRecord": "质量检验记录",
        "QualityGateRelease": "质量门放行单",
        "Nonconformance": "不合格品处置单",
        "ProcessParameterRecord": "过程参数实测记录",
        "BOPRoute": "工艺路线",
        "OperationDefinition": "标准工序定义",
    }
    for k, v in fallback.items():
        mapping.setdefault(k, v)
    return mapping


def _group_label_zh_for_system(owner_system: str, default_label: str) -> str:
    if owner_system == "CDM_UNS":
        return "平台登记与自动关联"
    return f"{default_label}归属字段"


def build_data_lineage_matrix(service: Any) -> dict[str, Any]:
    """根据当前运行态配置与状态生成严格只读的泳道矩阵投影。"""
    matrix = service.integrations.authority_matrix
    systems_cfg: dict[str, Any] = matrix.get("systems") or {}
    object_authorities: dict[str, Any] = matrix.get("objectAuthorities") or {}
    connectors = list(service.integrations.list_connectors() or [])
    assemblies = _read_assemblies_safe(service)
    quarantines = _read_quarantine_safe(service)
    object_names_zh = _read_object_names_zh(service)

    env_name = str(getattr(service, "current_env", "test"))
    site_origin = str((getattr(service, "site_config", None) or {}).get("dataOrigin") or "synthetic_demo")

    connectors_by_system: dict[str, list[dict[str, Any]]] = {}
    connector_system_by_id: dict[str, str] = {}
    for conn in connectors:
        sys_code = str(conn.get("systemKind") or "").upper()
        conn_id = str(conn.get("connectorId") or "")
        if conn_id and sys_code:
            connector_system_by_id[conn_id] = sys_code
        if sys_code:
            connectors_by_system.setdefault(sys_code, []).append(conn)

    # 统计未处理隔离记录按系统 / 目标对象 / 隔离 ID 分布
    quarantine_by_system: dict[str, int] = {}
    quarantine_by_kind_system: dict[tuple[str, str], int] = {}
    quarantine_by_id: dict[str, dict[str, Any]] = {}
    for q in quarantines:
        q_id = str(q.get("quarantineId") or q.get("id") or "")
        if q_id:
            quarantine_by_id[q_id] = q
        conn_id = str(q.get("connectorId") or "")
        q_sys = str(q.get("systemKind") or connector_system_by_id.get(conn_id) or "").upper()
        if not q_sys and conn_id:
            for code in systems_cfg:
                if code.lower() in conn_id.lower():
                    q_sys = code
                    break
        if q_sys:
            quarantine_by_system[q_sys] = quarantine_by_system.get(q_sys, 0) + 1
        q_kind = str(q.get("targetKind") or "")
        if q_kind and q_sys:
            key = (q_kind, q_sys)
            quarantine_by_kind_system[key] = quarantine_by_kind_system.get(key, 0) + 1

    # 统计多源拼装冲突与待拼齐状态（兼容 assembly.py 实际枚举：CONFLICTED / INCOMPLETE / PROMOTED）
    conflict_by_kind_group: dict[tuple[str, str], int] = {}
    conflict_by_kind_system: dict[tuple[str, str], int] = {}
    conflict_by_kind: dict[str, int] = {}
    pending_by_kind_group: dict[tuple[str, str], int] = {}
    pending_by_kind: dict[str, int] = {}
    active_conflict_records = 0
    active_pending_records = 0

    for asm in assemblies:
        kind = str(asm.get("targetKind") or "")
        target_id = str(asm.get("targetId") or "")
        asm_status = str(asm.get("status") or "").upper()
        if asm_status in {"CONFLICTED", "CONFLICT_PENDING"}:
            active_conflict_records += 1
            conflict_by_kind[kind] = conflict_by_kind.get(kind, 0) + 1
            matched_group = False
            try:
                detail = service.integrations.get_assembly(kind, target_id) if (kind and target_id) else {}
            except Exception:  # noqa: BLE001
                detail = {}
            for contrib in (detail.get("contributions") or []):
                if str(contrib.get("status") or "").upper() != "CONFLICTED":
                    continue
                g_key = str(contrib.get("groupId") or contrib.get("groupKey") or "")
                c_sys = str(contrib.get("sourceSystem") or "").upper()
                if not c_sys and contrib.get("connectorId"):
                    c_sys = connector_system_by_id.get(str(contrib["connectorId"]), "")
                if g_key:
                    conflict_by_kind_group[(kind, g_key)] = conflict_by_kind_group.get((kind, g_key), 0) + 1
                    matched_group = True
                if c_sys:
                    conflict_by_kind_system[(kind, c_sys)] = conflict_by_kind_system.get((kind, c_sys), 0) + 1
            if not matched_group:
                q_item = quarantine_by_id.get(str(asm.get("conflictQuarantineId") or "")) or {}
                q_conn = str(q_item.get("connectorId") or "")
                c_sys = str(q_item.get("systemKind") or connector_system_by_id.get(q_conn) or "").upper()
                if not c_sys and q_conn:
                    for code in systems_cfg:
                        if code.lower() in q_conn.lower():
                            c_sys = code
                            break
                if c_sys:
                    conflict_by_kind_system[(kind, c_sys)] = conflict_by_kind_system.get((kind, c_sys), 0) + 1
        elif asm_status in {"INCOMPLETE", "PARTIAL_STAGED", "PENDING", "WAITING_GROUPS"}:
            active_pending_records += 1
            pending_by_kind[kind] = pending_by_kind.get(kind, 0) + 1
            missing_groups = asm.get("missingRequiredGroups") or []
            for mg in missing_groups:
                g_key = str(mg.get("groupKey") if isinstance(mg, dict) else mg)
                if g_key:
                    pending_by_kind_group[(kind, g_key)] = pending_by_kind_group.get((kind, g_key), 0) + 1

    # 上泳道：权威来源系统（固定顺序 + 手工兜底）
    source_order = [k for k in ("ERP", "PLM", "MES", "QMS", "WMS", "CDM_UNS") if k in systems_cfg]
    for k in sorted(systems_cfg):
        if k not in source_order:
            source_order.append(k)
    source_order.append("MANUAL_FALLBACK")

    source_lanes: list[dict[str, Any]] = []
    for sys_code in source_order:
        channel_code, channel_zh = _resolve_channel(sys_code, systems_cfg, connectors_by_system)
        origin_code, origin_zh = _resolve_origin_for_system(sys_code, connectors_by_system, site_origin)
        sys_conns = connectors_by_system.get(sys_code) or []
        info = systems_cfg.get(sys_code) or {}
        q_count = quarantine_by_system.get(sys_code, 0)
        c_count = sum(v for (_k, s), v in conflict_by_kind_system.items() if s == sys_code)
        source_lanes.append({
            "laneId": sys_code,
            "displayNameZh": _system_label_zh(sys_code, systems_cfg),
            "roleDescriptionZh": (
                "未完成系统直连时的人工表格兜底入口，仅作受控过渡提醒"
                if sys_code == "MANUAL_FALLBACK"
                else str(info.get("role") or "受控来源系统")
            ),
            "isFallback": sys_code == "MANUAL_FALLBACK",
            "connectorCount": len(sys_conns),
            "connectorIds": [str(c.get("connectorId")) for c in sys_conns if c.get("connectorId")],
            "channelCode": channel_code,
            "channelLabelZh": channel_zh,
            "originCode": origin_code,
            "originLabelZh": origin_zh,
            "openQuarantineCount": q_count,
            "activeConflictCount": c_count,
            "hasAlert": bool(q_count > 0 or c_count > 0 or sys_code == "MANUAL_FALLBACK"),
        })

    # 下泳道：下游只读业务消费面
    consumer_lanes: list[dict[str, Any]] = [
        {
            "laneId": spec["laneId"],
            "displayNameZh": spec["displayNameZh"],
            "descriptionZh": spec["descriptionZh"],
            "technicalEndpoint": spec["technicalEndpoint"],
            "linkedColumnCount": 0,
        }
        for spec in CONSUMER_LANES_SPEC
    ]
    consumer_by_id = {c["laneId"]: c for c in consumer_lanes}

    # 顶部核心单据与字段分组列
    objects_out: list[dict[str, Any]] = []
    links: list[dict[str, Any]] = []
    total_columns = 0
    alert_columns = 0
    missing_authority_count = 0

    for kind in _ordered_object_kinds(object_authorities):
        spec = object_authorities[kind] or {}
        obj_name_zh = object_names_zh.get(kind, kind)
        field_sources: dict[str, Any] = spec.get("fieldSources") or {}
        assembly_cfg: dict[str, Any] = spec.get("assembly") or {}
        field_groups_cfg: dict[str, Any] = assembly_cfg.get("fieldGroups") or {}
        computed_cfg: dict[str, Any] = assembly_cfg.get("computedFields") or {}
        default_auth_sys = str(spec.get("authoritativeSystem") or "").upper()
        read_dir = str(spec.get("readDirection") or "inbound")

        columns: list[dict[str, Any]] = []

        if field_groups_cfg:
            # 多源字段组对象：按 fieldGroups 显式拆列 + 自动计算只读列
            for group_key, g_spec in field_groups_cfg.items():
                owner_sys = str(g_spec.get("ownerSystem") or default_auth_sys or "").upper()
                write_mode = str(g_spec.get("writeMode") or "inbound_contribution")
                req_fields = list(g_spec.get("requiredFields") or [])
                opt_fields = list(g_spec.get("optionalFields") or [])
                all_fields = req_fields + [f for f in opt_fields if f not in req_fields]
                channel_code, channel_zh = _resolve_channel(owner_sys, systems_cfg, connectors_by_system)
                origin_code, origin_zh = _resolve_origin_for_system(owner_sys, connectors_by_system, site_origin)
                group_name_zh = str(g_spec.get("displayName") or _group_label_zh_for_system(owner_sys, _system_label_zh(owner_sys, systems_cfg)))
                c_count = conflict_by_kind_group.get((kind, group_key), 0)
                if c_count == 0 and owner_sys and conflict_by_kind_system.get((kind, owner_sys), 0) > 0:
                    c_count = conflict_by_kind_system[(kind, owner_sys)]
                q_count = quarantine_by_kind_system.get((kind, owner_sys), 0) if owner_sys else 0
                p_count = pending_by_kind_group.get((kind, group_key), 0)
                status = "active"
                if not owner_sys:
                    status = _pick_higher_status(status, "missing_authority")
                    missing_authority_count += 1
                if owner_sys == "MANUAL_FALLBACK":
                    status = _pick_higher_status(status, "manual_fallback")
                if p_count > 0:
                    status = _pick_higher_status(status, "pending")
                if c_count > 0 or q_count > 0:
                    status = _pick_higher_status(status, "conflict")

                col_id = f"{kind}::{group_key}"
                has_alert = status in {"conflict", "missing_authority", "manual_fallback"}
                if has_alert:
                    alert_columns += 1
                owner_name_zh = _system_label_zh(owner_sys, systems_cfg) if owner_sys else "未登记权威系统"
                field_items = [
                    {
                        "fieldName": f,
                        "labelZh": _field_label_zh(f),
                        "descriptionZh": _field_desc_zh(f),
                        "required": f in req_fields,
                        "sourceField": str((field_sources.get(f) or {}).get("field") or f),
                    }
                    for f in all_fields
                ]
                consumer_ids = [c["laneId"] for c in CONSUMER_LANES_SPEC if kind in c["consumedKinds"]]
                columns.append({
                    "columnId": col_id,
                    "objectKind": kind,
                    "objectNameZh": obj_name_zh,
                    "groupKey": group_key,
                    "displayNameZh": group_name_zh,
                    "ownerSystem": owner_sys or "MISSING",
                    "ownerSystemZh": owner_name_zh,
                    "writeMode": write_mode,
                    "writeModeLabelZh": WRITE_MODE_LABEL_ZH.get(write_mode, "上游权威写入"),
                    "channelCode": channel_code,
                    "channelLabelZh": channel_zh,
                    "originCode": origin_code,
                    "originLabelZh": origin_zh,
                    "status": status,
                    "statusLabelZh": STATUS_LABEL_ZH[status],
                    "hasAlert": has_alert,
                    "activeConflictCount": c_count,
                    "openQuarantineCount": q_count,
                    "pendingCount": p_count,
                    "requiredForPromotion": bool(g_spec.get("requiredForPromotion")),
                    "fieldCount": len(field_items),
                    "fields": field_items,
                    "consumerLaneIds": consumer_ids,
                    "alertGuideZh": _build_alert_guide(
                        status,
                        object_name_zh=obj_name_zh,
                        group_name_zh=group_name_zh,
                        owner_name_zh=owner_name_zh,
                        conflict_count=c_count,
                        quarantine_count=q_count,
                    ),
                })
                if owner_sys:
                    links.append({
                        "linkId": f"in::{owner_sys}::{col_id}",
                        "linkType": "authority_write",
                        "lineStyle": "solid",
                        "sourceLaneId": owner_sys,
                        "columnId": col_id,
                        "objectKind": kind,
                        "alert": status in {"conflict", "missing_authority"},
                    })
                for cid in consumer_ids:
                    consumer_by_id[cid]["linkedColumnCount"] += 1
                    links.append({
                        "linkId": f"out::{col_id}::{cid}",
                        "linkType": "readonly_consume",
                        "lineStyle": "dashed",
                        "consumerLaneId": cid,
                        "columnId": col_id,
                        "objectKind": kind,
                        "alert": status == "conflict",
                    })

            if computed_cfg:
                col_id = f"{kind}::computed_readonly"
                comp_fields = [
                    {
                        "fieldName": f_name,
                        "labelZh": str(c_spec.get("displayName") or _field_label_zh(f_name)),
                        "descriptionZh": "拼装完成后由系统按固定公式自动计算，禁止人工覆盖",
                        "required": False,
                        "sourceField": f"computed:{c_spec.get('operator') or 'formula'}",
                    }
                    for f_name, c_spec in computed_cfg.items()
                ]
                consumer_ids = [c["laneId"] for c in CONSUMER_LANES_SPEC if kind in c["consumedKinds"]]
                comp_status = "conflict" if conflict_by_kind.get(kind, 0) > 0 else "active"
                comp_alert = comp_status == "conflict"
                if comp_alert:
                    alert_columns += 1
                columns.append({
                    "columnId": col_id,
                    "objectKind": kind,
                    "objectNameZh": obj_name_zh,
                    "groupKey": "computed_readonly",
                    "displayNameZh": "自动计算只读字段",
                    "ownerSystem": "CDM_UNS",
                    "ownerSystemZh": SYSTEM_DISPLAY_ZH["CDM_UNS"],
                    "writeMode": "computed_readonly",
                    "writeModeLabelZh": WRITE_MODE_LABEL_ZH["computed_readonly"],
                    "channelCode": "internal_compute",
                    "channelLabelZh": "平台内部受控计算",
                    "originCode": site_origin,
                    "originLabelZh": ORIGIN_LABEL_ZH.get(site_origin, "演示数据"),
                    "status": comp_status,
                    "statusLabelZh": STATUS_LABEL_ZH[comp_status],
                    "hasAlert": comp_alert,
                    "activeConflictCount": conflict_by_kind.get(kind, 0),
                    "openQuarantineCount": 0,
                    "pendingCount": pending_by_kind.get(kind, 0),
                    "requiredForPromotion": False,
                    "fieldCount": len(comp_fields),
                    "fields": comp_fields,
                    "consumerLaneIds": consumer_ids,
                    "alertGuideZh": _build_alert_guide(
                        comp_status,
                        object_name_zh=obj_name_zh,
                        group_name_zh="自动计算只读字段",
                        owner_name_zh=SYSTEM_DISPLAY_ZH["CDM_UNS"],
                        conflict_count=conflict_by_kind.get(kind, 0),
                        quarantine_count=0,
                    ),
                })
                links.append({
                    "linkId": f"in::CDM_UNS::{col_id}",
                    "linkType": "authority_write",
                    "lineStyle": "solid",
                    "sourceLaneId": "CDM_UNS",
                    "columnId": col_id,
                    "objectKind": kind,
                    "alert": comp_alert,
                })
                for cid in consumer_ids:
                    consumer_by_id[cid]["linkedColumnCount"] += 1
                    links.append({
                        "linkId": f"out::{col_id}::{cid}",
                        "linkType": "readonly_consume",
                        "lineStyle": "dashed",
                        "consumerLaneId": cid,
                        "columnId": col_id,
                        "objectKind": kind,
                        "alert": comp_alert,
                    })
        else:
            # 非多源拼装对象：按 fieldSources 的归属系统自动分组拆列
            grouped_fields: dict[str, list[tuple[str, dict[str, Any]]]] = {}
            for f_name, f_spec in field_sources.items():
                sys_code = str((f_spec or {}).get("system") or default_auth_sys or "").upper()
                grouped_fields.setdefault(sys_code or "MISSING", []).append((f_name, f_spec or {}))
            if not grouped_fields:
                grouped_fields[default_auth_sys or "MISSING"] = []

            sys_keys = sorted(grouped_fields.keys(), key=lambda s: (0 if s == default_auth_sys else 1, s))
            for owner_sys in sys_keys:
                f_entries = grouped_fields[owner_sys]
                is_missing = owner_sys == "MISSING"
                group_key = f"sys_{owner_sys.lower()}"
                owner_name_zh = _system_label_zh(owner_sys, systems_cfg) if not is_missing else "未登记权威系统"
                channel_code, channel_zh = (
                    ("missing", "未配置接入通道")
                    if is_missing
                    else _resolve_channel(owner_sys, systems_cfg, connectors_by_system)
                )
                origin_code, origin_zh = _resolve_origin_for_system(owner_sys, connectors_by_system, site_origin)
                has_writable = any(bool(f_spec.get("writableByControlPlane")) for _fn, f_spec in f_entries)
                if read_dir == "bidirectional" and has_writable:
                    write_mode = "bidirectional_controlled"
                elif has_writable:
                    write_mode = "controlled_action_only"
                else:
                    write_mode = "inbound_readonly"

                q_count = 0 if is_missing else quarantine_by_kind_system.get((kind, owner_sys), 0)
                c_count = 0 if is_missing else conflict_by_kind_system.get((kind, owner_sys), 0)
                status = "active"
                if is_missing:
                    status = "missing_authority"
                    missing_authority_count += 1
                elif owner_sys == "MANUAL_FALLBACK":
                    status = "manual_fallback"
                if c_count > 0 or q_count > 0:
                    status = "conflict"

                group_name_zh = _group_label_zh_for_system(owner_sys, owner_name_zh) if not is_missing else "待补充归属字段"
                col_id = f"{kind}::{group_key}"
                has_alert = status in {"conflict", "missing_authority", "manual_fallback"}
                if has_alert:
                    alert_columns += 1
                field_items = [
                    {
                        "fieldName": f_name,
                        "labelZh": _field_label_zh(f_name),
                        "descriptionZh": _field_desc_zh(f_name),
                        "required": False,
                        "sourceField": str(f_spec.get("field") or f_name),
                    }
                    for f_name, f_spec in f_entries
                ]
                consumer_ids = [c["laneId"] for c in CONSUMER_LANES_SPEC if kind in c["consumedKinds"]]
                columns.append({
                    "columnId": col_id,
                    "objectKind": kind,
                    "objectNameZh": obj_name_zh,
                    "groupKey": group_key,
                    "displayNameZh": group_name_zh,
                    "ownerSystem": owner_sys,
                    "ownerSystemZh": owner_name_zh,
                    "writeMode": write_mode,
                    "writeModeLabelZh": WRITE_MODE_LABEL_ZH.get(write_mode, "上游同步只读"),
                    "channelCode": channel_code,
                    "channelLabelZh": channel_zh,
                    "originCode": origin_code,
                    "originLabelZh": origin_zh,
                    "status": status,
                    "statusLabelZh": STATUS_LABEL_ZH[status],
                    "hasAlert": has_alert,
                    "activeConflictCount": c_count,
                    "openQuarantineCount": q_count,
                    "pendingCount": 0,
                    "requiredForPromotion": False,
                    "fieldCount": len(field_items),
                    "fields": field_items,
                    "consumerLaneIds": consumer_ids,
                    "alertGuideZh": _build_alert_guide(
                        status,
                        object_name_zh=obj_name_zh,
                        group_name_zh=group_name_zh,
                        owner_name_zh=owner_name_zh,
                        conflict_count=c_count,
                        quarantine_count=q_count,
                    ),
                })
                if not is_missing:
                    links.append({
                        "linkId": f"in::{owner_sys}::{col_id}",
                        "linkType": "authority_write",
                        "lineStyle": "solid",
                        "sourceLaneId": owner_sys,
                        "columnId": col_id,
                        "objectKind": kind,
                        "alert": status == "conflict",
                    })
                for cid in consumer_ids:
                    consumer_by_id[cid]["linkedColumnCount"] += 1
                    links.append({
                        "linkId": f"out::{col_id}::{cid}",
                        "linkType": "readonly_consume",
                        "lineStyle": "dashed",
                        "consumerLaneId": cid,
                        "columnId": col_id,
                        "objectKind": kind,
                        "alert": status == "conflict",
                    })

        total_columns += len(columns)
        objects_out.append({
            "kind": kind,
            "displayNameZh": obj_name_zh,
            "authoritativeSystem": default_auth_sys,
            "authoritativeSystemZh": _system_label_zh(default_auth_sys, systems_cfg) if default_auth_sys else "未登记权威系统",
            "isMultiSourceAssembly": bool(field_groups_cfg),
            "columnCount": len(columns),
            "hasAlert": any(col["hasAlert"] for col in columns),
            "columns": columns,
        })

    # 若存在工单等对象被登记了 Excel/人工兜底，统计涉及人工兜底的列数
    manual_fallback_count = sum(
        1 for obj in objects_out for col in obj["columns"] if col["status"] == "manual_fallback"
    )

    return {
        "schemaVersion": SCHEMA_VERSION,
        "readonly": True,
        "generatedAt": _utc_now(),
        "environment": env_name,
        "matrixId": str(matrix.get("matrixId") or "default"),
        "summary": {
            "objectCount": len(objects_out),
            "columnCount": total_columns,
            "sourceLaneCount": len(source_lanes),
            "consumerLaneCount": len(consumer_lanes),
            "linkCount": len(links),
            "activeConflictCount": active_conflict_records,
            "openQuarantineCount": len(quarantines),
            "activePendingCount": active_pending_records,
            "alertColumnCount": alert_columns,
            "missingAuthorityCount": missing_authority_count,
            "manualFallbackCount": manual_fallback_count,
        },
        "sourceLanes": source_lanes,
        "consumerLanes": consumer_lanes,
        "objects": objects_out,
        "links": links,
        "boundary": "本视图由权威归属矩阵、连接器登记表与拼装运行态只读自动生成，不可手工改写归属或作为自由白板编辑。",
    }
