"""统一的制造业务动作边界（PC-1：事务一致性、失败幂等持久化、最小权限校验）。"""

from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
from typing import Any, Callable
import uuid

from control_plane.authorization import authorize_action, resolve_actor_role
from ledger.audit import write_audit_record
from ledger.store import UnifiedLedgerStore

_CURRENT_ACTION_ID: ContextVar[str | None] = ContextVar("cdm_current_action_id", default=None)


def current_action_id() -> str | None:
    """返回当前业务动作执行上下文中的 actionId，供同事务血缘记录读取。"""
    return _CURRENT_ACTION_ID.get()


@dataclass
class ActionResult:
    action_id: str
    action: str
    actor: str
    occurred_at: str
    result: Any
    replayed: bool = False
    status: str = "SUCCEEDED"


class _ActionRejected(Exception):
    """内部哨兵：用于回滚操作内的半成品写入并持久化 REJECTED 结果。"""


class BusinessActionService:
    """统一执行边界：动作身份、权限、幂等、事务原子性、失败结果持久化与审计。"""

    def __init__(self, ledger: UnifiedLedgerStore, *, environment: str, config_version: str) -> None:
        self.ledger = ledger
        self.environment = environment
        self.config_version = config_version
        self.ledger.conn.execute(
            """CREATE TABLE IF NOT EXISTS business_action_requests (
                idempotency_key TEXT PRIMARY KEY, action_id TEXT NOT NULL,
                action TEXT NOT NULL, request_sha256 TEXT NOT NULL,
                result_json TEXT NOT NULL, occurred_at TEXT NOT NULL,
                actor TEXT NOT NULL, config_version TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'SUCCEEDED', error_json TEXT)"""
        )
        self.ledger.conn.execute(
            """CREATE TABLE IF NOT EXISTS material_consumptions (
                consumption_id TEXT PRIMARY KEY, product_sn_id TEXT NOT NULL,
                work_order_id TEXT NOT NULL, material_lot_id TEXT NOT NULL,
                work_point_code TEXT NOT NULL, consumed_quantity REAL NOT NULL,
                unit_of_measure TEXT NOT NULL, actor TEXT NOT NULL,
                occurred_at TEXT NOT NULL, source_record_id TEXT NOT NULL,
                source_system TEXT, source_version TEXT, external_call_id TEXT,
                action_id TEXT, recorded_at TEXT)"""
        )

    def execute(self, action: str, *, actor: str, idempotency_key: str | None,
                request: dict[str, Any], operation: Callable[[], Any],
                role: str | None = None) -> ActionResult:
        if not actor.strip():
            raise ValueError("业务动作必须提供责任主体 actor")
        key = (idempotency_key or f"{action}:{uuid.uuid4().hex}").strip()
        if not key:
            raise ValueError("幂等键不能为空")
        request_hash = hashlib.sha256(
            json.dumps(request, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
        ).hexdigest()
        effective_role = resolve_actor_role(actor, role=role)

        failure_exc: Exception | None = None
        action_result: ActionResult | None = None
        with self.ledger.conn:
            row = self.ledger.conn.execute(
                "SELECT * FROM business_action_requests WHERE idempotency_key = ?", (key,)
            ).fetchone()
            if row:
                if row["action"] != action or row["request_sha256"] != request_hash:
                    raise ValueError("幂等键已用于不同业务动作或请求内容")
                stored_status = row["status"] if "status" in row.keys() and row["status"] else "SUCCEEDED"
                return ActionResult(
                    row["action_id"], action, row["actor"], row["occurred_at"],
                    json.loads(row["result_json"]), True, stored_status,
                )

            auth_report = authorize_action(effective_role, action, actor=actor)
            action_id, occurred_at = f"act-{uuid.uuid4().hex[:12]}", _now()
            if not auth_report.passed:
                payload = {"business": None, "report": auth_report.to_dict()}
                status = "REJECTED"
            else:
                status = "SUCCEEDED"
                payload = None
                token = _CURRENT_ACTION_ID.set(action_id)
                try:
                    with self.ledger.conn:  # 保存点：拒绝或异常时回滚操作内半成品写入
                        result = operation()
                        if isinstance(result, tuple) and len(result) == 2:
                            business, report = result
                            payload = {"business": business, "report": report.to_dict()}
                            if not report.passed:
                                raise _ActionRejected()
                        else:
                            payload = result
                except _ActionRejected:
                    status = "REJECTED"
                except Exception as exc:  # noqa: BLE001 - 失败结果按幂等键持久化后再抛出
                    status = "FAILED"
                    payload = {"business": None, "error": str(exc), "errorType": type(exc).__name__}
                    failure_exc = exc
                finally:
                    _CURRENT_ACTION_ID.reset(token)

            encoded = json.dumps(payload, ensure_ascii=False, default=str)
            error_json = None if status != "FAILED" else json.dumps(
                {"message": str(failure_exc), "type": type(failure_exc).__name__}, ensure_ascii=False
            )
            self.ledger.conn.execute(
                "INSERT INTO business_action_requests VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (key, action_id, action, request_hash, encoded, occurred_at, actor, self.config_version, status, error_json),
            )
            write_audit_record(
                self.ledger.conn,
                tx_id=f"tx-{uuid.uuid4().hex[:12]}",
                action="EXECUTE_BUSINESS_ACTION",
                actor=actor,
                target_kind="BusinessAction",
                target_id=action_id,
                target_revision=self.config_version,
                before_state=None,
                after_state={
                    "action": action, "actor": actor, "role": effective_role,
                    "status": status, "requestSha256": request_hash, "occurredAt": occurred_at,
                },
                recorded_at=occurred_at,
            )
            action_result = ActionResult(action_id, action, actor, occurred_at, payload, False, status)

        if failure_exc is not None:
            raise failure_exc
        assert action_result is not None
        return action_result


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")