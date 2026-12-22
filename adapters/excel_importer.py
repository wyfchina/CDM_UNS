"""受控 Excel / CSV 过渡输入适配器。

用于在未直连 PLM/MES 时导入生产工单（含冻结公差上下文）及点位绑定表，
强制记录文件 SHA-256、单元格溯源 sourceLocation 与 dataOrigin/authorityStatus。
"""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path
from typing import Any
import uuid

from openpyxl import load_workbook

from core.errors import E_REV_CONTENT_CONFLICT
from core.governance import validate_governance
from core.report import ValidationReport
from core.schema_loader import SchemaRegistryValidator
from ledger.store import UnifiedLedgerStore, utc_now_rfc3339


_WORK_ORDER_BUSINESS_FIELDS = (
    "kind",
    "id",
    "revision",
    "dataOrigin",
    "authorityStatus",
    "temporalGroup",
    "workOrderCode",
    "productCode",
    "targetQuantity",
    "orderStatus",
    "assignedRoleId",
    "productSnId",
    "productSn",
    "adoptedBopRouteRef",
    "adoptedOperationRef",
    "adoptedProcessStandards",
    "frozenToleranceSpecs",
)


def _business_snapshot(obj: dict[str, Any], fields: tuple[str, ...]) -> dict[str, Any]:
    """提取排除时间戳与导入溯源信息后的核心业务内容，用于同修订幂等比对。"""
    return {field: obj.get(field) for field in fields}


def _conflict_fields(
    incoming: dict[str, Any],
    existing: dict[str, Any],
    fields: tuple[str, ...],
) -> list[str]:
    return [
        field
        for field in fields
        if json.dumps(incoming.get(field), sort_keys=True, ensure_ascii=False, default=str)
        != json.dumps(existing.get(field), sort_keys=True, ensure_ascii=False, default=str)
    ]


def compute_file_sha256(file_path: Path) -> str:
    """计算输入文件 64 位 SHA-256 摘要。"""
    h = hashlib.sha256()
    with file_path.open("rb") as fp:
        for chunk in iter(lambda: fp.read(8192), b""):
            h.update(chunk)
    return h.hexdigest()


def import_point_bindings_csv(csv_path: Path) -> tuple[list[dict[str, Any]], ValidationReport]:
    """解析并校验受控点位绑定 CSV 样本。"""
    report = ValidationReport()
    sha256 = compute_file_sha256(csv_path)
    records: list[dict[str, Any]] = []
    now_ts = utc_now_rfc3339()

    with csv_path.open("r", encoding="utf-8-sig", newline="") as fp:
        reader = csv.DictReader(fp)
        for row_idx, row in enumerate(reader, start=2):
            origin = row["data_origin"].strip()
            auth = row["authority_status"].strip()
            gov_rep = validate_governance(origin, auth, path=f"$.csv.row[{row_idx}]")
            report.merge(gov_rep)
            records.append(
                {
                    "kind": "PointBinding",
                    "id": row["binding_id"].strip(),
                    "revision": row["binding_revision"].strip(),
                    "pointId": row["point_id"].strip(),
                    "assetId": row["asset_id"].strip(),
                    "roleId": row["role_id"].strip(),
                    "protocol": row["protocol"].strip(),
                    "protocolAddress": row["protocol_address"].strip(),
                    "dataOrigin": origin,
                    "authorityStatus": auth,
                    "sourceSystem": "CSV_ADAPTER",
                    "sourceRecordId": f"{csv_path.name}:{row_idx}",
                    "sourceLocation": f"{csv_path.name}!row:{row_idx}",
                    "contentSha256": sha256,
                    "occurredAt": now_ts,
                    "receivedAt": now_ts,
                    "recordedAt": now_ts,
                }
            )
    return records, report


