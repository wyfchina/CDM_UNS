"""可配置制造场景的加载、校验与运行时访问。

场景定义描述一个业务闭环需要哪些对象、关系、连接、规则和质量证据。
场景不是站点配置的替代物。站点配置描述现场资源，场景配置描述业务范围和运行要求。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from core.errors import E_CONFIG_INVALID
from core.report import ValidationReport


SCENARIO_SCHEMA_VERSION = "1.0"
DEFAULT_SCENARIO_ID = "pilot-tightening-helium"


def validate_scenario(scenario: Any, *, site_config: dict[str, Any] | None = None) -> ValidationReport:
    """校验场景定义及其与站点配置的基本引用关系。"""
    report = ValidationReport()
    if not isinstance(scenario, dict):
        report.add_error(E_CONFIG_INVALID, "场景定义必须为 JSON 对象", path="$")
        return report

    for key in ("scenarioId", "revision", "name", "status", "scope", "objectRequirements", "relationRequirements"):
        if key not in scenario:
            report.add_error(E_CONFIG_INVALID, f"场景定义缺少必填键 {key}", path=f"$.{key}")

    if scenario.get("schemaVersion") != SCENARIO_SCHEMA_VERSION:
        report.add_error(
            E_CONFIG_INVALID,
            f"场景 schemaVersion 必须为 {SCENARIO_SCHEMA_VERSION!r}",
            path="$.schemaVersion",
        )

    if scenario.get("status") not in {"DRAFT", "ACTIVE", "RETIRED"}:
        report.add_error(E_CONFIG_INVALID, "场景 status 必须为 DRAFT、ACTIVE 或 RETIRED", path="$.status")

    scope = scenario.get("scope")
    if not isinstance(scope, dict) or not scope.get("enterprise") or not scope.get("site"):
        report.add_error(E_CONFIG_INVALID, "场景 scope 至少需要 enterprise 和 site", path="$.scope")

    objects = scenario.get("objectRequirements")
    if not isinstance(objects, list) or not objects:
        report.add_error(E_CONFIG_INVALID, "objectRequirements 必须是非空数组", path="$.objectRequirements")
    else:
        seen: set[str] = set()
        for idx, item in enumerate(objects):
            if not isinstance(item, dict) or not item.get("kind"):
                report.add_error(E_CONFIG_INVALID, "对象需求必须声明 kind", path=f"$.objectRequirements[{idx}]")
                continue
            kind = str(item["kind"])
            if kind in seen:
                report.add_error(E_CONFIG_INVALID, f"场景重复声明对象 {kind!r}", path=f"$.objectRequirements[{idx}]")
            seen.add(kind)
            if item.get("required") is not True and item.get("required") is not False:
                report.add_error(E_CONFIG_INVALID, "对象需求 required 必须为布尔值", path=f"$.objectRequirements[{idx}].required")

    relations = scenario.get("relationRequirements")
    if not isinstance(relations, list) or not relations:
        report.add_error(E_CONFIG_INVALID, "relationRequirements 必须是非空数组", path="$.relationRequirements")
    else:
        for idx, item in enumerate(relations):
            if not isinstance(item, dict) or not item.get("relationFamily"):
                report.add_error(E_CONFIG_INVALID, "关系需求必须声明 relationFamily", path=f"$.relationRequirements[{idx}]")
            if item.get("required") is not True and item.get("required") is not False:
                report.add_error(E_CONFIG_INVALID, "关系需求 required 必须为布尔值", path=f"$.relationRequirements[{idx}].required")

    policies = scenario.get("policies", {})
    if not isinstance(policies, dict):
        report.add_error(E_CONFIG_INVALID, "场景 policies 必须为对象", path="$.policies")
    else:
        for key in ("allowToleranceFallback", "allowSyntheticDefaults", "requireMaterialLots"):
            if key in policies and not isinstance(policies[key], bool):
                report.add_error(E_CONFIG_INVALID, f"场景策略 {key} 必须为布尔值", path=f"$.policies.{key}")

    if site_config is not None:
        site_id = scope.get("site") if isinstance(scope, dict) else None
        if scope.get("bindingMode", "template") == "exact" and site_id and site_config.get("site") != site_id:
            report.add_error(
                E_CONFIG_INVALID,
                f"场景 site {site_id!r} 与站点配置 site {site_config.get('site')!r} 不一致",
                path="$.scope.site",
            )
        role_id = scenario.get("context", {}).get("defaultRoleId") if isinstance(scenario.get("context"), dict) else None
        if role_id and not any(r.get("id") == role_id for r in site_config.get("manufacturingRoles", [])):
            report.add_error(E_CONFIG_INVALID, f"场景默认角色 {role_id!r} 未在站点配置中定义", path="$.context.defaultRoleId")

    return report


def load_scenario(path: Path, *, site_config: dict[str, Any] | None = None) -> tuple[dict[str, Any], ValidationReport]:
    """从 JSON 文件加载场景并返回校验报告。"""
    try:
        scenario = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        report = ValidationReport()
        report.add_error(E_CONFIG_INVALID, f"无法读取场景文件 {path}: {exc}", path="$")
        return {}, report
    return scenario, validate_scenario(scenario, site_config=site_config)


def scenario_path(root_dir: Path, scenario_id: str) -> Path:
    """返回受控场景目录中的场景文件路径。"""
    return root_dir / "data" / "scenarios" / f"{scenario_id}.json"


def scenario_id_from_site_config(site_config: dict[str, Any]) -> str:
    """从站点配置读取场景 ID，兼容未声明场景的历史配置。"""
    return str(site_config.get("scenarioId") or DEFAULT_SCENARIO_ID)


def default_role_id(scenario: dict[str, Any], site_config: dict[str, Any] | None = None) -> str:
    """返回场景默认制造角色，历史配置没有场景时取首个角色。"""
    context = scenario.get("context") if isinstance(scenario, dict) else None
    if isinstance(context, dict) and context.get("defaultRoleId"):
        return str(context["defaultRoleId"])
    if site_config:
        roles = site_config.get("manufacturingRoles", [])
        if roles and roles[0].get("id"):
            return str(roles[0]["id"])
    return "role-unassigned"
