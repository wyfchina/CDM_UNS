"""Phase 2 Wave 2C 测试：受控边缘预处理引擎、草稿 Diff/自动备份/一键回滚、Test Read、实时 UNS 与外部探活。"""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from control_plane.app import create_app
from core.config_loader import validate_site_config
from core.errors import (
    E_COND_CUSTOM_SCRIPT_FORBIDDEN,
    E_COND_TYPE_NOT_SUPPORTED,
    E_CONFIG_INVALID,
    E_POINT_ROLE_MISMATCH,
)
from pipeline.conditions import ConditionEngineError, EdgeConditionEngine

ROOT_DIR = Path(__file__).resolve().parents[1]


def test_edge_condition_engine_rules_boundaries() -> None:
    """验证 EdgeConditionEngine 的三类受控能力与禁止项（禁 custom、聚合仅标量、Time 告警无缓存）。"""
    cfg = json.loads((ROOT_DIR / "data" / "sites" / "test" / "config.json").read_text(encoding="utf-8"))

    # 1. 严禁 condition.custom 自由脚本
    with pytest.raises(ConditionEngineError) as exc_custom:
        EdgeConditionEngine(
            cfg,
            conditions=[
                {
                    "conditionId": "cond-evil",
                    "conditionType": "condition.custom",
                    "pointId": "pt-torque-nm",
                }
            ],
        )
    assert exc_custom.value.code == E_COND_CUSTOM_SCRIPT_FORBIDDEN

    # 2. condition.alarm 仅允许 Time 类型（严禁数值上下限告警替代公差门禁）
    with pytest.raises(ConditionEngineError) as exc_alarm_type:
        EdgeConditionEngine(
            cfg,
            conditions=[
                {
                    "conditionId": "cond-bad-alarm",
                    "conditionType": "condition.alarm",
                    "pointId": "pt-torque-nm",
                    "alarmType": "Numeric",
                    "intervalBeforeAlarmMs": 5000,
                }
            ],
        )
    assert exc_alarm_type.value.code == E_COND_TYPE_NOT_SUPPORTED

    # 3. 正常初始化默认 3 条受控规则并执行聚合/死区/断流测试
    engine = EdgeConditionEngine(cfg)
    engine.ingest_point_value("pt-torque-nm", 30.0, occurred_at="2026-12-17T08:00:00Z")
    engine.ingest_point_value("pt-torque-nm", 30.1, occurred_at="2026-12-17T08:00:05Z")
    engine.ingest_point_value("pt-torque-nm", 34.0, occurred_at="2026-12-17T08:00:10Z")

    agg_res = engine.test_read("cond-torque-window", metric="AVG", now_iso="2026-12-17T08:00:12Z")
    assert agg_res["status"] == "SUCCESS"
    assert agg_res["values"] == {
        "RAW": 34.0,
        "MIN": 30.0,
        "MAX": 34.0,
        "AVG": 31.3667,
        "DELTA": 4.0,
        "COUNT": 3,
    }
    assert agg_res["metadata"]["latestTimestamp"] == "2026-12-17T08:00:10Z"

    # 非标量数组输入被显式拒绝
    non_scalar_res = engine.test_read("cond-torque-window", synthetic_input=[1, 2, 3])
    assert non_scalar_res["status"] == "FAILED"
    assert non_scalar_res["errorCode"] == E_COND_TYPE_NOT_SUPPORTED

    # 死区缓存检查（30.0 放行，30.1 被 ±0.2 死区抑制，34.0 放行）
    db_idx = engine.get_index_cache("cond-torque-deadband")
    assert db_idx["size"] == 3
    assert [e["action"] for e in db_idx["entries"]] == ["FORWARDED", "SUPPRESSED", "FORWARDED"]

    # 清零聚合缓存后返回 FAILED（Empty Window）
    reset_res = engine.reset_index_cache("cond-torque-window")
    assert reset_res["clearedEntries"] == 3
    empty_res = engine.test_read("cond-torque-window", metric="RAW")
    assert empty_res["status"] == "FAILED"
    assert empty_res["errorCode"] == "E_COND_EMPTY_WINDOW"

    # 4. Time 看门狗检测与无 Index Cache 限制
    engine.ingest_point_value("pt-helium-leak-rate", 1.2e-10, occurred_at="2026-12-17T08:00:00Z")
    ok_watch = engine.test_read("cond-station-stale-alarm", now_iso="2026-12-17T08:00:05Z")
    assert ok_watch["value"]["alarmActive"] is False
    stale_watch = engine.test_read("cond-station-stale-alarm", now_iso="2026-12-17T08:00:25Z")
    assert stale_watch["value"]["alarmActive"] is True

    with pytest.raises(ConditionEngineError) as exc_no_idx:
        engine.get_index_cache("cond-station-stale-alarm")
    assert exc_no_idx.value.code == E_COND_TYPE_NOT_SUPPORTED