def import_work_orders_from_excel(
    xlsx_path: Path,
    *,
    site_config: dict[str, Any],
    ledger: UnifiedLedgerStore,
    schema_validator: SchemaRegistryValidator,
    relation_registry: dict[str, Any],
    publisher_id: str = "excel_adapter",
    actor: str = "excel-importer",
) -> tuple[list[dict[str, Any]], ValidationReport]:
    """导入受控 Excel 工单并写入统一关系账本 + WorkOrderReleased Outbox 事件。"""
    report = ValidationReport()
    sha256 = compute_file_sha256(xlsx_path)
    wb = load_workbook(xlsx_path, read_only=True, data_only=True)
    ws = wb["WorkOrders"]

    rows = list(ws.iter_rows(values_only=True))
    wb.close()
    if len(rows) < 2:
        report.add_error("E_EXCEL_EMPTY", "WorkOrders 工作表缺少数据行")
        return [], report

    headers = [str(col).strip() for col in rows[0]]
    grouped: dict[tuple[str, str], dict[str, Any]] = {}

    for row_num, raw_vals in enumerate(rows[1:], start=2):
        if all(v is None for v in raw_vals):
            continue
        row = dict(zip(headers, raw_vals))
        wo_key = (str(row["work_order_id"]).strip(), str(row["revision"]).strip())
        if wo_key not in grouped:
            grouped[wo_key] = {
                "firstRow": row,
                "firstRowNum": row_num,
                "specs": [],
                "standardRefs": [],
            }
        entry = grouped[wo_key]
        std_ref = {
            "kind": "ProcessStandard",
            "id": str(row["standard_id"]).strip(),
            "revision": str(row["standard_revision"]).strip(),
        }
        if std_ref not in entry["standardRefs"]:
            entry["standardRefs"].append(std_ref)
        entry["specs"].append(
            {
                "pointId": str(row["point_id"]).strip(),
                "workPointCode": str(row["work_point_code"]).strip(),
                "standardRef": std_ref,
                "targetValue": float(row["target_value"]),
                "lowerLimit": float(row["lower_limit"]),
                "upperLimit": float(row["upper_limit"]),
                "engineeringUnit": str(row["engineering_unit"]).strip(),
            }
        )

    env = site_config["environment"]
    release_topic = None
    for topic in site_config.get("topicContracts", {}):
        if topic.endswith("/business/production/WorkOrderReleased/v1"):
            release_topic = topic
            break

    imported_orders: list[dict[str, Any]] = []
    for (wo_id, wo_rev), bundle in grouped.items():
        r0 = bundle["firstRow"]
        now_ts = utc_now_rfc3339()
        occurred_at = str(r0["occurred_at"]).strip()
        origin = str(r0["data_origin"]).strip()
        auth = str(r0["authority_status"]).strip()
        product_sn_id = str(r0["product_sn_id"]).strip()
        product_sn = str(r0["product_sn"]).strip()
        bop_ref = {
            "kind": "BOPRoute",
            "id": str(r0["bop_route_id"]).strip(),
            "revision": str(r0["bop_route_revision"]).strip(),
        }
        op_ref = {
            "kind": "OperationDefinition",
            "id": str(r0["operation_def_id"]).strip(),
            "revision": str(r0["operation_def_revision"]).strip(),
        }

        wo_obj: dict[str, Any] = {
            "kind": "WorkOrder",
            "id": wo_id,
            "revision": wo_rev,
            "dataOrigin": origin,
            "authorityStatus": auth,
            "temporalGroup": "planned_future",
            "sourceSystem": "EXCEL_ADAPTER",
            "sourceRecordId": f"{xlsx_path.name}#WorkOrders!A{bundle['firstRowNum']}",
            "sourceLocation": f"{xlsx_path.name}#WorkOrders!A{bundle['firstRowNum']}",
            "contentSha256": sha256,
            "occurredAt": occurred_at,
            "receivedAt": now_ts,
            "recordedAt": now_ts,
            "standardMapping": {
                "sourceStandard": "ISA-95",
                "standardEntity": "JobOrder",
                "mappingType": "profile_subset",
            },
            "workOrderCode": str(r0["work_order_code"]).strip(),
            "productCode": str(r0["product_code"]).strip(),
            "targetQuantity": int(r0["target_quantity"]),
            "orderStatus": "RELEASED",
            "assignedRoleId": str(r0["assigned_role_id"]).strip(),
            "productSnId": product_sn_id,
            "productSn": product_sn,
            "adoptedBopRouteRef": bop_ref,
            "adoptedOperationRef": op_ref,
            "adoptedProcessStandards": bundle["standardRefs"],
            "frozenToleranceSpecs": bundle["specs"],
        }

        sn_obj: dict[str, Any] = {
            "kind": "ProductSN",
            "id": product_sn_id,
            "revision": "rev-001",
            "dataOrigin": origin,
            "authorityStatus": auth,
            "temporalGroup": "historical_current_state",
            "sourceSystem": "EXCEL_ADAPTER",
            "sourceRecordId": f"{xlsx_path.name}#WorkOrders!E{bundle['firstRowNum']}",
            "sourceLocation": f"{xlsx_path.name}#WorkOrders!E{bundle['firstRowNum']}",
            "contentSha256": sha256,
            "occurredAt": occurred_at,
            "receivedAt": now_ts,
            "recordedAt": now_ts,
            "standardMapping": {
                "sourceStandard": "ISA-95",
                "standardEntity": "MaterialSublot",
                "mappingType": "direct",
            },
            "productSn": product_sn,
            "productCode": str(r0["product_code"]).strip(),
            "carrierType": "FLIGHT_ASSEMBLY",
            "workOrderRef": {"kind": "WorkOrder", "id": wo_id, "revision": wo_rev},
            "lifecycleState": "IN_PROCESS",
        }

        report.merge(schema_validator.validate("objects/WorkOrder.schema.json", wo_obj, path_prefix=f"$.{wo_id}"))
        report.merge(schema_validator.validate("objects/ProductSN.schema.json", sn_obj, path_prefix=f"$.{product_sn_id}"))
        if not report.passed:
            return imported_orders, report

        edges = [
            {
                "relationFamily": "WORK_ORDER_ADOPTS_BOP",
                "source": {"kind": "WorkOrder", "id": wo_id, "revision": wo_rev},
                "target": bop_ref,
            }
        ]
        for std_ref in bundle["standardRefs"]:
            edges.append(
                {
                    "relationFamily": "WORK_ORDER_USES_STANDARD",
                    "source": {"kind": "WorkOrder", "id": wo_id, "revision": wo_rev},
                    "target": std_ref,
                }
            )

        # 同一份样例工单重复导入时按业务幂等处理：同 id + revision 必须先校验核心业务内容一致；
        # 内容一致且规范关系未变化则直接视为已导入；若对象已存在但缺少部分关系边，只补齐缺失关系
        # 且不重复写入 Outbox；同修订号内容发生变化必须拒绝，要求提升 revision 后重新导入。
        existing_wo_row = ledger.conn.execute(
            "SELECT payload_json FROM cdm_objects WHERE kind = 'WorkOrder' AND id = ? AND revision = ?",
            (wo_id, wo_rev),
        ).fetchone()
        if existing_wo_row is not None:
            existing_wo = json.loads(existing_wo_row["payload_json"])
            conflict_fields = _conflict_fields(
                wo_obj, existing_wo, _WORK_ORDER_BUSINESS_FIELDS
            ) if _business_snapshot(wo_obj, _WORK_ORDER_BUSINESS_FIELDS) != _business_snapshot(existing_wo, _WORK_ORDER_BUSINESS_FIELDS) else []
            if conflict_fields:
                report.add_error(
                    E_REV_CONTENT_CONFLICT,
                    f"工单 {wo_id} 修订 {wo_rev} 已存在且业务内容不一致，拒绝静默覆盖；请提升修订号后重新导入",
                    path=f"$.{wo_id}.revision",
                    context={
                        "kind": "WorkOrder",
                        "id": wo_id,
                        "revision": wo_rev,
                        "conflictFields": conflict_fields,
                    },
                )
                return imported_orders, report

            existing_edge_rows = ledger.conn.execute(
                """
                SELECT relation_family, source_kind, source_id, source_revision,
                       target_kind, target_id, target_revision
                FROM canonical_relations
                WHERE source_kind = 'WorkOrder' AND source_id = ? AND source_revision = ?
                """,
                (wo_id, wo_rev),
            ).fetchall()
            existing_edge_keys = {
                (
                    row["relation_family"],
                    row["source_kind"], row["source_id"], row["source_revision"],
                    row["target_kind"], row["target_id"], row["target_revision"],
                )
                for row in existing_edge_rows
            }
            edge_keys = {
                (
                    edge["relationFamily"],
                    edge["source"]["kind"], edge["source"]["id"], edge["source"]["revision"],
                    edge["target"]["kind"], edge["target"]["id"], edge["target"]["revision"],
                )
                for edge in edges
            }
            if edge_keys <= existing_edge_keys:
                imported_orders.append(json.loads(existing_wo_row["payload_json"]))
                continue
            edges = [
                edge for edge in edges
                if (
                    edge["relationFamily"],
                    edge["source"]["kind"], edge["source"]["id"], edge["source"]["revision"],
                    edge["target"]["kind"], edge["target"]["id"], edge["target"]["revision"],
                ) not in existing_edge_keys
            ]

        # 先入账 ProductSN（工单业务内容已在上方按同修订比对；单件对象已存在时不重复 upsert）
        existing_sn_row = ledger.conn.execute(
            "SELECT 1 FROM cdm_objects WHERE kind = 'ProductSN' AND id = ? AND revision = ?",
            (product_sn_id, sn_obj["revision"]),
        ).fetchone()
        if existing_sn_row is None:
            sn_rep = ledger.upsert_cdm_object_and_outbox(obj=sn_obj, actor=actor, action="IMPORT_PRODUCT_SN")
            report.merge(sn_rep)

        outbox_ev = None
        if release_topic and existing_wo_row is None:
            evt_id = f"evt-{uuid.uuid4().hex[:12]}"
            event_payload = {
                "eventType": "WorkOrderReleased",
                "dataOrigin": origin,
                "authorityStatus": auth,
                "workOrder": wo_obj,
                "productSnRefs": [{"kind": "ProductSN", "id": product_sn_id, "revision": "rev-001"}],
                "occurredAt": occurred_at,
                "receivedAt": now_ts,
            }
            report.merge(
                schema_validator.validate("events/WorkOrderReleased.schema.json", event_payload, path_prefix="$.eventPayload")
            )
            outbox_ev = {
                "topic": release_topic,
                "environment": env,
                "eventType": "WorkOrderReleased",
                "publisherId": publisher_id,
                "envelope": {
                    "specversion": "1.0",
                    "id": evt_id,
                    "source": publisher_id,
                    "type": "cdm.uns.business.production.WorkOrderReleased",
                    "datacontenttype": "application/json",
                    "time": occurred_at,
                    "subject": f"WorkOrder/{wo_id}/{wo_rev}",
                    "dataorigin": origin,
                    "authoritystatus": auth,
                    "schemaversion": "0.3.0",
                    "idempotencykey": f"WorkOrderReleased:{wo_id}:{wo_rev}",
                    "environment": env,
                    "sourcesystem": "EXCEL_ADAPTER",
                    "sourcerecordid": wo_obj["sourceRecordId"],
                    "data": event_payload,
                },
            }

        wo_rep = ledger.upsert_cdm_object_and_outbox(
            obj=wo_obj,
            actor=actor,
            action="IMPORT_WORK_ORDER_EXCEL",
            canonical_edges=edges,
            relation_registry=relation_registry,
            outbox_event=outbox_ev,
            site_config=site_config,
        )
        report.merge(wo_rep)
        if wo_rep.passed:
            imported_orders.append(wo_obj)

    return imported_orders, report
