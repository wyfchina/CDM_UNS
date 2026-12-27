"""v0.8 第三方审计整改专项回归（AUDIT-001～007）。

本文件独立构造最小测试夹具，不依赖纯脏数据沙盘三文件
（simulator/dirty_db_sandbox.py、scripts/run_dirty_sandbox.py、
tests/test_dirty_multisource_sandbox.py）。
"""

from __future__ import annotations

import ast
import base64
import http.server
import json
import socket
import sqlite3
import threading
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from adapters.iotdb_writer import RestIoTDBClient
from adapters.simulator_rest import SimulatorRestConnector
from control_plane.app import create_app
from control_plane.assembly import AssemblyPromoteError
from control_plane.integration import IntegrationService
from control_plane.release_package import _iter_package_files
from control_plane.service import ControlPlaneService
from core.business_rules import validate_business_code_value, validate_tolerance_specs
from ledger.store import UnifiedLedgerStore
from scripts.validate_contracts import run_validation
from tests.test_multi_source_assembly import (
    ERP_CONN,
    PLM_CONN,
    WO_ID,
    _assemble,
    _candidate,
    _erp_payload,
    _plm_payload,
    _setup,
)

ROOT = Path(__file__).resolve().parents[1]


# ----------------------------------------------------------------------
# 通用辅助
# ----------------------------------------------------------------------
def _ingest_and_execute(
    integration: Any,
    connector_id: str,
    payload: dict[str, Any],
    *,
    suffix: str = "",
) -> dict[str, Any]:
    record_id = f"{connector_id}:{payload.get('workOrderId') or payload.get('id')}:{suffix or 'r1'}"
    dataset = integration.ingest_dataset(
        connector_id=connector_id,
        source_record_id=record_id,
        payload=payload,
        source_version=str(payload.get("sourceVersion") or "1"),
    )
    return integration.execute_mapping(
        connector_id,
        mapping_version="v1",
        actor="steward-1",
        dataset_ids=[dataset["datasetId"]],
    )


def _valid_specs() -> list[dict[str, Any]]:
    return [{
        "pointId": "pt-torque-nm",
        "workPointCode": "WP-FLANGE-BOLT-01",
        "standardRef": {"kind": "ProcessStandard", "id": "std-torque", "revision": "rev-001"},
        "targetValue": 32.0,
        "lowerLimit": 30.5,
        "upperLimit": 33.5,
        "engineeringUnit": "N·m",
    }]


