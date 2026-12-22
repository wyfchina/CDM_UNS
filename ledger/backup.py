"""SQLite 账本备份、校验与恢复（ADR 0002 B5）。

- 备份：使用 SQLite 在线 backup API，可安全用于 WAL 模式，不接受直接拷贝数据库文件；
- 恢复：替换前对备份执行 ``PRAGMA integrity_check``，替换后再次校验并执行冒烟查询；
- 恢复会清理目标库残留的 ``-wal`` / ``-shm`` 文件，避免旧 WAL 污染。
"""

from __future__ import annotations

from datetime import datetime, timezone
import os
from pathlib import Path
import shutil
import sqlite3
from typing import Any


def _utc_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def verify_database(db_path: Path | str) -> dict[str, Any]:
    """对 SQLite 文件执行完整性检查与最小冒烟统计。"""
    path = Path(db_path)
    if not path.exists():
        raise FileNotFoundError(f"数据库文件不存在：{path}")
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall()]
        migrations = 0
        if "schema_migrations" in tables:
            migrations = int(conn.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0])
    finally:
        conn.close()
    return {"path": str(path), "integrity": integrity, "ok": integrity == "ok", "tableCount": len(tables), "migrationCount": migrations}


def backup_database(db_path: Path | str, backup_dir: Path | str | None = None, *, label: str = "backup") -> dict[str, Any]:
    """使用 SQLite backup API 生成带时间戳的一致性备份。"""
    source_path = Path(db_path).resolve()
    if not source_path.exists():
        raise FileNotFoundError(f"数据库文件不存在：{source_path}")
    target_dir = Path(backup_dir).resolve() if backup_dir else source_path.parent / "backups"
    target_dir.mkdir(parents=True, exist_ok=True)
    stamp = _utc_stamp()
    target_path = target_dir / f"{source_path.stem}_{label}_{stamp}.sqlite"
    suffix = 1
    while target_path.exists():
        target_path = target_dir / f"{source_path.stem}_{label}_{stamp}_{suffix}.sqlite"
        suffix += 1
    src = sqlite3.connect(f"file:{source_path}?mode=ro", uri=True)
    dst = sqlite3.connect(target_path)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    check = verify_database(target_path)
    if not check["ok"]:
        target_path.unlink(missing_ok=True)
        raise RuntimeError(f"备份完整性校验失败：{check['integrity']}")
    return {
        "backupPath": str(target_path),
        "sizeBytes": target_path.stat().st_size,
        "integrity": check["integrity"],
        "tableCount": check["tableCount"],
        "migrationCount": check["migrationCount"],
        "createdAt": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }


def restore_database(backup_path: Path | str, db_path: Path | str) -> dict[str, Any]:
    """校验备份后恢复目标数据库，并执行恢复后冒烟校验。"""
    backup = Path(backup_path).resolve()
    target = Path(db_path).resolve()
    pre_check = verify_database(backup)
    if not pre_check["ok"]:
        raise ValueError(f"备份文件完整性校验失败，拒绝恢复：{pre_check['integrity']}")
    target.parent.mkdir(parents=True, exist_ok=True)
    for suffix in ("-wal", "-shm"):
        Path(f"{target}{suffix}").unlink(missing_ok=True)
    tmp_target = target.with_suffix(target.suffix + ".restore-tmp")
    shutil.copyfile(backup, tmp_target)
    os.replace(tmp_target, target)
    post_check = verify_database(target)
    if not post_check["ok"]:
        raise RuntimeError(f"恢复后数据库完整性校验失败：{post_check['integrity']}")
    return {"restored": True, "from": str(backup), "to": str(target), "integrity": post_check["integrity"],
            "tableCount": post_check["tableCount"], "migrationCount": post_check["migrationCount"]}