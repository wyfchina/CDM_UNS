from pathlib import Path

import pytest

from control_plane.business_actions import BusinessActionService
from ledger.store import UnifiedLedgerStore


def test_business_action_idempotency_replays_same_result(tmp_path: Path) -> None:
    ledger = UnifiedLedgerStore(tmp_path / "ledger.db")
    service = BusinessActionService(ledger, environment="test", config_version="1.2.3")
    calls = 0

    def operation():
        nonlocal calls
        calls += 1
        return {"status": "done"}

    first = service.execute("ConfirmProduct", actor="operator-1", idempotency_key="req-1", request={"sn": "SN-1"}, operation=operation)
    replay = service.execute("ConfirmProduct", actor="operator-1", idempotency_key="req-1", request={"sn": "SN-1"}, operation=operation)

    assert first.result == replay.result == {"status": "done"}
    assert first.action_id == replay.action_id
    assert replay.replayed is True
    assert calls == 1

    with pytest.raises(ValueError, match="不同业务动作或请求内容"):
        service.execute("ConfirmProduct", actor="operator-1", idempotency_key="req-1", request={"sn": "SN-2"}, operation=operation)
    ledger.close()
