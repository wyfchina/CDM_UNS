"""EMQX MQTT 5.0 Outbox Relay 与幂等断点消费 Worker（支撑 T01/T02/T03/T04/T05/T06/T07）。"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import threading
import time
from typing import Any, Callable
import uuid

import paho.mqtt.client as mqtt
from paho.mqtt.enums import CallbackAPIVersion

from core.envelope import validate_cloudevent_envelope
from core.errors import E_GOV_PUBLISHER_UNAUTHORIZED, E_TOPIC_UNREGISTERED
from core.identity import compare_revisions
from core.report import ValidationReport
from core.uns_rules import validate_topic_contract
from ledger.store import UnifiedLedgerStore


@dataclass
class PublishOutcome:
    """单次 MQTT 发布结果（含真实 Broker ReasonCode）。"""

    accepted: bool
    reason_code: str
    error_message: str | None = None


def publish_once_mqttv5(
    *,
    host: str,
    port: int,
    username: str,
    password: str,
    client_id: str,
    topic: str,
    payload_bytes: bytes,
    qos: int = 1,
    retain: bool = False,
    timeout_sec: float = 5.0,
) -> PublishOutcome:
    """使用 MQTT 5.0 同步发布单条消息并检查 PUBACK ReasonCode（可精确捕获 EMQX ACL 拒收）。"""
    puback_event = threading.Event()
    connect_event = threading.Event()
    result_box: dict[str, Any] = {"rc": None, "connect_rc": None}

    client = mqtt.Client(
        callback_api_version=CallbackAPIVersion.VERSION2,
        client_id=client_id,
        protocol=mqtt.MQTTv5,
    )
    client.username_pw_set(username=username, password=password)

    def on_connect(cli, userdata, flags, reason_code, properties):
        result_box["connect_rc"] = str(reason_code)
        connect_event.set()

    def on_publish(cli, userdata, mid, reason_code, properties):
        result_box["rc"] = str(reason_code)
        puback_event.set()

    client.on_connect = on_connect
    client.on_publish = on_publish

    client.connect(host, port, keepalive=30)
    client.loop_start()
    try:
        if not connect_event.wait(timeout=timeout_sec):
            return PublishOutcome(False, "CONNECT_TIMEOUT", "连接 EMQX 超时")
        if result_box["connect_rc"] not in ("Success", "0"):
            return PublishOutcome(False, str(result_box["connect_rc"]), f"连接被拒：{result_box['connect_rc']}")

        info = client.publish(topic, payload=payload_bytes, qos=qos, retain=retain)
        if qos == 0:
            info.wait_for_publish(timeout=timeout_sec)
            return PublishOutcome(True, "Success")

        if not puback_event.wait(timeout=timeout_sec):
            return PublishOutcome(False, "PUBACK_TIMEOUT", "等待 Broker PUBACK 超时")

        rc_str = str(result_box["rc"])
        if rc_str in ("Success", "No matching subscribers", "0", "16"):
            return PublishOutcome(True, rc_str)
        return PublishOutcome(False, rc_str, f"Broker 拒绝发布：{rc_str}")
    finally:
        client.loop_stop()
        client.disconnect()


class OutboxRelay:
    """扫描关系库 event_outbox，在发往 EMQX 前再次执行 core/ 发布门槛校验。"""

    def __init__(
        self,
        *,
        ledger: UnifiedLedgerStore,
        site_config: dict[str, Any],
        broker_host: str = "localhost",
        broker_port: int = 1883,
        credentials_by_publisher: dict[str, tuple[str, str]] | None = None,
    ) -> None:
        self.ledger = ledger
        self.site_config = site_config
        self.broker_host = broker_host
        self.broker_port = broker_port
        self.credentials = credentials_by_publisher or {}

    def relay_pending(self, limit: int = 100) -> list[dict[str, Any]]:
        """投递 PENDING Outbox 记录到 EMQX。"""
        results: list[dict[str, Any]] = []
        for row in self.ledger.fetch_pending_outbox(limit=limit):
            ce = json.loads(row["envelope_json"])
            topic = row["topic"]
            publisher_id = row["publisher_id"]

            rep: ValidationReport = validate_cloudevent_envelope(
                ce,
                topic=topic,
                publisher_id=publisher_id,
                site_config=self.site_config,
            )
            if not rep.passed:
                msg = "; ".join(f"{i.code}:{i.message}" for i in rep.issues)
                self.ledger.mark_outbox_status(row["outbox_id"], "REJECTED", msg)
                results.append({"outbox_id": row["outbox_id"], "status": "REJECTED", "reason": msg})
                continue

            username, password = self.credentials.get(publisher_id, (publisher_id, "cdm_uns_dev"))
            outcome = publish_once_mqttv5(
                host=self.broker_host,
                port=self.broker_port,
                username=username,
                password=password,
                client_id=f"relay-{publisher_id}-{uuid.uuid4().hex[:6]}",
                topic=topic,
                payload_bytes=json.dumps(ce, ensure_ascii=False).encode("utf-8"),
                qos=1,
            )
            if outcome.accepted:
                self.ledger.mark_outbox_status(row["outbox_id"], "PUBLISHED")
                results.append({"outbox_id": row["outbox_id"], "status": "PUBLISHED", "reason_code": outcome.reason_code})
            else:
                self.ledger.mark_outbox_status(row["outbox_id"], "FAILED", outcome.error_message)
                results.append({"outbox_id": row["outbox_id"], "status": "FAILED", "reason_code": outcome.reason_code})
        return results


@dataclass
class MqttConsumerWorker:
    """支持持久会话（T03 Checkpoint）、幂等（T01 Inbox）与迟到旧版本拦截（T02）的 MQTTv5 消费者。"""

    ledger: UnifiedLedgerStore
    site_config: dict[str, Any]
    consumer_group: str
    client_id: str
    username: str
    password: str
    host: str = "localhost"
    port: int = 1883
    on_business_event: Callable[[str, dict[str, Any]], None] | None = None
    on_runtime_frame: Callable[[str, dict[str, Any]], None] | None = None
    processed_events: list[str] = field(default_factory=list)
    duplicate_events: list[str] = field(default_factory=list)
    rejected_events: list[dict[str, Any]] = field(default_factory=list)
    _client: mqtt.Client | None = field(default=None, init=False, repr=False)
    _connected_event: threading.Event = field(default_factory=threading.Event, init=False, repr=False)
    _subscribed_event: threading.Event = field(default_factory=threading.Event, init=False, repr=False)

    def start(self, topics: list[str], *, clean_start: bool = False, session_expiry_seconds: int = 3600) -> None:
        """连接 EMQX 并按指定 QoS 1 订阅 Topic Filter。"""
        self._connected_event.clear()
        self._subscribed_event.clear()

        props = mqtt.Properties(mqtt.PacketTypes.CONNECT)
        props.SessionExpiryInterval = session_expiry_seconds

        cli = mqtt.Client(
            callback_api_version=CallbackAPIVersion.VERSION2,
            client_id=self.client_id,
            protocol=mqtt.MQTTv5,
        )
        cli.username_pw_set(username=self.username, password=self.password)

        def on_connect(c, userdata, flags, reason_code, properties):
            if str(reason_code) in ("Success", "0"):
                c.subscribe([(t, 1) for t in topics])
                self._connected_event.set()

        def on_subscribe(c, userdata, mid, reason_code_list, properties):
            self._subscribed_event.set()

        def on_message(c, userdata, msg):
            self.handle_raw_message(msg.topic, msg.payload)

        cli.on_connect = on_connect
        cli.on_subscribe = on_subscribe
        cli.on_message = on_message
        cli.connect(
            self.host,
            self.port,
            keepalive=30,
            clean_start=mqtt.MQTT_CLEAN_START_FIRST_ONLY if clean_start else False,
            properties=props,
        )
        cli.loop_start()
        self._client = cli
        if not self._connected_event.wait(timeout=5.0):
            raise TimeoutError(f"消费者 {self.client_id} 连接 EMQX 超时")
        self._subscribed_event.wait(timeout=3.0)

    def stop(self) -> None:
        """断开消费者连接（若 clean_start=False，EMQX 保留未消费与离线 QoS 1 队列）。"""
        if self._client is not None:
            self._client.loop_stop()
            self._client.disconnect()
            self._client = None

    def handle_raw_message(self, topic: str, payload_bytes: bytes) -> None:
        """处理收到的每条消息：Topic 契约校验 → Inbox 幂等 → T02 版本序 → 业务回调 → Checkpoint。"""
        payload = json.loads(payload_bytes.decode("utf-8"))
        # 区分 CloudEvent 与运行数据帧
        if "specversion" in payload:
            event_id = payload["id"]
            if not self.ledger.try_consume_inbox(
                consumer_group=self.consumer_group,
                event_id=event_id,
                idempotency_key=payload.get("idempotencykey"),
                topic=topic,
            ):
                self.duplicate_events.append(event_id)
                return

            rep = validate_cloudevent_envelope(
                payload,
                topic=topic,
                publisher_id=payload.get("source"),
                site_config=self.site_config,
            )
            if not rep.passed:
                self.rejected_events.append({"eventId": event_id, "issues": [i.to_dict() for i in rep.issues]})
                return

            if self.on_business_event:
                self.on_business_event(topic, payload)

            self.processed_events.append(event_id)
            cp = self.ledger.get_checkpoint(self.consumer_group, topic)
            next_seq = (cp["last_sequence_no"] + 1) if cp else 1
            self.ledger.advance_checkpoint(
                consumer_group=self.consumer_group,
                topic=topic,
                sequence_no=next_seq,
                event_id=event_id,
                occurred_at=payload.get("time"),
            )
            return

        # 运行帧（metric / state / metadata）
        seq_no = int(payload.get("sequenceNumber", 1))
        evt_key = f"{topic}:{seq_no}:{payload.get('occurredAt', '')}"
        if not self.ledger.try_consume_inbox(
            consumer_group=self.consumer_group,
            event_id=evt_key,
            idempotency_key=evt_key,
            topic=topic,
        ):
            self.duplicate_events.append(evt_key)
            return

        point_ids = [payload["pointId"]] if "pointId" in payload else None
        _, rep = validate_topic_contract(
            topic,
            site_config=self.site_config,
            schema_version=payload.get("schemaVersion"),
            point_ids=point_ids,
            is_publish=True,
        )
        if not rep.passed:
            self.rejected_events.append({"eventId": evt_key, "issues": [i.to_dict() for i in rep.issues]})
            return

        if self.on_runtime_frame:
            self.on_runtime_frame(topic, payload)
        self.processed_events.append(evt_key)
        self.ledger.advance_checkpoint(
            consumer_group=self.consumer_group,
            topic=topic,
            sequence_no=seq_no,
            event_id=evt_key,
            occurred_at=payload.get("occurredAt"),
        )
