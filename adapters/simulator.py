"""试点工位（role-tightening-03）拧紧/氦检漏与 T01–T10 反例模拟器。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
import uuid

from ledger.store import utc_now_rfc3339


def build_tightening_sample(
    *,
    point_id: str = "pt-torque-nm",
    value: float = 32.15,
    unit: str = "N·m",
    sequence_number: int = 1,
    clock_skew_ms: int = 120,
    record_id: str | None = None,
    record_revision: str = "rev-001",
    data_origin: str = "synthetic_demo",
    authority_status: str = "candidate_not_approved",
    schema_version: str = "0.3.0",
) -> dict[str, Any]:
    """构造单次试点工位采样载荷，可配置注入越限超差、T06/T09/T10 反例。"""
    now = datetime.now(timezone.utc)
    occurred = now - timedelta(milliseconds=clock_skew_ms)
    return {
        "roleId": "role-tightening-03",
        "pointId": point_id,
        "value": value,
        "unit": unit,
        "sequenceNumber": sequence_number,
        "workPointCode": "WP-FLANGE-BOLT-01" if point_id == "pt-torque-nm" else "WP-SEAL-PORT-01",
        "cycleId": f"CYC-{sequence_number:04d}",
        "executionId": "exec-202612-0009-op10",
        "executionRevision": "rev-001",
        "recordId": record_id or f"rec-{uuid.uuid4().hex[:8]}",
        "recordRevision": record_revision,
        "dataOrigin": data_origin,
        "authorityStatus": authority_status,
        "schemaVersion": schema_version,
        "occurredAt": occurred.isoformat().replace("+00:00", "Z"),
        "receivedAt": now.isoformat().replace("+00:00", "Z"),
    }


def build_asset_swap_metadata_frame(
    *,
    role_id: str = "role-tightening-03",
    new_asset_id: str = "asset-nutrunner-08",
    new_asset_revision: str = "rev-001",
    metadata_version: str = "meta-20261216-02",
) -> dict[str, Any]:
    """DEC-04 换机演示：Topic 路径保持 role-tightening-03 不变，发布 retained metadata/v1 刷新物理资产映射。"""
    ts = utc_now_rfc3339()
    return {
        "dataClass": "metadata",
        "schemaVersion": "0.3.0",
        "roleRef": {"kind": "ManufacturingRole", "id": role_id, "revision": "rev-001"},
        "physicalAssetRef": {"kind": "PhysicalAsset", "id": new_asset_id, "revision": new_asset_revision},
        "metadataVersion": metadata_version,
        "dataOrigin": "synthetic_demo",
        "authorityStatus": "candidate_not_approved",
        "occurredAt": ts,
        "receivedAt": ts,
        "points": [
            {
                "pointId": "pt-torque-nm",
                "unit": "N·m",
                "dataType": "float",
                "bindingRef": {"kind": "PointBinding", "id": "pb-test-torque-08", "revision": "rev-001"},
            }
        ],
    }
