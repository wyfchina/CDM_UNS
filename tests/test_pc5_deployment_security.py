"""PC-5 独立部署安全与运维基线测试。

覆盖：
1. 干净部署根安装、重复安装幂等、升级、重复升级幂等、降级保护、身份冲突；
2. 同一 SQLite 单实例账本内多工厂/站点切换与配置隔离；
3. 连接器凭据加密落库、轮换、吊销、过期、主密钥缺失与密文被篡改；
4. 闭环仅通过凭据引用解析 API Key，凭据缺失/过期/吊销/外部拒绝时 fail closed；
5. 角色矩阵扩展、HTTP 越权拒绝、健康检查、结构化日志敏感字段打码；
6. 部署级备份与恢复演练（同根恢复 + 干净根恢复），恢复后数据和凭据可用；
7. `scripts/deploy.py` 命令行安装/状态/校验冒烟。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys

import pytest
from fastapi.testclient import TestClient

from control_plane.app import create_app
from ledger.audit import verify_audit_chain, write_audit_record
from control_plane.authorization import is_action_allowed
from control_plane.closed_loop import ClosedLoopService
from control_plane.credentials import (
    MASTER_KEY_ENV,
    MASTER_KEY_FILE_ENV,
    CredentialError,
    generate_master_key,
)
from control_plane.deployment import (
    DeploymentError,
    activate_deployment_site,
    backup_deployment,
    deployment_overview,
    install_deployment,
    load_deployment_profile,
    open_deployment_service,
    restore_deployment,
    upgrade_deployment,
    verify_deployment,
)
from control_plane.service import ControlPlaneService
from simulator.app import SimulatorSettings, create_simulator_app

ROOT_DIR = Path(__file__).resolve().parents[1]
PROFILE_PATH = ROOT_DIR / "profiles" / "deployment" / "customer-a-deployment.example.json"


def _audit_ok(service: ControlPlaneService) -> bool:
    ok, _errors = verify_audit_chain(service.ledger.conn)
    return ok


def _insert_object(service: ControlPlaneService, object_id: str = "wo::pc5-marker-001") -> None:
    service.ledger.conn.execute(
        """
        INSERT INTO cdm_objects (
            kind, id, revision, data_origin, authority_status, temporal_group,
            source_system, source_record_id, occurred_at, received_at, recorded_at, payload_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        ("WorkOrder", object_id, "1", "synthetic_demo", "candidate_not_approved", "historical_current_state",
         "pc5-test", object_id, "2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z",
         json.dumps({"id": object_id})),
    )
    service.ledger.conn.commit()


def _object_count(service: ControlPlaneService, object_id: str = "wo::pc5-marker-001") -> int:
    row = service.ledger.conn.execute(
        "SELECT COUNT(*) AS n FROM cdm_objects WHERE id = ?", (object_id,)
    ).fetchone()
    return int(row["n"])


def _expected_simulator_client() -> TestClient:
    sim = create_simulator_app(settings=SimulatorSettings(
        api_keys=["sim-dev-key"], expired_keys=["expired-key"], mqtt_enabled=False,
    ))
    return TestClient(sim)


def _integration_call_count(service: ControlPlaneService) -> int:
    return int(service.ledger.conn.execute("SELECT COUNT(*) FROM integration_calls").fetchone()[0])


def _runtime(app):
    return Path(app.state.service.runtime_dir)


