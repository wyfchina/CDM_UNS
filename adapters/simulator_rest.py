"""模拟器 REST 连接器插件（PC-2 模拟器 /sim/v1 协议）。

该插件把模拟器的成功/错误包络解析为控制面统一调用结果：业务拒绝、认证失败、
校验失败、超时与暂时故障均以 IntegrationCallError 抛出，由 IntegrationService
按错误类别决定是否重试或进入 NEEDS_RECONCILIATION。凭据仅保存在插件内存配置中，
不进入数据集、映射或候选载荷。
"""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

import httpx

from adapters.network_policy import proxy_hint, resolve_trust_env
from control_plane.integration import ERROR_CATEGORY_BY_CODE, IntegrationCallError

_READ_PATHS = {
    "read-work-orders": ("/sim/v1/erp/work-orders", "erp"),
    "orders": ("/sim/v1/erp/work-orders", "erp"),
    "list-work-orders": ("/sim/v1/erp/work-orders", "erp"),
    "incremental-work-orders": ("/sim/v1/erp/work-orders/changes", "erp"),
    "incremental": ("/sim/v1/erp/work-orders/changes", "erp"),
}

_WRITE_OPERATIONS = {
    "adopt-work-order": ("mes", "workOrderId", "/sim/v1/mes/work-orders/{workOrderId}/adopt"),
    "write-adopt-work-order": ("mes", "workOrderId", "/sim/v1/mes/work-orders/{workOrderId}/adopt"),
    "confirm-product": ("mes", "productSnId", "/sim/v1/mes/product-units/{productSnId}/confirm"),
    "write-confirm-product": ("mes", "productSnId", "/sim/v1/mes/product-units/{productSnId}/confirm"),
    "start-operation": ("mes", "executionCode", "/sim/v1/mes/operations/{executionCode}/start"),
    "write-start-operation": ("mes", "executionCode", "/sim/v1/mes/operations/{executionCode}/start"),
    "consume-material": ("mes", None, "/sim/v1/mes/material-consumptions"),
    "write-consume-material": ("mes", None, "/sim/v1/mes/material-consumptions"),
    "request-inspection": ("qms", None, "/sim/v1/qms/inspections"),
    "write-request-inspection": ("qms", None, "/sim/v1/qms/inspections"),
    "quality-release": ("qms", None, "/sim/v1/qms/quality-releases"),
    "write-quality-release": ("qms", None, "/sim/v1/qms/quality-releases"),
    "approve-quality-release": ("qms", None, "/sim/v1/qms/quality-releases"),
    "dispose-ncr": ("qms", "ncrId", "/sim/v1/qms/nonconformances/{ncrId}/dispose"),
    "write-dispose-ncr": ("qms", "ncrId", "/sim/v1/qms/nonconformances/{ncrId}/dispose"),
    "dispose-nonconformance": ("qms", "ncrId", "/sim/v1/qms/nonconformances/{ncrId}/dispose"),
    "apply-lot-disposition": ("qms", "lotId", "/sim/v1/qms/material-lots/{lotId}/dispositions"),
    "write-material-lot-disposition": ("qms", "lotId", "/sim/v1/qms/material-lots/{lotId}/dispositions"),
}


