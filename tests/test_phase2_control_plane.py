"""Phase 2 测试：只读静态码表、StoreAndForward 断网缓冲、轻量控制面 API/WS 与试点闭环。"""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from adapters.store_and_forward import StoreAndForwardQueue
from control_plane.app import create_app
from core.errors import E_CONFIG_DELETE_BLOCKED, E_GOV_PUBLISHER_UNAUTHORIZED, E_QUALITY_OPEN_NCR_BLOCKED
from pipeline.lookup_maps import LookupMapRegistry


def test_lookup_maps_and_store_and_forward_queue(tmp_path: Path) -> None:
    """验证只读静态码表与连接级 SQLite 断网缓冲持久化/冲洗语义。"""
    maps = LookupMapRegistry()
    ok_res = maps.resolve("nutrunner_cycle_code", "OK")
    assert ok_res["mapped"] is True and ok_res["standardCode"] == "CYCLE_OK"
    unknown_res = maps.resolve("nutrunner_cycle_code", "UNKNOWN_X")
    assert unknown_res["mapped"] is False

    db_path = tmp_path / "saf.db"
    saf = StoreAndForwardQueue(db_path)
    try:
        assert saf.enqueue(message_key="m-1", topic="test/metric", payload={"v": 32.1}) is True
        # 相同 message_key 不重复入队
        assert saf.enqueue(message_key="m-1", topic="test/metric", payload={"v": 32.1}) is False
        assert saf.enqueue(message_key="m-2", topic="test/metric", payload={"v": 32.2}) is True
        assert saf.pending_count() == 2
    finally:
        saf.close()

    # 模拟网关重启重开队列并恢复冲洗
    saf2 = StoreAndForwardQueue(db_path)
    try:
        seen: list[dict] = []
        res = saf2.drain_to(lambda _t, p: (seen.append(p) is None))
        assert res["drained"] == 2 and res["remainingPending"] == 0
        assert [x["v"] for x in seen] == [32.1, 32.2]
    finally:
        saf2.close()