def test_wave2c_draft_diff_auto_backup_rollback_and_audit(tmp_path: Path) -> None:
    """验证草稿暂存、结构化 Diff、condition.custom 接口拦截、发布自动备份、一键回滚与审计链完整。"""
    app = create_app(runtime_dir=tmp_path / "runtime", initial_env="test")
    with TestClient(app) as client:
        baseline_cfg = client.get("/api/v1/config").json()
        base_bindings_n = len(baseline_cfg["pointBindings"])

        # 初始无草稿
        d0 = client.get("/api/v1/config/draft").json()
        assert d0["hasDraft"] is False

        # 暂存新连线到草稿：运行态配置此时尚未改变
        stage_b = client.post(
            "/api/v1/config/draft/bindings",
            json={
                "id": "pb-wave2c-draft-01",
                "revision": "rev-001",
                "pointId": "pt-torque-nm",
                "assetId": "asset-nutrunner-07",
                "roleId": "role-tightening-03",
                "protocol": "OPC_UA",
                "protocolAddress": "ns=2;s=Station3.DraftPort01",
            },
        )
        assert stage_b.status_code == 200
        assert stage_b.json()["staged"] is True
        assert len(client.get("/api/v1/config").json()["pointBindings"]) == base_bindings_n

        # 尝试向草稿提交 condition.custom -> 必须阻断
        bad_cond = client.post(
            "/api/v1/config/draft/conditions",
            json={
                "conditionId": "cond-custom-script",
                "conditionType": "condition.custom",
                "pointId": "pt-torque-nm",
            },
        )
        assert bad_cond.status_code == 400
        assert bad_cond.json()["errorCode"] == E_COND_CUSTOM_SCRIPT_FORBIDDEN

        # 暂存合法受控规则到草稿并核对结构化 Diff
        stage_c = client.post(
            "/api/v1/config/draft/conditions",
            json={
                "conditionId": "cond-angle-window",
                "name": "转角 20s 标量滑窗",
                "conditionType": "condition.aggregate",
                "pointId": "pt-angle-deg",
                "windowIntervalMs": 20000,
            },
        )
        assert stage_c.status_code == 200
        diff = stage_c.json()["draft"]["diff"]
        assert diff["hasChanges"] is True
        assert diff["summary"]["added"] == 2

        # 发布草稿并检查自动备份
        pub = client.post("/api/v1/config/draft/publish")
        assert pub.status_code == 200
        pub_body = pub.json()
        assert pub_body["published"] is True
        assert len(pub_body["backups"]) >= 1
        backup_name = pub_body["backups"][0]["backupName"]

        after_pub_cfg = client.get("/api/v1/config").json()
        assert len(after_pub_cfg["pointBindings"]) == base_bindings_n + 1
        assert any(c["conditionId"] == "cond-angle-window" for c in after_pub_cfg["edgeConditions"])
        assert client.get("/api/v1/config/draft").json()["hasDraft"] is False

        # 一键回滚至发布前备份快照
        rb = client.post(f"/api/v1/config/rollback/{backup_name}")
        assert rb.status_code == 200
        assert rb.json()["rolledBack"] is True
        restored_cfg = client.get("/api/v1/config").json()
        assert len(restored_cfg["pointBindings"]) == base_bindings_n

        # 审计哈希链保持完整
        aud = client.get("/api/v1/audit/verify").json()
        assert aud["valid"] is True


