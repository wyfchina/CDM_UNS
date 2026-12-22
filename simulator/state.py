"""模拟器内存状态：固定样例、重置、幂等、故障档与业务操作语义。"""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
import threading
import time
from typing import Any, Dict, List, Optional, Tuple
import uuid
from datetime import datetime, timezone

DATASET_PATH = Path(__file__).resolve().parent / "sample_dataset_v1.json"

FAULT_TYPES = {
    "TIMEOUT", "TRANSIENT_ERROR", "BUSINESS_REJECT", "AUTH_MISSING",
    "AUTH_EXPIRED", "DUPLICATE_DELIVERY", "DELAY", "RATE_LIMIT",
}

# PC-6 第二场景（物料批次影响分析）模拟器状态机；保持默认样例与首场景接口兼容。
LOT_DISPOSITION_STATUSES = {"AVAILABLE", "HOLD", "BLOCKED", "QUARANTINED", "RELEASED", "SCRAPPED"}
LOT_DISPOSITION_TRANSITIONS = {
    "AVAILABLE": {"HOLD", "BLOCKED", "QUARANTINED", "RELEASED", "SCRAPPED"},
    "HOLD": {"AVAILABLE", "BLOCKED", "QUARANTINED", "RELEASED", "SCRAPPED"},
    "BLOCKED": {"HOLD", "QUARANTINED", "RELEASED", "SCRAPPED"},
    "QUARANTINED": {"AVAILABLE", "HOLD", "BLOCKED", "RELEASED", "SCRAPPED"},
    "RELEASED": {"SCRAPPED"},
    "SCRAPPED": set(),
}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


class SimulatorError(Exception):
    def __init__(self, http_status: int, code: str, message: str, *, retryable: bool = False, details: Optional[Dict[str, Any]] = None) -> None:
        super().__init__(message)
        self.http_status = http_status
        self.code = code
        self.message = message
        self.retryable = retryable
        self.details = details or {}


def _bump(obj: Dict[str, Any], now: str) -> None:
    try:
        value = int(str(obj.get("sourceVersion", "1")))
    except ValueError:
        value = 1
    obj["sourceVersion"] = str(value + 1)
    obj["receivedAt"] = now
    obj["source"] = "simulated"


