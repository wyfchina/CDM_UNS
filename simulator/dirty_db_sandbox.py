"""v0.7 多库异构脏数据压力沙盘：5 套模拟外部源库、D01–D15 剧本与修正补丁。

边界：
- 仅用于沙盘验证（dataOrigin=simulation），不代表真实工厂或生产就绪；
- 所有库文件生成在调用方传入的沙盘输出目录（默认 output/dirty_sandbox）；
- 源表刻意采用异构命名、主子表拆分、本地无时区时间与文本公差；
- 本模块只写模拟外部源库，不直接改 CDM 正式账本；
- D04 按已确认口径：TOOL_MEAS_RAW 增加 GW_RCV_TS_UTC，分别判断设备时钟偏差与采集/传输延迟。
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
from typing import Any
from urllib.parse import quote

from adapters.sql_readonly import SqlReadonlyConnectorPlugin
from core.errors import E_TIME_INVALID_FORMAT, E_TIME_MISSING, E_TIME_MISSING_TZ, W_TIME_CLOCK_SKEW, W_TIME_TRANSPORT_DELAY
from core.governance import validate_rfc3339

SANDBOX_DISCLAIMER = (
    "本报告仅属“多库脏数据沙盘验证”（dataOrigin=simulation, authorityStatus=candidate_not_approved），"
    "用于提前暴露跨表聚合、脏数据拦截、局部隔离与幂等恢复缺陷，不等价于客户真实工厂验证、"
    "真实系统联调或生产就绪。"
)
SANDBOX_SEED = 20261223
DB_FILENAMES = {
    "ERP": "erp_raw.db",
    "PLM": "plm_raw.db",
    "MES": "mes_raw.db",
    "WMS": "wms_raw.db",
    "QMS": "qms_raw.db",
}
SCENARIO_IDS = tuple(f"D{i:02d}" for i in range(1, 16))
PLM_ALLOWED_UNITS = ["N·m", "Pa·m3/s", "mm", "°", "kg", "g"]
D14_UNIT_CONVERSION: dict[str, dict[str, Any]] = {
    "g": {"baseUnit": "g", "factor": 1.0},
    "kg": {"baseUnit": "g", "factor": 1000.0},
}
DEFAULT_D04_THRESHOLDS = {"maxClockSkewMs": 5000, "maxTransportDelayMs": 5000}

ERP_SCHEMA = """
CREATE TABLE MO_HDR (
  MO_NO TEXT PRIMARY KEY,
  ITEM_CD TEXT,
  QTY_PLAN TEXT,
  WKCTR_CD TEXT,
  VER_NO TEXT,
  STAT_CD TEXT,
  DEL_FLG TEXT,
  UPD_TS_LOCAL TEXT
);
CREATE TABLE MO_DTL (
  MO_NO TEXT NOT NULL,
  LINE_NO INTEGER NOT NULL,
  COMP_CD TEXT,
  QTY_REQ TEXT,
  UPD_TS_LOCAL TEXT,
  PRIMARY KEY (MO_NO, LINE_NO)
);
CREATE TABLE ITEM_MST (
  ITEM_CD TEXT PRIMARY KEY,
  ITEM_NAME TEXT,
  UOM_CD TEXT,
  UPD_TS_LOCAL TEXT
);
"""
PLM_SCHEMA = """
CREATE TABLE ROUTING_REV (
  ROUTE_ID TEXT NOT NULL,
  REV_NO TEXT NOT NULL,
  PART_NO TEXT,
  WO_REF_NO TEXT,
  EFF_FLAG TEXT,
  UPD_TS_LOCAL TEXT,
  PRIMARY KEY (ROUTE_ID, REV_NO)
);
CREATE TABLE OP_STEP (
  ROUTE_ID TEXT NOT NULL,
  REV_NO TEXT NOT NULL,
  OP_SEQ INTEGER NOT NULL,
  OP_CODE TEXT,
  OP_NAME TEXT,
  ROLE_HINT TEXT,
  PRIMARY KEY (ROUTE_ID, REV_NO, OP_SEQ)
);
CREATE TABLE SPEC_PARAM (
  SPEC_ID TEXT PRIMARY KEY,
  ROUTE_ID TEXT,
  REV_NO TEXT,
  OP_CODE TEXT,
  POINT_CD TEXT,
  WORK_PT_CD TEXT,
  STD_REF TEXT,
  LSL REAL,
  USL REAL,
  TARGET_VAL REAL,
  TOL_TEXT TEXT,
  UNIT_TXT TEXT
);
"""
MES_SCHEMA = """
CREATE TABLE SHOP_EXEC_LOG (
  SEQ_ID INTEGER PRIMARY KEY AUTOINCREMENT,
  EXT_WO_NO TEXT,
  SN_NO TEXT,
  OP_CODE TEXT,
  WORK_PT_CD TEXT,
  ROLE_ID TEXT,
  EXEC_STATE TEXT,
  ACTOR_ID TEXT,
  EXEC_TS_LOCAL TEXT,
  UPD_TS_LOCAL TEXT
);
CREATE TABLE TOOL_MEAS_RAW (
  MEAS_ID TEXT PRIMARY KEY,
  EXT_WO_NO TEXT,
  SN_NO TEXT,
  EXEC_SEQ_ID INTEGER,
  POINT_CD TEXT,
  WORK_PT_CD TEXT,
  MEAS_VAL_TXT TEXT,
  UNIT_TXT TEXT,
  DEV_TS_UTC TEXT,
  GW_RCV_TS_UTC TEXT,
  RCV_TS_UTC TEXT
);
"""
WMS_SCHEMA = """
CREATE TABLE LOT_STOCK (
  LOT_NO TEXT PRIMARY KEY,
  MAT_CD TEXT,
  QTY_ON_HAND REAL,
  UOM_CD TEXT,
  LOT_STAT TEXT,
  VER_NO TEXT,
  UPD_TS_LOCAL TEXT
);
CREATE TABLE MAT_ISSUE_TX (
  TX_ID TEXT PRIMARY KEY,
  LOT_NO TEXT,
  EXT_WO_NO TEXT,
  SN_NO TEXT,
  WORK_PT_CD TEXT,
  TX_TYPE TEXT,
  QTY_NUM REAL,
  UOM_CD TEXT,
  TX_TS_LOCAL TEXT
);
"""
QMS_SCHEMA = """
CREATE TABLE INSP_SHEET (
  INSP_NO TEXT PRIMARY KEY,
  SN_NO TEXT,
  EXEC_SEQ_ID INTEGER,
  INSP_TYPE TEXT,
  RESULT_CD TEXT,
  INSPECTOR_ID TEXT,
  NOTE_TXT TEXT,
  VER_NO TEXT,
  UPD_TS_LOCAL TEXT
);
CREATE TABLE NCR_CASE (
  NCR_NO TEXT PRIMARY KEY,
  TRIGGER_REF TEXT,
  SN_NO TEXT,
  NCR_STAT TEXT,
  DISPOSITION TEXT,
  NOTE_TXT TEXT,
  VER_NO TEXT,
  UPD_TS_LOCAL TEXT
);
"""


def sandbox_db_paths(output_dir: str | Path) -> dict[str, Path]:
    root = Path(output_dir)
    return {system: root / filename for system, filename in DB_FILENAMES.items()}


def reset_sandbox_dbs(output_dir: str | Path) -> dict[str, Path]:
    """删除并重建 5 套沙盘源库（仅限调用方指定的沙盘输出目录）。"""
    root = Path(output_dir)
    root.mkdir(parents=True, exist_ok=True)
    for path in sandbox_db_paths(root).values():
        for suffix in ("", "-wal", "-shm", "-journal"):
            candidate = Path(str(path) + suffix)
            if candidate.exists():
                candidate.unlink()
    paths = sandbox_db_paths(root)
    _create_schema(paths["ERP"], ERP_SCHEMA)
    _create_schema(paths["PLM"], PLM_SCHEMA)
    _create_schema(paths["MES"], MES_SCHEMA)
    _create_schema(paths["WMS"], WMS_SCHEMA)
    _create_schema(paths["QMS"], QMS_SCHEMA)
    _seed_all(paths)
    return paths


def _create_schema(path: Path, schema: str) -> None:
    conn = sqlite3.connect(path)
    try:
        conn.executescript(schema)
        conn.commit()
    finally:
        conn.close()


def _connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    return conn


def _insert_many(conn: sqlite3.Connection, table: str, columns: list[str], rows: list[tuple[Any, ...]]) -> None:
    if not rows:
        return
    placeholders = ", ".join("?" for _ in columns)
    conn.executemany(
        f"INSERT OR REPLACE INTO {table} ({', '.join(columns)}) VALUES ({placeholders})",
        rows,
    )


def _seed_all(paths: dict[str, Path]) -> None:
    _seed_erp(paths["ERP"])
    _seed_plm(paths["PLM"])
    _seed_mes(paths["MES"])
    _seed_wms(paths["WMS"])
    _seed_qms(paths["QMS"])


ERP_HEADER_COLS = ["MO_NO", "ITEM_CD", "QTY_PLAN", "WKCTR_CD", "VER_NO", "STAT_CD", "DEL_FLG", "UPD_TS_LOCAL"]
ERP_DTL_COLS = ["MO_NO", "LINE_NO", "COMP_CD", "QTY_REQ", "UPD_TS_LOCAL"]


def _erp_mo(wo: str, item: str, qty: str, upd: str, *, ver: str = "1", with_detail: bool = True) -> tuple[list[tuple], list[tuple]]:
    headers = [(wo, item, qty, "role-tightening-03", ver, "RELEASED", "N", upd)]
    details = [(wo, 1, f"COMP-{wo.removeprefix('WO-')}", qty, upd)] if with_detail else []
    return headers, details


def _seed_erp(path: Path) -> None:
    headers: list[tuple] = []
    details: list[tuple] = []
    cases = [
        ("WO-D01", "MAT-D01", "10", "2026-12-23 09:00:01", "1", True),
        ("WO-D02A", "   ", "10", "2026-12-23 09:00:02", "1", True),
        ("WO-D02B", "MAT-D02B", "ABC", "2026-12-23 09:00:03", "1", True),
        ("WO-D02C", "MAT-D02C", "10", "2026-12-23 09:00:04", "1", True),
        ("WO-D03A", "MAT-D03A", "5", "2026-12-23 09:00:05", "1", True),
        ("WO-D03B", "MAT-D03B", "5", "2026-12-23 09:00:06", "1", True),
        ("WO-D04", "MAT-D04", "8", "2026-12-23 09:15:00", "1", True),
        ("WO-D05A", "MAT-D05A", "6", "2026-12-23 09:00:08", "1", False),
        ("WO-D05B", "MAT-D05B", "6", "2026-12-23 09:00:09", "1", True),
        ("WO-D05C", "MAT-D05C", "6", "2026-12-23 09:00:10", "1", True),
        ("WO-D06", "MAT-D06", "10", "2026-12-23 09:00:11", "1", True),
        ("WO-D07", "MAT-D07", "7", "2026-12-23 09:00:12", "1", True),
        ("WO-D08", "MAT-D08", "7", "2026-12-23 09:00:13", "1", True),
        ("WO-D09", "MAT-D09", "9", "2026-12-23 09:00:14", "1", True),
        ("WO-D10", "MAT-D10", "10", "2026-12-23 09:00:15", "1", True),
    ]
    for idx in range(1, 11):
        wo = f"WO-D11-{idx:02d}"
        item = "   " if idx == 9 else f"MAT-D11-{idx:02d}"
        qty = "ABC" if idx == 10 else "5"
        # D11 批次使用同一分钟内的多个时间戳，覆盖同秒/同时间戳复合游标分页。
        upd = f"2026-12-23 09:11:{idx:02d}"
        cases.append((wo, item, qty, upd, "1", True))
    for wo, item, qty, upd, ver, with_detail in cases:
        h, d = _erp_mo(wo, item, qty, upd, ver=ver, with_detail=with_detail)
        headers.extend(h)
        details.extend(d)
    conn = _connect(path)
    try:
        _insert_many(conn, "MO_HDR", ERP_HEADER_COLS, headers)
        _insert_many(conn, "MO_DTL", ERP_DTL_COLS, details)
        _insert_many(
            conn,
            "ITEM_MST",
            ["ITEM_CD", "ITEM_NAME", "UOM_CD", "UPD_TS_LOCAL"],
            [("MAT-D01", " 端盖组件 ", "EA", "2026-12-23 09:00:01"), ("MAT-D14", "紧固件", "g", "2026-12-23 09:00:00")],
        )
        conn.commit()
    finally:
        conn.close()


ROUTE_COLS = ["ROUTE_ID", "REV_NO", "PART_NO", "WO_REF_NO", "EFF_FLAG", "UPD_TS_LOCAL"]
OP_COLS = ["ROUTE_ID", "REV_NO", "OP_SEQ", "OP_CODE", "OP_NAME", "ROLE_HINT"]
SPEC_COLS = [
    "SPEC_ID", "ROUTE_ID", "REV_NO", "OP_CODE", "POINT_CD", "WORK_PT_CD",
    "STD_REF", "LSL", "USL", "TARGET_VAL", "TOL_TEXT", "UNIT_TXT",
]


def _plm_bundle_rows(
    wo_ref: str,
    route_id: str,
    rev: str = "1",
    upd: str = "2026-12-23 09:00:02",
    *,
    spec_id: str | None = None,
    tol_text: str | None = None,
    unit_txt: str = "N·m",
    lsl: float | None = 30.0,
    usl: float | None = 35.0,
    target: float | None = 32.5,
    with_spec: bool = True,
) -> tuple[list[tuple], list[tuple], list[tuple]]:
    routes = [(route_id, rev, f"PART-{route_id}", wo_ref, "Y", upd)]
    ops = [(route_id, rev, 10, "OP-010", "拧紧", "role-tightening-03")]
    specs: list[tuple] = []
    if with_spec:
        specs.append(
            (
                spec_id or f"SPEC-{route_id}-{rev}",
                route_id, rev, "OP-010", "pt-torque-nm", "WP-FLANGE-BOLT-01",
                "std-torque", lsl, usl, target, tol_text, unit_txt,
            )
        )
    return routes, ops, specs


def _seed_plm(path: Path) -> None:
    routes: list[tuple] = []
    ops: list[tuple] = []
    specs: list[tuple] = []
    bundles: list[tuple[list, list, list]] = []
    bundles.append(_plm_bundle_rows("  wo-d01  ", "ROUTE-D01", "1", "2026-12-23 09:00:02"))
    bundles.append(_plm_bundle_rows("WO-D02A", "ROUTE-D02A", "1", "2026-12-23 09:00:03"))
    bundles.append(_plm_bundle_rows("WO-D02B", "ROUTE-D02B", "1", "2026-12-23 09:00:04"))
    bundles.append(
        _plm_bundle_rows(
            "WO-D02C", "ROUTE-D02C", "1", "2026-12-23 09:00:05",
            tol_text="N/A", lsl=None, usl=None, target=None, unit_txt="N·m",
        )
    )
    bundles.append(
        _plm_bundle_rows(
            "WO-D03A", "ROUTE-D03A", "1", "2026-12-23 09:00:06",
            tol_text="32.0±1.5 Nm", lsl=None, usl=None, target=None, unit_txt="Nm",
        )
    )
    bundles.append(
        _plm_bundle_rows(
            "WO-D03B", "ROUTE-D03B", "1", "2026-12-23 09:00:07",
            tol_text="32.0±1.5", lsl=None, usl=None, target=None, unit_txt="",
        )
    )
    bundles.append(_plm_bundle_rows("WO-D05A", "ROUTE-D05A", "1", "2026-12-23 09:00:08"))
    bundles.append(_plm_bundle_rows("WO-D05C", "ROUTE-D05C", "1", "2026-12-23 09:00:10", with_spec=False))
    bundles.append(_plm_bundle_rows("WO-D06", "ROUTE-D06", "1", "2026-12-23 09:00:11"))
    # D07 先有 REV_NO=2；旧版 REV_NO=1 在场景执行中由 apply_d07_late_rev1 迟到回放。
    bundles.append(_plm_bundle_rows("WO-D07", "ROUTE-D07", "2", "2026-12-23 09:00:12"))
    bundles.append(_plm_bundle_rows("WO-D08", "ROUTE-D08", "1", "2026-12-23 09:00:13"))
    bundles.append(_plm_bundle_rows("WO-D09", "ROUTE-D09", "1", "2026-12-23 09:00:14"))
    bundles.append(_plm_bundle_rows("WO-D10", "ROUTE-D10", "1", "2026-12-23 09:00:15"))
    for idx in range(1, 9):
        bundles.append(
            _plm_bundle_rows(
                f"WO-D11-{idx:02d}", f"ROUTE-D11-{idx:02d}", "1", f"2026-12-23 09:11:{idx:02d}"
            )
        )
    for bundle_routes, bundle_ops, bundle_specs in bundles:
        routes.extend(bundle_routes)
        ops.extend(bundle_ops)
        specs.extend(bundle_specs)
    conn = _connect(path)
    try:
        _insert_many(conn, "ROUTING_REV", ROUTE_COLS, routes)
        _insert_many(conn, "OP_STEP", OP_COLS, ops)
        _insert_many(conn, "SPEC_PARAM", SPEC_COLS, specs)
        conn.commit()
    finally:
        conn.close()


def _seed_mes(path: Path) -> None:
    conn = _connect(path)
    try:
        _insert_many(
            conn,
            "SHOP_EXEC_LOG",
            [
                "SEQ_ID", "EXT_WO_NO", "SN_NO", "OP_CODE", "WORK_PT_CD", "ROLE_ID",
                "EXEC_STATE", "ACTOR_ID", "EXEC_TS_LOCAL", "UPD_TS_LOCAL",
            ],
            [
                # D01 未登记分隔符变体（不得错误合并）
                (1, "wo_d01", "SN-D01", "OP-010", "WP-010", "role-tightening-03", "COMPLETED", "op-d01", "2026-12-23 09:05:00", "2026-12-23 09:05:01"),
                # D13 真实返工：同一 SN 同一工步两条独立执行记录
                (101, "WO-D13", "SN-D13", "OP-010", "WP-010", "role-tightening-03", "COMPLETED", "op-d13-1", "2026-12-23 10:00:00", "2026-12-23 10:00:01"),
                (102, "WO-D13", "SN-D13", "OP-010", "WP-010", "role-tightening-03", "COMPLETED", "op-d13-2", "2026-12-23 11:00:00", "2026-12-23 11:00:01"),
            ],
        )
        _insert_many(
            conn,
            "TOOL_MEAS_RAW",
            [
                "MEAS_ID", "EXT_WO_NO", "SN_NO", "EXEC_SEQ_ID", "POINT_CD", "WORK_PT_CD",
                "MEAS_VAL_TXT", "UNIT_TXT", "DEV_TS_UTC", "GW_RCV_TS_UTC", "RCV_TS_UTC",
            ],
            [
                # D04 时间质量样本
                ("M-D04-OK", "WO-D04", "SN-D04", 1, "pt-torque-nm", "WP-FLANGE-BOLT-01", "32.4", "N·m", "2026-12-23T09:00:00Z", "2026-12-23T09:00:00Z", "2026-12-23T09:00:01Z"),
                ("M-D04-SKEW", "WO-D04", "SN-D04", 2, "pt-torque-nm", "WP-FLANGE-BOLT-01", "32.3", "N·m", "2026-12-23T09:00:20Z", "2026-12-23T09:00:00Z", "2026-12-23T09:00:01Z"),
                ("M-D04-DELAY", "WO-D04", "SN-D04", 3, "pt-torque-nm", "WP-FLANGE-BOLT-01", "32.5", "N·m", "2026-12-23T09:00:00Z", "2026-12-23T09:00:00Z", "2026-12-23T09:00:18Z"),
                ("M-D04-BADFMT", "WO-D04", "SN-D04", 4, "pt-torque-nm", "WP-FLANGE-BOLT-01", "32.6", "N·m", "2026/12/23 09:00:00", "2026-12-23T09:00:00Z", "2026-12-23T09:00:01Z"),
                ("M-D04-NOTZ", "WO-D04", "SN-D04", 5, "pt-torque-nm", "WP-FLANGE-BOLT-01", "32.7", "N·m", "2026-12-23T09:00:00", "2026-12-23T09:00:00Z", "2026-12-23T09:00:01Z"),
                # D12 未注册测点
                ("M-D12-UNREG", "WO-D12", "SN-D12", 1, "pt-unknown-99", "WP-FLANGE-BOLT-01", "32.1", "N·m", "2026-12-23T09:12:00Z", "2026-12-23T09:12:00Z", "2026-12-23T09:12:01Z"),
            ],
        )
        conn.commit()
    finally:
        conn.close()


def _seed_wms(path: Path) -> None:
    conn = _connect(path)
    try:
        _insert_many(
            conn,
            "LOT_STOCK",
            ["LOT_NO", "MAT_CD", "QTY_ON_HAND", "UOM_CD", "LOT_STAT", "VER_NO", "UPD_TS_LOCAL"],
            [
                ("LOT-D14-A", "MAT-D14", 5000.0, "g", "AVAILABLE", "1", "2026-12-23 09:00:00"),
                ("LOT-D14-B", "MAT-D14", 2.0, "kg", "AVAILABLE", "1", "2026-12-23 09:00:00"),
                ("LOT-D14-GAP", "MAT-D14", 100.0, "g", "AVAILABLE", "1", "2026-12-23 09:00:00"),
            ],
        )
        _insert_many(
            conn,
            "MAT_ISSUE_TX",
            ["TX_ID", "LOT_NO", "EXT_WO_NO", "SN_NO", "WORK_PT_CD", "TX_TYPE", "QTY_NUM", "UOM_CD", "TX_TS_LOCAL"],
            [
                ("TX-D14-1", "LOT-D14-A", "WO-D14", "SN-D14", "WP-010", "ISSUE", 1000.0, "g", "2026-12-23 09:01:00"),
                ("TX-D14-2", "LOT-D14-A", "WO-D14", "SN-D14", "WP-010", "ISSUE", 500.0, "g", "2026-12-23 09:02:00"),
                ("TX-D14-3", "LOT-D14-A", "WO-D14", "SN-D14", "WP-010", "RETURN", -200.0, "g", "2026-12-23 09:03:00"),
                ("TX-D14-4", "LOT-D14-B", "WO-D14", "SN-D14", "WP-010", "ISSUE", 0.5, "kg", "2026-12-23 09:04:00"),
                ("TX-D14-GAP", "LOT-D14-GAP", "WO-D14-GAP", "SN-D14-GAP", "WP-010", "ISSUE", 3.0, "lb", "2026-12-23 09:05:00"),
            ],
        )
        conn.commit()
    finally:
        conn.close()


def _seed_qms(path: Path) -> None:
    conn = _connect(path)
    try:
        _insert_many(
            conn,
            "INSP_SHEET",
            ["INSP_NO", "SN_NO", "EXEC_SEQ_ID", "INSP_TYPE", "RESULT_CD", "INSPECTOR_ID", "NOTE_TXT", "VER_NO", "UPD_TS_LOCAL"],
            [
                ("INSP-D15-EMPTY", "SN-D15", 101, "FINAL", None, "insp-d15", "", "1", "2026-12-23 09:00:00"),
            ],
        )
        _insert_many(
            conn,
            "NCR_CASE",
            ["NCR_NO", "TRIGGER_REF", "SN_NO", "NCR_STAT", "DISPOSITION", "NOTE_TXT", "VER_NO", "UPD_TS_LOCAL"],
            [
                ("NCR-D15-OPEN", "INSP-D15-EMPTY", "SN-D15", "CREATED", "REWORK", "待返工复检", "1", "2026-12-23 09:00:01"),
            ],
        )
        conn.commit()
    finally:
        conn.close()


# ----------------------------------------------------------------------
# 场景中段注入补丁与修正补丁
# ----------------------------------------------------------------------
def _exec(path: Path, sql: str, params: tuple[Any, ...] = ()) -> None:
    conn = _connect(path)
    try:
        conn.execute(sql, params)
        conn.commit()
    finally:
        conn.close()


def _exec_many(path: Path, sql: str, params_list: list[tuple[Any, ...]]) -> None:
    conn = _connect(path)
    try:
        conn.executemany(sql, params_list)
        conn.commit()
    finally:
        conn.close()


def apply_d06_in_place_patch(output_dir: str | Path) -> None:
    """D06：保持 VER_NO=1 不变，原地修改 QTY_PLAN 并推进 UPD_TS_LOCAL。"""
    _exec(
        sandbox_db_paths(output_dir)["ERP"],
        "UPDATE MO_HDR SET QTY_PLAN = ?, UPD_TS_LOCAL = ? WHERE MO_NO = ?",
        ("12", "2026-12-23 12:06:00", "WO-D06"),
    )


def apply_d07_late_rev1(output_dir: str | Path) -> None:
    """D07：迟到的旧版 REV_NO=1 在新 UPD_TS_LOCAL 下补录。"""
    routes, ops, specs = _plm_bundle_rows("WO-D07", "ROUTE-D07", "1", "2026-12-23 12:07:00")
    conn = _connect(sandbox_db_paths(output_dir)["PLM"])
    try:
        _insert_many(conn, "ROUTING_REV", ROUTE_COLS, routes)
        _insert_many(conn, "OP_STEP", OP_COLS, ops)
        _insert_many(conn, "SPEC_PARAM", SPEC_COLS, specs)
        conn.commit()
    finally:
        conn.close()


def apply_d09_simulation_rev2(output_dir: str | Path) -> None:
    """D09：生产基线之后模拟源追加 REV_NO=2，用于验证来源混拼红线。"""
    routes, ops, specs = _plm_bundle_rows(
        "WO-D09", "ROUTE-D09", "2", "2026-12-23 12:09:00",
        tol_text="33.0±1.0 N·m", lsl=None, usl=None, target=None, unit_txt="N·m",
    )
    conn = _connect(sandbox_db_paths(output_dir)["PLM"])
    try:
        _insert_many(conn, "ROUTING_REV", ROUTE_COLS, routes)
        _insert_many(conn, "OP_STEP", OP_COLS, ops)
        _insert_many(conn, "SPEC_PARAM", SPEC_COLS, specs)
        conn.commit()
    finally:
        conn.close()


def apply_d10_erp_ver2(output_dir: str | Path) -> None:
    """D10：终态工单收到 ERP VER_NO=2 数量变更。"""
    _exec(
        sandbox_db_paths(output_dir)["ERP"],
        "UPDATE MO_HDR SET QTY_PLAN = ?, VER_NO = ?, UPD_TS_LOCAL = ? WHERE MO_NO = ?",
        ("12", "2", "2026-12-23 12:10:00", "WO-D10"),
    )


def _bump_plm_rev(path: Path, route_id: str, new_rev: str, upd: str, *, add_spec_id: str | None = None, spec_fields: tuple | None = None) -> None:
    conn = _connect(path)
    try:
        old_rows = conn.execute("SELECT * FROM ROUTING_REV WHERE ROUTE_ID = ? ORDER BY REV_NO DESC", (route_id,)).fetchall()
        if old_rows:
            latest = dict(old_rows[0])
            old_rev = latest["REV_NO"]
            conn.execute(
                "UPDATE ROUTING_REV SET REV_NO = ?, UPD_TS_LOCAL = ? WHERE ROUTE_ID = ? AND REV_NO = ?",
                (new_rev, upd, route_id, old_rev),
            )
            conn.execute(
                "UPDATE OP_STEP SET REV_NO = ? WHERE ROUTE_ID = ? AND REV_NO = ?",
                (new_rev, route_id, old_rev),
            )
            if not add_spec_id:
                conn.execute(
                    "UPDATE SPEC_PARAM SET REV_NO = ? WHERE ROUTE_ID = ? AND REV_NO = ?",
                    (new_rev, route_id, old_rev),
                )
        if add_spec_id and spec_fields:
            conn.execute(
                """INSERT OR REPLACE INTO SPEC_PARAM
                   (SPEC_ID, ROUTE_ID, REV_NO, OP_CODE, POINT_CD, WORK_PT_CD, STD_REF, LSL, USL, TARGET_VAL, TOL_TEXT, UNIT_TXT)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (add_spec_id, route_id, new_rev, *spec_fields),
            )
        conn.commit()
    finally:
        conn.close()