def _assemble_valid(
    service: ControlPlaneService,
    integration: Any,
    wo_id: str,
    *,
    specs: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    result = _assemble(
        service,
        integration,
        wo_id=wo_id,
        plm_kwargs={"specs": _valid_specs() if specs is None else specs},
    )
    assert result["outcome"] == "PROMOTED"
    return result


# ----------------------------------------------------------------------
# R1 来源信任锚点（AUDIT-001）
# ----------------------------------------------------------------------
def test_r1_a_simulation_connector_rejects_self_reported_production(tmp_path: Path) -> None:
    _service, integration = _setup(tmp_path, erp_origin="simulation", plm_origin="simulation")
    payload = _erp_payload(origin="production", wo_id="WO-R1-A")
    execution = _ingest_and_execute(integration, ERP_CONN, payload, suffix="r1a")
    assert execution["candidateCount"] == 0
    assert execution["quarantinedCount"] == 1
    assert execution["quarantined"][0]["errorCode"] == "E_GOV_ORIGIN_OVERRIDE_FORBIDDEN"
    assert integration.list_candidates(connector_id=ERP_CONN) == []


def test_r1_b_unconfigured_connector_downgrades_self_reported_production(tmp_path: Path) -> None:
    _service, integration = _setup(tmp_path)
    payload = _erp_payload(origin="production", authority="approved", wo_id="WO-R1-B")
    execution = _ingest_and_execute(integration, ERP_CONN, payload, suffix="r1b")
    assert execution["candidateCount"] == 1
    candidate = execution["candidates"][0]
    assert candidate["dataOrigin"] == "synthetic_demo"
    assert candidate["authorityStatus"] == "candidate_not_approved"
    assert candidate["candidate"].get("originDowngraded") is True
    assert candidate["validation"].get("originDowngraded") is True
    stored = integration.get_candidate(candidate["candidateId"])
    assert stored["dataOrigin"] != "production"
    assert stored["candidate"].get("dataOrigin") == "synthetic_demo"


def test_r1_c_production_connector_rejects_simulation_payload(tmp_path: Path) -> None:
    _service, integration = _setup(tmp_path, erp_origin="production", plm_origin="production")
    execution = _ingest_and_execute(
        integration, ERP_CONN, _erp_payload(origin="simulation", wo_id="WO-R1-C"), suffix="r1c"
    )
    assert execution["candidateCount"] == 0
    assert execution["quarantinedCount"] == 1
    assert execution["quarantined"][0]["errorCode"] == "E_GOV_ORIGIN_OVERRIDE_FORBIDDEN"
    assert integration.list_candidates(connector_id=ERP_CONN) == []


# ----------------------------------------------------------------------
# R2 公差语义校验（AUDIT-002）
# ----------------------------------------------------------------------
def test_r2_a_reversed_tolerance_quarantined_without_new_revision(tmp_path: Path) -> None:
    service, integration = _setup(tmp_path)
    _assemble_valid(service, integration, WO_ID)
    before = integration.ledger.conn.execute(
        "SELECT COUNT(*) FROM cdm_objects WHERE kind = 'WorkOrder' AND id = ?", (WO_ID,)
    ).fetchone()[0]
    bad = [{
        "pointId": "pt-torque-nm",
        "workPointCode": "WP-FLANGE-BOLT-01",
        "standardRef": {"kind": "ProcessStandard", "id": "std-torque", "revision": "rev-001"},
        "targetValue": 32.0,
        "lowerLimit": 35.0,
        "upperLimit": 30.0,
        "engineeringUnit": "N·m",
    }]
    plm_bad = _candidate(
        integration, PLM_CONN, _plm_payload(specs=bad, version="2"), source_record_id="plm-r2a"
    )
    with pytest.raises(AssemblyPromoteError):
        integration.promote_candidate(plm_bad["candidateId"], actor="steward-1")
    after = integration.ledger.conn.execute(
        "SELECT COUNT(*) FROM cdm_objects WHERE kind = 'WorkOrder' AND id = ?", (WO_ID,)
    ).fetchone()[0]
    assert after == before == 1
    quarantines = integration.list_quarantine()
    assert any(q["errorCode"] == "E_TOLERANCE_INVALID_RANGE" for q in quarantines)

    # 单源 promote_candidate 路径同样隔离并记录公差错误码
    tmp_single = tmp_path / "single"
    service2, integration2 = _setup(tmp_single)
    _assemble_valid(service2, integration2, "WO-R2-SINGLE")
    single_payload = _plm_payload(wo_id="WO-R2-SINGLE", specs=bad, version="2")
    single_candidate = _candidate(
        integration2, PLM_CONN, single_payload, source_record_id="plm-r2-single"
    )
    with pytest.raises(ValueError) as exc:
        integration2.promote_candidate(single_candidate["candidateId"], actor="steward-1")
    assert "E_TOLERANCE_INVALID_RANGE" in str(exc.value)
    assert any(
        q["errorCode"] == "E_TOLERANCE_INVALID_RANGE"
        for q in integration2.list_quarantine()
    )


@pytest.mark.parametrize(
    ("mutator", "expected_code"),
    [
        (lambda s: {**s, "targetValue": 40.0}, "E_TOLERANCE_TARGET_OUT_OF_RANGE"),
        (lambda s: {**s, "targetValue": float("nan")}, "E_TOLERANCE_INVALID_NUMBER"),
        (lambda s: {**s, "lowerLimit": float("inf")}, "E_TOLERANCE_INVALID_NUMBER"),
        (lambda s: {**s, "lowerLimit": True}, "E_TOLERANCE_INVALID_NUMBER"),
        (lambda s: {**s, "engineeringUnit": "   "}, "E_TOLERANCE_UNIT_MISSING"),
        (lambda s: {**s, "pointId": "pt-helium-leak-rate"}, "E_TOLERANCE_DUPLICATE_POINT"),
    ],
)
def test_r2_b_invalid_tolerance_specs_all_quarantined(
    tmp_path: Path, mutator: Any, expected_code: str
) -> None:
    specs = [_valid_specs()[0], {**_specs_second()}]
    specs[0] = mutator(specs[0])
    # 直接业务规则校验必须返回对应错误码
    report = validate_tolerance_specs(specs)
    assert not report.passed
    assert expected_code in {issue.code for issue in report.issues}

    # 多源最终合成分支隔离且不产生正式修订
    wo_id = f"WO-R2-{expected_code[-6:]}"
    service, integration = _setup(tmp_path / expected_code)
    _assemble_valid(service, integration, wo_id)
    plm_bad = _candidate(
        integration,
        PLM_CONN,
        _plm_payload(wo_id=wo_id, specs=specs, version="2"),
        source_record_id=f"plm-{wo_id}-v2",
    )
    with pytest.raises(AssemblyPromoteError):
        integration.promote_candidate(plm_bad["candidateId"], actor="steward-1")
    rows = integration.ledger.conn.execute(
        "SELECT revision FROM cdm_objects WHERE kind = 'WorkOrder' AND id = ? ORDER BY revision",
        (wo_id,),
    ).fetchall()
    assert [r["revision"] for r in rows] == ["rev-001"]
    assert any(q["errorCode"] == expected_code for q in integration.list_quarantine())


def _specs_second() -> dict[str, Any]:
    return {
        "pointId": "pt-helium-leak-rate",
        "workPointCode": "WP-SEAL-PORT-01",
        "standardRef": {"kind": "ProcessStandard", "id": "std-helium", "revision": "rev-001"},
        "targetValue": 1.0,
        "lowerLimit": 0.5,
        "upperLimit": 1.5,
        "engineeringUnit": "Pa·m3/s",
    }


def test_r2_c_valid_tolerance_promotes(tmp_path: Path) -> None:
    service, integration = _setup(tmp_path)
    result = _assemble_valid(service, integration, WO_ID, specs=_valid_specs())
    assert result["outcome"] == "PROMOTED"
    obj = result["object"]
    assert obj["frozenToleranceSpecs"][0]["lowerLimit"] == 30.5
    assert obj["frozenToleranceSpecs"][0]["upperLimit"] == 33.5
    assert obj["revision"] == "rev-001"


# ----------------------------------------------------------------------
# R3 身份一致性（AUDIT-003）
# ----------------------------------------------------------------------
def test_r3_a_header_body_identity_conflict_returns_400_and_audits(tmp_path: Path) -> None:
    app = create_app(runtime_dir=tmp_path / "runtime", initial_env="test")
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/integrations/candidates/missing/promote",
            json={"actor": "auditor", "role": "auditor", "action": "KEEP_ACTIVE"},
            headers={"X-Actor-Id": "governance-approver", "X-Actor-Role": "governance-approver"},
        )
        assert response.status_code == 400
        body = response.json()
        assert body["errorCode"] == "E_IDENTITY_CONFLICT"
        rows = app.state.service.ledger.conn.execute(
            "SELECT action, before_state_json FROM audit_log WHERE action = 'IDENTITY_CONFLICT_BLOCKED'"
        ).fetchall()
        assert rows
        before = json.loads(rows[-1]["before_state_json"])
        assert before["headerActor"] == "governance-approver"
        assert before["bodyActor"] == "auditor"
        assert before["headerRole"] == "governance-approver"
        assert before["bodyRole"] == "auditor"
        from control_plane.observability import read_structured_logs

        records = read_structured_logs(app.state.service.runtime_dir, limit=200)
        conflicts = [r for r in records if r.get("event") == "identity_conflict"]
        assert conflicts
        assert conflicts[-1]["headerActor"] == "governance-approver"
        assert conflicts[-1]["bodyActor"] == "auditor"
        assert conflicts[-1]["headerRole"] == "governance-approver"
        assert conflicts[-1]["bodyRole"] == "auditor"
    app.state.service.close()


