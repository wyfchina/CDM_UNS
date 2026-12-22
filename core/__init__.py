"""第 1 层共享规则核心（Core）：单一可执行规则源。"""

from __future__ import annotations

from core.errors import *  # noqa: F401, F403
from core.report import ValidationIssue, ValidationReport  # noqa: F401

__all__ = [
    "ValidationIssue",
    "ValidationReport",
]
