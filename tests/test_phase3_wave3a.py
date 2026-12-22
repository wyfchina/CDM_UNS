"""Phase 3 Wave 3A 测试：设备型号模板与一键实例化、单向本体投影、只读 MCP 与只追加 FDL。"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import sqlite3

from fastapi.testclient import TestClient
import pytest

from control_plane.app import create_app


def _ts_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def test_device_profiles_crud_delete_guard_and_instantiation(tmp_path: Path) -> None:
    app = create_app(runtime_dir=tmp_path / "runtime", initial_env="test")
    with TestClient(app) as client:
        # 1. 默认存在 2 套声明式设备模板
        res = client.get("/api/v1/device-profiles")
        assert res.status_code == 200
        items = {p["id"]: p for p in res.json()["items"]}
        assert {"dp-nutrunner-std", "dp-helium-std"} <= set(items.keys())
        assert items["dp-nutrunner-std"]["lookupMapKey"] == "nutrunner_cycle_code"

        # 2. 严禁脚本表达式进入设备模板
        bad = client.post(
            "/api/v1/config/draft/device-profiles",
            json={
                "id": "dp-bad",
                "name": "非法脚本模板",
                "assetClass": "ElectricNutrunner",
                "protocol": "opc.tcp",
                "script": "return 1;",
                "portTemplates": [
                    {"portId": "p1", "pointId": "pt-torque-nm", "addressTemplate": "ns=2;s={device}.T"}
                ],
            },
        )
        assert bad.status_code == 400

        # 3. 已被物理资产引用的模板禁止删除（HTTP 409）
        del_blocked = client.delete("/api/v1/config/draft/device-profiles/dp-nutrunner-std")
        assert del_blocked.status_code == 409

        # 4. 新增无引用自定义模板并验证可删除
        ok_add = client.post(
            "/api/v1/config/draft/device-profiles",
            json={
                "id": "dp-custom-torque",
                "name": "精简拧紧模板",
                "assetClass": "ElectricNutrunner",
                "protocol": "opc.tcp",
                "defaultPort": 4840,
                "lookupMapKey": "nutrunner_cycle_code",
                "portTemplates": [
                    {
                        "portId": "port-main",
                        "portName": "扭矩通道",
                        "pointId": "pt-torque-nm",
                        "addressTemplate": "ns=2;s=Line1.{device}.Torque",
                    }
                ],
            },
        )
        assert ok_add.status_code == 200 and ok_add.json()["staged"] is True
        del_ok = client.delete("/api/v1/config/draft/device-profiles/dp-custom-torque")
        assert del_ok.status_code == 200 and del_ok.json()["staged"] is True

        # 5. 从 dp-nutrunner-std 一键实例化新设备并发布生效
        inst = client.post(
            "/api/v1/config/draft/connections/instantiate",
            json={
                "profileId": "dp-nutrunner-std",
                "connectionName": "SN-NUT-2026-09",
                "assetSerialNumber": "SN-NUT-2026-09",
                "deviceToken": "Nutrunner09",
                "host": "192.168.10.29",
                "port": 4840,
                "roleId": "role-tightening-03",
            },
        )
        assert inst.status_code == 200 and inst.json()["staged"] is True
        assert inst.json()["instantiated"]["portCount"] == 3

        draft = client.get("/api/v1/config/draft").json()
        diff_sections = {d["section"] for d in draft["diff"]["items"]}
        assert {"physicalAssets", "assetConnections", "assetRoleMappings"} <= diff_sections

        pub = client.post("/api/v1/config/draft/publish")
        assert pub.status_code == 200 and pub.json()["published"] is True

        conn = client.get("/api/v1/asset-connections/SN-NUT-2026-09").json()
        assert conn["asset"]["deviceProfileId"] == "dp-nutrunner-std"
        addrs = {p["protocolAddress"] for p in conn["ports"]}
        assert "ns=2;s=Station3.Nutrunner09.TorquePeak" in addrs
        assert "ns=2;s=Station3.Nutrunner09.FinalAngle" in addrs
        assert "ns=2;s=Station3.Nutrunner09.PackMLState" in addrs


def test_ontology_projection_and_readonly_mcp_and_fdl_append_only(tmp_path: Path) -> None:
    app = create_app(runtime_dir=tmp_path / "runtime", initial_env="test")
    svc = app.state.service
    with TestClient(app) as client:
        # 先跑通一笔正常 + 一笔超差，生成可投影实绩、NCR、IoTDB 指针
        assert client.post("/api/v1/workbench/work-orders/import").status_code == 200
        assert client.post("/api/v1/workbench/simulate", json={"mode": "normal_pass"}).status_code == 200
        assert client.post("/api/v1/workbench/simulate", json={"mode": "leak_fail"}).status_code == 200

        # 1. 单向本体投影（GraphJSON / OpenMetadata / Neo4j Cypher）
        gj = client.get("/api/v1/projection/ontology?format=graph_json").json()
        assert gj["projectionMeta"]["readonly"] is True
        assert gj["projectionMeta"]["direction"] == "ONE_WAY_EXPORT_ONLY"
        assert gj["counts"]["nodes"] >= 3
        assert gj["counts"]["edges"] >= 3
        assert gj["counts"]["iotdbPointers"] >= 2
        assert gj["counts"]["configLineage"] >= 4

        om = client.get("/api/v1/projection/ontology?format=openmetadata").json()
        assert om["format"] == "openmetadata"
        assert om["counts"] == gj["counts"]
        assert len(om["glossaryTerms"]) == 16
        assert len(om["entities"]) == 16
        assert len(om["messagingTopics"]) >= 5

        cy = client.get("/api/v1/projection/ontology?format=neo4j_cypher").json()
        assert cy["format"] == "neo4j_cypher"
        assert "MERGE (n:" in cy["cypherScript"]
        assert "synthetic_demo" in cy["cypherScript"]

        # 2. 只读 MCP JSON-RPC 2.0
        init = client.post("/api/v1/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize"}).json()
        assert init["result"]["serverInfo"]["name"] == "cdm-uns-readonly-mcp"

        tools_res = client.post("/api/v1/mcp", json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"}).json()
        tools = tools_res["result"]["tools"]
        assert len(tools) == 6
        assert all(t["annotations"]["readOnlyHint"] is True and t["annotations"]["destructiveHint"] is False for t in tools)

        before_param_cnt = svc.ledger.get_ledger_overview()["parameterRecordCount"]
        now = _ts_now()
        for idx, (tname, targs) in enumerate(
            [
                ("cdm_list_standard_documents", {"domain": "生产工单"}),
                ("cdm_get_canonical_relations", {"object_kind": "WorkOrder"}),
                ("cdm_get_governance_gates", {}),
                ("cdm_query_product_traceability", {"product_sn_id": "sn-thruster-0009"}),
                ("cdm_query_work_order_context", {"role_id": "role-tightening-03"}),
                (
                    "cdm_validate_candidate_payload",
                    {
                        "data_class": "metric",
                        "payload": {
                            "dataClass": "metric",
                            "schemaVersion": "0.3.0",
                            "pointId": "pt-torque-nm",
                            "value": 32.0,
                            "unit": "N·m",
                            "sequenceNumber": 99,
                            "qualityCode": "Good",
                            "dataOrigin": "synthetic_demo",
                            "authorityStatus": "candidate_not_approved",
                            "occurredAt": now,
                            "receivedAt": now,
                        },
                    },
                ),
            ],
            start=10,
        ):
            call_r = client.post(
                "/api/v1/mcp",
                json={"jsonrpc": "2.0", "id": idx, "method": "tools/call", "params": {"name": tname, "arguments": targs}},
            ).json()
            assert call_r["result"]["isError"] is False
            assert call_r["result"]["structuredContent"]["readonly"] is True

        # 确认 cdm_validate_candidate_payload 未写入账本
        assert svc.ledger.get_ledger_overview()["parameterRecordCount"] == before_param_cnt

        # 未知/写工具必须被拒
        bad_tool = client.post(
            "/api/v1/mcp",
            json={"jsonrpc": "2.0", "id": 99, "method": "tools/call", "params": {"name": "write_device_cmd", "arguments": {}}},
        ).json()
        assert bad_tool["error"]["code"] == -32601

        # 3. 只追加 FDL：提案 -> 审批决断 -> 审计链完整 + 物理触发器禁止 UPDATE/DELETE
        prop = client.post(
            "/api/v1/fdl/proposals",
            json={
                "sourceActorType": "AI_AGENT",
                "actorId": "diag-agent",
                "targetKind": "MaterialLot",
                "targetId": "lot-bolt-202612",
                "summary": "检测到检漏异常关联紧固批次，建议抽检复核",
            },
        )
        assert prop.status_code == 201
        fid = prop.json()["record"]["feedbackId"]

        dec = client.post(
            "/api/v1/fdl/decisions",
            json={
                "recordType": "DECISION",
                "decisionCode": "APPROVED",
                "parentFeedbackId": fid,
                "actorId": "qa-lead-wang",
                "targetKind": "MaterialLot",
                "targetId": "lot-bolt-202612",
                "summary": "质量主管批准执行批次复检",
            },
        )
        assert dec.status_code == 201
        assert client.get("/api/v1/fdl/records").json()["count"] == 2
        assert client.get("/api/v1/audit/verify").json()["valid"] is True

        # 验证数据库触发器物理拦截 UPDATE 与 DELETE
        with pytest.raises(sqlite3.DatabaseError, match="FDL_APPEND_ONLY_VIOLATION"):
            svc.ledger.conn.execute(
                "UPDATE fdl_feedback_records SET summary = 'tampered' WHERE feedback_id = ?",
                (fid,),
            )
        with pytest.raises(sqlite3.DatabaseError, match="FDL_APPEND_ONLY_VIOLATION"):
            svc.ledger.conn.execute(
                "DELETE FROM fdl_feedback_records WHERE feedback_id = ?",
                (fid,),
            )
