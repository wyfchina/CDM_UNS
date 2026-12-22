"""结构化 JSON 行日志（PC-5-06）。

日志只记录运行元数据（请求路径、状态码、耗时、环境、部署、角色等），
不记录请求体、Authorization 头、Cookie、凭据密文或明文。
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import threading
from typing import Any

_LOCK = threading.Lock()
_SENSITIVE_KEY_MARKERS = (
    "secret", "password", "token", "api_key", "apikey", "authorization",
    "ciphertext", "cookie", "set-cookie",
)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _safe_value(key: str, value: Any) -> Any:
    lower = key.lower()
    if any(marker in lower for marker in _SENSITIVE_KEY_MARKERS):
        return "***"
    if isinstance(value, dict):
        return {str(k): _safe_value(str(k), v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_safe_value(key, item) for item in value]
    return value


def log_path(runtime_dir: Path | str) -> Path:
    return Path(runtime_dir) / "logs" / "control_plane.jsonl"


def append_structured_log(runtime_dir: Path | str, event: str, *, level: str = "INFO", **fields: Any) -> dict[str, Any]:
    """向 runtime_dir/logs/control_plane.jsonl 追加一条 JSON 日志并返回该记录。"""
    record: dict[str, Any] = {
        "timestamp": utc_now(),
        "level": str(level).upper(),
        "event": event,
        "service": "cdm-uns-control-plane",
    }
    for key, value in fields.items():
        if value is None:
            continue
        record[str(key)] = _safe_value(str(key), value)
    path = log_path(runtime_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record, ensure_ascii=False, sort_keys=True, default=str)
    with _LOCK:
        with path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    return record


def read_structured_logs(runtime_dir: Path | str, *, limit: int = 100) -> list[dict[str, Any]]:
    path = log_path(runtime_dir)
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()
    records: list[dict[str, Any]] = []
    for line in lines[-max(1, int(limit)):]:
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):
            records.append(item)
    return records