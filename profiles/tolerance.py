"""确定性工艺公差判定函数（Profiles 层）。

严禁将 PASS/FAIL 判定交由现场配置中的动态表达式或 JS 脚本执行；
所有参数公差判定收敛于本模块受控纯函数。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class ToleranceEvaluation:
    """单次过程参数的公差判定结果。"""

    result_code: str  # "PASS" | "FAIL"
    measured_value: float
    target_value: float | None
    lower_limit: float | None
    upper_limit: float | None
    deviation: float | None
    reason: str


def evaluate_parameter(
    measured_value: float,
    standard_spec: dict[str, Any],
) -> ToleranceEvaluation:
    """对照冻结工艺标准（ProcessStandard）判定单点测量值是否合格。"""
    target = standard_spec.get("targetValue")
    lower = standard_spec.get("lowerLimit")
    upper = standard_spec.get("upperLimit")

    deviation = None
    if target is not None:
        deviation = round(float(measured_value) - float(target), 6)

    if lower is not None and float(measured_value) < float(lower):
        return ToleranceEvaluation(
            result_code="FAIL",
            measured_value=float(measured_value),
            target_value=float(target) if target is not None else None,
            lower_limit=float(lower),
            upper_limit=float(upper) if upper is not None else None,
            deviation=deviation,
            reason=f"实测值 {measured_value} 低于下限 {lower}",
        )

    if upper is not None and float(measured_value) > float(upper):
        return ToleranceEvaluation(
            result_code="FAIL",
            measured_value=float(measured_value),
            target_value=float(target) if target is not None else None,
            lower_limit=float(lower) if lower is not None else None,
            upper_limit=float(upper),
            deviation=deviation,
            reason=f"实测值 {measured_value} 高于上限 {upper}",
        )

    return ToleranceEvaluation(
        result_code="PASS",
        measured_value=float(measured_value),
        target_value=float(target) if target is not None else None,
        lower_limit=float(lower) if lower is not None else None,
        upper_limit=float(upper) if upper is not None else None,
        deviation=deviation,
        reason="实测值处于受控公差区间内",
    )