def test_control_plane_readonly_config_dag_and_pilot_workbench_closure(tmp_path: Path) -> None:
    """通过 FastAPI TestClient 端到端验证只读边界、DAG 删除拦截、工作台防错闭环与 WS 推送。"""
    app = create_app(runtime_dir=tmp_path / "runtime", initial_env="test")
    with TestClient(app) as client:
        # 1. 健康检查与 Phase 0 确权状态诚实标注
        h = client.get("/api/v1/health")
        assert h.status_code == 200
        h_body = h.json()
        assert h_body["environment"] == "test"
        assert h_body["authorityStatus"] == "candidate_not_approved"
        assert h_body["auditChainValid"] is True

        p0 = client.get("/api/v1/reviews/phase0")
        assert p0.status_code == 200
        assert p0.json()["overallAuthorityStatus"] == "candidate_not_approved"
        assert len(p0.json()["decisions"]) == 4

        # 2. 只读模型（4 域 16 对象 + 静态码表）与只读 UNS 契约视图
        models = client.get("/api/v1/models").json()
        assert models["readonly"] is True and models["objectCount"] == 16
        assert "nutrunner_cycle_code" in models["lookupMaps"]

        uns = client.get("/api/v1/uns/topology").json()
        assert uns["readonly"] is True
        assert {"engineering", "business", "telemetry"} <= set(uns["groups"].keys())

        # 3. 受控新增点位绑定 + 批量 CSV + DAG 删除引用阻断（HTTP 409）
        add_resp = client.post(
            "/api/v1/config/bindings",
            json={
                "id": "pb-test-temp-99",
                "revision": "rev-001",
                "pointId": "pt-torque-nm",
                "assetId": "asset-nutrunner-07",
                "roleId": "role-tightening-03",
                "protocol": "OPC_UA",
                "protocolAddress": "ns=2;s=Station3.AuxTorque",
            },
        )
        assert add_resp.status_code == 200 and add_resp.json()["passed"] is True

        # 被下游引用的标准点位删除必须被 DAG 阻断并返回 409
        del_blocked = client.delete("/api/v1/config/nodes/point:pt-torque-nm")
        assert del_blocked.status_code == 409
        assert del_blocked.json()["report"]["issues"][0]["code"] == E_CONFIG_DELETE_BLOCKED

        # 无下游引用的点位绑定允许安全删除并留存审计
        del_ok = client.delete("/api/v1/config/nodes/binding:pb-test-temp-99")
        assert del_ok.status_code == 200 and del_ok.json()["passed"] is True

        # 4. 试点工作台全闭环：导入受控 Excel 工单 -> 合格拧紧 -> 氦检漏超差建 NCR
        with client.websocket_connect("/ws/live") as ws:
            hello = ws.receive_json()
            assert hello["eventType"] == "connected"

            wo_resp = client.post("/api/v1/workbench/work-orders/import")
            assert wo_resp.status_code == 200 and wo_resp.json()["imported"] == 1
            assert ws.receive_json()["eventType"] == "work_order_imported"

            pass_resp = client.post("/api/v1/workbench/simulate", json={"mode": "normal_pass"})
            assert pass_resp.status_code == 200
            pass_data = pass_resp.json()
            assert pass_data["accepted"] is True
            assert pass_data["parameterRecord"]["resultCode"] == "PASS"
            assert pass_data["lookupResolution"]["standardCode"] == "CYCLE_OK"
            assert ws.receive_json()["eventType"] == "station_simulated"

            fail_resp = client.post("/api/v1/workbench/simulate", json={"mode": "leak_fail"})
            assert fail_resp.status_code == 200
            fail_data = fail_resp.json()
            assert fail_data["accepted"] is True
            assert fail_data["parameterRecord"]["resultCode"] == "FAIL"
            assert fail_data["ncrRecord"]["ncrStatus"] == "CREATED"
            ncr_id = fail_data["ncrRecord"]["id"]
            assert ws.receive_json()["eventType"] == "station_simulated"

            # 5. T09 未登记点位拦截与 T10 时钟偏差告警
            t09_resp = client.post("/api/v1/workbench/simulate", json={"mode": "t09_unknown_point"})
            assert t09_resp.status_code == 200 and t09_resp.json()["accepted"] is False
            ws.receive_json()

            t10_resp = client.post("/api/v1/workbench/simulate", json={"mode": "t10_clock_skew"})
            assert t10_resp.status_code == 200
            assert t10_resp.json()["parameterRecord"]["timeQualityStatus"] == "CLOCK_SKEW_EXCEEDED"
            ws.receive_json()

            # 6. 质量门禁验证：
            # (a) 存在未关闭 NCR 时放行被拒（409）
            gate_blocked = client.post(
                "/api/v1/workbench/quality-gate/release",
                json={"productSnId": "sn-thruster-0009", "publisherId": "qms_publisher"},
            )
            assert gate_blocked.status_code == 409
            assert gate_blocked.json()["report"]["issues"][0]["code"] == E_QUALITY_OPEN_NCR_BLOCKED

            # (b) 处置并关闭 NCR（产生 rev-002 与审计前后快照）
            disp_resp = client.post(
                f"/api/v1/workbench/ncr/{ncr_id}/dispose",
                json={"disposition": "REWORK", "ncrStatus": "CLOSED", "summaryNote": "更换密封圈复检合格"},
            )
            assert disp_resp.status_code == 200
            assert disp_resp.json()["nonconformance"]["revision"] == "rev-002"
            assert disp_resp.json()["nonconformance"]["ncrStatus"] == "CLOSED"
            assert ws.receive_json()["eventType"] == "ncr_disposed"

            # (c) 非 QMS 发布者（mes_publisher）越权签发质量门放行被拒（403）
            unauth_gate = client.post(
                "/api/v1/workbench/quality-gate/release",
                json={"productSnId": "sn-thruster-0009", "publisherId": "mes_publisher"},
            )
            assert unauth_gate.status_code == 403
            assert unauth_gate.json()["report"]["issues"][0]["code"] == E_GOV_PUBLISHER_UNAUTHORIZED

            # (d) QMS 正式放行并锁定 AsBuiltRelation
            ok_gate = client.post(
                "/api/v1/workbench/quality-gate/release",
                json={"productSnId": "sn-thruster-0009", "publisherId": "qms_publisher"},
            )
            assert ok_gate.status_code == 200
            assert ok_gate.json()["passed"] is True
            assert ok_gate.json()["asBuiltRelation"]["kind"] == "AsBuiltRelation"
            assert ws.receive_json()["eventType"] == "quality_gate_released"

        # 7. Store-and-Forward 断网冲洗演练 + DEC-04 换机 + 单件质量包 + 审计核验
        saf_resp = client.post("/api/v1/ops/saf/test-cycle")
        assert saf_resp.status_code == 200
        assert saf_resp.json()["drainResult"]["drained"] == 2

        swap_resp = client.post("/api/v1/workbench/simulate", json={"mode": "swap_asset"})
        assert swap_resp.status_code == 200 and swap_resp.json()["accepted"] is True
        assert swap_resp.json()["activeAssetId"] == "asset-nutrunner-08"

        pkg = client.get("/api/v1/workbench/quality-package/sn-thruster-0009").json()
        assert pkg["summary"]["parameterCount"] == 5  # PASS + FAIL + T10 + SAF 2条
        assert pkg["summary"]["ncrCount"] == 1
        assert pkg["summary"]["gateReleaseCount"] == 1
        assert len(pkg["asBuiltRelations"]) == 1
        assert len(pkg["packageSha256"]) == 64

        aud = client.get("/api/v1/audit/verify").json()
        assert aud["valid"] is True and aud["errors"] == []

        # 8. 切换至隔离 demo 环境并核对工作台隔离
        sw = client.post("/api/v1/environment", json={"environment": "demo"})
        assert sw.status_code == 200 and sw.json()["enterprise"] == "factory-demo"
        wb_demo = client.get("/api/v1/workbench/station/role-tightening-03").json()
        assert wb_demo["activeWorkOrder"] is None
