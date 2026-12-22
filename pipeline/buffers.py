"""管道第 2 段：去重与窗口缓存（OnChange / TimedBuffer / SizedBuffer）。"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


@dataclass
class OnChangeFilter:
    """死区变化去重器（仅抑制稳态重复采样；周期完成或超死区变化立即放行）。"""

    last_values: dict[str, float | str | bool] = field(default_factory=dict)

    def should_emit(
        self,
        key: str,
        value: float | str | bool,
        *,
        deadband: float = 0.0,
        force_emit: bool = False,
    ) -> bool:
        """判断是否应当放行当前测量点进入下游校验与入账。"""
        if force_emit or key not in self.last_values:
            self.last_values[key] = value
            return True

        prev = self.last_values[key]
        if isinstance(value, (int, float)) and isinstance(prev, (int, float)) and not isinstance(value, bool):
            if abs(float(value) - float(prev)) > float(deadband):
                self.last_values[key] = value
                return True
            return False

        if value != prev:
            self.last_values[key] = value
            return True
        return False


@dataclass
class TimedBuffer:
    """按时间窗口（毫秒）聚合或截取最近样本。"""

    window_ms: int
    items: list[tuple[datetime, Any]] = field(default_factory=list)

    def push(self, ts: datetime, item: Any) -> list[Any]:
        """推入样本；若距离窗口起点超出 window_ms，则返回并清空当前窗口批次。"""
        if not self.items:
            self.items.append((ts, item))
            return []
        elapsed_ms = int((ts - self.items[0][0]).total_seconds() * 1000.0)
        if elapsed_ms >= self.window_ms:
            flushed = [entry[1] for entry in self.items]
            self.items = [(ts, item)]
            return flushed
        self.items.append((ts, item))
        return []

    def flush(self) -> list[Any]:
        """强制刷新剩余缓冲数据。"""
        flushed = [entry[1] for entry in self.items]
        self.items.clear()
        return flushed


@dataclass
class SizedBuffer:
    """按固定条数分批截窗。"""

    max_count: int
    items: list[Any] = field(default_factory=list)

    def push(self, item: Any) -> list[Any]:
        """推入单条数据；达到 max_count 时整批吐出。"""
        self.items.append(item)
        if len(self.items) >= self.max_count:
            flushed = list(self.items)
            self.items.clear()
            return flushed
        return []

    def flush(self) -> list[Any]:
        """强制输出缓冲区内剩余记录。"""
        flushed = list(self.items)
        self.items.clear()
        return flushed
