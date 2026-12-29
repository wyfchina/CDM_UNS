"""BL-001 数据归属与通道流向图（VSM 4.0 泳道矩阵）离线契约与只读性测试。"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from fastapi.testclient import TestClient

from control_plane.app import create_app
from ledger.audit import verify_audit_chain
from tests.e2e.support import seed_conflict_scenario


def _snapshot_sqlite_tables(conn) -> dict[str, str]:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
    ).fetchall()
    digest_map: dict[str, str] = {}
    for row in rows:
        name = row[0]
        data = conn.execute(f'SELECT * FROM "{name}"').fetchall()
        payload = json.dumps([list(r) for r in data], ensure_ascii=False, default=str)
        digest_map[name] = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    return digest_map


def test_data_lineage_matrix_structure_and_strict_readonly(tmp_path: Path) -> None:
    app = create_app(runtime_dir=tmp_path / "runtime", initial_env="test")
    with TestClient(app) as client:
        svc = app.state.service
        before_snap = _snapshot_sqlite_tables(svc.ledger.conn)
        before_audit_ok, _ = verify_audit_chain(svc.ledger.conn)

        resp = client.get("/api/v1/governance/data-lineage-matrix")
        assert resp.status_code == 200
        data = resp.json()

        after_snap = _snapshot_sqlite_tables(svc.ledger.conn)
        after_audit_ok, _ = verify_audit_chain(svc.ledger.conn)
        assert before_snap == after_snap
        assert before_audit_ok is True and after_audit_ok is True

        assert data["schemaVersion"] == "cdm-uns-data-lineage-matrix/v1"
        assert data["readonly"] is True
        assert data["boundary"]
        assert len(data["objects"]) == 10
        assert data["objects"][0]["kind"] == "WorkOrder"
        assert data["objects"][0]["isMultiSourceAssembly"] is True
        assert data["objects"][0]["columnCount"] == 4

        source_ids = [s["laneId"] for s in data["sourceLanes"]]
        assert {"ERP", "PLM", "MES", "QMS", "WMS", "CDM_UNS", "MANUAL_FALLBACK"} <= set(source_ids)
        assert len(data["consumerLanes"]) == 5

        styles = {link["lineStyle"] for link in data["links"]}
        assert styles == {"solid", "dashed"}


def test_data_lineage_matrix_overlays_live_conflict_and_business_copy(tmp_path: Path) -> None:
    app = create_app(runtime_dir=tmp_path / "runtime", initial_env="test")
    with TestClient(app) as client:
        svc = app.state.service
        ids = seed_conflict_scenario(svc.integrations)

        # 触发同版本冲突，使其进入 CONFLICT_PENDING 与隔离队列
        prom = client.post(
            f"/api/v1/integrations/candidates/{ids['keep']}/promote",
            headers={"X-Actor-Id": "governance-approver", "X-Actor-Role": "governance-approver"},
            json={"actor": "governance-approver", "role": "governance-approver"},
        )
        assert prom.status_code == 409

        resp = client.get("/api/v1/governance/data-lineage-matrix")
        assert resp.status_code == 200
        data = resp.json()
        assert data["summary"]["activeConflictCount"] >= 1
        assert data["summary"]["alertColumnCount"] >= 1

        wo = next(obj for obj in data["objects"] if obj["kind"] == "WorkOrder")
        assert wo["hasAlert"] is True
        erp_col = next(c for c in wo["columns"] if c["ownerSystem"] == "ERP")
        assert erp_col["status"] == "conflict"
        assert erp_col["hasAlert"] is True
        guide = erp_col["alertGuideZh"]
        assert guide and guide["triggerWhenZh"] and guide["systemActionZh"] and guide["siteHandlingZh"]

        # 默认业务视角文案禁止泄露技术词
        banned = ("/api/", ".py::", "!=", "E_", "erp_plan", "plm_process", "multi_source_disjoint", "已连通", "Connected")
        biz_texts: list[str] = [data["boundary"]]
        for lane in data["sourceLanes"]:
            biz_texts.extend([lane["displayNameZh"], lane["channelLabelZh"], lane["originLabelZh"]])
        for obj in data["objects"]:
            biz_texts.append(obj["displayNameZh"])
            for col in obj["columns"]:
                biz_texts.extend([col["displayNameZh"], col["ownerSystemZh"], col["writeModeLabelZh"], col["channelLabelZh"], col["statusLabelZh"]])
                if col["alertGuideZh"]:
                    biz_texts.extend(col["alertGuideZh"].values())
        joined = "\n".join(biz_texts)
        for token in banned:
            assert token not in joined, f"业务文案泄露禁用词: {token}"


def test_data_lineage_static_entrypoints_registered() -> None:
    root = Path(__file__).resolve().parents[1]
    index_html = (root / "control_plane" / "static" / "index.html").read_text(encoding="utf-8")
    assert 'data-tab="gov-lineage"' in index_html
    assert 'id="tab-gov-lineage"' in index_html
    assert "/static/data_lineage.js" in index_html
    assert (root / "control_plane" / "static" / "data_lineage.js").is_file()
