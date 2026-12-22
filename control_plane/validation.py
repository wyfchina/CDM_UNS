"""候选版分级验证状态（PC-7-02）。

把 Q14 要求的“模拟契约已验证 / 客户测试环境已验证 / 现场验收已完成”
三级验证状态、环境、场景、协议、用例与证据范围提供给 UI 与交付接口。
状态来自版本化的验证清单，不凭空推断客户环境或现场验收结论。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from control_plane.version import APP_VERSION

ROOT_DIR = Path(__file__).resolve().parents[1]
VALIDATION_MANIFEST_RELATIVE = Path("profiles/validation/candidate-validation-v1.json")


class ValidationManifestError(RuntimeError):
    """验证清单缺失或格式非法。"""


def load_validation_manifest(root_dir: Path | str | None = None) -> dict[str, Any]:
    root = Path(root_dir) if root_dir is not None else ROOT_DIR
    path = root / VALIDATION_MANIFEST_RELATIVE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ValidationManifestError(f"未找到候选版验证清单：{path}") from exc
    except ValueError as exc:
        raise ValidationManifestError(f"候选版验证清单不是有效 JSON：{path}") from exc
    if not isinstance(data, dict) or data.get("schemaVersion") != "candidate-validation-status/v1":
        raise ValidationManifestError("候选版验证清单 schemaVersion 必须为 candidate-validation-status/v1")
    return data


def _evidence_checks(root: Path, paths: list[str]) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    for rel in paths:
        item_path = root / rel
        checks.append({"path": rel, "present": item_path.exists()})
    return checks


def build_validation_status(service: Any, *, root_dir: Path | str | None = None) -> dict[str, Any]:
    """根据当前运行环境、场景与版本事实生成分级验证状态。"""

    root = Path(root_dir) if root_dir is not None else ROOT_DIR
    manifest = load_validation_manifest(root)
    scenario = getattr(service, "scenario", {}) or {}
    scenario_id = str(scenario.get("scenarioId") or "")
    manifest_version = str(manifest.get("releaseVersion") or "")
    version_matches = manifest_version == APP_VERSION

    scenario_entries = list(manifest.get("scenarios") or [])
    matched = next((s for s in scenario_entries if s.get("scenarioId") == scenario_id), None)
    scenario_verified = bool(
        version_matches
        and matched
        and matched.get("verificationStatus") == "simulated_contract_verified"
    )

    levels: list[dict[str, Any]] = []
    for item in manifest.get("levels") or []:
        level = dict(item)
        if level.get("level") == "simulated_contract_verified":
            level["verified"] = bool(level.get("verified") and version_matches and scenario_verified)
            level["activeForCurrentScenario"] = scenario_verified
            level["status"] = "verified" if level["verified"] else "not_verified"
        else:
            # 客户环境与现场验收从未由候选版模拟测试推断为真
            level["verified"] = False
            level["activeForCurrentScenario"] = False
            level["status"] = "not_executed"
        levels.append(level)

    evidence_paths = [str(p) for p in manifest.get("evidence") or []]
    evidence_checks = _evidence_checks(root, evidence_paths)
    evidence_complete = all(x["present"] for x in evidence_checks)

    if not version_matches:
        status = "unverified"
        status_label = "验证清单版本不匹配"
    elif scenario_verified:
        status = "simulated_contract_verified"
        status_label = str(manifest.get("statusLabel") or "模拟契约已验证")
    else:
        status = "not_verified"
        status_label = "当前场景未纳入模拟契约验证"

    env_info = dict(manifest.get("environment") or {})
    env_info["runtimeEnvironment"] = getattr(service, "current_env", None)
    env_info["deploymentId"] = (getattr(service, "deployment_context", None) or {}).get("deploymentId")
    env_info["customerEnvironment"] = False
    env_info["productionEnvironment"] = False

    scenarios_view: list[dict[str, Any]] = []
    for entry in scenario_entries:
        item = dict(entry)
        verified = bool(version_matches and entry.get("verificationStatus") == "simulated_contract_verified")
        item["verificationStatus"] = "simulated_contract_verified" if verified else "not_verified"
        item["verificationLabel"] = "模拟契约已验证" if verified else "未验证"
        item["active"] = entry.get("scenarioId") == scenario_id
        item["evidenceChecks"] = _evidence_checks(root, [str(p) for p in entry.get("evidence") or []])
        item["cases"] = [dict(case) for case in entry.get("cases") or []]
        scenarios_view.append(item)

    protocols = [dict(item) for item in manifest.get("protocols") or []]

    return {
        "schemaVersion": "candidate-validation-status/v1",
        "productName": manifest.get("productName"),
        "version": APP_VERSION,
        "manifestVersion": manifest_version,
        "versionMatchesManifest": version_matches,
        "status": status,
        "statusLabel": status_label,
        "overallStatus": manifest.get("overallStatus") if scenario_verified else status,
        "disclaimer": manifest.get("disclaimer"),
        "environment": env_info,
        "currentScenario": {
            "scenarioId": scenario_id,
            "name": (matched or {}).get("name") or scenario.get("name") or scenario_id,
            "verificationStatus": "simulated_contract_verified" if scenario_verified else "not_verified",
            "verificationLabel": "模拟契约已验证" if scenario_verified else "未验证",
            "protocols": list((matched or {}).get("protocols") or []),
        },
        "levels": levels,
        "scenarios": scenarios_view,
        "protocols": protocols,
        "contractTestSummary": dict(manifest.get("contractTestSummary") or {}),
        "evidence": evidence_paths,
        "evidenceChecks": evidence_checks,
        "evidenceComplete": evidence_complete,
        "knownLimitations": list(manifest.get("knownLimitations") or []),
    }