def test_wave2c_test_read_live_uns_connections_and_ws(tmp_path: Path) -> None:
    """验证单点位/规则 Test Read、实时 UNS 消息环形缓存、外部探活、Outbox Relay 与 WS 推送。"""
    app = create_app(runtime_dir=tmp_path / "runtime", initial_env="test")
    with TestClient(app) as client:
        # 1. 尚无样本时单点位 Test Read 如实返回 EMPTY（不伪造实时数）
        empty_pt = client.post("/api/v1/config/test-read/point/pt-torque-nm")
        assert empty_pt.status_code == 200
        assert empty_pt.json()["status"] == "EMPTY"
        assert empty_pt.json()["hasValue"] is False

        # 2. 导入工单并模拟两次拧紧采样，验证点位与条件 Test Read 及实时 UNS 消息流
        assert client.post("/api/v1/workbench/work-orders/import").status_code == 200
        sim1 = client.post("/api/v1/workbench/simulate", json={"mode": "normal_pass", "customValue": 31.8})
        sim2 = client.post("/api/v1/workbench/simulate", json={"mode": "normal_pass", "customValue": 32.4})
        assert sim1.status_code == 200 and sim1.json()["accepted"] is True
        assert sim2.status_code == 200 and sim2.json()["accepted"] is True

        pt_read = client.post("/api/v1/config/test-read/point/pt-torque-nm").json()
        assert pt_read["status"] == "SUCCESS"
        assert pt_read["hasValue"] is True
        assert pt_read["value"] == 32.4
        assert pt_read["metadata"]["roleId"] == "role-tightening-03"

        cond_read = client.post(
            "/api/v1/conditions/cond-torque-window/test-read",
            json={"metric": "DELTA"},
        ).json()
        assert cond_read["status"] == "SUCCESS"
        assert cond_read["values"]["COUNT"] == 2
        assert cond_read["values"]["DELTA"] == 0.6

        # Time 看门狗查询缓存返回 400（设计边界一致）
        alarm_idx = client.get("/api/v1/conditions/cond-station-stale-alarm/index")
        assert alarm_idx.status_code == 400
        assert alarm_idx.json()["errorCode"] == E_COND_TYPE_NOT_SUPPORTED

        # 3. 实时 UNS 消息环形观测应包含 telemetry 与 business
        live_all = client.get("/api/v1/uns/live-messages?limit=50").json()["items"]
        namespaces = {m["namespace"] for m in live_all}
        assert {"telemetry", "business"}.issubset(namespaces)

        # 4. 外部连接探活与 Outbox Relay（离线环境也不应 500）
        conn = client.get("/api/v1/connections/status")
        assert conn.status_code == 200
        conn_ids = {c["id"]: c for c in conn.json()["connections"]}
        assert set(conn_ids.keys()) == {"emqx", "iotdb", "sqlite_ledger"}
        assert conn_ids["sqlite_ledger"]["status"] == "online"

        relay = client.post("/api/v1/ops/outbox/relay")
        assert relay.status_code == 200
        assert "pendingRemaining" in relay.json()

        # 5. WebSocket 接收草稿暂存事件
        with client.websocket_connect("/ws/live") as ws:
            hello = ws.receive_json()
            assert hello["eventType"] == "connected"
            client.post(
                "/api/v1/config/draft/bindings",
                json={
                    "id": "pb-ws-draft",
                    "revision": "rev-001",
                    "pointId": "pt-torque-nm",
                    "assetId": "asset-nutrunner-07",
                    "roleId": "role-tightening-03",
                    "protocol": "OPC_UA",
                    "protocolAddress": "ns=2;s=Station3.WsDraft",
                },
            )
            ev = ws.receive_json()
            assert ev["eventType"] == "draft_updated"


