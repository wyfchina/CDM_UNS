"""SQLite 串行化连接代理。

为候选版提供确定的单写者语义：
- 同一连接上的写事务通过进程内可重入锁串行化；
- 最外层事务使用 ``BEGIN IMMEDIATE``，嵌套事务使用 ``SAVEPOINT``；
- 连接以 autocommit 模式打开（``isolation_level=None``），事务边界完全由上下文管理器控制。
"""

from __future__ import annotations

import sqlite3
import threading
from typing import Any, Iterable, Sequence


class SerializedConnection:
    """线程安全的 sqlite3.Connection 代理（支持嵌套保存点）。"""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn
        self._lock = threading.RLock()
        self._depth = 0

    @property
    def raw(self) -> sqlite3.Connection:
        """返回底层原始连接，仅用于迁移脚本或备份等受控场景。"""
        return self._conn

    @property
    def in_transaction(self) -> bool:
        return bool(self._conn.in_transaction)

    def _savepoint(self) -> str:
        return f"sp_{self._depth}"

    def execute(self, sql: str, parameters: Sequence[Any] | Iterable[Any] = ()) -> sqlite3.Cursor:
        with self._lock:
            return self._conn.execute(sql, parameters)

    def executemany(self, sql: str, seq_of_parameters: Iterable[Sequence[Any]]) -> sqlite3.Cursor:
        with self._lock:
            return self._conn.executemany(sql, seq_of_parameters)

    def executescript(self, sql_script: str) -> sqlite3.Cursor:
        with self._lock:
            return self._conn.executescript(sql_script)

    def cursor(self) -> sqlite3.Cursor:
        with self._lock:
            return self._conn.cursor()

    def commit(self) -> None:
        with self._lock:
            self._conn.commit()

    def rollback(self) -> None:
        with self._lock:
            self._conn.rollback()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def __enter__(self) -> "SerializedConnection":
        self._lock.acquire()
        try:
            if self._depth == 0:
                self._conn.execute("BEGIN IMMEDIATE")
            else:
                self._conn.execute(f"SAVEPOINT {self._savepoint()}")
            self._depth += 1
            return self
        except BaseException:
            self._lock.release()
            raise

    def __exit__(self, exc_type: Any, exc: BaseException | None, tb: Any) -> bool:
        self._depth -= 1
        try:
            if self._depth == 0:
                if exc_type is None:
                    self._conn.execute("COMMIT")
                else:
                    try:
                        self._conn.execute("ROLLBACK")
                    except sqlite3.Error:
                        pass
            else:
                name = self._savepoint()
                if exc_type is None:
                    self._conn.execute(f"RELEASE SAVEPOINT {name}")
                else:
                    self._conn.execute(f"ROLLBACK TO SAVEPOINT {name}")
                    self._conn.execute(f"RELEASE SAVEPOINT {name}")
        finally:
            self._lock.release()
        return False

    def __getattr__(self, item: str) -> Any:
        return getattr(self._conn, item)