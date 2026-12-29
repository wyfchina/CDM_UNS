"""BL-002 / v0.4 单件产品 3D 履历与质量报告自动出图 PoC 全面单元测试。

覆盖 §12.1 全部 7 类验收项及 release package 打包检查（不依赖 Blender）。
"""

from __future__ import annotations

import ast
import hashlib
import json
from pathlib import Path
import shutil
import struct
import zipfile
import zlib

from fastapi.testclient import TestClient
import pytest

from control_plane.app import create_app
from control_plane.release_package import build_release_package
from control_plane.visualization import (
    BOUNDARY_TEXT,
    DEFAULT_VISUAL_ASSETS_DIR,
    VisualizationError,
    build_illustrative_workstation_glb,
    compute_source_snapshot_sha256,
    derive_node_status,
    list_visual_catalog,
    parse_glb_structure,
    resolve_static_asset_file,
    validate_asset_bundle,
    write_default_illustrative_assets,
)
from ledger.audit import verify_audit_chain
from scripts.render_quality_report import RenderReportError, render_quality_report

ROOT_DIR = Path(__file__).resolve().parents[1]


def _make_minimal_png(width: int = 8, height: int = 6, color: tuple[int, int, int] = (34, 197, 94)) -> bytes:
    def _chunk(ctype: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

    raw_rows = b"".join(b"\x00" + bytes(color) * width for _ in range(height))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(raw_rows)) + _chunk(b"IEND", b"")


def _snapshot_sqlite(conn) -> dict[str, str]:
    tables = [
        r[0]
        for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
    ]
    out: dict[str, str] = {}
    for tbl in tables:
        rows = conn.execute(f'SELECT * FROM "{tbl}"').fetchall()
        out[tbl] = hashlib.sha256(
            json.dumps([list(r) for r in rows], ensure_ascii=False, default=str).encode("utf-8")
        ).hexdigest()
    return out


def _seed_pilot_product(client: TestClient, *, leak_fail: bool = True) -> str:
    imp = client.post("/api/v1/workbench/work-orders/import")
    assert imp.status_code == 200
    p1 = client.post("/api/v1/workbench/simulate", json={"mode": "normal_pass"})
    assert p1.status_code == 200 and p1.json()["accepted"] is True
    if leak_fail:
        p2 = client.post("/api/v1/workbench/simulate", json={"mode": "leak_fail"})
        assert p2.status_code == 200 and p2.json()["ncrRecord"] is not None
    return "sn-thruster-0009"


def test_glb_generation_parsing_and_default_catalog_valid() -> None:
    glb = build_illustrative_workstation_glb()
    info = parse_glb_structure(glb)
    assert info["gltfVersion"] == 2
    assert info["hasBinChunk"] is True
    assert info["duplicateNodeNames"] == []
    assert info["nodeNames"] == [
        "Product_Assembly",
        "WorkPoint_Tightening",
        "WorkPoint_HeliumLeak",
        "MaterialSlot_Housing",
    ]

    cat = list_visual_catalog(assets_dir=DEFAULT_VISUAL_ASSETS_DIR)
    assert cat["warnings"] == []
    assert len(cat["assets"]) == 1
    assert cat["assets"][0]["valid"] is True

    # 跨平台防退化：锁定默认不可变资产 JSON 为纯 LF，避免 Windows 检出 CRLF 导致哈希漂移
    bundle_dir = DEFAULT_VISUAL_ASSETS_DIR / "pilot-tightening-helium-workstation" / "1.0.0"
    for fname in ("bindings.json", "asset-manifest.json"):
        raw = (bundle_dir / fname).read_bytes()
        assert b"\r\n" not in raw, f"{fname} 不得包含 CRLF"
    validated = validate_asset_bundle(
        DEFAULT_VISUAL_ASSETS_DIR,
        "pilot-tightening-helium-workstation",
        "1.0.0",
    )
    assert validated["modelSha256"] and validated["bindingsSha256"]


