"""PC-7 候选版总验收测试：分级验证状态、UI 展示、版本化发布包与交付文档。"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace
import subprocess
import sys
import zipfile

from fastapi.testclient import TestClient

from control_plane.app import create_app
from control_plane.release_package import build_release_package
from control_plane.validation import build_validation_status

ROOT = Path(__file__).resolve().parents[1]


def test_pc7_validation_status_endpoint_ui_and_version_guards(tmp_path, monkeypatch):
    app = create_app(runtime_dir=tmp_path / "runtime")
    client = TestClient(app)

    resp = client.get("/api/v1/validation/status")
    assert resp.status_code == 200, resp.text
    status = resp.json()
    assert status["schemaVersion"] == "candidate-validation-status/v1"
    assert status["version"] == "0.2.0" and status["manifestVersion"] == "0.2.0"
    assert status["versionMatchesManifest"] is True
    assert status["status"] == "simulated_contract_verified"
    assert status["statusLabel"] == "模拟契约已验证"
    assert status["environment"]["customerEnvironment"] is False
    assert status["environment"]["productionEnvironment"] is False
    assert status["environment"]["runtimeEnvironment"] == "test"
    assert "模拟系统契约环境" in status["environment"]["label"]
    assert "不代表任何客户真实系统已连通" in status["disclaimer"]
    assert "现场验收已完成" in status["disclaimer"]

    # 当前场景与两个已验证场景均清晰列出，且不是客户/现场通过
    assert status["currentScenario"]["scenarioId"] == "pilot-tightening-helium"
    assert status["currentScenario"]["verificationStatus"] == "simulated_contract_verified"
    scenario_ids = [s["scenarioId"] for s in status["scenarios"]]
    assert scenario_ids == ["pilot-tightening-helium", "material-lot-impact"]
    for scenario in status["scenarios"]:
        assert scenario["verificationLabel"] == "模拟契约已验证"
        assert scenario["cases"] and all({"caseId", "description", "protocols", "evidence"} <= set(c) for c in scenario["cases"])
        assert scenario["evidence"]
    first_cases = {c["caseId"] for c in status["scenarios"][0]["cases"]}
    second_cases = {c["caseId"] for c in status["scenarios"][1]["cases"]}
    assert {"PC4-E2E", "PC4-FAULT", "PC4-TRACE", "PC4-DOCKER"} <= first_cases
    assert {"PC6-ISOLATION", "PC6-COMPLETE", "PC6-INCOMPLETE", "PC6-EVENTS", "PC6-HTTP"} <= second_cases

    # 三级验证状态：只有模拟级为已验证，客户环境/现场验收必须为 false
    levels = {lv["level"]: lv for lv in status["levels"]}
    assert set(levels) == {
        "simulated_contract_verified",
        "customer_test_environment_verified",
        "field_acceptance_completed",
    }
    assert levels["simulated_contract_verified"]["verified"] is True
    assert levels["customer_test_environment_verified"]["verified"] is False
    assert levels["customer_test_environment_verified"]["status"] == "not_executed"
    assert levels["field_acceptance_completed"]["verified"] is False
    assert levels["field_acceptance_completed"]["status"] == "not_executed"

    # 协议、用例编号、契约摘要与证据清单
    protocols = {p["protocol"]: p for p in status["protocols"]}
    assert {"REST", "MQTT", "CONTROL_PLANE"} <= set(protocols)
    assert "CT-REST-01" in protocols["REST"]["caseIds"] and "CT-REST-08" in protocols["REST"]["caseIds"]
    assert {"CT-MQTT-01", "CT-MQTT-02", "CT-MQTT-03", "CT-MQTT-04"} <= set(protocols["MQTT"]["caseIds"])
    assert "CT-CAP-01" in protocols["CONTROL_PLANE"]["caseIds"]
    summary = status["contractTestSummary"]
    assert (summary["total"], summary["passed"], summary["failed"], summary["skipped"]) == (13, 13, 0, 0)
    assert "docs/reviews/gate-PC-7.md" in status["evidence"]
    assert "docs/evidence/PC-7/contract-report.json" in status["evidence"]
    assert status["knownLimitations"] and any("DEF-016" in x for x in status["knownLimitations"])
    assert all({"path", "present"} <= set(x) for x in status["evidenceChecks"])

    # UI 明确显示“模拟契约已验证”并给出三级状态/场景/协议/用例/证据入口
    index = client.get("/").text
    assert 'id="btnValidationNotice"' in index
    assert 'id="validationBadge"' in index
    assert 'id="validationModal"' in index
    assert 'id="validationStatusCard"' in index
    assert "模拟契约已验证" in index
    js = client.get("/static/app.js").text
    for needle in (
        "/api/v1/validation/status", "不代表客户真实系统已连通",
        "三级验证状态", "验证证据清单", "已知限制", "模拟契约",
    ):
        assert needle in js
    assert "renderValidationStatus" in js and "validationBadge" in js

    # 未纳入验证清单的场景不得宣称已验证
    fake = SimpleNamespace(
        scenario={"scenarioId": "unknown-scenario", "name": "未验证场景"},
        current_env="test", site_config={}, deployment_context=None,
    )
    unverified = build_validation_status(fake, root_dir=ROOT)
    assert unverified["status"] == "not_verified"
    assert unverified["currentScenario"]["verificationStatus"] == "not_verified"
    sim_level = next(lv for lv in unverified["levels"] if lv["level"] == "simulated_contract_verified")
    assert sim_level["verified"] is False

    # 版本不匹配时不得沿用“模拟契约已验证”
    monkeypatch.setattr("control_plane.validation.APP_VERSION", "9.9.9")
    mismatch = build_validation_status(app.state.service, root_dir=ROOT)
    assert mismatch["status"] == "unverified"
    assert mismatch["versionMatchesManifest"] is False
    assert next(lv for lv in mismatch["levels"] if lv["level"] == "simulated_contract_verified")["verified"] is False


def test_pc7_release_package_is_versioned_and_installable(tmp_path):
    output_dir = tmp_path / "releases"
    result = build_release_package(output_dir, version="0.2.0")
    package_path = Path(result["packagePath"])
    manifest_path = Path(result["manifestPath"])
    sha_path = Path(result["sha256Path"])
    assert package_path.name == "cdm-uns-product-candidate-0.2.0.zip"
    assert package_path.exists() and manifest_path.exists() and sha_path.exists()
    actual_sha = hashlib.sha256(package_path.read_bytes()).hexdigest()
    assert result["packageSha256"] == actual_sha
    assert sha_path.read_text(encoding="utf-8").strip() == f"{actual_sha}  {package_path.name}"

    sidecar = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert sidecar["schemaVersion"] == "cdm-uns-release-package/v1"
    assert sidecar["version"] == "0.2.0" and sidecar["appVersion"] == "0.2.0"
    assert sidecar["validationStatus"] == "simulated_contract_verified"
    assert sidecar["validationStatusLabel"] == "模拟契约已验证"
    assert "不代表客户真实系统已连通或现场验收完成" in sidecar["validationBoundary"]
    assert sidecar["packageSha256"] == actual_sha and sidecar["fileCount"] > 20
    assert sidecar["files"] and all({"path", "size", "sha256"} <= set(f) for f in sidecar["files"])

    with zipfile.ZipFile(package_path) as zf:
        names = set(zf.namelist())
        required = {
            "RELEASE_MANIFEST.json",
            "control_plane/validation.py",
            "control_plane/release_package.py",
            "scripts/package_release.py",
            "scripts/deploy.py",
            "profiles/validation/candidate-validation-v1.json",
            "profiles/deployment/customer-a-deployment.example.json",
            "profiles/deployment/customer-a-lot-impact.example.json",
            "data/scenarios/pilot-tightening-helium.json",
            "data/scenarios/material-lot-impact.json",
            "data/sites/lot-impact/config.json",
            "simulator/sample_dataset_v1.json",
            "simulator/sample_dataset_lot_impact_v1.json",
            "docs/releases/product-candidate-0.2.0.md",
            "docs/operations/backup-recovery.md",
            "docs/operations/customer-integration-acceptance-checklist.md",
            "tests/test_pc7_candidate_acceptance.py",
        }
        assert required <= names
        assert not any(n.startswith((".git/", ".venv/", "output/", "dist/", "build/")) for n in names)
        assert not any(n.endswith((".pyc", ".db", ".key")) for n in names)
        assert not any(Path(n).name.startswith(".env") for n in names)
        internal = json.loads(zf.read("RELEASE_MANIFEST.json").decode("utf-8"))
        assert internal["schemaVersion"] == "cdm-uns-release-package/v1"
        assert internal["version"] == "0.2.0" and internal["fileCount"] == len(internal["files"])
        assert internal["validationStatusLabel"] == "模拟契约已验证"
        for record in internal["files"][:5] + internal["files"][-5:]:
            assert hashlib.sha256(zf.read(record["path"])).hexdigest() == record["sha256"]
        extracted = tmp_path / "extracted"
        zf.extractall(extracted)

    # 部署包解压后可在干净部署根安装并校验
    deploy_root = tmp_path / "installed"
    proc = subprocess.run(
        [
            sys.executable, str(extracted / "scripts" / "deploy.py"), "install",
            "--profile", str(extracted / "profiles" / "deployment" / "customer-a-deployment.example.json"),
            "--deployment-root", str(deploy_root),
            "--package-version", "0.2.0",
        ],
        cwd=str(extracted), capture_output=True, text=True, encoding="utf-8", timeout=60,
        env={**os.environ, "PYTHONUTF8": "1"},
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    installed = json.loads(proc.stdout)
    assert installed["status"] == "INSTALLED" and installed["changed"] is True
    assert installed["packageVersion"] == "0.2.0" and installed["verification"]["ok"] is True
    assert (deploy_root / "deployment.json").exists()
    assert any((deploy_root / "runtime").glob("*_ledger.db"))


def test_pc7_delivery_documents_and_known_limitations_are_present():
    expected = {
        "docs/releases/product-candidate-0.2.0.md": ["模拟契约已验证", "不代表客户真实系统已连通", "客户接入验收清单"],
        "docs/releases/validation-status-0.2.0.md": ["模拟契约已验证", "客户测试环境已验证", "现场验收已完成", "CT-REST-01", "CT-MQTT-01", "material-lot-impact"],
        "docs/releases/known-limitations.md": ["DEF-016", "DEF-017", "DEF-018", "豁免", "TE-005"],
        "docs/operations/simulator-usage.md": ["SIMULATOR_DATASET_PATH", "run_contract_tests.py", "fault-profiles", "sample_dataset_lot_impact_v1.json"],
        "docs/operations/backup-recovery.md": ["scripts\\deploy.py backup", "scripts\\deploy.py restore", "E_DEPLOYMENT_MASTER_KEY_REQUIRED", "backupId"],
        "docs/operations/customer-integration-acceptance-checklist.md": ["准入前置", "契约测试", "FAT/SAT", "验收结论模板"],
        "docs/reviews/test-and-defect-report.md": ["76 passed", "5 passed", "13 passed", "DEF-016", "TE-005"],
    }
    for rel, needles in expected.items():
        text = (ROOT / rel).read_text(encoding="utf-8")
        for needle in needles:
            assert needle in text, f"{rel} 缺少 {needle!r}"
    readme = (ROOT / "docs" / "README.md").read_text(encoding="utf-8")
    for rel in expected:
        assert Path(rel).name in readme or rel in readme
    manifest = json.loads((ROOT / "profiles" / "validation" / "candidate-validation-v1.json").read_text(encoding="utf-8"))
    assert manifest["contractTestSummary"]["passed"] == 13
    assert all(ROOT.joinpath(e).exists() for e in [
        "docs/reviews/gate-PC-7.md",
        "docs/releases/product-candidate-0.2.0.md",
        "docs/releases/validation-status-0.2.0.md",
        "docs/operations/backup-recovery.md",
    ])