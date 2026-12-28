"""ISA-88 受控程序包（EC-030）与参数配方（EC-031）纯函数业务规则。

本模块仅依赖标准库、core.report 与 core.business_rules（当前未反向导入
profiles/ledger/pipeline/adapters/control_plane 等上层模块）。

暂存错误码约定：下列错误码待 W2-04 通过单写锁统一迁入 core/errors.py，
本模块在迁移前仅在顶部定义常量，禁止其他任务直接复制别名。
"""

from __future__ import annotations

import math
import re
from typing import Any

from core.report import ValidationReport

# 暂存错误码（待 W2-04 收口迁入 core/errors.py）
E_PROGRAM_PACKAGE_INVALID_PATH = "E_PROGRAM_PACKAGE_INVALID_PATH"
E_PROGRAM_PACKAGE_DUPLICATE_FILE = "E_PROGRAM_PACKAGE_DUPLICATE_FILE"
E_PROGRAM_PACKAGE_EMPTY_RELEASE = "E_PROGRAM_PACKAGE_EMPTY_RELEASE"
E_RECIPE_PARAM_INVALID_RANGE = "E_RECIPE_PARAM_INVALID_RANGE"
E_RECIPE_PARAM_SETPOINT_OUT_OF_RANGE = "E_RECIPE_PARAM_SETPOINT_OUT_OF_RANGE"
E_RECIPE_PARAM_INVALID_NUMBER = "E_RECIPE_PARAM_INVALID_NUMBER"
E_RECIPE_PARAM_UNIT_MISSING = "E_RECIPE_PARAM_UNIT_MISSING"
E_RECIPE_PARAM_DUPLICATE_POINT = "E_RECIPE_PARAM_DUPLICATE_POINT"

_WINDOWS_DRIVE_PREFIX = re.compile(r"^[A-Za-z]:")


def _format_path(base: str, *segments: str | int) -> str:
    path = base or "$"
    for segment in segments:
        if isinstance(segment, int):
            path += f"[{segment}]"
        else:
            path += f".{segment}"
    return path


def _is_finite_number(value: Any) -> bool:
    """仅接受有限 int/float，显式拒绝 bool、NaN 与 ±Infinity。"""
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _is_safe_relative_path(value: Any) -> bool:
    """校验程序包内文件相对路径：拒绝绝对路径、反斜杠与路径穿越。"""
    if not isinstance(value, str):
        return False
    if not value.strip():
        return False
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value):
        return False
    if value.startswith("/") or value.startswith("\\"):
        return False
    if "\\" in value:
        return False
    if _WINDOWS_DRIVE_PREFIX.match(value):
        return False
    if ".." in value:
        return False
    return True


def validate_program_package(pkg: dict[str, Any], *, path: str = "$.object") -> ValidationReport:
    """校验 EC-030 受控程序包的业务语义。

    覆盖：
    1. ``files[].relativePath`` 必须为安全的相对路径（拒绝绝对路径、反斜杠路径与 ``..`` 穿越）；
    2. 同一程序包内 ``relativePath`` 不得重复；
    3. ``packageStatus == "RELEASED"`` 时至少包含 1 个文件。
    """
    report = ValidationReport()
    if not isinstance(pkg, dict):
        report.add_error(E_PROGRAM_PACKAGE_EMPTY_RELEASE, "受控程序包对象必须为 JSON 对象", path=path)
        return report

    files_path = _format_path(path, "files")
    files = pkg.get("files")
    file_count = 0
    if isinstance(files, list):
        file_count = len(files)
        seen_paths: dict[str, int] = {}
        for index, item in enumerate(files):
            item_path = _format_path(files_path, index)
            if not isinstance(item, dict):
                report.add_error(
                    E_PROGRAM_PACKAGE_INVALID_PATH,
                    "程序包文件项必须为包含 relativePath/sha256/sizeBytes 的对象",
                    path=item_path,
                )
                continue

            relative_path = item.get("relativePath")
            relative_path_field = _format_path(item_path, "relativePath")
            path_ok = _is_safe_relative_path(relative_path)
            if not path_ok:
                report.add_error(
                    E_PROGRAM_PACKAGE_INVALID_PATH,
                    f"relativePath 必须为安全的相对路径（禁止绝对路径、反斜杠与 .. 路径穿越），当前值 {relative_path!r}",
                    path=relative_path_field,
                )

            if isinstance(relative_path, str):
                if relative_path in seen_paths:
                    report.add_error(
                        E_PROGRAM_PACKAGE_DUPLICATE_FILE,
                        f"程序包内文件 {relative_path!r} 重复（首次出现于第 {seen_paths[relative_path] + 1} 项）",
                        path=relative_path_field,
                    )
                else:
                    seen_paths[relative_path] = index

    if pkg.get("packageStatus") == "RELEASED" and (not isinstance(files, list) or file_count < 1):
        report.add_error(
            E_PROGRAM_PACKAGE_EMPTY_RELEASE,
            "RELEASED 状态的受控程序包必须至少包含 1 个文件",
            path=files_path,
        )
    return report