def test_asset_manifest_and_binding_validation_errors(tmp_path: Path) -> None:
    assets_dir = tmp_path / "assets"
    write_default_illustrative_assets(assets_dir)
    bundle_dir = assets_dir / "pilot-tightening-helium-workstation" / "1.0.0"

    # 1. 篡改模型字节导致 SHA-256 不匹配
    tampered = tmp_path / "tampered"
    shutil.copytree(assets_dir, tampered)
    t_glb = tampered / "pilot-tightening-helium-workstation" / "1.0.0" / "model.glb"
    t_glb.write_bytes(t_glb.read_bytes() + b"\x00")
    with pytest.raises(VisualizationError) as exc:
        validate_asset_bundle(tampered, "pilot-tightening-helium-workstation", "1.0.0")
    assert exc.value.code == "VISUAL_ASSET_INVALID"

    # 2. 路径穿越拦截
    trav = tmp_path / "trav"
    shutil.copytree(assets_dir, trav)
    m_path = trav / "pilot-tightening-helium-workstation" / "1.0.0" / "asset-manifest.json"
    m_doc = json.loads(m_path.read_text(encoding="utf-8"))
    m_doc["modelFile"] = "../evil.glb"
    m_path.write_text(json.dumps(m_doc), encoding="utf-8")
    with pytest.raises(VisualizationError) as exc:
        validate_asset_bundle(trav, "pilot-tightening-helium-workstation", "1.0.0")
    assert exc.value.code == "VISUAL_ASSET_INVALID"

    # 3. 绑定引用不存在的 GLB 节点 & 重复 nodeName & 未知相机预设
    for mutate_fn in (
        lambda b: b["nodes"].append(
            {"nodeName": "Ghost_Node", "displayName": "不存在节点", "target": {"kind": "static"}}
        ),
        lambda b: b["nodes"].append(dict(b["nodes"][0])),
        lambda b: b["nodes"][0].update({"cameraPreset": "missing_cam"}),
    ):
        case_dir = tmp_path / f"case_{id(mutate_fn)}"
        shutil.copytree(assets_dir, case_dir)
        cb = case_dir / "pilot-tightening-helium-workstation" / "1.0.0"
        b_doc = json.loads((cb / "bindings.json").read_text(encoding="utf-8"))
        mutate_fn(b_doc)
        raw = json.dumps(b_doc, ensure_ascii=False).encode("utf-8")
        (cb / "bindings.json").write_bytes(raw)
        cm = json.loads((cb / "asset-manifest.json").read_text(encoding="utf-8"))
        cm["bindingsSha256"] = hashlib.sha256(raw).hexdigest()
        (cb / "asset-manifest.json").write_text(json.dumps(cm, ensure_ascii=False), encoding="utf-8")
        with pytest.raises(VisualizationError) as exc:
            validate_asset_bundle(case_dir, "pilot-tightening-helium-workstation", "1.0.0")
        assert exc.value.code == "VISUAL_ASSET_INVALID"

    # 4. 非白名单与路径穿越静态文件请求拦截
    with pytest.raises(VisualizationError) as exc:
        resolve_static_asset_file(
            assets_dir=assets_dir,
            asset_id="pilot-tightening-helium-workstation",
            asset_version="1.0.0",
            file_name="../catalog.json",
        )
    assert exc.value.status_code == 400
    assert bundle_dir.is_dir()


def test_derive_node_status_and_snapshot_hash_invariance() -> None:
    assert derive_node_status(target_kind="static", parameters=[], inspections=[], consumptions=[], open_ncrs=[]) == "neutral"
    assert derive_node_status(target_kind="workPoint", parameters=[], inspections=[], consumptions=[], open_ncrs=[]) == "no_data"
    assert derive_node_status(
        target_kind="workPoint",
        parameters=[{"object": {"resultCode": "PASS"}}],
        inspections=[],
        consumptions=[],
        open_ncrs=[],
    ) == "pass"
    assert derive_node_status(
        target_kind="workPoint",
        parameters=[{"object": {"resultCode": "PASS"}}],
        inspections=[{"object": {"inspectionResult": "FAIL"}}],
        consumptions=[],
        open_ncrs=[],
    ) == "failed"
    assert derive_node_status(
        target_kind="workPoint",
        parameters=[{"object": {"resultCode": "PASS"}}],
        inspections=[],
        consumptions=[],
        open_ncrs=[{"ncrStatus": "CREATED"}],
    ) == "failed"

    base_trace = {
        "productSnId": "sn-1",
        "generatedAt": "2026-12-29T00:00:00Z",
        "product": {"id": "sn-1"},
        "workOrder": {"id": "wo-1"},
        "process": {},
        "executions": [],
        "materialConsumptions": [],
        "parameters": [{"value": 32.15}],
        "inspections": [],
        "qualityReleases": [],
        "asBuiltRelations": [],
        "canonicalRelations": [],
    }
    sha1 = compute_source_snapshot_sha256(base_trace)
    only_time_changed = {**base_trace, "generatedAt": "2027-01-01T12:34:56Z"}
    fact_changed = {**base_trace, "parameters": [{"value": 39.99}]}
    assert compute_source_snapshot_sha256(only_time_changed) == sha1
    assert compute_source_snapshot_sha256(fact_changed) != sha1


