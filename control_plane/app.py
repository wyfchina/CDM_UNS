"""轻量配置运维控制面与试点工作台 FastAPI + WebSocket 应用。"""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
import tempfile
import time
from typing import Any
import uuid

from fastapi import Body, FastAPI, File, HTTPException, Query, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from control_plane.assembly import AssemblyPromoteError
from control_plane.authorization import authorize_action, list_roles
from control_plane.connections import protocol_catalog
from control_plane.closed_loop import ClosedLoopService
from control_plane.credentials import CredentialError
from control_plane.fdl_calibration import FDLCalibrationError
from control_plane.lot_impact import LotImpactError, LotImpactService
from control_plane.mcp_readonly import ReadonlyMCPServer
from control_plane.observability import append_structured_log, read_structured_logs
from control_plane.service import ControlPlaneService
from control_plane.validation import build_validation_status
from control_plane.version import APP_VERSION
from core.errors import E_CONFIG_DELETE_BLOCKED, E_REV_CONTENT_CONFLICT, E_REV_STALE_REVISION
from ledger.audit import verify_audit_chain, write_audit_record
from ledger.backup import backup_database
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
    actor: str | None = None
    role: str | None = None
    summaryNote: str = ""
    idempotencyKey: str | None = None


class QualityGateReleaseRequest(BaseModel):
    productSnId: str = "sn-thruster-0009"
    gateCode: str = "GATE-AIT-STATION3"
    approverId: str = "qa-lead-wang"
    actor: str | None = None
    role: str | None = None
    publisherId: str = "qms_publisher"
    idempotencyKey: str | None = None


