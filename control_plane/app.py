"""轻量配置运维控制面与试点工作台 FastAPI + WebSocket 应用。"""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
import tempfile
from typing import Any

from fastapi import Body, FastAPI, File, HTTPException, Query, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from control_plane.connections import protocol_catalog
from control_plane.mcp_readonly import ReadonlyMCPServer
from control_plane.service import ControlPlaneService
from core.errors import E_CONFIG_DELETE_BLOCKED
from ledger.audit import verify_audit_chain
from pipeline.conditions import ConditionEngineError


class LiveWebSocketHub:
    """单条轻量 WebSocket 实时广播通道，推送工作台与运维告警事件。"""

    def __init__(self) -> None:
        self._connections: list[WebSocket] = []

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self._connections.append(ws)

    def disconnect(self, ws: WebSocket) -> None:
        if ws in self._connections:
            self._connections.remove(ws)

    async def broadcast(self, event_type: str, data: Any) -> None:
        dead: list[WebSocket] = []
        message = {"eventType": event_type, "data": data}
        for ws in list(self._connections):
            try:
                await ws.send_json(message)
            except Exception:  # noqa: BLE001
                dead.append(ws)
        for ws in dead:
            self.disconnect(ws)


class SwitchEnvRequest(BaseModel):
    environment: str


class AddBindingRequest(BaseModel):
    id: str
    revision: str = "rev-001"
    pointId: str
    assetId: str
    roleId: str
    protocol: str = "OPC_UA"
    protocolAddress: str
    portId: str | None = None


class StageRoleMappingRequest(BaseModel):
    roleId: str
    assetId: str
    active: bool = True


class CsvImportRequest(BaseModel):
    csvText: str


class SimulateRequest(BaseModel):
    mode: str
    customValue: float | None = None


class DisposeNcrRequest(BaseModel):
    disposition: str
    ncrStatus: str = "CLOSED"
    actor: str = "qa-engineer"
    summaryNote: str = ""


class QualityGateReleaseRequest(BaseModel):
    productSnId: str = "sn-thruster-0009"
    gateCode: str = "GATE-AIT-STATION3"
    approverId: str = "qa-lead-wang"
    publisherId: str = "qms_publisher"


class StageConditionRequest(BaseModel):
    action: str = "upsert"
    conditionId: str
    name: str | None = None
    conditionType: str = "condition.aggregate"
    pointId: str = "pt-torque-nm"
    enabled: bool = True
    description: str | None = None
    windowIntervalMs: int | None = None
    deadbandMode: str | None = None
    deadbandValue: float | None = None
    alarmType: str | None = None
    intervalBeforeAlarmMs: int | None = None


class StagePoliciesRequest(BaseModel):
    maxClockSkewMs: int | None = None
    defaultStaleThresholdMs: int | None = None
    autoNcrOnToleranceFail: bool | None = None
    maxSamples: int | None = None
    deadbandMode: str | None = None
    deadbandValue: float | None = None
    alarmType: str | None = None
    intervalBeforeAlarmMs: int | None = None


class ConditionTestReadRequest(BaseModel):
    metric: str = "RAW"
    nowIso: str | None = None
    syntheticInput: Any = None


class ReplayVcBundleRequest(BaseModel):
    bundle: dict[str, Any]
    publishToEmqx: bool = False


