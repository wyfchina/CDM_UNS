"""单向只读本体投影适配器（Phase 3 Wave 3A）。

严格遵守 SoR vs. Projection 单向边界：
- 仅从统一关系账本（UnifiedLedgerStore）、现场配置（site_config）与规范关系注册表只读读取；
- 输出三类格式（GraphJSON / OpenMetadata / Neo4j Cypher）供外部企业本体、数据目录或图库消费；
- 严禁反向写入生产实测事实或修改现场配置，所有外部建议须先进入只追加 FDL 并走审批门禁。
"""

from __future__ import annotations

import json
from typing import Any

from ledger.store import UnifiedLedgerStore, utc_now_rfc3339

_RELATION_VERB_DEFAULT: dict[str, tuple[str, str]] = {
    "ROLE_BOUND_TO_ASSET": ("按有效期绑定", "M:N"),
    "POINT_BOUND_BY_BINDING": ("绑定到地址", "1:N"),
    "BINDING_ON_ASSET": ("挂接于设备", "N:1"),
    "BOP_CONTAINS_OPERATION": ("包含工序", "1:N"),
    "OPERATION_SPECIFIED_BY_STANDARD": ("遵循工艺标准", "M:N"),
    "WORK_ORDER_ADOPTS_BOP": ("冻结采用路线", "N:1"),
    "WORK_ORDER_USES_STANDARD": ("冻结采用标准", "M:N"),
    "EXECUTION_FOR_WORK_ORDER": ("归属工单", "N:1"),
    "EXECUTION_OF_PRODUCT_SN": ("作用于单件", "N:1"),
    "EXECUTION_AT_ROLE": ("发生于工位", "N:1"),
    "PARAMETER_FOR_EXECUTION": ("归属作业", "N:1"),
    "PARAMETER_CHECKED_BY_STANDARD": ("按标准判公差", "N:1"),
    "INSPECTION_FOR_EXECUTION": ("检验工序", "N:1"),
    "NCR_TRIGGERED_BY_PARAMETER": ("超差触发", "N:1"),
    "QUALITY_GATE_FOR_PRODUCT_SN": ("放行单件", "N:1"),
    "AS_BUILT_CONSUMES_LOT": ("消耗装入批次", "M:N"),
    "AS_BUILT_BACKED_BY_GATE": ("凭质量门固化", "M:N"),
    "AS_BUILT_FOR_PRODUCT_SN": ("归属交付单件", "N:1"),
    "EXECUTION_USES_PROGRAM_PACKAGE": ("引用程序包(待审)", "N:1"),
}


def _cypher_str(val: Any) -> str:
    text = str(val if val is not None else "")
    return "'" + text.replace("\\", "\\\\").replace("'", "\\'") + "'"


