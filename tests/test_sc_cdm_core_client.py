"""BL6-01：sc-cdm-core v0.3.0 客户端、离线验签、外部映射与 R6 准入门禁测试。"""

from __future__ import annotations

import ast
import copy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
import threading
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest

ROOT_DIR = Path(__file__).resolve().parents[1]
PACKAGES_DIR = ROOT_DIR / "packages"
if str(PACKAGES_DIR) not in sys.path:
    sys.path.insert(0, str(PACKAGES_DIR))

import sc_cdm_core  # noqa: E402
from sc_cdm_core import (  # noqa: E402
    ALLOWED_VIEW_DOMAINS,
    ANCHOR_BUNDLE_VERSION,
    DOMAIN_VIEW_HASH_KEYS,
    CdmCoreClientError,
    CdmUnsReadonlyClient,
    ExternalIdLookup,
    HASH_SPEC_VERSION,
    build_hash_receipt,
    get_view_hash_key,
    is_loopback_url,
    run_app_integration_gates,
    scan_domain_view_leakage,
    verify_anchor_bundle_local,
)


def _site_anchor(site_id: str = "site-alpha", revision: str = "rev-001") -> dict[str, Any]:
    return {
        "kind": "Site",
        "id": site_id,
        "revision": revision,
        "dataOrigin": "production",
        "authorityStatus": "approved",
        "temporalGroup": "historical_current_state",
        "sourceSystem": "ERP",
        "sourceRecordId": f"SITE-{site_id}",
        "occurredAt": "2026-12-01T00:00:00Z",
        "receivedAt": "2026-12-01T00:00:00Z",
        "recordedAt": "2026-12-01T00:00:00Z",
        "standardMapping": {
            "sourceStandard": "ISA-95",
            "standardEntity": "Site",
            "mappingType": "direct",
        },
        "siteCode": site_id.upper(),
        "displayName": "Alpha 工厂",
        "siteType": "FACTORY",
        "timezone": "Asia/Shanghai",
    }


def _material_anchor(mat_id: str = "mat-valve", revision: str = "rev-001") -> dict[str, Any]:
    return {
        "kind": "MaterialDefinition",
        "id": mat_id,
        "revision": revision,
        "dataOrigin": "production",
        "authorityStatus": "approved",
        "temporalGroup": "historical_current_state",
        "sourceSystem": "PLM",
        "sourceRecordId": f"MAT-{mat_id}",
        "occurredAt": "2026-12-01T00:00:00Z",
        "receivedAt": "2026-12-01T00:00:00Z",
        "recordedAt": "2026-12-01T00:00:00Z",
        "standardMapping": {
            "sourceStandard": "ISA-95",
            "standardEntity": "MaterialDefinition",
            "mappingType": "profile_subset",
        },
        "materialCode": "VALVE-X200",
        "displayName": "阀体总成",
        "materialClass": "finished_good",
        "materialFamily": "valve",
        "baseUnit": "ea",
    }


def _valid_bundle() -> dict[str, Any]:
    site = _site_anchor()
    mat = _material_anchor()
    anchors = {
        "Site": [site],
        "MaterialDefinition": [mat],
    }
    domain_views = {
        "planning_scenario": {
            "viewDomain": "planning_scenario",
            "records": [
                {
                    "targetRef": {
                        "kind": "MaterialDefinition",
                        "id": mat["id"],
                        "revision": mat["revision"],
                    },
                    "planning_plannedVolumePerPeriod": 12000,
                    "planning_periodUnit": "MONTH",
                    "scenario_name": "baseline",
                }
            ],
        },
        "vsm_canvas": {
            "viewDomain": "vsm_canvas",
            "records": [
                {
                    "targetRef": {
                        "kind": "Site",
                        "id": site["id"],
                        "revision": site["revision"],
                    },
                    "canvas_x": 100.0,
                    "canvas_y": 200.0,
                }
            ],
        },
    }
    assumptions = {
        "assumptions": [
            {
                "assumptionId": "asm-001",
                "authorityStatus": "candidate_not_approved",
                "conceptualDemandMultiplier": 1.0,
            }
        ]
    }
    external_id_maps = [
        {
            "externalSystem": "VSMTool",
            "externalId": "SITE-01",
            "externalVersion": "1.0",
            "mappingRef": "map-vsm-site-01",
            "targetRef": {
                "kind": "Site",
                "id": site["id"],
                "revision": site["revision"],
            },
            "status": "ACTIVE",
        }
    ]
    bundle = {
        "bundleVersion": ANCHOR_BUNDLE_VERSION,
        "siteId": site["id"],
        "temporalGroup": "historical_current_state",
        "asOf": "2026-12-01T08:00:00Z",
        "anchors": anchors,
        "relations": [],
        "externalIdMaps": external_id_maps,
        "domainViews": domain_views,
        "assumptions": assumptions,
    }
    bundle["hashReceipt"] = build_hash_receipt(
        anchors,
        assumptions=assumptions,
        domain_views=domain_views,
        envelope=bundle,
    )
    return bundle


