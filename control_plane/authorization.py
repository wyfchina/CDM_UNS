"""最小角色-动作权限矩阵（静态配置，默认拒绝）。"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from core.report import ValidationReport

ROOT_DIR = Path(__file__).resolve().parents[1]
MATRIX_PATH = ROOT_DIR / "profiles" / "authorization" / "role_action_matrix.json"

E_AUTH_ROLE_FORBIDDEN = "E_AUTH_ROLE_FORBIDDEN"
E_AUTH_ROLE_UNKNOWN = "E_AUTH_ROLE_UNKNOWN"

LEGACY_ACTOR_ROLES: dict[str, str] = {
    "workbench-operator": "operator",
    "operator-1": "operator",
    "quality-engineer": "quality-engineer",
    "qa-engineer": "quality-engineer",
    "qa-1": "quality-engineer",
    "qa-lead-wang": "quality-engineer",
    "lot-controller-1": "lot-controller",
}


@lru_cache(maxsize=1)
def load_matrix(path: str | None = None) -> dict[str, Any]:
    matrix_path = Path(path) if path else MATRIX_PATH
    return json.loads(matrix_path.read_text(encoding="utf-8"))


def reload_matrix() -> dict[str, Any]:
    load_matrix.cache_clear()
    return load_matrix()


def list_roles() -> dict[str, dict[str, Any]]:
    return dict(load_matrix()["roles"])


def resolve_actor_role(actor: str, *, role: str | None = None) -> str | None:
    """显式 role 优先；否则仅对已登记的旧版默认 actor 做映射；未知一律返回 None（默认拒绝）。"""
    if role is not None and role.strip():
        return role.strip()
    return LEGACY_ACTOR_ROLES.get(actor)


def is_action_allowed(role: str | None, action: str) -> bool:
    if not role:
        return False
    roles = load_matrix().get("roles", {})
    if role not in roles:
        return False
    return action in set(roles[role].get("actions", []))


def authorize_action(role: str | None, action: str, *, actor: str) -> ValidationReport:
    """返回授权校验报告；未授权时带 E_AUTH_ROLE_FORBIDDEN / E_AUTH_ROLE_UNKNOWN。"""
    report = ValidationReport()
    if not role or role not in load_matrix().get("roles", {}):
        report.add_error(
            E_AUTH_ROLE_UNKNOWN if role else E_AUTH_ROLE_FORBIDDEN,
            f"操作者 {actor!r} 未绑定有效角色，动作 {action} 默认拒绝",
            path="$.role",
            context={"actor": actor, "role": role, "action": action},
        )
        return report
    if not is_action_allowed(role, action):
        report.add_error(
            E_AUTH_ROLE_FORBIDDEN,
            f"角色 {role} 无权执行动作 {action}",
            path="$.role",
            context={"actor": actor, "role": role, "action": action},
        )
    return report