def test_wave2c_port_wiring_tightening_and_role_switch(tmp_path: Path) -> None:
    """验证端口显式声明、跨设备类/越权角色/端口地址冲突硬拦截，以及 DEC-04 主备切换草稿闭环。"""
    # 1. Core 校验硬拦截：点位-角色越权（E_POINT_ROLE_MISMATCH）与资产-角色未挂接（E_CONFIG_INVALID）
    base_cfg = json.loads((ROOT_DIR / "data" / "sites" / "test" / "config.json").read_text(encoding="utf-8"))
    bad_role_cfg = json.loads(json.dumps(base_cfg))
    bad_role_cfg["manufacturingRoles"].append(
        {
            "kind": "ManufacturingRole",
            "id": "role-other-09",
            "revision": "rev-001",
            "roleCode": "role-other-09",
            "displayName": "其他工位",
            "hierarchyScope": {
                "enterprise": "factory-a",
                "site": "site-x",
                "area": "area-a",
                "workCenter": "line-1",
                "workUnit": "station-9",
            },
        }
    )
    bad_role_cfg["pointBindings"].append(
        {
            "kind": "PointBinding",
            "id": "pb-bad-role",
            "revision": "rev-001",
            "pointId": "pt-torque-nm",
            "assetId": "asset-nutrunner-07",
            "roleId": "role-other-09",
            "protocol": "OPC_UA",
            "protocolAddress": "ns=2;s=Station9.BadRole",
        }
    )
    rep_bad_role = validate_site_config(bad_role_cfg)
    assert not rep_bad_role.passed
    assert rep_bad_role.has_code(E_POINT_ROLE_MISMATCH)
    assert rep_bad_role.has_code(E_CONFIG_INVALID)

    app = create_app(runtime_dir=tmp_path / "runtime", initial_env="test")
    with TestClient(app) as client:
        cfg = client.get("/api/v1/config").json()
        # 运行态副本已补齐显式端口与兼容设备类，且未污染 data/
        assert all(len(a.get("ports", [])) > 0 for a in cfg["physicalAssets"])
        torque_pt = next(p for p in cfg["dataPoints"] if p["id"] == "pt-torque-nm")
        assert torque_pt["allowedAssetClasses"] == ["ElectricNutrunner"]

        # 2. 跨设备类误连（氦检漏仪 -> 拧紧扭矩）被核心校验拦截（HTTP 400）
        cross_class = client.post(
            "/api/v1/config/draft/bindings",
            json={
                "id": "pb-bad-cross-class",
                "revision": "rev-001",
                "pointId": "pt-torque-nm",
                "assetId": "asset-helium-02",
                "portId": "port-leak",
                "roleId": "role-tightening-03",
                "protocol": "OPC_UA",
                "protocolAddress": "ns=2;s=Station3.Helium02.LeakRate",
            },
        )
        assert cross_class.status_code == 400
        assert cross_class.json()["staged"] is False
        assert any(i["code"] == E_CONFIG_INVALID for i in cross_class.json()["report"]["issues"])

        # 3. 同一物理端口协议地址重复占用被拦截（HTTP 400）
        dup_addr = client.post(
            "/api/v1/config/draft/bindings",
            json={
                "id": "pb-dup-port-addr",
                "revision": "rev-001",
                "pointId": "pt-angle-deg",
                "assetId": "asset-nutrunner-07",
                "portId": "port-angle",
                "roleId": "role-tightening-03",
                "protocol": "OPC_UA",
                "protocolAddress": "ns=2;s=Station3.Nutrunner07.TorquePeak",
            },
        )
        assert dup_addr.status_code == 400
        assert any(i["code"] == E_CONFIG_INVALID for i in dup_addr.json()["report"]["issues"])

        # 4. DEC-04 主备切换草稿 -> Diff -> 发布 -> 自动备份 -> 一键回滚
        sw_draft = client.post(
            "/api/v1/config/draft/role-mapping",
            json={"roleId": "role-tightening-03", "assetId": "asset-nutrunner-08", "active": True},
        )
        assert sw_draft.status_code == 200
        diff_items = sw_draft.json()["draft"]["diff"]["items"]
        assert any(
            i["section"] == "assetRoleMappings" and i["changeType"] == "MODIFIED"
            for i in diff_items
        )

        pub = client.post("/api/v1/config/draft/publish").json()
        assert pub["published"] is True
        backup_name = pub["backups"][0]["backupName"]

        after_pub = client.get("/api/v1/config").json()["assetRoleMappings"]
        assert any(m["assetId"] == "asset-nutrunner-08" and m["active"] is True for m in after_pub)
        assert any(m["assetId"] == "asset-nutrunner-07" and m["active"] is False for m in after_pub)

        rb = client.post(f"/api/v1/config/rollback/{backup_name}").json()
        assert rb["rolledBack"] is True
        restored = client.get("/api/v1/config").json()["assetRoleMappings"]
        assert any(m["assetId"] == "asset-nutrunner-07" and m["active"] is True for m in restored)
        assert any(m["assetId"] == "asset-nutrunner-08" and m["active"] is False for m in restored)


