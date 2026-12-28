"""W3-03：FDL 实绩窗口聚合只读接口测试。"""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from control_plane.fdl_calibration import (
    E_FDL_INVALID_FILTER,
    E_FDL_INVALID_WINDOW,
    FDLCalibrationError,
    aggregate_fdl_calibration_window,
    query_fdl_calibration_from_ledger,
    validate_calibration_window_params,
)
from ledger.store import UnifiedLedgerStore

WINDOW_START = "2026-12-28T00:00:00Z"
WINDOW_END = "2026-12-28T01:00:00Z"


def _execution(
    ident: str,
    *,
    role_id: str = "role-a",
    operation_def_id: str = "op-a",
    data_origin: str = "production",
    authority_status: str = "approved",
    execution_state: str = "COMPLETED",
    unit_mode: str | None = None,
    phase_executions: list[dict[str, Any]] | None = None,
    **extra: Any,
) -> dict[str, Any]:
    execution: dict[str, Any] = {
        "kind": "OperationExecution",
        "id": ident,
        "revision": "rev-001",
        "dataOrigin": data_origin,
        "authorityStatus": authority_status,
        "temporalGroup": "historical_current_state",
        "executionState": execution_state,
        "roleRef": {"kind": "ManufacturingRole", "id": role_id, "revision": "rev-001"},
        "operationDefRef": {
            "kind": "OperationDefinition",
            "id": operation_def_id,
            "revision": "rev-001",
        },
        "occurredAt": "2026-12-28T00:10:00Z",
    }
    if unit_mode is not None:
        execution["unitMode"] = unit_mode
    if phase_executions is not None:
        execution["phaseExecutions"] = phase_executions
    execution.update(extra)
    return execution


def _phase(
    phase_code: str,
    start: str | None,
    end: str | None,
    *,
    state: str = "COMPLETED",
    result_code: str | None = "PASS",
) -> dict[str, Any]:
    phase: dict[str, Any] = {
        "phaseCode": phase_code,
        "sequenceNo": 1,
        "phaseName": phase_code,
        "executionState": state,
    }
    if start is not None:
        phase["startedAt"] = start
    if end is not None:
        phase["completedAt"] = end
    if result_code is not None:
        phase["resultCode"] = result_code
    return phase


def _state_frame(
    asset_id: str,
    occurred_at: str,
    packml_state: str,
    *,
    role_id: str = "role-a",
    unit_mode: str | None = None,
    reason_code: str | None = None,
    data_origin: str = "production",
    authority_status: str = "approved",
) -> dict[str, Any]:
    frame: dict[str, Any] = {
        "dataClass": "state",
        "schemaVersion": "0.3.0",
        "roleId": role_id,
        "assetId": asset_id,
        "packmlState": packml_state,
        "qualityCode": "Good",
        "dataOrigin": data_origin,
        "authorityStatus": authority_status,
        "occurredAt": occurred_at,
        "receivedAt": occurred_at,
    }
    if unit_mode is not None:
        frame["unitMode"] = unit_mode
    if reason_code is not None:
        frame["stateReasonCode"] = reason_code
    return frame


def _cycle_executions() -> list[dict[str, Any]]:
    samples = [
        ("exec-c1", "00:10:00", "00:10:10"),
        ("exec-c2", "00:11:00", "00:11:20"),
        ("exec-c3", "00:12:00", "00:12:30"),
        ("exec-c4", "00:13:00", "00:13:40"),
    ]
    return [
        _execution(
            ident,
            phase_executions=[
                _phase(
                    "PH-A",
                    f"2026-12-28T{start}Z",
                    f"2026-12-28T{end}Z",
                )
            ],
        )
        for ident, start, end in samples
    ]