def test_planning_scenario_registered_and_anchor_bundle_workaround_removed() -> None:
    assert "planning_scenario" in ALLOWED_VIEW_DOMAINS
    assert DOMAIN_VIEW_HASH_KEYS["planning_scenario"] == "planningScenarioSha256"
    assert get_view_hash_key("planning_scenario") == "planningScenarioSha256"

    bundle = _valid_bundle()
    anchor_index = {
        (item["kind"], item["id"], item["revision"])
        for items in bundle["anchors"].values()
        for item in items
    }
    assert (
        scan_domain_view_leakage(bundle["domainViews"]["planning_scenario"], anchor_index)
        == []
    )

    anchor_bundle_src = (ROOT_DIR / "control_plane" / "anchor_bundle.py").read_text(
        encoding="utf-8"
    )
    assert "_scan_domain_view" not in anchor_bundle_src
    assert 'alias_view["viewDomain"] = "des_schedule_control"' not in anchor_bundle_src


def test_verify_anchor_bundle_local_positive_and_negative_cases() -> None:
    bundle = _valid_bundle()
    ok = verify_anchor_bundle_local(bundle)
    assert ok.passed is True, ok.errors
    assert ok.to_dict()["passed"] is True
    assert "planningScenarioSha256" in ok.input_hashes
    assert "vsmCanvasSha256" in ok.input_hashes

    # 1) 篡改哈希
    tampered = copy.deepcopy(bundle)
    tampered["hashReceipt"]["inputHashes"]["anchorSha256"] = "0" * 64
    res_hash = verify_anchor_bundle_local(tampered)
    assert not res_hash.passed and any("anchorSha256" in err for err in res_hash.errors)

    # 2) 主锚点渗漏
    leaked = copy.deepcopy(bundle)
    leaked["anchors"]["MaterialDefinition"][0]["plannedVolumePerPeriod"] = 999
    leaked["hashReceipt"] = build_hash_receipt(
        leaked["anchors"],
        assumptions=leaked["assumptions"],
        domain_views=leaked["domainViews"],
        envelope=leaked,
    )
    res_leak = verify_anchor_bundle_local(leaked)
    assert not res_leak.passed and any(
        "plannedVolumePerPeriod" in err for err in res_leak.errors
    )

    # 3) 视图跨域串味
    cross = copy.deepcopy(bundle)
    cross["domainViews"]["planning_scenario"]["records"][0]["vsm_label"] = "illegal"
    cross["hashReceipt"] = build_hash_receipt(
        cross["anchors"],
        assumptions=cross["assumptions"],
        domain_views=cross["domainViews"],
        envelope=cross,
    )
    res_cross = verify_anchor_bundle_local(cross)
    assert not res_cross.passed and any("vsm_label" in err for err in res_cross.errors)

    # 4) 假设缺 candidate_not_approved
    bad_asm = copy.deepcopy(bundle)
    bad_asm["assumptions"]["assumptions"][0]["authorityStatus"] = "approved"
    bad_asm["hashReceipt"] = build_hash_receipt(
        bad_asm["anchors"],
        assumptions=bad_asm["assumptions"],
        domain_views=bad_asm["domainViews"],
        envelope=bad_asm,
    )
    res_asm = verify_anchor_bundle_local(bad_asm)
    assert not res_asm.passed and any(
        "candidate_not_approved" in err for err in res_asm.errors
    )

    # 5) 动态修订别名映射
    bad_alias = copy.deepcopy(bundle)
    bad_alias["externalIdMaps"][0]["targetRef"]["revision"] = "LATEST"
    res_alias = verify_anchor_bundle_local(bad_alias)
    assert not res_alias.passed and any(
        "E_EXTERNAL_ID_MAP_INVALID" in err for err in res_alias.errors
    )

    # 6) 同键异目标冲突映射
    bad_conflict = copy.deepcopy(bundle)
    dup = copy.deepcopy(bad_conflict["externalIdMaps"][0])
    dup["targetRef"]["id"] = "site-other"
    bad_conflict["externalIdMaps"].append(dup)
    res_conflict = verify_anchor_bundle_local(bad_conflict)
    assert not res_conflict.passed and any(
        "E_EXTERNAL_ID_MAP_CONFLICT" in err for err in res_conflict.errors
    )


