"""标准化校验报告结构。

供离线校验器、管道门禁与 API 返回统一格式的错误与警告清单。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class ValidationIssue:
    """单条校验问题或告警记录。"""

    severity: str  # "error" 或 "warning"
    code: str
    path: str
    message: str
    context: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """转为可 JSON 序列化的字典。"""
        return asdict(self)


@dataclass
class ValidationReport:
    """聚合校验报告，区分阻断性错误（errors）与告警（warnings）。"""

    issues: list[ValidationIssue] = field(default_factory=list)
    warnings: list[ValidationIssue] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def passed(self) -> bool:
        """无任何 error 级别问题时判定通过。"""
        return len(self.issues) == 0

    def add_error(
        self,
        code: str,
        message: str,
        path: str = "$",
        context: dict[str, Any] | None = None,
    ) -> None:
        """添加阻断性错误。"""
        self.issues.append(
            ValidationIssue(
                severity="error",
                code=code,
                path=path,
                message=message,
                context=dict(context or {}),
            )
        )

    def add_warning(
        self,
        code: str,
        message: str,
        path: str = "$",
        context: dict[str, Any] | None = None,
    ) -> None:
        """添加非阻断告警（例如 T10 时钟偏差超阈值）。"""
        self.warnings.append(
            ValidationIssue(
                severity="warning",
                code=code,
                path=path,
                message=message,
                context=dict(context or {}),
            )
        )

    def merge(self, other: ValidationReport, prefix: str = "") -> None:
        """合并另一份报告的问题与告警，可选附加路径前缀。"""
        for issue in other.issues:
            merged_path = f"{prefix}.{issue.path}" if prefix and issue.path != "$" else (prefix or issue.path)
            self.issues.append(
                ValidationIssue(
                    severity=issue.severity,
                    code=issue.code,
                    path=merged_path,
                    message=issue.message,
                    context=issue.context,
                )
            )
        for warning in other.warnings:
            merged_path = f"{prefix}.{warning.path}" if prefix and warning.path != "$" else (prefix or warning.path)
            self.warnings.append(
                ValidationIssue(
                    severity=warning.severity,
                    code=warning.code,
                    path=merged_path,
                    message=warning.message,
                    context=warning.context,
                )
            )

    def has_code(self, code: str) -> bool:
        """检查是否命中指定错误或告警码。"""
        return any(item.code == code for item in self.issues) or any(
            item.code == code for item in self.warnings
        )

    def to_dict(self) -> dict[str, Any]:
        """转为标准 JSON 报告字典。"""
        return {
            "passed": self.passed,
            "errorCount": len(self.issues),
            "warningCount": len(self.warnings),
            "issues": [item.to_dict() for item in self.issues],
            "warnings": [item.to_dict() for item in self.warnings],
            "metadata": self.metadata,
        }