def test_visual_api_endpoints_readonly_etag_and_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app = create_app(runtime_dir=tmp_path / "runtime", initial_env="test")
    with TestClient(app) as client:
        sn = _seed_pilot_product(client, leak_fail=True)
        svc = app.state.service

        # 缺失产品 404
        miss = client.get("/api/v1/visualization/products/sn-not-exist")
        assert miss.status_code == 404 and miss.json()["errorCode"] == "PRODUCT_NOT_FOUND"

        before_snap = _snapshot_sqlite(svc.ledger.conn)
        before_audit_ok, _ = verify_audit_chain(svc.ledger.conn)

        cat = client.get("/api/v1/visualization/catalog")
        assert cat.status_code == 200 and cat.json()["readonly"] is True

        view_resp = client.get(f"/api/v1/visualization/products/{sn}")
        assert view_resp.status_code == 200
        view = view_resp.json()
        assert view["schemaVersion"] == "cdm-uns-visual-view/v1"
        assert view["boundary"] == BOUNDARY_TEXT
        by_node = {n["nodeName"]: n for n in view["nodes"]}
        assert by_node["WorkPoint_Tightening"]["status"] == "pass"
        assert by_node["WorkPoint_HeliumLeak"]["status"] == "failed"
        assert by_node["Product_Assembly"]["status"] == "failed"
        assert by_node["MaterialSlot_Housing"]["status"] == "no_data"

        # 静态资源白名单 + ETag + 拒绝非白名单
        glb_resp = client.get(view["asset"]["modelUrl"])
        assert glb_resp.status_code == 200
        assert glb_resp.headers["content-type"].startswith("model/gltf-binary")
        assert glb_resp.headers["etag"] == f'"{view["asset"]["modelSha256"]}"'

        bad_file = client.get("/api/v1/visualization/assets/pilot-tightening-helium-workstation/1.0.0/secret.txt")
        assert bad_file.status_code == 400 and bad_file.json()["errorCode"] == "VISUAL_ASSET_BAD_REQUEST"

        bad_id = client.get("/api/v1/visualization/assets/..evil/1.0.0/model.glb")
        assert bad_id.status_code == 400 and bad_id.json()["errorCode"] == "VISUAL_ASSET_BAD_REQUEST"

        after_snap = _snapshot_sqlite(svc.ledger.conn)
        after_audit_ok, _ = verify_audit_chain(svc.ledger.conn)
        assert before_snap == after_snap
        assert before_audit_ok is True and after_audit_ok is True

        # 多激活资产冲突 409 VISUAL_ASSET_AMBIGUOUS
        ambig_dir = tmp_path / "ambig_assets"
        write_default_illustrative_assets(ambig_dir)
        cat_path = ambig_dir / "catalog.json"
        cat_doc = json.loads(cat_path.read_text(encoding="utf-8"))
        dup = json.loads(json.dumps(cat_doc["assets"][0]))
        dup["assetId"] = "second-workstation"
        cat_doc["assets"].append(dup)
        cat_path.write_text(json.dumps(cat_doc, ensure_ascii=False), encoding="utf-8")
        monkeypatch.setenv("CDM_UNS_VISUAL_ASSETS_DIR", str(ambig_dir))
        ambig_resp = client.get(f"/api/v1/visualization/products/{sn}")
        assert ambig_resp.status_code == 409 and ambig_resp.json()["errorCode"] == "VISUAL_ASSET_AMBIGUOUS"