def test_external_id_lookup_bidirectional_and_guards() -> None:
    rec = {
        "externalSystem": "Layout",
        "externalId": "NODE-01",
        "externalVersion": "2.1",
        "mappingRef": "map-layout-node-01",
        "targetRef": {"kind": "ManufacturingRole", "id": "role-01", "revision": "rev-001"},
        "status": "ACTIVE",
    }
    lookup = ExternalIdLookup.from_records([rec, copy.deepcopy(rec)])
    assert lookup.resolve_to_anchor("Layout", "NODE-01", "2.1") == {
        "kind": "ManufacturingRole",
        "id": "role-01",
        "revision": "rev-001",
    }
    assert lookup.resolve_to_anchor("Layout", "NODE-01", "9.9") is None
    assert len(lookup.resolve_from_anchor("ManufacturingRole", "role-01", "rev-001")) == 1
    assert len(lookup.to_records()) == 1

    # 缺 mappingRef（存在 externalVersion）
    no_ref = copy.deepcopy(rec)
    del no_ref["mappingRef"]
    with pytest.raises(CdmCoreClientError) as exc_ref:
        ExternalIdLookup.from_records([no_ref])
    assert exc_ref.value.code == "E_EXTERNAL_ID_MAP_INVALID"

    # 动态别名
    bad_alias = copy.deepcopy(rec)
    bad_alias["targetRef"]["revision"] = "current"
    with pytest.raises(CdmCoreClientError) as exc_alias:
        ExternalIdLookup.from_records([bad_alias])
    assert exc_alias.value.code == "E_EXTERNAL_ID_MAP_INVALID"

    # 同键异目标冲突
    conflict = copy.deepcopy(rec)
    conflict["targetRef"]["id"] = "role-02"
    with pytest.raises(CdmCoreClientError) as exc_conflict:
        ExternalIdLookup.from_records([rec, conflict])
    assert exc_conflict.value.code == "E_EXTERNAL_ID_MAP_CONFLICT"


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("http://localhost:8092", True),
        ("http://127.0.0.1:8092", True),
        ("http://127.10.0.1:9000/api", True),
        ("http://[::1]:8092", True),
        ("http://sub.localhost:8092", True),
        ("https://erp.example.com", False),
        ("http://10.0.0.1:8092", False),
        ("not-a-url", False),
        ("", False),
    ],
)
def test_is_loopback_url(url: str, expected: bool) -> None:
    assert is_loopback_url(url) is expected


