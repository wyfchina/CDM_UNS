from pathlib import Path

import pytest

from control_plane.integration import IntegrationService
from ledger.store import UnifiedLedgerStore


def test_integration_call_retry_audit_and_idempotency(tmp_path: Path) -> None:
    ledger = UnifiedLedgerStore(tmp_path / "ledger.db")
    service = IntegrationService(ledger, environment="test", config_version="1.0.0")
    calls = 0

    def flaky(operation, payload):
        nonlocal calls
        calls += 1
        if calls < 2:
            raise RuntimeError("temporary MES timeout")
        return {"workOrderId": payload["workOrderId"], "accepted": True}

    service.register_connector("mes", system_kind="MES", connector_type="mock", handler=flaky, mapping_version="mes-v2")
    result = service.invoke("mes", "adopt-work-order", {"workOrderId": "WO-1"}, actor="operator", idempotency_key="call-1")
    replay = service.invoke("mes", "adopt-work-order", {"workOrderId": "WO-1"}, actor="operator", idempotency_key="call-1")

    assert result.status == "SUCCEEDED"
    assert result.attempts == 2
    assert replay.replayed is True
    assert calls == 2
    assert ledger.conn.execute("SELECT COUNT(*) FROM integration_calls").fetchone()[0] == 1
    assert ledger.conn.execute("SELECT COUNT(*) FROM audit_log WHERE action = 'INTEGRATION_CALL'").fetchone()[0] == 1

    with pytest.raises(ValueError, match="不同的集成调用"):
        service.invoke("mes", "start-operation", {"workOrderId": "WO-1"}, actor="operator", idempotency_key="call-1")
    ledger.close()