class SimulatorRestConnector:
    """通过 HTTP 访问模拟器 /sim/v1 的连接器插件。"""

    def __init__(
        self,
        *,
        base_url: str = "http://127.0.0.1:8080",
        api_key: str = "sim-dev-key",
        timeout_sec: float = 5.0,
        client: httpx.Client | None = None,
        mapping_version: str = "sim-v1",
        trust_env: bool | None = None,
        trustEnv: bool | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._api_key = api_key
        self.timeout_sec = float(timeout_sec)
        self.mapping_version = mapping_version
        self.capabilities = ["read", "write", "pagination", "incremental", "health"]
        explicit_override = trust_env is not None or trustEnv is not None
        self.trust_env = resolve_trust_env(self.base_url, trust_env=trust_env, trustEnv=trustEnv)
        if client is None:
            self._client = httpx.Client(
                base_url=self.base_url,
                timeout=self.timeout_sec,
                trust_env=self.trust_env,
            )
        else:
            self._client = client
            if explicit_override:
                self._client.trust_env = self.trust_env

    # ---- HTTP / 包络解析 ----
    def _headers(self, idempotency_key: str | None = None) -> dict[str, str]:
        headers = {"Authorization": f"Bearer {self._api_key}", "Accept": "application/json"}
        if idempotency_key:
            headers["Idempotency-Key"] = str(idempotency_key)
        return headers

    def _handle_response(self, response: httpx.Response, *, operation: str, operation_kind: str) -> dict[str, Any]:
        try:
            body = response.json()
        except Exception:
            body = None
        if response.status_code >= 400:
            error = body.get("error") if isinstance(body, dict) and isinstance(body.get("error"), dict) else {}
            code = str(error.get("code") or ("E_TIMEOUT" if response.status_code == 504 else "E_TRANSIENT"))
            category = ERROR_CATEGORY_BY_CODE.get(code, "TRANSIENT_ERROR")
            ambiguous = code == "E_TIMEOUT" or response.status_code in (502, 504) or operation_kind == "write"
            raise IntegrationCallError(
                str(error.get("message") or f"模拟器返回 HTTP {response.status_code}"),
                code=code,
                category=category,
                retryable=bool(error.get("retryable")) if "retryable" in error else category == "TRANSIENT_ERROR",
                ambiguous=ambiguous and category in ("TIMEOUT", "TRANSIENT_ERROR"),
                http_status=response.status_code,
                details=error.get("details"),
            )
        if not isinstance(body, dict):
            raise IntegrationCallError(
                "模拟器响应不是 JSON 对象",
                code="E_TRANSIENT",
                category="TRANSIENT_ERROR",
                retryable=True,
            )
        if str(body.get("status") or "").upper() == "REJECTED":
            error = body.get("error") if isinstance(body.get("error"), dict) else {}
            code = str(error.get("code") or "E_BUSINESS_REJECTED")
            raise IntegrationCallError(
                str(error.get("message") or "模拟器业务拒绝"),
                code=code,
                category=ERROR_CATEGORY_BY_CODE.get(code, "BUSINESS_REJECTED"),
                retryable=bool(error.get("retryable", False)),
                http_status=response.status_code,
                details=error.get("details"),
            )
        return body

    def _request(
        self,
        method: str,
        path: str,
        *,
        operation: str,
        operation_kind: str,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        try:
            response = self._client.request(
                method,
                path,
                params=params,
                json=json_body,
                headers=self._headers(idempotency_key),
            )
        except httpx.HTTPError as exc:
            timed_out = isinstance(exc, httpx.TimeoutException)
            raise IntegrationCallError(
                f"模拟器连接失败：{exc}{proxy_hint()}",
                code="E_TIMEOUT" if timed_out else "E_TRANSIENT",
                category="TIMEOUT" if timed_out else "TRANSIENT_ERROR",
                retryable=True,
                ambiguous=operation_kind == "write",
                details={"baseUrl": self.base_url, "trustEnv": self.trust_env},
            ) from exc
        return self._handle_response(response, operation=operation, operation_kind=operation_kind)

    # ---- 读/增量/写/健康 ----
    def read(self, operation: str, payload: dict[str, Any], *, page: int = 1, page_size: int = 100) -> dict[str, Any]:
        normalized = str(operation or "").strip().lower()
        payload = payload or {}
        if normalized in _READ_PATHS:
            path, _system = _READ_PATHS[normalized]
            params: dict[str, Any] = {}
            if normalized in ("incremental-work-orders", "incremental"):
                params["page_size"] = int(payload.get("page_size") or payload.get("pageSize") or page_size)
                cursor = payload.get("cursor")
                if cursor is not None:
                    params["cursor"] = str(cursor)
            else:
                params["page"] = int(payload.get("page") or page)
                params["page_size"] = int(payload.get("page_size") or payload.get("pageSize") or page_size)
            envelope = self._request("GET", path, operation=normalized, operation_kind="read", params=params)
            data = envelope.get("data")
            return data if isinstance(data, dict) else {"items": data if isinstance(data, list) else [], "_envelope": envelope}
        if normalized in ("read-material-consumptions", "read-as-built-relations"):
            path = (
                "/sim/v1/mes/material-consumptions"
                if normalized == "read-material-consumptions"
                else "/sim/v1/mes/as-built-relations"
            )
            params = {}
            if payload.get("materialLotId") or payload.get("lotId"):
                params["materialLotId"] = str(payload.get("materialLotId") or payload.get("lotId"))
            if payload.get("productSnId") or payload.get("productSn"):
                params["productSnId"] = str(payload.get("productSnId") or payload.get("productSn"))
            envelope = self._request("GET", path, operation=normalized, operation_kind="read", params=params)
            data = envelope.get("data")
            return data if isinstance(data, dict) else {"items": data if isinstance(data, list) else [], "_envelope": envelope}
        if normalized in (
            "read-work-order", "read-bop-route", "read-inspection",
            "read-product", "read-material-lot", "read-operation-definition",
            "read-quality-release", "read-process-parameter-record",
        ):
            id_fields, base_path = {
                "read-work-order": (("workOrderId", "id"), "/sim/v1/mes/work-orders/"),
                "read-bop-route": (("routeId", "id"), "/sim/v1/plm/bop-routes/"),
                "read-operation-definition": (("operationDefId", "operationDefinitionId", "id"), "/sim/v1/plm/operation-definitions/"),
                "read-inspection": (("inspectionId", "id"), "/sim/v1/qms/inspections/"),
                "read-product": (("productSnId", "productSn", "id"), "/sim/v1/mes/product-units/"),
                "read-material-lot": (("materialLotId", "id"), "/sim/v1/wms/material-lots/"),
                "read-quality-release": (("gateReleaseId", "gateId", "id"), "/sim/v1/qms/quality-releases/"),
                "read-process-parameter-record": (("recordId", "parameterRecordId", "id"), "/sim/v1/mes/process-parameter-records/"),
            }[normalized]
            identifier = next((payload.get(key) for key in id_fields if payload.get(key) is not None), None)
            if identifier is None:
                raise IntegrationCallError(
                    f"{normalized} 缺少标识字段 {id_fields[0]}",
                    code="E_VALIDATION",
                    category="VALIDATION",
                    retryable=False,
                )
            path = base_path + quote(str(identifier), safe="")
            envelope = self._request("GET", path, operation=normalized, operation_kind="read")
            data = envelope.get("data")
            return data if isinstance(data, dict) else {"items": [], "data": data}
        raise IntegrationCallError(
            f"模拟器连接器不支持读操作: {operation}",
            code="E_VALIDATION",
            category="VALIDATION",
            retryable=False,
        )

    def write(self, operation: str, payload: dict[str, Any]) -> dict[str, Any]:
        normalized = str(operation or "").strip().lower()
        payload = dict(payload or {})
        idempotency_key = payload.get("idempotencyKey")
        if not idempotency_key:
            raise IntegrationCallError(
                "写操作必须提供幂等键 idempotencyKey",
                code="E_VALIDATION",
                category="VALIDATION",
                retryable=False,
            )
        if normalized not in _WRITE_OPERATIONS:
            raise IntegrationCallError(
                f"模拟器连接器不支持写操作: {operation}",
                code="E_VALIDATION",
                category="VALIDATION",
                retryable=False,
            )
        _system, path_field, path_template = _WRITE_OPERATIONS[normalized]
        if path_field:
            if normalized in ("confirm-product", "write-confirm-product"):
                identifier = payload.get("productSnId") or payload.get("productSn")
            elif normalized in ("dispose-ncr", "write-dispose-ncr", "dispose-nonconformance"):
                identifier = payload.get("ncrId") or payload.get("nonconformanceId")
            elif normalized in ("apply-lot-disposition", "write-material-lot-disposition"):
                identifier = payload.get("lotId") or payload.get("materialLotId")
            else:
                identifier = payload.get(path_field)
            if identifier is None or str(identifier).strip() == "":
                raise IntegrationCallError(
                    f"{operation} 缺少路径字段 {path_field}",
                    code="E_VALIDATION",
                    category="VALIDATION",
                    retryable=False,
                )
            path = path_template.replace("{" + path_field + "}", quote(str(identifier), safe=""))
            if normalized in ("confirm-product", "write-confirm-product") and "{productSnId}" in path:
                path = path.replace("{productSnId}", quote(str(identifier), safe=""))
        else:
            path = path_template
        envelope = self._request(
            "POST",
            path,
            operation=normalized,
            operation_kind="write",
            json_body=payload,
            idempotency_key=str(idempotency_key),
        )
        return {
            "status": envelope.get("status"),
            "requestId": envelope.get("requestId"),
            "replayed": envelope.get("replayed"),
            "data": envelope.get("data"),
            "meta": envelope.get("meta"),
            "envelope": envelope,
        }

    def incremental(self, operation: str, cursor: str | None, payload: dict[str, Any]) -> dict[str, Any]:
        merged = dict(payload or {})
        if cursor is not None:
            merged["cursor"] = cursor
        return self.read(operation, merged)

    def health_check(self) -> dict[str, Any]:
        try:
            envelope = self._request("GET", "/sim/v1/health", operation="read-health", operation_kind="read")
        except Exception as exc:  # noqa: BLE001
            return {"status": "UNHEALTHY", "error": str(exc)}
        data = envelope.get("data") if isinstance(envelope.get("data"), dict) else {}
        return {
            "status": "HEALTHY",
            "detail": "simulator reachable",
            "simulatorStatus": data.get("status"),
            "datasetVersion": data.get("datasetVersion"),
            "datasetSha256": data.get("datasetSha256"),
        }

    def close(self) -> None:
        self._client.close()