def create_app(*, runtime_dir: Path | None = None, initial_env: str = "test") -> FastAPI:
    """创建 FastAPI 控制面应用（测试可传入隔离 tmp runtime_dir）。"""
    svc = ControlPlaneService(runtime_dir=runtime_dir, initial_env=initial_env)
    mcp_server = ReadonlyMCPServer(svc)
    hub = LiveWebSocketHub()
    static_dir = Path(__file__).resolve().parent / "static"

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        yield
        svc.close()

    app = FastAPI(
        title="CDM_UNS 轻量配置运维控制面与试点工作台",
        version="0.2.0",
        lifespan=lifespan,
    )
    app.state.service = svc
    app.state.hub = hub

    @app.middleware("http")
    async def no_cache_static(request, call_next):  # type: ignore[no-untyped-def]
        resp = await call_next(request)
        path = request.url.path
        if path == "/" or path.startswith("/static/"):
            resp.headers["Cache-Control"] = "no-store"
        return resp

    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

    @app.get("/", include_in_schema=False)
    async def index() -> FileResponse:
        return FileResponse(static_dir / "index.html")

    @app.get("/api/v1/health")
    async def health() -> dict[str, Any]:
        audit_ok, _ = verify_audit_chain(svc.ledger.conn)
        return {
            "status": "ok",
            "environment": svc.current_env,
            "dataOrigin": svc.site_config.get("dataOrigin"),
            "authorityStatus": svc.site_config.get("authorityStatus"),
            "auditChainValid": audit_ok,
        }

    @app.post("/api/v1/environment")
    async def switch_env(req: SwitchEnvRequest) -> dict[str, Any]:
        try:
            cfg = svc.switch_environment(req.environment)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        await hub.broadcast("environment_switched", {"environment": svc.current_env})
        return {
            "environment": svc.current_env,
            "enterprise": cfg["enterprise"],
            "site": cfg["site"],
            "authorityStatus": cfg["authorityStatus"],
        }

    # --- 只读模型与 UNS 契约 ---
    @app.get("/api/v1/models")
    async def get_models() -> dict[str, Any]:
        return svc.get_readonly_models_view()

    @app.get("/api/v1/governance/overview")
    async def get_governance_overview() -> dict[str, Any]:
        return svc.get_governance_overview()

    @app.get("/api/v1/uns/topology")
    async def get_uns_topology() -> dict[str, Any]:
        return svc.get_readonly_uns_topology()

    @app.get("/api/v1/uns/live-messages")
    async def get_live_uns_messages(
        limit: int = Query(50, ge=1, le=50),
        namespace: str | None = Query(default=None),
    ) -> dict[str, Any]:
        return {"items": svc.list_live_uns_messages(limit=limit, namespace=namespace)}

    @app.get("/api/v1/connections/status")
    async def get_connections_status() -> dict[str, Any]:
        return svc.probe_connections()

    # --- 现场连接（一条连接 = 一个物理资产）：列表 / 详情 / 引用关系 / 草稿变更 ---
    @app.get("/api/v1/asset-connections/protocols")
    async def get_connection_protocols() -> dict[str, Any]:
        from control_plane.connections import ASSET_CLASS_OPTIONS, CALIBRATION_OPTIONS

        return {
            "items": protocol_catalog(),
            "assetClassOptions": ASSET_CLASS_OPTIONS,
            "calibrationOptions": CALIBRATION_OPTIONS,
        }

    @app.get("/api/v1/asset-connections")
    async def list_asset_connections() -> dict[str, Any]:
        return svc.list_asset_connections()

    @app.get("/api/v1/asset-connections/{name}")
    async def get_asset_connection(name: str) -> JSONResponse:
        try:
            return JSONResponse(status_code=200, content=svc.get_asset_connection(name))
        except ConditionEngineError as exc:
            return JSONResponse(status_code=exc.status_code, content={"errorCode": exc.code, "detail": exc.message})

    @app.get("/api/v1/asset-connections/{name}/usage")
    async def get_asset_connection_usage(name: str) -> JSONResponse:
        try:
            return JSONResponse(status_code=200, content=svc.get_asset_connection_usage(name))
        except ConditionEngineError as exc:
            return JSONResponse(status_code=exc.status_code, content={"errorCode": exc.code, "detail": exc.message})

    def _staged_response(res: dict[str, Any]) -> JSONResponse:
        if res.get("staged"):
            return JSONResponse(status_code=200, content=res)
        report = res.get("report") or {}
        issues = report.get("issues") or []
        if any(i.get("code") == E_CONFIG_DELETE_BLOCKED for i in issues):
            return JSONResponse(status_code=409, content=res)
        if any(i.get("code") == "E_NOT_FOUND" for i in issues):
            return JSONResponse(status_code=404, content=res)
        return JSONResponse(status_code=400, content=res)

    @app.post("/api/v1/config/draft/connections")
    async def stage_draft_connection(payload: dict[str, Any] = Body(...)) -> JSONResponse:
        res = svc.stage_draft_connection(payload)
        if res.get("staged"):
            await hub.broadcast("draft_updated", {"section": "assetConnections", "name": payload.get("name")})
        return _staged_response(res)

    @app.delete("/api/v1/config/draft/connections/{name}")
    async def stage_draft_connection_delete(name: str) -> JSONResponse:
        res = svc.stage_draft_connection_delete(name)
        if res.get("staged"):
            await hub.broadcast("draft_updated", {"section": "assetConnections", "name": name})
        return _staged_response(res)

    @app.post("/api/v1/config/draft/ports")
    async def stage_draft_port(payload: dict[str, Any] = Body(...)) -> JSONResponse:
        res = svc.stage_draft_port(payload)
        if res.get("staged"):
            await hub.broadcast("draft_updated", {"section": "ports", "assetId": payload.get("assetId")})
        return _staged_response(res)

    @app.post("/api/v1/config/draft/ports/csv")
    async def stage_draft_ports_csv(payload: dict[str, Any] = Body(...)) -> JSONResponse:
        res = svc.stage_draft_ports_csv(str(payload.get("assetId") or ""), str(payload.get("csvText") or ""))
        if res.get("staged"):
            await hub.broadcast("draft_updated", {"section": "ports", "assetId": payload.get("assetId")})
        return _staged_response(res)

    @app.delete("/api/v1/config/draft/bindings/{binding_id}")
    async def stage_draft_binding_delete(binding_id: str) -> JSONResponse:
        res = svc.stage_draft_binding_delete(binding_id)
        if res.get("staged"):
            await hub.broadcast("draft_updated", {"section": "pointBindings", "id": binding_id})
        return _staged_response(res)

    # --- 配置端口与 DAG 删除阻断 ---
    @app.get("/api/v1/config")
    async def get_config() -> dict[str, Any]:
        return svc.get_config_view()

    @app.post("/api/v1/config/bindings")
    async def add_binding(req: AddBindingRequest) -> JSONResponse:
        rep = svc.add_point_binding(req.model_dump())
        if not rep.passed:
            return JSONResponse(status_code=400, content={"passed": False, "report": rep.to_dict()})
        await hub.broadcast("config_updated", {"action": "UPSERT_POINT_BINDING", "bindingId": req.id})
        return JSONResponse(status_code=200, content={"passed": True, "config": svc.get_config_view()})

    @app.post("/api/v1/config/bindings/csv")
    async def import_bindings_csv(req: CsvImportRequest) -> JSONResponse:
        cnt, rep = svc.import_bindings_csv(req.csvText)
        if not rep.passed:
            return JSONResponse(status_code=400, content={"passed": False, "imported": cnt, "report": rep.to_dict()})
        await hub.broadcast("config_updated", {"action": "IMPORT_CSV_BINDINGS", "count": cnt})
        return JSONResponse(status_code=200, content={"passed": True, "imported": cnt, "config": svc.get_config_view()})

    @app.delete("/api/v1/config/nodes/{node_id}")
    async def delete_node(node_id: str) -> JSONResponse:
        rep = svc.delete_config_node(node_id)
        if not rep.passed:
            status_code = 409 if rep.has_code("E_CONFIG_DELETE_BLOCKED") else 404
            return JSONResponse(status_code=status_code, content={"passed": False, "report": rep.to_dict()})
        await hub.broadcast("config_updated", {"action": "DELETE_NODE", "nodeId": node_id})
        return JSONResponse(status_code=200, content={"passed": True, "config": svc.get_config_view()})

    # --- 草稿、结构化 Diff、自动备份、一键回滚与受控边缘规则 ---
    @app.get("/api/v1/config/draft")
    async def get_config_draft() -> dict[str, Any]:
        return svc.get_draft_view()

    @app.post("/api/v1/config/draft/bindings")
    async def stage_draft_binding(req: AddBindingRequest) -> JSONResponse:
        res = svc.stage_draft_binding(req.model_dump(exclude_none=True))
        if not res["staged"]:
            return JSONResponse(status_code=400, content=res)
        await hub.broadcast("draft_updated", {"section": "pointBindings", "id": req.id})
        return JSONResponse(status_code=200, content=res)

    @app.post("/api/v1/config/draft/role-mapping")
    async def stage_draft_role_mapping(req: StageRoleMappingRequest) -> JSONResponse:
        res = svc.stage_draft_role_mapping(role_id=req.roleId, asset_id=req.assetId, active=req.active)
        if not res["staged"]:
            return JSONResponse(status_code=400, content=res)
        await hub.broadcast("draft_updated", {"section": "assetRoleMappings", "assetId": req.assetId})
        return JSONResponse(status_code=200, content=res)

    @app.post("/api/v1/config/draft/conditions")
    async def stage_draft_condition(req: StageConditionRequest) -> JSONResponse:
        try:
            res = svc.stage_draft_condition(req.model_dump(exclude_none=True))
        except ConditionEngineError as exc:
            return JSONResponse(
                status_code=exc.status_code,
                content={"staged": False, "errorCode": exc.code, "detail": exc.message},
            )
        await hub.broadcast("draft_updated", {"section": "edgeConditions", "conditionId": req.conditionId})
        return JSONResponse(status_code=200, content=res)

    @app.post("/api/v1/config/draft/policies")
    async def stage_draft_policies(req: StagePoliciesRequest) -> JSONResponse:
        res = svc.stage_draft_policies(req.model_dump(exclude_none=True))
        if not res["staged"]:
            return JSONResponse(status_code=400, content=res)
        await hub.broadcast("draft_updated", {"section": "governancePolicies"})
        return JSONResponse(status_code=200, content=res)

    @app.post("/api/v1/config/draft/publish")
    async def publish_config_draft() -> JSONResponse:
        res = svc.publish_draft()
        if not res.get("published"):
            return JSONResponse(status_code=400, content=res)
        await hub.broadcast("config_updated", {"action": "PUBLISH_CONFIG_DRAFT"})
        return JSONResponse(status_code=200, content=res)

    @app.post("/api/v1/config/draft/discard")
    async def discard_config_draft() -> dict[str, Any]:
        res = svc.discard_draft()
        await hub.broadcast("draft_updated", {"action": "DISCARD_DRAFT"})
        return res

    @app.get("/api/v1/config/backups")
    async def list_config_backups() -> dict[str, Any]:
        return {"items": svc.list_config_backups()}

    @app.post("/api/v1/config/rollback/{backup_name}")
    async def rollback_config(backup_name: str) -> JSONResponse:
        try:
            res = svc.rollback_config(backup_name)
        except ConditionEngineError as exc:
            return JSONResponse(
                status_code=exc.status_code,
                content={"rolledBack": False, "errorCode": exc.code, "detail": exc.message},
            )
        if not res.get("rolledBack"):
            return JSONResponse(status_code=400, content=res)
        await hub.broadcast("config_updated", {"action": "ROLLBACK_CONFIG", "backupName": backup_name})
        return JSONResponse(status_code=200, content=res)

    @app.post("/api/v1/config/test-read/point/{point_id}")
    async def test_read_point(point_id: str) -> JSONResponse:
        try:
            res = svc.test_read_point(point_id)
        except ConditionEngineError as exc:
            return JSONResponse(
                status_code=exc.status_code,
                content={"errorCode": exc.code, "detail": exc.message},
            )
        return JSONResponse(status_code=200, content=res)

    @app.get("/api/v1/conditions")
    async def list_conditions() -> dict[str, Any]:
        return {"items": svc.list_conditions()}

    @app.post("/api/v1/conditions/{condition_id}/test-read")
    async def test_read_condition(condition_id: str, req: ConditionTestReadRequest | None = None) -> JSONResponse:
        body = req or ConditionTestReadRequest()
        try:
            res = svc.test_read_condition(
                condition_id,
                metric=body.metric,
                now_iso=body.nowIso,
                synthetic_input=body.syntheticInput,
            )
        except ConditionEngineError as exc:
            return JSONResponse(
                status_code=exc.status_code,
                content={"errorCode": exc.code, "detail": exc.message},
            )
        return JSONResponse(status_code=200, content=res)

    @app.get("/api/v1/conditions/{condition_id}/index")
    async def get_condition_index(condition_id: str) -> JSONResponse:
        try:
            res = svc.get_condition_index(condition_id)
        except ConditionEngineError as exc:
            return JSONResponse(
                status_code=exc.status_code,
                content={"indexSupported": False, "errorCode": exc.code, "detail": exc.message},
            )
        return JSONResponse(status_code=200, content=res)

    @app.post("/api/v1/conditions/{condition_id}/reset-index")
    async def reset_condition_index(condition_id: str) -> JSONResponse:
        try:
            res = svc.reset_condition_index(condition_id)
        except ConditionEngineError as exc:
            return JSONResponse(
                status_code=exc.status_code,
                content={"errorCode": exc.code, "detail": exc.message},
            )
        return JSONResponse(status_code=200, content=res)

    # --- 运维监测、Store-and-Forward 与审计 ---
    @app.get("/api/v1/ops/overview")
    async def ops_overview() -> dict[str, Any]:
        return {
            "environment": svc.current_env,
            "ledger": svc.ledger.get_ledger_overview(),
            "storeAndForward": svc.saf.stats(),
        }

    @app.get("/api/v1/ops/activity")
    async def ops_activity(limit: int = Query(50, ge=1, le=200)) -> dict[str, Any]:
        return {"items": svc.ledger.list_pipeline_activity(limit=limit)}

    @app.get("/api/v1/issues")
    async def ops_issues(limit: int = Query(50, ge=1, le=200)) -> dict[str, Any]:
        return {"items": svc.ledger.list_issues(limit=limit)}

    @app.post("/api/v1/ops/saf/test-cycle")
    async def test_saf_cycle() -> dict[str, Any]:
        res = svc.run_saf_resilience_cycle()
        await hub.broadcast("saf_cycle_completed", res)
        return res

    @app.post("/api/v1/ops/outbox/relay")
    async def relay_outbox() -> dict[str, Any]:
        res = svc.relay_outbox_to_emqx()
        await hub.broadcast("outbox_relayed", res)
        return res

    @app.get("/api/v1/audit")
    async def get_audit(limit: int = Query(50, ge=1, le=200)) -> dict[str, Any]:
        valid, errs = verify_audit_chain(svc.ledger.conn)
        return {"valid": valid, "errors": errs, "items": svc.ledger.list_audit_logs(limit=limit)}

    @app.get("/api/v1/audit/verify")
    async def verify_audit() -> dict[str, Any]:
        valid, errs = verify_audit_chain(svc.ledger.conn)
        return {"valid": valid, "errors": errs}

    @app.get("/api/v1/reviews/phase0")
    async def get_phase0_reviews() -> dict[str, Any]:
        return svc.get_phase0_review_summary()

    # --- 试点防错与质量包工作台 ---
    @app.post("/api/v1/workbench/work-orders/import")
    async def import_work_order_sample(file: UploadFile | None = File(default=None)) -> JSONResponse:
        if file is not None:
            suffix = Path(file.filename or "upload.xlsx").suffix or ".xlsx"
            content = await file.read()
            with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
                tmp.write(content)
                tmp_path = Path(tmp.name)
            try:
                orders, rep = svc.import_sample_work_order_excel(tmp_path)
            finally:
                tmp_path.unlink(missing_ok=True)
        else:
            orders, rep = svc.import_sample_work_order_excel()

        if not rep.passed:
            return JSONResponse(status_code=400, content={"passed": False, "report": rep.to_dict()})
        await hub.broadcast("work_order_imported", {"count": len(orders), "orders": orders})
        return JSONResponse(status_code=200, content={"passed": True, "imported": len(orders), "workOrders": orders})

    @app.get("/api/v1/workbench/station/{role_id}")
    async def get_workbench_station(role_id: str) -> dict[str, Any]:
        return svc.get_station_workbench(role_id)

    @app.post("/api/v1/workbench/simulate")
    async def simulate_station(req: SimulateRequest) -> JSONResponse:
        try:
            res = svc.simulate_station_action(mode=req.mode, custom_value=req.customValue)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        await hub.broadcast("station_simulated", {"mode": req.mode, "accepted": res["accepted"]})
        return JSONResponse(status_code=200, content=res)

    @app.post("/api/v1/workbench/replay-vc-bundle")
    async def replay_vc_bundle(req: ReplayVcBundleRequest) -> JSONResponse:
        res = svc.replay_vc_bundle(req.bundle, publish_to_emqx=req.publishToEmqx)
        if res.get("errorCode"):
            return JSONResponse(status_code=400, content=res)
        await hub.broadcast(
            "vc_bundle_replayed",
            {
                "environment": res.get("environment"),
                "scenarioMode": res.get("scenarioMode"),
                "acceptedMetricCount": res.get("acceptedMetricCount", 0),
                "rejectedCount": res.get("rejectedCount", 0),
            },
        )
        return JSONResponse(status_code=200, content=res)

    @app.post("/api/v1/workbench/ncr/{ncr_id}/dispose")
    async def dispose_ncr(ncr_id: str, req: DisposeNcrRequest) -> JSONResponse:
        updated, rep = svc.ledger.dispose_nonconformance(
            ncr_id=ncr_id,
            disposition=req.disposition,
            ncr_status=req.ncrStatus,
            actor=req.actor,
            summary_note=req.summaryNote,
        )
        if not rep.passed:
            code = 404 if rep.has_code("E_NOT_FOUND") else 400
            return JSONResponse(status_code=code, content={"passed": False, "report": rep.to_dict()})
        await hub.broadcast("ncr_disposed", {"ncrId": ncr_id, "ncrStatus": updated["ncrStatus"]})
        return JSONResponse(status_code=200, content={"passed": True, "nonconformance": updated})

    @app.post("/api/v1/workbench/quality-gate/release")
    async def release_quality_gate(req: QualityGateReleaseRequest) -> JSONResponse:
        res, rep = svc.ledger.release_quality_gate_and_as_built(
            product_sn_id=req.productSnId,
            gate_code=req.gateCode,
            approver_id=req.approverId,
            publisher_id=req.publisherId,
            site_config=svc.site_config,
            relation_registry=svc.relation_registry,
        )
        if not rep.passed:
            status_code = 403 if rep.has_code("E_GOV_PUBLISHER_UNAUTHORIZED") else 409 if rep.has_code("E_QUALITY_OPEN_NCR_BLOCKED") else 400
            return JSONResponse(status_code=status_code, content={"passed": False, "report": rep.to_dict()})
        await hub.broadcast("quality_gate_released", {"productSnId": req.productSnId, "gateCode": req.gateCode})
        return JSONResponse(status_code=200, content={"passed": True, **res})

    @app.get("/api/v1/workbench/quality-package/{product_sn_id}")
    async def export_quality_package(product_sn_id: str) -> dict[str, Any]:
        return svc.ledger.export_single_unit_quality_package(product_sn_id)

    # --- Phase 3 Wave 3A：设备型号模板 / 单向本体投影 / 只读 MCP / 只追加 FDL ---

    @app.get("/api/v1/device-profiles")
    async def list_device_profiles() -> dict[str, Any]:
        return svc.list_device_profiles()

    @app.post("/api/v1/config/draft/device-profiles")
    async def stage_draft_device_profile(payload: dict[str, Any] = Body(...)) -> JSONResponse:
        res = svc.stage_draft_device_profile(payload)
        if not res["staged"]:
            return JSONResponse(status_code=400, content=res)
        await hub.broadcast("draft_updated", {"section": "deviceProfiles"})
        return JSONResponse(status_code=200, content=res)

    @app.delete("/api/v1/config/draft/device-profiles/{profile_id}")
    async def stage_delete_device_profile(profile_id: str) -> JSONResponse:
        res = svc.stage_delete_device_profile(profile_id)
        if not res["staged"]:
            issues = (res.get("report") or {}).get("issues") or []
            code = 409 if any(i.get("code") == E_CONFIG_DELETE_BLOCKED for i in issues) else 404 if any(i.get("code") == "E_NOT_FOUND" for i in issues) else 400
            return JSONResponse(status_code=code, content=res)
        await hub.broadcast("draft_updated", {"section": "deviceProfiles", "deleted": profile_id})
        return JSONResponse(status_code=200, content=res)

    @app.post("/api/v1/config/draft/connections/instantiate")
    async def stage_instantiate_from_profile(payload: dict[str, Any] = Body(...)) -> JSONResponse:
        res = svc.stage_instantiate_from_profile(payload)
        if not res["staged"]:
            return JSONResponse(status_code=400, content=res)
        await hub.broadcast("draft_updated", {"section": "assetConnections", "instantiated": res.get("instantiated")})
        return JSONResponse(status_code=200, content=res)

    @app.get("/api/v1/projection/ontology")
    async def get_ontology_projection(format: str = Query("graph_json")) -> JSONResponse:
        try:
            data = svc.get_ontology_projection(fmt=format)
            return JSONResponse(status_code=200, content=data)
        except ValueError as exc:
            return JSONResponse(status_code=400, content={"detail": str(exc)})

    @app.get("/api/v1/mcp/tools")
    async def list_mcp_tools() -> dict[str, Any]:
        return {"readonly": True, "tools": mcp_server.list_tools()}

    @app.post("/api/v1/mcp")
    async def handle_mcp_rpc(payload: dict[str, Any] = Body(...)) -> JSONResponse:
        resp = mcp_server.handle_jsonrpc(payload)
        if resp is None:
            return JSONResponse(status_code=202, content={"accepted": True})
        return JSONResponse(status_code=200, content=resp)

    @app.get("/api/v1/fdl/records")
    async def list_fdl_records(
        limit: int = Query(100, ge=1, le=500),
        record_type: str | None = Query(None),
    ) -> dict[str, Any]:
        return svc.list_fdl_records(limit=limit, record_type=record_type)

    @app.post("/api/v1/fdl/proposals")
    async def append_fdl_proposal(payload: dict[str, Any] = Body(...)) -> JSONResponse:
        rec, rep = svc.append_fdl_proposal(payload)
        if not rep.passed:
            return JSONResponse(status_code=400, content={"appended": False, "report": rep.to_dict()})
        await hub.broadcast("fdl_appended", {"recordType": "PROPOSAL", "feedbackId": rec["feedbackId"]})
        return JSONResponse(status_code=201, content={"appended": True, "record": rec})

    @app.post("/api/v1/fdl/decisions")
    async def append_fdl_decision(payload: dict[str, Any] = Body(...)) -> JSONResponse:
        rec, rep = svc.append_fdl_decision(payload)
        if not rep.passed:
            code = 404 if rep.has_code("E_NOT_FOUND") else 400
            return JSONResponse(status_code=code, content={"appended": False, "report": rep.to_dict()})
        await hub.broadcast("fdl_appended", {"recordType": rec["recordType"], "feedbackId": rec["feedbackId"]})
        return JSONResponse(status_code=201, content={"appended": True, "record": rec})

    @app.websocket("/ws/live")
    async def ws_live(websocket: WebSocket) -> None:
        await hub.connect(websocket)
        await websocket.send_json({"eventType": "connected", "data": {"environment": svc.current_env}})
        try:
            while True:
                await websocket.receive_text()
        except WebSocketDisconnect:
            hub.disconnect(websocket)

    return app


app = create_app()