def test_offline_render_pipeline_stub_and_missing_blender(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app = create_app(runtime_dir=tmp_path / "runtime", initial_env="test")
    with TestClient(app) as client:
        sn = _seed_pilot_product(client, leak_fail=True)
        svc = app.state.service
        before_snap = _snapshot_sqlite(svc.ledger.conn)

        # 1. 缺少 Blender 时返回 BLENDER_NOT_FOUND 且不留半成品目录
        monkeypatch.delenv("CDM_UNS_BLENDER_EXE", raising=False)
        monkeypatch.setenv("PATH", "")
        out_missing = tmp_path / "reports_missing"
        with pytest.raises(RenderReportError) as exc:
            render_quality_report(svc, sn, output_dir=out_missing)
        assert exc.value.code == "BLENDER_NOT_FOUND"
        assert list(out_missing.iterdir()) == []

        # 2. Stub 渲染器成功产生产物并核验哈希与脱敏 input
        def _stub_ok(render_input, _input_path, images_dir, _timeout):
            assert "sqlite" not in json.dumps(render_input).lower()
            assert "ledger" not in json.dumps(render_input).lower()
            (images_dir / "overview.png").write_bytes(_make_minimal_png(16, 10))
            for n in render_input["nodes"]:
                t = n.get("target") or {}
                if t.get("kind") == "workPoint":
                    safe = str(t["workPointCode"]).lower().replace("/", "-")
                    (images_dir / f"wp-{safe}.png").write_bytes(_make_minimal_png(12, 8))
            return "stub-blender-4.2"

        out_ok = tmp_path / "reports_ok"
        res = render_quality_report(svc, sn, output_dir=out_ok, renderer_runner=_stub_ok, renderer_name="stub")
        manifest = json.loads(Path(res["manifestPath"]).read_text(encoding="utf-8"))
        assert manifest["schemaVersion"] == "cdm-uns-visual-render/v1"
        assert manifest["renderer"]["version"] == "stub-blender-4.2"
        assert manifest["boundary"] == BOUNDARY_TEXT
        assert len(manifest["artifacts"]) == 3
        for art in manifest["artifacts"]:
            p = Path(res["outputDir"]) / art["path"]
            assert p.is_file()
            assert hashlib.sha256(p.read_bytes()).hexdigest() == art["sha256"]

        report_html = Path(res["reportPath"]).read_text(encoding="utf-8")
        assert BOUNDARY_TEXT in report_html
        assert sn in report_html
        assert "images/overview.png" in report_html

        # 3. 渲染中途失败时清理 .tmp，不留半成品
        out_fail = tmp_path / "reports_fail"

        def _stub_fail(_render_input, _input_path, images_dir, _timeout):
            (images_dir / "overview.png").write_bytes(b"not-a-png")
            return "stub-fail"

        with pytest.raises(RenderReportError) as exc:
            render_quality_report(svc, sn, output_dir=out_fail, renderer_runner=_stub_fail)
        assert exc.value.code == "RENDER_ARTIFACT_INVALID"
        assert list(out_fail.iterdir()) == []

        # 4. 全程账本严格只读
        assert _snapshot_sqlite(svc.ledger.conn) == before_snap


def test_blender_script_isolation_and_ui_static_contract_and_release_package(tmp_path: Path) -> None:
    blender_script = ROOT_DIR / "scripts" / "blender_render_quality_report.py"
    tree = ast.parse(blender_script.read_text(encoding="utf-8"))
    forbidden = {"sqlite3", "ledger", "control_plane", "adapters", "credentials"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".")[0] not in forbidden
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert node.module.split(".")[0] not in forbidden

    index_html = (ROOT_DIR / "control_plane" / "static" / "index.html").read_text(encoding="utf-8")
    visual_js = (ROOT_DIR / "control_plane" / "static" / "visual_trace.js").read_text(encoding="utf-8")
    assert 'data-tab="visual-trace"' in index_html
    assert 'id="tab-visual-trace"' in index_html
    assert "/static/visual_trace.js" in index_html
    assert "http://" not in visual_js and "https://" not in visual_js
    assert "3D 视图为账本快照的派生展示" in visual_js
    assert "/api/v1/visualization/products/" in visual_js

    pkg = build_release_package(tmp_path / "pkg_out")
    with zipfile.ZipFile(pkg["packagePath"]) as zf:
        names = set(zf.namelist())
    assert "profiles/visual_assets/catalog.json" in names
    assert "profiles/visual_assets/pilot-tightening-helium-workstation/1.0.0/model.glb" in names
    assert not any("dirty_sandbox" in n for n in names)
