"""连接器契约测试集（REST / MQTT / 控制面能力），可导出 JSON 报告。

同一套用例既可运行于本地通用模拟器，也可通过环境配置指向客户测试环境。
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import tempfile
import time
from typing import Any, Dict, List, Optional
import urllib.error
import urllib.parse
import urllib.request
import uuid

SUITE_VERSION = "1.0.0"
REPORT_VERSION = "contract-test-report/v1"


@dataclass
class ContractEnvironment:
    environment_id: str = "local-simulator"
    profile: str = "simulator"
    base_url: str = "http://localhost:8080"
    api_key: Optional[str] = "sim-dev-key"
    api_key_header: str = "Authorization"
    auth_scheme: str = "Bearer"
    expired_api_key: Optional[str] = "expired-key"
    admin_enabled: bool = True
    timeout_sec: float = 10.0
    mqtt_enabled: bool = False
    mqtt_host: str = "localhost"
    mqtt_port: int = 1883
    mqtt_username: str = "test_consumer"
    mqtt_password: str = "dev"
    mqtt_topic_prefix: str = "test/uns/factory-a/site-x"
    mqtt_timeout_sec: float = 5.0
    customer_site_config: Optional[str] = None

    def to_public_dict(self) -> Dict[str, Any]:
        return {
            "environmentId": self.environment_id,
            "profile": self.profile,
            "baseUrl": self.base_url,
            "adminEnabled": self.admin_enabled,
            "mqttEnabled": self.mqtt_enabled,
            "apiKeyHeader": self.api_key_header,
            "authScheme": self.auth_scheme,
            "expiredApiKeyConfigured": bool(self.expired_api_key),
            "mqttHost": self.mqtt_host if self.mqtt_enabled else None,
            "mqttPort": self.mqtt_port if self.mqtt_enabled else None,
            "mqttUsername": self.mqtt_username if self.mqtt_enabled else None,
            "customerSiteConfig": self.customer_site_config,
        }


def _resolve_secret(value: Any, env_name: Any) -> Optional[str]:
    if env_name:
        env_value = os.environ.get(str(env_name))
        if env_value:
            return env_value
    if value not in (None, ""):
        return str(value)
    return None


def load_environment_config(path: Optional[Path | str] = None) -> ContractEnvironment:
    if path is None:
        return ContractEnvironment()
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    auth = raw.get("auth") if isinstance(raw.get("auth"), dict) else {}
    admin = raw.get("admin") if isinstance(raw.get("admin"), dict) else {}
    mqtt = raw.get("mqtt") if isinstance(raw.get("mqtt"), dict) else {}
    return ContractEnvironment(
        environment_id=str(raw.get("environmentId") or raw.get("environment_id") or "configured-environment"),
        profile=str(raw.get("profile") or "customer"),
        base_url=str(raw.get("baseUrl") or raw.get("base_url") or "http://localhost:8080").rstrip("/"),
        api_key=_resolve_secret(auth.get("apiKey"), auth.get("apiKeyEnv")),
        api_key_header=str(auth.get("apiKeyHeader") or "Authorization"),
        auth_scheme=str(auth.get("scheme") if auth.get("scheme") is not None else "Bearer"),
        expired_api_key=_resolve_secret(auth.get("expiredApiKey"), auth.get("expiredApiKeyEnv")),
        admin_enabled=bool(admin.get("enabled", raw.get("profile", "simulator") == "simulator")),
        timeout_sec=float(raw.get("timeoutSec") or 10.0),
        mqtt_enabled=bool(mqtt.get("enabled", False)),
        mqtt_host=str(mqtt.get("host") or "localhost"),
        mqtt_port=int(mqtt.get("port") or 1883),
        mqtt_username=str(mqtt.get("username") or "test_consumer"),
        mqtt_password=_resolve_secret(mqtt.get("password"), mqtt.get("passwordEnv")) or "dev",
        mqtt_topic_prefix=str(mqtt.get("topicPrefix") or "test/uns/factory-a/site-x").rstrip("/"),
        mqtt_timeout_sec=float(mqtt.get("timeoutSec") or 5.0),
        customer_site_config=raw.get("customerSiteConfig"),
    )


def _now_iso() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


class ContractCaseFailure(AssertionError):
    pass


@dataclass
class CaseResult:
    case_id: str
    protocol: str
    scenario: str
    status: str
    duration_ms: float
    details: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "caseId": self.case_id,
            "protocol": self.protocol,
            "scenario": self.scenario,
            "status": self.status,
            "durationMs": round(self.duration_ms, 2),
            "details": self.details,
        }


class ContractTestSuite:
    """连接器契约测试执行器；用例通过统一 HTTP/MQTT 入口访问被测环境。"""

    def __init__(self, env: ContractEnvironment) -> None:
        self.env = env
        self.run_id = uuid.uuid4().hex[:8]
        self.dataset_sha256: Optional[str] = None
        self._context: Dict[str, Any] = {}

    # ---- HTTP 辅助 ----
    def _headers(self, *, auth: bool = True, extra: Optional[Dict[str, str]] = None, api_key: Optional[str] = None) -> Dict[str, str]:
        headers = {"Accept": "application/json"}
        if auth:
            key = api_key if api_key is not None else self.env.api_key
            if key is not None:
                if self.env.api_key_header.lower() == "authorization":
                    headers["Authorization"] = f"{self.env.auth_scheme} {key}".strip()
                else:
                    headers[self.env.api_key_header] = key
        if extra:
            headers.update(extra)
        return headers

    def _request(self, method: str, path: str, *, body: Optional[Dict[str, Any]] = None, auth: bool = True,
                 api_key: Optional[str] = None, headers: Optional[Dict[str, str]] = None,
                 timeout: Optional[float] = None) -> tuple:
        url = f"{self.env.base_url}{path}"
        data = None
        req_headers = self._headers(auth=auth, extra=headers, api_key=api_key)
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            req_headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.env.timeout_sec) as resp:
                raw = resp.read().decode("utf-8")
                parsed = json.loads(raw) if raw else None
                return resp.status, parsed, dict(resp.headers)
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8")
            try:
                parsed = json.loads(raw) if raw else None
            except json.JSONDecodeError:
                parsed = {"raw": raw}
            return exc.code, parsed, dict(exc.headers)

    def _admin_reset(self) -> Dict[str, Any]:
        status, payload, _ = self._request("POST", "/sim/v1/admin/reset", body={})
        if status != 200:
            raise ContractCaseFailure(f"admin reset 失败：HTTP {status} {payload}")
        data = payload.get("data") or {}
        self.dataset_sha256 = data.get("datasetSha256")
        return payload

    def _admin_create_fault(self, profile: Dict[str, Any]) -> Dict[str, Any]:
        status, payload, _ = self._request("POST", "/sim/v1/admin/fault-profiles", body=profile)
        if status != 200:
            raise ContractCaseFailure(f"创建故障档失败：HTTP {status} {payload}")
        return payload

    def _admin_delete_fault(self, profile_id: str) -> None:
        self._request("DELETE", f"/sim/v1/admin/fault-profiles/{urllib.parse.quote(profile_id)}")

    @staticmethod
    def _assert(condition: bool, message: str) -> None:
        if not condition:
            raise ContractCaseFailure(message)

    @staticmethod
    def _assert_envelope(payload: Optional[Dict[str, Any]], *, expected_status: Optional[str] = None) -> Dict[str, Any]:
        ContractTestSuite._assert(isinstance(payload, dict), f"响应不是 JSON 对象：{payload!r}")
        ContractTestSuite._assert(payload.get("source") == "simulated", f"响应顶层缺少 source=simulated：{payload.get('source')!r}")
        if expected_status is not None:
            ContractTestSuite._assert(payload.get("status") == expected_status,
                                      f"期望 status={expected_status}，实际 {payload.get('status')!r}")
        return payload

    def _result(self, case_id: str, protocol: str, scenario: str, fn) -> CaseResult:
        started = time.time()
        try:
            details = fn() or {}
            status = details.get("status", "PASS") if isinstance(details, dict) else "PASS"
            return CaseResult(case_id, protocol, scenario, status, (time.time() - started) * 1000, details)
        except ContractCaseFailure as exc:
            return CaseResult(case_id, protocol, scenario, "FAIL", (time.time() - started) * 1000,
                              {"expected": "契约通过", "actual": str(exc)})
        except Exception as exc:  # noqa: BLE001 - 报告需要记录任意连接/解析异常
            return CaseResult(case_id, protocol, scenario, "FAIL", (time.time() - started) * 1000,
                              {"expected": "契约通过", "actual": f"{type(exc).__name__}: {exc}"})

    # ---- 用例 ----
    def case_rest_01(self) -> Dict[str, Any]:
        status, payload, _ = self._request("GET", "/sim/v1/erp/work-orders?page=1&page_size=20")
        self._assert(status == 200, f"HTTP {status}: {payload}")
        env = self._assert_envelope(payload, expected_status="SUCCEEDED")
        data = env.get("data") or {}
        for key in ("items", "page", "pageSize", "total", "nextPage"):
            self._assert(key in data, f"分页响应缺少字段 {key}")
        self._assert(isinstance(data["items"], list), "items 必须为数组")
        self._assert(data["page"] == 1 and data["pageSize"] == 20, f"分页回显异常：{data}")
        if data["items"]:
            item = data["items"][0]
            for key in ("workOrderId", "source", "dataOrigin", "authorityStatus", "sourceVersion"):
                self._assert(key in item, f"工单样本缺少字段 {key}")
            self._assert(item["source"] == "simulated", "工单样本 source 必须为 simulated")
        return {"total": data["total"], "itemCount": len(data["items"]), "nextPage": data["nextPage"]}

    def case_rest_02(self) -> Dict[str, Any]:
        if self.env.admin_enabled:
            self._admin_reset()
        cursor = "0"
        if self.env.admin_enabled:
            work_order_id = self._released_work_order_id()
            key = f"ct-rest-02-{self.run_id}"
            write_status, write_payload, _ = self._request(
                "POST", f"/sim/v1/mes/work-orders/{work_order_id}/adopt",
                body={"actor": "contract-suite", "idempotencyKey": key},
                headers={"Idempotency-Key": key},
            )
            self._assert(write_status == 200, f"准备增量数据失败：HTTP {write_status} {write_payload}")
        else:
            # 非管理环境使用当前游标基线，仅验证增量读取接口协议
            cursor = ""
        status, payload, _ = self._request(
            "GET", f"/sim/v1/erp/work-orders/changes?cursor={urllib.parse.quote(cursor)}&page_size=50")
        self._assert(status == 200, f"增量接口 HTTP {status}: {payload}")
        env = self._assert_envelope(payload, expected_status="SUCCEEDED")
        data = env.get("data") or {}
        for key in ("items", "nextCursor", "hasMore"):
            self._assert(key in data, f"增量响应缺少字段 {key}")
        self._assert(isinstance(data["items"], list), "增量 items 必须为数组")
        next_cursor = str(data["nextCursor"])
        status2, payload2, _ = self._request(
            "GET", f"/sim/v1/erp/work-orders/changes?cursor={urllib.parse.quote(next_cursor)}&page_size=50")
        self._assert(status2 == 200, f"推进游标后读取失败：HTTP {status2} {payload2}")
        data2 = self._assert_envelope(payload2, expected_status="SUCCEEDED").get("data") or {}
        prev_seqs = {item.get("seq") for item in data.get("items", [])}
        new_seqs = {item.get("seq") for item in data2.get("items", [])}
        self._assert(not (prev_seqs & new_seqs), f"推进游标后出现重复项：{prev_seqs & new_seqs}")
        if self.env.admin_enabled:
            self._assert(len(data["items"]) >= 1, "写入后增量读取应至少返回 1 条变更")
        return {"initialItems": len(data["items"]), "nextCursor": next_cursor, "advancedItems": len(data2["items"])}

    def case_rest_03(self) -> Dict[str, Any]:
        if self.env.admin_enabled:
            self._admin_reset()
        work_order_id = self._released_work_order_id()
        key = f"ct-rest-03-{self.run_id}"
        body = {"actor": "contract-suite", "idempotencyKey": key}
        status, payload, _ = self._request(
            "POST", f"/sim/v1/mes/work-orders/{work_order_id}/adopt", body=body, headers={"Idempotency-Key": key})
        self._assert(status == 200, f"首次写动作失败：HTTP {status} {payload}")
        first = self._assert_envelope(payload, expected_status="SUCCEEDED")
        self._assert(first.get("replayed") is False, "首次调用 replayed 应为 false")
        data = first.get("data") or {}
        self._assert(data.get("orderStatus") == "IN_PROGRESS", f"期望 IN_PROGRESS，实际 {data.get('orderStatus')!r}")
        status2, payload2, _ = self._request(
            "POST", f"/sim/v1/mes/work-orders/{work_order_id}/adopt", body=body, headers={"Idempotency-Key": key})
        self._assert(status2 == 200, f"重放调用失败：HTTP {status2} {payload2}")
        second = self._assert_envelope(payload2, expected_status="SUCCEEDED")
        self._assert(second.get("replayed") is True, "重放调用 replayed 应为 true")
        self._assert(second.get("data") == data, "重放返回的 data 应与首次一致")
        status3, payload3, _ = self._request("GET", f"/sim/v1/mes/work-orders/{urllib.parse.quote(work_order_id)}")
        self._assert(status3 == 200, f"读取工单失败：HTTP {status3} {payload3}")
        current = self._assert_envelope(payload3, expected_status="SUCCEEDED").get("data") or {}
        self._assert(str(current.get("sourceVersion")) == str(data.get("sourceVersion")),
                     f"重放不应再次推进 sourceVersion：{current.get('sourceVersion')} != {data.get('sourceVersion')}")
        self._context["rest03_key"] = key
        return {"workOrderId": work_order_id, "sourceVersion": data.get("sourceVersion"), "replayed": True}

    def case_rest_04(self) -> Dict[str, Any]:
        if self.env.admin_enabled:
            self._admin_reset()
        work_order_id = self._released_work_order_id()
        key = f"ct-rest-04-{self.run_id}"
        status, payload, _ = self._request(
            "POST", f"/sim/v1/mes/work-orders/{work_order_id}/adopt",
            body={"actor": "contract-suite-a", "idempotencyKey": key}, headers={"Idempotency-Key": key})
        self._assert(status == 200, f"建立幂等键失败：HTTP {status} {payload}")
        status2, payload2, _ = self._request(
            "POST", f"/sim/v1/mes/work-orders/{work_order_id}/adopt",
            body={"actor": "contract-suite-b", "idempotencyKey": key}, headers={"Idempotency-Key": key})
        self._assert(status2 == 409, f"同键不同请求体应返回 409，实际 HTTP {status2}: {payload2}")
        env = self._assert_envelope(payload2, expected_status="REJECTED")
        error = env.get("error") or {}
        self._assert(error.get("code") == "E_IDEMPOTENCY_CONFLICT", f"错误码应为 E_IDEMPOTENCY_CONFLICT，实际 {error.get('code')!r}")
        return {"httpStatus": status2, "errorCode": error.get("code")}

    def case_rest_05(self) -> Dict[str, Any]:
        if not self.env.admin_enabled:
            return {"status": "SKIPPED", "reason": "目标环境未启用模拟器管理面故障注入（admin.enabled=false）"}
        self._admin_reset()
        work_order_id = self._released_work_order_id()
        profile_id = f"ct-timeout-{self.run_id}"
        try:
            self._admin_create_fault({
                "profileId": profile_id,
                "match": {"system": "MES", "operation": "write-adopt-work-order", "requestId": "*"},
                "fault": {"type": "TIMEOUT", "remainingCount": 1, "httpStatus": 504, "errorCode": "E_TIMEOUT",
                          "message": "契约测试注入超时"},
            })
            key = f"ct-rest-05-{self.run_id}"
            status, payload, headers = self._request(
                "POST", f"/sim/v1/mes/work-orders/{work_order_id}/adopt",
                body={"actor": "contract-suite", "idempotencyKey": key}, headers={"Idempotency-Key": key})
            self._assert(status == 504, f"TIMEOUT 故障应返回 504，实际 HTTP {status}: {payload}")
            env = self._assert_envelope(payload, expected_status="FAILED")
            self._assert((env.get("data") is None), "超时响应 data 必须为空，不得判定成功")
            error = env.get("error") or {}
            self._assert(error.get("code") == "E_TIMEOUT", f"错误码应为 E_TIMEOUT，实际 {error.get('code')!r}")
            lower_headers = {k.lower(): v for k, v in headers.items()}
            self._assert(lower_headers.get("x-simulator-fault-profile") == profile_id, "缺少 X-Simulator-Fault-Profile 响应头")
            self._assert(lower_headers.get("x-simulator-fault-type") == "TIMEOUT", "缺少 X-Simulator-Fault-Type=TIMEOUT 响应头")
            # 超时后同一幂等键不应被判成功；正常重试在新故障档耗尽后允许成功或明确失败
            status_read, payload_read, _ = self._request("GET", f"/sim/v1/mes/work-orders/{urllib.parse.quote(work_order_id)}")
            self._assert(status_read == 200, f"超时后读取工单失败：HTTP {status_read}")
            current = self._assert_envelope(payload_read, expected_status="SUCCEEDED").get("data") or {}
            self._assert(current.get("orderStatus") == "RELEASED", f"超时写操作不得改变样例状态：{current.get('orderStatus')!r}")
            return {"httpStatus": status, "errorCode": error.get("code"), "idempotencyKey": key, "faultProfile": profile_id}
        finally:
            self._admin_delete_fault(profile_id)

    def case_rest_06(self) -> Dict[str, Any]:
        if not self.env.admin_enabled:
            return {"status": "SKIPPED", "reason": "目标环境未启用模拟器管理面故障注入（admin.enabled=false）"}
        self._admin_reset()
        work_order_id = self._released_work_order_id()
        profile_id = f"ct-business-reject-{self.run_id}"
        try:
            self._admin_create_fault({
                "profileId": profile_id,
                "match": {"system": "MES", "operation": "write-adopt-work-order", "requestId": "*"},
                "fault": {"type": "BUSINESS_REJECT", "remainingCount": 1, "httpStatus": 409,
                          "errorCode": "E_BUSINESS_REJECTED", "message": "契约测试注入业务拒绝"},
            })
            key = f"ct-rest-06-{self.run_id}"
            status, payload, headers = self._request(
                "POST", f"/sim/v1/mes/work-orders/{work_order_id}/adopt",
                body={"actor": "contract-suite", "idempotencyKey": key}, headers={"Idempotency-Key": key})
            self._assert(status == 409, f"BUSINESS_REJECT 故障应返回 409，实际 HTTP {status}: {payload}")
            env = self._assert_envelope(payload, expected_status="REJECTED")
            error = env.get("error") or {}
            self._assert(error.get("code") == "E_BUSINESS_REJECTED", f"错误码应为 E_BUSINESS_REJECTED，实际 {error.get('code')!r}")
            self._assert(error.get("retryable") is False, "业务拒绝必须 retryable=false")
            lower_headers = {k.lower(): v for k, v in headers.items()}
            self._assert(lower_headers.get("x-simulator-fault-type") == "BUSINESS_REJECT", "缺少故障类型响应头")
            return {"httpStatus": status, "errorCode": error.get("code"), "retryable": False}
        finally:
            self._admin_delete_fault(profile_id)

    def case_rest_07(self) -> Dict[str, Any]:
        status, payload, _ = self._request("GET", "/sim/v1/erp/work-orders", auth=False)
        self._assert(status == 401, f"缺失凭据应返回 401，实际 HTTP {status}: {payload}")
        env = self._assert_envelope(payload, expected_status="REJECTED")
        error = env.get("error") or {}
        self._assert(error.get("code") == "E_AUTH_MISSING", f"缺失凭据错误码应为 E_AUTH_MISSING，实际 {error.get('code')!r}")
        checks = {"missingCredential": error.get("code")}
        if self.env.expired_api_key:
            status2, payload2, _ = self._request("GET", "/sim/v1/erp/work-orders", api_key=self.env.expired_api_key)
            self._assert(status2 == 401, f"失效凭据应返回 401，实际 HTTP {status2}: {payload2}")
            error2 = self._assert_envelope(payload2, expected_status="REJECTED").get("error") or {}
            self._assert(error2.get("code") == "E_AUTH_EXPIRED", f"失效凭据错误码应为 E_AUTH_EXPIRED，实际 {error2.get('code')!r}")
            checks["expiredCredential"] = error2.get("code")
        else:
            checks["expiredCredential"] = "not-configured"
        return checks

    def case_rest_08(self) -> Dict[str, Any]:
        if not self.env.admin_enabled:
            return {"status": "SKIPPED", "reason": "目标环境未启用模拟器管理面 reset（admin.enabled=false）"}
        first = self._admin_reset().get("data") or {}
        hash_one = first.get("datasetSha256")
        self._assert(bool(hash_one), "reset 响应缺少 datasetSha256")
        work_order_id = self._released_work_order_id()
        key = f"ct-rest-08-{self.run_id}"
        status, payload, _ = self._request(
            "POST", f"/sim/v1/mes/work-orders/{work_order_id}/adopt",
            body={"actor": "contract-suite", "idempotencyKey": key}, headers={"Idempotency-Key": key})
        self._assert(status == 200, f"reset 验证写操作失败：HTTP {status} {payload}")
        profile_id = f"ct-reset-fault-{self.run_id}"
        self._admin_create_fault({"profileId": profile_id, "match": {"system": "ERP", "operation": "read-work-orders"},
                                  "fault": {"type": "DELAY", "remainingCount": 1, "delayMs": 1}})
        state_status, state_payload, _ = self._request("GET", "/sim/v1/admin/state")
        self._assert(state_status == 200, f"读取管理状态失败：HTTP {state_status}")
        before = self._assert_envelope(state_payload).get("data") or {}
        self._assert(before.get("idempotencyKeyCount", 0) >= 1, "写操作后幂等缓存应非空")
        self._assert(before.get("faultProfileCount", 0) >= 1, "创建故障档后活动故障档应非空")
        second = self._admin_reset().get("data") or {}
        hash_two = second.get("datasetSha256")
        self._assert(hash_one == hash_two, f"两次 reset 的 datasetSha256 不一致：{hash_one} != {hash_two}")
        state_status2, state_payload2, _ = self._request("GET", "/sim/v1/admin/state")
        after = self._assert_envelope(state_payload2).get("data") or {}
        self._assert(after.get("idempotencyKeyCount") == 0, f"reset 后幂等缓存未清空：{after.get('idempotencyKeyCount')}")
        self._assert(after.get("faultProfileCount") == 0, f"reset 后故障档未清空：{after.get('faultProfileCount')}")
        health_status, health_payload, _ = self._request("GET", "/sim/v1/health", auth=False)
        self._assert(health_status == 200, f"健康接口失败：HTTP {health_status}")
        health = self._assert_envelope(health_payload, expected_status="SUCCEEDED").get("data") or {}
        self._assert(health.get("datasetSha256") == hash_one, "健康接口 datasetSha256 与 reset 不一致")
        self.dataset_sha256 = hash_one
        return {"datasetSha256": hash_one, "resetIdempotent": True, "idempotencyCleared": True, "faultsCleared": True}

    def case_cap_01(self) -> Dict[str, Any]:
        try:
            from control_plane.integration import IntegrationService
            from ledger.store import UnifiedLedgerStore
        except Exception as exc:  # noqa: BLE001
            return {"status": "SKIPPED", "reason": f"当前运行位置无法加载控制面模块：{exc}"}

        class FullPlugin:
            def read(self, operation, payload, *, page=1, page_size=100):
                return {"items": [], "page": page, "pageSize": page_size}

            def write(self, operation, payload):
                return {"ok": True}

            def incremental(self, operation, cursor, payload):
                return {"items": [], "nextCursor": cursor, "hasMore": False}

            def health_check(self):
                return {"status": "HEALTHY", "checkedAt": _now_iso(), "details": {"probe": "ok"}}

        class ReadOnlyPlugin:
            def read(self, operation, payload):
                return {"items": []}

        tmp_dir = tempfile.mkdtemp(prefix="cdm-uns-contract-cap-")
        store = UnifiedLedgerStore(Path(tmp_dir) / "cap.db")
        svc = IntegrationService(store, environment="test", config_version="1.0.0")
        svc.register_plugin("ct-full", FullPlugin(), system_kind="MES", connector_type="rest")
        svc.register_plugin("ct-readonly", ReadOnlyPlugin(), system_kind="ERP", connector_type="rest")
        connectors = {c["connectorId"]: c for c in svc.list_connectors()}
        full_caps = set(connectors["ct-full"].get("capabilities") or [])
        self._assert(full_caps == {"read", "write", "pagination", "incremental", "health"},
                     f"完整插件能力声明不匹配：{sorted(full_caps)}")
        ro_caps = connectors["ct-readonly"].get("capabilities") or []
        self._assert(ro_caps == ["read"], f"只读插件能力应仅含 read：{ro_caps}")
        full_health = svc.health_check("ct-full")
        self._assert(full_health.get("status") == "HEALTHY", f"完整插件健康检查应为 HEALTHY：{full_health}")
        ro_health = svc.health_check("ct-readonly")
        self._assert(ro_health.get("status") == "UNHEALTHY", f"无 health_check 插件应返回 UNHEALTHY：{ro_health}")
        self._assert("health_check" in str(ro_health.get("error") or ""), "未实现健康检查错误应说明健康探测缺失")
        return {"fullCapabilities": sorted(full_caps), "readonlyCapabilities": ro_caps,
                "fullHealth": full_health.get("status"), "readonlyHealth": ro_health.get("status")}

    # ---- MQTT 可选用例 ----
    def _mqtt_collect(self, topic: str, action, *, expected_min: int = 1, timeout: Optional[float] = None) -> List[Dict[str, Any]]:
        import paho.mqtt.client as mqtt
        from paho.mqtt.enums import CallbackAPIVersion
        messages: List[Dict[str, Any]] = []
        client = mqtt.Client(CallbackAPIVersion.VERSION2, client_id=f"contract-suite-{self.run_id}-{uuid.uuid4().hex[:4]}",
                             protocol=mqtt.MQTTv5)
        client.username_pw_set(self.env.mqtt_username, self.env.mqtt_password)

        def on_message(cl, userdata, msg):
            try:
                payload = json.loads(msg.payload.decode("utf-8"))
            except Exception:  # noqa: BLE001
                payload = {"_raw": msg.payload.decode("utf-8", errors="replace")}
            messages.append({"topic": msg.topic, "qos": msg.qos, "payload": payload})

        client.on_message = on_message
        client.connect(self.env.mqtt_host, self.env.mqtt_port, 10)
        client.subscribe(topic, qos=1)
        client.loop_start()
        try:
            time.sleep(0.5)
            action()
            deadline = time.time() + (timeout or self.env.mqtt_timeout_sec)
            while time.time() < deadline and len(messages) < expected_min:
                time.sleep(0.05)
            # 给额外重复消息一点到达窗口
            time.sleep(0.35)
        finally:
            client.loop_stop()
            client.disconnect()
        return messages

    def case_mqtt_01(self) -> Optional[Dict[str, Any]]:
        if not self.env.mqtt_enabled:
            return {"status": "SKIPPED", "reason": "环境配置未启用 MQTT（mqtt.enabled=false）"}
        if self.env.admin_enabled:
            self._admin_reset()
        topic = f"{self.env.mqtt_topic_prefix}/business/production/WorkOrderReleased/v1"
        event_id = f"sim-evt-ct01-{self.run_id}"

        def action():
            status, payload, _ = self._request("POST", "/sim/v1/admin/mqtt/publish",
                                               body={"eventType": "WorkOrderReleased", "eventId": event_id})
            self._assert(status == 200, f"MQTT 发布失败：HTTP {status} {payload}")

        messages = self._mqtt_collect(topic, action, expected_min=1)
        self._assert(len(messages) >= 1, "订阅者未收到 WorkOrderReleased 事件")
        envelope = messages[0]["payload"]
        self._assert(messages[0]["topic"] == topic, f"收到意外主题 {messages[0]['topic']}")
        self._assert(envelope.get("specversion") == "1.0", "事件 specversion 必须为 1.0")
        self._assert(envelope.get("id") == event_id, "事件 id 未回显")
        self._assert(envelope.get("source") == "simulator_mes", f"事件 source 应为 simulator_mes：{envelope.get('source')!r}")
        self._assert(envelope.get("type") == "cdm.uns.business.production.WorkOrderReleased", f"事件 type 异常：{envelope.get('type')!r}")
        self._assert(envelope.get("dataorigin") == "simulation", "信封 dataorigin 必须为 simulation")
        self._assert(envelope.get("authoritystatus") == "candidate_not_approved", "信封 authoritystatus 必须为 candidate_not_approved")
        self._assert(envelope.get("schemaversion") == "0.3.0", "信封 schemaversion 必须为 0.3.0")
        data = envelope.get("data") or {}
        self._assert(data.get("source") == "simulated", "data.source 必须为 simulated")
        self._assert((data.get("workOrder") or {}).get("source") == "simulated", "载荷对象应带 source=simulated")
        validation = "basic"
        try:
            from core.envelope import validate_cloudevent_envelope
            site_config = self._load_site_config()
            if site_config is not None:
                report = validate_cloudevent_envelope(envelope, topic=topic, publisher_id="simulator_mes", site_config=site_config)
                self._assert(getattr(report, "passed", False), f"CloudEvents 信封校验未通过：{getattr(report, 'errors', report)}")
                validation = "core.envelope"
        except ContractCaseFailure:
            raise
        except Exception:  # noqa: BLE001
            pass
        return {"topic": topic, "eventId": event_id, "source": envelope.get("source"),
                "envelopeValidation": validation, "received": len(messages)}

    def case_mqtt_02(self) -> Optional[Dict[str, Any]]:
        if not self.env.mqtt_enabled:
            return {"status": "SKIPPED", "reason": "环境配置未启用 MQTT（mqtt.enabled=false）"}
        if not self.env.admin_enabled:
            return {"status": "SKIPPED", "reason": "幂等重发需要模拟器管理面发布入口"}
        self._admin_reset()
        topic = f"{self.env.mqtt_topic_prefix}/business/production/WorkOrderReleased/v1"
        event_id = f"sim-evt-ct02-{self.run_id}"

        def action():
            status, payload, _ = self._request("POST", "/sim/v1/admin/mqtt/publish",
                                               body={"eventType": "WorkOrderReleased", "eventId": event_id, "duplicate": True})
            self._assert(status == 200, f"MQTT 重复发布失败：HTTP {status} {payload}")
            self._assert((payload.get("data") or {}).get("duplicate") is True, "响应 duplicate 标记应为 true")

        messages = self._mqtt_collect(topic, action, expected_min=2)
        self._assert(len(messages) >= 2, f"重复投递应收到 2 条消息，实际 {len(messages)}")
        ids = {m["payload"].get("id") for m in messages}
        self._assert(ids == {event_id}, f"重复投递事件 id 应一致：{ids}")
        return {"topic": topic, "eventId": event_id, "received": len(messages), "sameEventId": True,
                "note": "控制面 consumer_inbox 对同 eventId 的 DUPLICATE_IGNORED 去重由 PC-2 集成测试验证"}

    def case_mqtt_03(self) -> Optional[Dict[str, Any]]:
        if not self.env.mqtt_enabled:
            return {"status": "SKIPPED", "reason": "环境配置未启用 MQTT（mqtt.enabled=false）"}
        if not self.env.admin_enabled:
            return {"status": "SKIPPED", "reason": "乱序版本事件构造需要模拟器管理面发布入口"}
        self._admin_reset()
        topic = f"{self.env.mqtt_topic_prefix}/business/production/WorkOrderReleased/v1"
        event_v2 = f"sim-evt-ct03-v2-{self.run_id}"
        event_v1 = f"sim-evt-ct03-v1-{self.run_id}"

        def action():
            for event_id, version, status in ((event_v2, "2", "IN_PROGRESS"), (event_v1, "1", "RELEASED")):
                paid = {
                    "id": "wo-sim-2026-001", "workOrderId": "wo-sim-2026-001",
                    "workOrderCode": "WO-SIM-2026-001", "orderStatus": status,
                    "sourceVersion": version, "sourceRecordId": "wo-sim-2026-001",
                    "sourceSystem": "SIM-MES", "source": "simulated",
                    "dataOrigin": "simulation", "authorityStatus": "candidate_not_approved",
                }
                status_code, payload, _ = self._request(
                    "POST", "/sim/v1/admin/mqtt/publish",
                    body={"eventType": "WorkOrderReleased", "eventId": event_id, "payload": paid})
                self._assert(status_code == 200, f"乱序事件发布失败：HTTP {status_code} {payload}")

        messages = self._mqtt_collect(topic, action, expected_min=2)
        self._assert(len(messages) >= 2, f"应收到 2 条乱序版本事件，实际 {len(messages)}")
        ids = [m["payload"].get("id") for m in messages]
        self._assert(event_v2 in ids and event_v1 in ids, f"事件 id 不完整：{ids}")
        versions = [str((m["payload"].get("data") or {}).get("workOrder", {}).get("sourceVersion")) for m in messages]
        self._assert(versions[:2] == ["2", "1"], f"发布顺序应为版本 2 后版本 1，实际 {versions}")
        return {"topic": topic, "publishedVersions": versions[:2], "eventIds": [event_v2, event_v1],
                "note": "控制面 T02 对旧版本拒收由集成测试覆盖"}

    def case_mqtt_04(self) -> Optional[Dict[str, Any]]:
        if not self.env.mqtt_enabled:
            return {"status": "SKIPPED", "reason": "环境配置未启用 MQTT（mqtt.enabled=false）"}
        if not self.env.admin_enabled:
            return {"status": "SKIPPED", "reason": "MQTT 故障档需要模拟器管理面"}
        self._admin_reset()
        topic = f"{self.env.mqtt_topic_prefix}/business/production/WorkOrderReleased/v1"
        event_id = f"sim-evt-ct04-{self.run_id}"
        profile_id = f"ct-mqtt-dup-{self.run_id}"
        delay_profile = f"ct-mqtt-delay-{self.run_id}"
        try:
            self._admin_create_fault({
                "profileId": profile_id,
                "match": {"system": "MQTT", "operation": "publish", "requestId": "*"},
                "fault": {"type": "DUPLICATE_DELIVERY", "remainingCount": 1},
            })

            def action_dup():
                status, payload, headers = self._request("POST", "/sim/v1/admin/mqtt/publish",
                                                         body={"eventType": "WorkOrderReleased", "eventId": event_id})
                self._assert(status == 200, f"MQTT 故障发布失败：HTTP {status} {payload}")
                lower = {k.lower(): v for k, v in headers.items()}
                self._assert(lower.get("x-simulator-fault-type") == "DUPLICATE_DELIVERY", "缺少 DUPLICATE_DELIVERY 故障响应头")
                self._assert((payload.get("data") or {}).get("duplicate") is True, "故障档未触发重复投递")

            messages = self._mqtt_collect(topic, action_dup, expected_min=2)
            self._assert(len(messages) >= 2, f"DUPLICATE_DELIVERY 故障应产生 2 条消息，实际 {len(messages)}")
            self._assert({m["payload"].get("id") for m in messages} == {event_id}, "重复投递事件 id 应一致")
            # DELAY 故障：延迟 250ms 发布
            self._admin_create_fault({
                "profileId": delay_profile,
                "match": {"system": "MQTT", "operation": "publish", "requestId": "*"},
                "fault": {"type": "DELAY", "remainingCount": 1, "delayMs": 250},
            })

            def action_delay():
                started = time.time()
                status, payload, headers = self._request("POST", "/sim/v1/admin/mqtt/publish",
                                                         body={"eventType": "WorkOrderReleased", "eventId": f"sim-evt-ct04-delay-{self.run_id}"})
                elapsed = time.time() - started
                self._assert(status == 200, f"DELAY 故障发布失败：HTTP {status} {payload}")
                lower = {k.lower(): v for k, v in headers.items()}
                self._assert(lower.get("x-simulator-fault-type") == "DELAY", "缺少 DELAY 故障响应头")
                self._assert(elapsed >= 0.20, f"DELAY 故障未生效：耗时 {elapsed:.3f}s")
                self._mqtt_delay_seconds = elapsed

            action_delay()
            return {"duplicateReceived": len(messages), "delaySeconds": round(getattr(self, "_mqtt_delay_seconds", 0.0), 3),
                    "faultTypes": ["DUPLICATE_DELIVERY", "DELAY"]}
        finally:
            self._admin_delete_fault(profile_id)
            self._admin_delete_fault(delay_profile)

    # ---- 辅助 ----
    def _released_work_order_id(self) -> str:
        if self._context.get("released_work_order_id"):
            return self._context["released_work_order_id"]
        status, payload, _ = self._request("GET", "/sim/v1/erp/work-orders?page=1&page_size=100")
        self._assert(status == 200, f"读取工单列表失败：HTTP {status} {payload}")
        items = (self._assert_envelope(payload).get("data") or {}).get("items") or []
        for item in items:
            if item.get("orderStatus") == "RELEASED":
                self._context["released_work_order_id"] = str(item["workOrderId"])
                return self._context["released_work_order_id"]
        self._assert(False, "当前环境没有可用于写动作契约测试的 RELEASED 工单（请先 reset 或提供固定样例）")
        return ""

    def _load_site_config(self) -> Optional[Dict[str, Any]]:
        candidates: List[Path] = []
        if self.env.customer_site_config:
            candidates.append(Path(self.env.customer_site_config))
        repo_root = Path(__file__).resolve().parents[1]
        candidates.append(repo_root / "data" / "sites" / "test" / "config.json")
        for path in candidates:
            if path.exists():
                return json.loads(path.read_text(encoding="utf-8"))
        return None

    # ---- 执行入口 ----
    def run(self, *, include_mqtt: Optional[bool] = None) -> Dict[str, Any]:
        started_at = _now_iso()
        started = time.time()
        cases = [
            ("CT-REST-01", "REST", "正常读取工单分页（page/page_size）", self.case_rest_01),
            ("CT-REST-02", "REST", "增量读取并推进游标", self.case_rest_02),
            ("CT-REST-03", "REST", "写动作成功 + 相同幂等键重放", self.case_rest_03),
            ("CT-REST-04", "REST", "同幂等键不同请求体", self.case_rest_04),
            ("CT-REST-05", "REST", "TIMEOUT 故障档", self.case_rest_05),
            ("CT-REST-06", "REST", "BUSINESS_REJECT 故障档", self.case_rest_06),
            ("CT-REST-07", "REST", "AUTH_MISSING / AUTH_EXPIRED", self.case_rest_07),
            ("CT-REST-08", "REST", "reset 后比对 datasetSha256 并清空故障档/幂等缓存", self.case_rest_08),
            ("CT-CAP-01", "CONTROL_PLANE", "部分插件能力声明与健康检查", self.case_cap_01),
        ]
        mqtt_enabled = self.env.mqtt_enabled if include_mqtt is None else include_mqtt
        if mqtt_enabled:
            cases.extend([
                ("CT-MQTT-01", "MQTT", "正常事件发布（模拟来源标记与信封契约）", self.case_mqtt_01),
                ("CT-MQTT-02", "MQTT", "重复投递同 eventId", self.case_mqtt_02),
                ("CT-MQTT-03", "MQTT", "乱序旧 sourceVersion 事件", self.case_mqtt_03),
                ("CT-MQTT-04", "MQTT", "DUPLICATE_DELIVERY/DELAY 故障档", self.case_mqtt_04),
            ])
        else:
            skipped = [
                ("CT-MQTT-01", "MQTT", "正常事件发布（模拟来源标记与信封契约）"),
                ("CT-MQTT-02", "MQTT", "重复投递同 eventId"),
                ("CT-MQTT-03", "MQTT", "乱序旧 sourceVersion 事件"),
                ("CT-MQTT-04", "MQTT", "DUPLICATE_DELIVERY/DELAY 故障档"),
            ]
            results = []
            for cid, proto, scenario, fn in cases:
                results.append(self._result(cid, proto, scenario, fn))
            for cid, proto, scenario in skipped:
                results.append(CaseResult(cid, proto, scenario, "SKIPPED", 0.0,
                                          {"reason": "环境配置未启用 MQTT（mqtt.enabled=false）"}))
            return self._build_report(started_at, started, results)
        results = [self._result(cid, proto, scenario, fn) for cid, proto, scenario, fn in cases]
        return self._build_report(started_at, started, results)

    def _build_report(self, started_at: str, started: float, results: List[CaseResult]) -> Dict[str, Any]:
        if self.dataset_sha256 is None:
            try:
                status, payload, _ = self._request("GET", "/sim/v1/health", auth=False)
                if status == 200 and isinstance(payload, dict):
                    self.dataset_sha256 = (payload.get("data") or {}).get("datasetSha256")
            except Exception:  # noqa: BLE001
                pass
        summary = {
            "total": len(results),
            "passed": sum(1 for r in results if r.status == "PASS"),
            "failed": sum(1 for r in results if r.status == "FAIL"),
            "skipped": sum(1 for r in results if r.status == "SKIPPED"),
        }
        return {
            "reportVersion": REPORT_VERSION,
            "suiteVersion": SUITE_VERSION,
            "runId": self.run_id,
            "environment": self.env.to_public_dict(),
            "datasetSha256": self.dataset_sha256,
            "startedAt": started_at,
            "finishedAt": _now_iso(),
            "durationMs": round((time.time() - started) * 1000, 2),
            "summary": summary,
            "results": [r.to_dict() for r in results],
        }