def test_pc5_clean_install_repeat_install_upgrade_and_downgrade_guard(tmp_path):
    root = tmp_path / "deployment"
    first = install_deployment(PROFILE_PATH, root, package_version="0.2.0")
    assert first["status"] == "INSTALLED" and first["changed"] is True
    assert first["deploymentId"] == "customer-a-local-01"
    assert first["packageVersion"] == "0.2.0"
    assert first["activeSite"]["factoryId"] == "factory-a" and first["activeSite"]["siteId"] == "site-x"
    assert first["siteCount"] == 2 and first["factoryCount"] == 2
    assert first["verification"]["ok"] is True
    assert (root / "deployment.json").exists()
    assert (root / "security" / "master.key").exists()
    assert (root / "site_configs" / "factory-a" / "site-x" / "config.json").exists()
    assert (root / "site_configs" / "factory-demo" / "site-alpha" / "config.json").exists()
    runtime_dbs = list((root / "runtime").glob("*_ledger.db"))
    assert [p.name for p in runtime_dbs] == ["test_ledger.db"]

    svc = open_deployment_service(root)
    assert svc.deployment_context["deploymentId"] == "customer-a-local-01"
    assert svc.site_config["enterprise"] == "factory-a" and svc.site_config["site"] == "site-x"
    _insert_object(svc)
    svc.credentials.store_credential(
        credential_id="sim-cred", connector_id="simulator", secret={"apiKey": "sim-dev-key"},
        system_kind="MES", credential_type="api_key", label="simulator", actor="platform-admin",
    )
    assert _object_count(svc) == 1
    assert svc.credentials.resolve_credential("sim-cred")["apiKey"] == "sim-dev-key"

    # 重复安装同版本：不做数据修改，返回 ALREADY_INSTALLED
    again = install_deployment(PROFILE_PATH, root, package_version="0.2.0")
    assert again["status"] == "ALREADY_INSTALLED" and again["changed"] is False
    assert again["installCount"] == 1
    assert again["verification"]["ok"] is True
    svc = open_deployment_service(root)
    assert _object_count(svc) == 1
    assert svc.credentials.resolve_credential("sim-cred")["apiKey"] == "sim-dev-key"

    # 同版本升级为 no-op
    noop = upgrade_deployment(PROFILE_PATH, root, package_version="0.2.0")
    assert noop["status"] == "UP_TO_DATE" and noop["changed"] is False
    assert noop["upgradeCount"] == 0

    # 升级：先备份，再迁移/激活，数据与凭据保留
    upgraded = upgrade_deployment(PROFILE_PATH, root, package_version="0.3.0")
    assert upgraded["status"] == "UPGRADED" and upgraded["changed"] is True
    assert upgraded["fromVersion"] == "0.2.0" and upgraded["toVersion"] == "0.3.0"
    assert upgraded["upgradeCount"] == 1
    assert upgraded["migrationCount"] == 8
    assert upgraded["verification"]["ok"] is True
    assert Path(upgraded["backupPath"]).exists() and Path(upgraded["backupPath"]).is_file()
    svc = open_deployment_service(root)
    assert _audit_ok(svc) is True
    assert _object_count(svc) == 1
    assert svc.credentials.resolve_credential("sim-cred")["apiKey"] == "sim-dev-key"
    actions = [row["action"] for row in svc.ledger.conn.execute("SELECT action FROM audit_log ORDER BY rowid").fetchall()]
    assert "UPGRADE_DEPLOYMENT" in actions

    # 重复升级同版本：幂等
    repeat = upgrade_deployment(PROFILE_PATH, root, package_version="0.3.0")
    assert repeat["status"] == "UP_TO_DATE" and repeat["changed"] is False
    assert repeat["upgradeCount"] == 1
    assert deployment_overview(root)["packageVersion"] == "0.3.0"

    # 降级拒绝
    with pytest.raises(DeploymentError) as exc_info:
        upgrade_deployment(PROFILE_PATH, root, package_version="0.2.9")
    assert exc_info.value.code == "E_DEPLOYMENT_DOWNGRADE"
    assert deployment_overview(root)["packageVersion"] == "0.3.0"
    svc = open_deployment_service(root)
    assert _object_count(svc) == 1
    assert svc.credentials.resolve_credential("sim-cred")["apiKey"] == "sim-dev-key"

    # 身份冲突拒绝（不同 deploymentId 安装到已有根）
    conflicting = json.loads(PROFILE_PATH.read_text(encoding="utf-8"))
    conflicting["deploymentId"] = "customer-b-local-01"
    conflict_path = tmp_path / "conflict-profile.json"
    conflict_path.write_text(json.dumps(conflicting, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(DeploymentError) as exc_info:
        install_deployment(conflict_path, root, package_version="0.3.0")
    assert exc_info.value.code == "E_DEPLOYMENT_IDENTITY_CONFLICT"


def test_pc5_site_switch_uses_single_sqlite_ledger_and_profile_validation(tmp_path):
    root = tmp_path / "deployment"
    install_deployment(PROFILE_PATH, root, package_version="0.2.0")
    svc = open_deployment_service(root)
    ledger_path = str(svc.ledger.db_path)
    _insert_object(svc, "wo::pc5-site-a-001")

    switched = activate_deployment_site(root, "factory-demo", "site-alpha", actor="platform-admin")
    assert switched["previousSite"]["factoryId"] == "factory-a"
    assert switched["activeSite"] == {"factoryId": "factory-demo", "siteId": "site-alpha"}
    assert switched["ledgerPath"] == ledger_path
    assert switched["healthStatus"] == "ok"

    svc2 = open_deployment_service(root)
    assert svc2.site_config["enterprise"] == "factory-demo" and svc2.site_config["site"] == "site-alpha"
    assert str(svc2.ledger.db_path) == ledger_path
    assert _object_count(svc2, "wo::pc5-site-a-001") == 1
    _insert_object(svc2, "wo::pc5-site-b-001")
    write_audit_record(
        svc2.ledger.conn, tx_id="tx-pc5-site-probe", action="PC5_SITE_PROBE", actor="platform-admin",
        target_kind="DeploymentSite", target_id="factory-demo:site-alpha", target_revision="1",
        before_state=None, after_state={"probe": True}, recorded_at="2026-01-01T00:00:00Z",
    )
    svc2.ledger.conn.commit()
    assert _audit_ok(svc2) is True

    switched_back = activate_deployment_site(root, "factory-a", "site-x")
    assert switched_back["activeSite"] == {"factoryId": "factory-a", "siteId": "site-x"}
    svc3 = open_deployment_service(root)
    assert svc3.site_config["enterprise"] == "factory-a" and svc3.site_config["site"] == "site-x"
    assert _object_count(svc3, "wo::pc5-site-a-001") == 1
    assert _object_count(svc3, "wo::pc5-site-b-001") == 1
    assert [p.name for p in (root / "runtime").glob("*_ledger.db")] == ["test_ledger.db"]
    overview = deployment_overview(root)
    assert len(overview["factories"]) == 2 and len(overview["sites"]) == 2
    assert overview["verification"]["ok"] is True

    with pytest.raises(DeploymentError) as exc_info:
        activate_deployment_site(root, "factory-a", "site-missing")
    assert exc_info.value.code == "E_DEPLOYMENT_SITE_NOT_FOUND"

    # profile 校验：存储必须 SQLite 单实例；站点配置身份必须匹配
    base = json.loads(PROFILE_PATH.read_text(encoding="utf-8"))
    base["storage"]["singleInstance"] = False
    bad_storage = tmp_path / "bad-storage.json"
    bad_storage.write_text(json.dumps(base, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(DeploymentError) as exc_info:
        load_deployment_profile(bad_storage)
    assert exc_info.value.code == "E_DEPLOYMENT_STORAGE_UNSUPPORTED"

    base = json.loads(PROFILE_PATH.read_text(encoding="utf-8"))
    base["factories"][0]["sites"][0]["siteId"] = "site-wrong"
    base["defaultFactoryId"] = "factory-a"
    base["defaultSiteId"] = "site-wrong"
    bad_site = tmp_path / "bad-site.json"
    bad_site.write_text(json.dumps(base, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(DeploymentError) as exc_info:
        load_deployment_profile(bad_site)
    assert exc_info.value.code == "E_DEPLOYMENT_SITE_CONFIG_MISMATCH"


def test_pc5_credential_vault_encryption_lifecycle_and_no_plaintext_leak(tmp_path, monkeypatch):
    runtime = tmp_path / "runtime"
    svc = ControlPlaneService(runtime_dir=runtime)
    key_path = runtime / "security" / "master.key"
    generated = generate_master_key(key_path)
    assert generated["generated"] is True and key_path.exists()
    assert key_path.stat().st_size >= 32
    if os.name != "nt":
        assert oct(key_path.stat().st_mode & 0o777) == "0o600"

    secret = "plain-secret-abc-987"
    meta = svc.credentials.store_credential(
        credential_id="sim-cred", connector_id="simulator", secret={"apiKey": secret},
        system_kind="MES", credential_type="api_key", label="sim", actor="platform-admin",
    )
    assert meta["status"] == "ACTIVE" and meta["credentialId"] == "sim-cred"
    assert "secret" not in meta and secret not in json.dumps(meta)
    listed = svc.credentials.list_credentials()
    assert len(listed) == 1 and secret not in json.dumps(listed)
    assert "ciphertext" not in listed[0]

    row = svc.ledger.conn.execute("SELECT ciphertext FROM connector_credentials WHERE credential_id='sim-cred'").fetchone()
    assert secret not in row["ciphertext"]
    assert row["ciphertext"].startswith("v1$")
    assert svc.credentials.resolve_credential("sim-cred")["apiKey"] == secret

    rotated = svc.credentials.store_credential(
        credential_id="sim-cred", connector_id="simulator", secret={"apiKey": "rotated-secret-456"},
        system_kind="MES", credential_type="api_key", label="sim", actor="platform-admin", rotate=True,
    )
    assert rotated["rotated"] is True and rotated["status"] == "ACTIVE"
    assert svc.credentials.resolve_credential("sim-cred")["apiKey"] == "rotated-secret-456"
    row2 = svc.ledger.conn.execute("SELECT ciphertext FROM connector_credentials WHERE credential_id='sim-cred'").fetchone()
    assert row2["ciphertext"] != row["ciphertext"]
    audit_actions = [r["action"] for r in svc.ledger.conn.execute("SELECT action FROM audit_log ORDER BY rowid").fetchall()]
    assert "STORE_CREDENTIAL" in audit_actions and "ROTATE_CREDENTIAL" in audit_actions

    # 明文不出现在数据库/WAL/SHM 与审计记录中
    for suffix in ("", "-wal", "-shm"):
        f = Path(str(svc.ledger.db_path) + suffix)
        if f.exists():
            blob = f.read_bytes()
            assert secret.encode() not in blob
            assert b"rotated-secret-456" not in blob
    audit_rows = svc.ledger.conn.execute("SELECT before_state_json, after_state_json FROM audit_log").fetchall()
    joined_audit = json.dumps([dict(r) for r in audit_rows], ensure_ascii=False)
    assert secret not in joined_audit and "rotated-secret-456" not in joined_audit

    svc.credentials.revoke_credential("sim-cred", actor="platform-admin", reason="pc5-test")
    assert svc.credentials.get_metadata("sim-cred")["status"] == "REVOKED"
    with pytest.raises(CredentialError) as exc_info:
        svc.credentials.resolve_credential("sim-cred")
    assert exc_info.value.code == "E_CREDENTIAL_REVOKED"
    with pytest.raises(CredentialError) as exc_info:
        svc.credentials.resolve_credential("")
    assert exc_info.value.code == "E_CREDENTIAL_MISSING"
    with pytest.raises(CredentialError) as exc_info:
        svc.credentials.resolve_credential("does-not-exist")
    assert exc_info.value.code == "E_CREDENTIAL_MISSING" and exc_info.value.status_code == 404

    svc.credentials.store_credential(
        credential_id="expired-cred", connector_id="simulator", secret={"apiKey": "expired-key"},
        system_kind="MES", credential_type="api_key", label="expired", actor="platform-admin",
        expires_at="2020-01-01T00:00:00Z",
    )
    with pytest.raises(CredentialError) as exc_info:
        svc.credentials.resolve_credential("expired-cred")
    assert exc_info.value.code == "E_CREDENTIAL_EXPIRED"

    svc.credentials.store_credential(
        credential_id="tamper-cred", connector_id="simulator", secret={"apiKey": "tamper-secret"},
        system_kind="MES", credential_type="api_key", label="tamper", actor="platform-admin",
    )
    svc.ledger.conn.execute(
        "UPDATE connector_credentials SET ciphertext = ? WHERE credential_id='tamper-cred'",
        ("v1$AAAA$BBBB$CCCC$DDDD",),
    )
    svc.ledger.conn.commit()
    with pytest.raises(CredentialError) as exc_info:
        svc.credentials.resolve_credential("tamper-cred")
    assert exc_info.value.code == "E_CREDENTIAL_DECRYPT_FAILED"

    # 连接器不匹配也拒绝
    with pytest.raises(CredentialError) as exc_info:
        svc.credentials.resolve_credential("expired-cred", connector_id="other-connector")
    assert exc_info.value.code == "E_CREDENTIAL_CONNECTOR_MISMATCH"

    # 主密钥缺失：明确 E_CREDENTIAL_MASTER_KEY_MISSING
    monkeypatch.delenv(MASTER_KEY_ENV, raising=False)
    monkeypatch.delenv(MASTER_KEY_FILE_ENV, raising=False)
    no_key_svc = ControlPlaneService(runtime_dir=tmp_path / "runtime-no-key")
    with pytest.raises(CredentialError) as exc_info:
        no_key_svc.credentials.store_credential(
            credential_id="x", connector_id="simulator", secret={"apiKey": "value"},
            system_kind="MES", credential_type="api_key", label="x", actor="platform-admin",
        )
    assert exc_info.value.code == "E_CREDENTIAL_MASTER_KEY_MISSING"

    # 错误主密钥：解密失败
    wrong_key = tmp_path / "wrong-master.key"
    generate_master_key(wrong_key)
    wrong_svc = ControlPlaneService(runtime_dir=runtime)
    wrong_svc.master_key_path = wrong_key
    with pytest.raises(CredentialError) as exc_info:
        wrong_svc.credentials.resolve_credential("tamper-cred")
    # tamper-cred 已损坏；用一枚新凭据测试错误密钥
    correct_svc = ControlPlaneService(runtime_dir=runtime)
    correct_svc.master_key_path = key_path
    correct_svc.credentials.store_credential(
        credential_id="good-cred", connector_id="simulator", secret={"apiKey": "good-secret"},
        system_kind="MES", credential_type="api_key", label="good", actor="platform-admin",
    )
    with pytest.raises(CredentialError) as exc_info:
        wrong_svc.credentials.resolve_credential("good-cred")
    assert exc_info.value.code == "E_CREDENTIAL_DECRYPT_FAILED"
    assert _audit_ok(svc) is True


def test_pc5_closed_loop_credential_ref_fail_closed_on_missing_expired_revoked_and_external_reject(tmp_path):
    runtime = tmp_path / "runtime"
    svc = ControlPlaneService(runtime_dir=runtime)
    generate_master_key(runtime / "security" / "master.key")
    sim = _expected_simulator_client()

    svc.credentials.store_credential(
        credential_id="sim-cred", connector_id="simulator", secret={"apiKey": "sim-dev-key"},
        system_kind="MES", credential_type="api_key", label="sim", actor="platform-admin",
        expires_at="2999-01-01T00:00:00Z",
    )
    loop = ClosedLoopService(svc, simulator_base_url="http://sim.test", simulator_client=sim, credential_ref="sim-cred")
    result = loop.run(idempotency_key="pc5-cred-ref-ok")
    assert result["status"] == "COMPLETED", result
    assert result["steps"][0]["stepName"] == "read_work_order"
    row = svc.ledger.conn.execute("SELECT COUNT(*) AS n FROM closed_loop_runs WHERE run_id=?", (result["runId"],)).fetchone()
    assert row["n"] == 1

    before_calls = _integration_call_count(svc)

    def _failed_run(credential_ref: str, key: str, expected_code: str, expected_step: str = "setup") -> dict:
        bad_loop = ClosedLoopService(svc, simulator_base_url="http://sim.test", simulator_client=sim,
                                     credential_ref=credential_ref)
        res = bad_loop.run(idempotency_key=key)
        assert res["status"] == "FAILED", res
        by_step = {s["stepName"]: s for s in res["steps"]}
        assert by_step[expected_step]["status"] == "FAILED"
        assert by_step[expected_step]["errorCode"] == expected_code
        return res

    _failed_run("unknown-cred", "pc5-cred-missing", "E_CREDENTIAL_MISSING")
    assert _integration_call_count(svc) == before_calls

    svc.credentials.store_credential(
        credential_id="expired-cred", connector_id="simulator", secret={"apiKey": "sim-dev-key"},
        system_kind="MES", credential_type="api_key", label="expired", actor="platform-admin",
        expires_at="2020-01-01T00:00:00Z",
    )
    _failed_run("expired-cred", "pc5-cred-expired", "E_CREDENTIAL_EXPIRED")
    assert _integration_call_count(svc) == before_calls

    svc.credentials.store_credential(
        credential_id="revoked-cred", connector_id="simulator", secret={"apiKey": "sim-dev-key"},
        system_kind="MES", credential_type="api_key", label="revoked", actor="platform-admin",
    )
    svc.credentials.revoke_credential("revoked-cred", actor="platform-admin")
    _failed_run("revoked-cred", "pc5-cred-revoked", "E_CREDENTIAL_REVOKED")
    assert _integration_call_count(svc) == before_calls

    svc.credentials.store_credential(
        credential_id="no-key-cred", connector_id="simulator", secret={"foo": "bar"},
        system_kind="MES", credential_type="api_key", label="nokey", actor="platform-admin",
    )
    _failed_run("no-key-cred", "pc5-cred-no-key-field", "E_CREDENTIAL_MISSING")
    assert _integration_call_count(svc) == before_calls

    # 外部模拟器明确拒绝过期 API Key：闭环读取步骤失败且不写入任何产品对象
    svc.credentials.store_credential(
        credential_id="external-expired", connector_id="simulator", secret={"apiKey": "expired-key"},
        system_kind="MES", credential_type="api_key", label="expired-key", actor="platform-admin",
    )
    product_before = svc.ledger.conn.execute(
        "SELECT COUNT(*) AS n FROM cdm_objects WHERE kind='ProductSN'"
    ).fetchone()["n"]
    _failed_run("external-expired", "pc5-cred-external-rejected", "E_AUTH_EXPIRED", expected_step="read_work_order")
    assert _integration_call_count(svc) == before_calls + 1
    product_rows = svc.ledger.conn.execute(
        "SELECT COUNT(*) AS n FROM cdm_objects WHERE kind='ProductSN'"
    ).fetchone()["n"]
    assert product_rows == product_before
    assert _audit_ok(svc) is True


def test_pc5_api_role_authorization_health_and_structured_logs(tmp_path):
    runtime = tmp_path / "runtime"
    app = create_app(runtime_dir=runtime)
    client = TestClient(app)
    admin = {"X-Actor-Id": "platform-1", "X-Actor-Role": "platform-admin"}
    auditor = {"X-Actor-Id": "audit-1", "X-Actor-Role": "auditor"}
    operator = {"X-Actor-Id": "op-1", "X-Actor-Role": "operator"}
    quality = {"X-Actor-Id": "qa-1", "X-Actor-Role": "quality-engineer"}
    equipment = {"X-Actor-Id": "eq-1", "X-Actor-Role": "equipment-engineer"}
    governance = {"X-Actor-Id": "gov-1", "X-Actor-Role": "governance-approver"}
    matrix = json.loads((ROOT_DIR / "profiles" / "authorization" / "role_action_matrix.json").read_text(encoding="utf-8"))
    role_ids = set(matrix["roles"].keys())
    assert role_ids >= {
        "operator", "quality-engineer", "equipment-engineer", "governance-approver", "auditor", "platform-admin",
    }
    assert is_action_allowed("platform-admin", "ManageCredentials") is True
    assert is_action_allowed("operator", "RunClosedLoop") is True
    assert is_action_allowed("operator", "ManageCredentials") is False
    assert is_action_allowed("auditor", "BackupLedger") is False
    assert is_action_allowed("auditor", "ViewSecurity") is True
    assert is_action_allowed("nobody", "ManageCredentials") is False

    health = client.get("/api/v1/health", headers={"X-Request-Id": "pc5-health-req"})
    assert health.status_code == 200
    assert health.headers.get("X-Request-Id") == "pc5-health-req"
    h = health.json()
    assert h["status"] == "ok" and h["version"] == "0.2.0" and h["auditChainValid"] is True
    assert h["checks"]["database"]["integrity"] == "ok" and h["checks"]["database"]["migrationCount"] == 8
    assert h["checks"]["storage"]["engine"] == "sqlite" and h["checks"]["storage"]["singleInstance"] is True
    assert h["checks"]["logs"]["ok"] is True
    assert client.get("/api/v1/health/live").json()["status"] == "ok"
    assert client.get("/api/v1/health/ready").status_code == 200

    # 未认证 / 角色越权均拒绝
    assert client.get("/api/v1/deployment/overview").status_code == 403
    assert client.get("/api/v1/deployment/overview", headers={"X-Actor-Id": "x", "X-Actor-Role": "intruder"}).json()["errorCode"] == "E_AUTH_ROLE_UNKNOWN"
    assert client.get("/api/v1/deployment/overview", headers=operator).status_code == 403
    assert client.get("/api/v1/deployment/overview", headers=auditor).status_code == 200
    assert client.get("/api/v1/deployment/overview", headers=admin).status_code == 200
    assert client.get("/api/v1/security/credentials", headers=operator).status_code == 403
    assert client.get("/api/v1/security/credentials", headers=auditor).status_code == 200
    assert client.get("/api/v1/security/credentials", headers=admin).status_code == 200

    secret_value = "pc5-api-secret-value-xyz"
    create_body = {
        "credentialId": "api-sim-cred", "connectorId": "simulator", "systemKind": "MES",
        "credentialType": "api_key", "label": "sim", "secret": {"apiKey": secret_value},
        "expiresAt": "2999-01-01T00:00:00Z",
    }
    assert client.post("/api/v1/security/credentials", json=create_body).status_code == 403
    assert client.post("/api/v1/security/credentials", json=create_body, headers=operator).status_code == 403
    assert client.post("/api/v1/security/credentials", json=create_body, headers=auditor).status_code == 403
    missing_key = client.post("/api/v1/security/credentials", json=create_body, headers=admin)
    assert missing_key.status_code == 503 and missing_key.json()["errorCode"] == "E_CREDENTIAL_MASTER_KEY_MISSING"
    generate_master_key(runtime / "security" / "master.key")
    created = client.post("/api/v1/security/credentials", json=create_body, headers=admin)
    assert created.status_code == 200, created.text
    assert secret_value not in created.text and "ciphertext" not in created.text
    listed = client.get("/api/v1/security/credentials", headers=auditor)
    assert listed.status_code == 200 and secret_value not in listed.text and "ciphertext" not in listed.text
    assert listed.json()["credentials"][0]["credentialId"] == "api-sim-cred"

    rotate_body = {"secret": {"apiKey": "pc5-rotated-secret-uvw"}}
    assert client.post("/api/v1/security/credentials/api-sim-cred/rotate", json=rotate_body, headers=operator).status_code == 403
    assert client.post("/api/v1/security/credentials/api-sim-cred/rotate", json=rotate_body, headers=auditor).status_code == 403
    rotated = client.post("/api/v1/security/credentials/api-sim-cred/rotate", json=rotate_body, headers=admin)
    assert rotated.status_code == 200, rotated.text
    assert "pc5-rotated-secret-uvw" not in rotated.text
    assert app.state.service.credentials.resolve_credential("api-sim-cred")["apiKey"] == "pc5-rotated-secret-uvw"
    assert client.post("/api/v1/security/credentials/api-sim-cred/revoke", json={"reason": "pc5"}, headers=auditor).status_code == 403
    revoked = client.post("/api/v1/security/credentials/api-sim-cred/revoke", json={"reason": "pc5"}, headers=admin)
    assert revoked.status_code == 200, revoked.text
    assert revoked.json()["status"] == "REVOKED"

    # 账本备份能力
    assert client.post("/api/v1/ops/ledger-backups", json={"label": "api-test"}, headers=operator).status_code == 403
    assert client.post("/api/v1/ops/ledger-backups", json={"label": "api-test"}, headers=auditor).status_code == 403
    backup = client.post("/api/v1/ops/ledger-backups", json={"label": "api-test"}, headers=admin)
    assert backup.status_code == 200, backup.text
    bj = backup.json()
    assert bj["integrity"] == "ok" and bj["migrationCount"] == 8 and Path(bj["backupPath"]).exists()
    actions = [r["action"] for r in app.state.service.ledger.conn.execute("SELECT action FROM audit_log ORDER BY rowid").fetchall()]
    assert "BACKUP_LEDGER" in actions and "BACKUP_DEPLOYMENT" not in actions

    # 闭环相关端点：角色矩阵扩展验证
    assert client.post("/api/v1/closed-loop/run", json={"idempotencyKey": "pc5-auth-run"}).status_code == 403
    assert client.post("/api/v1/closed-loop/run", json={"idempotencyKey": "pc5-auth-run"}, headers=quality).status_code == 403
    assert client.post("/api/v1/closed-loop/source-revisions", json={"workOrderId": "wo-x", "sourceVersion": "2", "payload": {}}, headers=operator).status_code == 403
    assert client.post("/api/v1/closed-loop/source-revisions", json={"workOrderId": "wo-x", "sourceVersion": "2", "payload": {}}, headers=governance).status_code == 404
    assert client.post("/api/v1/closed-loop/async-events", json={"envelope": {"type": "X"}}, headers=equipment).status_code == 403
    assert client.post("/api/v1/closed-loop/async-events", json={"envelope": {"type": "X"}}, headers=quality).status_code == 400

    logs_resp = client.get("/api/v1/ops/logs?limit=500", headers=auditor)
    assert logs_resp.status_code == 200
    entries = logs_resp.json()["logs"]
    assert entries and all({"timestamp", "level", "event", "service"} <= set(e) for e in entries)
    http_entries = [e for e in entries if e.get("event") == "http_request" and e.get("path") == "/api/v1/health"]
    assert http_entries and http_entries[-1]["requestId"] == "pc5-health-req"
    assert {"method", "statusCode", "durationMs", "environment"} <= set(http_entries[-1])
    request_ids = {e.get("requestId") for e in entries if e.get("event") == "http_request"}
    assert len(request_ids) >= 5
    assert any(e.get("actor") == "platform-1" and e.get("role") == "platform-admin" for e in entries)
    assert any(e.get("path") == "/api/v1/security/credentials" and e.get("statusCode") == 403 for e in entries)

    log_file = _runtime(app) / "logs" / "control_plane.jsonl"
    raw = log_file.read_text(encoding="utf-8")
    assert secret_value not in raw and "pc5-rotated-secret-uvw" not in raw
    for line in raw.splitlines():
        parsed = json.loads(line)
        assert parsed["event"] and parsed["level"] and parsed["service"]
    # 结构化日志敏感字段打码 API 验证
    from control_plane.observability import append_structured_log, read_structured_logs
    append_structured_log(_runtime(app), "security_probe", secret="should-not-leak", apiKey="also-hide", ok=True)
    probe = read_structured_logs(_runtime(app), limit=5)[-1]
    assert probe["secret"] == "***" and probe["apiKey"] == "***" and probe["ok"] is True
    assert "should-not-leak" not in log_file.read_text(encoding="utf-8")
    assert "also-hide" not in log_file.read_text(encoding="utf-8")

    final_health = client.get("/api/v1/health/ready")
    assert final_health.status_code == 200 and final_health.json()["checks"]["auditChain"]["ok"] is True
    assert _audit_ok(app.state.service) is True


def test_pc5_deployment_backup_restore_drill_same_and_clean_root(tmp_path):
    root = tmp_path / "deployment"
    install_deployment(PROFILE_PATH, root, package_version="0.2.0")
    svc = open_deployment_service(root)
    _insert_object(svc, "wo::pc5-drill-001")
    svc.credentials.store_credential(
        credential_id="drill-cred", connector_id="simulator", secret={"apiKey": "drill-secret-xyz"},
        system_kind="MES", credential_type="api_key", label="drill", actor="platform-admin",
    )
    assert _audit_ok(svc) is True

    backup = backup_deployment(root, label="drill", actor="platform-admin")
    assert backup["status"] == "BACKED_UP" and backup["changed"] is True
    assert backup["masterKeyIncluded"] is False
    assert backup["integrity"] == "ok" and backup["migrationCount"] == 8
    backup_dir = Path(backup["backupDir"])
    assert backup["ledgerBackupPath"].endswith("ledger.sqlite")
    assert (backup_dir / "backup-meta.json").exists()
    assert (backup_dir / "deployment.json").exists()
    assert (backup_dir / "site_configs" / "factory-a" / "site-x" / "config.json").exists()
    assert not (backup_dir / "master.key").exists()
    assert not (backup_dir / "security").exists()
    for f in backup_dir.rglob("*"):
        if f.is_file():
            assert b"drill-secret-xyz" not in f.read_bytes()
    assert b"drill-secret-xyz" not in (root / "runtime" / "test_ledger.db").read_bytes()

    # 备份后破坏原部署数据与凭据，再从备份恢复到同一根
    svc.ledger.conn.execute("DELETE FROM cdm_objects WHERE id='wo::pc5-drill-001'")
    svc.ledger.conn.execute("UPDATE connector_credentials SET ciphertext='v1$bad$bad$bad$bad' WHERE credential_id='drill-cred'")
    svc.ledger.conn.commit()
    assert _object_count(svc) == 0
    svc.close()
    restored = restore_deployment(backup_dir, root, actor="platform-admin")
    assert restored["status"] == "RESTORED" and restored["restored"] is True
    assert restored["healthStatus"] == "ok" and restored["verification"]["ok"] is True
    svc = open_deployment_service(root)
    assert _object_count(svc, "wo::pc5-drill-001") == 1
    assert svc.credentials.resolve_credential("drill-cred")["apiKey"] == "drill-secret-xyz"
    assert _audit_ok(svc) is True
    assert svc.health_report()["status"] == "ok"

    # 干净根恢复：必须显式提供主密钥文件；缺失时拒绝，提供正确主密钥后恢复可用
    clean_root = tmp_path / "deployment-restored"
    with pytest.raises(DeploymentError) as exc_info:
        restore_deployment(backup_dir, clean_root, actor="platform-admin")
    assert exc_info.value.code == "E_DEPLOYMENT_MASTER_KEY_REQUIRED"
    assert not (clean_root / "deployment.json").exists()
    assert not list((clean_root / "runtime").glob("*_ledger.db")) if (clean_root / "runtime").exists() else True

    wrong_key = tmp_path / "wrong-restore.key"
    generate_master_key(wrong_key)
    clean_root_wrong = tmp_path / "deployment-restored-wrong-key"
    with pytest.raises(DeploymentError) as exc_info:
        restore_deployment(backup_dir, clean_root_wrong, master_key_file=str(wrong_key), actor="platform-admin")
    assert exc_info.value.code == "E_DEPLOYMENT_MASTER_KEY_MISMATCH"
    assert not (clean_root_wrong / "deployment.json").exists()
    assert not list((clean_root_wrong / "runtime").glob("*_ledger.db")) if (clean_root_wrong / "runtime").exists() else True

    clean_root2 = tmp_path / "deployment-restored-2"
    restored_clean = restore_deployment(
        backup_dir, clean_root2, master_key_file=str(root / "security" / "master.key"), actor="platform-admin"
    )
    assert restored_clean["status"] == "RESTORED" and restored_clean["healthStatus"] == "ok"
    assert restored_clean["verification"]["ok"] is True
    assert [p.name for p in (clean_root2 / "runtime").glob("*_ledger.db")] == ["test_ledger.db"]
    svc2 = open_deployment_service(clean_root2)
    assert _object_count(svc2, "wo::pc5-drill-001") == 1
    assert svc2.credentials.resolve_credential("drill-cred")["apiKey"] == "drill-secret-xyz"
    assert _audit_ok(svc2) is True
    assert svc2.health_report()["status"] == "ok"

    # 损坏的备份账本拒绝恢复
    corrupt_backup = tmp_path / "backup-corrupt"
    shutil.copytree(backup_dir, corrupt_backup)
    ledger_copy = corrupt_backup / "ledger.sqlite"
    ledger_copy.write_bytes(b"not-a-sqlite-database")
    with pytest.raises(DeploymentError) as exc_info:
        restore_deployment(corrupt_backup, clean_root2, master_key_file=str(root / "security" / "master.key"))
    assert exc_info.value.code == "E_DEPLOYMENT_BACKUP_CORRUPT"
    assert verify_deployment(clean_root2)["ok"] is True


def test_pc5_deploy_cli_install_status_verify_and_upgrade(tmp_path):
    root = tmp_path / "cli-deployment"
    py = sys.executable
    script = str(ROOT_DIR / "scripts" / "deploy.py")

    def _run(*args: str) -> tuple[int, dict]:
        env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
        proc = subprocess.run(
            [py, script, *args], cwd=str(ROOT_DIR), capture_output=True, text=True, encoding="utf-8", env=env
        )
        return proc.returncode, json.loads(proc.stdout)

    code, installed = _run("install", "--profile", str(PROFILE_PATH), "--deployment-root", str(root), "--package-version", "0.2.0")
    assert code == 0 and installed["status"] == "INSTALLED"
    code, status = _run("status", "--deployment-root", str(root))
    assert code == 0 and status["packageVersion"] == "0.2.0" and status["verification"]["ok"] is True
    code, again = _run("install", "--profile", str(PROFILE_PATH), "--deployment-root", str(root), "--package-version", "0.2.0")
    assert code == 0 and again["status"] == "ALREADY_INSTALLED"
    code, upgraded = _run("upgrade", "--profile", str(PROFILE_PATH), "--deployment-root", str(root), "--package-version", "0.3.0")
    assert code == 0 and upgraded["status"] == "UPGRADED"
    code, downgrade = _run("upgrade", "--profile", str(PROFILE_PATH), "--deployment-root", str(root), "--package-version", "0.2.9")
    assert code == 2 and downgrade["errorCode"] == "E_DEPLOYMENT_DOWNGRADE"
    code, backup = _run("backup", "--deployment-root", str(root), "--label", "cli")
    assert code == 0 and backup["integrity"] == "ok"
    code, verified = _run("verify", "--deployment-root", str(root))
    assert code == 0 and verified["ok"] is True
    code, restored = _run("restore", "--backup", backup["backupDir"], "--deployment-root", str(root))
    assert code == 0 and restored["healthStatus"] == "ok"
    code, switches = _run("activate-site", "--deployment-root", str(root), "--factory-id", "factory-demo", "--site-id", "site-alpha")
    assert code == 0 and switches["activeSite"] == {"factoryId": "factory-demo", "siteId": "site-alpha"}