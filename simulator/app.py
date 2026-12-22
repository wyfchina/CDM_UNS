"""独立模拟器 FastAPI 服务（契约 v1）。

本地运行：
  uvicorn simulator.app:app --host 0.0.0.0 --port 8080
容器运行：见 docker-compose.yml 的 simulator 服务。
"""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import os
import time
from typing import Any, Callable, Dict, List, Optional
import uuid

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from simulator.events import SUPPORTED_EVENTS, build_cloud_event, default_publisher, topic_for
from simulator.mqtt_publisher import MqttPublisher
from simulator.state import SimulatorError, SimulatorState, canonical_json, utc_now


@dataclass
class SimulatorSettings:
    api_keys: set = field(default_factory=lambda: {"sim-dev-key", "dev"})
    expired_keys: set = field(default_factory=lambda: {"expired-key"})
    environment: str = "test"
    topic_prefix: str = "test/uns/factory-a/site-x"
    mqtt_enabled: bool = False
    mqtt_host: str = "localhost"
    mqtt_port: int = 1883
    mqtt_username: str = "simulator_mes"
    mqtt_password: str = "dev"
    mqtt_timeout_sec: float = 3.0
    dataset_path: Optional[str] = None

    @classmethod
    def from_env(cls) -> "SimulatorSettings":
        def _set(name: str, default: str) -> set:
            raw = os.environ.get(name, default)
            return {x.strip() for x in raw.split(",") if x.strip()}

        return cls(
            api_keys=_set("SIMULATOR_API_KEYS", "sim-dev-key,dev"),
            expired_keys=_set("SIMULATOR_EXPIRED_KEYS", "expired-key"),
            environment=os.environ.get("SIMULATOR_ENVIRONMENT", "test"),
            topic_prefix=os.environ.get("SIMULATOR_TOPIC_PREFIX", "test/uns/factory-a/site-x"),
            mqtt_enabled=os.environ.get("SIMULATOR_MQTT_ENABLED", "false").strip().lower() in ("1", "true", "yes", "on"),
            mqtt_host=os.environ.get("SIMULATOR_MQTT_HOST", "localhost"),
            mqtt_port=int(os.environ.get("SIMULATOR_MQTT_PORT", "1883")),
            mqtt_username=os.environ.get("SIMULATOR_MQTT_USERNAME", "simulator_mes"),
            mqtt_password=os.environ.get("SIMULATOR_MQTT_PASSWORD", "dev"),
            mqtt_timeout_sec=float(os.environ.get("SIMULATOR_MQTT_TIMEOUT_SEC", "3.0")),
            dataset_path=(os.environ.get("SIMULATOR_DATASET_PATH") or "").strip() or None,
        )


def _request_id(request: Request) -> str:
    return request.headers.get("X-Request-Id") or f"req-{uuid.uuid4().hex[:12]}"


def _auth_key(request: Request) -> Optional[str]:
    header = request.headers.get("Authorization") or ""
    if header.lower().startswith("bearer "):
        return header[7:].strip() or None
    api_key = request.headers.get("X-Simulator-Api-Key")
    return api_key.strip() if api_key else None


def _derive_meta(data: Any, system: str) -> Dict[str, Any]:
    now = utc_now()
    if isinstance(data, dict) and not isinstance(data.get("items"), list):
        return {
            "sourceSystem": data.get("sourceSystem") or f"SIM-{system}",
            "sourceRecordId": data.get("sourceRecordId") or data.get("id") or data.get("workOrderId"),
            "sourceVersion": str(data.get("sourceVersion") or "1"),
            "occurredAt": data.get("occurredAt") or now,
            "receivedAt": now,
        }
    return {"sourceSystem": f"SIM-{system}", "fetchedAt": now}


def _success_envelope(*, operation: str, system: str, request_id: str, data: Any, meta: Optional[Dict[str, Any]] = None,
                      replayed: bool = False) -> Dict[str, Any]:
    return {
        "source": "simulated", "system": system, "operation": operation, "requestId": request_id,
        "status": "SUCCEEDED", "replayed": replayed, "data": data,
        "meta": meta if meta is not None else _derive_meta(data, system), "error": None,
    }


