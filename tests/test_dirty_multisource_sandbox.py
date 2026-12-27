"""v0.7 多库异构源与脏数据压力沙盘专项测试。

覆盖：
- 通用只读 SQL 视图连接器的只读边界、authorizer、复合游标分页、轻量钩子与错误返回；
- 5 套异构源库与 D01–D15 确定性沙盘运行器、报告指标与三条验收红线；
- D04 时间质量、D14 单位换算、D15 检验映射等业务辅助函数。
"""

from __future__ import annotations

import json
import sqlite3
import tempfile
from pathlib import Path
from typing import Any

import pytest

from adapters.sql_readonly import SqlReadonlyConfigError, SqlReadonlyConnectorPlugin
from control_plane.integration import IntegrationCallError
from scripts.run_dirty_sandbox import run_sandbox
from simulator.dirty_db_sandbox import (
    D14_UNIT_CONVERSION,
    DEFAULT_D04_THRESHOLDS,
    PLM_ALLOWED_UNITS,
    SANDBOX_DISCLAIMER,
    SANDBOX_SEED,
    SCENARIO_IDS,
    aggregate_material_consumptions,
    apply_fix,
    canonicalize_work_order_ref,
    create_sandbox_connector,
    evaluate_measurement_time_quality,
    map_inspection_sheet,
    reset_sandbox_dbs,
    sandbox_db_paths,
    source_input_digest,
)

ROOT_DIR = Path(__file__).resolve().parents[1]