def _collect_projection_base(
    *,
    ledger: UnifiedLedgerStore,
    site_config: dict[str, Any],
    relation_registry: dict[str, Any],
) -> dict[str, Any]:
    """从统一账本与现场配置只读汇总节点、规范边、IoTDB 时序指针与配置血缘。"""
    env = site_config.get("environment", "test")
    enterprise = site_config.get("enterprise", "factory-a")
    site = site_config.get("site", "site-x")

    # 1. 已入账规范对象节点
    obj_rows = ledger.conn.execute(
        """
        SELECT kind, id, revision, data_origin, authority_status, temporal_group,
               source_system, source_record_id, occurred_at, recorded_at
        FROM cdm_objects
        ORDER BY recorded_at DESC
        LIMIT 500
        """
    ).fetchall()
    nodes = [
        {
            "nodeKey": f"{r['kind']}:{r['id']}@{r['revision']}",
            "kind": r["kind"],
            "id": r["id"],
            "revision": r["revision"],
            "dataOrigin": r["data_origin"],
            "authorityStatus": r["authority_status"],
            "temporalGroup": r["temporal_group"],
            "sourceSystem": r["source_system"],
            "sourceRecordId": r["source_record_id"],
            "occurredAt": r["occurred_at"],
            "recordedAt": r["recorded_at"],
        }
        for r in obj_rows
    ]

    # 2. 已落库规范关系边
    edge_rows = ledger.conn.execute(
        """
        SELECT edge_id, relation_family, source_kind, source_id, source_revision,
               target_kind, target_id, target_revision, write_zone,
               data_origin, authority_status, recorded_at
        FROM canonical_relations
        ORDER BY recorded_at DESC
        LIMIT 800
        """
    ).fetchall()
    edges = []
    for r in edge_rows:
        fam = r["relation_family"]
        verb_zh, card_short = _RELATION_VERB_DEFAULT.get(fam, (fam, "N:1"))
        edges.append(
            {
                "edgeId": r["edge_id"],
                "relationFamily": fam,
                "verbZh": verb_zh,
                "cardinality": card_short,
                "source": f"{r['source_kind']}:{r['source_id']}@{r['source_revision']}",
                "target": f"{r['target_kind']}:{r['target_id']}@{r['target_revision']}",
                "writeZone": r["write_zone"],
                "dataOrigin": r["data_origin"],
                "authorityStatus": r["authority_status"],
                "recordedAt": r["recorded_at"],
            }
        )

    # 3. IoTDB 时序指针索引（不复制高频波形本体，只投索引门牌号）
    iotdb_rows = ledger.conn.execute(
        """
        SELECT record_id, revision, product_sn_id, role_id, asset_id, point_id,
               result_code, iotdb_pointer_json, occurred_at
        FROM process_parameter_records
        WHERE iotdb_pointer_json IS NOT NULL
        ORDER BY recorded_at DESC
        LIMIT 200
        """
    ).fetchall()
    iotdb_pointers = []
    for r in iotdb_rows:
        ptr = json.loads(r["iotdb_pointer_json"])
        iotdb_pointers.append(
            {
                "recordRef": f"ProcessParameterRecord:{r['record_id']}@{r['revision']}",
                "productSnId": r["product_sn_id"],
                "roleId": r["role_id"],
                "assetId": r["asset_id"],
                "pointId": r["point_id"],
                "resultCode": r["result_code"],
                "devicePath": ptr.get("devicePath"),
                "measurement": ptr.get("measurement"),
                "timestampMs": ptr.get("timestampMs"),
                "occurredAt": r["occurred_at"],
            }
        )

    # 4. 现场配置血缘（设备模板 -> 物理资产 -> 端口/绑定 -> 标准测点 -> UNS 主题）
    topics_by_point: dict[str, list[str]] = {}
    for topic, contract in (site_config.get("topicContracts") or {}).items():
        for pid in contract.get("boundPointIds") or []:
            topics_by_point.setdefault(pid, []).append(topic)

    config_lineage = []
    assets_by_id = {a["id"]: a for a in site_config.get("physicalAssets", [])}
    for pb in site_config.get("pointBindings", []):
        aid = pb.get("assetId")
        pid = pb.get("pointId")
        asset = assets_by_id.get(aid, {})
        config_lineage.append(
            {
                "bindingId": pb.get("id"),
                "deviceProfileId": asset.get("deviceProfileId"),
                "assetId": aid,
                "assetClass": asset.get("assetClass"),
                "roleId": pb.get("roleId"),
                "protocol": pb.get("protocol"),
                "protocolAddress": pb.get("protocolAddress"),
                "pointId": pid,
                "unsTopics": topics_by_point.get(pid, []),
            }
        )

    return {
        "projectionMeta": {
            "readonly": True,
            "direction": "ONE_WAY_EXPORT_ONLY",
            "environment": env,
            "enterprise": enterprise,
            "site": site,
            "dataOrigin": site_config.get("dataOrigin"),
            "authorityStatus": site_config.get("authorityStatus"),
            "generatedAt": utc_now_rfc3339(),
            "warning": "单向只读本体投影：严禁顺着投影反向篡改统一账本或控制车间设备。",
        },
        "counts": {
            "nodes": len(nodes),
            "edges": len(edges),
            "iotdbPointers": len(iotdb_pointers),
            "configLineage": len(config_lineage),
        },
        "nodes": nodes,
        "edges": edges,
        "iotdbPointers": iotdb_pointers,
        "configLineage": config_lineage,
        "relationRegistryVersion": relation_registry.get("registryVersion", "0.3.0"),
    }


