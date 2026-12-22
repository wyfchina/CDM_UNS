"""验证上游标准与门禁治理面 API、多视图单据元数据、两层门禁与草稿策略流转。"""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from control_plane.app import create_app


def test_models_multiview_and_governance_overview_and_policies(tmp_path: Path) -> None:
    app = create_app(runtime_dir=tmp_path / "runtime", initial_env="test")
    with TestClient(app) as client:
        # 1. /api/v1/models 保持向后兼容字段，同时补齐中文多视图、关系图谱与结构化码表
        models = client.get("/api/v1/models").json()
        assert models["readonly"] is True
        assert models["objectCount"] == 16
        assert "nutrunner_cycle_code" in models["lookupMaps"]
        assert len(models["lookupMapTables"]) >= 3
        assert len(models["relationGraph"]["nodes"]) == 16
        assert len(models["relationGraph"]["edges"]) >= 16
        for edge in models["relationGraph"]["edges"]:
            assert edge["verbZh"] and edge["verbZh"] != edge["relationFamily"]
            assert edge["cardinalityShort"] in {"1:1", "1:N", "N:1", "M:N"}
            assert edge["verbZh"] in edge["edgeLabel"] and edge["cardinalityShort"] in edge["edgeLabel"]

        rule_edges = {r["ruleId"]: r for r in models["relationGraph"].get("ruleEdges", [])}
        assert {
            "RG-POINT-ADMISSION",
            "RG-TOLERANCE-NCR",
            "RG-NCR-BLOCK-GATE",
            "RG-GATE-BACK-ASBUILT",
            "RG-ASSET-HEALTH-INTERLOCK",
        } <= set(rule_edges.keys())
        for rid, re in rule_edges.items():
            expected_status = "planned_wave3b" if rid == "RG-ASSET-HEALTH-INTERLOCK" else "enforced"
            assert re["implementationStatus"] == expected_status
            assert re["labelZh"] and re["briefSummary"] and re["ruleName"] and re["conditionSummary"] and re["actionSummary"]

        objs_by_kind = {o["kind"]: o for o in models["objects"]}
        assert len(objs_by_kind) == 16
        for kind, obj in objs_by_kind.items():
            spec = obj.get("actionSpec")
            assert spec is not None and spec["mode"] in {"controlled_local", "upstream_readonly"}, kind
            assert spec["summary"], kind
        assert objs_by_kind["BOPRoute"]["actionSpec"]["mode"] == "upstream_readonly"
        assert len(objs_by_kind["Nonconformance"]["actionSpec"]["actions"]) >= 2
        assert len(objs_by_kind["QualityGateRelease"]["actionSpec"]["actions"]) >= 1
        assert "RG-NCR-BLOCK-GATE" in objs_by_kind["Nonconformance"]["relatedRuleIds"]

        # 校验业务视角人话元数据与单据样例完整性
        for kind, obj in objs_by_kind.items():
            biz_rows = obj.get("businessSampleRows")
            assert isinstance(biz_rows, list) and len(biz_rows) >= 2, kind
            assert all(r.get("label") and r.get("value") for r in biz_rows), kind
            spec = obj["actionSpec"]
            assert spec.get("businessSummaryZh"), kind
            for act in spec.get("actions", []):
                assert act.get("businessActionName") and act.get("businessTriggerZh"), act
                assert act.get("businessEntryZh") and act.get("businessOutcomeZh"), act
                assert isinstance(act.get("businessGatesZh"), list) and act["businessGatesZh"], act

        banned_terms = ("POST /api/", ".py::", "!=", "E_QUALITY", "Wave 3B", "Stage ")
        for re_edge in models["relationGraph"]["ruleEdges"]:
            for key in ("businessTitle", "statusLabelZh", "triggerWhenZh", "systemActionZh", "siteHandlingZh", "exampleScenarioZh"):
                assert re_edge.get(key), f"{re_edge['ruleId']} missing {key}"
            for key in ("briefSummary", "triggerWhenZh", "systemActionZh", "siteHandlingZh"):
                val = re_edge[key]
                assert not any(bad in val for bad in banned_terms), f"{re_edge['ruleId']}.{key} leaked tech token: {val}"

        wo = next(o for o in models["objects"] if o["kind"] == "WorkOrder")
        assert wo["displayName"] == "生产工单"
        assert wo["domainLabel"] == "生产工单"
        assert any(f["name"] == "workOrderCode" and f["labelZh"] == "生产工单号" for f in wo["fields"])

        # 确保全部 16 对象所有字段均具备中文释义，且代码对照表行全部为非 [object] 字符串
        for obj in models["objects"]:
            for fld in obj["fields"]:
                assert fld["description"] != "规范字段", f"{obj['kind']}.{fld['name']} 缺少中文说明"
                assert fld["labelZh"] != fld["name"], f"{obj['kind']}.{fld['name']} 缺少中文栏目名"
        for tbl in models["lookupMapTables"]:
            assert tbl["tableTitle"] != tbl["tableKey"], f"{tbl['tableKey']} 缺少中文表名"
            for row in tbl["rows"]:
                assert isinstance(row["mappedLabel"], str) and "[object" not in row["mappedLabel"]
                assert isinstance(row["meaning"], str) and "[object" not in row["meaning"]

        # 2. 触发一次 T09 拦截，验证第一层硬红线审计计数实时递增
        t09 = client.post("/api/v1/workbench/simulate", json={"mode": "t09_unknown_point"})
        assert t09.status_code == 200 and t09.json()["accepted"] is False

        gov = client.get("/api/v1/governance/overview").json()
        assert gov["standardPackage"]["packageVersion"] == "CDM v0.3.0"
        hard = {r["ruleId"]: r for r in gov["hardGuardrails"]}
        assert {"T02", "T06", "T07", "T09", "AUDIT", "COND"} <= set(hard.keys())
        assert hard["T09"]["interceptCount"] >= 1
        assert hard["AUDIT"]["status"] == "ACTIVE"
        for hr in gov["hardGuardrails"]:
            assert hr.get("businessScopeZh") and hr.get("businessMechanismZh") and hr.get("businessReasonZh"), hr["ruleId"]

        # 3. 第二层业务策略门禁：非法范围返回 400；合法修改走草稿 -> Diff -> 发布与审计
        bad_pol = client.post(
            "/api/v1/config/draft/policies",
            json={"maxClockSkewMs": 10, "defaultStaleThresholdMs": 15000, "autoNcrOnToleranceFail": True},
        )
        assert bad_pol.status_code == 400

        ok_pol = client.post(
            "/api/v1/config/draft/policies",
            json={"maxClockSkewMs": 8000, "defaultStaleThresholdMs": 20000, "autoNcrOnToleranceFail": True},
        )
        assert ok_pol.status_code == 200 and ok_pol.json()["staged"] is True

        draft = client.get("/api/v1/config/draft").json()
        assert draft["hasDraft"] is True
        diff_items = {i["itemId"]: i for i in draft["diff"]["items"]}
        assert "maxClockSkewMs" in diff_items
        assert "defaultStaleThresholdMs" in diff_items

        pub = client.post("/api/v1/config/draft/publish")
        assert pub.status_code == 200 and pub.json()["published"] is True

        gov_after = client.get("/api/v1/governance/overview").json()
        assert gov_after["effectivePolicies"]["maxClockSkewMs"] == 8000
        assert gov_after["effectivePolicies"]["defaultStaleThresholdMs"] == 20000
        assert client.get("/api/v1/audit/verify").json()["valid"] is True

        # 4. 确认静态页与 JS 返回防缓存头，避免浏览器命中旧脚本
        r_idx = client.get("/")
        assert r_idx.status_code == 200 and r_idx.headers.get("cache-control") == "no-store"
        r_js = client.get("/static/app.js")
        assert r_js.status_code == 200 and r_js.headers.get("cache-control") == "no-store"
