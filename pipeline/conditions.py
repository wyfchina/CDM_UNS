"""受控边缘预处理引擎（EdgeConditionEngine）。

在保留确定性 4 段管道与核心门禁（profiles/tolerance.py）职责边界的前提下，
提供可验证、可清零、可测试读取（Test Read）的三类受控边缘预处理能力：
1. condition.deadband   — 标量数值死区过滤（仅抑制微小抖动，不改写合格判定）
2. condition.aggregate  — 滑动时间窗标量聚合（RAW / MIN / MAX / AVG / DELTA / COUNT + latestTimestamp）
3. condition.alarm      — 仅支持 Time 类型的信号断流/超时看门狗（不含数值上下限越限告警，无 Index Cache）

明确禁用 condition.custom（自由 JS 脚本），任何自由脚本配置均以 E_COND_CUSTOM_SCRIPT_FORBIDDEN 阻断。
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
import time
from typing import Any

from core.errors import (
    E_COND_CUSTOM_SCRIPT_FORBIDDEN,
    E_COND_INVALID_CONFIG,
    E_COND_TYPE_NOT_SUPPORTED,
    E_COND_UNSUPPORTED_TYPE,
    E_NOT_FOUND,
)
from core.governance import validate_rfc3339

ALLOWED_CONDITION_TYPES = frozenset(
    {
        "condition.deadband",
        "condition.aggregate",
        "condition.alarm",
    }
)
FORBIDDEN_CONDITION_TYPES = frozenset({"condition.custom"})
AGGREGATE_METRICS = ("RAW", "MIN", "MAX", "AVG", "DELTA", "COUNT")


class ConditionEngineError(ValueError):
    """边缘预处理引擎受控业务异常。"""

    def __init__(self, code: str, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def utc_now_iso() -> str:
    """返回标准 UTC RFC 3339 时间戳。"""
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _parse_ts(ts_value: str | None) -> tuple[datetime, str]:
    """解析 RFC 3339 时间戳，缺失时使用当前 UTC 时间。"""
    if not ts_value:
        now = datetime.now(timezone.utc)
        return now, now.isoformat().replace("+00:00", "Z")
    parsed, report = validate_rfc3339(ts_value, "timestamp", required=True)
    if not report.passed or parsed is None:
        now = datetime.now(timezone.utc)
        return now, now.isoformat().replace("+00:00", "Z")
    return parsed, ts_value


def _is_scalar_number(value: Any) -> bool:
    """仅接受标量数值（排除 bool / dict / list / str / None）。"""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def default_demo_edge_conditions() -> list[dict[str, Any]]:
    """返回面向试点工位的 3 条默认受控边缘预处理规则。"""
    return [
        {
            "conditionId": "cond-torque-window",
            "name": "扭矩 30s 标量滑窗聚合",
            "conditionType": "condition.aggregate",
            "pointId": "pt-torque-nm",
            "enabled": True,
            "windowIntervalMs": 30000,
            "maxSamples": 128,
            "scalarOnly": True,
            "description": "在 30 秒滑动窗内计算 RAW/MIN/MAX/AVG/DELTA/COUNT（仅限标量数值）。",
        },
        {
            "conditionId": "cond-torque-deadband",
            "name": "扭矩 ±0.2 N·m 死区滤波",
            "conditionType": "condition.deadband",
            "pointId": "pt-torque-nm",
            "enabled": True,
            "deadbandMode": "absolute",
            "deadbandValue": 0.2,
            "description": "相邻变化小于 0.2 N·m 时抑制冗余转发，不替代 PASS/FAIL 质量判定。",
        },
        {
            "conditionId": "cond-station-stale-alarm",
            "name": "气密检漏信号断流看门狗",
            "conditionType": "condition.alarm",
            "pointId": "pt-helium-leak-rate",
            "enabled": True,
            "alarmType": "Time",
            "intervalBeforeAlarmMs": 15000,
            "description": "超过 15 秒未收到采样时触发超时告警；仅监测通信断流，不判定泄漏合格与否。",
        },
    ]


@dataclass
class _ConditionRuntimeState:
    """单条规则的运行时状态与统计。"""

    spec: dict[str, Any]
    total_runs: int = 0
    failed_runs: int = 0
    last_status: str = "IDLE"
    last_execution_time_ms: float = 0.0
    last_run_at: str | None = None
    last_message: str = "尚未执行采样或测试读取。"
    # condition.aggregate 窗缓存
    window_samples: deque[dict[str, Any]] = field(default_factory=deque)
    # condition.deadband 状态
    last_reported_value: float | None = None
    last_reported_at: str | None = None
    deadband_history: deque[dict[str, Any]] = field(default_factory=lambda: deque(maxlen=64))
    # condition.alarm 状态
    last_seen_dt: datetime | None = None
    last_seen_iso: str | None = None
    last_seen_meta: dict[str, Any] = field(default_factory=dict)


class EdgeConditionEngine:
    """受控边缘预处理引擎：管理规则校验、采样摄入、Test Read 与 Index Cache。"""

    def __init__(
        self,
        site_config: dict[str, Any],
        *,
        conditions: list[dict[str, Any]] | None = None,
    ) -> None:
        self.site_config = site_config
        self._points_by_id: dict[str, dict[str, Any]] = {}
        for p in site_config.get("dataPoints", []):
            pid = str(p.get("id") or p.get("pointId") or "")
            if pid:
                entry = dict(p)
                roles = entry.get("allowedRoles") or []
                if "roleId" not in entry and roles:
                    entry["roleId"] = roles[0]
                self._points_by_id[pid] = entry
        for b in site_config.get("pointBindings", []):
            pid = str(b.get("pointId") or "")
            if pid in self._points_by_id and not self._points_by_id[pid].get("roleId"):
                self._points_by_id[pid]["roleId"] = b.get("roleId")
        raw_conditions = conditions
        if raw_conditions is None:
            raw_conditions = site_config.get("edgeConditions")
        if raw_conditions is None:
            raw_conditions = default_demo_edge_conditions()

        self._states: dict[str, _ConditionRuntimeState] = {}
        self._by_point: dict[str, list[str]] = {}
        for raw in raw_conditions:
            normalized = self.validate_condition_spec(raw, self._points_by_id)
            cid = str(normalized["conditionId"])
            if cid in self._states:
                raise ConditionEngineError(
                    E_COND_INVALID_CONFIG,
                    f"重复的边缘规则 ID：{cid}",
                    status_code=400,
                )
            self._states[cid] = _ConditionRuntimeState(spec=normalized)
            pid = str(normalized["pointId"])
            self._by_point.setdefault(pid, []).append(cid)

    @staticmethod
    def validate_condition_spec(
        spec: dict[str, Any],
        points_by_id: dict[str, dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """校验并规范化单条受控边缘规则配置。"""
        if not isinstance(spec, dict):
            raise ConditionEngineError(
                E_COND_INVALID_CONFIG,
                "边缘预处理规则必须为 JSON 对象。",
                status_code=400,
            )

        ctype = str(spec.get("conditionType") or "").strip()
        if ctype in FORBIDDEN_CONDITION_TYPES:
            raise ConditionEngineError(
                E_COND_CUSTOM_SCRIPT_FORBIDDEN,
                "已禁用 condition.custom 自由脚本规则，禁止在运行时执行任意脚本；请使用受控规则（deadband / aggregate / alarm）。",
                status_code=400,
            )
        if ctype not in ALLOWED_CONDITION_TYPES:
            raise ConditionEngineError(
                E_COND_UNSUPPORTED_TYPE,
                f"不支持的边缘规则类型 {ctype!r}；仅允许 {sorted(ALLOWED_CONDITION_TYPES)}。",
                status_code=400,
            )

        cid = str(spec.get("conditionId") or "").strip()
        point_id = str(spec.get("pointId") or spec.get("sourcePointId") or "").strip()
        if not cid:
            raise ConditionEngineError(E_COND_INVALID_CONFIG, "缺少必填字段 conditionId。", status_code=400)
        if not point_id:
            raise ConditionEngineError(E_COND_INVALID_CONFIG, f"规则 {cid} 缺少必填字段 pointId。", status_code=400)
        if points_by_id is not None and point_id not in points_by_id:
            raise ConditionEngineError(
                E_COND_INVALID_CONFIG,
                f"规则 {cid} 引用了未注册点位 {point_id}。",
                status_code=400,
            )

        normalized: dict[str, Any] = {
            "conditionId": cid,
            "name": str(spec.get("name") or cid).strip(),
            "conditionType": ctype,
            "pointId": point_id,
            "enabled": bool(spec.get("enabled", True)),
            "description": str(spec.get("description") or "").strip(),
        }

        if ctype == "condition.deadband":
            mode = str(spec.get("deadbandMode") or "absolute").strip().lower()
            if mode not in {"absolute", "percent"}:
                raise ConditionEngineError(
                    E_COND_INVALID_CONFIG,
                    f"deadbandMode 仅支持 absolute 或 percent，当前为 {mode!r}。",
                    status_code=400,
                )
            try:
                val = float(spec.get("deadbandValue", 0.0))
            except (TypeError, ValueError) as exc:
                raise ConditionEngineError(
                    E_COND_INVALID_CONFIG,
                    f"deadbandValue 必须为非负数值：{exc}",
                    status_code=400,
                ) from exc
            if val < 0:
                raise ConditionEngineError(E_COND_INVALID_CONFIG, "deadbandValue 不能小于 0。", status_code=400)
            normalized["deadbandMode"] = mode
            normalized["deadbandValue"] = val

        elif ctype == "condition.aggregate":
            try:
                window_ms = int(spec.get("windowIntervalMs", 30000))
                max_samples = int(spec.get("maxSamples", 128))
            except (TypeError, ValueError) as exc:
                raise ConditionEngineError(
                    E_COND_INVALID_CONFIG,
                    f"windowIntervalMs / maxSamples 必须为正整数：{exc}",
                    status_code=400,
                ) from exc
            if window_ms <= 0 or max_samples <= 0:
                raise ConditionEngineError(
                    E_COND_INVALID_CONFIG,
                    "windowIntervalMs 与 maxSamples 必须大于 0。",
                    status_code=400,
                )
            normalized["windowIntervalMs"] = window_ms
            normalized["maxSamples"] = max_samples
            normalized["scalarOnly"] = True

        elif ctype == "condition.alarm":
            alarm_type = str(spec.get("alarmType") or "Time").strip()
            if alarm_type != "Time":
                raise ConditionEngineError(
                    E_COND_TYPE_NOT_SUPPORTED,
                    f"condition.alarm 仅支持 alarmType='Time' 断流看门狗，不允许 {alarm_type!r}（数值越限判定由质量门容差引擎承担）。",
                    status_code=400,
                )
            try:
                interval_ms = int(spec.get("intervalBeforeAlarmMs", 15000))
            except (TypeError, ValueError) as exc:
                raise ConditionEngineError(
                    E_COND_INVALID_CONFIG,
                    f"intervalBeforeAlarmMs 必须为正整数：{exc}",
                    status_code=400,
                ) from exc
            if interval_ms <= 0:
                raise ConditionEngineError(
                    E_COND_INVALID_CONFIG,
                    "intervalBeforeAlarmMs 必须大于 0。",
                    status_code=400,
                )
            normalized["alarmType"] = "Time"
            normalized["intervalBeforeAlarmMs"] = interval_ms

        return normalized

    def list_conditions(self) -> list[dict[str, Any]]:
        """返回全部受控边缘规则及其状态概览。"""
        items: list[dict[str, Any]] = []
        for cid, state in self._states.items():
            point = self._points_by_id.get(state.spec["pointId"], {})
            items.append(
                {
                    **state.spec,
                    "roleId": point.get("roleId"),
                    "indexSupported": state.spec["conditionType"] != "condition.alarm",
                    "stats": self._serialize_stats(state),
                    "cacheSize": self._cache_size(state),
                }
            )
        return items

    def ingest_point_value(
        self,
        point_id: str,
        value: Any,
        *,
        occurred_at: str | None = None,
        received_at: str | None = None,
        source_meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """向绑定到指定点位的所有受控规则摄入一次采样值。"""
        cids = self._by_point.get(point_id, [])
        ts_dt, ts_iso = _parse_ts(occurred_at or received_at)
        meta = dict(source_meta or {})
        meta.setdefault("pointId", point_id)
        meta.setdefault("occurredAt", occurred_at or ts_iso)
        meta.setdefault("receivedAt", received_at or utc_now_iso())

        outcomes: list[dict[str, Any]] = []
        for cid in cids:
            state = self._states[cid]
            spec = state.spec
            ctype = spec["conditionType"]
            t0 = time.perf_counter()
            if not spec.get("enabled", True):
                state.total_runs += 1
                state.failed_runs += 1
                state.last_status = "FAILED"
                state.last_run_at = utc_now_iso()
                state.last_execution_time_ms = round((time.perf_counter() - t0) * 1000.0, 3)
                state.last_message = f"规则 {cid} 已禁用，跳过采样摄入。"
                outcomes.append({"conditionId": cid, "status": "FAILED", "message": state.last_message})
                continue

            if ctype == "condition.alarm":
                state.total_runs += 1
                state.last_seen_dt = ts_dt
                state.last_seen_iso = ts_iso
                state.last_seen_meta = meta
                state.last_status = "SUCCESS"
                state.last_run_at = utc_now_iso()
                state.last_execution_time_ms = round((time.perf_counter() - t0) * 1000.0, 3)
                state.last_message = f"已刷新心跳时间 {ts_iso}。"
                outcomes.append({"conditionId": cid, "status": "SUCCESS", "lastSeenAt": ts_iso})
                continue

            if not _is_scalar_number(value):
                state.total_runs += 1
                state.failed_runs += 1
                state.last_status = "FAILED"
                state.last_run_at = utc_now_iso()
                state.last_execution_time_ms = round((time.perf_counter() - t0) * 1000.0, 3)
                state.last_message = (
                    f"{E_COND_TYPE_NOT_SUPPORTED}: {ctype} 仅支持标量数值输入，收到 {type(value).__name__}。"
                )
                outcomes.append(
                    {
                        "conditionId": cid,
                        "status": "FAILED",
                        "errorCode": E_COND_TYPE_NOT_SUPPORTED,
                        "message": state.last_message,
                    }
                )
                continue

            num = float(value)
            if ctype == "condition.deadband":
                state.total_runs += 1
                accepted = False
                delta = None
                if state.last_reported_value is None:
                    accepted = True
                else:
                    delta = abs(num - state.last_reported_value)
                    if spec["deadbandMode"] == "percent":
                        denom = abs(state.last_reported_value) if state.last_reported_value != 0 else 1.0
                        accepted = (delta / denom) * 100.0 >= float(spec["deadbandValue"])
                    else:
                        accepted = delta >= float(spec["deadbandValue"])

                if accepted:
                    state.last_reported_value = num
                    state.last_reported_at = ts_iso
                    entry = {
                        "timestamp": ts_iso,
                        "value": num,
                        "delta": None if delta is None else round(delta, 4),
                        "action": "FORWARDED",
                        "pointId": point_id,
                        "dataOrigin": meta.get("dataOrigin"),
                        "authorityStatus": meta.get("authorityStatus"),
                    }
                    state.deadband_history.append(entry)
                    state.last_message = f"变化满足死区阈值，已放行值 {num}。"
                else:
                    entry = {
                        "timestamp": ts_iso,
                        "value": num,
                        "delta": None if delta is None else round(delta, 4),
                        "action": "SUPPRESSED",
                        "pointId": point_id,
                        "dataOrigin": meta.get("dataOrigin"),
                        "authorityStatus": meta.get("authorityStatus"),
                    }
                    state.deadband_history.append(entry)
                    state.last_message = f"变化量 {round(delta or 0.0, 4)} 小于死区阈值，已抑制。"

                state.last_status = "SUCCESS"
                state.last_run_at = utc_now_iso()
                state.last_execution_time_ms = round((time.perf_counter() - t0) * 1000.0, 3)
                outcomes.append(
                    {
                        "conditionId": cid,
                        "status": "SUCCESS",
                        "forwarded": accepted,
                        "value": num,
                    }
                )

            elif ctype == "condition.aggregate":
                state.total_runs += 1
                sample = {
                    "dt": ts_dt,
                    "timestamp": ts_iso,
                    "value": num,
                    "pointId": point_id,
                    "dataOrigin": meta.get("dataOrigin"),
                    "authorityStatus": meta.get("authorityStatus"),
                    "occurredAt": meta.get("occurredAt"),
                    "receivedAt": meta.get("receivedAt"),
                }
                state.window_samples.append(sample)
                self._prune_aggregate_window(state, ref_dt=ts_dt)
                state.last_status = "SUCCESS"
                state.last_run_at = utc_now_iso()
                state.last_execution_time_ms = round((time.perf_counter() - t0) * 1000.0, 3)
                state.last_message = f"已写入时间窗采样（当前窗内样本数：{len(state.window_samples)}）。"
                outcomes.append(
                    {
                        "conditionId": cid,
                        "status": "SUCCESS",
                        "windowCount": len(state.window_samples),
                    }
                )

        return {"pointId": point_id, "timestamp": ts_iso, "outcomes": outcomes}

    def test_read(
        self,
        condition_id: str,
        *,
        metric: str = "RAW",
        now_iso: str | None = None,
        synthetic_input: Any = None,
    ) -> dict[str, Any]:
        """执行可验证测试读取（Test Read），返回状态、耗时、结果值与规范元数据。"""
        state = self._states.get(condition_id)
        if state is None:
            raise ConditionEngineError(E_NOT_FOUND, f"未找到边缘规则 {condition_id}。", status_code=404)

        spec = state.spec
        ctype = spec["conditionType"]
        point_id = spec["pointId"]
        point = self._points_by_id.get(point_id, {})
        metric_upper = str(metric or "RAW").strip().upper()
        t0 = time.perf_counter()

        # 若测试读取时直接传入临时非标量输入，显式阻断测试验证
        if synthetic_input is not None and ctype in {"condition.aggregate", "condition.deadband"}:
            if not _is_scalar_number(synthetic_input):
                state.total_runs += 1
                state.failed_runs += 1
                elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
                state.last_status = "FAILED"
                state.last_execution_time_ms = elapsed_ms
                state.last_run_at = utc_now_iso()
                state.last_message = (
                    f"{E_COND_TYPE_NOT_SUPPORTED}: {ctype} 仅支持标量数值输入，拒绝非标量输入 {type(synthetic_input).__name__}。"
                )
                return self._build_test_read_payload(
                    state,
                    point=point,
                    status="FAILED",
                    execution_time_ms=elapsed_ms,
                    metric=metric_upper,
                    value=None,
                    error_code=E_COND_TYPE_NOT_SUPPORTED,
                    message=state.last_message,
                )

        if not spec.get("enabled", True):
            state.total_runs += 1
            state.failed_runs += 1
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
            state.last_status = "FAILED"
            state.last_execution_time_ms = elapsed_ms
            state.last_run_at = utc_now_iso()
            state.last_message = f"规则 {condition_id} 当前处于禁用状态（Disabled），Test Read 返回 Failed。"
            return self._build_test_read_payload(
                state,
                point=point,
                status="FAILED",
                execution_time_ms=elapsed_ms,
                metric=metric_upper,
                value=None,
                error_code="E_COND_DISABLED",
                message=state.last_message,
            )

        if ctype == "condition.aggregate":
            if metric_upper not in AGGREGATE_METRICS:
                raise ConditionEngineError(
                    E_COND_INVALID_CONFIG,
                    f"聚合输出仅支持 {AGGREGATE_METRICS}，不支持 {metric_upper!r}。",
                    status_code=400,
                )
            ref_dt, _ = _parse_ts(now_iso) if now_iso else (None, "")
            if ref_dt is not None:
                self._prune_aggregate_window(state, ref_dt=ref_dt)
            samples = list(state.window_samples)
            if not samples:
                state.total_runs += 1
                state.failed_runs += 1
                elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
                state.last_status = "FAILED"
                state.last_execution_time_ms = elapsed_ms
                state.last_run_at = utc_now_iso()
                state.last_message = "时间窗内暂无有效标量采样（请先在工位执行采样或模拟运行）。"
                return self._build_test_read_payload(
                    state,
                    point=point,
                    status="FAILED",
                    execution_time_ms=elapsed_ms,
                    metric=metric_upper,
                    value=None,
                    error_code="E_COND_EMPTY_WINDOW",
                    message=state.last_message,
                )

            vals = [float(s["value"]) for s in samples]
            latest = samples[-1]
            sub_values = {
                "RAW": round(vals[-1], 4),
                "MIN": round(min(vals), 4),
                "MAX": round(max(vals), 4),
                "AVG": round(sum(vals) / len(vals), 4),
                "DELTA": round(vals[-1] - vals[0], 4),
                "COUNT": len(vals),
            }
            state.total_runs += 1
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
            state.last_status = "SUCCESS"
            state.last_execution_time_ms = elapsed_ms
            state.last_run_at = utc_now_iso()
            state.last_message = f"成功聚合 {len(vals)} 条标量采样。"
            return self._build_test_read_payload(
                state,
                point=point,
                status="SUCCESS",
                execution_time_ms=elapsed_ms,
                metric=metric_upper,
                value=sub_values[metric_upper],
                values=sub_values,
                latest_timestamp=latest["timestamp"],
                latest_meta=latest,
                message=state.last_message,
            )

        if ctype == "condition.deadband":
            if state.last_reported_value is None:
                state.total_runs += 1
                state.failed_runs += 1
                elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
                state.last_status = "FAILED"
                state.last_execution_time_ms = elapsed_ms
                state.last_run_at = utc_now_iso()
                state.last_message = "死区缓存尚无已放行基准值，请先摄入一次采样。"
                return self._build_test_read_payload(
                    state,
                    point=point,
                    status="FAILED",
                    execution_time_ms=elapsed_ms,
                    metric="DEADBAND",
                    value=None,
                    error_code="E_COND_EMPTY_WINDOW",
                    message=state.last_message,
                )
            latest_entry = state.deadband_history[-1] if state.deadband_history else {}
            state.total_runs += 1
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
            state.last_status = "SUCCESS"
            state.last_execution_time_ms = elapsed_ms
            state.last_run_at = utc_now_iso()
            state.last_message = f"当前死区放行值为 {state.last_reported_value}。"
            return self._build_test_read_payload(
                state,
                point=point,
                status="SUCCESS",
                execution_time_ms=elapsed_ms,
                metric="DEADBAND",
                value=state.last_reported_value,
                latest_timestamp=state.last_reported_at,
                latest_meta=latest_entry,
                message=state.last_message,
            )

        # condition.alarm (alarmType == "Time")
        now_dt, check_iso = _parse_ts(now_iso)
        interval_ms = int(spec["intervalBeforeAlarmMs"])
        if state.last_seen_dt is None:
            state.total_runs += 1
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
            state.last_status = "SUCCESS"
            state.last_execution_time_ms = elapsed_ms
            state.last_run_at = utc_now_iso()
            state.last_message = "尚无心跳记录，Time 告警处于待监测（stale=True）。"
            return self._build_test_read_payload(
                state,
                point=point,
                status="SUCCESS",
                execution_time_ms=elapsed_ms,
                metric="TIME_WATCHDOG",
                value={"alarmActive": True, "reason": "NO_SAMPLE_YET", "intervalBeforeAlarmMs": interval_ms},
                latest_timestamp=None,
                message=state.last_message,
            )

        elapsed_since_ms = max(0, int(round((now_dt - state.last_seen_dt).total_seconds() * 1000.0)))
        alarm_active = elapsed_since_ms > interval_ms
        state.total_runs += 1
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        state.last_status = "SUCCESS"
        state.last_execution_time_ms = elapsed_ms
        state.last_run_at = utc_now_iso()
        state.last_message = (
            f"已超时 {elapsed_since_ms} ms（阈值 {interval_ms} ms），触发断流告警。"
            if alarm_active
            else f"信号正常，距上次采样 {elapsed_since_ms} ms（阈值 {interval_ms} ms）。"
        )
        return self._build_test_read_payload(
            state,
            point=point,
            status="SUCCESS",
            execution_time_ms=elapsed_ms,
            metric="TIME_WATCHDOG",
            value={
                "alarmActive": alarm_active,
                "elapsedSinceLastMs": elapsed_since_ms,
                "intervalBeforeAlarmMs": interval_ms,
                "lastSeenAt": state.last_seen_iso,
            },
            latest_timestamp=state.last_seen_iso,
            latest_meta=state.last_seen_meta,
            message=state.last_message,
        )

    def get_index_cache(self, condition_id: str) -> dict[str, Any]:
        """读取规则内部滑动缓存；condition.alarm 显式无 Index Cache。"""
        state = self._states.get(condition_id)
        if state is None:
            raise ConditionEngineError(E_NOT_FOUND, f"未找到边缘规则 {condition_id}。", status_code=404)

        ctype = state.spec["conditionType"]
        if ctype == "condition.alarm":
            raise ConditionEngineError(
                E_COND_TYPE_NOT_SUPPORTED,
                "condition.alarm（Time 断流看门狗）不维护 Index Cache 窗缓存，仅支持时间状态检测。",
                status_code=400,
            )

        if ctype == "condition.aggregate":
            entries = [
                {
                    "timestamp": s["timestamp"],
                    "value": s["value"],
                    "pointId": s["pointId"],
                    "dataOrigin": s.get("dataOrigin"),
                    "authorityStatus": s.get("authorityStatus"),
                }
                for s in state.window_samples
            ]
        else:
            entries = list(state.deadband_history)

        return {
            "conditionId": condition_id,
            "conditionType": ctype,
            "indexSupported": True,
            "size": len(entries),
            "windowIntervalMs": state.spec.get("windowIntervalMs"),
            "entries": entries,
        }

    def reset_index_cache(self, condition_id: str) -> dict[str, Any]:
        """清空规则内部缓存，供调试与可重复验证。"""
        state = self._states.get(condition_id)
        if state is None:
            raise ConditionEngineError(E_NOT_FOUND, f"未找到边缘规则 {condition_id}。", status_code=404)

        ctype = state.spec["conditionType"]
        if ctype == "condition.alarm":
            raise ConditionEngineError(
                E_COND_TYPE_NOT_SUPPORTED,
                "condition.alarm（Time 断流看门狗）无 Index Cache，不支持 Reset Index。",
                status_code=400,
            )

        cleared = self._cache_size(state)
        state.window_samples.clear()
        state.deadband_history.clear()
        state.last_reported_value = None
        state.last_reported_at = None
        state.last_message = f"已清空 {cleared} 条窗缓存记录。"
        return {
            "conditionId": condition_id,
            "conditionType": ctype,
            "clearedEntries": cleared,
            "size": 0,
            "message": state.last_message,
        }

    @staticmethod
    def _prune_aggregate_window(state: _ConditionRuntimeState, *, ref_dt: datetime) -> None:
        window_ms = int(state.spec["windowIntervalMs"])
        max_samples = int(state.spec.get("maxSamples", 128))
        while state.window_samples:
            head_dt = state.window_samples[0]["dt"]
            age_ms = (ref_dt - head_dt).total_seconds() * 1000.0
            if age_ms > window_ms or len(state.window_samples) > max_samples:
                state.window_samples.popleft()
            else:
                break

    @staticmethod
    def _cache_size(state: _ConditionRuntimeState) -> int:
        ctype = state.spec["conditionType"]
        if ctype == "condition.aggregate":
            return len(state.window_samples)
        if ctype == "condition.deadband":
            return len(state.deadband_history)
        return 0

    @staticmethod
    def _serialize_stats(state: _ConditionRuntimeState) -> dict[str, Any]:
        return {
            "totalRuns": state.total_runs,
            "failedRuns": state.failed_runs,
            "lastStatus": state.last_status,
            "lastExecutionTimeMs": state.last_execution_time_ms,
            "lastRunAt": state.last_run_at,
            "lastMessage": state.last_message,
        }

    def _build_test_read_payload(
        self,
        state: _ConditionRuntimeState,
        *,
        point: dict[str, Any],
        status: str,
        execution_time_ms: float,
        metric: str,
        value: Any,
        values: dict[str, Any] | None = None,
        latest_timestamp: str | None = None,
        latest_meta: dict[str, Any] | None = None,
        error_code: str | None = None,
        message: str = "",
    ) -> dict[str, Any]:
        meta = dict(latest_meta or {})
        now_iso = utc_now_iso()
        return {
            "conditionId": state.spec["conditionId"],
            "name": state.spec["name"],
            "conditionType": state.spec["conditionType"],
            "pointId": state.spec["pointId"],
            "roleId": point.get("roleId"),
            "status": status,
            "executionTimeMs": execution_time_ms,
            "truncated": False,
            "metric": metric,
            "value": value,
            "values": values,
            "errorCode": error_code,
            "message": message,
            "metadata": {
                "pointId": state.spec["pointId"],
                "roleId": point.get("roleId"),
                "dataOrigin": meta.get("dataOrigin") or self.site_config.get("defaultDataOrigin"),
                "authorityStatus": meta.get("authorityStatus") or self.site_config.get("defaultAuthorityStatus"),
                "occurredAt": meta.get("occurredAt") or latest_timestamp,
                "receivedAt": meta.get("receivedAt") or now_iso,
                "recordedAt": now_iso,
                "latestTimestamp": latest_timestamp,
            },
            "stats": self._serialize_stats(state),
        }