def _to_openmetadata_payload(
    base: dict[str, Any],
    site_config: dict[str, Any],
    models_view: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """转为贴合 OpenMetadata 资产目录、Topic 契约与全局血缘的导入包。"""
    meta = base["projectionMeta"]
    service_fqn = f"cdm_uns.{meta['enterprise']}.{meta['site']}.{meta['environment']}"

    glossary_terms = []
    tables = []
    for obj in (models_view or {}).get("objects", []):
        glossary_terms.append(
            {
                "name": obj["kind"],
                "displayName": obj.get("displayName", obj["kind"]),
                "domain": obj.get("domainLabel"),
                "description": obj.get("businessSummary"),
                "authoritySource": obj.get("authoritySource"),
            }
        )
        tables.append(
            {
                "fullyQualifiedName": f"{service_fqn}.ledger.{obj['kind']}",
                "name": obj["kind"],
                "displayName": obj.get("displayName", obj["kind"]),
                "columns": [
                    {
                        "name": f["name"],
                        "displayName": f.get("labelZh", f["name"]),
                        "dataType": f.get("typeLabel", "string"),
                        "constraint": "NOT_NULL" if f.get("required") else "NULL",
                        "description": f.get("description", ""),
                    }
                    for f in obj.get("fields", [])
                ],
            }
        )

    topics = []
    for topic, contract in (site_config.get("topicContracts") or {}).items():
        topics.append(
            {
                "fullyQualifiedName": f"{service_fqn}.uns.{topic.replace('/', '.')}",
                "name": topic,
                "owner": contract.get("dataSteward"),
                "sla": contract.get("sla"),
                "retentionTier": contract.get("retentionTier"),
                "publishers": contract.get("publishers", []),
                "boundPointIds": contract.get("boundPointIds", []),
            }
        )

    lineage_edges = [
        {
            "fromEntity": f"{service_fqn}.asset.{item['assetId']}",
            "toEntity": f"{service_fqn}.point.{item['pointId']}",
            "description": f"Binding {item['bindingId']} ({item['protocolAddress']}) via {item['roleId']}",
            "downstreamTopics": item["unsTopics"],
        }
        for item in base["configLineage"]
    ]
    fact_lineage = [
        {
            "relationFamily": e["relationFamily"],
            "verbZh": e["verbZh"],
            "fromNode": e["source"],
            "toNode": e["target"],
            "authorityStatus": e["authorityStatus"],
        }
        for e in base["edges"]
    ]

    return {
        "format": "openmetadata",
        "projectionMeta": base["projectionMeta"],
        "counts": base["counts"],
        "service": {
            "name": service_fqn,
            "serviceType": "ManufacturingCDM_UNS",
            "iotdbRootPrefix": site_config.get("iotdbRootPrefix"),
        },
        "glossaryTerms": glossary_terms,
        "entities": tables,
        "messagingTopics": topics,
        "lineage": {
            "configLineage": lineage_edges,
            "factRelations": fact_lineage,
            "iotdbPointers": base["iotdbPointers"],
        },
    }


def _to_neo4j_cypher(base: dict[str, Any]) -> str:
    """生成幂等 MERGE 的 Neo4j 只读投影 Cypher 脚本（强制保留来源与确权标签）。"""
    lines = [
        "// CDM_UNS 单向只读本体投影 Cypher 脚本（Neo4j 幂等 MERGE）",
        f"// 生成时间: {base['projectionMeta']['generatedAt']} | 环境: {base['projectionMeta']['environment']}",
        f"// 治理标记: dataOrigin={base['projectionMeta']['dataOrigin']}, authorityStatus={base['projectionMeta']['authorityStatus']}",
        "",
    ]
    for n in base["nodes"]:
        label = n["kind"]
        lines.append(
            f"MERGE (n:`{label}` {{kind: {_cypher_str(n['kind'])}, id: {_cypher_str(n['id'])}, revision: {_cypher_str(n['revision'])}}}) "
            f"SET n.dataOrigin = {_cypher_str(n['dataOrigin'])}, "
            f"n.authorityStatus = {_cypher_str(n['authorityStatus'])}, "
            f"n.temporalGroup = {_cypher_str(n['temporalGroup'])}, "
            f"n.sourceSystem = {_cypher_str(n['sourceSystem'])}, "
            f"n.recordedAt = {_cypher_str(n['recordedAt'])};"
        )
    if base["edges"]:
        lines.append("")
    for e in base["edges"]:
        s_kind, s_rest = e["source"].split(":", 1)
        s_id, s_rev = s_rest.rsplit("@", 1)
        t_kind, t_rest = e["target"].split(":", 1)
        t_id, t_rev = t_rest.rsplit("@", 1)
        rel_type = e["relationFamily"]
        lines.append(
            f"MATCH (a:`{s_kind}` {{id: {_cypher_str(s_id)}, revision: {_cypher_str(s_rev)}}}), "
            f"(b:`{t_kind}` {{id: {_cypher_str(t_id)}, revision: {_cypher_str(t_rev)}}}) "
            f"MERGE (a)-[r:`{rel_type}` {{edgeId: {_cypher_str(e['edgeId'])}}}]->(b) "
            f"SET r.verbZh = {_cypher_str(e['verbZh'])}, r.cardinality = {_cypher_str(e['cardinality'])}, "
            f"r.dataOrigin = {_cypher_str(e['dataOrigin'])}, r.authorityStatus = {_cypher_str(e['authorityStatus'])};"
        )
    return "\n".join(lines) + "\n"


def project_ontology(
    *,
    ledger: UnifiedLedgerStore,
    site_config: dict[str, Any],
    relation_registry: dict[str, Any],
    models_view: dict[str, Any] | None = None,
    fmt: str = "graph_json",
) -> dict[str, Any]:
    """生成指定格式（graph_json / openmetadata / neo4j_cypher）的单向只读本体投影。"""
    base = _collect_projection_base(
        ledger=ledger,
        site_config=site_config,
        relation_registry=relation_registry,
    )
    if fmt == "graph_json":
        return {"format": "graph_json", **base}
    if fmt == "openmetadata":
        return _to_openmetadata_payload(base, site_config, models_view=models_view)
    if fmt == "neo4j_cypher":
        return {
            "format": "neo4j_cypher",
            "projectionMeta": base["projectionMeta"],
            "counts": base["counts"],
            "cypherScript": _to_neo4j_cypher(base),
        }
    raise ValueError(f"不支持的本体投影格式 {fmt!r}（仅支持 graph_json / openmetadata / neo4j_cypher）")