def test_readonly_client_all_five_routes_and_loopback_proxy_bypass(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bundle = _valid_bundle()
    captured: list[tuple[str, str, dict[str, list[str]], Any]] = []

    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_json(self, status: int, data: dict[str, Any]) -> None:
            raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            qs = parse_qs(parsed.query)
            captured.append(("GET", parsed.path, qs, None))
            if parsed.path == "/api/v1/anchor-bundle":
                if qs.get("siteId") == ["bad"]:
                    self._send_json(
                        400,
                        {
                            "errorCode": "E_ANCHOR_BUNDLE_INVALID",
                            "message": "站点不存在",
                            "path": "$.siteId",
                        },
                    )
                    return
                self._send_json(200, bundle)
                return
            if parsed.path == "/api/v1/external-id-maps":
                items = bundle["externalIdMaps"]
                self._send_json(200, {"count": len(items), "items": items})
                return
            if parsed.path == "/api/v1/fdl/calibration":
                if qs.get("windowStart") == ["bad"]:
                    self._send_json(
                        400,
                        {
                            "errorCode": "E_FDL_INVALID_WINDOW",
                            "report": {"passed": False},
                        },
                    )
                    return
                self._send_json(
                    200,
                    {"calibrationVersion": "fdl-calibration/v1", "buckets": []},
                )
                return
            self._send_json(404, {"errorCode": "E_NOT_FOUND"})

        def do_POST(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else None
            captured.append(("POST", parsed.path, {}, body))
            if parsed.path == "/api/v1/anchor-bundle/verify":
                res = verify_anchor_bundle_local(body)
                self._send_json(200, {"valid": res.passed, "report": res.to_dict()})
                return
            if parsed.path == "/api/v1/external-id-maps/validate":
                try:
                    ExternalIdLookup.from_records(body.get("items", []))
                    self._send_json(200, {"valid": True, "report": {"passed": True}})
                except CdmCoreClientError as exc:
                    self._send_json(
                        200,
                        {
                            "valid": False,
                            "report": {"passed": False, "errorCode": exc.code},
                        },
                    )
                return
            self._send_json(404, {"errorCode": "E_NOT_FOUND"})

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    # 注入失效 HTTP 代理，验证回环地址仍绕开代理直连成功
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:1")
    monkeypatch.delenv("NO_PROXY", raising=False)
    monkeypatch.delenv("no_proxy", raising=False)

    try:
        client = CdmUnsReadonlyClient(f"http://127.0.0.1:{port}", timeout=5.0)
        got_bundle = client.fetch_anchor_bundle(site_id="site-alpha")
        assert got_bundle["hashReceipt"]["hashSpecVersion"] == HASH_SPEC_VERSION

        with pytest.raises(CdmCoreClientError) as exc_bundle:
            client.fetch_anchor_bundle(site_id="bad")
        assert exc_bundle.value.code == "E_ANCHOR_BUNDLE_INVALID"
        assert exc_bundle.value.status_code == 400
        assert exc_bundle.value.path == "$.siteId"

        ver = client.verify_anchor_bundle_remote(got_bundle)
        assert ver["valid"] is True

        maps = client.fetch_external_id_maps(external_system="VSMTool")
        assert maps["count"] == 1

        val = client.validate_external_id_maps_remote(maps["items"])
        assert val["valid"] is True

        fdl = client.fetch_fdl_calibration(
            window_start="2026-12-01T00:00:00Z",
            window_end="2026-12-02T00:00:00Z",
            role_id="role-01",
        )
        assert fdl["calibrationVersion"] == "fdl-calibration/v1"

        with pytest.raises(CdmCoreClientError) as exc_fdl:
            client.fetch_fdl_calibration(
                window_start="bad",
                window_end="2026-12-02T00:00:00Z",
            )
        assert exc_fdl.value.code == "E_FDL_INVALID_WINDOW"
        assert exc_fdl.value.status_code == 400
    finally:
        server.shutdown()
        server.server_close()


def test_run_app_integration_gates_positive_and_negative_immutability() -> None:
    bundle = _valid_bundle()
    snapshot_before = copy.deepcopy(bundle)

    mutated_view = copy.deepcopy(bundle["domainViews"]["planning_scenario"])
    mutated_view["records"][0]["planning_plannedVolumePerPeriod"] = 18000
    result = run_app_integration_gates(
        bundle=bundle,
        mutated_view_domain="planning_scenario",
        mutated_view_doc=mutated_view,
    )
    assert bundle == snapshot_before
    assert result["overallPassed"] is True, result
    assert result["gates"]["G2_tampered_hash_rejected"]["passed"] is True
    assert result["gates"]["G3_map_conflict_and_alias_rejected"]["passed"] is True
    assert result["gates"]["G4_anchor_leakage_rejected"]["passed"] is True
    assert result["gates"]["G5_view_hash_isolation"]["passed"] is True
    assert (
        result["gates"]["G5_view_hash_isolation"]["targetHashKey"]
        == "planningScenarioSha256"
    )

    # 未改动视图时 G5 必须失败
    unchanged_result = run_app_integration_gates(
        bundle=bundle,
        mutated_view_domain="planning_scenario",
        mutated_view_doc=bundle["domainViews"]["planning_scenario"],
    )
    assert unchanged_result["overallPassed"] is False
    assert unchanged_result["gates"]["G5_view_hash_isolation"]["passed"] is False


def test_sc_cdm_core_ast_has_zero_forbidden_dependencies() -> None:
    forbidden = {
        "core",
        "ledger",
        "control_plane",
        "adapters",
        "httpx",
        "requests",
        "fastapi",
    }
    py_files = sorted((PACKAGES_DIR / "sc_cdm_core").glob("*.py"))
    assert len(py_files) >= 6
    violations: list[str] = []
    for py_file in py_files:
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    if top in forbidden:
                        violations.append(f"{py_file.name}: import {alias.name}")
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                top = node.module.split(".")[0]
                if top in forbidden:
                    violations.append(f"{py_file.name}: from {node.module} import ...")
    assert not violations, f"发现禁止依赖：{violations}"
    assert "CdmUnsReadonlyClient" in sc_cdm_core.__all__
    assert "verify_anchor_bundle_local" in sc_cdm_core.__all__
    assert "run_app_integration_gates" in sc_cdm_core.__all__


def test_client_constants_match_control_plane_anchor_bundle(tmp_path: Path) -> None:
    from fastapi.testclient import TestClient

    from control_plane import anchor_bundle
    from control_plane.app import create_app

    assert sc_cdm_core.ANCHOR_BUNDLE_VERSION == anchor_bundle.ANCHOR_BUNDLE_VERSION
    assert sc_cdm_core.TEMPORAL_GROUPS == anchor_bundle.TEMPORAL_GROUPS
    assert sc_cdm_core.EXTERNAL_ID_MAP_STATUSES == anchor_bundle.EXTERNAL_ID_MAP_STATUSES

    app = create_app(runtime_dir=tmp_path / "runtime")
    resp = TestClient(app).get("/api/v1/anchor-bundle", params={"siteId": "site-check"})
    app.state.service.close()
    assert resp.status_code == 200, resp.text
    exported = resp.json()
    local_check = verify_anchor_bundle_local(exported)
    assert local_check.passed is True, local_check.errors


def test_p1_01_p2_03_extract_fdl_bucket_metrics_nested_and_changeover() -> None:
    from sc_cdm_core import extract_fdl_bucket_metrics

    # 平台真实嵌套结构（10s PASS + 30s FAIL → mean=20.0, firstPassYield=0.5）
    nested_op_bucket = {
        "roleId": "role-proc-p1",
        "operationDefId": "op-proc-p1",
        "phaseCode": None,
        "unitMode": "Production",
        "cycleTimeSec": {"sampleCount": 2, "min": 10.0, "p50": 20.0, "p90": 30.0, "mean": 20.0, "stdDev": 10.0},
        "changeoverTimeSec": {"sampleCount": 0, "mean": None, "p50": None, "p90": None},
        "yieldMetrics": {"passCount": 1, "failCount": 1, "evaluatedCount": 2, "firstPassYield": 0.5},
    }
    m_op = extract_fdl_bucket_metrics(nested_op_bucket)
    assert m_op["cycleTimeAvgSec"] == 20.0
    assert m_op["cycleTimeSampleCount"] == 2
    assert m_op["yieldRate"] == 0.5
    assert m_op["yieldBasis"] == "firstPassYield"
    assert m_op["yieldSampleCount"] == 2
    assert m_op["yieldCalibrated"] is True
    assert m_op["isDeviceLevelChangeover"] is False

    # 无工序归属但无换型证据的质量桶不得进入换型列表
    quality_unassigned = {
        "roleId": "role-tightening-03",
        "operationDefId": None,
        "unitMode": "UNKNOWN",
        "cycleTimeSec": {"sampleCount": 0, "mean": None},
        "changeoverTimeSec": {"sampleCount": 0, "mean": None},
        "yieldMetrics": {"passCount": 1, "failCount": 1, "evaluatedCount": 2, "firstPassYield": 0.5},
    }
    m_q = extract_fdl_bucket_metrics(quality_unassigned)
    assert m_q["isDeviceLevelChangeover"] is False
    assert m_q["yieldRate"] == 0.5

    # 真实设备级换型桶
    real_changeover = {
        "roleId": "role-proc-p1",
        "operationDefId": None,
        "unitMode": "Changeover",
        "changeoverTimeSec": {"sampleCount": 3, "mean": 900.0},
    }
    m_co = extract_fdl_bucket_metrics(real_changeover)
    assert m_co["isDeviceLevelChangeover"] is True
    assert m_co["changeoverAvgSec"] == 900.0
    assert m_co["changeoverCount"] == 3


def test_p1_02_p2_01_p2_02_envelope_hash_canonical_and_gov_redline() -> None:
    from control_plane.anchor_bundle import verify_anchor_bundle
    from core.errors import E_ANCHOR_BUNDLE_HASH_MISMATCH, E_GOV_DEMO_APPROVED_FORBIDDEN
    from sc_cdm_core import canonicalize_anchors

    bundle = _valid_bundle()
    assert verify_anchor_bundle(bundle).passed is True
    assert verify_anchor_bundle_local(bundle).passed is True

    # P1-02：篡改 siteId / asOf 均必报 E_ANCHOR_BUNDLE_HASH_MISMATCH
    for field_name, bad_val in (("siteId", "site-qa"), ("asOf", "2026-12-19T00:00:00Z")):
        tampered = copy.deepcopy(bundle)
        tampered[field_name] = bad_val
        r_srv = verify_anchor_bundle(tampered)
        assert not r_srv.passed and r_srv.has_code(E_ANCHOR_BUNDLE_HASH_MISMATCH)
        r_loc = verify_anchor_bundle_local(tampered)
        assert not r_loc.passed and any("envelopeSha256" in e for e in r_loc.errors)

    # P2-01：canonicalize_anchors 去空列表并统一排序
    raw_with_empty = {
        "WorkOrder": [],
        "MaterialDefinition": copy.deepcopy(bundle["anchors"]["MaterialDefinition"]),
        "Site": copy.deepcopy(bundle["anchors"]["Site"]),
        "PhysicalAsset": [],
    }
    canon = canonicalize_anchors(raw_with_empty)
    assert list(canon.keys()) == ["MaterialDefinition", "Site"]

    # P2-02：simulation + approved 在包复验接口与本地验签均被拒绝
    bad_gov = copy.deepcopy(bundle)
    bad_gov["anchors"]["Site"][0]["dataOrigin"] = "simulation"
    bad_gov["anchors"]["Site"][0]["authorityStatus"] = "approved"
    bad_gov["hashReceipt"] = build_hash_receipt(
        bad_gov["anchors"],
        assumptions=bad_gov["assumptions"],
        domain_views=bad_gov["domainViews"],
        envelope=bad_gov,
    )
    r_srv_gov = verify_anchor_bundle(bad_gov)
    assert not r_srv_gov.passed and r_srv_gov.has_code(E_GOV_DEMO_APPROVED_FORBIDDEN)
    r_loc_gov = verify_anchor_bundle_local(bad_gov)
    assert not r_loc_gov.passed and any("E_GOV_DEMO_APPROVED_FORBIDDEN" in e for e in r_loc_gov.errors)
