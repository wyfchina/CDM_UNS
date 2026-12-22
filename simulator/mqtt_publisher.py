"""模拟器 MQTT 5.0 发布客户端（仅依赖 paho-mqtt，可独立运行）。"""

from __future__ import annotations

import threading
from typing import Any, Dict, Optional

from simulator.state import utc_now


class MqttPublisher:
    def __init__(self, *, host: str = "localhost", port: int = 1883, username: str = "simulator_mes",
                 password: str = "dev", timeout_sec: float = 3.0, enabled: bool = False) -> None:
        self.host = host
        self.port = port
        self.username = username
        self.password = password
        self.timeout_sec = timeout_sec
        self.enabled = enabled

    def publish(self, topic: str, envelope: Dict[str, Any], *, username: Optional[str] = None,
                client_id: Optional[str] = None) -> Dict[str, Any]:
        if not self.enabled:
            return {"published": False, "skipped": True, "reason": "MQTT publishing disabled by configuration", "topic": topic, "timestamp": utc_now()}
        try:
            import json
            import paho.mqtt.client as mqtt
            from paho.mqtt.enums import CallbackAPIVersion
        except Exception as exc:  # noqa: BLE001
            return {"published": False, "reason": f"paho-mqtt unavailable: {exc}", "topic": topic, "timestamp": utc_now()}

        connect_event = threading.Event()
        publish_event = threading.Event()
        box: Dict[str, Any] = {"connect": None, "puback": None}
        client = mqtt.Client(
            callback_api_version=CallbackAPIVersion.VERSION2,
            client_id=client_id or f"sim-pub-{self.username}-{utc_now()}",
            protocol=mqtt.MQTTv5,
        )
        client.username_pw_set(username or self.username, self.password)

        def on_connect(cli, userdata, flags, reason_code, properties):
            box["connect"] = str(reason_code)
            connect_event.set()

        def on_publish(cli, userdata, mid, reason_code, properties):
            box["puback"] = str(reason_code)
            publish_event.set()

        client.on_connect = on_connect
        client.on_publish = on_publish
        try:
            client.connect(self.host, self.port, keepalive=30)
            client.loop_start()
            if not connect_event.wait(timeout=self.timeout_sec):
                return {"published": False, "reason": "CONNECT_TIMEOUT", "topic": topic, "timestamp": utc_now()}
            if box["connect"] not in ("Success", "0"):
                return {"published": False, "reason": f"CONNECT_REFUSED:{box['connect']}", "topic": topic, "timestamp": utc_now()}
            payload = json.dumps(envelope, ensure_ascii=False).encode("utf-8")
            client.publish(topic, payload=payload, qos=1, retain=False)
            if not publish_event.wait(timeout=self.timeout_sec):
                return {"published": False, "reason": "PUBACK_TIMEOUT", "topic": topic, "timestamp": utc_now()}
            accepted = box["puback"] in ("Success", "No matching subscribers", "0", "16")
            return {
                "published": accepted, "reason": box["puback"], "topic": topic,
                "username": username or self.username, "eventId": envelope.get("id"),
                "timestamp": utc_now(),
            }
        except Exception as exc:  # noqa: BLE001
            return {"published": False, "reason": str(exc), "topic": topic, "timestamp": utc_now()}
        finally:
            try:
                client.loop_stop()
                client.disconnect()
            except Exception:  # noqa: BLE001
                pass