def test_r3_b_only_header_only_body_and_consistent_are_allowed(tmp_path: Path) -> None:
    app = create_app(runtime_dir=tmp_path / "runtime", initial_env="test")
    headers = {"X-Actor-Id": "workbench-operator", "X-Actor-Role": "workbench-operator"}
    body_identity = {"actor": "workbench-operator", "role": "workbench-operator"}
    payload = {"workOrderId": "WO-R3-MISSING"}

    def post(*, header: bool, body_actor: bool) -> Any:
        data = dict(payload)
        if body_actor:
            data.update(body_identity)
        return client.post(
            "/api/v1/workbench/actions/adopt-work-order",
            json=data,
            headers=headers if header else {},
        )

    with TestClient(app) as client:
        responses = [
            post(header=True, body_actor=False),
            post(header=False, body_actor=True),
            post(header=True, body_actor=True),
        ]
        for response in responses:
            assert response.status_code != 400 or response.json().get("errorCode") != "E_IDENTITY_CONFLICT"
            if response.status_code == 400:
                assert response.json().get("errorCode") != "E_IDENTITY_CONFLICT"
        assert len({r.status_code for r in responses}) == 1
    app.state.service.close()
    # 前端身份同步契约：apiJson 同时携带同源头，请求体 actor/role 与头保持一致
    app_js = (ROOT / "control_plane" / "static" / "app.js").read_text(encoding="utf-8")
    assert "_syncJsonBodyWithIdentity" in app_js
    assert "X-Actor-Id" in app_js and "X-Actor-Role" in app_js