def validate_control_recipe(recipe: dict[str, Any], *, path: str = "$.object") -> ValidationReport:
    """校验 EC-031 参数配方的业务语义。

    覆盖：
    1. ``setpointValue``/``lowerLimit``/``upperLimit`` 必须为有限数值（拒绝 bool、NaN、±Infinity）；
    2. 同时存在上下限时 ``lowerLimit <= upperLimit``；设定值不得超出已声明的上下限；
    3. ``engineeringUnit`` 去空白后不得为空；
    4. 同一 ``(phaseCode, pointId)`` 组合不得重复。
    """
    report = ValidationReport()
    if not isinstance(recipe, dict):
        report.add_error(E_RECIPE_PARAM_INVALID_RANGE, "参数配方对象必须为 JSON 对象", path=path)
        return report

    parameters = recipe.get("parameters")
    parameters_path = _format_path(path, "parameters")
    if not isinstance(parameters, list):
        state = "缺失" if "parameters" not in recipe else "不是列表"
        report.add_error(
            E_RECIPE_PARAM_INVALID_RANGE,
            f"参数配方 parameters 必须为非空列表（当前{state}）",
            path=parameters_path,
        )
        return report
    if len(parameters) == 0:
        report.add_error(
            E_RECIPE_PARAM_INVALID_RANGE,
            "参数配方 parameters 必须包含至少 1 项参数（当前为空列表）",
            path=parameters_path,
        )
        return report

    seen_points: dict[tuple[str | None, str], int] = {}

    for index, item in enumerate(parameters):
        item_path = _format_path(parameters_path, index)
        if not isinstance(item, dict):
            report.add_error(
                E_RECIPE_PARAM_INVALID_NUMBER,
                "配方参数项必须为 JSON 对象",
                path=item_path,
            )
            continue

        setpoint = item.get("setpointValue")
        setpoint_ok = _is_finite_number(setpoint)
        if not setpoint_ok:
            report.add_error(
                E_RECIPE_PARAM_INVALID_NUMBER,
                "设定值 setpointValue 必须为有限数值（禁止空值、布尔值、NaN 或无穷大）",
                path=_format_path(item_path, "setpointValue"),
            )

        lower_present = "lowerLimit" in item
        upper_present = "upperLimit" in item
        lower = item.get("lowerLimit")
        upper = item.get("upperLimit")
        lower_ok = True
        upper_ok = True

        if lower_present:
            lower_ok = _is_finite_number(lower)
            if not lower_ok:
                report.add_error(
                    E_RECIPE_PARAM_INVALID_NUMBER,
                    "下限 lowerLimit 必须为有限数值（禁止空值、布尔值、NaN 或无穷大）",
                    path=_format_path(item_path, "lowerLimit"),
                )
        if upper_present:
            upper_ok = _is_finite_number(upper)
            if not upper_ok:
                report.add_error(
                    E_RECIPE_PARAM_INVALID_NUMBER,
                    "上限 upperLimit 必须为有限数值（禁止空值、布尔值、NaN 或无穷大）",
                    path=_format_path(item_path, "upperLimit"),
                )

        range_inverted = False
        if lower_present and upper_present and lower_ok and upper_ok and float(lower) > float(upper):
            range_inverted = True
            report.add_error(
                E_RECIPE_PARAM_INVALID_RANGE,
                f"下限 lowerLimit {lower} 大于上限 upperLimit {upper}，上下限倒挂",
                path=item_path,
            )

        if setpoint_ok and not range_inverted:
            sp = float(setpoint)
            lower_exceeded = lower_present and lower_ok and sp < float(lower)
            upper_exceeded = upper_present and upper_ok and sp > float(upper)
            if lower_exceeded or upper_exceeded:
                report.add_error(
                    E_RECIPE_PARAM_SETPOINT_OUT_OF_RANGE,
                    f"设定值 setpointValue {setpoint} 超出配方允许范围 [{lower if lower_present else '-inf'}, {upper if upper_present else '+inf'}]",
                    path=_format_path(item_path, "setpointValue"),
                )

        unit = item.get("engineeringUnit")
        if not isinstance(unit, str) or not unit.strip():
            report.add_error(
                E_RECIPE_PARAM_UNIT_MISSING,
                "工程单位 engineeringUnit 不能为空或纯空白",
                path=_format_path(item_path, "engineeringUnit"),
            )

        point_id = item.get("pointId")
        if isinstance(point_id, str) and point_id.strip():
            phase_code = item.get("phaseCode")
            phase_key = phase_code if isinstance(phase_code, str) else None
            key = (phase_key, point_id)
            if key in seen_points:
                report.add_error(
                    E_RECIPE_PARAM_DUPLICATE_POINT,
                    f"同一工步/相 {phase_key!r} 下测点 {point_id!r} 重复（首次出现于第 {seen_points[key] + 1} 项）",
                    path=_format_path(item_path, "pointId"),
                )
            else:
                seen_points[key] = index

    return report