# ----------------------------------------------------------------------
# 测试库辅助
# ----------------------------------------------------------------------
def _make_test_db(path: Path) -> Path:
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE T (
            ID INTEGER PRIMARY KEY,
            NAME TEXT,
            TS TEXT,
            VER TEXT,
            TOL TEXT
        );
        CREATE TABLE SECRET (ID INTEGER PRIMARY KEY, VAL TEXT);
        """
    )
    conn.executemany(
        "INSERT INTO T (ID, NAME, TS, VER, TOL) VALUES (?, ?, ?, ?, ?)",
        [
            (1, "  ＡＢＣ  ", "2026-12-23 09:15:00", "1", "32.0±1.5 N·m"),
            (2, "  WO-02  ", "2026-12-23 09:15:01", "2", "N/A"),
            (3, "PLAIN", "2026-12-23 09:15:02", "3", "32.0±1.5 Nm"),
        ],
    )
    conn.execute("INSERT INTO SECRET (ID, VAL) VALUES (1, 'secret')")
    conn.commit()
    conn.close()
    return path


def _queries(sql: str, **overrides: Any) -> dict[str, dict[str, Any]]:
    spec: dict[str, Any] = {
        "sql": sql,
        "recordIdColumn": "ID",
        "sourceTable": "T",
    }
    spec.update(overrides)
    return {"q": spec}


@pytest.fixture()
def sample_db(tmp_path: Path) -> Path:
    return _make_test_db(tmp_path / "sample.db")


# ----------------------------------------------------------------------
# Stage 1：只读 SQL 视图连接器安全边界
# ----------------------------------------------------------------------
@pytest.mark.parametrize(
    "bad_sql",
    [
        "DELETE FROM T",
        "UPDATE T SET NAME = 'x'",
        "INSERT INTO T (ID, NAME) VALUES (99, 'x')",
        "DROP TABLE T",
        "PRAGMA table_info(T)",
        "CREATE TABLE X (A TEXT)",
        "SELECT ID FROM T; DELETE FROM T",
        "SELECT ID FROM T; SELECT NAME FROM T",
        "WITH x AS (SELECT ID FROM T) DELETE FROM T",
    ],
)
def test_sql_readonly_rejects_write_management_and_multistatement(sample_db: Path, bad_sql: str) -> None:
    with pytest.raises(SqlReadonlyConfigError):
        SqlReadonlyConnectorPlugin(
            sample_db,
            queries=_queries(bad_sql),
            allowed_tables={"T": ["ID", "NAME", "TS", "VER", "TOL"]},
        )


def test_sql_readonly_accepts_single_trailing_semicolon_and_blocks_unauthorized_table_column(sample_db: Path) -> None:
    allowed = {"T": ["ID", "NAME", "TS", "VER", "TOL"]}
    plugin = SqlReadonlyConnectorPlugin(
        sample_db,
        queries=_queries("SELECT ID, NAME FROM T;"),
        allowed_tables=allowed,
    )
    assert plugin.read("q")["items"][0]["ID"] == 1

    with pytest.raises(SqlReadonlyConfigError):
        SqlReadonlyConnectorPlugin(
            sample_db,
            queries=_queries("SELECT ID, VAL FROM SECRET"),
            allowed_tables=allowed,
        )
    with pytest.raises(SqlReadonlyConfigError):
        SqlReadonlyConnectorPlugin(
            sample_db,
            queries=_queries("SELECT ID, VER FROM T"),
            allowed_tables={"T": ["ID", "NAME"]},
        )
    # 未显式允许的 SQL 函数或管理动作被 authorizer 拒绝
    with pytest.raises(SqlReadonlyConfigError):
        SqlReadonlyConnectorPlugin(
            sample_db,
            queries=_queries("SELECT ID, load_extension('x') AS EXT FROM T"),
            allowed_tables=allowed,
        )


def test_sql_readonly_like_and_readonly_cte(sample_db: Path) -> None:
    allowed = {"T": ["ID", "NAME", "TS", "VER", "TOL"]}
    plugin = SqlReadonlyConnectorPlugin(
        sample_db,
        queries={
            "like": {
                "sql": "SELECT ID, NAME FROM T WHERE NAME LIKE '%WO%'",
                "recordIdColumn": "ID",
                "sourceTable": "T",
            },
            "cte": {
                "sql": "WITH x AS (SELECT ID, NAME FROM T WHERE ID <= 2) SELECT ID, NAME FROM x",
                "recordIdColumn": "ID",
                "sourceTable": "T",
            },
        },
        allowed_tables=allowed,
    )
    assert [item["ID"] for item in plugin.read("like")["items"]] == [2]
    assert [item["ID"] for item in plugin.read("cte")["items"]] == [1, 2]

    with pytest.raises(SqlReadonlyConfigError):
        SqlReadonlyConnectorPlugin(
            sample_db,
            queries={"cte": _queries("WITH x AS (SELECT ID, NAME FROM T) SELECT ID, NAME FROM x")},
            allowed_tables=allowed,
            allow_cte=False,
        )


def test_sql_readonly_readonly_uri_and_health(sample_db: Path) -> None:
    allowed = {"T": ["ID", "NAME"]}
    plugin = SqlReadonlyConnectorPlugin(sample_db, queries=_queries("SELECT ID, NAME FROM T"), allowed_tables=allowed)
    assert plugin.uri.startswith("file:") and plugin.uri.endswith("?mode=ro")
    health = plugin.health_check()
    assert health["status"] == "HEALTHY" and health["readOnly"] is True
    assert health["capabilities"] == ["read", "incremental", "health"]
    # 外部源库文件不应因只读插件调用产生任何变化
    before = sample_db.read_bytes()
    plugin.read("q")
    assert sample_db.read_bytes() == before


def test_sql_readonly_max_rows_and_item_shape(sample_db: Path) -> None:
    allowed = {"T": ["ID", "NAME"]}
    plugin = SqlReadonlyConnectorPlugin(
        sample_db,
        queries={
            "limit": {
                "sql": "SELECT ID, NAME FROM T",
                "recordIdColumn": "ID",
                "sourceTable": "T",
                "maxRows": 2,
                "pageSize": 2,
            },
            "one": {
                "sql": "SELECT ID, NAME FROM T",
                "recordIdColumn": "ID",
                "sourceTable": "T",
                "shape": "item",
                "filters": {"id": "ID"},
            },
        },
        allowed_tables=allowed,
    )
    with pytest.raises(IntegrationCallError) as exc_info:
        plugin.read("limit")
    assert exc_info.value.code == "E_RESULT_LIMIT_EXCEEDED"
    one = plugin.read("one", {"id": 2})
    assert isinstance(one, dict) and one["ID"] == 2 and one["NAME"].strip() == "WO-02"
    with pytest.raises(IntegrationCallError) as missing:
        plugin.read("one", {"id": 999})
    assert missing.value.code == "E_NOT_FOUND"


def test_sql_readonly_hooks_trim_fullwidth_localize_and_tolerance(sample_db: Path) -> None:
    allowed = {"T": ["ID", "NAME", "TS", "VER", "TOL"]}
    plugin = SqlReadonlyConnectorPlugin(
        sample_db,
        queries=_queries(
            "SELECT ID, NAME, TS, VER, TOL FROM T ORDER BY ID",
            cursorTimeColumn="TS",
            cursorTimeFormat="local",
            sourceVersionColumn="VER",
            incremental=True,
            hooks=[
                {"hook": "trim", "column": "NAME"},
                {"hook": "fullwidth_to_halfwidth", "column": "NAME"},
                {"hook": "localize_to_utc", "column": "TS", "timezone": "Asia/Shanghai"},
                {"hook": "parse_tolerance_text", "column": "TOL", "allowedUnits": PLM_ALLOWED_UNITS},
            ],
        ),
        allowed_tables=allowed,
    )
    result = plugin.incremental("q", None, {})
    items = {item["payload"]["ID"]: item["payload"] for item in result["items"]}
    assert items[1]["NAME"] == "ABC"
    assert items[1]["TS"] == "2026-12-23T01:15:00Z"
    assert items[1]["TOL"] == {
        "targetValue": 32.0,
        "lowerLimit": 30.5,
        "upperLimit": 33.5,
        "engineeringUnit": "N·m",
    }
    assert items[2]["TOL"] == "N/A"
    assert items[2]["_normalizationErrors"][0]["field"] == "TOL"
    assert items[2]["_normalizationErrors"][0]["hook"] == "parse_tolerance_text"
    assert items[2]["_normalizationErrors"][0]["code"] == "E_MAPPING_VALIDATION"
    assert items[3]["TOL"] == "32.0±1.5 Nm"
    assert items[3]["_normalizationErrors"][0]["code"] == "E_MAPPING_VALIDATION"
    assert items[1]["sourceLocation"]["sourceDb"] == sample_db.name
    assert items[1]["sourceLocation"]["sourceRecordId"] == "1"
    assert items[1]["sourceLocation"]["sourceVersion"] == "1"
    assert result["watermark"] == "2026-12-23 09:15:02"


def test_sql_readonly_localize_utc_dst_ambiguity_and_require_tz(tmp_path: Path) -> None:
    db = tmp_path / "dst.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE D (ID INTEGER PRIMARY KEY, TS TEXT)")
    conn.executemany(
        "INSERT INTO D (ID, TS) VALUES (?, ?)",
        [
            (1, "2026-12-23 09:15:00"),
            (2, "2026-11-01 01:30:00"),  # 夏令时回拨重复本地时间
            (3, "2026-03-08 02:30:00"),  # 夏令时前跳不存在本地时间
        ],
    )
    conn.commit()
    conn.close()
    plugin = SqlReadonlyConnectorPlugin(
        db,
        queries=_queries(
            "SELECT ID, TS FROM D ORDER BY ID",
            hooks=[{"hook": "localize_to_utc", "column": "TS", "timezone": "America/New_York", "dstPolicy": "reject"}],
        ),
        allowed_tables={"D": ["ID", "TS"]},
    )
    rows = {item["ID"]: item for item in plugin.read("q")["items"]}
    assert rows[1]["TS"] == "2026-12-23T14:15:00Z"
    assert rows[2]["TS"] == "2026-11-01 01:30:00"
    assert rows[2]["_normalizationErrors"][0]["code"] == "E_TIME_MISSING_TZ"
    assert rows[3]["TS"] == "2026-03-08 02:30:00"
    assert rows[3]["_normalizationErrors"][0]["code"] == "E_TIME_MISSING_TZ"

    strict = SqlReadonlyConnectorPlugin(
        db,
        queries=_queries(
            "SELECT ID, TS FROM D WHERE ID = 1",
            hooks=[{"hook": "localize_to_utc", "column": "TS", "timezone": "Asia/Shanghai", "requireTz": True}],
        ),
        allowed_tables={"D": ["ID", "TS"]},
    )
    row = strict.read("q")["items"][0]
    assert row["TS"] == "2026-12-23 09:15:00"
    assert row["_normalizationErrors"][0]["code"] == "E_TIME_MISSING_TZ"


def test_sql_readonly_compound_cursor_same_second_and_integer_id(tmp_path: Path) -> None:
    db = tmp_path / "cursor.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE E (SEQ INTEGER PRIMARY KEY, TS TEXT, VAL TEXT)")
    conn.executemany(
        "INSERT INTO E (SEQ, TS, VAL) VALUES (?, ?, ?)",
        [
            (2, "2026-12-23 10:00:00", "b"),
            (10, "2026-12-23 10:00:00", "a"),
            (1, "2026-12-23 10:00:00", "c"),
            (11, "2026-12-23 10:00:01", "d"),
        ],
    )
    conn.commit()
    conn.close()
    plugin = SqlReadonlyConnectorPlugin(
        db,
        queries=_queries(
            "SELECT SEQ AS ID, TS, VAL FROM E",
            recordIdColumn="ID",
            cursorTimeColumn="TS",
            cursorIdColumn="ID",
            cursorIdType="integer",
            cursorTimeFormat="local",
            incremental=True,
            pageSize=2,
            maxRows=2,
        ),
        allowed_tables={"E": ["SEQ", "TS", "VAL"]},
    )
    cursor = None
    seen: list[str] = []
    watermarks: set[str] = set()
    pages = 0
    while True:
        result = plugin.incremental("q", cursor, {})
        watermarks.add(result["watermark"])
        pages += 1
        seen.extend(str(item["sourceRecordId"]) for item in result["items"])
        if not result["hasMore"]:
            break
        assert result["nextCursor"] != cursor
        cursor = result["nextCursor"]
        assert pages < 10
    assert seen == ["1", "2", "10", "11"]
    assert watermarks == {"2026-12-23 10:00:01"}
    assert pages == 3

    with pytest.raises(IntegrationCallError) as bad_cursor:
        plugin.incremental("q", "bad-cursor")
    assert bad_cursor.value.code == "E_VALIDATION"
    with pytest.raises(IntegrationCallError) as bad_time:
        plugin.incremental("q", "2026/12/23 10:00:00|1")
    assert bad_time.value.code == "E_TIME_INVALID_FORMAT"


def test_sync_incremental_partial_failure_does_not_advance_cursor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from control_plane.integration import IntegrationService
    from ledger.store import UnifiedLedgerStore

    ledger = UnifiedLedgerStore(tmp_path / "ledger.db")
    service = IntegrationService(ledger, environment="test", config_version="1.0.0")
    received_cursors: list[Any] = []

    def handler(operation: str, payload: dict[str, Any]) -> dict[str, Any]:
        received_cursors.append(payload.get("cursor"))
        return {
            "items": [
                {"sourceRecordId": "rec-ok", "sourceVersion": "1", "payload": {"workOrderId": "WO-OK"}},
                {"sourceRecordId": "rec-bad", "sourceVersion": "1", "payload": {"workOrderId": "WO-BAD"}},
            ],
            "nextCursor": "cursor-2",
            "hasMore": False,
        }

    original_ingest = service.ingest_dataset

    def flaky_ingest(connector_id: str, source_record_id: str, payload: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
        if source_record_id == "rec-bad":
            raise ValueError("模拟单条入账失败")
        return original_ingest(connector_id, source_record_id, payload, **kwargs)

    monkeypatch.setattr(service, "ingest_dataset", flaky_ingest)
    service.register_connector(
        "partial-src",
        system_kind="ERP",
        connector_type="mock",
        handler=handler,
        mapping_version="v1",
        capabilities=["read", "incremental"],
    )
    first = service.sync_incremental("partial-src", operation="incremental-work-orders", actor="tester")
    assert first["created"] == 1 and first["rejected"] == 1
    assert first["batch"]["status"] == "PARTIAL"
    assert first["cursor"] is None and first["nextCursor"] == "cursor-2"
    assert service.get_sync_cursor("partial-src")["cursor"] is None
    assert len(service.list_datasets(connector_id="partial-src")) == 1
    assert any(q["errorCode"] == "E_SYNC_ITEM_REJECTED" for q in service.list_quarantine(connector_id="partial-src"))

    second = service.sync_incremental("partial-src", operation="incremental-work-orders", actor="tester")
    assert second["created"] == 0 and second["duplicate"] == 1 and second["rejected"] == 1
    assert received_cursors == [None, None]
    assert service.get_sync_cursor("partial-src")["cursor"] is None
    assert len(service.list_datasets(connector_id="partial-src")) == 1
    ledger.close()


def test_sql_readonly_timeout_protection(tmp_path: Path) -> None:
    db = tmp_path / "timeout.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE T (ID INTEGER PRIMARY KEY)")
    conn.executemany("INSERT INTO T (ID) VALUES (?)", [(i,) for i in range(1, 301)])
    conn.commit()
    conn.close()
    plugin = SqlReadonlyConnectorPlugin(
        db,
        queries={
            "slow": {
                "sql": "SELECT count(*) AS ID FROM T a, T b, T c",
                "recordIdColumn": "ID",
                "sourceTable": "T",
                "timeoutMs": 1,
            }
        },
        allowed_tables={"T": ["ID"]},
    )
    with pytest.raises(IntegrationCallError) as exc_info:
        plugin.read("slow")
    assert exc_info.value.code == "E_TIMEOUT"


# ----------------------------------------------------------------------
# Stage 2/3：沙盘确定性与业务辅助
# ----------------------------------------------------------------------
def test_sandbox_five_databases_are_deterministic_and_rebuildable(tmp_path: Path) -> None:
    paths_a = reset_sandbox_dbs(tmp_path / "a")
    digest_a = source_input_digest(paths_a)
    paths_b = reset_sandbox_dbs(tmp_path / "b")
    digest_b = source_input_digest(paths_b)
    assert sorted(paths_a) == ["ERP", "MES", "PLM", "QMS", "WMS"]
    assert all(Path(p).suffix == ".db" and Path(p).exists() for p in paths_a.values())
    assert digest_a == digest_b
    assert len(digest_a) == 64
    # 同一目录重复重建幂等
    digest_a2 = source_input_digest(reset_sandbox_dbs(tmp_path / "a"))
    assert digest_a2 == digest_a


def test_sandbox_source_db_schemas_and_dirty_rows(tmp_path: Path) -> None:
    paths = reset_sandbox_dbs(tmp_path)
    expected_tables = {
        "ERP": {"MO_HDR", "MO_DTL", "ITEM_MST"},
        "PLM": {"ROUTING_REV", "OP_STEP", "SPEC_PARAM"},
        "MES": {"SHOP_EXEC_LOG", "TOOL_MEAS_RAW"},
        "WMS": {"LOT_STOCK", "MAT_ISSUE_TX"},
        "QMS": {"INSP_SHEET", "NCR_CASE"},
    }
    for system, tables in expected_tables.items():
        conn = sqlite3.connect(paths[system])
        try:
            actual = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        finally:
            conn.close()
        assert tables <= actual
    mes_cols = {row[1] for row in sqlite3.connect(paths["MES"]).execute("PRAGMA table_info(TOOL_MEAS_RAW)")}
    assert {"DEV_TS_UTC", "GW_RCV_TS_UTC", "RCV_TS_UTC"} <= mes_cols

    erp = sqlite3.connect(paths["ERP"])
    try:
        assert erp.execute("SELECT COUNT(*) FROM MO_HDR WHERE MO_NO LIKE 'WO-D11-%'").fetchone()[0] == 10
        assert erp.execute("SELECT ITEM_CD FROM MO_HDR WHERE MO_NO='WO-D02A'").fetchone()[0].strip() == ""
        assert erp.execute("SELECT QTY_PLAN FROM MO_HDR WHERE MO_NO='WO-D02B'").fetchone()[0] == "ABC"
    finally:
        erp.close()


def test_d04_time_quality_helpers_and_threshold_override() -> None:
    normal = evaluate_measurement_time_quality(
        measurement_id="m1",
        dev_ts_utc="2026-12-23T09:00:00Z",
        gw_rcv_ts_utc="2026-12-23T09:00:00Z",
        rcv_ts_utc="2026-12-23T09:00:01Z",
        max_clock_skew_ms=DEFAULT_D04_THRESHOLDS["maxClockSkewMs"],
        max_transport_delay_ms=DEFAULT_D04_THRESHOLDS["maxTransportDelayMs"],
    )
    assert normal["timeQualityStatus"] == "OK" and normal["clockSkewMs"] == 0 and normal["transportDelayMs"] == 1000
    skew = evaluate_measurement_time_quality(
        measurement_id="m2",
        dev_ts_utc="2026-12-23T09:00:20Z",
        gw_rcv_ts_utc="2026-12-23T09:00:00Z",
        rcv_ts_utc="2026-12-23T09:00:01Z",
    )
    assert skew["timeQualityStatus"] == "CLOCK_SKEW_EXCEEDED" and "W_TIME_CLOCK_SKEW" in skew["warningCodes"]
    assert skew["transportDelayMs"] == 1000
    delay = evaluate_measurement_time_quality(
        measurement_id="m3",
        dev_ts_utc="2026-12-23T09:00:00Z",
        gw_rcv_ts_utc="2026-12-23T09:00:00Z",
        rcv_ts_utc="2026-12-23T09:00:18Z",
    )
    assert delay["timeQualityStatus"] == "OK" and "W_TIME_TRANSPORT_DELAY" in delay["warningCodes"]
    badfmt = evaluate_measurement_time_quality(
        measurement_id="m4", dev_ts_utc="2026/12/23 09:00:00", gw_rcv_ts_utc="2026-12-23T09:00:00Z", rcv_ts_utc="2026-12-23T09:00:01Z"
    )
    assert badfmt["timeQualityStatus"] == "INVALID" and "E_TIME_INVALID_FORMAT" in badfmt["errorCodes"]
    notz = evaluate_measurement_time_quality(
        measurement_id="m5", dev_ts_utc="2026-12-23T09:00:00", gw_rcv_ts_utc="2026-12-23T09:00:00Z", rcv_ts_utc="2026-12-23T09:00:01Z"
    )
    assert notz["timeQualityStatus"] == "INVALID" and "E_TIME_MISSING_TZ" in notz["errorCodes"]
    override = evaluate_measurement_time_quality(
        measurement_id="m6",
        dev_ts_utc="2026-12-23T09:00:12Z",
        gw_rcv_ts_utc="2026-12-23T09:00:00Z",
        rcv_ts_utc="2026-12-23T09:00:01Z",
        max_clock_skew_ms=15000,
        max_transport_delay_ms=15000,
    )
    assert override["timeQualityStatus"] == "OK" and override["thresholds"]["maxClockSkewMs"] == 15000


def test_d14_unit_conversion_and_d15_inspection_mapping(tmp_path: Path) -> None:
    paths = reset_sandbox_dbs(tmp_path)
    wms = create_sandbox_connector(tmp_path, "WMS")
    consumptions = wms.read("read-material-consumptions", {"workOrderId": "WO-D14"})["items"]
    balance = aggregate_material_consumptions(consumptions, D14_UNIT_CONVERSION)
    assert balance["netBaseQuantity"] == 1800.0
    assert balance["netByLot"] == {"LOT-D14-A": 1300.0, "LOT-D14-B": 500.0}
    assert balance["gaps"] == []

    gap_rows = wms.read("read-material-consumptions", {"workOrderId": "WO-D14-GAP"})["items"]
    gap_balance = aggregate_material_consumptions(gap_rows, D14_UNIT_CONVERSION)
    assert gap_balance["gaps"][0]["errorCode"] == "E_UNIT_UNREGISTERED"
    assert gap_balance["gaps"][0]["sourceLocation"]["sourceRecordId"] == "TX-D14-GAP"
    assert gap_balance["gaps"][0]["sourceLocation"]["field"] == "UOM_CD"
    apply_fix(tmp_path, "D14")
    gap_after = aggregate_material_consumptions(
        wms.read("read-material-consumptions", {"workOrderId": "WO-D14-GAP"})["items"], D14_UNIT_CONVERSION
    )
    assert gap_after["gaps"] == [] and gap_after["netBaseQuantity"] == 3.0
    # 缺单位不参与静默相加
    missing = aggregate_material_consumptions(
        [{"TX_ID": "t1", "TX_TYPE": "ISSUE", "QTY_NUM": 1.0, "UOM_CD": "", "LOT_NO": "L1"}], D14_UNIT_CONVERSION
    )
    assert missing["netBaseQuantity"] == 0.0 and missing["gaps"][0]["errorCode"] == "E_UNIT_MISSING"

    qms = create_sandbox_connector(tmp_path, "QMS")
    empty = qms.read("incremental-qms-inspections", {"inspectionId": "INSP-D15-EMPTY"})["items"][0]
    mapped = map_inspection_sheet(empty)
    assert mapped["status"] == "PENDING" and mapped["inspectionResult"] is None
    apply_fix(tmp_path, "D15")
    filled = qms.read("incremental-qms-inspections", {"inspectionId": "INSP-D15-EMPTY"})["items"][0]
    mapped_after = map_inspection_sheet(filled)
    assert mapped_after["status"] == "PASS" and mapped_after["inspectionResult"] == "PASS"

    assert canonicalize_work_order_ref("  wo-d01  ") == ("WO-D01", None)
    assert canonicalize_work_order_ref("wo_d01") == (None, "E_MAPPING_VALIDATION")


# ----------------------------------------------------------------------
# Stage 3：一键压测运行器与报告验收
# ----------------------------------------------------------------------
@pytest.fixture(scope="module")
def sandbox_result(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, dict[str, Any]]:
    output = tmp_path_factory.mktemp("dirty_sandbox")
    report = run_sandbox(output, reset=True)
    return output, report


def test_dirty_sandbox_runner_overall_passed_and_artifacts(sandbox_result: tuple[Path, dict[str, Any]]) -> None:
    output, report = sandbox_result
    assert report["overallPassed"] is True
    assert report["disclaimer"] == SANDBOX_DISCLAIMER
    assert "多库脏数据沙盘验证" in report["disclaimer"]
    assert report["version"] == "v0.7"
    assert report["randomSeed"] == SANDBOX_SEED
    assert len(report["inputDataDigest"]) == 64
    assert report["runtimeMs"] >= 0
    assert report["finishedAt"] and report["generatedAt"]
    report_path = output / "sandbox_report.json"
    assert report_path.exists()
    persisted = json.loads(report_path.read_text(encoding="utf-8"))
    assert persisted["overallPassed"] is True
    assert [s["id"] for s in persisted["scenarios"]] == list(SCENARIO_IDS)
    for filename in ("erp_raw.db", "plm_raw.db", "mes_raw.db", "wms_raw.db", "qms_raw.db"):
        assert (output / filename).exists()
    assert len(list((output / "runtime").glob("D*"))) == 15


def test_dirty_sandbox_runner_scenarios_and_redlines(sandbox_result: tuple[Path, dict[str, Any]]) -> None:
    _, report = sandbox_result
    scenarios = {s["id"]: s for s in report["scenarios"]}
    assert len(scenarios) == 15
    for sid, scenario in scenarios.items():
        assert scenario["passed"] is True, f"{sid} 失败: {scenario['failures']}"
        assert scenario["failures"] == []
        assert scenario["actionMatched"] is True
        assert scenario["expectedActions"] == scenario["actualActions"]
        if scenario["expectedErrorCodes"]:
            assert set(scenario["expectedErrorCodes"]) <= set(scenario["actualErrorCodes"]), sid
        for key in ("expectedActions", "actualActions", "expectedErrorCodes", "actualErrorCodes",
                    "affectedObjects", "ledgerChanges", "counts", "recovery", "checks"):
            assert key in scenario, f"{sid} 缺少字段 {key}"
        assert scenario["counts"]["ledgerPollution"] == 0
        assert scenario["locationTotal"] == scenario["locationComplete"]

    # 特定场景门禁与定位键
    assert "E_MAPPING_VALIDATION" in scenarios["D01"]["actualErrorCodes"]
    assert scenarios["D01"]["details"]["initialMesRef"] == "wo_d01"
    assert scenarios["D01"]["details"]["afterFixCanonical"] == "WO-D01"
    assert "E_MAPPING_VALIDATION" in scenarios["D02"]["actualErrorCodes"]
    assert "E_TIME_INVALID_FORMAT" in scenarios["D04"]["details"]["beforeFix"]["M-D04-BADFMT"]["errorCodes"]
    assert "E_ASSEMBLY_GROUP_INCOMPLETE" in scenarios["D05"]["actualErrorCodes"]
    assert "E_ASSEMBLY_VERSION_CONTENT_CONFLICT" in scenarios["D06"]["actualErrorCodes"]
    assert "E_ASSEMBLY_STALE_SOURCE_VERSION" in scenarios["D07"]["actualErrorCodes"]
    assert "E_AUTHORITY_VIOLATION" in scenarios["D08"]["actualErrorCodes"]
    assert "E_ASSEMBLY_ORIGIN_MIX_FORBIDDEN" in scenarios["D09"]["actualErrorCodes"]
    assert scenarios["D09"]["details"]["forceAcceptErrorCode"] == "E_ASSEMBLY_ORIGIN_MIX_FORBIDDEN"
    assert "E_ASSEMBLY_TERMINAL_STATE_BLOCKED" in scenarios["D10"]["actualErrorCodes"]
    assert "E_POINT_UNREGISTERED" in scenarios["D12"]["actualErrorCodes"]
    assert "E_UNIT_UNREGISTERED" in scenarios["D14"]["actualErrorCodes"]
    assert "E_QUALITY_OPEN_NCR_BLOCKED" in scenarios["D15"]["actualErrorCodes"]

    d11 = scenarios["D11"]
    assert d11["counts"]["legalTotal"] == 8 and d11["counts"]["legalPassed"] == 8
    assert d11["counts"]["dirtyTotal"] == 2 and d11["counts"]["dirtyCaught"] == 2
    assert d11["details"]["batchCreated"] == 10
    assert d11["details"]["batchCandidates"] == 8 and d11["details"]["batchQuarantined"] == 2
    assert d11["details"]["goodOfficialCount"] == 8
    assert d11["details"]["resumeCreated"] == 2
    assert d11["details"]["finalOfficialCount"] == 10
    assert d11["details"]["replayCreated"] == 0
    for loc in d11["quarantineLocations"]:
        assert all(str(loc[key]).strip() for key in ("sourceDb", "sourceTable", "sourceRecordId", "field", "sourceVersion"))
        assert loc["sourceTable"] == "MO_HDR"


def test_dirty_sandbox_runner_metrics_and_thresholds(sandbox_result: tuple[Path, dict[str, Any]]) -> None:
    _, report = sandbox_result
    metrics = report["metrics"]
    assert metrics["expectedActionCompliance"]["numerator"] == 15
    assert metrics["expectedActionCompliance"]["denominator"] == 15
    assert metrics["expectedActionCompliance"]["rate"] == 1.0
    assert metrics["expectedActionCompliance"]["failedScenarios"] == []
    assert metrics["legalPassRate"]["rate"] == 1.0
    assert metrics["legalPassRate"]["denominator"] >= 18
    assert metrics["falseQuarantineCount"] == 0
    assert metrics["dirtyLeakCount"] == 0
    assert metrics["ledgerPollutionCount"] == 0
    assert metrics["locationCompleteness"]["rate"] == 1.0
    assert metrics["locationCompleteness"]["denominator"] >= 12
    assert metrics["recoveryAndIdempotency"]["recoverySucceeded"] == metrics["recoveryAndIdempotency"]["recoveryTotal"]
    assert metrics["recoveryAndIdempotency"]["duplicateSideEffects"] == 0
    assert metrics["recoveryAndIdempotency"]["existingRecordsRecreated"] == 0
    # 告警/去重未强行计作拒绝，预期动作按分类统计
    categories = metrics["expectedActionCompliance"]["categories"]
    assert categories["warn_clock_skew_and_trace"] == {"expected": 1, "matched": 1}
    assert categories["warn_transport_delay_and_trace"] == {"expected": 1, "matched": 1}
    assert categories["deduplicate_repeat_delivery"] == {"expected": 1, "matched": 1}
    assert report["thresholds"]["expectedActionComplianceRate"] == 1.0


def test_business_friendly_i18n_covers_new_quarantine_codes() -> None:
    text = (ROOT_DIR / "control_plane" / "static" / "i18n.js").read_text(encoding="utf-8")
    for code in (
        "E_MAPPING_VALIDATION",
        "E_AUTHORITY_VIOLATION",
        "E_UNIT_MISSING",
        "E_UNIT_UNREGISTERED",
        "E_POINT_UNREGISTERED",
        "E_QUALITY_OPEN_NCR_BLOCKED",
        "E_TIME_INVALID_FORMAT",
        "E_TIME_MISSING_TZ",
        "W_TIME_CLOCK_SKEW",
        "W_TIME_TRANSPORT_DELAY",
    ):
        assert code in text, f"i18n.js 缺少 {code} 的中文业务映射"


def test_extra_non_positive_qty_plan_is_quarantined(tmp_path: Path) -> None:
    """v0.7 §2.4：QTY_PLAN <= 0（-10、0）在映射校验阶段拦截进隔离区，不生成候选。"""
    from scripts.run_dirty_sandbox import SandboxContext, _read_erp_row

    db_dir = tmp_path / "db"
    paths = reset_sandbox_dbs(db_dir)
    ctx = SandboxContext(db_dir, tmp_path / "runtime", "EXTRA_QTY", systems=("ERP",))
    ctx.ensure_erp_mappings()
    cid = ctx.connector_ids["ERP"]
    conn = sqlite3.connect(paths["ERP"])
    try:
        for idx, (wo, qty) in enumerate((("WO-EXTRA-NEG", "-10"), ("WO-EXTRA-ZERO", "0")), start=1):
            conn.execute(
                "INSERT OR REPLACE INTO MO_HDR (MO_NO, ITEM_CD, QTY_PLAN, WKCTR_CD, VER_NO, STAT_CD, DEL_FLG, UPD_TS_LOCAL) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (wo, f"MAT-EXTRA-{idx}", qty, "role-tightening-03", "1", "RELEASED", "N", f"2026-12-23 12:0{idx}:00"),
            )
        conn.commit()
    finally:
        conn.close()
    for wo, qty in (("WO-EXTRA-NEG", "-10"), ("WO-EXTRA-ZERO", "0")):
        row = _read_erp_row(ctx, wo)
        assert row is not None
        ds = ctx.integration.ingest_dataset(
            cid,
            str(row.get("record_id") or wo),
            row,
            source_version=str(row.get("source_version") or row.get("sourceVersion") or "1"),
        )
        result = ctx.integration.execute_mapping(
            cid, mapping_version="v1", actor="steward-1", dataset_ids=[ds["datasetId"]]
        )
        assert result["candidateCount"] == 0, f"{wo} 数量 {qty} 不应生成候选"
        assert result["quarantinedCount"] == 1
        assert result["quarantined"][0]["errorCode"] == "E_MAPPING_VALIDATION"
        assert ctx.integration.list_candidates(connector_id=cid) == []


def test_extra_incremental_half_batch_partial_cursor_and_idempotent_resume(tmp_path: Path) -> None:
    """v0.7 §2.4：10 条第 5 条脏数据返回 PARTIAL 且游标留旧位；修复重跑后幂等去重并推进游标。"""
    from control_plane.integration import IntegrationService
    from ledger.store import UnifiedLedgerStore

    db = tmp_path / "incremental.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE T (ID TEXT, TS TEXT, VER TEXT, VAL TEXT)")
    conn.execute("INSERT INTO T (ID, TS, VER, VAL) VALUES ('T0', '2026-12-23 10:00:00', '1', 'ok')")
    conn.commit()
    queries = _queries(
        "SELECT ID, TS, VER, VAL FROM T",
        recordIdColumn="ID",
        sourceVersionColumn="VER",
        cursorTimeColumn="TS",
        cursorIdColumn="ID",
        cursorIdType="text",
        cursorTimeFormat="local",
        incremental=True,
        pageSize=20,
        maxRows=20,
    )
    queries = {"incremental-t": queries["q"]}
    plugin = SqlReadonlyConnectorPlugin(
        db,
        queries=queries,
        allowed_tables={"T": ["ID", "TS", "VER", "VAL"]},
    )
    ledger = UnifiedLedgerStore(tmp_path / "ledger.db")
    service = IntegrationService(ledger, environment="test", config_version="1.0.0")
    service.register_plugin(
        "inc-src", plugin, system_kind="ERP", connector_type="sql-readonly",
        enforced_data_origin="simulation",
    )
    anchor = service.sync_incremental("inc-src", operation="incremental-t", actor="tester")
    assert anchor["batch"]["status"] == "SUCCEEDED"
    old_cursor = service.get_sync_cursor("inc-src")["cursor"]
    assert old_cursor is not None

    conn.executemany(
        "INSERT INTO T (ID, TS, VER, VAL) VALUES (?, ?, ?, ?)",
        [
            (str(i), f"2026-12-23 10:00:{i:02d}", "1", sqlite3.Binary(b"\xff\xfe") if i == 5 else "ok")
            for i in range(1, 11)
        ],
    )
    conn.commit()
    first = service.sync_incremental("inc-src", operation="incremental-t", actor="tester")
    assert first["batch"]["status"] == "PARTIAL"
    assert first["created"] == 9 and first["rejected"] == 1
    assert first["cursor"] == old_cursor
    assert service.get_sync_cursor("inc-src")["cursor"] == old_cursor
    assert any(q["errorCode"] == "E_SYNC_ITEM_REJECTED" for q in service.list_quarantine(connector_id="inc-src"))

    conn.execute("UPDATE T SET VAL = 'ok' WHERE ID = '5'")
    conn.commit()
    conn.close()
    second = service.sync_incremental("inc-src", operation="incremental-t", actor="tester")
    assert second["batch"]["status"] == "SUCCEEDED"
    assert second["created"] == 1 and second["rejected"] == 0
    assert second["duplicate"] == 9
    new_cursor = service.get_sync_cursor("inc-src")["cursor"]
    assert new_cursor != old_cursor and new_cursor == second["cursor"]
    total_datasets = service.list_datasets(connector_id="inc-src")
    assert len(total_datasets) == 11  # T0 + 10 条，无重复
    ledger.close()


def test_keep_conflict_snapshots_retains_unresolved_ledgers(tmp_path: Path) -> None:
    """v0.7 §2.3：--keep-conflict-snapshots 保留 D06/D09 未裁决快照并记录路径。"""
    output = tmp_path / "sandbox_snapshots"
    report = run_sandbox(output, reset=True, keep_conflict_snapshots=True)
    assert report["overallPassed"] is True
    snapshots = report.get("conflictSnapshots") or {}
    assert set(snapshots) == {"D06", "D09"}
    for sid in ("D06", "D09"):
        snap = Path(snapshots[sid])
        assert snap.exists() and snap.name == f"{sid}_pending"
        assert (snap / "test_ledger.db").exists()
        conn = sqlite3.connect(snap / "test_ledger.db")
        try:
            rows = conn.execute(
                "SELECT payload_json FROM integration_quarantine WHERE error_code IN (?, ?)",
                ("E_ASSEMBLY_VERSION_CONTENT_CONFLICT", "E_ASSEMBLY_ORIGIN_MIX_FORBIDDEN"),
            ).fetchall()
        finally:
            conn.close()
        assert rows, f"{sid} 未裁决快照缺少冲突隔离记录"
        payloads = [json.loads(row[0]) for row in rows]
        assert any("sourceSystem" in p for p in payloads)
        if sid == "D06":
            assert any(p.get("differences") for p in payloads)