def _error_envelope(*, operation: str, system: str, request_id: str, code: str, message: str,
                    retryable: bool = False, details: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    return {
        "source": "simulated", "system": system, "operation": operation, "requestId": request_id,
        "status": "REJECTED" if code not in ("E_TIMEOUT", "E_TRANSIENT") else "FAILED",
        "replayed": False, "data": None,
        "meta": {"sourceSystem": f"SIM-{system}", "occurredAt": utc_now(), "receivedAt": utc_now()},
        "error": {"code": code, "message": message, "retryable": retryable, "details": details or {}},
    }


def create_simulator_app(settings: Optional[SimulatorSettings] = None, state: Optional[SimulatorState] = None,
                         publisher: Optional[MqttPublisher] = None) -> FastAPI:
    settings = settings or SimulatorSettings.from_env()
    state = state or SimulatorState(dataset_path=settings.dataset_path)
    publisher = publisher or MqttPublisher(
        host=settings.mqtt_host, port=settings.mqtt_port, username=settings.mqtt_username,
        password=settings.mqtt_password, timeout_sec=settings.mqtt_timeout_sec, enabled=settings.mqtt_enabled,
    )
    app = FastAPI(title="CDM/UNS Simulator", version="1.0.0")
    app.state.simulator_settings = settings
    app.state.simulator_state = state
    app.state.simulator_publisher = publisher

    def _json(status_code: int, content: Dict[str, Any], headers: Optional[Dict[str, str]] = None) -> JSONResponse:
        return JSONResponse(status_code=status_code, content=content, headers=headers or {})

    def _authenticate(request: Request) -> None:
        key = _auth_key(request)
        if not key:
            raise SimulatorError(401, "E_AUTH_MISSING", "缺少模拟器凭据")
        if key in settings.expired_keys:
            raise SimulatorError(401, "E_AUTH_EXPIRED", "模拟器凭据已过期")
        if key not in settings.api_keys:
            raise SimulatorError(401, "E_AUTH_EXPIRED", "模拟器凭据无效或已失效")

    def _fault_headers(fault: Dict[str, Any]) -> Dict[str, str]:
        return {
            "X-Simulator-Fault-Profile": str(fault.get("profileId", "")),
            "X-Simulator-Fault-Type": str(fault.get("type", "")),
        }

    def _fault_exception(fault: Dict[str, Any]) -> Optional[SimulatorError]:
        ftype = fault.get("type")
        message = fault.get("message") or f"模拟器故障注入：{ftype}"
        if ftype == "AUTH_MISSING":
            return SimulatorError(401, "E_AUTH_MISSING", message)
        if ftype == "AUTH_EXPIRED":
            return SimulatorError(401, "E_AUTH_EXPIRED", message)
        if ftype == "BUSINESS_REJECT":
            return SimulatorError(409, "E_BUSINESS_REJECTED", message)
        if ftype == "TRANSIENT_ERROR":
            return SimulatorError(int(fault.get("httpStatus") or 503), fault.get("errorCode") or "E_TRANSIENT", message, retryable=True)
        if ftype == "RATE_LIMIT":
            return SimulatorError(429, "E_TRANSIENT", message, retryable=True)
        if ftype == "TIMEOUT":
            delay_ms = fault.get("delayMs")
            if delay_ms:
                time.sleep(float(delay_ms) / 1000.0)
            return SimulatorError(int(fault.get("httpStatus") or 504), fault.get("errorCode") or "E_TIMEOUT", message, retryable=False)
        if ftype == "DELAY":
            delay_ms = fault.get("delayMs")
            if delay_ms:
                time.sleep(float(delay_ms) / 1000.0)
            return None
        return None

    def _apply_fault(system: str, operation: str, request_id: str) -> tuple:
        fault = state.consume_fault(system, operation, request_id)
        if not fault:
            return None, {}
        headers = _fault_headers(fault)
        return fault, headers

    def _run_read(request: Request, operation: str, system: str, callback: Callable[[], Any]) -> JSONResponse:
        request_id = _request_id(request)
        headers: Dict[str, str] = {}
        try:
            _authenticate(request)
            fault, headers = _apply_fault(system, operation, request_id)
            if fault:
                exc = _fault_exception(fault)
                if exc is not None:
                    return _json(exc.http_status, _error_envelope(
                        operation=operation, system=system, request_id=request_id, code=exc.code,
                        message=exc.message, retryable=exc.retryable, details={"faultProfileId": fault.get("profileId")},
                    ), headers)
            data = callback()
            return _json(200, _success_envelope(operation=operation, system=system, request_id=request_id, data=data), headers)
        except SimulatorError as exc:
            return _json(exc.http_status, _error_envelope(
                operation=operation, system=system, request_id=request_id, code=exc.code,
                message=exc.message, retryable=exc.retryable, details=exc.details,
            ), headers)

    def _publish_result(event_type: str, envelope: Dict[str, Any], topic: str, *, duplicate: bool = False,
                        request_id: Optional[str] = None) -> tuple:
        fault, headers = _apply_fault("MQTT", "publish", request_id or "")
        username = "simulator_qms" if default_publisher(event_type) == "simulator_qms" else "simulator_mes"
        if fault:
            ftype = fault.get("type")
            if ftype == "DUPLICATE_DELIVERY":
                duplicate = True
            elif ftype in ("DELAY",):
                if fault.get("delayMs"):
                    time.sleep(float(fault["delayMs"]) / 1000.0)
            elif ftype in ("TIMEOUT", "TRANSIENT_ERROR", "BUSINESS_REJECT", "AUTH_MISSING", "AUTH_EXPIRED", "RATE_LIMIT"):
                exc = _fault_exception(fault)
                return {"published": False, "topic": topic, "event": envelope, "attempts": [],
                        "duplicate": duplicate, "faultProfileId": fault.get("profileId")}, headers, exc
        attempts = [publisher.publish(topic, envelope, username=username)]
        if duplicate:
            attempts.append(publisher.publish(topic, envelope, username=username))
        result = {
            "published": any(a.get("published") for a in attempts), "topic": topic, "event": envelope,
            "attempts": attempts, "duplicate": duplicate, "faultProfileId": fault.get("profileId") if fault else None,
        }
        return result, headers, None

    def _run_write(request: Request, operation: str, system: str, body: Dict[str, Any],
                   callback: Callable[[], Any], *, event_type: Optional[str] = None) -> JSONResponse:
        request_id = _request_id(request)
        headers: Dict[str, str] = {}
        try:
            _authenticate(request)
            header_key = request.headers.get("Idempotency-Key")
            body_key = body.get("idempotencyKey")
            if header_key and body_key and header_key != body_key:
                raise SimulatorError(400, "E_VALIDATION", "Idempotency-Key 请求头与请求体 idempotencyKey 不一致")
            key = header_key or body_key
            if not isinstance(key, str) or not key.strip():
                raise SimulatorError(400, "E_VALIDATION", "写操作必须提供非空幂等键（Idempotency-Key 或 body.idempotencyKey）")
            key = key.strip()
            hash_body = {k: v for k, v in body.items() if k != "idempotencyKey"}
            request_hash = hashlib.sha256(canonical_json({"operation": operation, "body": hash_body}).encode("utf-8")).hexdigest()
            cached = state.check_idempotency(key, operation, request_hash)
            if cached is not None:
                return _json(200, _success_envelope(
                    operation=operation, system=cached.get("system", system), request_id=cached.get("requestId", request_id),
                    data=cached.get("data"), meta=cached.get("meta"), replayed=True,
                ))
            fault, headers = _apply_fault(system, operation, request_id)
            if fault:
                exc = _fault_exception(fault)
                if exc is not None:
                    return _json(exc.http_status, _error_envelope(
                        operation=operation, system=system, request_id=request_id, code=exc.code,
                        message=exc.message, retryable=exc.retryable, details={"faultProfileId": fault.get("profileId")},
                    ), headers)
            data = callback()
            meta = _derive_meta(data, system)
            if event_type:
                envelope = build_cloud_event(event_type, data, environment=settings.environment, publisher_id=default_publisher(event_type))
                topic = topic_for(event_type, settings.topic_prefix)
                mqtt_result, mqtt_headers, mqtt_exc = _publish_result(event_type, envelope, topic, request_id=request_id)
                headers.update(mqtt_headers)
                meta["mqtt"] = {k: mqtt_result.get(k) for k in ("published", "topic", "duplicate", "faultProfileId")}
                meta["mqtt"]["eventId"] = envelope.get("id")
                if mqtt_exc is not None:
                    meta["mqtt"]["blockedByFault"] = mqtt_exc.code
            stored = {"data": data, "meta": meta, "requestId": request_id, "system": system}
            state.remember_idempotency(key, operation, request_hash, stored)
            return _json(200, _success_envelope(
                operation=operation, system=system, request_id=request_id, data=data, meta=meta, replayed=False,
            ), headers)
        except SimulatorError as exc:
            return _json(exc.http_status, _error_envelope(
                operation=operation, system=system, request_id=request_id, code=exc.code,
                message=exc.message, retryable=exc.retryable, details=exc.details,
            ), headers)

    # ---- 健康 ----
    @app.get("/sim/v1/health")
    def health(request: Request) -> JSONResponse:
        request_id = _request_id(request)
        return _json(200, _success_envelope(operation="read-health", system="SIMULATOR", request_id=request_id, data=state.health()))

    # ---- REST 读取 ----
    @app.get("/sim/v1/erp/work-orders")
    def read_work_orders(request: Request, page: str = "1", page_size: str = "20") -> JSONResponse:
        def callback() -> Dict[str, Any]:
            try:
                page_num = int(page)
                size_num = int(page_size)
            except ValueError:
                raise SimulatorError(400, "E_VALIDATION", "page 与 page_size 必须为整数")
            return state.read_work_orders(page_num, size_num)
        return _run_read(request, "read-work-orders", "ERP", callback)

    @app.get("/sim/v1/erp/work-orders/changes")
    def incremental_work_orders(request: Request, cursor: Optional[str] = None, page_size: str = "50") -> JSONResponse:
        def callback() -> Dict[str, Any]:
            try:
                size_num = int(page_size)
            except ValueError:
                raise SimulatorError(400, "E_VALIDATION", "page_size 必须为整数")
            return state.incremental_work_orders(cursor, size_num)
        return _run_read(request, "incremental-work-orders", "ERP", callback)

    @app.get("/sim/v1/mes/work-orders/{work_order_id}")
    def read_work_order(work_order_id: str, request: Request) -> JSONResponse:
        return _run_read(request, "read-work-order", "MES", lambda: state.read_work_order(work_order_id))

    @app.get("/sim/v1/plm/bop-routes/{route_id}")
    def read_bop_route(route_id: str, request: Request) -> JSONResponse:
        return _run_read(request, "read-bop-route", "PLM", lambda: state.read_bop_route(route_id))

    @app.get("/sim/v1/plm/operation-definitions/{operation_def_id}")
    def read_operation_definition(operation_def_id: str, request: Request) -> JSONResponse:
        return _run_read(request, "read-operation-definition", "PLM", lambda: state.read_operation_definition(operation_def_id))

    @app.get("/sim/v1/qms/inspections/{inspection_id}")
    def read_inspection(inspection_id: str, request: Request) -> JSONResponse:
        return _run_read(request, "read-inspection", "QMS", lambda: state.read_inspection(inspection_id))

    @app.get("/sim/v1/mes/product-units/{product_sn_id}")
    def read_product(product_sn_id: str, request: Request) -> JSONResponse:
        return _run_read(request, "read-product", "MES", lambda: state.read_product(product_sn_id))

    @app.get("/sim/v1/wms/material-lots/{material_lot_id}")
    def read_material_lot(material_lot_id: str, request: Request) -> JSONResponse:
        return _run_read(request, "read-material-lot", "WMS", lambda: state.read_material_lot(material_lot_id))

    @app.get("/sim/v1/mes/material-consumptions")
    def read_material_consumptions(request: Request, materialLotId: Optional[str] = None,
                                   productSnId: Optional[str] = None) -> JSONResponse:
        return _run_read(
            request, "read-material-consumptions", "MES",
            lambda: state.read_material_consumptions(material_lot_id=materialLotId, product_sn_id=productSnId),
        )

    @app.get("/sim/v1/mes/as-built-relations")
    def read_as_built_relations(request: Request, materialLotId: Optional[str] = None,
                                productSnId: Optional[str] = None) -> JSONResponse:
        return _run_read(
            request, "read-as-built-relations", "MES",
            lambda: state.read_as_built_relations(material_lot_id=materialLotId, product_sn_id=productSnId),
        )

    @app.get("/sim/v1/qms/quality-releases/{gate_release_id}")
    def read_quality_release(gate_release_id: str, request: Request) -> JSONResponse:
        return _run_read(request, "read-quality-release", "QMS", lambda: state.read_quality_release(gate_release_id))

    @app.get("/sim/v1/mes/process-parameter-records/{record_id}")
    def read_process_parameter(record_id: str, request: Request) -> JSONResponse:
        return _run_read(request, "read-process-parameter-record", "MES", lambda: state.read_process_parameter(record_id))

    # ---- REST 写入/业务动作 ----
    @app.post("/sim/v1/mes/work-orders/{work_order_id}/adopt")
    def adopt_work_order(work_order_id: str, request: Request, body: Optional[Dict[str, Any]] = None) -> JSONResponse:
        payload = body or {}
        return _run_write(request, "write-adopt-work-order", "MES", payload,
                          lambda: state.adopt_work_order(work_order_id, str(payload.get("actor") or "sim-operator")),
                          event_type="WorkOrderReleased")

    @app.post("/sim/v1/mes/product-units/{product_sn_id}/confirm")
    def confirm_product(product_sn_id: str, request: Request, body: Optional[Dict[str, Any]] = None) -> JSONResponse:
        payload = body or {}
        if not payload.get("workOrderId"):
            request_id = _request_id(request)
            return _json(400, _error_envelope(operation="write-confirm-product", system="MES", request_id=request_id,
                                              code="E_VALIDATION", message="workOrderId 不能为空"), {})
        return _run_write(request, "write-confirm-product", "MES", payload,
                          lambda: state.confirm_product(product_sn_id, str(payload["workOrderId"]), str(payload.get("actor") or "sim-operator")))

    @app.post("/sim/v1/mes/operations/{execution_code}/start")
    def start_operation(execution_code: str, request: Request, body: Optional[Dict[str, Any]] = None) -> JSONResponse:
        payload = body or {}
        required = ("productSnId", "roleId", "operationDefId")
        missing = [k for k in required if not payload.get(k)]
        if missing:
            return _json(400, _error_envelope(operation="write-start-operation", system="MES", request_id=_request_id(request),
                                              code="E_VALIDATION", message=f"缺少字段：{', '.join(missing)}"), {})
        return _run_write(request, "write-start-operation", "MES", payload,
                          lambda: state.start_operation(execution_code, str(payload["productSnId"]), str(payload["roleId"]),
                                                        str(payload["operationDefId"]), str(payload.get("actor") or "sim-operator")))

    @app.post("/sim/v1/mes/material-consumptions")
    def consume_material(request: Request, body: Optional[Dict[str, Any]] = None) -> JSONResponse:
        payload = body or {}
        required = ("productSnId", "materialLotId", "quantity", "workPointCode")
        missing = [k for k in required if payload.get(k) in (None, "")]
        if missing:
            return _json(400, _error_envelope(operation="write-consume-material", system="MES", request_id=_request_id(request),
                                              code="E_VALIDATION", message=f"缺少字段：{', '.join(missing)}"), {})
        try:
            qty = float(payload["quantity"])
        except (TypeError, ValueError):
            return _json(400, _error_envelope(operation="write-consume-material", system="MES", request_id=_request_id(request),
                                              code="E_VALIDATION", message="quantity 必须为数值"), {})
        return _run_write(request, "write-consume-material", "MES", payload,
                          lambda: state.consume_material(str(payload["productSnId"]), str(payload["materialLotId"]), qty,
                                                         str(payload["workPointCode"]), payload.get("unitOfMeasure"),
                                                         str(payload.get("actor") or "sim-operator")))

    @app.post("/sim/v1/qms/inspections")
    def request_inspection(request: Request, body: Optional[Dict[str, Any]] = None) -> JSONResponse:
        payload = body or {}
        return _run_write(request, "write-request-inspection", "QMS", payload, lambda: state.request_inspection(payload),
                          event_type="InspectionCompleted")

    @app.post("/sim/v1/qms/quality-releases")
    def quality_release(request: Request, body: Optional[Dict[str, Any]] = None) -> JSONResponse:
        payload = body or {}
        return _run_write(request, "write-quality-release", "QMS", payload, lambda: state.write_quality_release(payload),
                          event_type="QualityGateReleased")

    @app.post("/sim/v1/qms/nonconformances/{ncr_id}/dispose")
    def dispose_ncr(ncr_id: str, request: Request, body: Optional[Dict[str, Any]] = None) -> JSONResponse:
        payload = body or {}
        return _run_write(request, "write-dispose-ncr", "QMS", payload, lambda: state.dispose_nonconformance(ncr_id, payload))

    @app.post("/sim/v1/qms/material-lots/{lot_id}/dispositions")
    def write_material_lot_disposition(lot_id: str, request: Request, body: Optional[Dict[str, Any]] = None) -> JSONResponse:
        payload = body or {}
        if not str(payload.get("toStatus") or payload.get("lotStatus") or "").strip():
            return _json(400, _error_envelope(
                operation="write-material-lot-disposition", system="QMS", request_id=_request_id(request),
                code="E_VALIDATION", message="toStatus 不能为空",
            ), {})
        return _run_write(
            request, "write-material-lot-disposition", "QMS", payload,
            lambda: state.change_material_lot_disposition(lot_id, payload),
            event_type="MaterialLotDispositionChanged",
        )

    # ---- 管理面 ----
    @app.post("/sim/v1/admin/reset")
    def admin_reset(request: Request, body: Optional[Dict[str, Any]] = None) -> JSONResponse:
        request_id = _request_id(request)
        try:
            _authenticate(request)
            data = state.reset()
            return _json(200, _success_envelope(operation="admin-reset", system="SIMULATOR", request_id=request_id, data=data))
        except SimulatorError as exc:
            return _json(exc.http_status, _error_envelope(operation="admin-reset", system="SIMULATOR", request_id=request_id,
                                                          code=exc.code, message=exc.message))

    @app.get("/sim/v1/admin/state")
    def admin_state(request: Request) -> JSONResponse:
        request_id = _request_id(request)
        try:
            _authenticate(request)
            return _json(200, _success_envelope(operation="admin-state", system="SIMULATOR", request_id=request_id, data=state.admin_state()))
        except SimulatorError as exc:
            return _json(exc.http_status, _error_envelope(operation="admin-state", system="SIMULATOR", request_id=request_id,
                                                          code=exc.code, message=exc.message))

    @app.post("/sim/v1/admin/fault-profiles")
    def create_fault_profile(request: Request, body: Optional[Dict[str, Any]] = None) -> JSONResponse:
        request_id = _request_id(request)
        try:
            _authenticate(request)
            profile = state.add_fault_profile(body or {})
            return _json(200, _success_envelope(operation="admin-fault-profiles", system="SIMULATOR", request_id=request_id, data=profile))
        except SimulatorError as exc:
            return _json(exc.http_status, _error_envelope(operation="admin-fault-profiles", system="SIMULATOR", request_id=request_id,
                                                          code=exc.code, message=exc.message))

    @app.get("/sim/v1/admin/fault-profiles")
    def list_fault_profiles(request: Request) -> JSONResponse:
        request_id = _request_id(request)
        try:
            _authenticate(request)
            return _json(200, _success_envelope(operation="admin-fault-profiles", system="SIMULATOR", request_id=request_id,
                                                data={"items": state.list_faults()}))
        except SimulatorError as exc:
            return _json(exc.http_status, _error_envelope(operation="admin-fault-profiles", system="SIMULATOR", request_id=request_id,
                                                          code=exc.code, message=exc.message))

    @app.delete("/sim/v1/admin/fault-profiles/{profile_id}")
    def delete_fault_profile(profile_id: str, request: Request) -> JSONResponse:
        request_id = _request_id(request)
        try:
            _authenticate(request)
            deleted = state.delete_fault(profile_id)
            if not deleted:
                raise SimulatorError(404, "E_NOT_FOUND", f"未找到故障档 {profile_id}")
            return _json(200, _success_envelope(operation="admin-fault-profiles", system="SIMULATOR", request_id=request_id,
                                                data={"deleted": True, "profileId": profile_id}))
        except SimulatorError as exc:
            return _json(exc.http_status, _error_envelope(operation="admin-fault-profiles", system="SIMULATOR", request_id=request_id,
                                                          code=exc.code, message=exc.message))

    @app.post("/sim/v1/admin/mqtt/publish")
    def admin_mqtt_publish(request: Request, body: Optional[Dict[str, Any]] = None) -> JSONResponse:
        request_id = _request_id(request)
        headers: Dict[str, str] = {}
        try:
            _authenticate(request)
            payload = body or {}
            event_type = str(payload.get("eventType") or "").strip()
            if event_type not in SUPPORTED_EVENTS:
                raise SimulatorError(400, "E_VALIDATION", f"不支持的事件类型 {event_type!r}")
            obj = payload.get("payload") if isinstance(payload.get("payload"), dict) else state.sample_for_event(event_type)
            obj = dict(obj)
            obj.setdefault("source", "simulated")
            obj.setdefault("dataOrigin", "simulation")
            obj.setdefault("authorityStatus", "candidate_not_approved")
            obj.setdefault("sourceSystem", "SIM-QMS" if default_publisher(event_type) == "simulator_qms" else "SIM-MES")
            envelope = build_cloud_event(
                event_type, obj, environment=str(payload.get("environment") or settings.environment),
                publisher_id=payload.get("publisherId") or default_publisher(event_type),
                event_id=payload.get("eventId"), idempotency_key=payload.get("idempotencyKey"),
            )
            topic = topic_for(event_type, settings.topic_prefix)
            result, headers, exc = _publish_result(event_type, envelope, topic, duplicate=bool(payload.get("duplicate")),
                                                   request_id=request_id)
            if exc is not None:
                return _json(exc.http_status, _error_envelope(
                    operation="admin-mqtt-publish", system="MQTT", request_id=request_id, code=exc.code,
                    message=exc.message, retryable=exc.retryable, details={"faultProfileId": (result or {}).get("faultProfileId")},
                ), headers)
            data = {"published": result["published"], "topic": topic, "duplicate": result["duplicate"],
                    "event": envelope, "attempts": result["attempts"], "faultProfileId": result["faultProfileId"]}
            return _json(200, _success_envelope(operation="admin-mqtt-publish", system="MQTT", request_id=request_id, data=data), headers)
        except SimulatorError as exc:
            return _json(exc.http_status, _error_envelope(operation="admin-mqtt-publish", system="MQTT", request_id=request_id,
                                                          code=exc.code, message=exc.message), headers)

    return app


app = create_simulator_app()