def _find_bucket(
    feed: dict[str, Any],
    *,
    role_id: str | None,
    operation_def_id: str | None,
    phase_code: str | None,
    unit_mode: str,
) -> dict[str, Any]:
    matches = [
        bucket
        for bucket in feed["buckets"]
        if bucket["roleId"] == role_id
        and bucket["operationDefId"] == operation_def_id
        and bucket["phaseCode"] == phase_code
        and bucket["unitMode"] == unit_mode
    ]
    assert len(matches) == 1, feed["buckets"]
    return matches[0]


def test_cycle_time_exact_metrics_and_feed_sha_stability() -> None:
    executions = _cycle_executions()
    feed = aggregate_fdl_calibration_window(
        window_start=WINDOW_START,
        window_end=WINDOW_END,
        executions=executions,
    )
    bucket = _find_bucket(
        feed,
        role_id="role-a",
        operation_def_id="op-a",
        phase_code="PH-A",
        unit_mode="UNKNOWN",
    )
    stats = bucket["cycleTimeSec"]
    assert stats["sampleCount"] == 4
    assert stats["min"] == 10.0
    assert stats["p50"] == 25.0
    assert stats["p90"] == 37.0
    assert stats["mean"] == 25.0
    assert stats["stdDev"] == pytest.approx(math.sqrt(125.0))
    assert feed["calibrationFeedVersion"] == "fdl-calibration/v1"
    assert feed["isProductionCalibration"] is True
    assert feed["dataQualitySummary"] == {
        "excludedNonProductionCount": 0,
        "invalidSampleCount": 0,
    }
    # 重复计算字节级一致
    feed_again = aggregate_fdl_calibration_window(
        window_start=WINDOW_START,
        window_end=WINDOW_END,
        executions=executions,
    )
    assert feed_again == feed
    payload_without_sha = {k: v for k, v in feed.items() if k != "feedSha256"}
    canonical = json.dumps(
        payload_without_sha,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    assert feed["feedSha256"] == hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def test_changeover_time_from_setup_phase_and_changeover_state_interval() -> None:
    operation_def = {
        "kind": "OperationDefinition",
        "id": "op-a",
        "revision": "rev-001",
        "dataOrigin": "production",
        "authorityStatus": "approved",
        "phases": [
            {
                "phaseCode": "PH-SETUP",
                "sequenceNo": 1,
                "phaseName": "换型准备",
                "phaseType": "SETUP",
            }
        ],
    }
    executions = [
        _execution(
            "exec-s1",
            unit_mode="Changeover",
            phase_executions=[
                _phase(
                    "PH-SETUP",
                    "2026-12-28T00:10:00Z",
                    "2026-12-28T00:10:12Z",
                    result_code=None,
                )
            ],
        ),
        _execution(
            "exec-s2",
            unit_mode="Changeover",
            phase_executions=[
                _phase(
                    "PH-SETUP",
                    "2026-12-28T00:11:00Z",
                    "2026-12-28T00:11:18Z",
                    result_code=None,
                )
            ],
        ),
    ]
    frames = [
        _state_frame("asset-1", "2026-12-28T00:20:00Z", "Execute", unit_mode="Changeover"),
        _state_frame("asset-1", "2026-12-28T00:20:15Z", "Execute", unit_mode="Production"),
    ]
    feed = aggregate_fdl_calibration_window(
        window_start=WINDOW_START,
        window_end=WINDOW_END,
        executions=executions,
        state_frames=frames,
        operation_definitions=[operation_def],
    )
    setup_bucket = _find_bucket(
        feed,
        role_id="role-a",
        operation_def_id="op-a",
        phase_code="PH-SETUP",
        unit_mode="Changeover",
    )
    assert setup_bucket["changeoverTimeSec"] == {
        "sampleCount": 2,
        "mean": 15.0,
        "p50": 15.0,
        "p90": pytest.approx(17.4),
    }
    assert setup_bucket["cycleTimeSec"]["sampleCount"] == 2

    state_bucket = _find_bucket(
        feed,
        role_id="role-a",
        operation_def_id=None,
        phase_code=None,
        unit_mode="Changeover",
    )
    assert state_bucket["changeoverTimeSec"]["sampleCount"] == 1
    assert state_bucket["changeoverTimeSec"]["mean"] == 15.0


def test_yield_metrics_phase_and_parameter_records_and_zero_evaluated() -> None:
    executions = [
        _execution(
            "exec-y1",
            phase_executions=[
                _phase("PH-Y", "2026-12-28T00:10:00Z", "2026-12-28T00:10:10Z", result_code="PASS"),
                _phase("PH-Z", "2026-12-28T00:11:00Z", "2026-12-28T00:11:10Z", result_code="NA"),
            ],
        ),
        _execution(
            "exec-y2",
            phase_executions=[
                _phase("PH-Y", "2026-12-28T00:12:00Z", "2026-12-28T00:12:10Z", result_code="PASS"),
                _phase("PH-Z", "2026-12-28T00:13:00Z", "2026-12-28T00:13:10Z", result_code="SKIPPED"),
            ],
        ),
        _execution(
            "exec-y3",
            phase_executions=[
                _phase("PH-Y", "2026-12-28T00:14:00Z", "2026-12-28T00:14:10Z", result_code="FAIL"),
            ],
        ),
    ]
    params = [
        {
            "kind": "ProcessParameterRecord",
            "id": "param-1",
            "revision": "rev-001",
            "dataOrigin": "production",
            "authorityStatus": "approved",
            "roleRef": {"kind": "ManufacturingRole", "id": "role-a", "revision": "rev-001"},
            "executionRef": {
                "kind": "OperationExecution",
                "id": "exec-y1",
                "revision": "rev-001",
            },
            "measuredValue": 32.15,
            "resultCode": "PASS",
            "phaseCode": "PH-Y",
            "occurredAt": "2026-12-28T00:10:05Z",
        }
    ]
    feed = aggregate_fdl_calibration_window(
        window_start=WINDOW_START,
        window_end=WINDOW_END,
        executions=executions,
        parameter_records=params,
    )
    bucket_y = _find_bucket(
        feed,
        role_id="role-a",
        operation_def_id="op-a",
        phase_code="PH-Y",
        unit_mode="UNKNOWN",
    )
    # PH-Y：2 PASS + 1 FAIL（工步）+ 1 PASS（实测）= 3 PASS / 1 FAIL
    assert bucket_y["yieldMetrics"] == {
        "passCount": 3,
        "failCount": 1,
        "evaluatedCount": 4,
        "firstPassYield": 0.75,
    }
    bucket_z = _find_bucket(
        feed,
        role_id="role-a",
        operation_def_id="op-a",
        phase_code="PH-Z",
        unit_mode="UNKNOWN",
    )
    assert bucket_z["yieldMetrics"] == {
        "passCount": 0,
        "failCount": 0,
        "evaluatedCount": 0,
        "firstPassYield": None,
    }


def test_packml_reliability_exact_and_zero_fault() -> None:
    frames = [
        _state_frame("asset-a", "2026-12-28T00:00:00Z", "Execute"),
        _state_frame("asset-a", "2026-12-28T00:00:20Z", "Holding", reason_code="JAM"),
        _state_frame("asset-a", "2026-12-28T00:00:30Z", "Held", reason_code="JAM"),
        _state_frame("asset-a", "2026-12-28T00:00:40Z", "Execute"),
        _state_frame("asset-a", "2026-12-28T00:01:00Z", "Suspended", reason_code="SENSOR"),
        _state_frame("asset-a", "2026-12-28T00:01:15Z", "Execute"),
        _state_frame("asset-a", "2026-12-28T00:02:00Z", "Execute"),
        _state_frame("asset-b", "2026-12-28T00:00:00Z", "Execute"),
        _state_frame("asset-b", "2026-12-28T00:01:00Z", "Execute"),
    ]
    feed = aggregate_fdl_calibration_window(
        window_start=WINDOW_START,
        window_end="2026-12-28T00:02:00Z",
        executions=[],
        state_frames=frames,
    )
    by_asset = {item["assetId"]: item for item in feed["reliabilityByAsset"]}
    assert list(by_asset.keys()) == ["asset-a", "asset-b"]

    asset_a = by_asset["asset-a"]
    assert asset_a["executeSec"] == pytest.approx(85.0)
    assert asset_a["abnormalIncidentCount"] == 2
    assert asset_a["totalDowntimeSec"] == pytest.approx(35.0)
    assert asset_a["recoveredIncidentCount"] == 2
    assert asset_a["meanRecoverySec"] == pytest.approx(17.5)
    assert asset_a["mttrSec"] == pytest.approx(17.5)
    assert asset_a["mtbfSec"] == pytest.approx(42.5)
    assert asset_a["availability"] == pytest.approx(85.0 / 120.0)
    assert asset_a["topReasons"] == [
        {"stateReasonCode": "JAM", "incidentCount": 1, "downtimeSec": pytest.approx(20.0)},
        {"stateReasonCode": "SENSOR", "incidentCount": 1, "downtimeSec": pytest.approx(15.0)},
    ]

    asset_b = by_asset["asset-b"]
    assert asset_b["executeSec"] == pytest.approx(120.0)
    assert asset_b["abnormalIncidentCount"] == 0
    assert asset_b["totalDowntimeSec"] == 0.0
    assert asset_b["recoveredIncidentCount"] == 0
    assert asset_b["meanRecoverySec"] is None
    assert asset_b["mttrSec"] is None
    assert asset_b["mtbfSec"] is None
    assert asset_b["availability"] == pytest.approx(1.0)
    assert asset_b["topReasons"] == []


def test_source_isolation_excludes_non_production_and_candidate_records() -> None:
    base_executions = _cycle_executions()
    baseline = aggregate_fdl_calibration_window(
        window_start=WINDOW_START,
        window_end=WINDOW_END,
        executions=base_executions,
    )
    polluted = [
        *base_executions,
        _execution(
            "exec-sim",
            data_origin="simulation",
            phase_executions=[
                _phase("PH-A", "2026-12-28T00:20:00Z", "2026-12-28T00:21:30Z")
            ],
        ),
        _execution(
            "exec-demo",
            data_origin="synthetic_demo",
            authority_status="field_verified",
            phase_executions=[
                _phase("PH-A", "2026-12-28T00:22:00Z", "2026-12-28T00:22:05Z")
            ],
        ),
        _execution(
            "exec-candidate",
            data_origin="production",
            authority_status="candidate_not_approved",
            phase_executions=[
                _phase("PH-A", "2026-12-28T00:23:00Z", "2026-12-28T00:23:02Z")
            ],
        ),
    ]
    filtered = aggregate_fdl_calibration_window(
        window_start=WINDOW_START,
        window_end=WINDOW_END,
        executions=polluted,
    )
    assert filtered["isProductionCalibration"] is True
    assert filtered["dataQualitySummary"]["excludedNonProductionCount"] == 3
    assert filtered["buckets"] == baseline["buckets"]
    assert filtered["reliabilityByAsset"] == baseline["reliabilityByAsset"]

    permissive = aggregate_fdl_calibration_window(
        window_start=WINDOW_START,
        window_end=WINDOW_END,
        executions=polluted,
        allow_non_production=True,
    )
    assert permissive["isProductionCalibration"] is False
    assert permissive["dataQualitySummary"]["excludedNonProductionCount"] == 0
    assert _find_bucket(
        permissive,
        role_id="role-a",
        operation_def_id="op-a",
        phase_code="PH-A",
        unit_mode="UNKNOWN",
    )["cycleTimeSec"]["sampleCount"] == 7


def test_window_and_filter_validation_negative_cases() -> None:
    assert validate_calibration_window_params(WINDOW_START, WINDOW_END).passed
    # Python 3.10 末尾 Z/z 兼容
    assert validate_calibration_window_params(
        "2026-12-28T00:00:00z", "2026-12-28T01:00:00z"
    ).passed

    bad_start = validate_calibration_window_params(
        "not-a-time", WINDOW_END
    )
    assert not bad_start.passed and bad_start.has_code(E_FDL_INVALID_WINDOW)

    naive = validate_calibration_window_params(
        "2026-12-28T00:00:00", WINDOW_END
    )
    assert not naive.passed and naive.has_code(E_FDL_INVALID_WINDOW)

    reversed_window = validate_calibration_window_params(WINDOW_END, WINDOW_START)
    assert not reversed_window.passed and reversed_window.has_code(E_FDL_INVALID_WINDOW)

    equal_window = validate_calibration_window_params(WINDOW_START, WINDOW_START)
    assert not equal_window.passed and equal_window.has_code(E_FDL_INVALID_WINDOW)

    bad_filter = validate_calibration_window_params(
        WINDOW_START, WINDOW_END, role_id="   ", operation_def_id=123
    )
    assert not bad_filter.passed and bad_filter.has_code(E_FDL_INVALID_FILTER)

    with pytest.raises(FDLCalibrationError) as exc_info:
        aggregate_fdl_calibration_window(
            window_start=WINDOW_END,
            window_end=WINDOW_START,
            executions=[],
        )
    assert isinstance(exc_info.value, ValueError)
    assert exc_info.value.code == E_FDL_INVALID_WINDOW


def test_invalid_samples_and_legacy_execution_aggregation() -> None:
    executions = [
        _execution("exec-legacy", execution_state="COMPLETED", startedAt="2026-12-28T00:10:00Z", completedAt="2026-12-28T00:10:30Z", resultCode="PASS"),
        _execution(
            "exec-inverted",
            phase_executions=[
                _phase("PH-BAD", "2026-12-28T00:20:30Z", "2026-12-28T00:20:10Z", result_code="PASS")
            ],
        ),
        _execution(
            "exec-naive-tz",
            phase_executions=[
                _phase("PH-NAIVE", "2026-12-28T00:21:00", "2026-12-28T00:21:10", result_code="FAIL")
            ],
        ),
        _execution(
            "exec-nan-param",
            execution_state="RUNNING",
            phase_executions=[],
        ),
    ]
    params = [
        {
            "kind": "ProcessParameterRecord",
            "id": "param-bad",
            "revision": "rev-001",
            "dataOrigin": "production",
            "authorityStatus": "approved",
            "roleId": "role-a",
            "operationDefId": "op-a",
            "measuredValue": True,
            "resultCode": "PASS",
            "occurredAt": "2026-12-28T00:10:00Z",
        }
    ]
    feed = aggregate_fdl_calibration_window(
        window_start=WINDOW_START,
        window_end=WINDOW_END,
        executions=executions,
        parameter_records=params,
    )
    assert feed["dataQualitySummary"]["invalidSampleCount"] == 3
    legacy_bucket = _find_bucket(
        feed,
        role_id="role-a",
        operation_def_id="op-a",
        phase_code=None,
        unit_mode="UNKNOWN",
    )
    assert legacy_bucket["cycleTimeSec"]["sampleCount"] == 1
    assert legacy_bucket["cycleTimeSec"]["mean"] == 30.0
    assert legacy_bucket["yieldMetrics"]["passCount"] == 1
    assert legacy_bucket["yieldMetrics"]["failCount"] == 0
    # 时间倒挂、缺时区样本不污染其他 bucket 指标
    for bucket in feed["buckets"]:
        if bucket["phaseCode"] in {"PH-BAD", "PH-NAIVE"}:
            assert bucket["cycleTimeSec"]["sampleCount"] == 0
            assert bucket["cycleTimeSec"]["mean"] is None
            assert bucket["yieldMetrics"]["evaluatedCount"] == 0


def _snapshot_database(db_path: Path) -> dict[str, str]:
    conn = sqlite3.connect(str(db_path))
    try:
        table_rows = conn.execute(
            """
            SELECT name FROM sqlite_master
            WHERE type = 'table' AND name NOT LIKE 'sqlite_%'
            ORDER BY name ASC
            """
        ).fetchall()
        snapshot: dict[str, str] = {}
        for (table_name,) in table_rows:
            rows = conn.execute(f'SELECT * FROM "{table_name}" ORDER BY rowid ASC').fetchall()
            normalized = [list(row) for row in rows]
            encoded = json.dumps(
                normalized,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
                default=repr,
            ).encode("utf-8")
            snapshot[str(table_name)] = hashlib.sha256(encoded).hexdigest()
        return snapshot
    finally:
        conn.close()


def _insert_cdm_object(store: UnifiedLedgerStore, payload: dict[str, Any], recorded_at: str) -> None:
    store.conn.execute(
        """
        INSERT INTO cdm_objects (
            kind, id, revision, external_version, mapping_ref, data_origin,
            authority_status, temporal_group, source_system, source_record_id,
            source_location, content_sha256, occurred_at, received_at,
            recorded_at, payload_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            payload["kind"],
            payload["id"],
            payload["revision"],
            None,
            None,
            payload["dataOrigin"],
            payload["authorityStatus"],
            "historical_current_state",
            "MES",
            f"SRC-{payload['id']}",
            None,
            None,
            payload["occurredAt"],
            payload["occurredAt"],
            recorded_at,
            json.dumps(payload, ensure_ascii=False),
        ),
    )


def test_query_fdl_calibration_from_ledger_is_strictly_readonly(tmp_path: Path) -> None:
    db_path = tmp_path / "fdl_readonly.db"
    store = UnifiedLedgerStore(db_path)
    try:
        op_def = {
            "kind": "OperationDefinition",
            "id": "op-a",
            "revision": "rev-001",
            "dataOrigin": "production",
            "authorityStatus": "approved",
            "temporalGroup": "historical_current_state",
            "occurredAt": "2026-12-28T00:00:00Z",
            "phases": [
                {
                    "phaseCode": "PH-SETUP",
                    "sequenceNo": 1,
                    "phaseName": "换型",
                    "phaseType": "SETUP",
                }
            ],
        }
        execution = _execution(
            "exec-ledger",
            phase_executions=[
                _phase(
                    "PH-SETUP",
                    "2026-12-28T00:10:00Z",
                    "2026-12-28T00:10:10Z",
                    result_code="PASS",
                )
            ],
        )
        execution["occurredAt"] = "2026-12-28T00:10:00Z"
        param_record = {
            "kind": "ProcessParameterRecord",
            "id": "param-ledger",
            "revision": "rev-001",
            "dataOrigin": "production",
            "authorityStatus": "approved",
            "temporalGroup": "historical_current_state",
            "roleRef": {"kind": "ManufacturingRole", "id": "role-a", "revision": "rev-001"},
            "operationDefRef": {
                "kind": "OperationDefinition",
                "id": "op-a",
                "revision": "rev-001",
            },
            "executionRef": {
                "kind": "OperationExecution",
                "id": "exec-ledger",
                "revision": "rev-001",
            },
            "measuredValue": 12.5,
            "resultCode": "PASS",
            "phaseCode": "PH-SETUP",
            "occurredAt": "2026-12-28T00:10:05Z",
        }
        _insert_cdm_object(store, op_def, "2026-12-28T00:00:01Z")
        _insert_cdm_object(store, execution, "2026-12-28T00:10:01Z")
        _insert_cdm_object(store, param_record, "2026-12-28T00:10:06Z")
        store.conn.execute("CREATE TABLE IF NOT EXISTS state_frames (payload_json TEXT NOT NULL)")
        store.conn.execute(
            "INSERT INTO state_frames (payload_json) VALUES (?)",
            (
                json.dumps(
                    _state_frame(
                        "asset-ledger",
                        "2026-12-28T00:10:00Z",
                        "Execute",
                    ),
                    ensure_ascii=False,
                ),
            ),
        )
        # 模拟既有 FDL 只追加记录，验证查询前后不篡改任何表
        store.append_fdl_record(
            record_type="OUTCOME",
            source_actor_type="SYSTEM",
            actor_id="fdl-test",
            target_kind="OperationExecution",
            target_id="exec-ledger",
            summary="窗口校准只读基线",
        )

        before = _snapshot_database(db_path)
        feed = query_fdl_calibration_from_ledger(
            store,
            window_start="2026-12-28T00:00:00Z",
            window_end="2026-12-28T00:11:00Z",
        )
        after = _snapshot_database(db_path)
        assert after == before

        bucket = _find_bucket(
            feed,
            role_id="role-a",
            operation_def_id="op-a",
            phase_code="PH-SETUP",
            unit_mode="UNKNOWN",
        )
        assert bucket["cycleTimeSec"]["sampleCount"] == 1
        assert bucket["cycleTimeSec"]["mean"] == 10.0
        assert bucket["changeoverTimeSec"]["sampleCount"] == 1
        assert bucket["changeoverTimeSec"]["mean"] == 10.0
        assert bucket["yieldMetrics"]["passCount"] == 2
        assert bucket["yieldMetrics"]["evaluatedCount"] == 2
        assert bucket["yieldMetrics"]["firstPassYield"] == 1.0
        assert len(feed["reliabilityByAsset"]) == 1
        assert feed["reliabilityByAsset"][0]["assetId"] == "asset-ledger"
        assert feed["reliabilityByAsset"][0]["executeSec"] == 60.0
    finally:
        store.close()


def test_filters_and_consecutive_changeover_interval_merge() -> None:
    executions = [
        _execution(
            "exec-a",
            role_id="role-a",
            operation_def_id="op-a",
            phase_executions=[
                _phase("PH-A", "2026-12-28T00:10:00Z", "2026-12-28T00:10:10Z")
            ],
        ),
        _execution(
            "exec-b",
            role_id="role-b",
            operation_def_id="op-b",
            phase_executions=[
                _phase("PH-B", "2026-12-28T00:10:00Z", "2026-12-28T00:10:20Z")
            ],
        ),
    ]
    frames = [
        _state_frame("asset-1", "2026-12-28T00:20:00Z", "Execute", unit_mode="Changeover"),
        _state_frame("asset-1", "2026-12-28T00:20:10Z", "Execute", unit_mode="Changeover"),
        _state_frame("asset-1", "2026-12-28T00:20:25Z", "Execute", unit_mode="Production"),
    ]
    feed = aggregate_fdl_calibration_window(
        window_start=WINDOW_START,
        window_end=WINDOW_END,
        executions=executions,
        state_frames=frames,
        role_id="role-a",
    )
    assert {bucket["roleId"] for bucket in feed["buckets"] if bucket["operationDefId"] is not None} == {
        "role-a"
    }
    state_bucket = _find_bucket(
        feed,
        role_id="role-a",
        operation_def_id=None,
        phase_code=None,
        unit_mode="Changeover",
    )
    # 两个连续 Changeover 帧合并为单个 25 秒连续区间样本
    assert state_bucket["changeoverTimeSec"] == {
        "sampleCount": 1,
        "mean": 25.0,
        "p50": 25.0,
        "p90": 25.0,
    }

    filtered_op = aggregate_fdl_calibration_window(
        window_start=WINDOW_START,
        window_end=WINDOW_END,
        executions=executions,
        operation_def_id="op-b",
    )
    assert [bucket["operationDefId"] for bucket in filtered_op["buckets"]] == ["op-b"]
