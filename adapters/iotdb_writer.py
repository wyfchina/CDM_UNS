"""Apache IoTDB REST v2 客户端与离线内存替身（支持 T01 幂等写入与区间检索）。"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Protocol

import httpx

from adapters.network_policy import proxy_hint, resolve_trust_env
from ledger.store import UnifiedLedgerStore


def iso_to_epoch_ms(ts_str: str) -> int:
    """将 RFC 3339 时间戳转为毫秒级 Unix 时间戳。"""
    normalized = ts_str[:-1] + "+00:00" if ts_str.endswith("Z") else ts_str
    return int(datetime.fromisoformat(normalized).astimezone(timezone.utc).timestamp() * 1000)


class IoTDBClientProtocol(Protocol):
    """IoTDB 写入与查询抽象接口。"""

    def ping(self) -> bool: ...

    def insert_record(
        self,
        *,
        device: str,
        timestamp_ms: int,
        measurements: list[str],
        data_types: list[str],
        values: list[Any],
    ) -> None: ...

    def count_points(self, device: str, measurement: str) -> int: ...


@dataclass
class InMemoryIoTDBClient:
    """供离线单元测试使用的内存 IoTDB 替身。"""

    series: dict[tuple[str, str], dict[int, Any]] = field(default_factory=dict)

    def ping(self) -> bool:
        return True

    def insert_record(
        self,
        *,
        device: str,
        timestamp_ms: int,
        measurements: list[str],
        data_types: list[str],
        values: list[Any],
    ) -> None:
        for m, v in zip(measurements, values):
            bucket = self.series.setdefault((device, m), {})
            bucket[timestamp_ms] = v

    def count_points(self, device: str, measurement: str) -> int:
        return len(self.series.get((device, measurement), {}))


class RestIoTDBClient:
    """对接真实 Apache IoTDB 容器（REST v2 /rest/v2/insertRecord & /rest/v2/query）。"""

    def __init__(
        self,
        base_url: str = "http://localhost:18080",
        username: str = "root",
        password: str = "root",
        timeout: float = 10.0,
        trust_env: bool | None = None,
        trustEnv: bool | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.auth = (username, password)
        self.timeout = timeout
        self.trust_env = resolve_trust_env(self.base_url, trust_env=trust_env, trustEnv=trustEnv)

    def _with_proxy_hint(self, exc: httpx.HTTPError) -> None:
        hint = proxy_hint()
        if hint and hint not in str(exc):
            exc.args = (f"{exc}{hint}",)

    def _get(self, path: str) -> httpx.Response:
        try:
            with httpx.Client(timeout=self.timeout, trust_env=self.trust_env) as client:
                return client.get(f"{self.base_url}{path}")
        except httpx.HTTPError as exc:
            self._with_proxy_hint(exc)
            raise

    def _post(self, path: str, *, json: dict[str, Any], auth: tuple[str, str] | None = None) -> httpx.Response:
        try:
            with httpx.Client(timeout=self.timeout, trust_env=self.trust_env) as client:
                return client.post(f"{self.base_url}{path}", json=json, auth=auth)
        except httpx.HTTPError as exc:
            self._with_proxy_hint(exc)
            raise

    def ping(self) -> bool:
        try:
            resp = self._get("/ping")
            return resp.status_code == 200
        except httpx.HTTPError:
            return False

    def insert_record(
        self,
        *,
        device: str,
        timestamp_ms: int,
        measurements: list[str],
        data_types: list[str],
        values: list[Any],
    ) -> None:
        # Apache IoTDB 1.3 REST v2 写入接口为 /rest/v2/insertTablet，values 按列 [measurement][row] 组织
        payload = {
            "is_aligned": False,
            "device": device,
            "timestamps": [timestamp_ms],
            "measurements": measurements,
            "data_types": data_types,
            "values": [[v] for v in values],
        }
        resp = self._post("/rest/v2/insertTablet", json=payload, auth=self.auth)
        resp.raise_for_status()
        body = resp.json()
        code = body.get("code")
        if code not in (200, 0, None):
            raise RuntimeError(f"IoTDB insertTablet 返回异常：{body}")

    def query_sql(self, sql: str) -> dict[str, Any]:
        resp = self._post("/rest/v2/query", json={"sql": sql}, auth=self.auth)
        resp.raise_for_status()
        return resp.json()

    def count_points(self, device: str, measurement: str) -> int:
        sql = f"SELECT count({measurement}) FROM {device}"
        try:
            body = self.query_sql(sql)
        except httpx.HTTPError:
            return 0
        values = body.get("values") or []
        if values and values[0] and values[0][0] is not None:
            return int(values[0][0])
        return 0


class IoTDBIngestionWorker:
    """结合 Consumer Inbox/Checkpoint（T01/T03）的 IoTDB 持久化 Worker。"""

    def __init__(
        self,
        *,
        ledger: UnifiedLedgerStore,
        iotdb_client: IoTDBClientProtocol,
        site_config: dict[str, Any],
        consumer_group: str = "iotdb-writer",
    ) -> None:
        self.ledger = ledger
        self.iotdb = iotdb_client
        self.site_config = site_config
        self.consumer_group = consumer_group
        self.root_prefix = site_config.get("iotdbRootPrefix", "root.cdm_uns.test.default")

    def ingest_metric_frame(self, topic: str, frame: dict[str, Any], event_id: str) -> bool:
        """幂等写入运行态 metric/state 帧并推进 Checkpoint。首次写入返回 True，重复返回 False。"""
        if not self.ledger.try_consume_inbox(
            consumer_group=self.consumer_group,
            event_id=event_id,
            idempotency_key=event_id,
            topic=topic,
        ):
            return False

        role_id = frame.get("roleId", "role-tightening-03").replace("-", "_")
        device = f"{self.root_prefix}.{role_id}"
        point_id = frame.get("pointId", "pt_station_state").replace("-", "_")
        ts_ms = iso_to_epoch_ms(frame["occurredAt"])

        if frame["dataClass"] == "metric":
            val = float(frame["value"])
            dtype = "DOUBLE"
            seq_no = int(frame.get("sequenceNumber", 1))
        else:
            val = str(frame["packmlState"])
            dtype = "TEXT"
            seq_no = 1

        self.iotdb.insert_record(
            device=device,
            timestamp_ms=ts_ms,
            measurements=[point_id],
            data_types=[dtype],
            values=[val],
        )
        self.ledger.advance_checkpoint(
            consumer_group=self.consumer_group,
            topic=topic,
            sequence_no=seq_no,
            event_id=event_id,
            occurred_at=frame["occurredAt"],
        )
        return True

    def ingest_parameter_event(self, topic: str, ce_envelope: dict[str, Any]) -> bool:
        """幂等消费 ProcessParameterRecorded CloudEvent 并落库 IoTDB。"""
        event_id = ce_envelope["id"]
        if not self.ledger.try_consume_inbox(
            consumer_group=self.consumer_group,
            event_id=event_id,
            idempotency_key=ce_envelope.get("idempotencykey"),
            topic=topic,
        ):
            return False

        param = ce_envelope["data"]["parameterRecord"]
        ptr = param["iotdbPointer"]
        self.iotdb.insert_record(
            device=ptr["devicePath"],
            timestamp_ms=int(ptr["timestampMs"]),
            measurements=[ptr["measurement"], "result_code"],
            data_types=["DOUBLE", "TEXT"],
            values=[float(param["measuredValue"]), str(param["resultCode"])],
        )
        cp = self.ledger.get_checkpoint(self.consumer_group, topic)
        next_seq = (cp["last_sequence_no"] + 1) if cp else 1
        self.ledger.advance_checkpoint(
            consumer_group=self.consumer_group,
            topic=topic,
            sequence_no=next_seq,
            event_id=event_id,
            occurred_at=param["occurredAt"],
        )
        return True
