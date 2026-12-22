"""每客户独立部署：配置清单、安装、升级、重复安装、站点切换、备份恢复（PC-5）。

部署形态约束（ADR 0001 Q11 / ADR 0002 B1/B5）：
- 一个客户部署对应独立部署根目录、独立 SQLite 单实例账本与独立主密钥；
- 部署内可配置多个工厂与站点，切换站点复用同一 SQLite 账本并记录审计；
- 安装与升级只做确定性文件/迁移操作，重复安装与重复升级幂等且不清空数据；
- 备份使用 SQLite backup API，恢复前校验完整性并验证恢复后服务可打开且健康。
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
from typing import Any
import uuid

from core.config_loader import validate_site_config
from control_plane.credentials import (
    CredentialError,
    generate_master_key,
    load_master_key,
)
from control_plane.observability import append_structured_log, utc_now
from control_plane.service import ControlPlaneService
from control_plane.version import APP_VERSION
from ledger.audit import verify_audit_chain, write_audit_record
from ledger.backup import backup_database, restore_database, verify_database
from ledger.migrations import MIGRATIONS
from ledger.store import UnifiedLedgerStore

ROOT_DIR = Path(__file__).resolve().parents[1]
PROFILE_SCHEMA = "deployment-profile/v1"
MANIFEST_SCHEMA = "deployment-install/v1"
BACKUP_META_SCHEMA = "deployment-backup/v1"
_SEMVER_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:[-+][0-9A-Za-z.-]+)?$")


class DeploymentError(Exception):
    """部署/升级/恢复的可控错误。"""

    def __init__(self, code: str, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def _write_json_atomic(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(tmp, path)


def _read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise DeploymentError("E_DEPLOYMENT_NOT_INSTALLED", f"未找到部署清单：{path}", status_code=404) from exc
    except ValueError as exc:
        raise DeploymentError("E_DEPLOYMENT_MANIFEST_INVALID", f"部署清单不是有效 JSON：{path}") from exc
    if not isinstance(data, dict):
        raise DeploymentError("E_DEPLOYMENT_MANIFEST_INVALID", f"部署清单必须为 JSON 对象：{path}")
    return data


def _parse_version(value: str) -> tuple[int, int, int]:
    match = _SEMVER_RE.match(str(value or "").strip())
    if not match:
        raise DeploymentError("E_DEPLOYMENT_VERSION_INVALID", f"版本号必须为 x.y.z 格式：{value!r}")
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _resolve_config_path(raw: str, profile_path: Path) -> Path:
    candidate = Path(raw)
    if candidate.is_absolute():
        resolved = candidate.resolve()
    else:
        repo_candidate = (ROOT_DIR / candidate).resolve()
        profile_candidate = (profile_path.parent / candidate).resolve()
        resolved = repo_candidate if repo_candidate.exists() else profile_candidate
    if not resolved.exists():
        raise DeploymentError(
            "E_DEPLOYMENT_SITE_CONFIG_MISSING",
            f"站点配置不存在：{raw}",
        )
    return resolved


def load_deployment_profile(profile_path: Path | str) -> dict[str, Any]:
    """读取并强校验客户独立部署配置，返回规范化的部署配置（含已解析站点配置）。"""
    path = Path(profile_path).resolve()
    if not path.exists():
        raise DeploymentError("E_DEPLOYMENT_PROFILE_MISSING", f"部署配置不存在：{path}", status_code=404)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise DeploymentError("E_DEPLOYMENT_PROFILE_INVALID", f"部署配置不是有效 JSON：{path}") from exc
    if not isinstance(raw, dict):
        raise DeploymentError("E_DEPLOYMENT_PROFILE_INVALID", "部署配置必须为 JSON 对象")
    if raw.get("schemaVersion") != PROFILE_SCHEMA:
        raise DeploymentError("E_DEPLOYMENT_PROFILE_INVALID", f"schemaVersion 必须为 {PROFILE_SCHEMA}")
    for key in ("deploymentId", "customerId", "defaultFactoryId", "defaultSiteId"):
        if not isinstance(raw.get(key), str) or not raw.get(key).strip():
            raise DeploymentError("E_DEPLOYMENT_PROFILE_INVALID", f"部署配置缺少必填字段 {key}")
    if not re.match(r"^[A-Za-z0-9][A-Za-z0-9._-]{1,63}$", raw["deploymentId"]):
        raise DeploymentError("E_DEPLOYMENT_PROFILE_INVALID", "deploymentId 只能包含字母数字和 ._-")
    storage = raw.get("storage") or {}
    if storage.get("engine") != "sqlite" or storage.get("singleInstance") is not True:
        raise DeploymentError(
            "E_DEPLOYMENT_STORAGE_UNSUPPORTED",
            "候选版独立部署仅支持 sqlite 单实例存储（storage.engine=sqlite, singleInstance=true）",
        )
    factories_raw = raw.get("factories")
    if not isinstance(factories_raw, list) or not factories_raw:
        raise DeploymentError("E_DEPLOYMENT_PROFILE_INVALID", "部署配置必须至少包含一个工厂")
    factories: list[dict[str, Any]] = []
    seen_factories: set[str] = set()
    seen_sites: set[tuple[str, str]] = set()
    seen_site_ids: set[str] = set()
    for f_idx, factory in enumerate(factories_raw):
        if not isinstance(factory, dict) or not factory.get("factoryId"):
            raise DeploymentError("E_DEPLOYMENT_PROFILE_INVALID", f"factories[{f_idx}] 缺少 factoryId")
        factory_id = str(factory["factoryId"]).strip()
        if factory_id in seen_factories:
            raise DeploymentError("E_DEPLOYMENT_PROFILE_INVALID", f"工厂标识重复：{factory_id}")
        seen_factories.add(factory_id)
        sites_raw = factory.get("sites")
        if not isinstance(sites_raw, list) or not sites_raw:
            raise DeploymentError("E_DEPLOYMENT_PROFILE_INVALID", f"工厂 {factory_id} 必须至少包含一个站点")
        sites: list[dict[str, Any]] = []
        for s_idx, site in enumerate(sites_raw):
            if not isinstance(site, dict) or not site.get("siteId") or not site.get("siteConfigPath"):
                raise DeploymentError(
                    "E_DEPLOYMENT_PROFILE_INVALID",
                    f"工厂 {factory_id} 的 sites[{s_idx}] 缺少 siteId 或 siteConfigPath",
                )
            site_id = str(site["siteId"]).strip()
            if site_id in seen_site_ids:
                raise DeploymentError("E_DEPLOYMENT_PROFILE_INVALID", f"站点标识在部署内重复：{site_id}")
            seen_site_ids.add(site_id)
            seen_sites.add((factory_id, site_id))
            config_path = _resolve_config_path(str(site["siteConfigPath"]), path)
            try:
                site_cfg = json.loads(config_path.read_text(encoding="utf-8"))
            except ValueError as exc:
                raise DeploymentError("E_DEPLOYMENT_SITE_CONFIG_INVALID", f"站点配置不是有效 JSON：{config_path}") from exc
            rep = validate_site_config(site_cfg)
            if not rep.passed:
                details = "; ".join(f"{i.code}:{i.message}" for i in rep.issues[:3])
                raise DeploymentError(
                    "E_DEPLOYMENT_SITE_CONFIG_INVALID",
                    f"站点配置校验失败 {config_path}: {details}",
                )
            if str(site_cfg.get("enterprise")) != factory_id:
                raise DeploymentError(
                    "E_DEPLOYMENT_SITE_CONFIG_MISMATCH",
                    f"站点配置 enterprise={site_cfg.get('enterprise')!r} 与 factoryId={factory_id!r} 不一致",
                )
            if str(site_cfg.get("site")) != site_id:
                raise DeploymentError(
                    "E_DEPLOYMENT_SITE_CONFIG_MISMATCH",
                    f"站点配置 site={site_cfg.get('site')!r} 与 siteId={site_id!r} 不一致",
                )
            if site.get("environment") and str(site["environment"]) != str(site_cfg.get("environment")):
                raise DeploymentError(
                    "E_DEPLOYMENT_SITE_CONFIG_MISMATCH",
                    f"站点 {factory_id}/{site_id} 的 environment 与配置文件不一致",
                )
            if site.get("scenarioId") and str(site["scenarioId"]) != str(site_cfg.get("scenarioId")):
                raise DeploymentError(
                    "E_DEPLOYMENT_SITE_CONFIG_MISMATCH",
                    f"站点 {factory_id}/{site_id} 的 scenarioId 与配置文件不一致",
                )
            sites.append({
                "siteId": site_id,
                "siteName": str(site.get("siteName") or site_id),
                "environment": str(site_cfg.get("environment")),
                "scenarioId": str(site_cfg.get("scenarioId") or ""),
                "configVersion": str(site_cfg.get("configVersion") or ""),
                "configPath": str(config_path),
                "siteConfig": site_cfg,
            })
        factories.append({
            "factoryId": factory_id,
            "factoryName": str(factory.get("factoryName") or factory_id),
            "sites": sites,
        })
    default_factory = str(raw["defaultFactoryId"])
    default_site = str(raw["defaultSiteId"])
    if default_factory not in seen_factories or (default_factory, default_site) not in seen_sites:
        raise DeploymentError(
            "E_DEPLOYMENT_PROFILE_INVALID",
            f"默认站点 {default_factory}/{default_site} 不存在于部署配置",
        )
    return {
        "schemaVersion": PROFILE_SCHEMA,
        "deploymentId": str(raw["deploymentId"]).strip(),
        "customerId": str(raw["customerId"]).strip(),
        "deploymentName": str(raw.get("deploymentName") or raw["deploymentId"]),
        "description": str(raw.get("description") or ""),
        "storage": {"engine": "sqlite", "singleInstance": True},
        "defaultFactoryId": default_factory,
        "defaultSiteId": default_site,
        "factories": factories,
        "security": dict(raw.get("security") or {}),
        "profilePath": str(path),
    }


def _find_site(manifest: dict[str, Any], factory_id: str | None, site_id: str | None) -> dict[str, Any]:
    target_factory = factory_id or manifest["activeSite"]["factoryId"]
    target_site = site_id or manifest["activeSite"]["siteId"]
    for factory in manifest.get("factories", []):
        if factory["factoryId"] != target_factory:
            continue
        for site in factory.get("sites", []):
            if site["siteId"] == target_site:
                return {"factoryId": factory["factoryId"], "factoryName": factory.get("factoryName", factory["factoryId"]), **site}
    raise DeploymentError("E_DEPLOYMENT_SITE_NOT_FOUND", f"未找到站点 {target_factory}/{target_site}", status_code=404)


def _profile_to_manifest(
    profile: dict[str, Any],
    root: Path,
    package_version: str,
    *,
    master_key_fingerprint: str,
) -> dict[str, Any]:
    factories_out: list[dict[str, Any]] = []
    sites_out: list[dict[str, Any]] = []
    for factory in profile["factories"]:
        sites_meta: list[dict[str, Any]] = []
        for site in factory["sites"]:
            rel_config = Path("site_configs") / factory["factoryId"] / site["siteId"] / "config.json"
            sites_meta.append({
                "siteId": site["siteId"],
                "siteName": site["siteName"],
                "environment": site["environment"],
                "scenarioId": site["scenarioId"],
                "configVersion": site["configVersion"],
                "configPath": rel_config.as_posix(),
                "configSha256": hashlib.sha256(
                    json.dumps(site["siteConfig"], ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
                ).hexdigest(),
            })
            sites_out.append({"factoryId": factory["factoryId"], "factoryName": factory["factoryName"], **sites_meta[-1]})
        factories_out.append({
            "factoryId": factory["factoryId"],
            "factoryName": factory["factoryName"],
            "sites": sites_meta,
        })
    return {
        "schemaVersion": MANIFEST_SCHEMA,
        "deploymentId": profile["deploymentId"],
        "customerId": profile["customerId"],
        "deploymentName": profile["deploymentName"],
        "packageVersion": package_version,
        "runtimeEnvironment": "test",
        "runtimeDir": "runtime",
        "ledgerPath": "runtime/test_ledger.db",
        "storage": {"engine": "sqlite", "singleInstance": True},
        "masterKeyFile": "security/master.key",
        "masterKeyFingerprint": master_key_fingerprint,
        "sites": sites_out,
        "factories": factories_out,
        "activeSite": {
            "factoryId": profile["defaultFactoryId"],
            "siteId": profile["defaultSiteId"],
        },
    }


def _materialize_site_configs(profile: dict[str, Any], root: Path) -> None:
    for factory in profile["factories"]:
        for site in factory["sites"]:
            target = root / "site_configs" / factory["factoryId"] / site["siteId"] / "config.json"
            _write_json_atomic(target, site["siteConfig"])


def _service_for_manifest(root: Path, manifest: dict[str, Any], *, actor: str = "platform-admin") -> ControlPlaneService:
    runtime_dir = root / manifest["runtimeDir"]
    ledger_path = root / manifest["ledgerPath"]
    service = ControlPlaneService(runtime_dir=runtime_dir, initial_env=manifest.get("runtimeEnvironment", "test"))
    service.master_key_path = root / manifest["masterKeyFile"]
    try:
        if Path(service.ledger.db_path).resolve() != ledger_path.resolve():
            raise DeploymentError("E_DEPLOYMENT_STORAGE_PATH_MISMATCH", "运行账本路径与部署清单不一致")
        active = _find_site(manifest, manifest["activeSite"]["factoryId"], manifest["activeSite"]["siteId"])
        config_file = root / active["configPath"]
        cfg = _read_json(config_file)
        service.activate_site_config(
            cfg,
            deployment_context={
                "deploymentId": manifest["deploymentId"],
                "customerId": manifest["customerId"],
                "packageVersion": manifest.get("packageVersion"),
                "factoryId": active["factoryId"],
                "siteId": active["siteId"],
                "factoryName": active["factoryName"],
                "siteName": active["siteName"],
                "actor": actor,
            },
        )
        return service
    except Exception:
        service.close()
        raise


def _deployment_audit(service: ControlPlaneService, action: str, *, actor: str, after_state: dict[str, Any]) -> None:
    with service.ledger.conn:
        write_audit_record(
            service.ledger.conn,
            tx_id=f"tx-{uuid.uuid4().hex[:12]}",
            action=action,
            actor=actor,
            target_kind="Deployment",
            target_id=(service.deployment_context or {}).get("deploymentId", "local"),
            target_revision=str((service.deployment_context or {}).get("packageVersion") or "unknown"),
            before_state=None,
            after_state=after_state,
            recorded_at=utc_now(),
        )


def install_deployment(
    profile_path: Path | str,
    deployment_root: Path | str,
    *,
    package_version: str = APP_VERSION,
    actor: str = "platform-admin",
) -> dict[str, Any]:
    """在干净部署根目录安装；同一部署重复安装保持幂等且不覆盖已有数据。"""
    _parse_version(package_version)
    profile = load_deployment_profile(profile_path)
    root = Path(deployment_root).resolve()
    manifest_path = root / "deployment.json"
    if manifest_path.exists():
        existing = _read_json(manifest_path)
        if existing.get("deploymentId") != profile["deploymentId"] or existing.get("customerId") != profile["customerId"]:
            raise DeploymentError(
                "E_DEPLOYMENT_IDENTITY_CONFLICT",
                "目标部署目录已属于其他客户或部署实例，禁止混用账本",
                status_code=409,
            )
        if existing.get("packageVersion") != package_version:
            raise DeploymentError(
                "E_DEPLOYMENT_ALREADY_INSTALLED",
                f"部署已安装版本 {existing.get('packageVersion')}，如需变更版本请执行 upgrade",
                status_code=409,
            )
        verification = verify_deployment(root)
        append_structured_log(
            root / "runtime", "deployment_install", status="ALREADY_INSTALLED",
            deploymentId=existing.get("deploymentId"), customerId=existing.get("customerId"),
            packageVersion=existing.get("packageVersion"), actor=actor,
        )
        return {
            "status": "ALREADY_INSTALLED",
            "changed": False,
            "deploymentRoot": str(root),
            "deploymentId": existing.get("deploymentId"),
            "customerId": existing.get("customerId"),
            "packageVersion": existing.get("packageVersion"),
            "activeSite": existing.get("activeSite"),
            "siteCount": len(existing.get("sites", [])),
            "factoryCount": len(existing.get("factories", [])),
            "installCount": existing.get("installCount"),
            "upgradeCount": existing.get("upgradeCount"),
            "ledgerPath": str(root / existing["ledgerPath"]),
            "verification": verification,
        }

    root.mkdir(parents=True, exist_ok=True)
    runtime_dir = root / "runtime"
    runtime_dir.mkdir(parents=True, exist_ok=True)
    key_info = generate_master_key(root / "security" / "master.key")
    _materialize_site_configs(profile, root)
    manifest = _profile_to_manifest(profile, root, package_version, master_key_fingerprint=key_info["fingerprint"])
    manifest.update({
        "installedAt": utc_now(),
        "updatedAt": utc_now(),
        "installCount": 1,
        "upgradeCount": 0,
    })
    # 先初始化账本并激活默认站点（写入基础审计），再落盘清单
    service = ControlPlaneService(runtime_dir=runtime_dir, initial_env="test")
    service.master_key_path = root / manifest["masterKeyFile"]
    try:
        active = _find_site(manifest, profile["defaultFactoryId"], profile["defaultSiteId"])
        active_config = json.loads((root / active["configPath"]).read_text(encoding="utf-8"))
        service.activate_site_config(
            active_config,
            deployment_context={
                "deploymentId": manifest["deploymentId"],
                "customerId": manifest["customerId"],
                "packageVersion": package_version,
                "factoryId": active["factoryId"],
                "siteId": active["siteId"],
                "factoryName": active["factoryName"],
                "siteName": active["siteName"],
                "actor": actor,
            },
        )
        _deployment_audit(service, "INSTALL_DEPLOYMENT", actor=actor, after_state={
            "deploymentId": manifest["deploymentId"],
            "customerId": manifest["customerId"],
            "packageVersion": package_version,
            "activeSite": manifest["activeSite"],
            "siteCount": len(manifest["sites"]),
            "factoryCount": len(manifest["factories"]),
            "storage": manifest["storage"],
        })
        ledger_path = Path(service.ledger.db_path).resolve()
    finally:
        service.close()
    _write_json_atomic(manifest_path, manifest)
    append_structured_log(
        runtime_dir, "deployment_install", status="INSTALLED",
        deploymentId=manifest["deploymentId"], customerId=manifest["customerId"],
        packageVersion=package_version, activeSite=manifest["activeSite"], actor=actor,
        masterKeyGenerated=key_info["generated"],
    )
    active_site_meta = _find_site(manifest, profile["defaultFactoryId"], profile["defaultSiteId"])
    verification = verify_deployment(root)
    return {
        "status": "INSTALLED",
        "changed": True,
        "deploymentRoot": str(root),
        "deploymentId": manifest["deploymentId"],
        "customerId": manifest["customerId"],
        "packageVersion": package_version,
        "activeSite": {
            "factoryId": active_site_meta["factoryId"],
            "factoryName": active_site_meta["factoryName"],
            "siteId": active_site_meta["siteId"],
            "siteName": active_site_meta["siteName"],
        },
        "factories": [{"factoryId": f["factoryId"], "factoryName": f["factoryName"],
                       "sites": [{"siteId": s["siteId"], "siteName": s["siteName"],
                                  "environment": s["environment"], "scenarioId": s["scenarioId"]} for s in f["sites"]]}
                      for f in manifest["factories"]],
        "siteCount": len(manifest["sites"]),
        "factoryCount": len(manifest["factories"]),
        "installCount": manifest["installCount"],
        "upgradeCount": manifest["upgradeCount"],
        "ledgerPath": str(ledger_path),
        "masterKeyGenerated": key_info["generated"],
        "verification": verification,
    }


def verify_deployment(deployment_root: Path | str) -> dict[str, Any]:
    """校验部署清单、配置哈希、单 SQLite 账本完整性/审计链与主密钥指纹。"""
    root = Path(deployment_root).resolve()
    manifest = _read_json(root / "deployment.json")
    checks: dict[str, Any] = {}
    ledger_path = root / manifest["ledgerPath"]
    if ledger_path.exists():
        try:
            db = verify_database(ledger_path)
            checks["ledger"] = {
                "ok": bool(db["ok"]),
                "integrity": db["integrity"],
                "tableCount": db["tableCount"],
                "migrationCount": db["migrationCount"],
                "path": str(ledger_path),
            }
        except Exception as exc:  # noqa: BLE001
            checks["ledger"] = {"ok": False, "error": str(exc), "path": str(ledger_path)}
    else:
        checks["ledger"] = {"ok": False, "error": "ledger missing", "path": str(ledger_path)}

    audit_ok = False
    audit_error = None
    if ledger_path.exists():
        try:
            import sqlite3

            conn = sqlite3.connect(f"file:{ledger_path}?mode=ro", uri=True)
            conn.row_factory = sqlite3.Row
            try:
                audit_ok, errors = verify_audit_chain(conn)
                audit_error = None if audit_ok else "; ".join(str(e) for e in errors[:3])
            finally:
                conn.close()
        except Exception as exc:  # noqa: BLE001
            audit_error = str(exc)
    checks["auditChain"] = {"ok": audit_ok, "error": audit_error}

    site_errors: list[str] = []
    for factory in manifest.get("factories", []):
        for site in factory.get("sites", []):
            path = root / site["configPath"]
            if not path.exists():
                site_errors.append(f"missing:{site['configPath']}")
                continue
            data = json.loads(path.read_text(encoding="utf-8"))
            actual = hashlib.sha256(
                json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
            ).hexdigest()
            if actual != site.get("configSha256"):
                site_errors.append(f"sha256:{site['configPath']}")
    checks["siteConfigs"] = {"ok": not site_errors, "siteCount": len(manifest.get("sites", [])), "errors": site_errors}

    key_path = root / manifest["masterKeyFile"]
    key_ok = False
    key_error = None
    if not key_path.exists():
        key_error = "master key missing"
    else:
        try:
            _raw, fingerprint = load_master_key(key_path)
            key_ok = fingerprint == manifest.get("masterKeyFingerprint")
            if not key_ok:
                key_error = "master key fingerprint mismatch"
        except CredentialError as exc:
            key_error = f"{exc.code}: {exc.message}"
    checks["masterKey"] = {"ok": key_ok, "path": str(key_path), "error": key_error}

    ledger_files = sorted(p.name for p in (root / manifest["runtimeDir"]).glob("*_ledger.db"))
    expected_name = Path(manifest["ledgerPath"]).name
    checks["singleSqliteInstance"] = {
        "ok": ledger_files == [expected_name],
        "ledgerFiles": ledger_files,
        "declaredLedger": expected_name,
    }
    applied = 0
    try:
        if ledger_path.exists():
            applied = verify_database(ledger_path)["migrationCount"]
    except Exception:  # noqa: BLE001
        applied = 0
    latest_expected = max(m.version for m in MIGRATIONS)
    checks["schemaMigrations"] = {
        "ok": applied >= latest_expected or (checks["ledger"].get("migrationCount", 0) >= latest_expected),
        "appliedCount": applied,
        "latestExpected": latest_expected,
    }
    overall = all(bool(item.get("ok")) for item in checks.values())
    return {
        "ok": overall,
        "deploymentId": manifest.get("deploymentId"),
        "customerId": manifest.get("customerId"),
        "deploymentName": manifest.get("deploymentName"),
        "packageVersion": manifest.get("packageVersion"),
        "activeSite": manifest.get("activeSite"),
        "siteCount": len(manifest.get("sites", [])),
        "factoryCount": len(manifest.get("factories", [])),
        "installCount": manifest.get("installCount"),
        "upgradeCount": manifest.get("upgradeCount"),
        "checks": checks,
    }


def upgrade_deployment(
    profile_path: Path | str,
    deployment_root: Path | str,
    *,
    package_version: str,
    actor: str = "platform-admin",
) -> dict[str, Any]:
    """安装包升级：拒绝降级，同版本幂等，升级前自动备份并执行迁移。"""
    new_version = _parse_version(package_version)
    profile = load_deployment_profile(profile_path)
    root = Path(deployment_root).resolve()
    manifest = _read_json(root / "deployment.json")
    if manifest.get("deploymentId") != profile["deploymentId"] or manifest.get("customerId") != profile["customerId"]:
        raise DeploymentError("E_DEPLOYMENT_IDENTITY_CONFLICT", "升级配置与已部署实例身份不一致", status_code=409)
    old_version_raw = str(manifest.get("packageVersion") or "0.0.0")
    old_version = _parse_version(old_version_raw)
    if new_version < old_version:
        raise DeploymentError(
            "E_DEPLOYMENT_DOWNGRADE",
            f"禁止降级部署：当前 {old_version_raw}，目标 {package_version}",
            status_code=409,
        )
    if new_version == old_version:
        verification = verify_deployment(root)
        append_structured_log(
            root / "runtime", "deployment_upgrade", status="UP_TO_DATE",
            deploymentId=manifest.get("deploymentId"), customerId=manifest.get("customerId"),
            packageVersion=old_version_raw, actor=actor,
        )
        return {
            "status": "UP_TO_DATE",
            "changed": False,
            "deploymentRoot": str(root),
            "deploymentId": manifest.get("deploymentId"),
            "customerId": manifest.get("customerId"),
            "packageVersion": old_version_raw,
            "activeSite": manifest.get("activeSite"),
            "upgradeCount": manifest.get("upgradeCount", 0),
            "verification": verification,
        }

    ledger_path = root / manifest["ledgerPath"]
    if not ledger_path.exists():
        raise DeploymentError("E_DEPLOYMENT_LEDGER_MISSING", f"部署账本不存在：{ledger_path}")
    backup_dir = root / "backups" / "upgrades" / utc_now().replace(":", "").replace("-", "")
    backup = backup_database(ledger_path, backup_dir, label="pre-upgrade")
    new_manifest = _profile_to_manifest(profile, root, package_version, master_key_fingerprint=manifest["masterKeyFingerprint"])
    new_manifest.update({
        "installedAt": manifest.get("installedAt"),
        "updatedAt": utc_now(),
        "installCount": manifest.get("installCount", 1),
        "upgradeCount": int(manifest.get("upgradeCount", 0)) + 1,
        "lastUpgradeBackup": backup["backupPath"],
        "activeSite": manifest.get("activeSite"),
    })
    _materialize_site_configs(profile, root)
    # 重新打开账本触发统一迁移入口（失败会抛出，保留升级前备份）
    store = UnifiedLedgerStore(ledger_path)
    applied_after = [int(r[0]) for r in store.conn.execute(
        "SELECT version FROM schema_migrations ORDER BY version"
    ).fetchall()]
    store.close()
    service = _service_for_manifest(root, new_manifest, actor=actor)
    try:
        _deployment_audit(service, "UPGRADE_DEPLOYMENT", actor=actor, after_state={
            "deploymentId": new_manifest["deploymentId"],
            "fromVersion": old_version_raw,
            "toVersion": package_version,
            "backupPath": backup["backupPath"],
            "migrationCount": len(applied_after),
            "activeSite": new_manifest["activeSite"],
        })
        runtime_dir = root / new_manifest["runtimeDir"]
    finally:
        service.close()
    _write_json_atomic(root / "deployment.json", new_manifest)
    append_structured_log(
        runtime_dir, "deployment_upgrade", status="UPGRADED",
        deploymentId=new_manifest["deploymentId"], customerId=new_manifest["customerId"],
        fromVersion=old_version_raw, toVersion=package_version, backupPath=backup["backupPath"], actor=actor,
    )
    verification = verify_deployment(root)
    return {
        "status": "UPGRADED",
        "changed": True,
        "deploymentRoot": str(root),
        "deploymentId": new_manifest["deploymentId"],
        "customerId": new_manifest["customerId"],
        "fromVersion": old_version_raw,
        "toVersion": package_version,
        "packageVersion": package_version,
        "upgradeCount": new_manifest["upgradeCount"],
        "backupPath": backup["backupPath"],
        "migrationCount": len(applied_after),
        "activeSite": new_manifest["activeSite"],
        "verification": verification,
    }


def activate_deployment_site(
    deployment_root: Path | str,
    factory_id: str,
    site_id: str,
    *,
    actor: str = "platform-admin",
) -> dict[str, Any]:
    """切换部署内活动工厂/站点，复用同一 SQLite 账本并记录审计。"""
    root = Path(deployment_root).resolve()
    manifest = _read_json(root / "deployment.json")
    site = _find_site(manifest, factory_id, site_id)
    cfg = _read_json(root / site["configPath"])
    previous_site = manifest.get("activeSite")
    service = ControlPlaneService(runtime_dir=root / manifest["runtimeDir"], initial_env=manifest.get("runtimeEnvironment", "test"))
    try:
        summary = service.activate_site_config(
            cfg,
            deployment_context={
                "deploymentId": manifest["deploymentId"],
                "customerId": manifest["customerId"],
                "packageVersion": manifest.get("packageVersion"),
                "factoryId": site["factoryId"],
                "siteId": site["siteId"],
                "factoryName": site["factoryName"],
                "siteName": site["siteName"],
                "actor": actor,
            },
        )
        health_status = service.health_report()["status"]
    finally:
        service.close()
    manifest["activeSite"] = {"factoryId": site["factoryId"], "siteId": site["siteId"]}
    manifest["updatedAt"] = utc_now()
    _write_json_atomic(root / "deployment.json", manifest)
    append_structured_log(
        root / manifest["runtimeDir"], "deployment_site_activated",
        deploymentId=manifest["deploymentId"], fromSite=previous_site,
        toSite=manifest["activeSite"], actor=actor, healthStatus=health_status,
    )
    return {
        "status": "ACTIVATED",
        "deploymentId": manifest["deploymentId"],
        "customerId": manifest["customerId"],
        "previousSite": previous_site,
        "activeSite": manifest["activeSite"],
        "site": summary,
        "ledgerPath": summary["ledgerPath"],
        "healthStatus": health_status,
    }


def backup_deployment(
    deployment_root: Path | str,
    *,
    label: str = "manual",
    actor: str = "platform-admin",
) -> dict[str, Any]:
    """部署级备份：SQLite 在线备份 + 清单与活动配置副本（不含主密钥）。"""
    root = Path(deployment_root).resolve()
    manifest = _read_json(root / "deployment.json")
    ledger_path = root / manifest["ledgerPath"]
    if not ledger_path.exists():
        raise DeploymentError("E_DEPLOYMENT_LEDGER_MISSING", f"部署账本不存在：{ledger_path}")
    safe_label = re.sub(r"[^A-Za-z0-9_-]", "-", label or "manual")[:32] or "manual"
    stamp = utc_now().replace("-", "").replace(":", "")
    backup_id = f"bkp-{stamp}-{uuid.uuid4().hex[:6]}"
    backup_dir = root / "backups" / "ledger" / backup_id
    backup_dir.mkdir(parents=True, exist_ok=False)
    # 将备份动作写入审计后立即制作账本快照，使备份自身包含备份审计事件
    try:
        service = _service_for_manifest(root, manifest, actor=actor)
        try:
            _deployment_audit(service, "BACKUP_DEPLOYMENT", actor=actor, after_state={
                "backupId": backup_id,
                "label": safe_label,
                "deploymentId": manifest["deploymentId"],
                "packageVersion": manifest.get("packageVersion"),
            })
        finally:
            service.close()
    except DeploymentError:
        raise
    created = backup_database(ledger_path, backup_dir, label=safe_label)
    src_ledger = Path(created["backupPath"])
    ledger_copy = backup_dir / "ledger.sqlite"
    os.replace(src_ledger, ledger_copy)
    shutil.copyfile(root / "deployment.json", backup_dir / "deployment.json")
    active_cfg_src = root / manifest["runtimeDir"] / f"{manifest.get('runtimeEnvironment', 'test')}_active_config.json"
    active_copy = backup_dir / "active-config.json"
    if active_cfg_src.exists():
        shutil.copyfile(active_cfg_src, active_copy)
    site_configs_src = root / "site_configs"
    if site_configs_src.exists():
        shutil.copytree(site_configs_src, backup_dir / "site_configs", dirs_exist_ok=True)
    meta = {
        "schemaVersion": BACKUP_META_SCHEMA,
        "backupId": backup_id,
        "label": safe_label,
        "createdAt": utc_now(),
        "deploymentId": manifest["deploymentId"],
        "customerId": manifest["customerId"],
        "packageVersion": manifest.get("packageVersion"),
        "ledgerFile": "ledger.sqlite",
        "manifestFile": "deployment.json",
        "activeConfigFile": "active-config.json" if active_copy.exists() else None,
        "siteConfigsIncluded": bool(site_configs_src.exists()),
        "masterKeyFingerprint": manifest.get("masterKeyFingerprint"),
        "integrity": created["integrity"],
        "tableCount": created["tableCount"],
        "migrationCount": created["migrationCount"],
        "sizeBytes": ledger_copy.stat().st_size,
        "masterKeyIncluded": False,
    }
    _write_json_atomic(backup_dir / "backup-meta.json", meta)
    append_structured_log(
        root / manifest["runtimeDir"], "deployment_backup",
        deploymentId=manifest["deploymentId"], backupId=backup_id,
        integrity=created["integrity"], sizeBytes=ledger_copy.stat().st_size, actor=actor,
    )
    return {
        "status": "BACKED_UP",
        "changed": True,
        "backupId": backup_id,
        "backupDir": str(backup_dir),
        "createdAt": meta["createdAt"],
        "deploymentId": manifest["deploymentId"],
        "customerId": manifest["customerId"],
        "packageVersion": manifest.get("packageVersion"),
        "ledgerBackupPath": str(ledger_copy),
        "integrity": created["integrity"],
        "tableCount": created["tableCount"],
        "migrationCount": created["migrationCount"],
        "sizeBytes": meta["sizeBytes"],
        "masterKeyIncluded": False,
    }


def restore_deployment(
    backup_path: Path | str,
    deployment_root: Path | str,
    *,
    master_key_file: Path | str | None = None,
    actor: str = "platform-admin",
) -> dict[str, Any]:
    """校验备份并恢复到目标部署根，随后验证健康与可用状态。"""
    source = Path(backup_path).resolve()
    backup_dir = source.parent if source.is_file() else source
    meta = _read_json(backup_dir / "backup-meta.json")
    if meta.get("schemaVersion") != BACKUP_META_SCHEMA:
        raise DeploymentError("E_DEPLOYMENT_BACKUP_INVALID", "备份元数据版本不受支持")
    backup_ledger = backup_dir / meta["ledgerFile"]
    if not backup_ledger.exists():
        raise DeploymentError("E_DEPLOYMENT_BACKUP_CORRUPT", f"备份账本文件不存在：{backup_ledger}")
    try:
        pre_check = verify_database(backup_ledger)
    except Exception as exc:  # noqa: BLE001
        raise DeploymentError("E_DEPLOYMENT_BACKUP_CORRUPT", f"备份账本无法读取或已损坏：{exc}") from exc
    if not pre_check["ok"]:
        raise DeploymentError("E_DEPLOYMENT_BACKUP_CORRUPT", f"备份账本完整性校验失败：{pre_check['integrity']}")
    manifest = _read_json(backup_dir / meta["manifestFile"])
    if manifest.get("deploymentId") != meta.get("deploymentId") or manifest.get("customerId") != meta.get("customerId"):
        raise DeploymentError("E_DEPLOYMENT_BACKUP_IDENTITY_MISMATCH", "备份元数据与部署清单身份不一致")
    root = Path(deployment_root).resolve()
    manifest_path = root / "deployment.json"
    if manifest_path.exists():
        existing = _read_json(manifest_path)
        if existing.get("deploymentId") != manifest["deploymentId"] or existing.get("customerId") != manifest["customerId"]:
            raise DeploymentError(
                "E_DEPLOYMENT_IDENTITY_CONFLICT",
                "目标部署目录已属于其他客户或部署实例，禁止恢复混用",
                status_code=409,
            )
    root.mkdir(parents=True, exist_ok=True)
    # 先校验主密钥与指纹，再改动目标账本/配置，避免失败恢复留下半成品
    target_key = root / manifest["masterKeyFile"]
    copy_key_from: Path | None = None
    if not target_key.exists():
        if not master_key_file:
            raise DeploymentError(
                "E_DEPLOYMENT_MASTER_KEY_REQUIRED",
                "目标环境缺少部署主密钥；恢复含加密凭据的备份必须通过 --master-key-file 提供原主密钥",
                status_code=409,
            )
        source_key = Path(master_key_file)
        if not source_key.exists():
            raise DeploymentError(
                "E_DEPLOYMENT_MASTER_KEY_REQUIRED",
                f"指定的主密钥文件不存在：{source_key}",
                status_code=409,
            )
        try:
            _raw, fingerprint = load_master_key(source_key)
        except CredentialError as exc:
            raise DeploymentError(exc.code, exc.message, status_code=exc.status_code) from exc
        if fingerprint != manifest.get("masterKeyFingerprint"):
            raise DeploymentError(
                "E_DEPLOYMENT_MASTER_KEY_MISMATCH",
                "目标主密钥与备份清单记录的主密钥指纹不一致，恢复后将无法解密凭据",
                status_code=409,
            )
        copy_key_from = source_key
    else:
        try:
            _raw, fingerprint = load_master_key(target_key)
        except CredentialError as exc:
            raise DeploymentError(exc.code, exc.message, status_code=exc.status_code) from exc
        if fingerprint != manifest.get("masterKeyFingerprint"):
            raise DeploymentError(
                "E_DEPLOYMENT_MASTER_KEY_MISMATCH",
                "目标主密钥与备份清单记录的主密钥指纹不一致，恢复后将无法解密凭据",
                status_code=409,
            )
    target_ledger = root / manifest["ledgerPath"]
    restore_result = restore_database(backup_ledger, target_ledger)
    target_active = root / manifest["runtimeDir"] / f"{manifest.get('runtimeEnvironment', 'test')}_active_config.json"
    if meta.get("activeConfigFile") and (backup_dir / meta["activeConfigFile"]).exists():
        target_active.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(backup_dir / meta["activeConfigFile"], target_active)
    if meta.get("siteConfigsIncluded") and (backup_dir / "site_configs").exists():
        shutil.copytree(backup_dir / "site_configs", root / "site_configs", dirs_exist_ok=True)
    if copy_key_from is not None:
        target_key.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(copy_key_from, target_key)
        try:
            os.chmod(target_key, 0o600)
        except OSError:
            pass
    _write_json_atomic(manifest_path, manifest)
    verification = verify_deployment(root)
    service = _service_for_manifest(root, manifest, actor=actor)
    try:
        health = service.health_report()
    finally:
        service.close()
    append_structured_log(
        root / manifest["runtimeDir"], "deployment_restore",
        deploymentId=manifest["deploymentId"], backupId=meta.get("backupId"),
        integrity=restore_result["integrity"], healthStatus=health["status"], actor=actor,
    )
    return {
        "status": "RESTORED",
        "restored": True,
        "deploymentRoot": str(root),
        "deploymentId": manifest["deploymentId"],
        "customerId": manifest["customerId"],
        "packageVersion": manifest.get("packageVersion"),
        "backupId": meta.get("backupId"),
        "activeSite": manifest.get("activeSite"),
        "ledgerPath": str(target_ledger),
        "integrity": restore_result["integrity"],
        "tableCount": restore_result["tableCount"],
        "migrationCount": restore_result["migrationCount"],
        "healthStatus": health["status"],
        "verification": verification,
    }


def deployment_overview(deployment_root: Path | str) -> dict[str, Any]:
    root = Path(deployment_root).resolve()
    manifest = _read_json(root / "deployment.json")
    return {
        "deploymentId": manifest.get("deploymentId"),
        "customerId": manifest.get("customerId"),
        "deploymentName": manifest.get("deploymentName"),
        "packageVersion": manifest.get("packageVersion"),
        "storage": manifest.get("storage"),
        "activeSite": manifest.get("activeSite"),
        "factories": manifest.get("factories"),
        "sites": manifest.get("sites"),
        "ledgerPath": str(root / manifest["ledgerPath"]),
        "masterKeyFingerprint": manifest.get("masterKeyFingerprint"),
        "installCount": manifest.get("installCount"),
        "upgradeCount": manifest.get("upgradeCount"),
        "installedAt": manifest.get("installedAt"),
        "updatedAt": manifest.get("updatedAt"),
        "verification": verify_deployment(root),
    }


def open_deployment_service(
    deployment_root: Path | str,
    *,
    factory_id: str | None = None,
    site_id: str | None = None,
    actor: str = "platform-admin",
) -> ControlPlaneService:
    """打开部署的运行服务；指定 factory/site 时先校验并切换活动站点。"""
    root = Path(deployment_root).resolve()
    manifest = _read_json(root / "deployment.json")
    if factory_id or site_id:
        if not factory_id or not site_id:
            raise DeploymentError("E_DEPLOYMENT_PROFILE_INVALID", "切换站点必须同时提供 factoryId 与 siteId")
        activate_deployment_site(root, factory_id, site_id, actor=actor)
        manifest = _read_json(root / "deployment.json")
    return _service_for_manifest(root, manifest, actor=actor)