# ----------------------------------------------------------------------
# R4 业务编码规范（AUDIT-004）
# ----------------------------------------------------------------------
def test_r4_a_invalid_work_order_codes_are_quarantined_without_500(tmp_path: Path) -> None:
    _service, integration = _setup(tmp_path)
    # 摄取字段校验（无 trim 归一化时）对四类非法编码均拒绝
    for bad_code in ("WO\nBAD", "WO\tX", " WO-SPACE ", "W" * 129):
        with pytest.raises(ValueError) as exc:
            integration._validate_field_value("workOrderCode", bad_code)
        assert "E_BUSINESS_CODE_INVALID" in str(exc.value)
    # 端到端映射路径：换行/制表/超长编码隔离且不抛 500
    cases = ["WO\nBAD", "WO\tX", "W" * 129]
    for index, code in enumerate(cases):
        payload = _erp_payload(wo_id=f"WO-R4-A-{index}", code=code)
        execution = _ingest_and_execute(integration, ERP_CONN, payload, suffix=f"r4a-{index}")
        assert execution["candidateCount"] == 0, f"非法编码未被隔离: {code!r}"
        assert execution["quarantinedCount"] == 1
        assert execution["quarantined"][0]["errorCode"] == "E_BUSINESS_CODE_INVALID"
        message = execution["quarantined"][0]["message"]
        assert "E_BUSINESS_CODE_INVALID" in message
    assert integration.list_candidates(connector_id=ERP_CONN) == []
    assert integration.ledger.conn.execute(
        "SELECT COUNT(*) FROM cdm_objects WHERE kind = 'WorkOrder'"
    ).fetchone()[0] == 0


def test_r4_b_valid_business_codes_and_existing_samples_still_pass() -> None:
    for value in ("WO-001", "MAT-LOT-2026", "SN-A1B2C3", "x"):
        ok, _message = validate_business_code_value(value, field="workOrderCode")
        assert ok, f"正例业务编码被误伤: {value!r}"
    report = run_validation()
    assert report["overall_passed"] is True
    assert len(report["checks"]) >= 8
    assert all(item["passed"] for item in report["checks"].values())


# ----------------------------------------------------------------------
# R5 发布包排除（AUDIT-005）
# ----------------------------------------------------------------------
def test_r5_release_package_excludes_sandbox_files_but_keeps_sql_readonly(tmp_path: Path) -> None:
    fake = tmp_path / "fake_root"
    rels = [
        "simulator/dirty_db_sandbox.py",
        "scripts/run_dirty_sandbox.py",
        "tests/test_dirty_multisource_sandbox.py",
        "tests/test_dirty_sandbox_extra.py",
        "adapters/sql_readonly.py",
        "control_plane/release_package.py",
    ]
    for rel in rels:
        path = fake / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# test\n", encoding="utf-8")
    packaged = {p.relative_to(fake).as_posix() for p in _iter_package_files(fake)}
    assert "simulator/dirty_db_sandbox.py" not in packaged
    assert "scripts/run_dirty_sandbox.py" not in packaged
    assert "tests/test_dirty_multisource_sandbox.py" not in packaged
    assert "tests/test_dirty_sandbox_extra.py" not in packaged
    assert "adapters/sql_readonly.py" in packaged