class SimulatorState:
    """线程安全的内存模拟器状态；所有对象均带 source=simulated 标记。"""

    def __init__(self, dataset_path: Optional[Path | str] = None) -> None:
        path = Path(dataset_path) if dataset_path else DATASET_PATH
        self._dataset = json.loads(path.read_text(encoding="utf-8"))
        self.dataset_version = str(self._dataset.get("datasetVersion", "sim-dataset-v1"))
        self.dataset_sha256 = hashlib.sha256(canonical_json(self._dataset).encode("utf-8")).hexdigest()
        self._lock = threading.RLock()
        self._idempotency: Dict[str, Dict[str, Any]] = {}
        self._faults: List[Dict[str, Any]] = []
        self._change_log: List[Dict[str, Any]] = []
        self._consumed: Dict[str, float] = {}
        self._sequence = 0
        self._reset_count = 0
        self._reset_at = utc_now()
        self._data: Dict[str, Any] = {}
        self._init_runtime_data()

    def _init_runtime_data(self) -> None:
        self._data = copy.deepcopy(self._dataset)
        self._data.setdefault("products", {})
        self._data.setdefault("executions", {})
        self._data.setdefault("consumptions", {})
        self._data.setdefault("asBuiltRelations", {})
        self._data.setdefault("createdInspections", {})
        self._data.setdefault("createdQualityReleases", {})

    def reset(self) -> Dict[str, Any]:
        with self._lock:
            self._idempotency = {}
            self._faults = []
            self._change_log = []
            self._consumed = {}
            self._sequence = 0
            self._reset_count += 1
            self._reset_at = utc_now()
            self._init_runtime_data()
            return {
                "source": "simulated", "reset": True, "datasetVersion": self.dataset_version,
                "datasetSha256": self.dataset_sha256, "resetAt": self._reset_at,
            }

    def _next_sequence(self) -> int:
        self._sequence += 1
        return self._sequence

    def _record_change(self, entity_type: str, entity_id: str, source_version: str, action: str) -> None:
        seq = self._next_sequence()
        self._change_log.append({
            "seq": seq, "entityType": entity_type, "id": entity_id,
            "sourceVersion": source_version, "action": action, "changedAt": utc_now(),
            "source": "simulated",
        })

    # ---- 幂等缓存 ----
    def check_idempotency(self, key: str, operation: str, request_hash: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            existing = self._idempotency.get(key)
            if existing is None:
                return None
            if existing["operation"] != operation or existing["requestHash"] != request_hash:
                raise SimulatorError(409, "E_IDEMPOTENCY_CONFLICT", "同一幂等键已用于不同请求内容")
            return copy.deepcopy(existing["response"])

    def remember_idempotency(self, key: str, operation: str, request_hash: str, response: Dict[str, Any]) -> None:
        with self._lock:
            self._idempotency[key] = {
                "operation": operation, "requestHash": request_hash,
                "response": copy.deepcopy(response), "storedAt": utc_now(),
            }

    # ---- 故障档 ----
    def add_fault_profile(self, profile: Dict[str, Any]) -> Dict[str, Any]:
        profile_id = str(profile.get("profileId") or "").strip()
        if not profile_id:
            raise SimulatorError(400, "E_VALIDATION", "故障档必须提供 profileId")
        fault = profile.get("fault")
        if not isinstance(fault, dict):
            raise SimulatorError(400, "E_VALIDATION", "故障档必须提供 fault 对象")
        fault_type = str(fault.get("type") or "").upper()
        if fault_type not in FAULT_TYPES:
            raise SimulatorError(400, "E_VALIDATION", f"不支持的故障类型 {fault_type!r}")
        remaining = fault.get("remainingCount")
        if remaining is not None:
            try:
                remaining = int(remaining)
            except (TypeError, ValueError):
                raise SimulatorError(400, "E_VALIDATION", "remainingCount 必须为正整数")
            if remaining <= 0:
                raise SimulatorError(400, "E_VALIDATION", "remainingCount 必须为正整数")
        ttl_ms = fault.get("ttlMs")
        if ttl_ms is not None:
            try:
                ttl_ms = int(ttl_ms)
            except (TypeError, ValueError):
                raise SimulatorError(400, "E_VALIDATION", "ttlMs 必须为正整数")
            if ttl_ms <= 0:
                raise SimulatorError(400, "E_VALIDATION", "ttlMs 必须为正整数")
        match = profile.get("match") if isinstance(profile.get("match"), dict) else {}
        stored = {
            "profileId": profile_id,
            "match": {
                "system": match.get("system") or "*",
                "operation": match.get("operation") or "*",
                "requestId": match.get("requestId") or "*",
            },
            "fault": {**fault, "type": fault_type, "remainingCount": remaining, "ttlMs": ttl_ms},
            "createdAt": utc_now(), "_expiresAt": (time.time() + ttl_ms / 1000.0) if ttl_ms else None,
        }
        with self._lock:
            self._faults = [p for p in self._faults if p["profileId"] != profile_id]
            self._faults.append(stored)
            return self._public_fault(stored)

    @staticmethod
    def _public_fault(profile: Dict[str, Any]) -> Dict[str, Any]:
        return {k: copy.deepcopy(v) for k, v in profile.items() if not k.startswith("_")}

    @staticmethod
    def _matches(pattern: Any, value: Optional[str]) -> bool:
        if pattern in (None, "*"):
            return True
        if value is None:
            return False
        return str(pattern).lower() == str(value).lower()

    def consume_fault(self, system: str, operation: str, request_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        now = time.time()
        with self._lock:
            self._faults = [p for p in self._faults if p.get("_expiresAt") is None or p["_expiresAt"] > now]
            for profile in list(self._faults):
                match = profile["match"]
                if not self._matches(match.get("system"), system):
                    continue
                if not self._matches(match.get("operation"), operation):
                    continue
                if match.get("requestId") not in (None, "*") and str(match.get("requestId")) != str(request_id):
                    continue
                fault = copy.deepcopy(profile["fault"])
                fault["profileId"] = profile["profileId"]
                remaining = fault.get("remainingCount")
                if isinstance(remaining, int):
                    remaining -= 1
                    if remaining <= 0:
                        self._faults.remove(profile)
                    else:
                        profile["fault"]["remainingCount"] = remaining
                return fault
            return None

    def list_faults(self) -> List[Dict[str, Any]]:
        now = time.time()
        with self._lock:
            self._faults = [p for p in self._faults if p.get("_expiresAt") is None or p["_expiresAt"] > now]
            return [self._public_fault(p) for p in self._faults]

    def delete_fault(self, profile_id: str) -> bool:
        with self._lock:
            before = len(self._faults)
            self._faults = [p for p in self._faults if p["profileId"] != profile_id]
            return len(self._faults) < before

    # ---- 查询 ----
    def health(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "source": "simulated", "status": "HEALTHY", "service": "cdm-uns-simulator",
                "datasetVersion": self.dataset_version, "datasetSha256": self.dataset_sha256,
                "timestamp": utc_now(),
            }

    def admin_state(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "source": "simulated", "datasetVersion": self.dataset_version,
                "datasetSha256": self.dataset_sha256, "resetCount": self._reset_count,
                "resetAt": self._reset_at, "idempotencyKeyCount": len(self._idempotency),
                "faultProfileCount": len(self.list_faults()), "changeLogCount": len(self._change_log),
                "counts": {
                    "workOrders": len(self._data.get("workOrders", {})),
                    "products": len(self._data.get("products", {})),
                    "materialLots": len(self._data.get("materialLots", {})),
                    "inspections": len(self._data.get("inspections", {})),
                    "nonconformances": len(self._data.get("nonconformances", {})),
                    "qualityReleases": len(self._data.get("qualityReleases", {})),
                    "materialConsumptions": len(self._data.get("consumptions", {})),
                    "asBuiltRelations": len(self._data.get("asBuiltRelations", {})),
                },
            }

    def read_work_orders(self, page: int = 1, page_size: int = 20) -> Dict[str, Any]:
        if page < 1:
            raise SimulatorError(400, "E_VALIDATION", "page 必须大于等于 1")
        if page_size < 1 or page_size > 100:
            raise SimulatorError(400, "E_VALIDATION", "page_size 必须在 1..100 之间")
        with self._lock:
            items = [copy.deepcopy(self._data["workOrders"][k]) for k in sorted(self._data["workOrders"])]
        total = len(items)
        start = (page - 1) * page_size
        page_items = items[start:start + page_size]
        next_page = page + 1 if start + page_size < total else None
        return {"items": page_items, "page": page, "pageSize": page_size, "total": total, "nextPage": next_page}

    def read_work_order(self, work_order_id: str) -> Dict[str, Any]:
        with self._lock:
            item = self._data["workOrders"].get(work_order_id)
            if not item:
                raise SimulatorError(404, "E_NOT_FOUND", f"未找到工单 {work_order_id}")
            return copy.deepcopy(item)

    def read_bop_route(self, route_id: str) -> Dict[str, Any]:
        with self._lock:
            item = self._data.get("bopRoutes", {}).get(route_id)
            if not item:
                raise SimulatorError(404, "E_NOT_FOUND", f"未找到工艺路线 {route_id}")
            return copy.deepcopy(item)

    def read_inspection(self, inspection_id: str) -> Dict[str, Any]:
        with self._lock:
            item = self._data["inspections"].get(inspection_id) or self._data["createdInspections"].get(inspection_id)
            if not item:
                raise SimulatorError(404, "E_NOT_FOUND", f"未找到检验记录 {inspection_id}")
            return copy.deepcopy(item)

    def read_product(self, product_sn_id: str) -> Dict[str, Any]:
        with self._lock:
            item = self._data.get("products", {}).get(product_sn_id)
            if not item:
                raise SimulatorError(404, "E_NOT_FOUND", f"未找到产品 {product_sn_id}")
            return copy.deepcopy(item)

    def read_material_lot(self, material_lot_id: str) -> Dict[str, Any]:
        with self._lock:
            item = self._data.get("materialLots", {}).get(material_lot_id)
            if not item:
                raise SimulatorError(404, "E_NOT_FOUND", f"未找到物料批次 {material_lot_id}")
            return copy.deepcopy(item)

    def read_operation_definition(self, operation_def_id: str) -> Dict[str, Any]:
        with self._lock:
            item = self._data.get("operationDefinitions", {}).get(operation_def_id)
            if not item:
                raise SimulatorError(404, "E_NOT_FOUND", f"未找到工序定义 {operation_def_id}")
            return copy.deepcopy(item)

    def read_material_consumptions(self, material_lot_id: Optional[str] = None,
                                   product_sn_id: Optional[str] = None) -> Dict[str, Any]:
        """按物料批次/产品返回 MES 物料消耗记录（PC-6 批次影响分析样例）。"""
        with self._lock:
            items = []
            for key in sorted(self._data.get("consumptions", {})):
                item = self._data["consumptions"][key]
                if material_lot_id and item.get("materialLotId") != material_lot_id:
                    continue
                if product_sn_id and item.get("productSnId") != product_sn_id:
                    continue
                items.append(copy.deepcopy(item))
            return {"items": items, "total": len(items)}

    def read_as_built_relations(self, material_lot_id: Optional[str] = None,
                                product_sn_id: Optional[str] = None) -> Dict[str, Any]:
        with self._lock:
            items = []
            for key in sorted(self._data.get("asBuiltRelations", {})):
                item = self._data["asBuiltRelations"][key]
                if product_sn_id and item.get("productSnId") != product_sn_id:
                    continue
                if material_lot_id:
                    consumed_ids = {
                        ((entry.get("materialLotRef") or {}).get("id") if isinstance(entry, dict) else None)
                        or (entry.get("materialLotId") if isinstance(entry, dict) else None)
                        for entry in item.get("consumedMaterialLots", [])
                    }
                    if material_lot_id not in consumed_ids:
                        continue
                items.append(copy.deepcopy(item))
            return {"items": items, "total": len(items)}

    def read_quality_release(self, gate_release_id: str) -> Dict[str, Any]:
        with self._lock:
            item = self._data.get("qualityReleases", {}).get(gate_release_id) or self._data.get("createdQualityReleases", {}).get(gate_release_id)
            if not item:
                raise SimulatorError(404, "E_NOT_FOUND", f"未找到质量放行记录 {gate_release_id}")
            return copy.deepcopy(item)

    def read_process_parameter(self, record_id: str) -> Dict[str, Any]:
        with self._lock:
            item = self._data.get("parameters", {}).get(record_id)
            if not item:
                raise SimulatorError(404, "E_NOT_FOUND", f"未找到过程参数记录 {record_id}")
            return copy.deepcopy(item)

    def incremental_work_orders(self, cursor: Optional[str], page_size: int = 50) -> Dict[str, Any]:
        if page_size < 1 or page_size > 100:
            raise SimulatorError(400, "E_VALIDATION", "page_size 必须在 1..100 之间")
        start = 0
        if cursor not in (None, ""):
            try:
                start = int(str(cursor))
            except ValueError:
                raise SimulatorError(400, "E_VALIDATION", f"非法 cursor {cursor!r}")
            if start < 0:
                raise SimulatorError(400, "E_VALIDATION", "cursor 不能为负数")
        with self._lock:
            pending = [c for c in self._change_log if c["seq"] > start]
            page = pending[:page_size]
            has_more = len(pending) > page_size
            next_cursor = str(page[-1]["seq"]) if page else str(start)
            return {"items": copy.deepcopy(page), "nextCursor": next_cursor, "hasMore": has_more}

    # ---- 写入/业务动作 ----
    def adopt_work_order(self, work_order_id: str, actor: str) -> Dict[str, Any]:
        with self._lock:
            item = self._data["workOrders"].get(work_order_id)
            if not item:
                raise SimulatorError(404, "E_NOT_FOUND", f"未找到工单 {work_order_id}")
            if item.get("orderStatus") != "RELEASED":
                raise SimulatorError(409, "E_BUSINESS_REJECTED", f"工单 {work_order_id} 当前状态为 {item.get('orderStatus')}，不允许接收")
            now = utc_now()
            item = copy.deepcopy(item)
            item["orderStatus"] = "IN_PROGRESS"
            item["receivedBy"] = actor or "sim-operator"
            item["receivedAt"] = now
            _bump(item, now)
            self._data["workOrders"][work_order_id] = item
            self._record_change("WorkOrder", work_order_id, str(item["sourceVersion"]), "write-adopt-work-order")
            return copy.deepcopy(item)

    def confirm_product(self, product_sn_id: str, work_order_id: str, actor: str) -> Dict[str, Any]:
        with self._lock:
            wo = self._data["workOrders"].get(work_order_id)
            if not wo:
                raise SimulatorError(404, "E_NOT_FOUND", f"未找到工单 {work_order_id}")
            if wo.get("orderStatus") != "IN_PROGRESS":
                raise SimulatorError(409, "E_BUSINESS_REJECTED", f"工单 {work_order_id} 尚未接收，不能确认产品")
            existing = self._data["products"].get(product_sn_id)
            if existing:
                if existing.get("workOrderId") != work_order_id:
                    raise SimulatorError(409, "E_BUSINESS_REJECTED", f"产品 {product_sn_id} 已归属其他工单")
                return copy.deepcopy(existing)
            now = utc_now()
            product = {
                "kind": "ProductSN", "id": product_sn_id, "productSnId": product_sn_id, "revision": "rev-001",
                "productCode": wo.get("productCode", "UNKNOWN"), "workOrderId": work_order_id, "workOrderRef": work_order_id,
                "lifecycleState": "IN_PROCESS", "confirmedBy": actor or "sim-operator", "confirmedAt": now,
                "source": "simulated", "dataOrigin": "simulation", "authorityStatus": "candidate_not_approved",
                "sourceSystem": "SIM-MES", "sourceRecordId": product_sn_id, "sourceVersion": "1",
                "occurredAt": now, "receivedAt": now,
            }
            self._data["products"][product_sn_id] = product
            self._record_change("ProductSN", product_sn_id, "1", "write-confirm-product")
            return copy.deepcopy(product)

    def start_operation(self, execution_code: str, product_sn_id: str, role_id: str, operation_def_id: str, actor: str) -> Dict[str, Any]:
        with self._lock:
            if execution_code in self._data["executions"]:
                raise SimulatorError(409, "E_BUSINESS_REJECTED", f"执行编号 {execution_code} 已存在")
            product = self._data["products"].get(product_sn_id)
            if not product:
                raise SimulatorError(404, "E_NOT_FOUND", f"未找到已确认产品 {product_sn_id}")
            operation_def = self._data.get("operationDefinitions", {}).get(operation_def_id)
            if not operation_def:
                raise SimulatorError(409, "E_BUSINESS_REJECTED", f"未定义工序 {operation_def_id}")
            role_ids = {r.get("id") for r in self._data.get("manufacturingRoles", [])}
            if role_id not in role_ids:
                raise SimulatorError(409, "E_BUSINESS_REJECTED", f"未定义制造角色 {role_id}")
            for other in self._data["executions"].values():
                if other.get("productSnId") == product_sn_id and other.get("executionState") == "RUNNING":
                    raise SimulatorError(409, "E_BUSINESS_REJECTED", f"产品 {product_sn_id} 已有进行中的工序执行")
            now = utc_now()
            execution = {
                "kind": "OperationExecution", "id": execution_code, "executionCode": execution_code, "revision": "rev-001",
                "productSnId": product_sn_id, "workOrderId": product.get("workOrderId"), "roleId": role_id,
                "operationDefId": operation_def_id, "workPointCode": operation_def.get("workPointCode"),
                "executionState": "RUNNING", "startedBy": actor or "sim-operator", "startedAt": now,
                "source": "simulated", "dataOrigin": "simulation", "authorityStatus": "candidate_not_approved",
                "sourceSystem": "SIM-MES", "sourceRecordId": execution_code, "sourceVersion": "1",
                "occurredAt": now, "receivedAt": now,
            }
            self._data["executions"][execution_code] = execution
            self._record_change("OperationExecution", execution_code, "1", "write-start-operation")
            return copy.deepcopy(execution)

    def consume_material(self, product_sn_id: str, material_lot_id: str, quantity: float, work_point_code: str,
                         unit_of_measure: Optional[str], actor: str) -> Dict[str, Any]:
        if quantity is None or float(quantity) <= 0:
            raise SimulatorError(400, "E_VALIDATION", "quantity 必须大于 0")
        with self._lock:
            product = self._data["products"].get(product_sn_id)
            if not product:
                raise SimulatorError(404, "E_NOT_FOUND", f"未找到已确认产品 {product_sn_id}")
            lot = self._data["materialLots"].get(material_lot_id)
            if not lot:
                raise SimulatorError(404, "E_NOT_FOUND", f"未找到物料批次 {material_lot_id}")
            if lot.get("lotStatus") != "AVAILABLE":
                raise SimulatorError(409, "E_BUSINESS_REJECTED", f"物料批次状态 {lot.get('lotStatus')} 不允许消耗")
            lot_unit = str(lot.get("unitOfMeasure", "EA"))
            if unit_of_measure and unit_of_measure != lot_unit:
                raise SimulatorError(409, "E_BUSINESS_REJECTED", f"请求单位 {unit_of_measure} 与批次单位 {lot_unit} 不一致")
            consumed_before = self._consumed.get(material_lot_id, 0.0)
            remaining = float(lot.get("quantity", 0)) - consumed_before
            if float(quantity) > remaining + 1e-9:
                raise SimulatorError(409, "E_BUSINESS_REJECTED", f"物料批次可用余量 {remaining} 不足")
            self._consumed[material_lot_id] = consumed_before + float(quantity)
            now = utc_now()
            lot = copy.deepcopy(lot)
            _bump(lot, now)
            self._data["materialLots"][material_lot_id] = lot
            seq = self._next_sequence()
            consumption_id = f"mc-sim-{seq:04d}"
            record = {
                "kind": "MaterialConsumption", "id": consumption_id, "consumptionId": consumption_id,
                "productSnId": product_sn_id, "workOrderId": product.get("workOrderId"), "materialLotId": material_lot_id,
                "consumedQuantity": float(quantity), "unitOfMeasure": lot_unit, "workPointCode": work_point_code,
                "remainingQuantity": remaining - float(quantity), "actor": actor or "sim-operator", "occurredAt": now,
                "source": "simulated", "dataOrigin": "simulation", "authorityStatus": "candidate_not_approved",
                "sourceSystem": "SIM-MES", "sourceRecordId": consumption_id, "sourceVersion": "1",
            }
            self._data["consumptions"][consumption_id] = record
            self._record_change("MaterialConsumption", consumption_id, "1", "write-consume-material")
            return copy.deepcopy(record)

    def request_inspection(self, body: Dict[str, Any]) -> Dict[str, Any]:
        inspection_id = str(body.get("inspectionId") or "").strip()
        if not inspection_id:
            raise SimulatorError(400, "E_VALIDATION", "inspectionId 不能为空")
        result = str(body.get("inspectionResult") or "").upper()
        if result not in ("PASS", "FAIL", "CONDITIONAL"):
            raise SimulatorError(400, "E_VALIDATION", f"非法检验结果 {body.get('inspectionResult')!r}")
        with self._lock:
            execution_id = body.get("executionId")
            product_sn_id = body.get("productSnId")
            if execution_id not in self._data["executions"]:
                raise SimulatorError(404, "E_NOT_FOUND", f"未找到工序执行 {execution_id}")
            product = self._data["products"].get(product_sn_id)
            if not product:
                raise SimulatorError(404, "E_NOT_FOUND", f"未找到产品 {product_sn_id}")
            if inspection_id in self._data["inspections"] or inspection_id in self._data["createdInspections"]:
                raise SimulatorError(409, "E_BUSINESS_REJECTED", f"检验编号 {inspection_id} 已存在")
            now = utc_now()
            record = {
                "kind": "InspectionRecord", "id": inspection_id, "inspectionId": inspection_id, "revision": "rev-001",
                "inspectionType": body.get("inspectionType") or "IN_PROCESS",
                "executionId": execution_id, "executionRef": {"kind": "OperationExecution", "id": execution_id, "revision": "rev-001"},
                "productSnId": product_sn_id, "productSnRef": {"kind": "ProductSN", "id": product_sn_id, "revision": "rev-001"},
                "inspectorId": body.get("inspectorId") or "sim-inspector", "inspectionResult": result,
                "summaryNote": body.get("summaryNote") or "", "occurredAt": now,
                "source": "simulated", "dataOrigin": "simulation", "authorityStatus": "candidate_not_approved",
                "sourceSystem": "SIM-QMS", "sourceRecordId": inspection_id, "sourceVersion": "1", "receivedAt": now,
            }
            self._data["createdInspections"][inspection_id] = record
            self._record_change("InspectionRecord", inspection_id, "1", "write-request-inspection")
            return copy.deepcopy(record)

    def write_quality_release(self, body: Dict[str, Any]) -> Dict[str, Any]:
        gate_code = str(body.get("gateCode") or "").strip()
        if not gate_code:
            raise SimulatorError(400, "E_VALIDATION", "gateCode 不能为空")
        product_sn_id = body.get("productSnId")
        with self._lock:
            if product_sn_id not in self._data["products"]:
                raise SimulatorError(404, "E_NOT_FOUND", f"未找到已确认产品 {product_sn_id}")
            now = utc_now()
            seq = self._next_sequence()
            gate_id = f"gate-sim-{seq:04d}"
            record = {
                "kind": "QualityGateRelease", "id": gate_id, "gateReleaseId": gate_id, "revision": "rev-001",
                "gateCode": gate_code, "productSnId": product_sn_id,
                "decision": "RELEASED", "approverId": body.get("approverId") or "qa-lead-wang",
                "publisherId": body.get("publisherId") or "simulator_qms",
                "evidenceRefs": body.get("evidenceRefs") or [], "asBuiltRelationIds": [f"ab-sim-{seq:04d}"],
                "occurredAt": now,
                "source": "simulated", "dataOrigin": "simulation", "authorityStatus": "candidate_not_approved",
                "sourceSystem": "SIM-QMS", "sourceRecordId": gate_id, "sourceVersion": "1", "receivedAt": now,
            }
            self._data["createdQualityReleases"][gate_id] = record
            self._record_change("QualityGateRelease", gate_id, "1", "write-quality-release")
            return copy.deepcopy(record)

    def dispose_nonconformance(self, ncr_id: str, body: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            item = self._data["nonconformances"].get(ncr_id)
            if not item:
                raise SimulatorError(404, "E_NOT_FOUND", f"未找到不合格记录 {ncr_id}")
            now = utc_now()
            item = copy.deepcopy(item)
            item["ncrStatus"] = body.get("ncrStatus") or "CLOSED"
            item["disposition"] = body.get("disposition") or item.get("disposition", "")
            item["summaryNote"] = body.get("summaryNote") or item.get("summaryNote", "")
            _bump(item, now)
            self._data["nonconformances"][ncr_id] = item
            self._record_change("Nonconformance", ncr_id, str(item["sourceVersion"]), "write-dispose-ncr")
            return copy.deepcopy(item)

    def change_material_lot_disposition(self, material_lot_id: str, body: Dict[str, Any]) -> Dict[str, Any]:
        """QMS 批次隔离/放行/报废处置写入；遵循批次状态机并保留来源版本。"""
        to_status = str(body.get("toStatus") or body.get("lotStatus") or "").strip().upper()
        if to_status not in LOT_DISPOSITION_STATUSES:
            raise SimulatorError(400, "E_VALIDATION", f"非法批次处置状态 {to_status!r}")
        with self._lock:
            lot = self._data.get("materialLots", {}).get(material_lot_id)
            if not lot:
                raise SimulatorError(404, "E_NOT_FOUND", f"未找到物料批次 {material_lot_id}")
            current = str(lot.get("dispositionStatus") or lot.get("lotStatus") or "AVAILABLE").upper()
            allowed = LOT_DISPOSITION_TRANSITIONS.get(current, set())
            if to_status not in allowed:
                raise SimulatorError(409, "E_BUSINESS_REJECTED",
                                     f"物料批次状态不允许从 {current} 变更为 {to_status}")
            now = utc_now()
            seq = self._next_sequence()
            disposition_id = f"disp-sim-{seq:04d}"
            updated = copy.deepcopy(lot)
            updated["dispositionStatus"] = to_status
            # 兼容首场景 MaterialLot 枚举：隔离/阻塞/报废映射为 QUARANTINED，放行/可用保持 AVAILABLE
            if to_status in ("HOLD", "BLOCKED", "SCRAPPED"):
                updated["lotStatus"] = "QUARANTINED"
            elif to_status in ("AVAILABLE", "RELEASED"):
                updated["lotStatus"] = "AVAILABLE"
            else:
                updated["lotStatus"] = "QUARANTINED"
            _bump(updated, now)
            self._data["materialLots"][material_lot_id] = updated
            record = {
                "kind": "MaterialLotDisposition", "id": disposition_id, "dispositionId": disposition_id,
                "lotId": material_lot_id, "materialLotId": material_lot_id,
                "previousStatus": current, "toStatus": to_status, "lotStatus": updated["lotStatus"],
                "reason": str(body.get("reason") or ""), "actor": str(body.get("actor") or "qa-lot-controller"),
                "occurredAt": now, "source": "simulated", "dataOrigin": "simulation",
                "authorityStatus": "candidate_not_approved", "sourceSystem": "SIM-QMS",
                "sourceRecordId": disposition_id, "sourceVersion": str(updated.get("sourceVersion") or "1"),
            }
            self._record_change("MaterialLotDisposition", disposition_id, record["sourceVersion"],
                                "write-material-lot-disposition")
            return copy.deepcopy(record)

    def current_work_order(self, work_order_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            item = self._data["workOrders"].get(work_order_id)
            return copy.deepcopy(item) if item else None

    def sample_for_event(self, event_type: str) -> Dict[str, Any]:
        with self._lock:
            if event_type == "WorkOrderReleased":
                return copy.deepcopy(self._data["workOrders"]["wo-sim-2026-001"])
            if event_type == "InspectionCompleted":
                return copy.deepcopy(self._data["inspections"]["insp-sim-seed-001"])
            if event_type == "QualityGateReleased":
                return copy.deepcopy(self._data["qualityReleases"]["gate-sim-seed-001"])
            if event_type == "NonconformanceCreated":
                return copy.deepcopy(self._data["nonconformances"]["ncr-sim-001"])
            if event_type == "MaterialLotDispositionChanged":
                lot = next(iter(self._data.get("materialLots", {}).values()), None)
                if lot is None:
                    raise SimulatorError(400, "E_VALIDATION", "样例数据中没有物料批次")
                lot_id = lot.get("id") or lot.get("materialLotId")
                return {
                    "kind": "MaterialLotDisposition", "id": "disp-sample-001", "dispositionId": "disp-sample-001",
                    "lotId": lot_id, "materialLotId": lot_id, "previousStatus": "AVAILABLE",
                    "toStatus": "QUARANTINED", "lotStatus": "QUARANTINED",
                    "reason": "模拟器样例质量隔离", "actor": "qa-lot-controller", "occurredAt": utc_now(),
                    "source": "simulated", "dataOrigin": "simulation", "authorityStatus": "candidate_not_approved",
                    "sourceSystem": "SIM-QMS", "sourceRecordId": "disp-sample-001", "sourceVersion": "1",
                }
            if event_type == "MaterialConsumptionRecorded":
                consumption = next(iter(self._data.get("consumptions", {}).values()), None)
                if consumption is None:
                    raise SimulatorError(400, "E_VALIDATION", "样例数据中没有物料消耗记录")
                return copy.deepcopy(consumption)
        raise SimulatorError(400, "E_VALIDATION", f"不支持的事件类型 {event_type!r}")