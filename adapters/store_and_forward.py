"""采集连接级本地断网缓冲队列（Store and Forward）。

职责边界说明：
- 本队列属于第 4 层边缘采集连接缓冲（应对设备与网关/上游暂态断网），落盘于本地 SQLite；
- 业务级防丢与幂等由统一关系账本的 event_outbox + consumer_inbox + consumer_checkpoint 保障，
  两层互补、互不替代。
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from typing import Any, Callable


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


class StoreAndForwardQueue:
    """本地持久化断网缓冲队列，支持容量上限管控与恢复按序冲洗。"""

    def __init__(self, db_path: Path | str, *, max_pending: int = 5000) -> None:
        self.db_path = str(db_path)
        self.max_pending = max_pending
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        with self.conn:
            self.conn.execute(
                """
                CREATE TABLE IF NOT EXISTS saf_buffer (
                    seq_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    message_key TEXT NOT NULL UNIQUE,
                    topic TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    enqueued_at TEXT NOT NULL,
                    status TEXT NOT NULL CHECK (status IN ('PENDING', 'DRAINED', 'FAILED')) DEFAULT 'PENDING',
                    retry_count INTEGER NOT NULL DEFAULT 0,
                    last_error TEXT,
                    drained_at TEXT
                )
                """
            )

    def close(self) -> None:
        self.conn.close()

    def pending_count(self) -> int:
        row = self.conn.execute("SELECT COUNT(*) FROM saf_buffer WHERE status = 'PENDING'").fetchone()
        return int(row[0]) if row else 0

    def enqueue(self, *, message_key: str, topic: str, payload: dict[str, Any]) -> bool:
        """断网时写入本地磁盘队列；相同 message_key 去重不重复入队。"""
        if self.pending_count() >= self.max_pending:
            raise RuntimeError(f"StoreAndForward 缓冲已达上限 {self.max_pending} 条，停止写入以保护边缘磁盘")
        existing = self.conn.execute(
            "SELECT 1 FROM saf_buffer WHERE message_key = ?",
            (message_key,),
        ).fetchone()
        if existing is not None:
            return False
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO saf_buffer (message_key, topic, payload_json, enqueued_at, status)
                VALUES (?, ?, ?, ?, 'PENDING')
                """,
                (message_key, topic, json.dumps(payload, ensure_ascii=False), _utc_now()),
            )
        return True

    def drain_to(
        self,
        sink_fn: Callable[[str, dict[str, Any]], bool],
        *,
        limit: int = 200,
    ) -> dict[str, int]:
        """网络恢复后按入队顺序回放并标记已冲刷记录。"""
        rows = self.conn.execute(
            """
            SELECT seq_id, message_key, topic, payload_json
            FROM saf_buffer
            WHERE status = 'PENDING'
            ORDER BY seq_id ASC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()

        drained = 0
        failed = 0
        for row in rows:
            payload = json.loads(row["payload_json"])
            try:
                ok = sink_fn(row["topic"], payload)
            except Exception as exc:  # noqa: BLE001
                ok = False
                err_msg = str(exc)
            else:
                err_msg = None if ok else "sink returned False"

            with self.conn:
                if ok:
                    self.conn.execute(
                        "UPDATE saf_buffer SET status = 'DRAINED', drained_at = ? WHERE seq_id = ?",
                        (_utc_now(), row["seq_id"]),
                    )
                    drained += 1
                else:
                    self.conn.execute(
                        "UPDATE saf_buffer SET retry_count = retry_count + 1, last_error = ? WHERE seq_id = ?",
                        (err_msg, row["seq_id"]),
                    )
                    failed += 1
        return {"drained": drained, "failed": failed, "remainingPending": self.pending_count()}

    def stats(self) -> dict[str, Any]:
        """返回缓冲队列各状态统计（供运维看板展示）。"""
        rows = self.conn.execute(
            "SELECT status, COUNT(*) AS cnt FROM saf_buffer GROUP BY status"
        ).fetchall()
        counts = {r["status"]: int(r["cnt"]) for r in rows}
        return {
            "pending": counts.get("PENDING", 0),
            "drained": counts.get("DRAINED", 0),
            "failed": counts.get("FAILED", 0),
            "maxPending": self.max_pending,
        }