def _evaluation_result(
    param: dict[str, Any] | None,
    *,
    matched: bool,
    result_code: str,
    reason: str,
) -> dict[str, Any]:
    source = param or {}
    return {
        "matched": matched,
        "resultCode": result_code,
        "setpointValue": source.get("setpointValue"),
        "lowerLimit": source.get("lowerLimit"),
        "upperLimit": source.get("upperLimit"),
        "engineeringUnit": source.get("engineeringUnit"),
        "reason": reason,
    }


def evaluate_measurement_against_recipe(
    recipe: dict[str, Any],
    *,
    point_id: str,
    measured_value: float,
    phase_code: str | None = None,
) -> dict[str, Any]:
    """按 EC-031 参数配方判定单点实测值，返回 PASS / FAIL / NA 三态结论。

    - 找不到对应测点（或指定工步不匹配）返回 ``resultCode="NA"`` 且 ``matched=False``；
    - 命中多条配方参数定义（例如同一测点分布在多个 phaseCode 而未指定 ``phase_code``）时
      返回 ``resultCode="NA"`` 且 ``matched=False``，禁止静默取第一条判定；
    - 实测值或配方数值非法（NaN/Infinity/bool 等）返回 ``resultCode="NA"``，不得误判为 PASS；
    - 命中测点后按上下限闭区间判定，合格 PASS、超差 FAIL；未声明上下限时按与设定值
      数值相等（浮点容差 1e-9）判定。
    """
    if not isinstance(recipe, dict):
        return _evaluation_result(None, matched=False, result_code="NA", reason="参数配方对象非法，无法判定")

    parameters = recipe.get("parameters")
    if not isinstance(parameters, list):
        return _evaluation_result(None, matched=False, result_code="NA", reason="参数配方缺少有效的 parameters 列表")

    candidates = [
        item
        for item in parameters
        if isinstance(item, dict)
        and item.get("pointId") == point_id
        and (phase_code is None or item.get("phaseCode") == phase_code)
    ]
    if not candidates:
        suffix = f"（工步 {phase_code!r}）" if phase_code is not None else ""
        return _evaluation_result(
            None,
            matched=False,
            result_code="NA",
            reason=f"未找到测点 {point_id!r} 对应的配方参数{suffix}",
        )
    if len(candidates) > 1:
        return _evaluation_result(
            None,
            matched=False,
            result_code="NA",
            reason="命中多条配方参数定义，必须指定 phase_code，禁止自动判定为 PASS",
        )

    param = candidates[0]
    if not _is_finite_number(measured_value):
        return _evaluation_result(
            param,
            matched=True,
            result_code="NA",
            reason="实测值必须为有限数值（禁止空值、布尔值、NaN 或无穷大），不得判定为 PASS",
        )

    setpoint = param.get("setpointValue")
    if not _is_finite_number(setpoint):
        return _evaluation_result(
            param,
            matched=True,
            result_code="NA",
            reason="配方设定值 setpointValue 非法，无法判定",
        )

    lower_present = "lowerLimit" in param
    upper_present = "upperLimit" in param
    lower = param.get("lowerLimit")
    upper = param.get("upperLimit")
    if lower_present and not _is_finite_number(lower):
        return _evaluation_result(
            param,
            matched=True,
            result_code="NA",
            reason="配方下限 lowerLimit 非法，无法判定",
        )
    if upper_present and not _is_finite_number(upper):
        return _evaluation_result(
            param,
            matched=True,
            result_code="NA",
            reason="配方上限 upperLimit 非法，无法判定",
        )
    if lower_present and upper_present and float(lower) > float(upper):
        return _evaluation_result(
            param,
            matched=True,
            result_code="NA",
            reason="配方上下限倒挂，无法判定",
        )

    measured = float(measured_value)
    if lower_present or upper_present:
        passed = True
        if lower_present and measured < float(lower):
            passed = False
        if upper_present and measured > float(upper):
            passed = False
        if passed:
            return _evaluation_result(
                param,
                matched=True,
                result_code="PASS",
                reason="实测值在配方允许范围内",
            )
        return _evaluation_result(
            param,
            matched=True,
            result_code="FAIL",
            reason=f"实测值 {measured_value} 超出配方允许范围",
        )

    if math.isclose(measured, float(setpoint), rel_tol=1e-9, abs_tol=1e-9):
        return _evaluation_result(
            param,
            matched=True,
            result_code="PASS",
            reason="实测值与配方设定值一致",
        )
    return _evaluation_result(
        param,
        matched=True,
        result_code="FAIL",
        reason=f"实测值 {measured_value} 与配方设定值 {setpoint} 不一致",
    )