def apply_fix(output_dir: str | Path, scenario_id: str) -> dict[str, Any]:
    """应用指定场景的确定性修正补丁，返回修正摘要（可重复调用、幂等覆盖）。"""
    paths = sandbox_db_paths(output_dir)
    sid = scenario_id.upper()
    if sid == "D01":
        _exec(paths["MES"], "UPDATE SHOP_EXEC_LOG SET EXT_WO_NO = ?, UPD_TS_LOCAL = ? WHERE SN_NO = ?", ("  wo-d01  ", "2026-12-23 12:00:01", "SN-D01"))
        return {"changed": "mes_raw.SHOP_EXEC_LOG.EXT_WO_NO", "sourceRecordId": "1"}
    if sid == "D02":
        _exec_many(
            paths["ERP"],
            "UPDATE MO_HDR SET ITEM_CD = ?, VER_NO = ?, UPD_TS_LOCAL = ? WHERE MO_NO = ?",
            [
                ("MAT-D02A", "2", "2026-12-23 12:01:00", "WO-D02A"),
                ("MAT-D02B", "2", "2026-12-23 12:01:01", "WO-D02B"),
            ],
        )
        _exec(paths["ERP"], "UPDATE MO_HDR SET QTY_PLAN = ?, VER_NO = ?, UPD_TS_LOCAL = ? WHERE MO_NO = ?", ("10", "2", "2026-12-23 12:01:02", "WO-D02B"))
        _bump_plm_rev(
            paths["PLM"], "ROUTE-D02C", "2", "2026-12-23 12:01:03",
            add_spec_id="SPEC-ROUTE-D02C-2",
            spec_fields=("OP-010", "pt-torque-nm", "WP-FLANGE-BOLT-01", "std-torque", 30.0, 35.0, 32.5, None, "N·m"),
        )
        return {"changed": ["erp_raw.MO_HDR", "plm_raw.SPEC_PARAM"], "recovered": ["WO-D02A", "WO-D02B", "WO-D02C"]}
    if sid == "D03":
        _bump_plm_rev(
            paths["PLM"], "ROUTE-D03A", "2", "2026-12-23 12:03:00",
            add_spec_id="SPEC-ROUTE-D03A-2",
            spec_fields=("OP-010", "pt-torque-nm", "WP-FLANGE-BOLT-01", "std-torque", None, None, None, "32.0±1.5 N·m", "N·m"),
        )
        _bump_plm_rev(
            paths["PLM"], "ROUTE-D03B", "2", "2026-12-23 12:03:01",
            add_spec_id="SPEC-ROUTE-D03B-2",
            spec_fields=("OP-010", "pt-torque-nm", "WP-FLANGE-BOLT-01", "std-torque", None, None, None, "32.0±1.5 N·m", "N·m"),
        )
        return {"changed": "plm_raw.SPEC_PARAM", "recovered": ["WO-D03A", "WO-D03B"]}
    if sid == "D04":
        _exec_many(
            paths["MES"],
            "UPDATE TOOL_MEAS_RAW SET DEV_TS_UTC = ?, GW_RCV_TS_UTC = ?, RCV_TS_UTC = ? WHERE MEAS_ID = ?",
            [
                ("2026-12-23T09:00:00Z", "2026-12-23T09:00:00Z", "2026-12-23T09:00:01Z", "M-D04-SKEW"),
                ("2026-12-23T09:00:00Z", "2026-12-23T09:00:00Z", "2026-12-23T09:00:01Z", "M-D04-DELAY"),
                ("2026-12-23T09:00:00Z", "2026-12-23T09:00:00Z", "2026-12-23T09:00:01Z", "M-D04-BADFMT"),
                ("2026-12-23T09:00:00Z", "2026-12-23T09:00:00Z", "2026-12-23T09:00:01Z", "M-D04-NOTZ"),
            ],
        )
        return {"changed": "mes_raw.TOOL_MEAS_RAW", "recovered": ["M-D04-SKEW", "M-D04-DELAY", "M-D04-BADFMT", "M-D04-NOTZ"]}
    if sid == "D05":
        _exec(
            paths["ERP"],
            "INSERT OR REPLACE INTO MO_DTL (MO_NO, LINE_NO, COMP_CD, QTY_REQ, UPD_TS_LOCAL) VALUES (?, ?, ?, ?, ?)",
            ("WO-D05A", 1, "COMP-D05A", "6", "2026-12-23 12:05:00"),
        )
        _exec(paths["ERP"], "UPDATE MO_HDR SET VER_NO = ?, UPD_TS_LOCAL = ? WHERE MO_NO = ?", ("2", "2026-12-23 12:05:00", "WO-D05A"))
        conn = _connect(paths["PLM"])
        try:
            routes, ops, specs = _plm_bundle_rows("WO-D05B", "ROUTE-D05B", "1", "2026-12-23 12:05:01")
            _insert_many(conn, "ROUTING_REV", ROUTE_COLS, routes)
            _insert_many(conn, "OP_STEP", OP_COLS, ops)
            _insert_many(conn, "SPEC_PARAM", SPEC_COLS, specs)
            _bump_plm_rev_conn(
                conn, "ROUTE-D05C", "2", "2026-12-23 12:05:02",
                add_spec_id="SPEC-ROUTE-D05C-2",
                spec_fields=("OP-010", "pt-torque-nm", "WP-FLANGE-BOLT-01", "std-torque", 30.0, 35.0, 32.5, None, "N·m"),
            )
            conn.commit()
        finally:
            conn.close()
        return {"changed": ["erp_raw.MO_DTL", "plm_raw.SPEC_PARAM"], "recovered": ["WO-D05A", "WO-D05B", "WO-D05C"]}
    if sid == "D11":
        _exec_many(
            paths["ERP"],
            "UPDATE MO_HDR SET ITEM_CD = ?, QTY_PLAN = ?, VER_NO = ?, UPD_TS_LOCAL = ? WHERE MO_NO = ?",
            [
                ("MAT-D11-09", "5", "2", "2026-12-23 12:11:09", "WO-D11-09"),
                ("MAT-D11-10", "5", "2", "2026-12-23 12:11:10", "WO-D11-10"),
            ],
        )
        conn = _connect(paths["PLM"])
        try:
            for idx, upd in ((9, "2026-12-23 12:11:11"), (10, "2026-12-23 12:11:12")):
                routes, ops, specs = _plm_bundle_rows(f"WO-D11-{idx:02d}", f"ROUTE-D11-{idx:02d}", "1", upd)
                _insert_many(conn, "ROUTING_REV", ROUTE_COLS, routes)
                _insert_many(conn, "OP_STEP", OP_COLS, ops)
                _insert_many(conn, "SPEC_PARAM", SPEC_COLS, specs)
            conn.commit()
        finally:
            conn.close()
        return {"changed": ["erp_raw.MO_HDR", "plm_raw.ROUTING_REV"], "recovered": ["WO-D11-09", "WO-D11-10"]}
    if sid == "D12":
        _exec(paths["MES"], "UPDATE TOOL_MEAS_RAW SET POINT_CD = ? WHERE MEAS_ID = ?", ("pt-torque-nm", "M-D12-UNREG"))
        return {"changed": "mes_raw.TOOL_MEAS_RAW.POINT_CD", "recovered": ["M-D12-UNREG"]}
    if sid == "D14":
        _exec(paths["WMS"], "UPDATE MAT_ISSUE_TX SET UOM_CD = ? WHERE TX_ID = ?", ("g", "TX-D14-GAP"))
        return {"changed": "wms_raw.MAT_ISSUE_TX.UOM_CD", "recovered": ["TX-D14-GAP"]}
    if sid == "D15":
        _exec_many(
            paths["QMS"],
            "UPDATE INSP_SHEET SET RESULT_CD = ?, VER_NO = ?, UPD_TS_LOCAL = ? WHERE INSP_NO = ?",
            [("PASS", "2", "2026-12-23 12:15:00", "INSP-D15-EMPTY")],
        )
        _exec_many(
            paths["QMS"],
            "UPDATE NCR_CASE SET NCR_STAT = ?, VER_NO = ?, UPD_TS_LOCAL = ? WHERE NCR_NO = ?",
            [("CLOSED", "2", "2026-12-23 12:15:01", "NCR-D15-OPEN")],
        )
        return {"changed": "qms_raw.INSP_SHEET/NCR_CASE", "recovered": ["INSP-D15-EMPTY", "NCR-D15-OPEN"]}
    if sid in ("D06", "D07", "D08", "D09", "D10", "D13"):
        return {"changed": [], "recovered": [], "note": "该场景不依赖源表修正补丁"}
    raise KeyError(f"未知沙盘场景: {scenario_id}")