def _clean_identity_value(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _resolve_identity_parts(
    *,
    header_actor: Any,
    header_role: Any,
    body_actor: Any,
    body_role: Any,
    actor_fallback: str | None = "",
    role_fallback: str | None = None,
) -> tuple[str, str | None, dict[str, Any] | None]:
    """统一解析请求头/请求体身份；两侧同时出现且不一致时返回冲突详情。"""
    h_actor = _clean_identity_value(header_actor)
    h_role = _clean_identity_value(header_role)
    b_actor = _clean_identity_value(body_actor)
    b_role = _clean_identity_value(body_role)
    conflict: dict[str, Any] | None = None
    if h_actor is not None and b_actor is not None and h_actor != b_actor:
        conflict = {
            "field": "actor",
            "headerActor": h_actor,
            "bodyActor": b_actor,
            "headerRole": h_role,
            "bodyRole": b_role,
        }
    elif h_role is not None and b_role is not None and h_role != b_role:
        conflict = {
            "field": "role",
            "headerActor": h_actor,
            "bodyActor": b_actor,
            "headerRole": h_role,
            "bodyRole": b_role,
        }
    if conflict is not None:
        return "", None, conflict
    actor = h_actor or b_actor or _clean_identity_value(actor_fallback) or "anonymous"
    role = h_role or b_role or _clean_identity_value(role_fallback)
    return actor, role, None


def _resolve_request_identity(
    request: Request,
    *,
    body_actor: Any = None,
    body_role: Any = None,
    actor_fallback: str | None = "",
    role_fallback: str | None = None,
) -> tuple[str, str | None, dict[str, Any] | None]:
    """请求头与请求体共用统一身份解析，返回 (actor, role, conflict)。"""
    return _resolve_identity_parts(
        header_actor=request.headers.get("X-Actor-Id"),
        header_role=request.headers.get("X-Actor-Role"),
        body_actor=body_actor,
        body_role=body_role,
        actor_fallback=actor_fallback,
        role_fallback=role_fallback,
    )


class IntegrationCallRequest(BaseModel):
    connectorId: str
    operation: str
    payload: dict[str, Any] = {}
    actor: str | None = None
    idempotencyKey: str
    maxAttempts: int = 3


class AdoptWorkOrderRequest(BaseModel):
    workOrderId: str
    actor: str | None = None
    role: str | None = None
    idempotencyKey: str | None = None


class ConfirmProductRequest(BaseModel):
    productSnId: str
    workOrderId: str | None = None
    actor: str | None = None
    role: str | None = None
    idempotencyKey: str | None = None


class StartOperationRequest(BaseModel):
    executionCode: str
    productSnId: str
    roleId: str = "role-tightening-03"
    operationDefId: str = "op-torque-seal-10"
    actor: str | None = None
    role: str | None = None
    idempotencyKey: str | None = None


class ConsumeMaterialRequest(BaseModel):
    productSnId: str
    materialLotId: str
    quantity: float
    workPointCode: str
    unitOfMeasure: str | None = None
    actor: str | None = None
    role: str | None = None
    idempotencyKey: str | None = None


class RequestInspectionRequest(BaseModel):
    inspectionId: str
    executionId: str
    productSnId: str
    inspectionType: str = "IN_PROCESS"
    inspectorId: str
    inspectionResult: str = "CONDITIONAL"
    summaryNote: str = ""
    actor: str | None = None
    role: str | None = None
    idempotencyKey: str | None = None


class RevokeQualityReleaseRequest(BaseModel):
    productSnId: str
    reason: str = ""
    actor: str | None = None
    role: str | None = None
    idempotencyKey: str | None = None


class IntegrationMappingRequest(BaseModel):
    connectorId: str
    sourcePath: str
    targetKind: str
    targetField: str
    mappingVersion: str = "v1"
    transform: dict[str, Any] = {}
    enumMap: dict[str, Any] = {}


class ConfirmMappingRequest(BaseModel):
    actor: str | None = None


class IntegrationDatasetRequest(BaseModel):
    connectorId: str
    sourceRecordId: str
    payload: dict[str, Any]
    sourceVersion: str | None = None
    syncBatchId: str | None = None
    cursor: str | None = None


class IntegrationMappingExecuteRequest(BaseModel):
    connectorId: str
    mappingVersion: str = "v1"
    actor: str | None = None
    datasetIds: list[str] | None = None


class IntegrationCandidatePromoteRequest(BaseModel):
    actor: str | None = None
    action: str | None = None
    role: str | None = None


class AssemblyConflictResolveRequest(BaseModel):
    decision: str
    contributionId: str | None = None
    reason: str = ""
    actor: str | None = None
    role: str | None = None
    idempotencyKey: str | None = None


class IntegrationSyncRequest(BaseModel):
    connectorId: str
    operation: str = "incremental-work-orders"
    payload: dict[str, Any] = {}
    cursor: str | None = None
    actor: str | None = None


class IntegrationReconcileRequest(BaseModel):
    actor: str | None = None
    resolution: str
    note: str = ""
    response: dict[str, Any] | None = None


class IntegrationResumeRequest(BaseModel):
    actor: str | None = None
    note: str = ""


class ClosedLoopRunRequest(BaseModel):
    idempotencyKey: str | None = None
    workOrderId: str | None = None
    productSnId: str | None = None
    simulatorBaseUrl: str | None = None
    simulatorApiKey: str = "sim-dev-key"
    credentialRef: str | None = None


class CredentialStoreRequest(BaseModel):
    credentialId: str
    connectorId: str
    systemKind: str | None = None
    credentialType: str = "api_key"
    label: str = ""
    secret: dict[str, Any]
    expiresAt: str | None = None


class CredentialRotateRequest(BaseModel):
    secret: dict[str, Any]
    expiresAt: str | None = None


class CredentialRevokeRequest(BaseModel):
    reason: str = ""


class RuntimeBackupRequest(BaseModel):
    label: str = "manual"


class ClosedLoopResumeRequest(BaseModel):
    actor: str | None = None


class SourceRevisionRequest(BaseModel):
    workOrderId: str
    sourceVersion: str
    payload: dict[str, Any]
    actor: str | None = None


class ClosedLoopAsyncEventRequest(BaseModel):
    envelope: dict[str, Any]
    consumerGroup: str = "closed-loop-qms"
    topic: str | None = None


class ChangeRequestCreate(BaseModel):
    title: str
    description: str = ""
    requestedBy: str = "data-steward"
    targetVersion: str | None = None


class ChangeRequestApproval(BaseModel):
    actor: str | None = None
    role: str | None = None
    effectiveFrom: str | None = None


class ChangeRequestApply(BaseModel):
    actor: str | None = None


class ChangeRequestRollback(BaseModel):
    actor: str | None = None
    backupName: str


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
        version=APP_VERSION,
        lifespan=lifespan,
    )
    app.state.service = svc
    app.state.hub = hub

    def _identity_conflict_response(
        request: Request,
        conflict: dict[str, Any],
        *,
        action: str = "",
    ) -> JSONResponse:
        append_structured_log(
            svc.runtime_dir,
            "identity_conflict",
            level="WARNING",
            method=request.method,
            path=request.url.path,
            action=action or None,
            headerActor=conflict.get("headerActor"),
            bodyActor=conflict.get("bodyActor"),
            headerRole=conflict.get("headerRole"),
            bodyRole=conflict.get("bodyRole"),
            field=conflict.get("field"),
        )
        try:
            with svc.ledger.conn:
                write_audit_record(
                    svc.ledger.conn,
                    tx_id=f"tx-{uuid.uuid4().hex[:12]}",
                    action="IDENTITY_CONFLICT_BLOCKED",
                    actor="anonymous",
                    target_kind="IdentityConflict",
                    target_id=f"{request.method} {request.url.path}",
                    target_revision=str(conflict.get("field") or "identity"),
                    before_state={
                        "path": request.url.path,
                        "method": request.method,
                        "action": action or None,
                        **conflict,
                    },
                    after_state={
                        "errorCode": "E_IDENTITY_CONFLICT",
                        "blocked": True,
                    },
                    recorded_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                )
        except Exception:  # noqa: BLE001
            append_structured_log(
                svc.runtime_dir,
                "identity_conflict_audit_failed",
                level="ERROR",
                method=request.method,
                path=request.url.path,
                action=action or None,
            )
        return JSONResponse(
            status_code=400,
            content={
                "errorCode": "E_IDENTITY_CONFLICT",
                "detail": "请求头身份与请求体身份不一致，已拒绝本次操作。",
            },
        )

    def _resolve_or_response(
        request: Request,
        *,
        body_actor: Any = None,
        body_role: Any = None,
        actor_fallback: str | None = "",
        role_fallback: str | None = None,
        action: str = "",
    ) -> tuple[str, str | None, JSONResponse | None]:
        actor, role, conflict = _resolve_request_identity(
            request,
            body_actor=body_actor,
            body_role=body_role,
            actor_fallback=actor_fallback,
            role_fallback=role_fallback,
        )
        if conflict is not None:
            return "", None, _identity_conflict_response(request, conflict, action=action)
        return actor, role, None

    def _require_api_action(
        request: Request,
        action: str,
        *,
        actor_fallback: str = "",
        role_fallback: str | None = None,
        body_actor: Any = None,
        body_role: Any = None,
    ) -> JSONResponse | None:
        actor, role, conflict = _resolve_request_identity(
            request,
            body_actor=body_actor,
            body_role=body_role,
            actor_fallback=actor_fallback or "anonymous",
            role_fallback=role_fallback,
        )
        if conflict is not None:
            return _identity_conflict_response(request, conflict, action=action)
        report = authorize_action(role, action, actor=actor)
        if report.passed:
            return None
        first = report.issues[0] if report.issues else None
        code = first.code if first else "E_AUTH_ROLE_FORBIDDEN"
        message = first.message if first else "未授权调用"
        return JSONResponse(
            status_code=403,
            content={"errorCode": code, "detail": message, "report": report.to_dict()},
        )

    @app.middleware("http")
    async def no_cache_static(request, call_next):  # type: ignore[no-untyped-def]
        resp = await call_next(request)
        path = request.url.path
        if path == "/" or path.startswith("/static/"):
            resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.middleware("http")
    async def structured_access_log(request: Request, call_next):  # type: ignore[no-untyped-def]
        started = time.perf_counter()
        request_id = (request.headers.get("X-Request-Id") or uuid.uuid4().hex[:16]).strip()
        try:
            response = await call_next(request)
        except Exception as exc:  # noqa: BLE001
            append_structured_log(
                svc.runtime_dir, "http_request", level="ERROR",
                requestId=request_id, method=request.method, path=request.url.path,
                statusCode=500, durationMs=round((time.perf_counter() - started) * 1000, 3),
                environment=svc.current_env,
                deploymentId=(svc.deployment_context or {}).get("deploymentId"),
                errorType=type(exc).__name__,
            )
            raise
        response.headers["X-Request-Id"] = request_id
        if request.url.path.startswith("/api/"):
            append_structured_log(
                svc.runtime_dir, "http_request",
                requestId=request_id, method=request.method, path=request.url.path,
                statusCode=response.status_code,
                durationMs=round((time.perf_counter() - started) * 1000, 3),
                environment=svc.current_env,
                deploymentId=(svc.deployment_context or {}).get("deploymentId"),
                actor=(request.headers.get("X-Actor-Id") or None),
                role=(request.headers.get("X-Actor-Role") or None),
            )
        return response

    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

    @app.get("/", include_in_schema=False)
    async def index() -> FileResponse:
        return FileResponse(static_dir / "index.html")

    @app.get("/api/v1/health")
    async def health() -> dict[str, Any]:
        return svc.health_report()

    @app.get("/api/v1/health/live")
    async def health_live() -> dict[str, Any]:
        return {"status": "ok", "version": APP_VERSION, "check": "liveness"}

    @app.get("/api/v1/health/ready")
    async def health_ready() -> JSONResponse:
        report = svc.health_report()
        status_code = 200 if report["status"] == "ok" else 503
        return JSONResponse(status_code=status_code, content={"status": report["status"], "check": "readiness",
                                                                "version": APP_VERSION, "checks": report["checks"]})

    # --- PC-7：候选版分级验证状态（Q14；只读公开状态，不含凭据） ---
    @app.get("/api/v1/validation/status")
    async def validation_status() -> dict[str, Any]:
        return build_validation_status(svc)

    # --- 候选版 UI：公开角色目录（仅角色标识、显示名与动作清单，不含凭据） ---
    @app.get("/api/v1/authorization/roles")
    async def authorization_roles() -> JSONResponse:
        roles = []
        for role_id, meta in sorted(list_roles().items()):
            actions = list(meta.get("actions") or [])
            roles.append({
                "roleId": role_id,
                "displayName": meta.get("displayName") or role_id,
                "actions": actions,
                "actionCount": len(actions),
            })
        return JSONResponse(status_code=200, content={"roles": roles})

    # --- PC-5：部署、凭据保护与运维管理（最小角色授权，请求头 X-Actor-Id / X-Actor-Role） ---
    @app.get("/api/v1/deployment/overview")
    async def deployment_overview_api(request: Request) -> JSONResponse:
        denied = _require_api_action(request, "ViewDeployment")
        if denied is not None:
            return denied
        return JSONResponse(status_code=200, content={
            "deployment": svc.deployment_context,
            "environment": svc.current_env,
            "version": APP_VERSION,
            "storage": {"engine": "sqlite", "singleInstance": True, "path": svc.ledger.db_path},
            "configuration": {
                "enterprise": svc.site_config.get("enterprise"),
                "site": svc.site_config.get("site"),
                "configVersion": svc.site_config.get("configVersion"),
                "scenarioId": svc.scenario.get("scenarioId"),
            },
            "health": svc.health_report(),
        })

    @app.get("/api/v1/security/credentials")
    async def list_credentials_api(request: Request) -> JSONResponse:
        denied = _require_api_action(request, "ViewSecurity")
        if denied is not None:
            return denied
        return JSONResponse(status_code=200, content={"credentials": svc.credentials.list_credentials()})

    @app.post("/api/v1/security/credentials")
    async def store_credential_api(request: Request, req: CredentialStoreRequest) -> JSONResponse:
        denied = _require_api_action(request, "ManageCredentials")
        if denied is not None:
            return denied
        actor = (request.headers.get("X-Actor-Id") or "platform-admin").strip()
        try:
            metadata = svc.credentials.store_credential(
                credential_id=req.credentialId, connector_id=req.connectorId,
                secret=req.secret, system_kind=req.systemKind, credential_type=req.credentialType,
                label=req.label, expires_at=req.expiresAt, actor=actor,
            )
        except CredentialError as exc:
            return JSONResponse(status_code=exc.status_code, content={"errorCode": exc.code, "detail": exc.message})
        append_structured_log(
            svc.runtime_dir, "credential_stored", actor=actor,
            credentialId=metadata["credentialId"], connectorId=metadata["connectorId"],
            status=metadata["status"], rotated=metadata.get("rotated"),
        )
        return JSONResponse(status_code=200, content=metadata)

    @app.post("/api/v1/security/credentials/{credential_id}/rotate")
    async def rotate_credential_api(credential_id: str, request: Request, req: CredentialRotateRequest) -> JSONResponse:
        denied = _require_api_action(request, "ManageCredentials")
        if denied is not None:
            return denied
        actor = (request.headers.get("X-Actor-Id") or "platform-admin").strip()
        existing = svc.credentials.get_metadata(credential_id)
        if existing is None:
            return JSONResponse(status_code=404, content={"errorCode": "E_CREDENTIAL_MISSING",
                                                           "detail": f"未找到连接器凭据：{credential_id}"})
        try:
            metadata = svc.credentials.store_credential(
                credential_id=credential_id, connector_id=existing["connectorId"],
                secret=req.secret, system_kind=existing.get("systemKind"),
                credential_type=existing.get("credentialType") or "api_key",
                label=existing.get("label") or "", expires_at=req.expiresAt,
                actor=actor, rotate=True,
            )
        except CredentialError as exc:
            return JSONResponse(status_code=exc.status_code, content={"errorCode": exc.code, "detail": exc.message})
        append_structured_log(
            svc.runtime_dir, "credential_rotated", actor=actor,
            credentialId=metadata["credentialId"], connectorId=metadata["connectorId"],
        )
        return JSONResponse(status_code=200, content=metadata)

    @app.post("/api/v1/security/credentials/{credential_id}/revoke")
    async def revoke_credential_api(credential_id: str, request: Request,
                                    req: CredentialRevokeRequest | None = None) -> JSONResponse:
        denied = _require_api_action(request, "ManageCredentials")
        if denied is not None:
            return denied
        actor = (request.headers.get("X-Actor-Id") or "platform-admin").strip()
        try:
            metadata = svc.credentials.revoke_credential(
                credential_id, actor=actor, reason=(req.reason if req else "")
            )
        except CredentialError as exc:
            return JSONResponse(status_code=exc.status_code, content={"errorCode": exc.code, "detail": exc.message})
        append_structured_log(
            svc.runtime_dir, "credential_revoked", actor=actor,
            credentialId=metadata["credentialId"], connectorId=metadata["connectorId"],
        )
        return JSONResponse(status_code=200, content=metadata)

    @app.post("/api/v1/ops/ledger-backups")
    async def create_ledger_backup_api(request: Request, req: RuntimeBackupRequest) -> JSONResponse:
        denied = _require_api_action(request, "BackupLedger")
        if denied is not None:
            return denied
        actor = (request.headers.get("X-Actor-Id") or "platform-admin").strip()
        try:
            with svc.ledger.conn:
                write_audit_record(
                    svc.ledger.conn,
                    tx_id=f"tx-{uuid.uuid4().hex[:12]}",
                    action="BACKUP_LEDGER",
                    actor=actor,
                    target_kind="Ledger",
                    target_id=svc.current_env,
                    target_revision=APP_VERSION,
                    before_state=None,
                    after_state={"label": req.label, "dbPath": svc.ledger.db_path},
                    recorded_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                )
            result = backup_database(svc.ledger.db_path, svc.runtime_dir / "backups" / "ledger", label=req.label)
        except Exception as exc:  # noqa: BLE001
            return JSONResponse(status_code=400, content={"errorCode": "E_BACKUP_FAILED", "detail": str(exc)})
        append_structured_log(
            svc.runtime_dir, "ledger_backup",
            actor=actor, backupPath=result["backupPath"], integrity=result["integrity"],
        )
        return JSONResponse(status_code=200, content=result)

    @app.get("/api/v1/ops/logs")
    async def structured_logs_api(request: Request, limit: int = Query(default=100, ge=1, le=1000)) -> JSONResponse:
        denied = _require_api_action(request, "ViewDeployment")
        if denied is not None:
            return denied
        return JSONResponse(status_code=200, content={"logs": read_structured_logs(svc.runtime_dir, limit=limit)})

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

    @app.get("/api/v1/scenario")
    async def get_current_scenario() -> dict[str, Any]:
        return svc.get_scenario()

    @app.get("/api/v1/scenarios")
    async def get_scenarios() -> dict[str, Any]:
        return {"items": svc.list_scenarios()}

    @app.get("/api/v1/governance/overview")
    async def get_governance_overview() -> dict[str, Any]:
        return svc.get_governance_overview()

    @app.get("/api/v1/governance/data-lineage-matrix")
    async def get_data_lineage_matrix() -> dict[str, Any]:
        return svc.get_data_lineage_matrix()

    @app.get("/api/v1/governance/change-requests")
    async def list_change_requests() -> dict[str, Any]:
        return {"items": svc.change_governance.list()}

    @app.post("/api/v1/governance/change-requests")
    async def create_change_request(req: ChangeRequestCreate) -> JSONResponse:
        return JSONResponse(status_code=201, content={"changeRequest": svc.change_governance.create(
            title=req.title, description=req.description, requested_by=req.requestedBy, target_version=req.targetVersion,
        )})

    @app.get("/api/v1/governance/change-requests/{change_id}")
    async def get_change_request(change_id: str) -> JSONResponse:
        try:
            return {"changeRequest": svc.change_governance.get(change_id)}
        except KeyError:
            return JSONResponse(status_code=404, content={"error": "change request not found"})

    @app.post("/api/v1/governance/change-requests/{change_id}/approve")
    async def approve_change_request(change_id: str, req: ChangeRequestApproval, request: Request) -> JSONResponse:
        actor, role, conflict = _resolve_or_response(
            request,
            body_actor=req.actor,
            body_role=req.role,
            actor_fallback="governance-approver",
            role_fallback="governance-approver",
            action="ApproveChangeRequest",
        )
        if conflict is not None:
            return conflict
        try:
            return {"changeRequest": svc.change_governance.approve(change_id, actor=actor, role=role, effective_from=req.effectiveFrom)}
        except KeyError:
            return JSONResponse(status_code=404, content={"error": "change request not found"})
        except ValueError as exc:
            return JSONResponse(status_code=409, content={"error": str(exc)})

    @app.post("/api/v1/governance/change-requests/{change_id}/apply")
    async def apply_change_request(change_id: str, req: ChangeRequestApply, request: Request) -> JSONResponse:
        actor, _role, conflict = _resolve_or_response(
            request,
            body_actor=req.actor,
            actor_fallback="release-manager",
            action="ApplyChangeRequest",
        )
        if conflict is not None:
            return conflict
        try:
            return {"changeRequest": svc.change_governance.apply(change_id, actor=actor)}
        except KeyError:
            return JSONResponse(status_code=404, content={"error": "change request not found"})
        except ValueError as exc:
            return JSONResponse(status_code=409, content={"error": str(exc)})

    @app.post("/api/v1/governance/change-requests/{change_id}/activate")
    async def activate_change_request(change_id: str, req: ChangeRequestApply, request: Request) -> JSONResponse:
        actor, _role, conflict = _resolve_or_response(
            request,
            body_actor=req.actor,
            actor_fallback="release-manager",
            action="ApplyChangeRequest",
        )
        if conflict is not None:
            return conflict
        try:
            return {"changeRequest": svc.change_governance.activate(change_id, actor=actor)}
        except (KeyError, ValueError) as exc:
            return JSONResponse(status_code=409, content={"error": str(exc)})

    @app.post("/api/v1/governance/change-requests/{change_id}/rollback")
    async def rollback_change_request(change_id: str, req: ChangeRequestRollback, request: Request) -> JSONResponse:
        actor, _role, conflict = _resolve_or_response(
            request,
            body_actor=req.actor,
            actor_fallback="release-manager",
            action="RollbackChangeRequest",
        )
        if conflict is not None:
            return conflict
        try:
            return {"changeRequest": svc.change_governance.rollback(change_id, actor=actor, backup_name=req.backupName)}
        except (KeyError, ValueError) as exc:
            return JSONResponse(status_code=409, content={"error": str(exc)})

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
            report_data = rep.to_dict()
            issue_codes = {item.get("code") for item in report_data.get("issues", [])}
            status_code = 409 if issue_codes & {E_REV_CONTENT_CONFLICT, E_REV_STALE_REVISION} else 400
            payload: dict[str, Any] = {"passed": False, "report": report_data}
            if report_data.get("issues"):
                payload["errorCode"] = report_data["issues"][0].get("code")
            return JSONResponse(status_code=status_code, content=payload)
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
    async def dispose_ncr(ncr_id: str, req: DisposeNcrRequest, request: Request) -> JSONResponse:
        actor, role, conflict = _resolve_or_response(
            request,
            body_actor=req.actor,
            body_role=req.role,
            actor_fallback="qa-engineer",
            action="DisposeNonconformance",
        )
        if conflict is not None:
            return conflict
        action = svc.business_actions.execute(
            "DisposeNonconformance", actor=actor, idempotency_key=req.idempotencyKey, role=role,
            request={"ncrId": ncr_id, "disposition": req.disposition, "ncrStatus": req.ncrStatus, "summaryNote": req.summaryNote},
            operation=lambda: svc.ledger.dispose_nonconformance(
                ncr_id=ncr_id, disposition=req.disposition, ncr_status=req.ncrStatus,
                actor=actor, summary_note=req.summaryNote,
            ),
        )
        if isinstance(action.result, dict) and "business" in action.result:
            updated = action.result.get("business")
            report_data = action.result.get("report") or {"passed": True, "issues": []}
        else:
            updated, rep = action.result
            report_data = rep.to_dict()
        if report_data.get("passed") is False:
            codes = {item.get("code") for item in report_data.get("issues", [])}
            if codes & {"E_AUTH_ROLE_FORBIDDEN", "E_AUTH_ROLE_UNKNOWN"}:
                code = 403
            elif "E_NOT_FOUND" in codes:
                code = 404
            else:
                code = 400
            return JSONResponse(status_code=code, content={"passed": False, "report": report_data})
        await hub.broadcast("ncr_disposed", {"ncrId": ncr_id, "ncrStatus": updated["ncrStatus"]})
        return JSONResponse(status_code=200, content={"passed": True, "nonconformance": updated, "actionId": action.action_id, "replayed": action.replayed})

    @app.post("/api/v1/workbench/quality-gate/release")
    async def release_quality_gate(req: QualityGateReleaseRequest, request: Request) -> JSONResponse:
        actor, role, conflict = _resolve_or_response(
            request,
            body_actor=req.actor,
            body_role=req.role,
            actor_fallback=req.actor or req.approverId,
            role_fallback=req.role,
            action="RequestQualityRelease",
        )
        if conflict is not None:
            return conflict
        action = svc.business_actions.execute(
            "RequestQualityRelease", actor=actor, idempotency_key=req.idempotencyKey, role=role,
            request={"productSnId": req.productSnId, "gateCode": req.gateCode, "publisherId": req.publisherId},
            operation=lambda: svc.ledger.release_quality_gate_and_as_built(
                product_sn_id=req.productSnId, gate_code=req.gateCode, approver_id=req.approverId,
                publisher_id=req.publisherId, site_config=svc.site_config,
                relation_registry=svc.relation_registry,
            ),
        )
        if isinstance(action.result, dict) and "business" in action.result:
            res, report_data = action.result.get("business"), action.result.get("report") or {"passed": True, "issues": []}
        else:
            res, rep = action.result
            report_data = rep.to_dict()
        if report_data.get("passed") is False:
            codes = {item.get("code") for item in report_data.get("issues", [])}
            if codes & {"E_GOV_PUBLISHER_UNAUTHORIZED", "E_AUTH_ROLE_FORBIDDEN", "E_AUTH_ROLE_UNKNOWN"}:
                status_code = 403
            elif "E_QUALITY_OPEN_NCR_BLOCKED" in codes:
                status_code = 409
            else:
                status_code = 400
            return JSONResponse(status_code=status_code, content={"passed": False, "report": report_data})
        await hub.broadcast("quality_gate_released", {"productSnId": req.productSnId, "gateCode": req.gateCode})
        return JSONResponse(status_code=200, content={"passed": True, **(res or {}), "actionId": action.action_id, "replayed": action.replayed})

    @app.get("/api/v1/workbench/quality-package/{product_sn_id}")
    async def export_quality_package(product_sn_id: str) -> dict[str, Any]:
        return svc.ledger.export_single_unit_quality_package(product_sn_id)

    def _action_response(action_result: Any) -> JSONResponse:
        result = action_result.result
        if isinstance(result, dict) and "business" in result:
            business = result.get("business")
            report = result.get("report") or {"passed": True, "issues": []}
        else:
            business = result
            report = {"passed": True, "issues": []}
        if report.get("passed") is False:
            codes = {item.get("code") for item in report.get("issues", [])}
            status_code = 403 if codes & {"E_AUTH_ROLE_FORBIDDEN", "E_AUTH_ROLE_UNKNOWN"} else 400
            return JSONResponse(status_code=status_code, content={"passed": False, "report": report, "actionId": action_result.action_id, "replayed": action_result.replayed})
        return JSONResponse(status_code=200, content={"passed": True, "result": business, "actionId": action_result.action_id, "replayed": action_result.replayed})

    @app.post("/api/v1/workbench/actions/adopt-work-order")
    async def adopt_work_order(req: AdoptWorkOrderRequest, request: Request) -> JSONResponse:
        actor, role, conflict = _resolve_or_response(
            request,
            body_actor=req.actor,
            body_role=req.role,
            actor_fallback="workbench-operator",
            action="AdoptWorkOrder",
        )
        if conflict is not None:
            return conflict
        return _action_response(svc.adopt_work_order(req.workOrderId, actor=actor, idempotency_key=req.idempotencyKey, role=role))

    @app.post("/api/v1/workbench/actions/confirm-product")
    async def confirm_product(req: ConfirmProductRequest, request: Request) -> JSONResponse:
        actor, role, conflict = _resolve_or_response(
            request,
            body_actor=req.actor,
            body_role=req.role,
            actor_fallback="workbench-operator",
            action="ConfirmProduct",
        )
        if conflict is not None:
            return conflict
        return _action_response(svc.confirm_product(req.productSnId, work_order_id=req.workOrderId, actor=actor, idempotency_key=req.idempotencyKey, role=role))

    @app.post("/api/v1/workbench/actions/start-operation")
    async def start_operation(req: StartOperationRequest, request: Request) -> JSONResponse:
        actor, role, conflict = _resolve_or_response(
            request,
            body_actor=req.actor,
            body_role=req.role,
            actor_fallback="workbench-operator",
            action="StartOperation",
        )
        if conflict is not None:
            return conflict
        return _action_response(svc.start_operation(req.executionCode, product_sn_id=req.productSnId, role_id=req.roleId, operation_def_id=req.operationDefId, actor=actor, idempotency_key=req.idempotencyKey, role=role))

    @app.post("/api/v1/workbench/actions/consume-material")
    async def consume_material(req: ConsumeMaterialRequest, request: Request) -> JSONResponse:
        actor, role, conflict = _resolve_or_response(
            request,
            body_actor=req.actor,
            body_role=req.role,
            actor_fallback="workbench-operator",
            action="ConsumeMaterial",
        )
        if conflict is not None:
            return conflict
        return _action_response(svc.consume_material(product_sn_id=req.productSnId, material_lot_id=req.materialLotId, quantity=req.quantity, work_point_code=req.workPointCode, actor=actor, idempotency_key=req.idempotencyKey, unit_of_measure=req.unitOfMeasure, role=role))

    @app.post("/api/v1/workbench/actions/request-inspection")
    async def request_inspection(req: RequestInspectionRequest, request: Request) -> JSONResponse:
        actor, role, conflict = _resolve_or_response(
            request,
            body_actor=req.actor,
            body_role=req.role,
            actor_fallback="quality-engineer",
            action="RequestInspection",
        )
        if conflict is not None:
            return conflict
        return _action_response(svc.request_inspection(inspection_id=req.inspectionId, execution_id=req.executionId, product_sn_id=req.productSnId, inspection_type=req.inspectionType, inspector_id=req.inspectorId, result=req.inspectionResult, summary_note=req.summaryNote, actor=actor, idempotency_key=req.idempotencyKey, role=role))

    @app.post("/api/v1/workbench/actions/revoke-quality-release")
    async def revoke_quality_release(req: RevokeQualityReleaseRequest, request: Request) -> JSONResponse:
        actor, role, conflict = _resolve_or_response(
            request,
            body_actor=req.actor,
            body_role=req.role,
            actor_fallback="qa-lead-wang",
            action="RevokeQualityRelease",
        )
        if conflict is not None:
            return conflict
        return _action_response(svc.revoke_quality_release(req.productSnId, reason=req.reason, actor=actor, idempotency_key=req.idempotencyKey, role=role))

    @app.get("/api/v1/integrations/connectors")
    async def list_integration_connectors() -> dict[str, Any]:
        return {"environment": svc.current_env, "connectors": svc.integrations.list_connectors()}

    @app.get("/api/v1/integrations/connectors/{connector_id}/health")
    async def integration_connector_health(connector_id: str) -> JSONResponse:
        try:
            result = svc.integrations.health_check(connector_id)
        except KeyError as exc:
            return JSONResponse(status_code=404, content={"passed": False, "error": str(exc)})
        return JSONResponse(status_code=200 if result.get("status") == "HEALTHY" else 503, content={"passed": result.get("status") == "HEALTHY", **result})

    @app.post("/api/v1/integrations/call")
    async def call_integration(req: IntegrationCallRequest, request: Request) -> JSONResponse:
        actor, _role, conflict = _resolve_or_response(
            request,
            body_actor=req.actor,
            actor_fallback="integration-operator",
            action="IntegrationCall",
        )
        if conflict is not None:
            return conflict
        try:
            result = svc.integrations.invoke(
                req.connectorId, req.operation, req.payload, actor=actor,
                idempotency_key=req.idempotencyKey, max_attempts=max(1, min(req.maxAttempts, 5)),
            )
        except (KeyError, ValueError) as exc:
            return JSONResponse(status_code=400, content={"passed": False, "error": str(exc)})
        passed = result.status == "SUCCEEDED"
        if result.status == "SUCCEEDED":
            status_code = 200
        elif result.status in ("PENDING", "NEEDS_RECONCILIATION"):
            status_code = 202
        elif result.status == "REJECTED":
            status_code = 409
        else:
            status_code = 502
        return JSONResponse(status_code=status_code, content={
            "passed": passed, "callId": result.call_id,
            "connectorId": result.connector_id, "operation": result.operation,
            "status": result.status, "attempts": result.attempts,
            "response": result.response, "replayed": result.replayed,
            "errorCode": result.error_code, "errorCategory": result.error_category,
            "retryable": result.retryable, "errorMessage": result.error_message,
            "operationKind": result.operation_kind, "retryHistory": result.retry_history,
            "reconciliationStatus": result.reconciliation_status,
        })

    @app.get("/api/v1/integrations/calls")
    async def list_integration_calls(
        status: str | None = None,
        connectorId: str | None = None,
        limit: int = 100,
    ) -> dict[str, Any]:
        return {"items": svc.integrations.list_calls(status=status, connector_id=connectorId, limit=limit)}

    @app.get("/api/v1/integrations/calls/{call_id}")
    async def get_integration_call(call_id: str) -> JSONResponse:
        try:
            return JSONResponse(content=svc.integrations.get_call(call_id=call_id))
        except KeyError as exc:
            return JSONResponse(status_code=404, content={"passed": False, "error": str(exc)})

    @app.post("/api/v1/integrations/calls/{call_id}/reconcile")
    async def reconcile_integration_call(call_id: str, req: IntegrationReconcileRequest, request: Request) -> JSONResponse:
        actor, _role, conflict = _resolve_or_response(
            request,
            body_actor=req.actor,
            actor_fallback="integration-operator",
            action="ReconcileIntegrationCall",
        )
        if conflict is not None:
            return conflict
        try:
            return JSONResponse(content=svc.integrations.reconcile_call(
                call_id, actor=actor, resolution=req.resolution, note=req.note, response=req.response,
            ))
        except KeyError as exc:
            return JSONResponse(status_code=404, content={"passed": False, "error": str(exc)})
        except ValueError as exc:
            return JSONResponse(status_code=400, content={"passed": False, "error": str(exc)})

    @app.post("/api/v1/integrations/calls/{call_id}/resume")
    async def resume_integration_call(call_id: str, req: IntegrationResumeRequest, request: Request) -> JSONResponse:
        actor, _role, conflict = _resolve_or_response(
            request,
            body_actor=req.actor,
            actor_fallback="integration-operator",
            action="ResumeIntegrationCall",
        )
        if conflict is not None:
            return conflict
        try:
            return JSONResponse(content=svc.integrations.resume_call(call_id, actor=actor, note=req.note))
        except KeyError as exc:
            return JSONResponse(status_code=404, content={"passed": False, "error": str(exc)})
        except ValueError as exc:
            return JSONResponse(status_code=400, content={"passed": False, "error": str(exc)})

    @app.get("/api/v1/integrations/mappings")
    async def list_integration_mappings(
        connectorId: str | None = None,
        mappingVersion: str | None = None,
        targetKind: str | None = None,
    ) -> dict[str, Any]:
        return {"items": svc.integrations.list_mappings(connectorId, mapping_version=mappingVersion, target_kind=targetKind)}

    @app.post("/api/v1/integrations/mappings/validate")
    async def validate_integration_mapping(req: IntegrationMappingRequest) -> JSONResponse:
        validation = svc.integrations.validate_mapping_definition(
            req.connectorId, req.sourcePath, req.targetKind, req.targetField,
            mapping_version=req.mappingVersion, transform=req.transform, enum_map=req.enumMap,
        )
        return JSONResponse(status_code=200 if validation["passed"] else 422, content=validation)

    @app.post("/api/v1/integrations/mappings/execute")
    async def execute_integration_mapping(req: IntegrationMappingExecuteRequest, request: Request) -> JSONResponse:
        actor, _role, conflict = _resolve_or_response(
            request,
            body_actor=req.actor,
            actor_fallback="data-steward",
            action="ExecuteIntegrationMapping",
        )
        if conflict is not None:
            return conflict
        try:
            result = svc.integrations.execute_mapping(
                req.connectorId, mapping_version=req.mappingVersion, actor=actor, dataset_ids=req.datasetIds,
            )
        except KeyError as exc:
            return JSONResponse(status_code=404, content={"passed": False, "error": str(exc)})
        except ValueError as exc:
            return JSONResponse(status_code=400, content={"passed": False, "error": str(exc)})
        return JSONResponse(status_code=200, content=result)

    @app.get("/api/v1/integrations/candidates")
    async def list_integration_candidates(
        connectorId: str | None = None,
        status: str | None = None,
        targetKind: str | None = None,
    ) -> dict[str, Any]:
        return {"items": svc.integrations.list_candidates(connector_id=connectorId, status=status, target_kind=targetKind)}

    @app.get("/api/v1/integrations/candidates/{candidate_id}")
    async def get_integration_candidate(candidate_id: str) -> JSONResponse:
        try:
            return JSONResponse(content=svc.integrations.get_candidate(candidate_id))
        except KeyError as exc:
            return JSONResponse(status_code=404, content={"passed": False, "error": str(exc)})

    @app.post("/api/v1/integrations/candidates/{candidate_id}/promote")
    async def promote_integration_candidate(
        candidate_id: str, req: IntegrationCandidatePromoteRequest, request: Request
    ) -> JSONResponse:
        denied = _require_api_action(
            request,
            "PromoteIntegrationCandidate",
            actor_fallback="data-steward",
            body_actor=req.actor,
            body_role=req.role,
        )
        if denied is not None:
            return denied
        actor, role, conflict = _resolve_or_response(
            request,
            body_actor=req.actor,
            body_role=req.role,
            actor_fallback="data-steward",
            action="PromoteIntegrationCandidate",
        )
        if conflict is not None:
            return conflict
        try:
            result = svc.integrations.promote_candidate(
                candidate_id,
                actor=actor,
                action=req.action,
                role=role,
                enforce_authorization=True,
            )
        except PermissionError as exc:
            return JSONResponse(
                status_code=403,
                content={"passed": False, "errorCode": "E_AUTH_ROLE_FORBIDDEN", "error": str(exc)},
            )
        except AssemblyPromoteError as exc:
            return JSONResponse(
                status_code=409,
                content={
                    "passed": False,
                    "errorCode": exc.error_code,
                    "error": exc.message,
                    "quarantineId": exc.quarantine_id,
                    "assembly": exc.assembly,
                },
            )
        except KeyError as exc:
            return JSONResponse(status_code=404, content={"passed": False, "error": str(exc)})
        except ValueError as exc:
            status_code = 409 if "权威归属矩阵" in str(exc) else 400
            return JSONResponse(status_code=status_code, content={"passed": False, "error": str(exc)})
        return JSONResponse(
            content={
                "passed": True,
                "outcome": result.get("outcome"),
                "candidate": result,
                "assembly": result.get("assembly"),
            }
        )

    @app.get("/api/v1/integrations/assemblies")
    async def list_integration_assemblies(
        targetKind: str | None = Query(default=None), status: str | None = Query(default=None)
    ) -> dict[str, Any]:
        return svc.integrations.list_assemblies(target_kind=targetKind, status=status)

    @app.get("/api/v1/integrations/assemblies/{target_kind}/{target_id}")
    async def get_integration_assembly(target_kind: str, target_id: str) -> JSONResponse:
        try:
            return JSONResponse(content=svc.integrations.get_assembly(target_kind, target_id))
        except KeyError as exc:
            return JSONResponse(status_code=404, content={"passed": False, "error": str(exc)})

    @app.post("/api/v1/integrations/assemblies/{target_kind}/{target_id}/resolve-conflict")
    async def resolve_integration_assembly_conflict(
        target_kind: str,
        target_id: str,
        req: AssemblyConflictResolveRequest,
        request: Request,
    ) -> JSONResponse:
        denied = _require_api_action(
            request,
            "ResolveAssemblyConflict",
            actor_fallback="governance-approver",
            body_actor=req.actor,
            body_role=req.role,
        )
        if denied is not None:
            return denied
        actor, role, conflict = _resolve_or_response(
            request,
            body_actor=req.actor,
            body_role=req.role,
            actor_fallback="governance-approver",
            action="ResolveAssemblyConflict",
        )
        if conflict is not None:
            return conflict
        idempotency_key = req.idempotencyKey or f"resolve-{target_kind}-{target_id}-{uuid.uuid4().hex[:12]}"
        try:
            action_result = svc.business_actions.execute(
                "ResolveAssemblyConflict",
                actor=actor,
                idempotency_key=idempotency_key,
                role=role,
                request={
                    "targetKind": target_kind,
                    "targetId": target_id,
                    "decision": req.decision,
                    "contributionId": req.contributionId,
                    "reason": req.reason,
                },
                operation=lambda: svc.integrations.resolve_assembly_conflict(
                    target_kind,
                    target_id,
                    decision=req.decision,
                    contribution_id=req.contributionId,
                    reason=req.reason,
                    actor=actor,
                    idempotency_key=idempotency_key,
                ),
            )
        except AssemblyPromoteError as exc:
            return JSONResponse(
                status_code=409,
                content={
                    "passed": False,
                    "errorCode": exc.error_code,
                    "error": exc.message,
                    "quarantineId": exc.quarantine_id,
                    "assembly": exc.assembly,
                },
            )
        except KeyError as exc:
            return JSONResponse(status_code=404, content={"passed": False, "error": str(exc)})
        except ValueError as exc:
            return JSONResponse(status_code=400, content={"passed": False, "error": str(exc)})
        if action_result.status == "REJECTED":
            report = (action_result.result or {}).get("report") if isinstance(action_result.result, dict) else None
            first = (report or {}).get("issues", [{}])[0] if isinstance(report, dict) else {}
            return JSONResponse(
                status_code=403,
                content={
                    "passed": False,
                    "errorCode": first.get("code", "E_AUTH_ROLE_FORBIDDEN"),
                    "error": first.get("message", "未授权裁决拼装冲突"),
                    "report": report,
                },
            )
        payload = action_result.result if isinstance(action_result.result, dict) else {"passed": True, "result": action_result.result}
        payload = dict(payload)
        payload["actionId"] = action_result.action_id
        payload["replayed"] = action_result.replayed
        return JSONResponse(status_code=200, content=payload)

    @app.get("/api/v1/ledger/objects/{target_kind}/{target_id}/revisions/{revision}/provenance")
    async def get_object_revision_provenance(target_kind: str, target_id: str, revision: str) -> JSONResponse:
        try:
            return JSONResponse(
                content=svc.integrations.get_revision_provenance(target_kind, target_id, revision)
            )
        except KeyError as exc:
            return JSONResponse(status_code=404, content={"passed": False, "error": str(exc)})

    @app.get("/api/v1/integrations/quarantine")
    async def list_integration_quarantine(connectorId: str | None = None, status: str | None = None) -> dict[str, Any]:
        return {"items": svc.integrations.list_quarantine(connector_id=connectorId, status=status)}

    @app.get("/api/v1/integrations/sync/batches")
    async def list_integration_sync_batches(connectorId: str | None = None, limit: int = 100) -> dict[str, Any]:
        return {"items": svc.integrations.list_sync_batches(connectorId, limit=limit)}

    @app.get("/api/v1/integrations/sync/cursors")
    async def get_integration_sync_cursor(connectorId: str) -> dict[str, Any]:
        return svc.integrations.get_sync_cursor(connectorId)

    @app.post("/api/v1/integrations/sync/incremental")
    async def run_integration_incremental_sync(req: IntegrationSyncRequest, request: Request) -> JSONResponse:
        actor, _role, conflict = _resolve_or_response(
            request,
            body_actor=req.actor,
            actor_fallback="integration-operator",
            action="IntegrationIncrementalSync",
        )
        if conflict is not None:
            return conflict
        try:
            result = svc.integrations.sync_incremental(
                req.connectorId, operation=req.operation, payload=req.payload, cursor=req.cursor, actor=actor,
            )
        except KeyError as exc:
            return JSONResponse(status_code=404, content={"passed": False, "error": str(exc)})
        except ValueError as exc:
            return JSONResponse(status_code=400, content={"passed": False, "error": str(exc)})
        failed = result["batch"].get("status") == "FAILED"
        return JSONResponse(status_code=502 if failed else 200, content=result)

    @app.post("/api/v1/integrations/mappings")
    async def create_integration_mapping(req: IntegrationMappingRequest) -> JSONResponse:
        try:
            return JSONResponse(status_code=201, content={"mapping": svc.integrations.save_mapping(
                connector_id=req.connectorId, source_path=req.sourcePath, target_kind=req.targetKind,
                target_field=req.targetField, transform=req.transform, enum_map=req.enumMap,
                mapping_version=req.mappingVersion,
            )})
        except Exception as exc:  # noqa: BLE001
            return JSONResponse(status_code=400, content={"passed": False, "error": str(exc)})

    @app.post("/api/v1/integrations/mappings/{mapping_id}/confirm")
    async def confirm_integration_mapping(mapping_id: str, req: ConfirmMappingRequest, request: Request) -> JSONResponse:
        actor, _role, conflict = _resolve_or_response(
            request,
            body_actor=req.actor,
            actor_fallback="data-steward",
            action="ConfirmIntegrationMapping",
        )
        if conflict is not None:
            return conflict
        try:
            return {"mapping": svc.integrations.confirm_mapping(mapping_id, actor=actor)}
        except KeyError as exc:
            return JSONResponse(status_code=404, content={"passed": False, "error": str(exc)})
        except ValueError as exc:
            return JSONResponse(status_code=400, content={"passed": False, "error": str(exc)})

    @app.post("/api/v1/integrations/datasets")
    async def ingest_integration_dataset(req: IntegrationDatasetRequest) -> JSONResponse:
        try:
            dataset = svc.integrations.ingest_dataset(
                connector_id=req.connectorId, source_record_id=req.sourceRecordId, payload=req.payload,
                source_version=req.sourceVersion, sync_batch_id=req.syncBatchId, cursor=req.cursor,
            )
        except (KeyError, ValueError) as exc:
            return JSONResponse(status_code=400, content={"passed": False, "error": str(exc)})
        return JSONResponse(status_code=201, content={"dataset": dataset, "duplicate": bool(dataset.get("duplicate"))})

    @app.get("/api/v1/integrations/datasets")
    async def list_integration_datasets(
        connectorId: str | None = None,
        sourceRecordId: str | None = None,
        sourceVersion: str | None = None,
    ) -> dict[str, Any]:
        return {"items": svc.integrations.list_datasets(
            connector_id=connectorId, source_record_id=sourceRecordId, source_version=sourceVersion,
        )}

    @app.get("/api/v1/integrations/instant-analysis")
    async def instant_integration_analysis(connectorId: str | None = None) -> dict[str, Any]:
        return svc.integrations.instant_analysis(connectorId)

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

    # --- Wave 3：只读 UDL / FDL 与外部编号映射接口 ---
    @app.get("/api/v1/anchor-bundle")
    async def get_anchor_bundle(
        site_id: str | None = Query(None, alias="siteId"),
        temporal_group: str = Query("historical_current_state", alias="temporalGroup"),
        as_of: str | None = Query(None, alias="asOf"),
        allow_non_production: bool = Query(False, alias="allowNonProduction"),
    ) -> JSONResponse:
        from control_plane.anchor_bundle import AnchorBundleError

        try:
            bundle = svc.get_anchor_bundle(
                site_id=site_id,
                temporal_group=temporal_group,
                as_of=as_of,
                allow_non_production=allow_non_production,
            )
        except AnchorBundleError as exc:
            return JSONResponse(
                status_code=400,
                content={"errorCode": exc.code, "message": exc.message, "path": exc.path},
            )
        return JSONResponse(status_code=200, content=bundle)

    @app.post("/api/v1/anchor-bundle/verify")
    async def verify_anchor_bundle_api(payload: Any = Body(...)) -> dict[str, Any]:
        report = svc.verify_anchor_bundle(payload)
        return {"valid": report.passed, "report": report.to_dict()}

    @app.get("/api/v1/external-id-maps")
    async def list_external_id_maps_api(
        external_system: str | None = Query(None, alias="externalSystem"),
        external_id: str | None = Query(None, alias="externalId"),
        target_kind: str | None = Query(None, alias="targetKind"),
        target_id: str | None = Query(None, alias="targetId"),
    ) -> dict[str, Any]:
        items = svc.list_external_id_maps(
            external_system=external_system,
            external_id=external_id,
            target_kind=target_kind,
            target_id=target_id,
        )
        return {"count": len(items), "items": items}

    @app.post("/api/v1/external-id-maps/validate")
    async def validate_external_id_maps_api(payload: Any = Body(...)) -> dict[str, Any]:
        records = payload.get("items") if isinstance(payload, dict) else payload
        report = svc.validate_external_id_maps(records)
        return {"valid": report.passed, "report": report.to_dict()}

    @app.get("/api/v1/fdl/calibration")
    async def get_fdl_calibration_api(
        window_start: str | None = Query(None, alias="windowStart"),
        window_end: str | None = Query(None, alias="windowEnd"),
        role_id: str | None = Query(None, alias="roleId"),
        operation_def_id: str | None = Query(None, alias="operationDefId"),
        allow_non_production: bool = Query(False, alias="allowNonProduction"),
    ) -> JSONResponse:
        """只读返回现场实绩校准包：当仅按 `operationDefId` 过滤且存在设备级 `unitMode="Changeover"` 状态帧时，结果会保留设备级 `operationDefId=None` 换型桶。"""
        try:
            feed = svc.get_fdl_calibration(
                window_start=window_start,
                window_end=window_end,
                role_id=role_id,
                operation_def_id=operation_def_id,
                allow_non_production=allow_non_production,
            )
        except FDLCalibrationError as exc:
            return JSONResponse(
                status_code=400,
                content={"errorCode": exc.code, "report": exc.report.to_dict()},
            )
        return JSONResponse(status_code=200, content=feed)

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

    # --- PC-4：可配置单件制造闭环、故障恢复与制造履历 ---

    def _closed_loop(simulator_base_url: str | None = None, simulator_api_key: str | None = None,
                     credential_ref: str | None = None) -> ClosedLoopService:
        return ClosedLoopService(
            svc, simulator_base_url=simulator_base_url, simulator_api_key=simulator_api_key,
            credential_ref=credential_ref,
        )

    @app.get("/api/v1/closed-loop/config")
    async def closed_loop_config() -> JSONResponse:
        loop = _closed_loop()
        try:
            return JSONResponse(status_code=200, content=loop.config_summary())
        except ValueError as exc:
            return JSONResponse(status_code=400, content={"passed": False, "error": str(exc)})

    @app.get("/api/v1/closed-loop/runs")
    async def closed_loop_list_runs(limit: int = Query(20, ge=1, le=100)) -> JSONResponse:
        loop = _closed_loop()
        try:
            items = loop.list_runs(limit=limit)
        finally:
            loop.close()
        return JSONResponse(status_code=200, content={"environment": svc.current_env, "items": items})

    @app.post("/api/v1/closed-loop/run")
    async def closed_loop_run(request: Request, req: ClosedLoopRunRequest) -> JSONResponse:
        denied = _require_api_action(request, "RunClosedLoop")
        if denied is not None:
            return denied
        loop = _closed_loop(req.simulatorBaseUrl, req.simulatorApiKey, req.credentialRef)
        try:
            result = loop.run(idempotency_key=req.idempotencyKey, work_order_id=req.workOrderId,
                              product_sn_id=req.productSnId)
        except (KeyError, ValueError) as exc:
            return JSONResponse(status_code=400, content={"passed": False, "error": str(exc)})
        except CredentialError as exc:
            return JSONResponse(status_code=exc.status_code, content={"errorCode": exc.code, "detail": exc.message})
        finally:
            loop.close()
        return JSONResponse(status_code=200, content=result)

    @app.post("/api/v1/closed-loop/runs/{run_id}/resume")
    async def closed_loop_resume(run_id: str, request: Request, req: ClosedLoopResumeRequest) -> JSONResponse:
        denied = _require_api_action(
            request,
            "ResumeClosedLoop",
            body_actor=req.actor,
            actor_fallback="workbench-operator",
        )
        if denied is not None:
            return denied
        actor, _role, conflict = _resolve_or_response(
            request,
            body_actor=req.actor,
            actor_fallback="workbench-operator",
            action="ResumeClosedLoop",
        )
        if conflict is not None:
            return conflict
        loop = _closed_loop()
        try:
            result = loop.resume(run_id, actor=actor)
        except KeyError as exc:
            return JSONResponse(status_code=404, content={"passed": False, "error": str(exc)})
        except ValueError as exc:
            return JSONResponse(status_code=400, content={"passed": False, "error": str(exc)})
        finally:
            loop.close()
        return JSONResponse(status_code=200, content=result)

    @app.get("/api/v1/closed-loop/runs/{run_id}")
    async def closed_loop_get_run(run_id: str) -> JSONResponse:
        loop = _closed_loop()
        try:
            result = loop._get_run(run_id)
        except KeyError as exc:
            return JSONResponse(status_code=404, content={"passed": False, "error": str(exc)})
        finally:
            loop.close()
        return JSONResponse(status_code=200, content=result)

    @app.post("/api/v1/closed-loop/source-revisions")
    async def closed_loop_source_revision(request: Request, req: SourceRevisionRequest) -> JSONResponse:
        denied = _require_api_action(
            request,
            "ApplySourceRevision",
            body_actor=req.actor,
            actor_fallback="data-steward",
        )
        if denied is not None:
            return denied
        actor, _role, conflict = _resolve_or_response(
            request,
            body_actor=req.actor,
            actor_fallback="data-steward",
            action="ApplySourceRevision",
        )
        if conflict is not None:
            return conflict
        loop = _closed_loop()
        try:
            result = loop.apply_work_order_source_revision(
                req.workOrderId, req.payload, source_version=req.sourceVersion, actor=actor
            )
        except KeyError as exc:
            return JSONResponse(status_code=404, content={"passed": False, "error": str(exc)})
        except ValueError as exc:
            return JSONResponse(status_code=400, content={"passed": False, "error": str(exc)})
        finally:
            loop.close()
        return JSONResponse(status_code=200, content=result)

    @app.post("/api/v1/closed-loop/async-events")
    async def closed_loop_async_event(request: Request, req: ClosedLoopAsyncEventRequest) -> JSONResponse:
        denied = _require_api_action(request, "IngestAsyncEvent")
        if denied is not None:
            return denied
        loop = _closed_loop()
        try:
            result = loop.handle_async_event(
                req.envelope, consumer_group=req.consumerGroup, topic=req.topic
            )
        except (KeyError, ValueError) as exc:
            return JSONResponse(status_code=400, content={"passed": False, "error": str(exc)})
        finally:
            loop.close()
        return JSONResponse(status_code=200, content=result)

    @app.get("/api/v1/traceability/products")
    async def list_product_manufacturing_histories(limit: int = Query(100, ge=1, le=500)) -> JSONResponse:
        work_orders = {str(obj.get("id")): obj for obj in svc._current_objects("WorkOrder")}
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        for product in svc._current_objects("ProductSN"):
            product_id = str(product.get("id") or "").strip()
            if not product_id or product_id in seen:
                continue
            seen.add(product_id)
            work_order_ref = product.get("workOrderRef") if isinstance(product.get("workOrderRef"), dict) else {}
            work_order_id = str(work_order_ref.get("id") or product.get("workOrderId") or "")
            work_order = work_orders.get(work_order_id) or {}
            items.append({
                "productSnId": product_id,
                "workOrderId": work_order_id or None,
                "workOrderCode": work_order.get("workOrderCode") or product.get("workOrderCode"),
                "productCode": work_order.get("productCode") or product.get("productCode"),
                "lifecycleState": product.get("lifecycleState"),
                "flowStage": product.get("flowStage"),
                "sourceVersion": product.get("sourceVersion"),
            })
        items.sort(key=lambda item: item["productSnId"])
        return JSONResponse(status_code=200, content={"environment": svc.current_env, "items": items[:limit]})

    @app.get("/api/v1/traceability/products/{product_sn_id}")
    async def get_product_manufacturing_history(product_sn_id: str) -> JSONResponse:
        loop = _closed_loop()
        try:
            result = loop.product_history(product_sn_id)
        except KeyError as exc:
            return JSONResponse(status_code=404, content={"passed": False, "error": str(exc)})
        finally:
            loop.close()
        return JSONResponse(status_code=200, content=result)

    # --- BL-002 / v0.4：单件产品 3D 履历只读可视化接口（严禁写入账本或审计链） ---

    @app.get("/api/v1/visualization/catalog")
    async def get_visualization_catalog() -> JSONResponse:
        from control_plane.visualization import (
            VisualizationError,
            list_visual_catalog,
            resolve_visual_assets_dir,
        )

        try:
            assets_dir = resolve_visual_assets_dir(runtime_dir=svc.runtime_dir)
            result = list_visual_catalog(assets_dir=assets_dir)
        except VisualizationError as exc:
            return JSONResponse(
                status_code=exc.status_code,
                content={"errorCode": exc.code, "detail": exc.message, "details": exc.details},
            )
        return JSONResponse(status_code=200, content=result)

    @app.get("/api/v1/visualization/products/{product_sn_id}")
    async def get_product_visual_view(
        product_sn_id: str,
        asset_id: str | None = Query(default=None, alias="assetId"),
    ) -> JSONResponse:
        from control_plane.visualization import VisualizationError, build_product_visual_view

        try:
            result = build_product_visual_view(svc, product_sn_id, asset_id=asset_id)
        except VisualizationError as exc:
            return JSONResponse(
                status_code=exc.status_code,
                content={"errorCode": exc.code, "detail": exc.message, "details": exc.details},
            )
        return JSONResponse(status_code=200, content=result)

    @app.get(
        "/api/v1/visualization/assets/{asset_id}/{asset_version}/{file_name}",
        response_model=None,
    )
    async def get_visualization_asset_file(
        asset_id: str,
        asset_version: str,
        file_name: str,
    ) -> FileResponse | JSONResponse:
        from control_plane.visualization import (
            VisualizationError,
            resolve_static_asset_file,
            resolve_visual_assets_dir,
        )

        try:
            assets_dir = resolve_visual_assets_dir(runtime_dir=svc.runtime_dir)
            file_path, media_type, etag = resolve_static_asset_file(
                assets_dir=assets_dir,
                asset_id=asset_id,
                asset_version=asset_version,
                file_name=file_name,
            )
        except VisualizationError as exc:
            return JSONResponse(
                status_code=exc.status_code,
                content={"errorCode": exc.code, "detail": exc.message, "details": exc.details},
            )
        return FileResponse(
            file_path,
            media_type=media_type,
            headers={"ETag": etag, "Cache-Control": "public, max-age=300"},
        )

    # --- PC-6：第二业务场景（物料批次影响分析）局部适配器 HTTP 边界 ---

    def _lot_impact() -> LotImpactService:
        return LotImpactService(svc)

    def _lot_headers(request: Request) -> tuple[str, str | None]:
        actor = (request.headers.get("X-Actor-Id") or "lot-controller-1").strip()
        role = (request.headers.get("X-Actor-Role") or "").strip() or None
        return actor, role

    def _lot_error_response(exc: LotImpactError) -> JSONResponse:
        content: dict[str, Any] = {"errorCode": exc.code, "detail": exc.message}
        if exc.details is not None:
            content["details"] = exc.details
        return JSONResponse(status_code=exc.status_code, content=content)

    @app.post("/api/v1/lot-impact/sync")
    async def lot_impact_sync(request: Request, payload: dict[str, Any] | None = Body(default=None)) -> JSONResponse:
        denied = _require_api_action(request, "AssessLotImpact")
        if denied is not None:
            return denied
        body = payload or {}
        actor, role = _lot_headers(request)
        adapter: LotImpactService | None = None
        try:
            adapter = _lot_impact()
            result = adapter.sync_lot(
                body.get("lotId"), actor=actor, role=role, idempotency_key=body.get("idempotencyKey"),
            )
        except LotImpactError as exc:
            return _lot_error_response(exc)
        finally:
            if adapter is not None:
                adapter.close()
        return JSONResponse(status_code=200, content=result)

    @app.post("/api/v1/lot-impact/lots/{lot_id}/assess")
    async def lot_impact_assess(lot_id: str, request: Request) -> JSONResponse:
        denied = _require_api_action(request, "AssessLotImpact")
        if denied is not None:
            return denied
        actor, role = _lot_headers(request)
        adapter: LotImpactService | None = None
        try:
            adapter = _lot_impact()
            result = adapter.assess_lot(lot_id, actor=actor, role=role)
        except LotImpactError as exc:
            return _lot_error_response(exc)
        finally:
            if adapter is not None:
                adapter.close()
        return JSONResponse(status_code=200, content=result)

    @app.get("/api/v1/lot-impact/lots")
    async def lot_impact_list(request: Request, limit: int = Query(50, ge=1, le=200)) -> JSONResponse:
        denied = _require_api_action(request, "ViewLotImpact")
        if denied is not None:
            return denied
        adapter: LotImpactService | None = None
        try:
            adapter = _lot_impact()
            items = adapter.list_lots(limit=limit)
        finally:
            if adapter is not None:
                adapter.close()
        return JSONResponse(status_code=200, content={"scenarioId": "material-lot-impact", "items": items})

    @app.get("/api/v1/lot-impact/lots/{lot_id}")
    async def lot_impact_get(lot_id: str, request: Request) -> JSONResponse:
        denied = _require_api_action(request, "ViewLotImpact")
        if denied is not None:
            return denied
        adapter: LotImpactService | None = None
        try:
            adapter = _lot_impact()
            result = adapter.get_lot_impact(lot_id)
        except LotImpactError as exc:
            return _lot_error_response(exc)
        finally:
            if adapter is not None:
                adapter.close()
        return JSONResponse(status_code=200, content=result)

    @app.post("/api/v1/lot-impact/lots/{lot_id}/dispositions")
    async def lot_impact_disposition(lot_id: str, request: Request,
                                     payload: dict[str, Any] | None = Body(default=None)) -> JSONResponse:
        denied = _require_api_action(request, "ApplyLotDisposition")
        if denied is not None:
            return denied
        body = payload or {}
        actor, role = _lot_headers(request)
        to_status = str(body.get("toStatus") or body.get("lotStatus") or "")
        adapter: LotImpactService | None = None
        try:
            adapter = _lot_impact()
            result = adapter.apply_disposition(
                lot_id, to_status, actor=actor, role=role,
                reason=str(body.get("reason") or ""), idempotency_key=body.get("idempotencyKey"),
            )
        except LotImpactError as exc:
            return _lot_error_response(exc)
        finally:
            if adapter is not None:
                adapter.close()
        return JSONResponse(status_code=200, content=result)

    @app.post("/api/v1/lot-impact/lots/{lot_id}/contain")
    async def lot_impact_contain(lot_id: str, request: Request,
                                 payload: dict[str, Any] | None = Body(default=None)) -> JSONResponse:
        denied = _require_api_action(request, "ContainLotImpact")
        if denied is not None:
            return denied
        body = payload or {}
        actor, role = _lot_headers(request)
        adapter: LotImpactService | None = None
        try:
            adapter = _lot_impact()
            result = adapter.contain_lot(
                lot_id, actor=actor, role=role,
                reason=str(body.get("reason") or ""), idempotency_key=body.get("idempotencyKey"),
            )
        except LotImpactError as exc:
            return _lot_error_response(exc)
        finally:
            if adapter is not None:
                adapter.close()
        return JSONResponse(status_code=200, content=result)

    @app.post("/api/v1/lot-impact/lots/{lot_id}/close")
    async def lot_impact_close(lot_id: str, request: Request,
                               payload: dict[str, Any] | None = Body(default=None)) -> JSONResponse:
        denied = _require_api_action(request, "CloseLotImpact")
        if denied is not None:
            return denied
        body = payload or {}
        actor, role = _lot_headers(request)
        adapter: LotImpactService | None = None
        try:
            adapter = _lot_impact()
            result = adapter.close_lot(
                lot_id, actor=actor, role=role,
                reason=str(body.get("reason") or ""), idempotency_key=body.get("idempotencyKey"),
            )
        except LotImpactError as exc:
            return _lot_error_response(exc)
        finally:
            if adapter is not None:
                adapter.close()
        return JSONResponse(status_code=200, content=result)

    @app.post("/api/v1/lot-impact/events")
    async def lot_impact_events(request: Request, payload: dict[str, Any] | None = Body(default=None)) -> JSONResponse:
        denied = _require_api_action(request, "IngestLotImpactEvent")
        if denied is not None:
            return denied
        body = payload or {}
        envelope = body.get("envelope") if isinstance(body.get("envelope"), dict) else body
        actor, role = _lot_headers(request)
        adapter: LotImpactService | None = None
        try:
            adapter = _lot_impact()
            result = adapter.handle_event(envelope, actor=actor, role=role)
        except LotImpactError as exc:
            return _lot_error_response(exc)
        finally:
            if adapter is not None:
                adapter.close()
        return JSONResponse(status_code=200, content=result)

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