def test_wave2c_asset_connections_crud_status_and_blocking(tmp_path: Path) -> None:
    """验证「一条连接 = 一个物理资产」：协议目录、列表/详情、草稿增改删、依赖阻断与状态推导。"""
    app = create_app(runtime_dir=tmp_path / "runtime", initial_env="test")
    with TestClient(app) as client:
        # 1. 协议目录：仅 4 种受控协议，字段带默认值
        cat = client.get("/api/v1/asset-connections/protocols").json()
        assert {c["protocol"] for c in cat["items"]} == {"opc.tcp", "mqtt", "modbus.tcp", "rest.client"}
        opc = next(c for c in cat["items"] if c["protocol"] == "opc.tcp")
        assert next(f for f in opc["fields"] if f["key"] == "port")["default"] == 4840

        # 2. 列表：每个资产一条连接，尚无样本时为「无数据」
        lst = client.get("/api/v1/asset-connections").json()
        assert len(lst["items"]) == 3
        assert all(r["status"] == "NO_DATA" and r["protocol"] == "opc.tcp" for r in lst["items"])
        name07 = next(r["name"] for r in lst["items"] if r["assetId"] == "asset-nutrunner-07")

        detail = client.get(f"/api/v1/asset-connections/{name07}").json()
        assert detail["settings"]["port"] == 4840 and len(detail["ports"]) == 3
        assert detail["bindingProtocol"] == "OPC_UA"
        usage = client.get(f"/api/v1/asset-connections/{name07}/usage").json()
        assert any(r["type"] == "点位绑定" for r in usage["rows"])

        # 3. 编辑写入草稿：运行态不变，列表标注「修改」；端口越界被 Core 拦截
        bad = client.post(
            "/api/v1/config/draft/connections",
            json={"originalName": name07, "name": name07, "protocol": "opc.tcp", "settings": {"port": 70000}},
        )
        assert bad.status_code == 400
        ok = client.post(
            "/api/v1/config/draft/connections",
            json={"originalName": name07, "name": name07, "description": "草稿描述", "tags": ["总装"],
                  "protocol": "opc.tcp", "settings": {"host": "10.0.0.7", "port": 4841}},
        )
        assert ok.status_code == 200 and ok.json()["staged"] is True
        row = next(r for r in client.get("/api/v1/asset-connections").json()["items"] if r["name"] == name07)
        assert row["draftState"] == "MODIFIED" and row["uri"] == "opc.tcp://10.0.0.7:4841"
        assert client.get("/api/v1/config/draft").json()["hasDraft"] is True

        # 4. 协议创建后不可改；重名被拒
        assert client.post(
            "/api/v1/config/draft/connections",
            json={"originalName": name07, "name": name07, "protocol": "mqtt", "settings": {}},
        ).status_code == 400
        assert client.post(
            "/api/v1/config/draft/connections",
            json={"name": name07, "protocol": "mqtt", "newAsset": {"assetSerialNumber": "SN-X", "assetClass": "GenericDevice"}},
        ).status_code == 400

        # 5. 新建 MQTT 连接并同步新建物理资产，挂接角色为备用
        created = client.post(
            "/api/v1/config/draft/connections",
            json={"name": "MQTT-网关-01", "description": "新建", "protocol": "mqtt", "settings": {"host": "127.0.0.1"},
                  "newAsset": {"assetSerialNumber": "SN-GW-001", "assetClass": "GenericDevice", "calibrationStatus": "VALID"},
                  "roleId": "role-tightening-03"},
        )
        assert created.status_code == 200, created.text
        items = client.get("/api/v1/asset-connections").json()["items"]
        new_row = next(r for r in items if r["name"] == "MQTT-网关-01")
        assert new_row["draftState"] == "ADDED" and new_row["protocol"] == "mqtt" and new_row["portCount"] == 0

        # 6. 端口增删：未绑定端口可增删，已被绑定的端口删除被 409 阻断
        asset_new = new_row["assetId"]
        up = client.post("/api/v1/config/draft/ports", json={
            "action": "upsert", "assetId": asset_new,
            "port": {"portId": "port-a", "portName": "测试端口", "protocolAddress": "topic/a", "compatiblePointIds": ["pt-torque-nm"]}})
        assert up.status_code == 200
        dup = client.post("/api/v1/config/draft/ports", json={
            "action": "upsert", "assetId": asset_new,
            "port": {"portId": "port-b", "protocolAddress": "topic/a", "compatiblePointIds": []}})
        assert dup.status_code == 400
        blocked_port = client.post("/api/v1/config/draft/ports", json={
            "action": "delete", "assetId": "asset-nutrunner-07", "portId": "port-torque"})
        assert blocked_port.status_code == 409
        assert client.post("/api/v1/config/draft/ports", json={
            "action": "delete", "assetId": asset_new, "portId": "port-a"}).status_code == 200

        # 7. 被点位绑定引用的连接不可删（409，列出影响范围）；无引用的新连接可删
        blocked = client.delete(f"/api/v1/config/draft/connections/{name07}")
        assert blocked.status_code == 409
        assert blocked.json()["report"]["issues"][0]["code"] == "E_CONFIG_DELETE_BLOCKED"
        assert client.delete("/api/v1/config/draft/connections/MQTT-网关-01").status_code == 200

        # 8. 绑定协议必须与连接协议一致（模拟源除外）
        mism = client.post("/api/v1/config/draft/bindings", json={
            "id": "pb-mismatch", "pointId": "pt-torque-nm", "assetId": "asset-nutrunner-07", "portId": "port-torque",
            "roleId": "role-tightening-03", "protocol": "MQTT", "protocolAddress": "ns=2;s=Station3.Mismatch"})
        assert mism.status_code == 400

        # 9. 发布草稿后生效，并可回滚
        pub = client.post("/api/v1/config/draft/publish").json()
        assert pub["published"] is True
        assert next(r for r in client.get("/api/v1/asset-connections").json()["items"] if r["name"] == name07)["uri"] == "opc.tcp://10.0.0.7:4841"

        # 10. 状态推导：有样本后该资产为「接收中」，备用资产仍「无数据」，来源为模拟演示数据
        assert client.post("/api/v1/workbench/work-orders/import").status_code == 200
        assert client.post("/api/v1/workbench/simulate", json={"mode": "normal_pass"}).json()["accepted"] is True
        rows = {r["name"]: r for r in client.get("/api/v1/asset-connections").json()["items"]}
        assert rows[name07]["status"] == "RECEIVING" and rows[name07]["sampleCount"] >= 1
        assert rows[name07]["dataOrigin"] == "synthetic_demo"
        assert client.get("/api/v1/audit/verify").json()["valid"] is True
