"""高敏操作前后快照（BEFORESTATE / AFTERSTATE）与链式 SHA-256 防篡改审计。"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from typing import Any
import uuid


GENESIS_HASH = "0" * 64


def canonical_json(data: Any) -> str:
    """将对象序列化为确定性紧凑 JSON，用于稳定计算 SHA-256。"""
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def compute_audit_sha256(
    *,
    tx_id: str,
    action: str,
    actor: str,
    target_kind: str,
    target_id: str,
    target_revision: str,
    before_state_json: str | None,
    after_state_json: str,
    prev_hash: str,
    recorded_at: str,
) -> str:
    """计算单条审计记录的链式 SHA-256 摘要。"""
    material = canonical_json(
        {
            "tx_id": tx_id,
            "action": action,
            "actor": actor,
            "target_kind": target_kind,
            "target_id": target_id,
            "target_revision": target_revision,
            "before_state_json": before_state_json,
            "after_state_json": after_state_json,
            "prev_hash": prev_hash,
            "recorded_at": recorded_at,
        }
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def write_audit_record(
    conn: sqlite3.Connection,
    *,
    tx_id: str,
    action: str,
    actor: str,
    target_kind: str,
    target_id: str,
    target_revision: str,
    before_state: dict[str, Any] | None,
    after_state: dict[str, Any],
    recorded_at: str,
) -> str:
    """在同一事务内追加一条带前后快照和前序哈希链的审计记录。"""
    row = conn.execute(
        "SELECT record_sha256 FROM audit_log ORDER BY audit_seq DESC LIMIT 1"
    ).fetchone()
    prev_hash = row[0] if row else GENESIS_HASH

    before_json = canonical_json(before_state) if before_state is not None else None
    after_json = canonical_json(after_state)
    digest = compute_audit_sha256(
        tx_id=tx_id,
        action=action,
        actor=actor,
        target_kind=target_kind,
        target_id=target_id,
        target_revision=target_revision,
        before_state_json=before_json,
        after_state_json=after_json,
        prev_hash=prev_hash,
        recorded_at=recorded_at,
    )
    audit_id = f"aud-{uuid.uuid4().hex[:16]}"
    conn.execute(
        """
        INSERT INTO audit_log (
            audit_id, tx_id, action, actor,
            target_kind, target_id, target_revision,
            before_state_json, after_state_json,
            prev_hash, record_sha256, recorded_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            audit_id,
            tx_id,
            action,
            actor,
            target_kind,
            target_id,
            target_revision,
            before_json,
            after_json,
            prev_hash,
            digest,
            recorded_at,
        ),
    )
    return digest


def verify_audit_chain(conn: sqlite3.Connection) -> tuple[bool, list[str]]:
    """逐行核验审计哈希链是否完整、未被篡改或删改。"""
    rows = conn.execute(
        """
        SELECT audit_seq, audit_id, tx_id, action, actor,
               target_kind, target_id, target_revision,
               before_state_json, after_state_json,
               prev_hash, record_sha256, recorded_at
        FROM audit_log
        ORDER BY audit_seq ASC
        """
    ).fetchall()

    errors: list[str] = []
    expected_prev = GENESIS_HASH
    for row in rows:
        (
            audit_seq,
            audit_id,
            tx_id,
            action,
            actor,
            target_kind,
            target_id,
            target_revision,
            before_json,
            after_json,
            prev_hash,
            record_sha256,
            recorded_at,
        ) = row
        if prev_hash != expected_prev:
            errors.append(
                f"audit_seq={audit_seq} ({audit_id}) prev_hash 断链：预期 {expected_prev}，实际 {prev_hash}"
            )
        recomputed = compute_audit_sha256(
            tx_id=tx_id,
            action=action,
            actor=actor,
            target_kind=target_kind,
            target_id=target_id,
            target_revision=target_revision,
            before_state_json=before_json,
            after_state_json=after_json,
            prev_hash=prev_hash,
            recorded_at=recorded_at,
        )
        if recomputed != record_sha256:
            errors.append(
                f"audit_seq={audit_seq} ({audit_id}) 摘要校验失败：存在历史快照或摘要篡改"
            )
        expected_prev = record_sha256

    return len(errors) == 0, errors