# ----------------------------------------------------------------------
# R6 编码兼容（AUDIT-006）
# ----------------------------------------------------------------------
def test_r6_deploy_json_ascii_and_subprocess_utf8_guards() -> None:
    deploy_src = (ROOT / "scripts" / "deploy.py").read_text(encoding="utf-8")
    assert "reconfigure" in deploy_src
    tree = ast.parse(deploy_src)
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr == "dumps" and isinstance(node.func.value, ast.Name) and node.func.value.id == "json":
                kw = {k.arg: k.value for k in node.keywords if k.arg}
                assert "ensure_ascii" in kw, "deploy.py json.dumps 必须显式 ensure_ascii=True"
                assert isinstance(kw["ensure_ascii"], ast.Constant) and kw["ensure_ascii"].value is True

    for rel in ("tests/test_pc5_deployment_security.py", "tests/test_pc7_candidate_acceptance.py"):
        source = (ROOT / rel).read_text(encoding="utf-8")
        file_tree = ast.parse(source)
        for node in ast.walk(file_tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                if node.func.attr == "run" and isinstance(node.func.value, ast.Name) and node.func.value.id == "subprocess":
                    kw = {k.arg: k.value for k in node.keywords if k.arg}
                    if isinstance(kw.get("text"), ast.Constant) and kw["text"].value is True:
                        assert "encoding" in kw, f"{rel} subprocess.run 缺少 encoding='utf-8'"
                        assert isinstance(kw["encoding"], ast.Constant) and kw["encoding"].value == "utf-8"
        assert "PYTHONUTF8" in source


# ----------------------------------------------------------------------
# R7 本地连接器代理隔离（AUDIT-007）
# ----------------------------------------------------------------------
class _EchoHandler(http.server.BaseHTTPRequestHandler):
    hits: list[str] = []

    def do_GET(self) -> None:  # noqa: N802
        type(self).hits.append(self.path)
        body = json.dumps({"status": "OK", "data": {"status": "OK"}}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return


def _start_server() -> tuple[http.server.ThreadingHTTPServer, int]:
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _EchoHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, server.server_address[1]


def test_r7_loopback_ignores_proxy_while_remote_still_uses_proxy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _EchoHandler.hits = []
    proxy_server, proxy_port = _start_server()
    direct_server, direct_port = _start_server()
    try:
        monkeypatch.setenv("HTTP_PROXY", f"http://127.0.0.1:{proxy_port}")
        monkeypatch.setenv("HTTPS_PROXY", f"http://127.0.0.1:{proxy_port}")
        monkeypatch.delenv("NO_PROXY", raising=False)
        monkeypatch.delenv("no_proxy", raising=False)

        local = SimulatorRestConnector(base_url=f"http://127.0.0.1:{direct_port}", timeout_sec=2.0)
        assert local.trust_env is False
        assert local._client.trust_env is False
        health = local.health_check()
        assert health["status"] == "HEALTHY"
        assert any("/sim/v1/health" in h for h in _EchoHandler.hits)
        assert all(f":{proxy_port}" not in h for h in _EchoHandler.hits) or len(_EchoHandler.hits) == 1
        local.close()

        iotdb = RestIoTDBClient(base_url=f"http://127.0.0.1:{direct_port}", timeout=2.0)
        assert iotdb.trust_env is False
        assert iotdb.ping() is True

        # 远端目标仍继承环境代理，请求会到达代理服务器
        _EchoHandler.hits = []
        remote = SimulatorRestConnector(base_url="http://203.0.113.10:8080", timeout_sec=2.0)
        assert remote.trust_env is True
        assert remote.health_check()["status"] == "HEALTHY"
        assert any("203.0.113.10" in h for h in _EchoHandler.hits)
        remote.close()

        # 显式 trustEnv 覆盖：本地也走代理
        _EchoHandler.hits = []
        forced = SimulatorRestConnector(
            base_url=f"http://127.0.0.1:{direct_port}", timeout_sec=2.0, trustEnv=True
        )
        assert forced.trust_env is True
        assert forced.health_check()["status"] == "HEALTHY"
        assert any("127.0.0.1" in h for h in _EchoHandler.hits)
        forced.close()
    finally:
        proxy_server.shutdown()
        direct_server.shutdown()


def test_r7_connection_error_mentions_no_proxy(monkeypatch: pytest.MonkeyPatch) -> None:
    # 使用必然拒绝连接的本地代理端口，触发连接失败提示
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        closed_port = sock.getsockname()[1]
    monkeypatch.setenv("HTTP_PROXY", f"http://127.0.0.1:{closed_port}")
    monkeypatch.delenv("NO_PROXY", raising=False)
    monkeypatch.delenv("no_proxy", raising=False)
    connector = SimulatorRestConnector(base_url="http://203.0.113.10:8080", timeout_sec=0.5)
    result = connector.health_check()
    assert result["status"] == "UNHEALTHY"
    assert "NO_PROXY" in result["error"]
    connector.close()