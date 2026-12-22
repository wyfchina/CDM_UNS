"""模拟器 MQTT 事件构造：复用现有 UNS Topic 与 CloudEvents 1.0 信封契约。"""

from __future__ import annotations

import uuid
from typing import Any, Dict, Optional

from simulator.state import utc_now

_EVENT_META = {
    "WorkOrderReleased": {
        "domain": "production", "system": "MES", "publisher": "simulator_mes",
        "subjectKind": "WorkOrder", "payloadKey": "workOrder", "topicSuffix": "business/production/WorkOrderReleased/v1",
        "sourceSystem": "SIM-MES",
    },
    "InspectionCompleted": {
        "domain": "quality", "system": "QMS", "publisher": "simulator_qms",
        "subjectKind": "InspectionRecord", "payloadKey": "inspectionRecord", "topicSuffix": "business/quality/InspectionCompleted/v1",
        "sourceSystem": "SIM-QMS",
    },
    "QualityGateReleased": {
        "domain": "quality", "system": "QMS", "publisher": "simulator_qms",
        "subjectKind": "QualityGateRelease", "payloadKey": "qualityGateRelease", "topicSuffix": "business/quality/QualityGateReleased/v1",
        "sourceSystem": "SIM-QMS",
    },
    "NonconformanceCreated": {
        "domain": "quality", "system": "QMS", "publisher": "simulator_qms",
        "subjectKind": "Nonconformance", "payloadKey": "nonconformance", "topicSuffix": "business/quality/NonconformanceCreated/v1",
        "sourceSystem": "SIM-QMS",
    },
    "MaterialLotDispositionChanged": {
        "domain": "quality", "system": "QMS", "publisher": "simulator_qms",
        "subjectKind": "MaterialLot", "payloadKey": "materialLotDisposition",
        "topicSuffix": "business/quality/MaterialLotDispositionChanged/v1",
        "sourceSystem": "SIM-QMS",
    },
    "MaterialConsumptionRecorded": {
        "domain": "production", "system": "MES", "publisher": "simulator_mes",
        "subjectKind": "MaterialLot", "payloadKey": "materialConsumption",
        "topicSuffix": "business/production/MaterialConsumptionRecorded/v1",
        "sourceSystem": "SIM-MES",
    },
}

SUPPORTED_EVENTS = tuple(_EVENT_META.keys())


def topic_for(event_type: str, prefix: str = "test/uns/factory-a/site-x") -> str:
    meta = _EVENT_META.get(event_type)
    if not meta:
        raise ValueError(f"不支持的事件类型 {event_type!r}")
    return f"{prefix.rstrip('/')}/{meta['topicSuffix']}"


def default_publisher(event_type: str) -> str:
    return _EVENT_META[event_type]["publisher"]


def build_cloud_event(
    event_type: str,
    payload_obj: Dict[str, Any],
    *,
    environment: str = "test",
    publisher_id: Optional[str] = None,
    event_id: Optional[str] = None,
    idempotency_key: Optional[str] = None,
) -> Dict[str, Any]:
    """构造带显式 simulated 来源标记的 CloudEvents 1.0 事件信封。"""
    meta = _EVENT_META.get(event_type)
    if not meta:
        raise ValueError(f"不支持的事件类型 {event_type!r}")
    now = utc_now()
    payload = dict(payload_obj)
    payload.setdefault("source", "simulated")
    payload.setdefault("dataOrigin", "simulation")
    payload.setdefault("authorityStatus", "candidate_not_approved")
    payload.setdefault("sourceSystem", meta["sourceSystem"])
    record_id = str(payload.get("sourceRecordId") or payload.get("id") or payload.get("workOrderId")
                    or payload.get("inspectionId") or payload.get("gateReleaseId") or payload.get("ncrId")
                    or payload.get("lotId") or payload.get("consumptionId") or "sim-record")
    source_version = str(payload.get("sourceVersion") or "1")
    occurred_at = str(payload.get("occurredAt") or now)
    publisher = publisher_id or meta["publisher"]
    event_id = event_id or f"sim-evt-{uuid.uuid4().hex[:16]}"
    idem_key = idempotency_key or f"{event_type}:{record_id}:{source_version}"
    subject_id = str(payload.get("id") or payload.get("workOrderId") or payload.get("inspectionId")
                     or payload.get("gateReleaseId") or payload.get("ncrId") or payload.get("lotId")
                     or payload.get("consumptionId") or record_id)
    return {
        "specversion": "1.0",
        "id": event_id,
        "source": publisher,
        "type": f"cdm.uns.business.{meta['domain']}.{event_type}",
        "datacontenttype": "application/json",
        "time": occurred_at,
        "subject": f"{meta['subjectKind']}/{subject_id}",
        "dataorigin": "simulation",
        "authoritystatus": "candidate_not_approved",
        "schemaversion": "0.3.0",
        "idempotencykey": idem_key,
        "environment": environment,
        "data": {
            "eventType": event_type,
            "source": "simulated",
            "dataOrigin": "simulation",
            "authorityStatus": "candidate_not_approved",
            "sourceSystem": payload["sourceSystem"],
            "sourceRecordId": record_id,
            "sourceVersion": source_version,
            "occurredAt": occurred_at,
            "receivedAt": str(payload.get("receivedAt") or occurred_at),
            meta["payloadKey"]: payload,
        },
    }