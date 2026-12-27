"""通用只读 SQL 视图连接器插件（v0.7 沙盘可复用层）。

设计边界：
- 只通过 SQLite 只读 URI（``mode=ro``）打开外部源库，并同时启用 ``PRAGMA query_only``；
- 所有查询来自连接器配置，不允许外部输入拼接 SQL；运行时值全部使用参数绑定；
- 加载期校验单条只读语句、允许表/列与函数，并在查询执行时用 SQLite authorizer 做强约束；
- 支持基于 ``(cursor_time, record_id)`` 的复合游标增量分页、固定高水位、分页上限与超时；
- 仅提供 4 类显式声明的无损/确定性字段规范化钩子，解析失败保留原值并标记错误，不做猜测。

生产接入红线（v0.8 文档收口）：
- 连接器注册时应显式配置 ``enforcedDataOrigin``（如 ``production`` / ``simulation``），
  候选生成以连接器配置为唯一来源信任锚点，外部报文不得自报升级为生产来源；
- 面向生产 PLM 的只读视图**必须**显式带入生命周期状态过滤条件，例如仅放行
  ``STATE = 'RELEASED'`` 或批产冻结版本，排除草稿、工艺仿真预研方案与未发布版本；
  不得直接对全量 PLM 主表提供无过滤只读查询。

客户接入示例配置见 ``docs/operations/sql-readonly-connector-guide.md``。

本模块仅依赖标准库，不反向依赖 ``control_plane`` 的运行状态；异常类型复用
``control_plane.integration.IntegrationCallError`` 以接入统一错误分类。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import time
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from control_plane.integration import IntegrationCallError

SQL_READONLY_CONNECTOR_TYPE = "sql-readonly"
SQL_READONLY_CAPABILITIES = ["read", "incremental", "health"]

_ALLOWED_HOOKS = frozenset({"trim", "fullwidth_to_halfwidth", "localize_to_utc", "parse_tolerance_text"})
_ALLOWED_SQL_FUNCTIONS = frozenset(
    {
        "abs",
        "coalesce",
        "count",
        "date",
        "datetime",
        "ifnull",
        "instr",
        "julianday",
        "length",
        "like",
        "lower",
        "ltrim",
        "max",
        "min",
        "nullif",
        "printf",
        "replace",
        "round",
        "rtrim",
        "strftime",
        "substr",
        "sum",
        "time",
        "trim",
        "typeof",
        "unicode",
        "unixepoch",
        "upper",
    }
)
_FORBIDDEN_SQL_KEYWORDS = frozenset(
    {
        "ALTER",
        "ANALYZE",
        "ATTACH",
        "BEGIN",
        "COMMIT",
        "CREATE",
        "DELETE",
        "DETACH",
        "DROP",
        "INSERT",
        "PRAGMA",
        "REINDEX",
        "RELEASE",
        "REPLACE",
        "ROLLBACK",
        "SAVEPOINT",
        "TRUNCATE",
        "UPDATE",
        "VACUUM",
    }
)
_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_LOCAL_CURSOR_RE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")
_UTC_CURSOR_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z$")
_TOLERANCE_TEXT_RE = re.compile(
    r"^\s*([+-]?(?:\d+(?:\.\d+)?|\.\d+))\s*±\s*([+-]?(?:\d+(?:\.\d+)?|\.\d+))\s*([^\s]+)\s*$"
)
_FULLWIDTH_TRANSLATION = str.maketrans(
    {chr(code): chr(code - 0xFEE0) for code in range(0xFF01, 0xFF5F)} | {0x3000: " "}
)


class SqlReadonlyConfigError(ValueError):
    """连接器配置不满足只读/白名单边界。"""

    code = "E_CONFIG_INVALID"

    def __init__(self, message: str, *, path: str = "$") -> None:
        super().__init__(message)
        self.message = message
        self.path = path


def _nth_weekday(year: int, month: int, weekday: int, nth: int) -> int:
    """返回某月第 nth 个星期 weekday 的日号；nth=-1 表示最后一个。"""
    if nth > 0:
        first = date(year, month, 1)
        return 1 + (weekday - first.weekday()) % 7 + (nth - 1) * 7
    if month == 12:
        last = date(year + 1, 1, 1) - timedelta(days=1)
    else:
        last = date(year, month + 1, 1) - timedelta(days=1)
    return last.day - (last.weekday() - weekday) % 7


class _FallbackRule:
    """Windows 无 IANA tzdata 时的内置最小回退规则（仅覆盖明确列出的时区）。"""

    def __init__(
        self,
        *,
        standard_offset_minutes: int,
        daylight_offset_minutes: int | None = None,
        start_month: int = 0,
        start_week: int = 1,
        start_weekday: int = 6,
        start_hour: int = 2,
        end_month: int = 0,
        end_week: int = 1,
        end_weekday: int = 6,
        end_hour: int = 2,
    ) -> None:
        self.standard_offset = timedelta(minutes=standard_offset_minutes)
        self.daylight_offset = (
            timedelta(minutes=daylight_offset_minutes)
            if daylight_offset_minutes is not None
            else self.standard_offset
        )
        self.has_dst = daylight_offset_minutes is not None
        self.start_month = start_month
        self.start_week = start_week
        self.start_weekday = start_weekday
        self.start_hour = start_hour
        self.end_month = end_month
        self.end_week = end_week
        self.end_weekday = end_weekday
        self.end_hour = end_hour

    def _transitions(self, year: int) -> tuple[datetime, datetime]:
        start_day = _nth_weekday(year, self.start_month, self.start_weekday, self.start_week)
        end_day = _nth_weekday(year, self.end_month, self.end_weekday, self.end_week)
        start_wall = datetime(year, self.start_month, start_day, self.start_hour)
        end_wall = datetime(year, self.end_month, end_day, self.end_hour)
        return (
            (start_wall - self.standard_offset).replace(tzinfo=timezone.utc),
            (end_wall - self.daylight_offset).replace(tzinfo=timezone.utc),
        )

    def offset_for_utc(self, utc_dt: datetime) -> timedelta:
        if not self.has_dst:
            return self.standard_offset
        start_utc, end_utc = self._transitions(utc_dt.year)
        return self.daylight_offset if start_utc <= utc_dt < end_utc else self.standard_offset

    def wall_from_utc(self, utc_dt: datetime) -> datetime:
        return (utc_dt + self.offset_for_utc(utc_dt)).replace(tzinfo=None)

    def candidate_utcs(self, naive: datetime) -> list[datetime]:
        offsets = {self.standard_offset, self.daylight_offset}
        candidates = []
        for offset in offsets:
            utc_dt = (naive - offset).replace(tzinfo=timezone.utc)
            if self.offset_for_utc(utc_dt) == offset:
                candidates.append(utc_dt)
        return sorted(set(candidates))


_FALLBACK_ZONES: dict[str, _FallbackRule] = {
    "UTC": _FallbackRule(standard_offset_minutes=0),
    "Etc/UTC": _FallbackRule(standard_offset_minutes=0),
    "Asia/Shanghai": _FallbackRule(standard_offset_minutes=480),
    "Asia/Chongqing": _FallbackRule(standard_offset_minutes=480),
    "Asia/Singapore": _FallbackRule(standard_offset_minutes=480),
    "Asia/Tokyo": _FallbackRule(standard_offset_minutes=540),
    "Asia/Seoul": _FallbackRule(standard_offset_minutes=540),
    # 以下两个带夏令时规则的时区用于验证歧义/不存在本地时间策略。
    "Europe/Berlin": _FallbackRule(
        standard_offset_minutes=60,
        daylight_offset_minutes=120,
        start_month=3,
        start_week=-1,
        start_weekday=6,
        start_hour=2,
        end_month=10,
        end_week=-1,
        end_weekday=6,
        end_hour=3,
    ),
    "America/New_York": _FallbackRule(
        standard_offset_minutes=-300,
        daylight_offset_minutes=-240,
        start_month=3,
        start_week=2,
        start_weekday=6,
        start_hour=2,
        end_month=11,
        end_week=1,
        end_weekday=6,
        end_hour=2,
    ),
}


class _ZoneAdapter:
    """优先使用标准库 zoneinfo；Windows 缺少 tzdata 时回退到明确列出的内置规则。"""

    def __init__(self, name: str) -> None:
        self.name = name
        self._zone: ZoneInfo | None = None
        self._rule: _FallbackRule | None = None
        try:
            self._zone = ZoneInfo(name)
        except ZoneInfoNotFoundError:
            self._rule = _FALLBACK_ZONES.get(name)
            if self._rule is None:
                raise SqlReadonlyConfigError(
                    f"未知 IANA 时区（当前系统缺少 tzdata，可回退时区见内置清单）: {name!r}",
                    path="$.sourceTimezone",
                )

    def wall_from_utc(self, utc_dt: datetime) -> datetime:
        if self._zone is not None:
            return utc_dt.astimezone(self._zone).replace(tzinfo=None)
        assert self._rule is not None
        return self._rule.wall_from_utc(utc_dt)

    def candidate_utcs(self, naive: datetime) -> list[datetime]:
        if self._zone is not None:
            candidates = {
                naive.replace(tzinfo=self._zone, fold=0).astimezone(timezone.utc),
                naive.replace(tzinfo=self._zone, fold=1).astimezone(timezone.utc),
            }
            return sorted(candidates)
        assert self._rule is not None
        return self._rule.candidate_utcs(naive)


@dataclass(frozen=True)
class _QuerySpec:
    operation: str
    sql: str
    record_id_column: str
    source_table: str
    source_version_column: str | None
    cursor_time_column: str | None
    cursor_id_column: str | None
    cursor_time_format: str
    cursor_id_type: str
    incremental: bool
    shape: str
    filters: dict[str, str]
    hooks: tuple[dict[str, Any], ...]
    max_rows: int
    page_size: int
    timeout_ms: int
    source_db: str


def _cfg(mapping: dict[str, Any], camel: str, snake: str, default: Any = None) -> Any:
    if camel in mapping:
        return mapping[camel]
    if snake in mapping:
        return mapping[snake]
    return default


def _require_identifier(value: Any, *, path: str) -> str:
    if not isinstance(value, str) or not _IDENTIFIER_RE.match(value):
        raise SqlReadonlyConfigError(f"列名/标识符不合法: {value!r}", path=path)
    return value


def _scan_single_statement(sql: Any, *, path: str) -> str:
    """扫描 SQL 文本：拒绝多语句、注释外危险关键字，只允许单条 SELECT/WITH。"""
    if not isinstance(sql, str) or not sql.strip():
        raise SqlReadonlyConfigError("查询 SQL 不能为空", path=path)
    if "\x00" in sql:
        raise SqlReadonlyConfigError("查询 SQL 不得包含 NUL 字符", path=path)
    text = sql.strip()
    state = "normal"
    cleaned: list[str] = []
    token: list[str] = []
    semicolons: list[int] = []
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        nxt = text[index + 1] if index + 1 < length else ""
        if state == "normal":
            if char == "-" and nxt == "-":
                state = "line_comment"
                cleaned.extend((" ", " "))
                index += 2
                continue
            if char == "/" and nxt == "*":
                state = "block_comment"
                cleaned.extend((" ", " "))
                index += 2
                continue
            if char == "'":
                state = "single_quote"
                cleaned.append(char)
                index += 1
                continue
            if char == '"':
                state = "double_quote"
                cleaned.append(char)
                index += 1
                continue
            if char == "`":
                state = "backtick"
                cleaned.append(char)
                index += 1
                continue
            if char == "[":
                state = "bracket"
                cleaned.append(char)
                index += 1
                continue
            if char == ";":
                semicolons.append(index)
                cleaned.append(" ")
                index += 1
                continue
            if char.isalpha() or char == "_":
                token.append(char)
                cleaned.append(char)
                index += 1
                while index < length and (text[index].isalnum() or text[index] == "_"):
                    token.append(text[index])
                    cleaned.append(text[index])
                    index += 1
                word = "".join(token).upper()
                token.clear()
                if word in _FORBIDDEN_SQL_KEYWORDS:
                    raise SqlReadonlyConfigError(f"查询 SQL 禁止使用写/管理关键字: {word}", path=path)
                continue
            cleaned.append(char)
            index += 1
            continue
        if state == "line_comment":
            if char in "\r\n":
                state = "normal"
                cleaned.append(char)
            else:
                cleaned.append(" ")
            index += 1
            continue
        if state == "block_comment":
            if char == "*" and nxt == "/":
                state = "normal"
                cleaned.extend((" ", " "))
                index += 2
            else:
                cleaned.append("\n" if char in "\r\n" else " ")
                index += 1
            continue
        quote_char = {
            "single_quote": "'",
            "double_quote": '"',
            "backtick": "`",
            "bracket": "]",
        }[state]
        cleaned.append(char)
        if state in ("single_quote", "double_quote") and char == quote_char and nxt == quote_char:
            cleaned.append(nxt)
            index += 2
            continue
        if char == quote_char:
            state = "normal"
        index += 1
    if state in ("single_quote", "double_quote", "backtick", "bracket", "block_comment"):
        raise SqlReadonlyConfigError("查询 SQL 引号或注释未闭合", path=path)
    if semicolons:
        # 允许末尾单个分号；其余分号构成多语句。
        last = semicolons[-1]
        if any(rest.strip() for rest in [text[last + 1 :]]) or len(semicolons) > 1:
            raise SqlReadonlyConfigError("查询 SQL 只允许单条语句，禁止多语句", path=path)
    statement = "".join(cleaned).strip()
    first_match = re.match(r"^([A-Za-z]+)", statement)
    if not first_match or first_match.group(1).upper() not in ("SELECT", "WITH"):
        raise SqlReadonlyConfigError("查询 SQL 只允许单条 SELECT 或只读 WITH 查询", path=path)
    # 保留原始文本用于执行（去掉末尾分号即可）；注释/字符串在 SQLite 解析时按真实语法处理。
    return text.rstrip().rstrip(";").strip()


def _validate_allowed_tables(raw: Any, *, path: str) -> dict[str, set[str]]:
    if not isinstance(raw, dict) or not raw:
        raise SqlReadonlyConfigError("allowedTables 必须为非空对象，显式限定可读表/列", path=path)
    allowed: dict[str, set[str]] = {}
    for table, columns in raw.items():
        table_name = _require_identifier(table, path=f"{path}.{table}")
        if not isinstance(columns, list) or not columns:
            raise SqlReadonlyConfigError(f"表 {table_name} 必须声明允许列", path=f"{path}.{table_name}")
        normalized: set[str] = set()
        for col in columns:
            if col == "*":
                normalized.add("*")
                continue
            normalized.add(_require_identifier(col, path=f"{path}.{table_name}.{col}"))
        allowed[table_name] = normalized
    return allowed


class SqlReadonlyConnectorPlugin:
    """基于 SQLite 只读 URI 的只读 SQL 连接器插件。"""

    connector_type = SQL_READONLY_CONNECTOR_TYPE
    capabilities = list(SQL_READONLY_CAPABILITIES)

    def __init__(
        self,
        database_path: str | Path,
        *,
        queries: dict[str, dict[str, Any]],
        allowed_tables: dict[str, list[str]] | None = None,
        allowedTables: dict[str, list[str]] | None = None,  # noqa: N803 - 兼容配置别名
        database_id: str | None = None,
        source_timezone: str = "Asia/Shanghai",
        max_rows: int = 500,
        page_size: int = 100,
        query_timeout_ms: int = 3000,
        allow_cte: bool = True,
        governance_marks: dict[str, Any] | None = None,
        mapping_version: str = "v1",
    ) -> None:
        self.database_path = Path(database_path).expanduser().resolve()
        if not self.database_path.exists() or not self.database_path.is_file():
            raise SqlReadonlyConfigError(f"源数据库不存在: {self.database_path}", path="$.databasePath")
        self.database_id = database_id or self.database_path.name
        self.uri = f"file:{quote(self.database_path.as_posix(), safe='/:')}?mode=ro"
        self.source_timezone = source_timezone
        self._timezone = _ZoneAdapter(source_timezone)
        if not isinstance(queries, dict) or not queries:
            raise SqlReadonlyConfigError("queries 必须为非空对象", path="$.queries")
        self._allowed_tables = _validate_allowed_tables(
            allowed_tables if allowed_tables is not None else allowedTables,
            path="$.allowedTables",
        )
        self.max_rows = self._positive_int(max_rows, path="$.maxRows")
        self.page_size = self._positive_int(page_size, path="$.pageSize")
        self.query_timeout_ms = self._positive_int(query_timeout_ms, path="$.queryTimeoutMs")
        if self.page_size > self.max_rows:
            raise SqlReadonlyConfigError("pageSize 不能大于 maxRows", path="$.pageSize")
        self.allow_cte = bool(allow_cte)
        self.governance_marks = dict(governance_marks or {})
        self.mapping_version = mapping_version
        self._queries: dict[str, _QuerySpec] = {}
        self._parse_queries(queries)
        self._validate_against_database()

    @staticmethod
    def _positive_int(value: Any, *, path: str) -> int:
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise SqlReadonlyConfigError(f"必须为正整数: {value!r}", path=path)
        return value

    # ------------------------------------------------------------------
    # 配置解析与加载期结构校验
    # ------------------------------------------------------------------
    def _parse_hooks(self, raw_hooks: Any, *, path: str, output_columns: set[str]) -> tuple[dict[str, Any], ...]:
        if raw_hooks is None:
            return ()
        if not isinstance(raw_hooks, list):
            raise SqlReadonlyConfigError("hooks 必须为数组", path=path)
        parsed: list[dict[str, Any]] = []
        for index, item in enumerate(raw_hooks):
            item_path = f"{path}[{index}]"
            if not isinstance(item, dict):
                raise SqlReadonlyConfigError("hook 必须为对象", path=item_path)
            hook = str(_cfg(item, "hook", "hook", "") or _cfg(item, "type", "type", "")).strip()
            if hook not in _ALLOWED_HOOKS:
                raise SqlReadonlyConfigError(f"不支持的规范化钩子: {hook!r}", path=item_path)
            column = _require_identifier(_cfg(item, "column", "column", None), path=f"{item_path}.column")
            if column not in output_columns:
                raise SqlReadonlyConfigError(f"钩子字段 {column!r} 未出现在查询输出列中", path=f"{item_path}.column")
            normalized: dict[str, Any] = {"hook": hook, "column": column}
            if hook == "localize_to_utc":
                zone_name = str(_cfg(item, "timezone", "timezone", self.source_timezone) or self.source_timezone)
                normalized["zone"] = _ZoneAdapter(zone_name)
                normalized["timezone"] = zone_name
                require_tz = bool(_cfg(item, "requireTz", "require_tz", False))
                normalized["requireTz"] = require_tz
                dst_policy = str(_cfg(item, "dstPolicy", "dst_policy", "reject") or "reject").lower()
                if dst_policy != "reject":
                    raise SqlReadonlyConfigError(
                        "dstPolicy 仅支持 reject：无法无歧义转换时不得默认选择偏移", path=f"{item_path}.dstPolicy"
                    )
                normalized["dstPolicy"] = dst_policy
            if hook == "parse_tolerance_text":
                raw_units = _cfg(item, "allowedUnits", "allowed_units", None)
                if raw_units is not None:
                    if not isinstance(raw_units, list) or not raw_units:
                        raise SqlReadonlyConfigError("allowedUnits 必须为非空字符串数组", path=f"{item_path}.allowedUnits")
                    normalized["allowedUnits"] = {str(unit).strip() for unit in raw_units}
            parsed.append(normalized)
        return tuple(parsed)

    def _parse_queries(self, queries: dict[str, dict[str, Any]]) -> None:
        for operation, raw_spec in queries.items():
            path = f"$.queries.{operation}"
            if not isinstance(raw_spec, dict):
                raise SqlReadonlyConfigError("查询配置必须为对象", path=path)
            sql = _scan_single_statement(_cfg(raw_spec, "sql", "sql", None), path=f"{path}.sql")
            if sql.lstrip().upper().startswith("WITH") and not self.allow_cte:
                raise SqlReadonlyConfigError("allowCte=false 时禁止 WITH 查询", path=f"{path}.sql")
            record_id_column = _require_identifier(
                _cfg(raw_spec, "recordIdColumn", "record_id_column", None), path=f"{path}.recordIdColumn"
            )
            source_table = _require_identifier(
                _cfg(raw_spec, "sourceTable", "source_table", None), path=f"{path}.sourceTable"
            )
            source_version_column_raw = _cfg(raw_spec, "sourceVersionColumn", "source_version_column", None)
            source_version_column = (
                _require_identifier(source_version_column_raw, path=f"{path}.sourceVersionColumn")
                if source_version_column_raw is not None
                else None
            )
            cursor_time_column_raw = _cfg(raw_spec, "cursorTimeColumn", "cursor_time_column", None)
            cursor_time_column = (
                _require_identifier(cursor_time_column_raw, path=f"{path}.cursorTimeColumn")
                if cursor_time_column_raw is not None
                else None
            )
            cursor_id_raw = _cfg(raw_spec, "cursorIdColumn", "cursor_id_column", record_id_column)
            cursor_id_column = _require_identifier(cursor_id_raw, path=f"{path}.cursorIdColumn")
            cursor_time_format = str(_cfg(raw_spec, "cursorTimeFormat", "cursor_time_format", "local") or "local").lower()
            if cursor_time_format not in ("local", "utc"):
                raise SqlReadonlyConfigError("cursorTimeFormat 只支持 local 或 utc", path=f"{path}.cursorTimeFormat")
            cursor_id_type = str(_cfg(raw_spec, "cursorIdType", "cursor_id_type", "text") or "text").lower()
            if cursor_id_type not in ("text", "integer"):
                raise SqlReadonlyConfigError("cursorIdType 只支持 text 或 integer", path=f"{path}.cursorIdType")
            incremental = bool(_cfg(raw_spec, "incremental", "incremental", cursor_time_column is not None))
            if incremental and cursor_time_column is None:
                raise SqlReadonlyConfigError("增量查询必须声明 cursorTimeColumn", path=f"{path}.cursorTimeColumn")
            shape = str(_cfg(raw_spec, "shape", "shape", "items") or "items").lower()
            if shape not in ("items", "item"):
                raise SqlReadonlyConfigError("shape 只支持 items 或 item", path=f"{path}.shape")
            raw_filters = _cfg(raw_spec, "filters", "filters", {}) or {}
            if not isinstance(raw_filters, dict):
                raise SqlReadonlyConfigError("filters 必须为对象", path=f"{path}.filters")
            filters = {
                str(payload_key): _require_identifier(column, path=f"{path}.filters.{payload_key}")
                for payload_key, column in raw_filters.items()
            }
            max_rows_raw = _cfg(raw_spec, "maxRows", "max_rows", self.max_rows)
            max_rows = self._positive_int(max_rows_raw, path=f"{path}.maxRows")
            page_size_raw = _cfg(raw_spec, "pageSize", "page_size", self.page_size)
            page_size = self._positive_int(page_size_raw, path=f"{path}.pageSize")
            if page_size > max_rows:
                raise SqlReadonlyConfigError("pageSize 不能大于 maxRows", path=f"{path}.pageSize")
            timeout_raw = _cfg(raw_spec, "timeoutMs", "timeout_ms", self.query_timeout_ms)
            timeout_ms = self._positive_int(timeout_raw, path=f"{path}.timeoutMs")
            raw_hooks = _cfg(raw_spec, "hooks", "hooks", None) or _cfg(raw_spec, "normalize", "normalize", [])
            # hooks 需要输出列清单，先临时解析查询输出列（在 _validate_against_database 中也会再验证）。
            temp_spec = _QuerySpec(
                operation=operation,
                sql=sql,
                record_id_column=record_id_column,
                source_table=source_table,
                source_version_column=source_version_column,
                cursor_time_column=cursor_time_column,
                cursor_id_column=cursor_id_column if incremental else None,
                cursor_time_format=cursor_time_format,
                cursor_id_type=cursor_id_type,
                incremental=incremental,
                shape=shape,
                filters=filters,
                hooks=(),
                max_rows=max_rows,
                page_size=page_size,
                timeout_ms=timeout_ms,
                source_db=self.database_id,
            )
            output_columns = self._probe_output_columns(temp_spec)
            hooks = self._parse_hooks(raw_hooks, path=f"{path}.hooks", output_columns=output_columns)
            self._queries[operation] = _QuerySpec(
                **{**temp_spec.__dict__, "hooks": hooks}
            )

    def _open_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.uri, uri=True, timeout=5.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only = ON")
        conn.execute("PRAGMA busy_timeout = 3000")
        conn.execute("PRAGMA trusted_schema = OFF")
        conn.set_authorizer(self._authorizer)
        return conn

    def _authorizer(self, action: int, arg1: Any, arg2: Any, dbname: Any, source: Any) -> int:
        if action == sqlite3.SQLITE_SELECT:
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_FUNCTION:
            function_name = str(arg2 or "").lower()
            return sqlite3.SQLITE_OK if (not function_name or function_name in _ALLOWED_SQL_FUNCTIONS) else sqlite3.SQLITE_DENY
        if action == sqlite3.SQLITE_RECURSIVE:
            return sqlite3.SQLITE_OK if self.allow_cte else sqlite3.SQLITE_DENY
        if action == sqlite3.SQLITE_READ:
            table = str(arg1 or "")
            column = str(arg2 or "")
            allowed_columns = self._allowed_tables.get(table)
            if allowed_columns is None:
                return sqlite3.SQLITE_DENY
            if "*" in allowed_columns or column == "" or column in allowed_columns:
                return sqlite3.SQLITE_OK
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_DENY

    def _probe_output_columns(self, spec: _QuerySpec) -> set[str]:
        try:
            conn = self._open_connection()
            try:
                cursor = conn.execute(f'SELECT * FROM ({spec.sql}) AS "_src" LIMIT 0')
                columns = {str(desc[0]) for desc in (cursor.description or [])}
            finally:
                conn.close()
        except sqlite3.Error as exc:
            raise SqlReadonlyConfigError(f"查询 SQL 配置校验失败: {exc}", path=f"$.queries.{spec.operation}.sql") from exc
        if not columns:
            raise SqlReadonlyConfigError("查询未产生可识别输出列", path=f"$.queries.{spec.operation}.sql")
        required = [spec.record_id_column]
        if spec.cursor_time_column:
            required.append(spec.cursor_time_column)
        if spec.cursor_id_column:
            required.append(spec.cursor_id_column)
        if spec.source_version_column:
            required.append(spec.source_version_column)
        missing = [col for col in required if col not in columns]
        if missing:
            raise SqlReadonlyConfigError(
                f"查询输出缺少声明列: {', '.join(missing)}", path=f"$.queries.{spec.operation}"
            )
        for column in spec.filters.values():
            if column not in columns:
                raise SqlReadonlyConfigError(
                    f"过滤字段 {column!r} 未出现在查询输出列中", path=f"$.queries.{spec.operation}.filters"
                )
        return columns

    def _validate_against_database(self) -> None:
        # 以 EXPLAIN 触发 SQLite 解析与 authorizer，拒绝未授权表/列、写/管理动作或不可识别语法。
        for spec in self._queries.values():
            try:
                conn = self._open_connection()
                try:
                    conn.execute(f'EXPLAIN SELECT * FROM ({spec.sql}) AS "_src" LIMIT 0').fetchall()
                finally:
                    conn.close()
            except sqlite3.Error as exc:
                raise SqlReadonlyConfigError(
                    f"查询 SQL 未通过只读白名单校验: {exc}", path=f"$.queries.{spec.operation}.sql"
                ) from exc

    # ------------------------------------------------------------------
    # 查询执行
    # ------------------------------------------------------------------
    def _spec(self, operation: str) -> _QuerySpec:
        normalized = str(operation or "").strip()
        if normalized in self._queries:
            return self._queries[normalized]
        lowered = normalized.lower()
        for name, spec in self._queries.items():
            if name.lower() == lowered:
                return spec
        raise IntegrationCallError(
            f"只读 SQL 连接器未配置操作: {operation}",
            code="E_NOT_IMPLEMENTED",
            category="NOT_IMPLEMENTED",
            retryable=False,
        )

    def _execute(
        self,
        conn: sqlite3.Connection,
        sql: str,
        params: list[Any],
        *,
        timeout_ms: int,
    ) -> list[sqlite3.Row]:
        deadline = time.monotonic() + timeout_ms / 1000.0
        expired = False

        def _progress() -> int:
            nonlocal expired
            if time.monotonic() >= deadline:
                expired = True
                return 1
            return 0

        conn.set_progress_handler(_progress, 200)
        try:
            return conn.execute(sql, params).fetchall()
        except sqlite3.Error as exc:
            message = str(exc)
            if expired or "interrupted" in message.lower():
                raise IntegrationCallError(
                    f"只读 SQL 查询超时（{timeout_ms}ms）",
                    code="E_TIMEOUT",
                    category="TIMEOUT",
                    retryable=True,
                    details={"operationTimeoutMs": timeout_ms},
                ) from exc
            if "not authorized" in message.lower():
                raise IntegrationCallError(
                    f"只读 SQL 查询被安全边界拒绝: {message}",
                    code="E_CONFIG_INVALID",
                    category="VALIDATION",
                    retryable=False,
                ) from exc
            raise IntegrationCallError(
                f"只读 SQL 查询执行失败: {message}",
                code="E_TRANSIENT",
                category="TRANSIENT_ERROR",
                retryable=True,
            ) from exc
        finally:
            conn.set_progress_handler(None, 0)

    def _apply_hook(self, value: Any, hook: dict[str, Any]) -> tuple[Any, dict[str, str] | None]:
        hook_name = hook["hook"]
        if hook_name == "trim":
            if value is None:
                return None, None
            if isinstance(value, str):
                return value.strip(), None
            return value, None
        if hook_name == "fullwidth_to_halfwidth":
            if value is None:
                return None, None
            if isinstance(value, str):
                return value.translate(_FULLWIDTH_TRANSLATION), None
            return value, None
        if hook_name == "localize_to_utc":
            return self._hook_localize_to_utc(value, hook)
        if hook_name == "parse_tolerance_text":
            return self._hook_parse_tolerance_text(value, hook)
        return value, {"code": "E_CONFIG_INVALID", "message": f"未支持的规范化钩子: {hook_name}"}

    def _hook_localize_to_utc(self, value: Any, hook: dict[str, Any]) -> tuple[Any, dict[str, str] | None]:
        if value is None or (isinstance(value, str) and not value.strip()):
            return value, {"code": "E_TIME_MISSING", "message": "时间字段为空"}
        if not isinstance(value, str):
            return value, {"code": "E_TIME_INVALID_FORMAT", "message": "时间字段不是字符串"}
        text = value.strip()
        if text.endswith(("Z", "z")):
            try:
                parsed = datetime.fromisoformat(text[:-1] + "+00:00")
            except ValueError:
                return value, {"code": "E_TIME_INVALID_FORMAT", "message": f"无法解析时间: {value!r}"}
            return parsed.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"), None
        try:
            parsed_naive = datetime.fromisoformat(text)
        except ValueError:
            return value, {"code": "E_TIME_INVALID_FORMAT", "message": f"无法解析时间: {value!r}"}
        if parsed_naive.tzinfo is not None:
            return parsed_naive.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"), None
        if hook.get("requireTz"):
            return value, {"code": "E_TIME_MISSING_TZ", "message": "时间缺少时区且配置要求强制带时区"}
        zone: _ZoneAdapter = hook["zone"]
        candidates = [
            utc_dt
            for utc_dt in zone.candidate_utcs(parsed_naive)
            if zone.wall_from_utc(utc_dt) == parsed_naive
        ]
        if len(candidates) != 1:
            # 夏令时回拨产生两个合法偏移（ambiguous）；前跳产生不存在时间（0 个候选）。
            message = (
                "源时区存在夏令时重复本地时间，无法无歧义转换"
                if len(candidates) > 1
                else "源时区不存在该本地时间（夏令时前跳），无法无歧义转换"
            )
            return value, {"code": "E_TIME_MISSING_TZ", "message": message}
        return candidates[0].isoformat().replace("+00:00", "Z"), None

    def _hook_parse_tolerance_text(self, value: Any, hook: dict[str, Any]) -> tuple[Any, dict[str, str] | None]:
        if value is None:
            # 数值列型公差行可能不提供文本公差，不应把“未提供”误判为解析失败。
            return None, None
        if not isinstance(value, str):
            return value, {"code": "E_MAPPING_VALIDATION", "message": "公差文本不是字符串"}
        match = _TOLERANCE_TEXT_RE.match(value)
        if not match:
            return value, {"code": "E_MAPPING_VALIDATION", "message": f"公差文本不符合 a±b unit 形式: {value!r}"}
        nominal = float(match.group(1))
        tolerance = float(match.group(2))
        unit = match.group(3)
        if tolerance < 0:
            return value, {"code": "E_MAPPING_VALIDATION", "message": f"公差值不得为负数: {value!r}"}
        allowed_units = hook.get("allowedUnits")
        if allowed_units is not None and unit not in allowed_units:
            return value, {"code": "E_MAPPING_VALIDATION", "message": f"未登记公差单位: {unit!r}"}
        return {
            "targetValue": nominal,
            "lowerLimit": nominal - tolerance,
            "upperLimit": nominal + tolerance,
            "engineeringUnit": unit,
        }, None

    def _normalize_row(self, raw_row: sqlite3.Row, spec: _QuerySpec) -> dict[str, Any]:
        row = {key: raw_row[key] for key in raw_row.keys()}
        errors: list[dict[str, str]] = []
        for hook in spec.hooks:
            column = hook["column"]
            transformed, error = self._apply_hook(row.get(column), hook)
            if error is None:
                row[column] = transformed
            else:
                # 保留原值，明确标记解析错误，交由下游映射/隔离区显式拦截。
                errors.append(
                    {
                        "field": column,
                        "hook": hook["hook"],
                        "code": error["code"],
                        "message": error["message"],
                    }
                )
        if errors:
            row["_normalizationErrors"] = errors
        for key, value in self.governance_marks.items():
            if key not in row:
                row[key] = value
        record_id = row.get(spec.record_id_column)
        record_id_text = "" if record_id is None else str(record_id)
        if spec.source_version_column:
            raw_version = row.get(spec.source_version_column)
            source_version = "" if raw_version is None else str(raw_version)
        else:
            # 无版本字段的源表使用内容指纹作为源版本，确保原地更新可被识别。
            fingerprint_payload = {k: v for k, v in row.items() if k != "sourceLocation"}
            digest = hashlib.sha256(
                json.dumps(fingerprint_payload, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
            ).hexdigest()
            source_version = f"content:{digest[:16]}"
        row["sourceLocation"] = {
            "sourceDb": spec.source_db,
            "sourceTable": spec.source_table,
            "sourceRecordId": record_id_text,
            "sourceVersion": source_version,
            "field": None,
        }
        # 同时给出顶层定位键，便于隔离区直接由 payload 提取。
        row.setdefault("sourceDb", spec.source_db)
        row.setdefault("sourceTable", spec.source_table)
        row.setdefault("sourceRecordId", record_id_text)
        row.setdefault("sourceVersion", source_version)
        return row

    def _item_from_row(self, row: dict[str, Any], spec: _QuerySpec) -> dict[str, Any]:
        location = row["sourceLocation"]
        return {
            "sourceRecordId": location["sourceRecordId"],
            "sourceVersion": location["sourceVersion"],
            "payload": row,
        }

    def _filter_clause(self, spec: _QuerySpec, payload: dict[str, Any] | None) -> tuple[str, list[Any]]:
        if not spec.filters or not isinstance(payload, dict):
            return "", []
        clauses: list[str] = []
        params: list[Any] = []
        for payload_key, column in spec.filters.items():
            if payload_key not in payload:
                continue
            value = payload.get(payload_key)
            if value is None:
                continue
            clauses.append(f'"_src"."{column}" = ?')
            params.append(value)
        if not clauses:
            return "", []
        return " WHERE " + " AND ".join(clauses), params

    def _validate_cursor_time(self, value: Any, spec: _QuerySpec) -> str:
        if value is None:
            raise IntegrationCallError(
                "增量查询游标时间列为空，无法保证稳定排序",
                code="E_VALIDATION",
                category="VALIDATION",
                retryable=False,
            )
        text = str(value)
        pattern = _LOCAL_CURSOR_RE if spec.cursor_time_format == "local" else _UTC_CURSOR_RE
        if not pattern.match(text):
            raise IntegrationCallError(
                f"游标时间格式不符合约定（{spec.cursor_time_format}）: {text!r}",
                code="E_TIME_INVALID_FORMAT",
                category="VALIDATION",
                retryable=False,
            )
        try:
            if spec.cursor_time_format == "local":
                datetime.strptime(text, "%Y-%m-%d %H:%M:%S")
            else:
                datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError as exc:
            raise IntegrationCallError(
                f"游标时间不是合法时间: {text!r}",
                code="E_TIME_INVALID_FORMAT",
                category="VALIDATION",
                retryable=False,
            ) from exc
        return text

    @staticmethod
    def _encode_cursor(cursor_time: str, record_id: str) -> str:
        # 约定：首个子串为不含 "|" 的规范时间；记录键可包含 "|"，解析时按首个 "|" 切分。
        return f"{cursor_time}|{record_id}"

    def _decode_cursor(self, cursor: Any, spec: _QuerySpec) -> tuple[str, Any] | None:
        if cursor is None or cursor == "":
            return None
        if not isinstance(cursor, str) or "|" not in cursor:
            raise IntegrationCallError(
                "复合游标格式非法，应为 cursor_time|record_id",
                code="E_VALIDATION",
                category="VALIDATION",
                retryable=False,
            )
        cursor_time, record_id = cursor.split("|", 1)
        cursor_time = self._validate_cursor_time(cursor_time, spec)
        if not record_id:
            raise IntegrationCallError(
                "复合游标缺少记录键",
                code="E_VALIDATION",
                category="VALIDATION",
                retryable=False,
            )
        if spec.cursor_id_type == "integer":
            if not re.match(r"^-?\d+$", record_id):
                raise IntegrationCallError(
                    "复合游标中的记录键不符合整型列约定",
                    code="E_VALIDATION",
                    category="VALIDATION",
                    retryable=False,
                )
            return cursor_time, int(record_id)
        return cursor_time, record_id

    # ------------------------------------------------------------------
    # 插件协议：read / incremental / health_check
    # ------------------------------------------------------------------
    def read(self, operation: str, payload: dict[str, Any] | None = None) -> Any:
        spec = self._spec(operation)
        payload = payload if isinstance(payload, dict) else {}
        where_sql, params = self._filter_clause(spec, payload)
        sql = (
            f'SELECT * FROM ({spec.sql}) AS "_src"{where_sql} '
            f'ORDER BY "_src"."{spec.record_id_column}" ASC LIMIT ?'
        )
        query_params = [*params, spec.max_rows + 1]
        conn = self._open_connection()
        try:
            rows = self._execute(conn, sql, query_params, timeout_ms=spec.timeout_ms)
        finally:
            conn.close()
        if len(rows) > spec.max_rows:
            raise IntegrationCallError(
                f"只读查询超过最大返回行数 {spec.max_rows}",
                code="E_RESULT_LIMIT_EXCEEDED",
                category="VALIDATION",
                retryable=False,
                details={"maxRows": spec.max_rows, "operation": operation},
            )
        items = [self._normalize_row(row, spec) for row in rows]
        if spec.shape == "item":
            if not items:
                raise IntegrationCallError(
                    f"只读查询未找到记录: {operation}",
                    code="E_NOT_FOUND",
                    category="BUSINESS_REJECTED",
                    retryable=False,
                )
            return items[0]
        return {"items": items, "nextCursor": None}

    def incremental(self, operation: str, cursor: str | None, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        spec = self._spec(operation)
        if not spec.incremental or not spec.cursor_time_column or not spec.cursor_id_column:
            raise IntegrationCallError(
                f"操作 {operation} 未配置为增量查询",
                code="E_CONFIG_INVALID",
                category="VALIDATION",
                retryable=False,
            )
        decoded = self._decode_cursor(cursor, spec)
        time_col = spec.cursor_time_column
        id_col = spec.cursor_id_column
        id_expr = f'CAST("_src"."{id_col}" AS INTEGER)' if spec.cursor_id_type == "integer" else f'"_src"."{id_col}"'
        time_expr = f'"_src"."{time_col}"'
        base = f'SELECT * FROM ({spec.sql}) AS "_src"'
        conn = self._open_connection()
        try:
            # 先固定本轮高水位（只读取该水位以内的数据），再按复合游标逐页读取。
            watermark_rows = self._execute(
                conn, f'SELECT MAX({time_expr}) AS "_watermark" FROM ({spec.sql}) AS "_src"', [], timeout_ms=spec.timeout_ms
            )
            raw_watermark = watermark_rows[0]["_watermark"] if watermark_rows else None
            if raw_watermark is None:
                return {
                    "items": [],
                    "nextCursor": cursor,
                    "hasMore": False,
                    "watermark": None,
                    "pages": 0,
                }
            watermark = self._validate_cursor_time(raw_watermark, spec)
            current = decoded
            collected: list[dict[str, Any]] = []
            pages = 0
            last_time: str | None = None
            last_id: Any = None
            has_more = False
            while len(collected) < spec.max_rows:
                remaining = spec.max_rows - len(collected)
                limit = min(spec.page_size, remaining)
                clauses = [f"{time_expr} <= ?"]
                params: list[Any] = [watermark]
                if current is not None:
                    cur_time, cur_id = current
                    clauses.append(f"({time_expr} > ? OR ({time_expr} = ? AND {id_expr} > ?))")
                    params.extend([cur_time, cur_time, cur_id])
                sql = (
                    f"{base} WHERE {' AND '.join(clauses)} "
                    f"ORDER BY {time_expr} ASC, {id_expr} ASC LIMIT ?"
                )
                params.append(limit)
                rows = self._execute(conn, sql, params, timeout_ms=spec.timeout_ms)
                pages += 1
                if not rows:
                    has_more = False
                    break
                for row in rows:
                    raw_time = self._validate_cursor_time(row[time_col], spec)
                    raw_id = row[id_col]
                    if raw_id is None or (isinstance(raw_id, str) and raw_id == ""):
                        raise IntegrationCallError(
                            "增量查询游标记录键为空，无法保证稳定排序",
                            code="E_VALIDATION",
                            category="VALIDATION",
                            retryable=False,
                        )
                    id_value: Any = int(raw_id) if spec.cursor_id_type == "integer" else str(raw_id)
                    if current is not None and (raw_time, id_value) <= current:
                        # 防御性检查：游标必须严格前进，避免源表异常导致重复/死循环。
                        raise IntegrationCallError(
                            "增量查询游标未前进，源数据排序或时间列不符合契约",
                            code="E_VALIDATION",
                            category="VALIDATION",
                            retryable=False,
                        )
                    normalized = self._normalize_row(row, spec)
                    collected.append(self._item_from_row(normalized, spec))
                    current = (raw_time, id_value)
                    last_time, last_id = raw_time, id_value
                if len(rows) < limit:
                    has_more = False
                    break
                has_more = len(collected) >= spec.max_rows or len(collected) >= spec.page_size
                if len(collected) >= spec.max_rows:
                    break
            next_cursor = self._encode_cursor(last_time, str(last_id)) if last_time is not None else cursor
            if last_time is None:
                next_cursor = cursor
            return {
                "items": collected,
                "nextCursor": next_cursor,
                "hasMore": bool(has_more and len(collected) >= spec.page_size),
                "watermark": watermark,
                "pages": pages,
            }
        finally:
            conn.close()

    def health_check(self) -> dict[str, Any]:
        try:
            conn = self._open_connection()
            try:
                conn.execute("SELECT 1").fetchone()
            finally:
                conn.close()
            return {
                "status": "HEALTHY",
                "connectorType": SQL_READONLY_CONNECTOR_TYPE,
                "databaseId": self.database_id,
                "databasePath": str(self.database_path),
                "readOnly": True,
                "queryCount": len(self._queries),
                "capabilities": list(SQL_READONLY_CAPABILITIES),
            }
        except Exception as exc:  # noqa: BLE001 - 健康检查显式返回异常
            return {
                "status": "UNHEALTHY",
                "connectorType": SQL_READONLY_CONNECTOR_TYPE,
                "databaseId": self.database_id,
                "error": str(exc),
            }


# 兼容可能使用的简写导入名。
SqlReadonlyConnector = SqlReadonlyConnectorPlugin
__all__ = [
    "SQL_READONLY_CAPABILITIES",
    "SQL_READONLY_CONNECTOR_TYPE",
    "SqlReadonlyConfigError",
    "SqlReadonlyConnector",
    "SqlReadonlyConnectorPlugin",
]