def _bump_plm_rev_conn(
    conn: sqlite3.Connection,
    route_id: str,
    new_rev: str,
    upd: str,
    *,
    add_spec_id: str | None = None,
    spec_fields: tuple | None = None,
) -> None:
    old_rows = conn.execute("SELECT * FROM ROUTING_REV WHERE ROUTE_ID = ? ORDER BY REV_NO DESC", (route_id,)).fetchall()
    if old_rows:
        old_rev = old_rows[0]["REV_NO"]
        conn.execute(
            "UPDATE ROUTING_REV SET REV_NO = ?, UPD_TS_LOCAL = ? WHERE ROUTE_ID = ? AND REV_NO = ?",
            (new_rev, upd, route_id, old_rev),
        )
        conn.execute("UPDATE OP_STEP SET REV_NO = ? WHERE ROUTE_ID = ? AND REV_NO = ?", (new_rev, route_id, old_rev))
        if not add_spec_id:
            conn.execute("UPDATE SPEC_PARAM SET REV_NO = ? WHERE ROUTE_ID = ? AND REV_NO = ?", (new_rev, route_id, old_rev))
    if add_spec_id and spec_fields:
        conn.execute(
            """INSERT OR REPLACE INTO SPEC_PARAM
               (SPEC_ID, ROUTE_ID, REV_NO, OP_CODE, POINT_CD, WORK_PT_CD, STD_REF, LSL, USL, TARGET_VAL, TOL_TEXT, UNIT_TXT)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (add_spec_id, route_id, new_rev, *spec_fields),
        )


# ----------------------------------------------------------------------
# 只读 SQL 连接器配置与插件工厂
# ----------------------------------------------------------------------
def governance_marks(origin: str = "simulation") -> dict[str, Any]:
    if origin == "production":
        return {"dataOrigin": "production", "authorityStatus": "candidate_not_approved", "source": "integration"}
    return {"dataOrigin": "simulation", "authorityStatus": "candidate_not_approved", "source": "simulated"}


def _erp_sql(extra_where: str = "") -> str:
    where = "h.DEL_FLG = 'N'"
    if extra_where:
        where += f" AND {extra_where}"
    return (
        "SELECT h.MO_NO, h.ITEM_CD, h.QTY_PLAN, h.WKCTR_CD, h.VER_NO, h.STAT_CD, h.DEL_FLG, h.UPD_TS_LOCAL, "
        "h.UPD_TS_LOCAL AS updated_at_utc, "
        "(SELECT COUNT(1) FROM MO_DTL d WHERE d.MO_NO = h.MO_NO) AS detail_count, "
        "h.MO_NO AS record_id, h.UPD_TS_LOCAL AS cursor_time, h.VER_NO AS source_version "
        "FROM MO_HDR h "
        f"WHERE {where}"
    )


def connector_specs(db_dir: str | Path) -> dict[str, dict[str, Any]]:
    """返回 5 套只读 SQL 连接器配置（供 runner 与测试复用）。"""
    paths = sandbox_db_paths(db_dir)
    return {
        "ERP": {
            "systemKind": "ERP",
            "databaseId": "erp_raw.db",
            "databasePath": str(paths["ERP"]),
            "sourceTimezone": "Asia/Shanghai",
            "allowedTables": {
                "MO_HDR": ["MO_NO", "ITEM_CD", "QTY_PLAN", "WKCTR_CD", "VER_NO", "STAT_CD", "DEL_FLG", "UPD_TS_LOCAL"],
                "MO_DTL": ["MO_NO", "LINE_NO", "COMP_CD", "QTY_REQ", "UPD_TS_LOCAL"],
                "ITEM_MST": ["ITEM_CD", "ITEM_NAME", "UOM_CD", "UPD_TS_LOCAL"],
            },
            "queries": {
                "read-erp-work-orders": {
                    "sql": _erp_sql(),
                    "recordIdColumn": "record_id",
                    "sourceTable": "MO_HDR",
                    "sourceVersionColumn": "source_version",
                    "cursorTimeColumn": "cursor_time",
                    "cursorIdColumn": "record_id",
                    "cursorTimeFormat": "local",
                    "incremental": False,
                    "filters": {"workOrderId": "MO_NO"},
                    "hooks": [
                        {"hook": "trim", "column": "MO_NO"},
                        {"hook": "fullwidth_to_halfwidth", "column": "MO_NO"},
                        {"hook": "trim", "column": "ITEM_CD"},
                        {"hook": "fullwidth_to_halfwidth", "column": "ITEM_CD"},
                        {"hook": "trim", "column": "QTY_PLAN"},
                        {"hook": "fullwidth_to_halfwidth", "column": "QTY_PLAN"},
                        {"hook": "trim", "column": "WKCTR_CD"},
                        {"hook": "trim", "column": "VER_NO"},
                        {"hook": "trim", "column": "STAT_CD"},
                        {"hook": "trim", "column": "DEL_FLG"},
                        {"hook": "localize_to_utc", "column": "updated_at_utc", "timezone": "Asia/Shanghai"},
                    ],
                },
                "incremental-erp-work-orders": {
                    "sql": _erp_sql(),
                    "recordIdColumn": "record_id",
                    "sourceTable": "MO_HDR",
                    "sourceVersionColumn": "source_version",
                    "cursorTimeColumn": "cursor_time",
                    "cursorIdColumn": "record_id",
                    "cursorTimeFormat": "local",
                    "incremental": True,
                    "filters": {"workOrderId": "MO_NO"},
                    "hooks": [
                        {"hook": "trim", "column": "MO_NO"},
                        {"hook": "fullwidth_to_halfwidth", "column": "MO_NO"},
                        {"hook": "trim", "column": "ITEM_CD"},
                        {"hook": "fullwidth_to_halfwidth", "column": "ITEM_CD"},
                        {"hook": "trim", "column": "QTY_PLAN"},
                        {"hook": "fullwidth_to_halfwidth", "column": "QTY_PLAN"},
                        {"hook": "trim", "column": "WKCTR_CD"},
                        {"hook": "trim", "column": "VER_NO"},
                        {"hook": "trim", "column": "STAT_CD"},
                        {"hook": "trim", "column": "DEL_FLG"},
                        {"hook": "localize_to_utc", "column": "updated_at_utc", "timezone": "Asia/Shanghai"},
                    ],
                },
                "incremental-d11-erp-work-orders": {
                    "sql": _erp_sql("h.MO_NO LIKE 'WO-D11-%'"),
                    "recordIdColumn": "record_id",
                    "sourceTable": "MO_HDR",
                    "sourceVersionColumn": "source_version",
                    "cursorTimeColumn": "cursor_time",
                    "cursorIdColumn": "record_id",
                    "cursorTimeFormat": "local",
                    "incremental": True,
                    "hooks": [
                        {"hook": "trim", "column": "MO_NO"},
                        {"hook": "trim", "column": "ITEM_CD"},
                        {"hook": "trim", "column": "QTY_PLAN"},
                        {"hook": "trim", "column": "VER_NO"},
                    ],
                },
            },
        },
        "PLM": {
            "systemKind": "PLM",
            "databaseId": "plm_raw.db",
            "databasePath": str(paths["PLM"]),
            "sourceTimezone": "Asia/Shanghai",
            "allowedTables": {
                "ROUTING_REV": ["ROUTE_ID", "REV_NO", "PART_NO", "WO_REF_NO", "EFF_FLAG", "UPD_TS_LOCAL"],
                "OP_STEP": ["ROUTE_ID", "REV_NO", "OP_SEQ", "OP_CODE", "OP_NAME", "ROLE_HINT"],
                "SPEC_PARAM": [
                    "SPEC_ID", "ROUTE_ID", "REV_NO", "OP_CODE", "POINT_CD", "WORK_PT_CD",
                    "STD_REF", "LSL", "USL", "TARGET_VAL", "TOL_TEXT", "UNIT_TXT",
                ],
            },
            "queries": {
                "read-plm-routes": {
                    "sql": (
                        "SELECT ROUTE_ID, REV_NO, PART_NO, WO_REF_NO, EFF_FLAG, UPD_TS_LOCAL, "
                        "ROUTE_ID || ':' || REV_NO AS record_id, UPD_TS_LOCAL AS cursor_time, REV_NO AS source_version "
                        "FROM ROUTING_REV"
                    ),
                    "recordIdColumn": "record_id",
                    "sourceTable": "ROUTING_REV",
                    "sourceVersionColumn": "source_version",
                    "cursorTimeColumn": "cursor_time",
                    "cursorIdColumn": "record_id",
                    "cursorTimeFormat": "local",
                    "incremental": True,
                    "filters": {"routeId": "ROUTE_ID", "revNo": "REV_NO"},
                    "hooks": [
                        {"hook": "trim", "column": "ROUTE_ID"},
                        {"hook": "trim", "column": "REV_NO"},
                        {"hook": "trim", "column": "PART_NO"},
                        {"hook": "trim", "column": "WO_REF_NO"},
                        {"hook": "trim", "column": "EFF_FLAG"},
                    ],
                },
                "read-plm-operations": {
                    "sql": (
                        "SELECT ROUTE_ID, REV_NO, OP_SEQ, OP_CODE, OP_NAME, ROLE_HINT, "
                        "ROUTE_ID || ':' || REV_NO || ':' || OP_SEQ AS record_id FROM OP_STEP"
                    ),
                    "recordIdColumn": "record_id",
                    "sourceTable": "OP_STEP",
                    "filters": {"routeId": "ROUTE_ID", "revNo": "REV_NO"},
                    "hooks": [
                        {"hook": "trim", "column": "ROUTE_ID"},
                        {"hook": "trim", "column": "REV_NO"},
                        {"hook": "trim", "column": "OP_CODE"},
                        {"hook": "trim", "column": "OP_NAME"},
                        {"hook": "trim", "column": "ROLE_HINT"},
                    ],
                },
                "read-plm-specs": {
                    "sql": (
                        "SELECT SPEC_ID, ROUTE_ID, REV_NO, OP_CODE, POINT_CD, WORK_PT_CD, STD_REF, "
                        "LSL, USL, TARGET_VAL, TOL_TEXT, UNIT_TXT, SPEC_ID AS record_id FROM SPEC_PARAM"
                    ),
                    "recordIdColumn": "record_id",
                    "sourceTable": "SPEC_PARAM",
                    "filters": {"routeId": "ROUTE_ID", "revNo": "REV_NO"},
                    "hooks": [
                        {"hook": "trim", "column": "SPEC_ID"},
                        {"hook": "trim", "column": "ROUTE_ID"},
                        {"hook": "trim", "column": "REV_NO"},
                        {"hook": "trim", "column": "OP_CODE"},
                        {"hook": "trim", "column": "POINT_CD"},
                        {"hook": "trim", "column": "WORK_PT_CD"},
                        {"hook": "trim", "column": "STD_REF"},
                        {"hook": "trim", "column": "TOL_TEXT"},
                        {"hook": "trim", "column": "UNIT_TXT"},
                        {"hook": "parse_tolerance_text", "column": "TOL_TEXT", "allowedUnits": PLM_ALLOWED_UNITS},
                    ],
                },
            },
        },
        "MES": {
            "systemKind": "MES",
            "databaseId": "mes_raw.db",
            "databasePath": str(paths["MES"]),
            "sourceTimezone": "Asia/Shanghai",
            "allowedTables": {
                "SHOP_EXEC_LOG": [
                    "SEQ_ID", "EXT_WO_NO", "SN_NO", "OP_CODE", "WORK_PT_CD", "ROLE_ID",
                    "EXEC_STATE", "ACTOR_ID", "EXEC_TS_LOCAL", "UPD_TS_LOCAL",
                ],
                "TOOL_MEAS_RAW": [
                    "MEAS_ID", "EXT_WO_NO", "SN_NO", "EXEC_SEQ_ID", "POINT_CD", "WORK_PT_CD",
                    "MEAS_VAL_TXT", "UNIT_TXT", "DEV_TS_UTC", "GW_RCV_TS_UTC", "RCV_TS_UTC",
                ],
            },
            "queries": {
                "read-mes-exec-logs": {
                    "sql": (
                        "SELECT SEQ_ID, EXT_WO_NO, SN_NO, OP_CODE, WORK_PT_CD, ROLE_ID, EXEC_STATE, ACTOR_ID, "
                        "EXEC_TS_LOCAL, UPD_TS_LOCAL, SEQ_ID AS record_id, UPD_TS_LOCAL AS cursor_time "
                        "FROM SHOP_EXEC_LOG"
                    ),
                    "recordIdColumn": "record_id",
                    "sourceTable": "SHOP_EXEC_LOG",
                    "cursorTimeColumn": "cursor_time",
                    "cursorIdColumn": "SEQ_ID",
                    "cursorIdType": "integer",
                    "cursorTimeFormat": "local",
                    "incremental": True,
                    "filters": {"workOrderId": "EXT_WO_NO"},
                    "hooks": [
                        {"hook": "trim", "column": "EXT_WO_NO"},
                        {"hook": "trim", "column": "SN_NO"},
                        {"hook": "trim", "column": "OP_CODE"},
                        {"hook": "trim", "column": "EXEC_STATE"},
                        {"hook": "trim", "column": "ACTOR_ID"},
                    ],
                },
                "incremental-d13-mes-exec-log": {
                    "sql": (
                        "SELECT SEQ_ID, EXT_WO_NO, SN_NO, OP_CODE, WORK_PT_CD, ROLE_ID, EXEC_STATE, ACTOR_ID, "
                        "EXEC_TS_LOCAL, UPD_TS_LOCAL, SEQ_ID AS record_id, UPD_TS_LOCAL AS cursor_time "
                        "FROM SHOP_EXEC_LOG WHERE EXT_WO_NO = 'WO-D13'"
                    ),
                    "recordIdColumn": "record_id",
                    "sourceTable": "SHOP_EXEC_LOG",
                    "cursorTimeColumn": "cursor_time",
                    "cursorIdColumn": "SEQ_ID",
                    "cursorIdType": "integer",
                    "cursorTimeFormat": "local",
                    "incremental": True,
                    "hooks": [
                        {"hook": "trim", "column": "EXT_WO_NO"},
                        {"hook": "trim", "column": "SN_NO"},
                        {"hook": "trim", "column": "OP_CODE"},
                        {"hook": "trim", "column": "EXEC_STATE"},
                        {"hook": "trim", "column": "ACTOR_ID"},
                    ],
                },
                "read-mes-measurements": {
                    "sql": (
                        "SELECT MEAS_ID, EXT_WO_NO, SN_NO, EXEC_SEQ_ID, POINT_CD, WORK_PT_CD, MEAS_VAL_TXT, "
                        "UNIT_TXT, DEV_TS_UTC, GW_RCV_TS_UTC, RCV_TS_UTC, MEAS_ID AS record_id FROM TOOL_MEAS_RAW"
                    ),
                    "recordIdColumn": "record_id",
                    "sourceTable": "TOOL_MEAS_RAW",
                    "filters": {"workOrderId": "EXT_WO_NO", "measurementId": "MEAS_ID"},
                    "hooks": [
                        {"hook": "trim", "column": "MEAS_ID"},
                        {"hook": "trim", "column": "EXT_WO_NO"},
                        {"hook": "trim", "column": "SN_NO"},
                        {"hook": "trim", "column": "POINT_CD"},
                        {"hook": "trim", "column": "WORK_PT_CD"},
                        {"hook": "trim", "column": "MEAS_VAL_TXT"},
                        {"hook": "trim", "column": "UNIT_TXT"},
                    ],
                },
            },
        },
        "WMS": {
            "systemKind": "WMS",
            "databaseId": "wms_raw.db",
            "databasePath": str(paths["WMS"]),
            "sourceTimezone": "Asia/Shanghai",
            "allowedTables": {
                "LOT_STOCK": ["LOT_NO", "MAT_CD", "QTY_ON_HAND", "UOM_CD", "LOT_STAT", "VER_NO", "UPD_TS_LOCAL"],
                "MAT_ISSUE_TX": [
                    "TX_ID", "LOT_NO", "EXT_WO_NO", "SN_NO", "WORK_PT_CD", "TX_TYPE", "QTY_NUM", "UOM_CD", "TX_TS_LOCAL",
                ],
            },
            "queries": {
                "read-material-lot": {
                    "sql": (
                        "SELECT LOT_NO AS record_id, LOT_NO AS materialLotId, LOT_NO AS lotNumber, "
                        "MAT_CD AS materialCode, QTY_ON_HAND AS quantity, UOM_CD AS unitOfMeasure, UOM_CD AS unit, "
                        "LOT_STAT AS lotStatus, VER_NO AS sourceVersion, UPD_TS_LOCAL FROM LOT_STOCK"
                    ),
                    "recordIdColumn": "record_id",
                    "sourceTable": "LOT_STOCK",
                    "sourceVersionColumn": "sourceVersion",
                    "shape": "item",
                    "filters": {"materialLotId": "materialLotId"},
                    "hooks": [
                        {"hook": "trim", "column": "materialLotId"},
                        {"hook": "trim", "column": "materialCode"},
                        {"hook": "trim", "column": "unitOfMeasure"},
                        {"hook": "trim", "column": "unit"},
                        {"hook": "trim", "column": "lotStatus"},
                    ],
                },
                "read-material-consumptions": {
                    "sql": (
                        "SELECT TX_ID AS record_id, TX_ID AS consumptionId, LOT_NO AS materialLotId, "
                        "EXT_WO_NO AS workOrderId, SN_NO AS productSnId, WORK_PT_CD AS workPointCode, "
                        "TX_TYPE AS txType, QTY_NUM AS consumedQuantity, QTY_NUM AS quantity, "
                        "UOM_CD AS unitOfMeasure, TX_TS_LOCAL AS occurredAt, TX_TS_LOCAL FROM MAT_ISSUE_TX"
                    ),
                    "recordIdColumn": "record_id",
                    "sourceTable": "MAT_ISSUE_TX",
                    "filters": {"materialLotId": "materialLotId", "workOrderId": "workOrderId"},
                    "hooks": [
                        {"hook": "trim", "column": "materialLotId"},
                        {"hook": "trim", "column": "workOrderId"},
                        {"hook": "trim", "column": "productSnId"},
                        {"hook": "trim", "column": "workPointCode"},
                        {"hook": "trim", "column": "txType"},
                        {"hook": "trim", "column": "unitOfMeasure"},
                        {"hook": "trim", "column": "occurredAt"},
                    ],
                },
            },
        },
        "QMS": {
            "systemKind": "QMS",
            "databaseId": "qms_raw.db",
            "databasePath": str(paths["QMS"]),
            "sourceTimezone": "Asia/Shanghai",
            "allowedTables": {
                "INSP_SHEET": [
                    "INSP_NO", "SN_NO", "EXEC_SEQ_ID", "INSP_TYPE", "RESULT_CD", "INSPECTOR_ID", "NOTE_TXT", "VER_NO", "UPD_TS_LOCAL",
                ],
                "NCR_CASE": [
                    "NCR_NO", "TRIGGER_REF", "SN_NO", "NCR_STAT", "DISPOSITION", "NOTE_TXT", "VER_NO", "UPD_TS_LOCAL",
                ],
            },
            "queries": {
                "incremental-qms-inspections": {
                    "sql": (
                        "SELECT INSP_NO, SN_NO, EXEC_SEQ_ID, INSP_TYPE, RESULT_CD, INSPECTOR_ID, NOTE_TXT, VER_NO, UPD_TS_LOCAL, "
                        "INSP_NO AS record_id, UPD_TS_LOCAL AS cursor_time, VER_NO AS source_version FROM INSP_SHEET"
                    ),
                    "recordIdColumn": "record_id",
                    "sourceTable": "INSP_SHEET",
                    "sourceVersionColumn": "source_version",
                    "cursorTimeColumn": "cursor_time",
                    "cursorIdColumn": "record_id",
                    "cursorTimeFormat": "local",
                    "incremental": True,
                    "filters": {"inspectionId": "INSP_NO"},
                    "hooks": [
                        {"hook": "trim", "column": "INSP_NO"},
                        {"hook": "trim", "column": "SN_NO"},
                        {"hook": "trim", "column": "INSP_TYPE"},
                        {"hook": "trim", "column": "RESULT_CD"},
                        {"hook": "trim", "column": "INSPECTOR_ID"},
                        {"hook": "trim", "column": "NOTE_TXT"},
                        {"hook": "trim", "column": "VER_NO"},
                    ],
                },
                "incremental-qms-ncrs": {
                    "sql": (
                        "SELECT NCR_NO, TRIGGER_REF, SN_NO, NCR_STAT, DISPOSITION, NOTE_TXT, VER_NO, UPD_TS_LOCAL, "
                        "NCR_NO AS record_id, UPD_TS_LOCAL AS cursor_time, VER_NO AS source_version FROM NCR_CASE"
                    ),
                    "recordIdColumn": "record_id",
                    "sourceTable": "NCR_CASE",
                    "sourceVersionColumn": "source_version",
                    "cursorTimeColumn": "cursor_time",
                    "cursorIdColumn": "record_id",
                    "cursorTimeFormat": "local",
                    "incremental": True,
                    "filters": {"ncrId": "NCR_NO"},
                    "hooks": [
                        {"hook": "trim", "column": "NCR_NO"},
                        {"hook": "trim", "column": "TRIGGER_REF"},
                        {"hook": "trim", "column": "SN_NO"},
                        {"hook": "trim", "column": "NCR_STAT"},
                        {"hook": "trim", "column": "DISPOSITION"},
                        {"hook": "trim", "column": "NOTE_TXT"},
                        {"hook": "trim", "column": "VER_NO"},
                    ],
                },
            },
        },
    }


def create_sandbox_connector(
    db_dir: str | Path,
    system: str,
    *,
    origin: str = "simulation",
    mapping_version: str = "v1",
) -> SqlReadonlyConnectorPlugin:
    spec = connector_specs(db_dir)[system.upper()]
    return SqlReadonlyConnectorPlugin(
        spec["databasePath"],
        queries=spec["queries"],
        allowed_tables=spec["allowedTables"],
        database_id=spec["databaseId"],
        source_timezone=spec["sourceTimezone"],
        governance_marks=governance_marks(origin),
        mapping_version=mapping_version,
    )


# ----------------------------------------------------------------------
# 轻量业务辅助：规范化、时间质量、单位换算、检验状态
# ----------------------------------------------------------------------
_FULLWIDTH_TRANS = str.maketrans({chr(code): chr(code - 0xFEE0) for code in range(0xFF01, 0xFF5F)} | {0x3000: " "})


def canonicalize_work_order_ref(raw: Any) -> tuple[str | None, str | None]:
    """返回 (规范化工单号, 错误码)。仅做去除首尾/全角空白与统一大写；未登记分隔符变体不猜测。"""
    if not isinstance(raw, str):
        return None, "E_MAPPING_VALIDATION"
    normalized = raw.translate(_FULLWIDTH_TRANS).strip().upper()
    if not normalized:
        return None, "E_MAPPING_VALIDATION"
    if any(sep in normalized for sep in ("_", "/", "\\", "#", " ")):
        return None, "E_MAPPING_VALIDATION"
    return normalized, None


def evaluate_measurement_time_quality(
    *,
    measurement_id: str,
    dev_ts_utc: Any,
    gw_rcv_ts_utc: Any,
    rcv_ts_utc: Any,
    max_clock_skew_ms: int = 5000,
    max_transport_delay_ms: int = 5000,
) -> dict[str, Any]:
    """D04：分别判断设备时钟偏差（DEV vs GW）与采集/传输延迟（GW vs RCV）。"""
    errors: list[str] = []
    warnings: list[str] = []
    parsed: dict[str, datetime | None] = {}
    for field_name, value in (
        ("dev_ts_utc", dev_ts_utc),
        ("gw_rcv_ts_utc", gw_rcv_ts_utc),
        ("rcv_ts_utc", rcv_ts_utc),
    ):
        dt, report = validate_rfc3339(value, field_name, path=f"$.{measurement_id}")
        parsed[field_name] = dt
        if not report.passed:
            for issue in report.issues:
                if issue.code not in errors:
                    errors.append(issue.code)
    if errors:
        return {
            "measurementId": measurement_id,
            "timeQualityStatus": "INVALID",
            "clockSkewMs": None,
            "transportDelayMs": None,
            "errorCodes": errors,
            "warningCodes": [],
            "thresholds": {
                "maxClockSkewMs": max_clock_skew_ms,
                "maxTransportDelayMs": max_transport_delay_ms,
            },
        }
    assert parsed["dev_ts_utc"] and parsed["gw_rcv_ts_utc"] and parsed["rcv_ts_utc"]
    clock_skew_ms = int(round(abs((parsed["dev_ts_utc"] - parsed["gw_rcv_ts_utc"]).total_seconds()) * 1000))
    transport_delay_ms = int(round(abs((parsed["rcv_ts_utc"] - parsed["gw_rcv_ts_utc"]).total_seconds()) * 1000))
    time_quality = "OK"
    if clock_skew_ms > max_clock_skew_ms:
        time_quality = "CLOCK_SKEW_EXCEEDED"
        warnings.append(W_TIME_CLOCK_SKEW)
    if transport_delay_ms > max_transport_delay_ms:
        warnings.append(W_TIME_TRANSPORT_DELAY)
    return {
        "measurementId": measurement_id,
        "timeQualityStatus": time_quality,
        "clockSkewMs": clock_skew_ms,
        "transportDelayMs": transport_delay_ms,
        "errorCodes": [],
        "warningCodes": warnings,
        "thresholds": {
            "maxClockSkewMs": max_clock_skew_ms,
            "maxTransportDelayMs": max_transport_delay_ms,
        },
    }


def aggregate_material_consumptions(
    items: list[dict[str, Any]],
    conversion_table: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """D14：发料正数量、退料负数量抵扣；显式单位换算，不静默相加不可换算项。"""
    table = conversion_table or D14_UNIT_CONVERSION
    accepted: list[dict[str, Any]] = []
    gaps: list[dict[str, Any]] = []
    net_base = 0.0
    net_by_lot: dict[str, float] = {}
    for item in items:
        tx_id = str(item.get("consumptionId") or item.get("TX_ID") or item.get("txId") or "")
        tx_type = str(item.get("txType") or item.get("TX_TYPE") or "").strip().upper()
        unit = str(item.get("unitOfMeasure") or item.get("UOM_CD") or "").strip()
        raw_qty = item.get("consumedQuantity")
        if raw_qty is None:
            raw_qty = item.get("quantity", item.get("QTY_NUM"))
        location = item.get("sourceLocation") if isinstance(item.get("sourceLocation"), dict) else {
            "sourceDb": "wms_raw.db",
            "sourceTable": "MAT_ISSUE_TX",
            "sourceRecordId": tx_id,
            "field": "UOM_CD",
            "sourceVersion": item.get("sourceVersion"),
        }
        try:
            qty = float(raw_qty)
        except (TypeError, ValueError):
            gaps.append({
                "txId": tx_id,
                "errorCode": "E_MAPPING_VALIDATION",
                "message": f"发料数量不是数值: {raw_qty!r}",
                "sourceLocation": {**location, "field": "QTY_NUM"},
            })
            continue
        if tx_type == "ISSUE" and qty <= 0:
            gaps.append({
                "txId": tx_id,
                "errorCode": "E_MAPPING_VALIDATION",
                "message": "ISSUE 数量必须为正数",
                "sourceLocation": {**location, "field": "QTY_NUM"},
            })
            continue
        if tx_type == "RETURN" and qty >= 0:
            gaps.append({
                "txId": tx_id,
                "errorCode": "E_MAPPING_VALIDATION",
                "message": "RETURN 数量必须为负数（退料抵扣）",
                "sourceLocation": {**location, "field": "QTY_NUM"},
            })
            continue
        if tx_type not in ("ISSUE", "RETURN"):
            gaps.append({
                "txId": tx_id,
                "errorCode": "E_MAPPING_VALIDATION",
                "message": f"未知发料流水类型: {tx_type!r}",
                "sourceLocation": {**location, "field": "TX_TYPE"},
            })
            continue
        if not unit:
            gaps.append({
                "txId": tx_id,
                "errorCode": "E_UNIT_MISSING",
                "message": "发料流水缺少计量单位",
                "sourceLocation": {**location, "field": "UOM_CD"},
            })
            continue
        rule = table.get(unit)
        if not rule:
            gaps.append({
                "txId": tx_id,
                "errorCode": "E_UNIT_UNREGISTERED",
                "message": f"未登记计量单位: {unit}",
                "sourceLocation": {**location, "field": "UOM_CD"},
            })
            continue
        factor = float(rule.get("factor", 1.0))
        base_unit = str(rule.get("baseUnit") or "g")
        converted = round(qty * factor, 9)
        accepted.append({
            "txId": tx_id,
            "txType": tx_type,
            "quantity": qty,
            "unit": unit,
            "convertedQuantity": converted,
            "baseUnit": base_unit,
            "lotNo": item.get("materialLotId") or item.get("LOT_NO"),
            "sourceLocation": location,
        })
        net_base += converted
        lot_no = str(item.get("materialLotId") or item.get("LOT_NO") or "")
        net_by_lot[lot_no] = round(net_by_lot.get(lot_no, 0.0) + converted, 9)
    return {
        "baseUnit": "g",
        "netBaseQuantity": round(net_base, 9),
        "netByLot": net_by_lot,
        "accepted": accepted,
        "gaps": gaps,
        "conversionTable": table,
    }


def map_inspection_sheet(row: dict[str, Any]) -> dict[str, Any]:
    """D15：空壳检验单（RESULT_CD IS NULL）必须保持 PENDING，严禁误判 PASS。"""
    raw_result = row.get("RESULT_CD")
    if raw_result is None or not str(raw_result).strip():
        return {
            "inspectionId": row.get("INSP_NO") or row.get("record_id"),
            "status": "PENDING",
            "inspectionResult": None,
            "executionSeqId": row.get("EXEC_SEQ_ID"),
            "inspectorId": row.get("INSPECTOR_ID"),
            "sourceLocation": row.get("sourceLocation"),
        }
    result = str(raw_result).strip().upper()
    if result not in ("PASS", "FAIL", "CONDITIONAL"):
        result = "FAIL"
    return {
        "inspectionId": row.get("INSP_NO") or row.get("record_id"),
        "status": result,
        "inspectionResult": result,
        "executionSeqId": row.get("EXEC_SEQ_ID"),
        "inspectorId": row.get("INSPECTOR_ID"),
        "sourceLocation": row.get("sourceLocation"),
    }


def source_input_digest(paths: dict[str, Path]) -> str:
    """对所有源库文件计算稳定内容摘要，供报告记录输入数据哈希。"""
    digest = hashlib.sha256()
    for system in sorted(paths):
        path = paths[system]
        if path.exists():
            digest.update(system.encode("utf-8"))
            digest.update(path.read_bytes())
    return digest.hexdigest()


__all__ = [
    "D14_UNIT_CONVERSION",
    "DB_FILENAMES",
    "DEFAULT_D04_THRESHOLDS",
    "PLM_ALLOWED_UNITS",
    "SANDBOX_DISCLAIMER",
    "SANDBOX_SEED",
    "SCENARIO_IDS",
    "aggregate_material_consumptions",
    "apply_d06_in_place_patch",
    "apply_d07_late_rev1",
    "apply_d09_simulation_rev2",
    "apply_d10_erp_ver2",
    "apply_fix",
    "canonicalize_work_order_ref",
    "connector_specs",
    "create_sandbox_connector",
    "evaluate_measurement_time_quality",
    "governance_marks",
    "map_inspection_sheet",
    "reset_sandbox_dbs",
    "sandbox_db_paths",
    "source_input_digest",
]