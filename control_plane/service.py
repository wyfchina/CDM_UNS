"""轻量配置运维控制面与试点防错工作台业务编排服务。

严格遵循四层单向依赖（control_plane -> adapters/pipeline/ledger -> data -> profiles -> core），
工作态配置与账本统一隔离存放在 runtime_dir（默认 output/runtime/），绝不修改 data/ 原始基线样本。
"""

from __future__ import annotations

from collections import deque
import csv
from datetime import datetime, timezone
import io
import json
from pathlib import Path
import shutil
import socket
import time
from typing import Any
import uuid

import httpx

from adapters.excel_importer import import_work_orders_from_excel
from adapters.mqtt_bridge import OutboxRelay
from adapters.ontology_projector import project_ontology
from adapters.simulator import build_asset_swap_metadata_frame, build_tightening_sample
from adapters.store_and_forward import StoreAndForwardQueue
from adapters.vc_replay import replay_vc_export_bundle
from control_plane import connections as conn_lib
from control_plane import device_profiles as dp_lib
from control_plane.assembly import AssemblyEngine
from control_plane.fdl_calibration import query_fdl_calibration_from_ledger
from control_plane import governance_catalog as gov_cat
from control_plane.business_actions import BusinessActionService, current_action_id
from control_plane.credentials import CredentialVault
from control_plane.integration import IntegrationService
from control_plane.observability import log_path
from control_plane.version import APP_VERSION
from control_plane.change_governance import ChangeGovernanceService
from core.config_loader import ConfigDependencyDAG, build_config_dag, validate_site_config
from core.errors import E_CONFIG_INVALID, E_NOT_FOUND
from core.governance import validate_governance, validate_rfc3339
from core.report import ValidationReport
from core.scenario import (
    default_role_id,
    load_scenario,
    scenario_id_from_site_config,
    scenario_path,
)
from core.schema_loader import SchemaRegistryValidator
from core.uns_rules import parse_and_validate_topic
from ledger.audit import verify_audit_chain, write_audit_record
from ledger.store import UnifiedLedgerStore, utc_now_rfc3339
from pipeline.conditions import (
    ConditionEngineError,
    EdgeConditionEngine,
    default_demo_edge_conditions,
)
from pipeline.lookup_maps import LookupMapRegistry
from pipeline.runner import DeterministicPipelineRunner

ROOT_DIR = Path(__file__).resolve().parents[1]

_DEFAULT_POINT_ASSET_CLASSES: dict[str, list[str]] = {
    "pt-torque-nm": ["ElectricNutrunner"],
    "pt-angle-deg": ["ElectricNutrunner"],
    "pt-station-state": ["ElectricNutrunner"],
    "pt-helium-leak-rate": ["HeliumLeakDetector"],
}


def _enrich_working_ports_and_compat(cfg: dict[str, Any]) -> bool:
    """为运行态工作配置副本补齐显式资产端口与测点兼容设备类（绝不修改 data/ 原始基线）。"""
    changed = False
    for dp in cfg.get("dataPoints", []):
        pid = dp.get("id")
        if pid in _DEFAULT_POINT_ASSET_CLASSES and not dp.get("allowedAssetClasses"):
            dp["allowedAssetClasses"] = list(_DEFAULT_POINT_ASSET_CLASSES[pid])
            changed = True

    bindings_by_asset_pt: dict[tuple[str, str], dict[str, Any]] = {
        (str(pb.get("assetId")), str(pb.get("pointId"))): pb
        for pb in cfg.get("pointBindings", [])
    }
    for asset in cfg.get("physicalAssets", []):
        if "ports" in asset:
            continue
        aid = str(asset.get("id") or "")
        aclass = str(asset.get("assetClass") or "")
        short_tag = "".join(part.capitalize() for part in aid.replace("asset-", "").split("-")) or "Device"
        ports: list[dict[str, Any]] = []
        if aclass == "ElectricNutrunner":
            specs = [
                ("port-torque", "峰值扭矩输出通道", "pt-torque-nm", "TorquePeak"),
                ("port-angle", "终转角输出通道", "pt-angle-deg", "FinalAngle"),
                ("port-packml", "PackML 工位状态通道", "pt-station-state", "PackMLState"),
            ]
        elif aclass == "HeliumLeakDetector":
            specs = [
                ("port-leak", "氦质谱检漏率通道", "pt-helium-leak-rate", "LeakRate"),
            ]
        else:
            specs = []

        for port_id, port_name, pt_id, suffix in specs:
            existing_pb = bindings_by_asset_pt.get((aid, pt_id))
            ports.append(
                {
                    "portId": port_id,
                    "portName": port_name,
                    "protocol": existing_pb.get("protocol", "OPC_UA") if existing_pb else "OPC_UA",
                    "protocolAddress": (
                        existing_pb["protocolAddress"]
                        if existing_pb
                        else f"ns=2;s=Station3.{short_tag}.{suffix}"
                    ),
                    "direction": "OUT",
                    "compatiblePointIds": [pt_id],
                }
            )
        if ports:
            asset["ports"] = ports
            changed = True
    return changed


class ControlPlaneService:
    """管理单站工作配置、内存 DAG、统一账本、确定性管道与试点工作台闭环。"""

    def __init__(
        self,
        *,
        runtime_dir: Path | None = None,
        initial_env: str = "test",
    ) -> None:
        self.root_dir = ROOT_DIR
        self.runtime_dir = (runtime_dir or (ROOT_DIR / "output" / "runtime")).resolve()
        self.runtime_dir.mkdir(parents=True, exist_ok=True)
        self._backups_dir = self.runtime_dir / "backups"
        self._backups_dir.mkdir(parents=True, exist_ok=True)

        self.schema_validator = SchemaRegistryValidator(ROOT_DIR / "profiles" / "schemas")
        self.relation_registry = json.loads(
            (ROOT_DIR / "profiles" / "canonical_relations.json").read_text(encoding="utf-8")
        )
        self.lookup_maps = LookupMapRegistry()

        self._stores: dict[str, UnifiedLedgerStore] = {}
        self._safs: dict[str, StoreAndForwardQueue] = {}
        self._configs: dict[str, dict[str, Any]] = {}
        self._scenarios: dict[str, dict[str, Any]] = {}
        self._dags: dict[str, ConfigDependencyDAG] = {}
        self._runners: dict[str, DeterministicPipelineRunner] = {}
        self._condition_engines: dict[str, EdgeConditionEngine] = {}
        self._drafts: dict[str, dict[str, Any] | None] = {}
        self._live_uns_messages: dict[str, deque[dict[str, Any]]] = {}
        self._latest_point_values: dict[str, dict[str, dict[str, Any]]] = {}
        self._integrations_cache: dict[tuple[str, str], IntegrationService] = {}
        self.deployment_context: dict[str, Any] | None = None
        self.master_key_path: Path | None = None

        self.current_env: str = "test"
        self.switch_environment(initial_env)

    def _active_config_path(self, env: str) -> Path:
        return self.runtime_dir / f"{env}_active_config.json"

    def _baseline_config_path(self, env: str) -> Path:
        return self.root_dir / "data" / "sites" / env / "config.json"

    def switch_environment(self, env: str) -> dict[str, Any]:
        """在隔离环境（test / demo / vc）之间切换，互不污染运行账本与配置。"""
        if env not in ("test", "demo", "vc"):
            raise ValueError(f"当前仅允许切换受控试点与虚拟调试环境 ('test', 'demo', 'vc')，收到 {env!r}")

        active_cfg_path = self._active_config_path(env)
        if not active_cfg_path.exists():
            src = self._baseline_config_path(env)
            if not src.exists():
                raise FileNotFoundError(f"未找到基线配置：{src}")
            shutil.copyfile(src, active_cfg_path)

        if env not in self._stores:
            self._stores[env] = UnifiedLedgerStore(self.runtime_dir / f"{env}_ledger.db")
            self._safs[env] = StoreAndForwardQueue(self.runtime_dir / f"{env}_saf.db")

        cfg = json.loads(active_cfg_path.read_text(encoding="utf-8"))
        scenario_id = scenario_id_from_site_config(cfg)
        scenario, scenario_rep = load_scenario(
            scenario_path(self.root_dir, scenario_id),
            site_config=cfg,
        )
        if not scenario_rep.passed:
            raise RuntimeError(f"场景 {scenario_id} 校验失败：{scenario_rep.issues}")
        cfg_dirty = False
        if "edgeConditions" not in cfg:
            cfg["edgeConditions"] = default_demo_edge_conditions()
            cfg_dirty = True
        if _enrich_working_ports_and_compat(cfg):
            cfg_dirty = True
        if conn_lib.enrich_connections(cfg):
            cfg_dirty = True
        if dp_lib.enrich_device_profiles(cfg):
            cfg_dirty = True
        if cfg_dirty:
            active_cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")

        rep = validate_site_config(cfg)
        if not rep.passed:
            raise RuntimeError(f"站点配置 {env} 校验失败：{rep.issues}")

        self._configs[env] = cfg
        self._scenarios[env] = scenario
        self._dags[env] = build_config_dag(cfg)
        self._runners[env] = DeterministicPipelineRunner(
            site_config=cfg,
            ledger=self._stores[env],
            schema_validator=self.schema_validator,
            relation_registry=self.relation_registry,
            scenario=scenario,
        )
        self._condition_engines[env] = EdgeConditionEngine(cfg)
        self._drafts.setdefault(env, None)
        self._live_uns_messages.setdefault(env, deque(maxlen=50))
        self._latest_point_values.setdefault(env, {})
        self.current_env = env
        return cfg

    def close(self) -> None:
        for store in self._stores.values():
            store.close()
        for saf in self._safs.values():
            saf.close()

    @property
    def credentials(self) -> CredentialVault:
        """当前运行账本的连接器凭据保险库（默认 runtime/security/master.key）。"""
        key_path = self.master_key_path or (self.runtime_dir / "security" / "master.key")
        return CredentialVault(self.ledger, master_key_path=key_path)

    def activate_site_config(
        self,
        config: dict[str, Any],
        *,
        deployment_context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """在部署内切换工厂/站点配置，复用同一 SQLite 账本并记录审计。

        与 ``switch_environment`` 不同：该入口不新建账本文件，部署始终是单 SQLite 实例；
        适用独立部署的工厂/站点切换。
        """
        cfg = json.loads(json.dumps(config))
        if "edgeConditions" not in cfg:
            cfg["edgeConditions"] = default_demo_edge_conditions()
        _enrich_working_ports_and_compat(cfg)
        conn_lib.enrich_connections(cfg)
        dp_lib.enrich_device_profiles(cfg)
        rep = validate_site_config(cfg)
        if not rep.passed:
            raise RuntimeError(f"站点配置校验失败：{rep.issues}")
        scenario_id = scenario_id_from_site_config(cfg)
        scenario, scenario_rep = load_scenario(scenario_path(self.root_dir, scenario_id), site_config=cfg)
        if not scenario_rep.passed:
            raise RuntimeError(f"场景 {scenario_id} 校验失败：{scenario_rep.issues}")
        env = self.current_env
        previous = None
        if env in self._configs:
            old_cfg = self._configs[env]
            previous = {
                "enterprise": old_cfg.get("enterprise"),
                "site": old_cfg.get("site"),
                "configVersion": old_cfg.get("configVersion"),
                "scenarioId": (self._scenarios.get(env) or {}).get("scenarioId"),
            }
        if env not in self._stores:
            self._stores[env] = UnifiedLedgerStore(self.runtime_dir / f"{env}_ledger.db")
            self._safs[env] = StoreAndForwardQueue(self.runtime_dir / f"{env}_saf.db")
        self._configs[env] = cfg
        self._scenarios[env] = scenario
        self._dags[env] = build_config_dag(cfg)
        self._runners[env] = DeterministicPipelineRunner(
            site_config=cfg,
            ledger=self._stores[env],
            schema_validator=self.schema_validator,
            relation_registry=self.relation_registry,
            scenario=scenario,
        )
        self._condition_engines[env] = EdgeConditionEngine(cfg)
        self._drafts[env] = None
        self._live_uns_messages.setdefault(env, deque(maxlen=50))
        self._latest_point_values[env] = {}
        for cache_key in [key for key in self._integrations_cache if key[0] == env]:
            self._integrations_cache.pop(cache_key, None)
        self._active_config_path(env).write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        ctx = dict(self.deployment_context or {})
        if deployment_context:
            ctx.update({k: v for k, v in deployment_context.items() if v is not None})
        ctx.setdefault("deploymentId", "local")
        ctx.setdefault("customerId", "local")
        ctx.setdefault("factoryId", cfg.get("enterprise"))
        ctx.setdefault("siteId", cfg.get("site"))
        ctx["activatedAt"] = utc_now_rfc3339()
        self.deployment_context = ctx
        actor = str((deployment_context or {}).get("actor") or "platform-admin")
        target_id = f"{ctx.get('deploymentId')}:{ctx.get('factoryId')}:{ctx.get('siteId')}"
        with self.ledger.conn:
            write_audit_record(
                self.ledger.conn,
                tx_id=f"tx-{uuid.uuid4().hex[:12]}",
                action="ACTIVATE_SITE_CONFIG",
                actor=actor,
                target_kind="DeploymentSite",
                target_id=target_id,
                target_revision=str(cfg.get("configVersion", "unknown")),
                before_state=previous,
                after_state={
                    "deploymentId": ctx.get("deploymentId"),
                    "customerId": ctx.get("customerId"),
                    "factoryId": ctx.get("factoryId"),
                    "siteId": ctx.get("siteId"),
                    "enterprise": cfg.get("enterprise"),
                    "site": cfg.get("site"),
                    "configVersion": cfg.get("configVersion"),
                    "scenarioId": scenario_id,
                },
                recorded_at=utc_now_rfc3339(),
            )
        return {
            "deploymentId": ctx.get("deploymentId"),
            "customerId": ctx.get("customerId"),
            "factoryId": ctx.get("factoryId"),
            "siteId": ctx.get("siteId"),
            "enterprise": cfg.get("enterprise"),
            "site": cfg.get("site"),
            "configVersion": cfg.get("configVersion"),
            "scenarioId": scenario_id,
            "ledgerPath": self.ledger.db_path,
        }

    def health_report(self) -> dict[str, Any]:
        """聚合数据库、迁移、审计链与日志目录的健康检查。"""
        db_error: str | None = None
        integrity = "unknown"
        try:
            row = self.ledger.conn.execute("PRAGMA integrity_check").fetchone()
            integrity = str(row[0]) if row else "unknown"
            self.ledger.conn.execute("SELECT 1").fetchone()
        except Exception as exc:  # noqa: BLE001
            db_error = str(exc)
        audit_ok, audit_errors = verify_audit_chain(self.ledger.conn)
        from ledger.migrations import MIGRATIONS

        applied = [int(r[0]) for r in self.ledger.conn.execute("SELECT version FROM schema_migrations ORDER BY version").fetchall()]
        expected = [m.version for m in MIGRATIONS]
        pending = [version for version in expected if version not in applied]
        try:
            log_file = log_path(self.runtime_dir)
            log_file.parent.mkdir(parents=True, exist_ok=True)
            logs_ok = True
        except Exception:  # noqa: BLE001
            logs_ok = False
        checks = {
            "database": {
                "ok": db_error is None and integrity == "ok",
                "engine": "sqlite",
                "integrity": integrity,
                "migrationCount": len(applied),
                "latestMigration": max(applied) if applied else 0,
                "pendingMigrations": pending,
                "error": db_error,
            },
            "auditChain": {
                "ok": audit_ok,
                "errors": audit_errors[:5],
            },
            "storage": {
                "ok": db_error is None,
                "engine": "sqlite",
                "singleInstance": True,
                "path": str(self.ledger.db_path),
            },
            "logs": {
                "ok": logs_ok,
                "path": str(log_path(self.runtime_dir)),
            },
        }
        overall = "ok" if (checks["database"]["ok"] and audit_ok and logs_ok) else "degraded"
        return {
            "status": overall,
            "version": APP_VERSION,
            "environment": self.current_env,
            "dataOrigin": self.site_config.get("dataOrigin"),
            "authorityStatus": self.site_config.get("authorityStatus"),
            "auditChainValid": audit_ok,
            "deployment": self.deployment_context,
            "configuration": {
                "configVersion": self.site_config.get("configVersion"),
                "enterprise": self.site_config.get("enterprise"),
                "site": self.site_config.get("site"),
                "scenarioId": self.scenario.get("scenarioId"),
            },
            "checks": checks,
        }

    @property
    def site_config(self) -> dict[str, Any]:
        return self._configs[self.current_env]

    @property
    def scenario(self) -> dict[str, Any]:
        """当前环境的已校验业务场景定义。"""
        return self._scenarios[self.current_env]

    def get_scenario(self) -> dict[str, Any]:
        """返回当前场景及其运行时摘要。"""
        scenario = dict(self.scenario)
        scenario["runtime"] = {
            "environment": self.current_env,
            "defaultRoleId": default_role_id(self.scenario, self.site_config),
            "site": self.site_config.get("site"),
            "configVersion": self.site_config.get("configVersion"),
        }
        return scenario

    def list_scenarios(self) -> list[dict[str, Any]]:
        """列出受控场景目录及其与当前站点的匹配状态。"""
        items: list[dict[str, Any]] = []
        scenario_dir = self.root_dir / "data" / "scenarios"
        for path in sorted(scenario_dir.glob("*.json")):
            scenario, report = load_scenario(path, site_config=self.site_config)
            items.append(
                {
                    "scenarioId": scenario.get("scenarioId", path.stem),
                    "revision": scenario.get("revision"),
                    "name": scenario.get("name"),
                    "status": scenario.get("status"),
                    "valid": report.passed,
                    "active": scenario.get("scenarioId") == self.scenario.get("scenarioId"),
                    "issues": [issue.message for issue in report.issues],
                }
            )
        return items

    @property
    def dag(self) -> ConfigDependencyDAG:
        return self._dags[self.current_env]

    @property
    def ledger(self) -> UnifiedLedgerStore:
        return self._stores[self.current_env]

    @property
    def saf(self) -> StoreAndForwardQueue:
        return self._safs[self.current_env]

    @property
    def runner(self) -> DeterministicPipelineRunner:
        return self._runners[self.current_env]

    @property
    def condition_engine(self) -> EdgeConditionEngine:
        return self._condition_engines[self.current_env]

    @property
    def business_actions(self) -> BusinessActionService:
        """当前环境的统一现场业务动作入口。"""
        return BusinessActionService(
            self.ledger,
            environment=self.current_env,
            config_version=str(self.site_config.get("configVersion", "unknown")),
        )

    @property
    def integrations(self) -> IntegrationService:
        cache_key = (self.current_env, str(self.site_config.get("configVersion", "unknown")))
        cached = self._integrations_cache.get(cache_key)
        if cached is not None:
            return cached
        service = IntegrationService(
            self.ledger,
            environment=self.current_env,
            config_version=str(self.site_config.get("configVersion", "unknown")),
        )
        # 供多源拼装引擎写入规范关系边（如 WORK_ORDER_ADOPTS_BOP）时复用统一现场配置。
        service._relation_registry = self.relation_registry
        service._site_config = self.site_config
        # 适配器在第五阶段统一暴露为连接器目录。真实端点由连接配置或密钥引用提供。
        service.register_connector("excel-import", system_kind="MES", connector_type="batch-file",
                                  handler=lambda operation, payload: {"operation": operation, "accepted": True},
                                  mapping_version="work-order-v1")
        service.register_connector("mqtt-gateway", system_kind="DEVICE_GATEWAY", connector_type="mqtt",
                                  handler=lambda operation, payload: {"operation": operation, "accepted": True},
                                  mapping_version="telemetry-v1")
        service.register_connector("iotdb", system_kind="TIME_SERIES", connector_type="iotdb-rest",
                                  handler=lambda operation, payload: {"operation": operation, "accepted": True},
                                  mapping_version="measurement-v1")
        self._integrations_cache[cache_key] = service
        return service

    @property
    def change_governance(self) -> ChangeGovernanceService:
        return ChangeGovernanceService(
            self.ledger, environment=self.current_env,
            config_version=str(self.site_config.get("configVersion", "unknown")),
            get_current_config=lambda: self.site_config,
            get_draft=lambda: self._drafts.get(self.current_env),
            publish_draft=self.publish_draft,
            rollback_config=lambda backup_name: self.rollback_config(backup_name),
        )

    def _current_object(self, kind: str, object_id: str) -> dict[str, Any] | None:
        row = self.ledger.conn.execute(
            "SELECT c.payload_json FROM current_object_revisions r JOIN cdm_objects c "
            "ON c.kind = r.kind AND c.id = r.id AND c.revision = r.latest_revision "
            "WHERE r.kind = ? AND r.id = ?",
            (kind, object_id),
        ).fetchone()
        return json.loads(row["payload_json"]) if row else None

    def _current_objects(self, kind: str) -> list[dict[str, Any]]:
        rows = self.ledger.conn.execute(
            "SELECT c.payload_json FROM current_object_revisions r JOIN cdm_objects c "
            "ON c.kind = r.kind AND c.id = r.id AND c.revision = r.latest_revision WHERE r.kind = ?",
            (kind,),
        ).fetchall()
        return [json.loads(row["payload_json"]) for row in rows]

    def _scenario_work_points(self) -> list[str]:
        context = self.scenario.get("context", {}) if isinstance(self.scenario, dict) else {}
        return [str(code) for code in context.get("defaultWorkPointCodes", [])]

    def _operation_work_point(self, operation_def_id: str, allowed_points: list[str]) -> str:
        op = self._current_object("OperationDefinition", operation_def_id)
        if isinstance(op, dict) and op.get("workPointCode"):
            code = str(op["workPointCode"])
            if not allowed_points or code in allowed_points:
                return code
        return allowed_points[0] if allowed_points else "WP-FLANGE-BOLT-01"

    def _manufacturing_role_ids(self) -> set[str]:
        return {str(role.get("id")) for role in self.site_config.get("manufacturingRoles", []) if isinstance(role, dict)}

    def _action_record(self, action: str, *, actor: str, idempotency_key: str | None,
                       request: dict[str, Any], operation: Any, role: str | None = None) -> Any:
        return self.business_actions.execute(action, actor=actor, idempotency_key=idempotency_key,
                                             request=request, operation=operation, role=role)

    def adopt_work_order(self, work_order_id: str, *, actor: str, idempotency_key: str | None = None,
                         role: str | None = None, source_version: str | None = None,
                         external_call_id: str | None = None) -> Any:
        def operation() -> tuple[dict[str, Any] | None, ValidationReport]:
            rep = ValidationReport()
            obj = self._current_object("WorkOrder", work_order_id)
            if obj is None:
                rep.add_error(E_NOT_FOUND, f"未找到工单 {work_order_id}", path="$.workOrderId")
                return None, rep
            if obj.get("orderStatus") not in ("RELEASED", "IN_PROGRESS"):
                rep.add_error("E_WORK_ORDER_STATE", "只有 RELEASED 工单可以被接收", path="$.orderStatus")
                return None, rep
            if obj.get("orderStatus") == "IN_PROGRESS":
                response = dict(obj)
                response["adoptionOutcome"] = "ALREADY_ADOPTED"
                return response, rep
            old_rev = str(obj["revision"])
            next_obj = dict(obj)
            next_obj["revision"] = self.ledger._next_revision(old_rev)
            next_obj["orderStatus"] = "IN_PROGRESS"
            now = utc_now_rfc3339()
            next_obj.update({"receivedAt": now, "recordedAt": now, "receivedBy": actor})
            next_obj["sourceVersion"] = str(source_version or next_obj.get("sourceVersion") or "1")
            next_obj["formedByAction"] = "ADOPT_WORK_ORDER"
            if external_call_id:
                next_obj["externalConfirmation"] = {
                    "callId": external_call_id, "system": "MES", "confirmed": True,
                    "sourceVersion": next_obj["sourceVersion"],
                }
            rep = self.ledger.upsert_cdm_object_and_outbox(obj=next_obj, actor=actor, action="ADOPT_WORK_ORDER",
                relation_registry=self.relation_registry, site_config=self.site_config)
            if not rep.passed:
                return None, rep
            # v0.6：受控动作后同步修订血缘、MES 组哈希与拼装状态指针
            AssemblyEngine(self.integrations).sync_after_controlled_action(
                obj,
                next_obj,
                action="AdoptWorkOrder",
                action_id=current_action_id() or idempotency_key or f"AdoptWorkOrder:{work_order_id}:{next_obj['revision']}",
                actor=actor,
                source_version=next_obj.get("sourceVersion"),
                now=now,
            )
            response = dict(next_obj)
            response["adoptionOutcome"] = "ADOPTED"
            return response, rep
        return self._action_record("AdoptWorkOrder", actor=actor, idempotency_key=idempotency_key,
                                   request={"workOrderId": work_order_id}, operation=operation, role=role)

    def confirm_product(self, product_sn_id: str, *, actor: str, idempotency_key: str | None = None,
                        work_order_id: str | None = None, role: str | None = None,
                        source_version: str | None = None, external_call_id: str | None = None) -> Any:
        def operation() -> tuple[dict[str, Any] | None, ValidationReport]:
            rep = ValidationReport()
            wo: dict[str, Any] | None = None
            if work_order_id:
                wo = self._current_object("WorkOrder", work_order_id)
            else:
                ctx = self.ledger.query_active_work_order_context(self.scenario.get("defaultRoleId", default_role_id(self.scenario, self.site_config)))
                if ctx:
                    wo = self._current_object("WorkOrder", ctx["workOrderRef"]["id"])
            if not wo:
                rep.add_error(E_NOT_FOUND, "没有可用于产品确认的活动工单", path="$.workOrderId")
                return None, rep
            if wo.get("orderStatus") != "IN_PROGRESS":
                rep.add_error("E_WORK_ORDER_NOT_ADOPTED", "工单尚未接收，不能确认产品归属", path="$.orderStatus")
                return None, rep
            if wo.get("receivedBy") != actor:
                rep.add_error("E_WORK_ORDER_NOT_RECEIVED_BY_ACTOR", f"工单接收人为 {wo.get('receivedBy')}，与当前操作者 {actor} 不一致", path="$.actor")
                return None, rep
            existing = self._current_object("ProductSN", product_sn_id)
            if existing:
                if existing.get("workOrderRef", {}).get("id") != wo.get("id"):
                    rep.add_error("E_PRODUCT_WORK_ORDER_MISMATCH", f"产品 {product_sn_id} 已归属其他工单", path="$.productSnId")
                    return None, rep
                response = dict(existing)
                response["confirmationOutcome"] = "ALREADY_CONFIRMED"
                return response, rep
            wo_ref = {"kind": "WorkOrder", "id": wo.get("id"), "revision": wo.get("revision", "rev-001")}
            now = utc_now_rfc3339()
            version = str(source_version or "1")
            obj = {"kind": "ProductSN", "id": product_sn_id, "revision": "rev-001", "dataOrigin": wo.get("dataOrigin", self.site_config.get("dataOrigin", "synthetic_demo")), "authorityStatus": wo.get("authorityStatus", self.site_config.get("authorityStatus", "candidate_not_approved")), "temporalGroup": "historical_current_state", "sourceSystem": "MES", "sourceRecordId": product_sn_id, "sourceVersion": version, "occurredAt": now, "receivedAt": now, "recordedAt": now, "formedByAction": "CONFIRM_PRODUCT", "productSn": product_sn_id, "productCode": wo.get("productCode", "UNKNOWN"), "carrierType": "FINAL_PRODUCT", "workOrderRef": wo_ref, "lifecycleState": "IN_PROCESS"}
            if external_call_id:
                obj["externalConfirmation"] = {"callId": external_call_id, "system": "MES", "confirmed": True, "sourceVersion": version}
            rep = self.ledger.upsert_cdm_object_and_outbox(obj=obj, actor=actor, action="CONFIRM_PRODUCT", relation_registry=self.relation_registry, site_config=self.site_config)
            if not rep.passed:
                return None, rep
            response = dict(obj)
            response["confirmationOutcome"] = "CONFIRMED"
            return response, rep
        return self._action_record("ConfirmProduct", actor=actor, idempotency_key=idempotency_key,
                                   request={"productSnId": product_sn_id, "workOrderId": work_order_id}, operation=operation, role=role)

    def start_operation(self, execution_code: str, *, product_sn_id: str, actor: str, idempotency_key: str | None = None,
                        role_id: str = "role-tightening-03", operation_def_id: str = "op-torque-seal-10",
                        role: str | None = None, source_version: str | None = None,
                        external_call_id: str | None = None) -> Any:
        def operation() -> tuple[dict[str, Any] | None, ValidationReport]:
            rep = ValidationReport()
            p = self._current_object("ProductSN", product_sn_id)
            if not p:
                rep.add_error(E_NOT_FOUND, f"未确认产品 {product_sn_id}", path="$.productSnId")
                return None, rep
            existing = self._current_object("OperationExecution", execution_code)
            if existing:
                same = (existing.get("productSnRef", {}).get("id") == product_sn_id
                        and existing.get("roleRef", {}).get("id") == role_id
                        and existing.get("operationDefRef", {}).get("id") == operation_def_id)
                if not same:
                    rep.add_error("E_EXECUTION_CODE_CONFLICT", f"执行编号 {execution_code} 已用于不同参数的工序执行", path="$.executionCode")
                    return None, rep
                response = dict(existing)
                response["executionOutcome"] = "ALREADY_STARTED"
                return response, rep
            wo = self._current_object("WorkOrder", p.get("workOrderRef", {}).get("id", ""))
            if not wo:
                rep.add_error(E_NOT_FOUND, "产品关联的工单不存在", path="$.workOrderRef")
                return None, rep
            if wo.get("orderStatus") != "IN_PROGRESS":
                rep.add_error("E_WORK_ORDER_STATE", "只有已接收且处于 IN_PROGRESS 的工单可以开始工序", path="$.workOrderRef")
            adopted_op = wo.get("adoptedOperationRef") or {}
            if adopted_op.get("id") != operation_def_id:
                rep.add_error("E_OPERATION_DEF_MISMATCH", f"工序定义 {operation_def_id} 与工单采用的工序定义不一致", path="$.operationDefId")
            if not isinstance(wo.get("adoptedBopRouteRef"), dict) or not wo.get("adoptedBopRouteRef", {}).get("id"):
                rep.add_error("E_BOP_ROUTE_MISSING", "工单缺少已采用的工艺路线引用", path="$.adoptedBopRouteRef")
            role_ids = self._manufacturing_role_ids()
            if role_id not in role_ids:
                rep.add_error("E_ROLE_NOT_FOUND", f"站点未定义制造角色 {role_id}", path="$.roleId")
            elif wo.get("assignedRoleId") != role_id:
                rep.add_error("E_ROLE_WORK_ORDER_MISMATCH", f"角色 {role_id} 与工单分配角色 {wo.get('assignedRoleId')} 不一致", path="$.roleId")
            for other in self._current_objects("OperationExecution"):
                if (other.get("id") != execution_code and other.get("executionState") == "RUNNING"
                        and other.get("productSnRef", {}).get("id") == product_sn_id):
                    rep.add_error("E_OPERATION_ALREADY_RUNNING", f"产品 {product_sn_id} 已有进行中的工序执行 {other.get('id')}", path="$.productSnId")
            if not rep.passed:
                return None, rep
            now = utc_now_rfc3339()
            version = str(source_version or "1")
            work_points = self._scenario_work_points()
            work_point_code = self._operation_work_point(operation_def_id, work_points)
            obj = {"kind": "OperationExecution", "id": execution_code, "revision": "rev-001", "dataOrigin": p["dataOrigin"], "authorityStatus": p["authorityStatus"], "temporalGroup": "historical_current_state", "sourceSystem": "MES", "sourceRecordId": execution_code, "sourceVersion": version, "occurredAt": now, "receivedAt": now, "recordedAt": now, "formedByAction": "START_OPERATION", "executionCode": execution_code, "workOrderRef": p["workOrderRef"], "productSnRef": {"kind": "ProductSN", "id": product_sn_id, "revision": p["revision"]}, "operationDefRef": {"kind": "OperationDefinition", "id": operation_def_id, "revision": "rev-001"}, "roleRef": {"kind": "ManufacturingRole", "id": role_id, "revision": "rev-001"}, "workPointCode": work_point_code, "executionState": "RUNNING"}
            if external_call_id:
                obj["externalConfirmation"] = {"callId": external_call_id, "system": "MES", "confirmed": True, "sourceVersion": version}
            edges = [{"relationFamily": "EXECUTION_FOR_WORK_ORDER", "source": {"kind": "OperationExecution", "id": execution_code, "revision": "rev-001"}, "target": obj["workOrderRef"]}, {"relationFamily": "EXECUTION_OF_PRODUCT_SN", "source": {"kind": "OperationExecution", "id": execution_code, "revision": "rev-001"}, "target": obj["productSnRef"]}, {"relationFamily": "EXECUTION_AT_ROLE", "source": {"kind": "OperationExecution", "id": execution_code, "revision": "rev-001"}, "target": obj["roleRef"]}]
            rep = self.ledger.upsert_cdm_object_and_outbox(obj=obj, actor=actor, action="START_OPERATION", canonical_edges=edges, relation_registry=self.relation_registry, site_config=self.site_config)
            if not rep.passed:
                return None, rep
            return obj, rep
        return self._action_record("StartOperation", actor=actor, idempotency_key=idempotency_key,
                                   request={"executionCode": execution_code, "productSnId": product_sn_id, "roleId": role_id, "operationDefId": operation_def_id},
                                   operation=operation, role=role)

    def consume_material(self, *, product_sn_id: str, material_lot_id: str, quantity: float, work_point_code: str,
                         actor: str, idempotency_key: str | None = None, unit_of_measure: str | None = None,
                         role: str | None = None, source_version: str | None = None,
                         external_call_id: str | None = None) -> Any:
        def operation() -> tuple[dict[str, Any] | None, ValidationReport]:
            rep = ValidationReport()
            if quantity <= 0:
                rep.add_error("E_MATERIAL_QUANTITY", "物料消耗数量必须大于零", path="$.quantity")
            l = self._current_object("MaterialLot", material_lot_id)
            p = self._current_object("ProductSN", product_sn_id)
            if not l:
                rep.add_error(E_NOT_FOUND, f"未找到物料批次 {material_lot_id}", path="$.materialLotId")
            if not p:
                rep.add_error(E_NOT_FOUND, f"未找到产品 {product_sn_id}", path="$.productSnId")
            if not rep.passed:
                return None, rep
            if l.get("lotStatus") != "AVAILABLE":
                rep.add_error("E_MATERIAL_LOT_UNAVAILABLE", f"物料批次状态为 {l.get('lotStatus')}，仅 AVAILABLE 可消耗", path="$.materialLotId")
            duplicate = self.ledger.conn.execute(
                "SELECT consumption_id FROM material_consumptions WHERE product_sn_id=? AND material_lot_id=? AND work_point_code=? LIMIT 1",
                (product_sn_id, material_lot_id, work_point_code),
            ).fetchone()
            if duplicate:
                rep.add_error("E_MATERIAL_DUPLICATE_CONSUMPTION", "同一产品、批次与作业点已存在消耗记录，请使用新的批次或核对幂等键", path="$.materialLotId")
            consumed_row = self.ledger.conn.execute(
                "SELECT COALESCE(SUM(consumed_quantity), 0) AS total FROM material_consumptions WHERE material_lot_id=?",
                (material_lot_id,),
            ).fetchone()
            available = float(l.get("quantity", 0)) - float(consumed_row["total"] or 0)
            if quantity > available + 1e-9:
                rep.add_error("E_MATERIAL_INSUFFICIENT_STOCK", f"物料批次可用余量 {available} 不足以消耗 {quantity}", path="$.quantity", context={"available": available})
            lot_unit = str(l.get("unitOfMeasure", "EA"))
            if unit_of_measure and unit_of_measure != lot_unit:
                rep.add_error("E_UOM_MISMATCH", f"请求单位 {unit_of_measure} 与批次单位 {lot_unit} 不一致", path="$.unitOfMeasure")
            allowed_points = self._scenario_work_points()
            if not allowed_points or work_point_code not in allowed_points:
                rep.add_error("E_WORK_POINT_NOT_ALLOWED", f"作业点 {work_point_code} 不在场景允许列表内", path="$.workPointCode")
            running = [x for x in self._current_objects("OperationExecution")
                       if x.get("executionState") == "RUNNING" and x.get("productSnRef", {}).get("id") == product_sn_id]
            if not running:
                rep.add_error("E_NO_RUNNING_OPERATION", f"产品 {product_sn_id} 没有进行中的工序执行上下文", path="$.productSnId")
            if not rep.passed:
                return None, rep
            wo_id = p["workOrderRef"]["id"]
            cid = f"mc-{uuid.uuid4().hex[:10]}"; now = utc_now_rfc3339()
            version = str(source_version or "1")
            record = {"consumptionId": cid, "productSnId": product_sn_id, "workOrderId": wo_id, "materialLotId": material_lot_id, "workPointCode": work_point_code, "consumedQuantity": quantity, "unitOfMeasure": lot_unit, "actor": actor, "occurredAt": now, "recordedAt": now, "sourceSystem": "MES", "sourceVersion": version, "externalCallId": external_call_id}
            with self.ledger.conn:
                self.ledger.conn.execute(
                    "INSERT INTO material_consumptions (consumption_id, product_sn_id, work_order_id, material_lot_id, work_point_code, consumed_quantity, unit_of_measure, actor, occurred_at, source_record_id, source_system, source_version, external_call_id, recorded_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (cid, product_sn_id, wo_id, material_lot_id, work_point_code, quantity, lot_unit, actor, now, cid, "MES", version, external_call_id, now),
                )
            return record, rep
        return self._action_record("ConsumeMaterial", actor=actor, idempotency_key=idempotency_key,
                                   request={"productSnId": product_sn_id, "materialLotId": material_lot_id, "quantity": quantity,
                                            "workPointCode": work_point_code, "unitOfMeasure": unit_of_measure},
                                   operation=operation, role=role)

    def record_process_parameter(self, *, product_sn_id: str, execution_code: str, point_id: str,
                                 value: float, unit: str, work_point_code: str, actor: str,
                                 idempotency_key: str | None = None, role: str | None = "equipment-engineer",
                                 record_id: str | None = None) -> Any:
        """在已确认产品与工序执行上下文内记录过程参数，并保持幂等与审计。"""
        def operation() -> tuple[dict[str, Any] | None, ValidationReport]:
            rep = ValidationReport()
            product = self._current_object("ProductSN", product_sn_id)
            execution = self._current_object("OperationExecution", execution_code)
            if not product:
                rep.add_error(E_NOT_FOUND, f"未找到产品 {product_sn_id}", path="$.productSnId")
            if not execution:
                rep.add_error(E_NOT_FOUND, f"未找到工序执行 {execution_code}", path="$.executionCode")
            elif execution.get("productSnRef", {}).get("id") != product_sn_id:
                rep.add_error("E_EXECUTION_PRODUCT_MISMATCH", "工序执行不属于该产品", path="$.executionCode")
            if not rep.passed:
                return None, rep
            rid = record_id or f"rec-{execution_code}-{point_id}"
            existing = self._current_object("ProcessParameterRecord", rid)
            if existing:
                response = dict(existing)
                response["parameterOutcome"] = "ALREADY_RECORDED"
                return response, rep
            seq = len(self.ledger.list_parameter_records(limit=1000)) + 1
            sample = build_tightening_sample(
                point_id=point_id, value=float(value), unit=unit, sequence_number=seq,
                record_id=rid, data_origin=str(product.get("dataOrigin", "synthetic_demo")),
                authority_status=str(product.get("authorityStatus", "candidate_not_approved")),
            )
            sample.update({
                "roleId": str(execution.get("roleRef", {}).get("id") or "role-tightening-03"),
                "workPointCode": work_point_code,
                "executionId": execution_code,
                "productSnId": product_sn_id,
            })
            res = self.runner.process_telemetry_sample(sample, actor=actor, force_emit=True)
            if not res.accepted:
                for issue in res.report.issues:
                    rep.add_error(issue.code, issue.message, path=issue.path)
                if not rep.issues:
                    rep.add_error("E_PARAMETER_PIPELINE_REJECTED", "过程参数管道未接收采样", path="$.parameterRecord")
                return None, rep
            return res.parameter_record, rep
        return self._action_record(
            "RecordParameter", actor=actor, idempotency_key=idempotency_key, role=role,
            request={"productSnId": product_sn_id, "executionCode": execution_code, "pointId": point_id,
                     "value": float(value), "unit": unit, "workPointCode": work_point_code},
            operation=operation,
        )

    def request_inspection(self, *, inspection_id: str, execution_id: str, product_sn_id: str, inspection_type: str,
                           inspector_id: str, result: str = "CONDITIONAL", actor: str, idempotency_key: str | None = None,
                           summary_note: str = "", role: str | None = None,
                           source_version: str | None = None, external_call_id: str | None = None) -> Any:
        def operation() -> tuple[dict[str, Any] | None, ValidationReport]:
            rep = ValidationReport()
            e = self._current_object("OperationExecution", execution_id)
            p = self._current_object("ProductSN", product_sn_id)
            if not e:
                rep.add_error(E_NOT_FOUND, f"未找到工序执行 {execution_id}", path="$.executionId")
            if not p:
                rep.add_error(E_NOT_FOUND, f"未找到产品 {product_sn_id}", path="$.productSnId")
            if not rep.passed:
                return None, rep
            existing = self._current_object("InspectionRecord", inspection_id)
            if existing:
                same = (existing.get("executionRef", {}).get("id") == execution_id
                        and existing.get("productSnRef", {}).get("id") == product_sn_id
                        and existing.get("inspectionType") == inspection_type
                        and existing.get("inspectionResult") == result
                        and existing.get("inspectorId") == inspector_id)
                if not same:
                    rep.add_error("E_INSPECTION_ID_CONFLICT", f"检验编号 {inspection_id} 已用于不同内容的检验记录", path="$.inspectionId")
                    return None, rep
                response = dict(existing)
                response["inspectionOutcome"] = "ALREADY_RECORDED"
                return response, rep
            if e.get("productSnRef", {}).get("id") != product_sn_id:
                rep.add_error("E_INSPECTION_PRODUCT_MISMATCH", f"工序执行 {execution_id} 不属于产品 {product_sn_id}", path="$.executionId")
            if e.get("executionState") not in ("RUNNING", "COMPLETED"):
                rep.add_error("E_EXECUTION_STATE", f"工序执行状态为 {e.get('executionState')}，仅 RUNNING/COMPLETED 可请求检验", path="$.executionId")
            if result not in ("PASS", "FAIL", "CONDITIONAL"):
                rep.add_error("E_INSPECTION_RESULT_INVALID", f"检验结果 {result} 不在枚举 PASS/FAIL/CONDITIONAL 内", path="$.inspectionResult")
            if not rep.passed:
                return None, rep
            now = utc_now_rfc3339()
            version = str(source_version or "1")
            obj = {"kind": "InspectionRecord", "id": inspection_id, "revision": "rev-001", "dataOrigin": p["dataOrigin"], "authorityStatus": p["authorityStatus"], "temporalGroup": "historical_current_state", "sourceSystem": "QMS", "sourceRecordId": inspection_id, "sourceVersion": version, "occurredAt": now, "receivedAt": now, "recordedAt": now, "formedByAction": "REQUEST_INSPECTION", "inspectionType": inspection_type, "executionRef": {"kind": "OperationExecution", "id": execution_id, "revision": e["revision"]}, "productSnRef": {"kind": "ProductSN", "id": product_sn_id, "revision": p["revision"]}, "inspectorId": inspector_id, "inspectionResult": result, "summaryNote": summary_note}
            if external_call_id:
                obj["externalConfirmation"] = {"callId": external_call_id, "system": "QMS", "confirmed": True, "sourceVersion": version}
            edge = [{"relationFamily": "INSPECTION_FOR_EXECUTION", "source": {"kind": "InspectionRecord", "id": inspection_id, "revision": "rev-001"}, "target": obj["executionRef"]}]
            rep = self.ledger.upsert_cdm_object_and_outbox(obj=obj, actor=actor, action="REQUEST_INSPECTION", canonical_edges=edge, relation_registry=self.relation_registry, site_config=self.site_config)
            if not rep.passed:
                return None, rep
            return obj, rep
        return self._action_record("RequestInspection", actor=actor, idempotency_key=idempotency_key,
                                   request={"inspectionId": inspection_id, "executionId": execution_id, "productSnId": product_sn_id,
                                            "inspectionType": inspection_type, "inspectorId": inspector_id,
                                            "inspectionResult": result, "summaryNote": summary_note},
                                   operation=operation, role=role)

    def revoke_quality_release(self, product_sn_id: str, *, actor: str, idempotency_key: str | None = None,
                               reason: str = "", role: str | None = None) -> Any:
        def operation() -> tuple[dict[str, Any] | None, ValidationReport]:
            rep = ValidationReport()
            row = self.ledger.conn.execute("SELECT id, latest_revision FROM current_object_revisions WHERE kind='QualityGateRelease' AND id IN (SELECT gate_release_id FROM quality_gate_releases WHERE product_sn_id=? AND decision='RELEASED') ORDER BY updated_at DESC LIMIT 1", (product_sn_id,)).fetchone()
            if not row:
                rep.add_error(E_NOT_FOUND, f"产品 {product_sn_id} 没有可撤销的质量放行", path="$.productSnId")
                return None, rep
            p = self._current_object("ProductSN", product_sn_id)
            if not p:
                rep.add_error(E_NOT_FOUND, f"未找到产品 {product_sn_id}", path="$.productSnId")
                return None, rep
            wo = self._current_object("WorkOrder", p.get("workOrderRef", {}).get("id", ""))
            if not wo:
                rep.add_error(E_NOT_FOUND, "产品关联的工单不存在", path="$.productSnId")
            elif wo.get("orderStatus") in ("COMPLETED", "CANCELLED"):
                rep.add_error("E_WORK_ORDER_STATE", f"工单状态为 {wo.get('orderStatus')}，不能撤销质量放行", path="$.productSnId")
            if not rep.passed:
                return None, rep
            current = self.ledger.conn.execute("SELECT payload_json FROM cdm_objects WHERE kind='QualityGateRelease' AND id=? AND revision=?", (row["id"], row["latest_revision"])).fetchone()
            prev = json.loads(current["payload_json"]); now = utc_now_rfc3339(); obj = dict(prev)
            obj.update({"revision": self.ledger._next_revision(str(row["latest_revision"])), "decision": "BLOCKED", "receivedAt": now, "recordedAt": now})
            obj["summaryNote"] = reason
            rep = self.ledger.upsert_cdm_object_and_outbox(obj=obj, actor=actor, action="REVOKE_QUALITY_RELEASE", relation_registry=self.relation_registry, site_config=self.site_config)
            if not rep.passed:
                return None, rep
            held = dict(p)
            held.update({"revision": self.ledger._next_revision(str(p["revision"])), "lifecycleState": "HOLD", "receivedAt": now, "recordedAt": now})
            rep = self.ledger.upsert_cdm_object_and_outbox(obj=held, actor=actor, action="REVOKE_QUALITY_RELEASE_HOLD_PRODUCT", relation_registry=self.relation_registry, site_config=self.site_config)
            if not rep.passed:
                return None, rep
            return obj, rep
        return self._action_record("RevokeQualityRelease", actor=actor, idempotency_key=idempotency_key,
                                   request={"productSnId": product_sn_id, "reason": reason}, operation=operation, role=role)

    def _create_config_backup(self, env: str, *, reason: str = "AUTO") -> dict[str, Any]:
        """覆盖 active_config 前自动创建带时间戳的快照备份（最多保留 30 份）。"""
        now = datetime.now(timezone.utc)
        stamp = now.strftime("%Y%m%dT%H%M%S_%fZ")
        backup_name = f"{env}_{stamp}_{uuid.uuid4().hex[:6]}.json"
        cfg = self._configs[env]
        payload = {
            "backupName": backup_name,
            "environment": env,
            "createdAt": utc_now_rfc3339(),
            "reason": reason,
            "configVersion": cfg.get("configVersion", "0.1.0"),
            "config": cfg,
        }
        (self._backups_dir / backup_name).write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        existing = sorted(self._backups_dir.glob(f"{env}_*.json"), reverse=True)
        for old_path in existing[30:]:
            old_path.unlink(missing_ok=True)
        return {
            "backupName": backup_name,
            "environment": env,
            "createdAt": payload["createdAt"],
            "reason": reason,
            "configVersion": payload["configVersion"],
        }

    def _save_and_reload_config(
        self,
        candidate: dict[str, Any],
        *,
        action: str,
        actor: str,
        create_backup: bool = True,
    ) -> ValidationReport:
        """受控保存运行态配置：prod 禁止热改，保存前自动备份并强制走 core 校验与审计留痕。"""
        report = ValidationReport()
        if candidate.get("environment") == "prod":
            report.add_error(
                E_CONFIG_INVALID,
                "prod 生产环境禁止直接热改配置，必须经离线契约门禁与版本冻结发布",
                path="$.environment",
            )
            return report

        _enrich_working_ports_and_compat(candidate)
        conn_lib.enrich_connections(candidate)
        dp_lib.enrich_device_profiles(candidate)
        rep = validate_site_config(candidate)
        report.merge(rep)
        if not report.passed:
            return report

        # 校验受控边缘预处理规则（严禁 condition.custom 等进入运行态）
        try:
            new_engine = EdgeConditionEngine(candidate)
        except ConditionEngineError as exc:
            report.add_error(exc.code, exc.message, path="$.edgeConditions")
            return report

        prev = self.site_config
        if create_backup:
            self._create_config_backup(self.current_env, reason=action)

        cfg_path = self._active_config_path(self.current_env)
        cfg_path.write_text(json.dumps(candidate, ensure_ascii=False, indent=2), encoding="utf-8")

        self._configs[self.current_env] = candidate
        self._dags[self.current_env] = build_config_dag(candidate)
        self._runners[self.current_env] = DeterministicPipelineRunner(
            site_config=candidate,
            ledger=self.ledger,
            schema_validator=self.schema_validator,
            relation_registry=self.relation_registry,
            scenario=self.scenario,
        )
        self._condition_engines[self.current_env] = new_engine
        self._drafts[self.current_env] = None

        with self.ledger.conn:
            write_audit_record(
                self.ledger.conn,
                tx_id=f"tx-{uuid.uuid4().hex[:12]}",
                action=action,
                actor=actor,
                target_kind="SiteConfiguration",
                target_id=f"site-config-{self.current_env}",
                target_revision=str(candidate.get("configVersion", "0.1.0")),
                before_state={
                    "pointBindingsCount": len(prev.get("pointBindings", [])),
                    "edgeConditionsCount": len(prev.get("edgeConditions", [])),
                    "assetRoleMappings": prev.get("assetRoleMappings", []),
                },
                after_state={
                    "pointBindingsCount": len(candidate.get("pointBindings", [])),
                    "edgeConditionsCount": len(candidate.get("edgeConditions", [])),
                    "assetRoleMappings": candidate.get("assetRoleMappings", []),
                },
                recorded_at=utc_now_rfc3339(),
            )
        return report

    # --- 1. 只读 CDM 模型与规范关系白名单 ---

    def get_readonly_models_view(self) -> dict[str, Any]:
        """返回 4 域 16 个核心对象多视图中文目录、规范关系图谱与结构化代码对照表。"""
        objects_dir = self.root_dir / "profiles" / "schemas" / "objects"
        objects: list[dict[str, Any]] = []
        for schema_path in sorted(objects_dir.glob("*.schema.json")):
            doc = json.loads(schema_path.read_text(encoding="utf-8"))
            kind = schema_path.stem.replace(".schema", "")
            title = doc.get("title", schema_path.stem)
            domain = title.split("-")[0].strip() if "-" in title else "未分类"
            all_of_branches = doc.get("allOf") or []
            local_branches = [
                branch
                for branch in all_of_branches
                if isinstance(branch, dict)
                and branch.get("$ref") != "common/metadata.schema.json#/$defs/BaseEntity"
                and ("properties" in branch or "required" in branch)
            ] or [doc]
            req_list: list[str] = []
            props: dict[str, Any] = {}
            for branch in local_branches:
                for req_field in branch.get("required", []):
                    if req_field not in req_list:
                        req_list.append(req_field)
                props.update(branch.get("properties", {}))
            req_set = set(req_list)
            cat = gov_cat.OBJECT_CATALOG.get(kind, {})

            fields = []
            for fname, fspec in props.items():
                if fname == "kind":
                    continue
                zh_label, zh_desc = gov_cat.FIELD_ZH_DOCS.get(fname, (fname, "规范字段"))
                if "$ref" in fspec:
                    ftype = "对象引用" if "IdentityRef" in fspec["$ref"] else "规范枚举/引用"
                elif "enum" in fspec:
                    ftype = f"枚举 ({' / '.join(str(x) for x in fspec['enum'])})"
                elif fspec.get("type") == "array":
                    ftype = "数组列表"
                else:
                    ftype = str(fspec.get("type", "object"))
                fields.append(
                    {
                        "name": fname,
                        "labelZh": zh_label,
                        "typeLabel": ftype,
                        "required": fname in req_set,
                        "description": zh_desc,
                    }
                )

            objects.append(
                {
                    "kind": kind,
                    "domain": domain,
                    "domainLabel": cat.get("domainLabel", domain),
                    "displayName": cat.get("displayName", kind),
                    "businessSummary": cat.get("businessSummary", title),
                    "authoritySource": cat.get("authoritySource", "受控标准"),
                    "relatedTopics": cat.get("relatedTopics", []),
                    "sampleRecord": cat.get("sampleRecord", {"kind": kind}),
                    "businessSampleRows": cat.get("businessSampleRows", []),
                    "actionSpec": gov_cat.get_object_action_spec(kind),
                    "relatedRuleIds": [
                        r["ruleId"]
                        for r in gov_cat.RULE_GATE_EDGES
                        if r["sourceKind"] == kind or r["targetKind"] == kind
                    ],
                    "title": title,
                    "requiredFields": list(req_list),
                    "fields": fields,
                    "schemaFile": f"profiles/schemas/objects/{schema_path.name}",
                }
            )

        domain_rank = {d: i for i, d in enumerate(gov_cat.DOMAIN_ORDER)}
        objects.sort(key=lambda o: (domain_rank.get(o["domainLabel"], 99), o["kind"]))

        relations = []
        for fam, spec in self.relation_registry.get("relationFamilies", {}).items():
            relations.append(
                {
                    "relationFamily": fam,
                    "writeStatus": spec.get("writeStatus"),
                    "cardinality": spec.get("cardinality"),
                    "approvedEndpointPairs": spec.get("approvedEndpointPairs", []),
                    "description": spec.get("description", ""),
                }
            )
        raw_tables = self.lookup_maps.list_tables()
        return {
            "readonly": True,
            "notice": "核心单据栏目由上游标准包版本受控管理，下游工厂控制面仅做映射与执行消费。",
            "standardPackage": gov_cat.STANDARD_PACKAGE_META,
            "domainOrder": gov_cat.DOMAIN_ORDER,
            "objectCount": len(objects),
            "objects": objects,
            "canonicalRelations": relations,
            "relationGraph": gov_cat.build_relation_graph(self.relation_registry),
            "forbiddenBroadRelations": self.relation_registry.get("forbiddenBroadRelations", []),
            "lookupMaps": raw_tables,
            "lookupMapTables": gov_cat.build_lookup_map_tables(raw_tables),
        }

    def get_governance_overview(self) -> dict[str, Any]:
        """返回上游标准包版本、第一层底线硬红线审计及第二层业务策略配置。"""
        issues = self.ledger.list_issues(limit=500)
        audit_ok, audit_errors = verify_audit_chain(self.ledger.conn)
        hard_rules: list[dict[str, Any]] = []
        for rule in gov_cat.HARD_GUARDRAILS:
            prefixes = tuple(rule.get("matchPrefixes", []))
            matched = [
                it
                for it in issues
                if str(it.get("test_rule_code") or "").startswith(prefixes)
                or str(it.get("error_code") or "").startswith(prefixes)
            ]
            item = {
                "ruleId": rule["ruleId"],
                "title": rule["title"],
                "scope": rule["scope"],
                "mechanism": rule["mechanism"],
                "cannotDisableReason": rule["cannotDisableReason"],
                "businessScopeZh": rule.get("businessScopeZh", rule["scope"]),
                "businessMechanismZh": rule.get("businessMechanismZh", rule["mechanism"]),
                "businessReasonZh": rule.get("businessReasonZh", rule["cannotDisableReason"]),
                "status": "ACTIVE",
                "interceptCount": len(matched),
                "lastTriggeredAt": matched[0]["created_at"] if matched else None,
            }
            if rule["ruleId"] == "AUDIT":
                item["status"] = "ACTIVE" if audit_ok else "TAMPER_ALERT"
                item["interceptCount"] = len(audit_errors)
            hard_rules.append(item)

        effective = gov_cat.extract_effective_policies(self.site_config)
        draft_cfg = self._drafts.get(self.current_env)
        draft_pol = gov_cat.extract_effective_policies(draft_cfg) if draft_cfg is not None else None

        validation_summary: dict[str, Any] | None = None
        report_file = self.root_dir / "output" / "contract_validation_report.json"
        if report_file.exists():
            try:
                raw_rep = json.loads(report_file.read_text(encoding="utf-8"))
                checks = raw_rep.get("checks", {})
                validation_summary = {
                    "overallPassed": bool(raw_rep.get("overall_passed")),
                    "generatedAt": raw_rep.get("generatedAt"),
                    "passedCount": sum(1 for v in checks.values() if isinstance(v, dict) and v.get("passed")),
                    "totalCount": len(checks),
                }
            except Exception:  # noqa: BLE001
                validation_summary = None

        return {
            "environment": self.current_env,
            "isReadOnly": self.site_config.get("environment") == "prod",
            "hasDraft": draft_cfg is not None,
            "standardPackage": gov_cat.STANDARD_PACKAGE_META,
            "contractValidationSummary": validation_summary,
            "hardGuardrails": hard_rules,
            "configurablePolicies": gov_cat.build_policy_descriptors(effective, draft_pol),
            "effectivePolicies": effective,
            "draftPolicies": draft_pol or effective,
        }

    def get_data_lineage_matrix(self) -> dict[str, Any]:
        """BL-001：只读返回数据归属与通道流向图（VSM 4.0 泳道矩阵）自动投影。"""
        from control_plane.data_lineage import build_data_lineage_matrix

        return build_data_lineage_matrix(self)

    # --- 2. 只读 UNS 契约拓扑 ---

    def get_readonly_uns_topology(self) -> dict[str, Any]:
        """按工程/业务/运行/Sparkplug 四边界分组只读展示 Topic 与 Data Contract。"""
        groups: dict[str, list[dict[str, Any]]] = {
            "engineering": [],
            "business": [],
            "telemetry": [],
        }
        for topic, contract in self.site_config.get("topicContracts", {}).items():
            parsed, _ = parse_and_validate_topic(topic, is_publish=True)
            ns = parsed.namespace if parsed else "telemetry"
            groups.setdefault(ns, []).append(
                {
                    "topic": topic,
                    "namespace": ns,
                    "dataClass": contract.get("dataClass"),
                    "eventType": contract.get("eventType"),
                    "majorVersion": contract.get("majorVersion"),
                    "allowedSchemaVersions": contract.get("allowedSchemaVersions", []),
                    "qos": contract.get("qos", 1),
                    "retained": contract.get("retained", False),
                    "publishers": contract.get("publishers", []),
                    "forbiddenPublishers": contract.get("forbiddenPublishers", []),
                    "dataSteward": contract.get("dataSteward"),
                    "sla": contract.get("sla"),
                    "securityClass": contract.get("securityClass"),
                    "replaySource": contract.get("replaySource"),
                    "retentionTier": contract.get("retentionTier"),
                }
            )
        return {
            "readonly": True,
            "environment": self.current_env,
            "notice": "严格受控 UNS 契约视图（不开放自由命名空间树）；原生 Sparkplug 路径 spBv1.0/... 保留无环境前缀隔离边界。",
            "sparkplugBoundaryExample": f"spBv1.0/{self.site_config['enterprise']}/DDATA/edge-03/nutrunner-07",
            "groups": groups,
        }

    # --- 3. 资产端口与配置控制（2D 连线 + DAG 删除影响检查） ---

    def get_config_view(self) -> dict[str, Any]:
        """返回运行态现场配置、端口连线关系与节点依赖图。"""
        cfg = self.site_config
        dag_edges = [
            {"from": provider, "to": dep}
            for provider, deps in sorted(self.dag.edges.items())
            for dep in sorted(deps)
        ]
        all_nodes = sorted(set(self.dag.edges.keys()) | set(self.dag.reverse_edges.keys()))
        return {
            "environment": self.current_env,
            "dataOrigin": cfg.get("dataOrigin"),
            "authorityStatus": cfg.get("authorityStatus"),
            "enterprise": cfg.get("enterprise"),
            "site": cfg.get("site"),
            "manufacturingRoles": cfg.get("manufacturingRoles", []),
            "physicalAssets": cfg.get("physicalAssets", []),
            "assetRoleMappings": cfg.get("assetRoleMappings", []),
            "dataPoints": cfg.get("dataPoints", []),
            "pointBindings": cfg.get("pointBindings", []),
            "edgeConditions": self.condition_engine.list_conditions(),
            "pipelines": cfg.get("pipelines", []),
            "dagNodes": all_nodes,
            "dagEdges": dag_edges,
            "hasDraft": self._drafts.get(self.current_env) is not None,
            "backupsCount": len(list(self._backups_dir.glob(f"{self.current_env}_*.json"))),
            "isReadOnly": cfg.get("environment") == "prod",
        }

    # --- 3.1 草稿暂存、结构化 Diff、自动备份与一键回滚 ---

    def _ensure_draft(self) -> dict[str, Any]:
        draft = self._drafts.get(self.current_env)
        if draft is None:
            draft = json.loads(json.dumps(self.site_config))
            if "edgeConditions" not in draft:
                draft["edgeConditions"] = default_demo_edge_conditions()
            self._drafts[self.current_env] = draft
        return draft

    @staticmethod
    def _compute_config_diff(base_cfg: dict[str, Any], draft_cfg: dict[str, Any]) -> dict[str, Any]:
        items: list[dict[str, Any]] = []

        def diff_keyed(section: str, key_fn) -> None:
            base_map = {key_fn(x): x for x in base_cfg.get(section, [])}
            draft_map = {key_fn(x): x for x in draft_cfg.get(section, [])}
            for k in sorted(set(base_map.keys()) | set(draft_map.keys())):
                if k not in base_map:
                    items.append(
                        {
                            "section": section,
                            "changeType": "ADDED",
                            "itemId": k,
                            "before": None,
                            "after": draft_map[k],
                            "summary": f"新增 {section} 项 {k}",
                        }
                    )
                elif k not in draft_map:
                    items.append(
                        {
                            "section": section,
                            "changeType": "REMOVED",
                            "itemId": k,
                            "before": base_map[k],
                            "after": None,
                            "summary": f"移除 {section} 项 {k}",
                        }
                    )
                elif base_map[k] != draft_map[k]:
                    items.append(
                        {
                            "section": section,
                            "changeType": "MODIFIED",
                            "itemId": k,
                            "before": base_map[k],
                            "after": draft_map[k],
                            "summary": f"变更 {section} 项 {k}",
                        }
                    )

        diff_keyed("pointBindings", lambda x: str(x.get("id")))
        diff_keyed("physicalAssets", lambda x: str(x.get("id")))
        diff_keyed("assetConnections", lambda x: str(x.get("id")))
        diff_keyed("deviceProfiles", lambda x: str(x.get("id")))
        diff_keyed("edgeConditions", lambda x: str(x.get("conditionId")))
        diff_keyed("assetRoleMappings", lambda x: f"{x.get('assetId')}->{x.get('roleId')}")

        base_pol = gov_cat.extract_effective_policies(base_cfg)
        draft_pol = gov_cat.extract_effective_policies(draft_cfg)
        if base_pol["maxClockSkewMs"] != draft_pol["maxClockSkewMs"]:
            items.append(
                {
                    "section": "maxClockSkewMs",
                    "changeType": "MODIFIED",
                    "itemId": "maxClockSkewMs",
                    "before": base_pol["maxClockSkewMs"],
                    "after": draft_pol["maxClockSkewMs"],
                    "summary": f"时钟偏差容忍上限 {base_pol['maxClockSkewMs']} → {draft_pol['maxClockSkewMs']} ms",
                }
            )
        for pkey in ("defaultStaleThresholdMs", "autoNcrOnToleranceFail"):
            if base_pol[pkey] != draft_pol[pkey]:
                items.append(
                    {
                        "section": "governancePolicies",
                        "changeType": "MODIFIED",
                        "itemId": pkey,
                        "before": base_pol[pkey],
                        "after": draft_pol[pkey],
                        "summary": f"业务策略 {pkey}: {base_pol[pkey]} → {draft_pol[pkey]}",
                    }
                )

        counts = {
            "added": sum(1 for i in items if i["changeType"] == "ADDED"),
            "modified": sum(1 for i in items if i["changeType"] == "MODIFIED"),
            "removed": sum(1 for i in items if i["changeType"] == "REMOVED"),
        }
        return {
            "hasChanges": len(items) > 0,
            "summary": counts,
            "items": items,
        }

    def get_draft_view(self) -> dict[str, Any]:
        """返回当前环境的未发布草稿与结构化 Diff。"""
        draft = self._drafts.get(self.current_env)
        if draft is None:
            return {
                "environment": self.current_env,
                "hasDraft": False,
                "diff": {"hasChanges": False, "summary": {"added": 0, "modified": 0, "removed": 0}, "items": []},
                "draftBindingsCount": len(self.site_config.get("pointBindings", [])),
                "draftConditionsCount": len(self.site_config.get("edgeConditions", [])),
            }
        diff = self._compute_config_diff(self.site_config, draft)
        return {
            "environment": self.current_env,
            "hasDraft": True,
            "diff": diff,
            "draftBindingsCount": len(draft.get("pointBindings", [])),
            "draftConditionsCount": len(draft.get("edgeConditions", [])),
        }

    def stage_draft_binding(self, payload: dict[str, Any]) -> dict[str, Any]:
        """将 2D 连线/点位绑定修改暂存到草稿（经 validate_site_config 强校验，未写入运行配置）。"""
        candidate = json.loads(json.dumps(self._ensure_draft()))
        bindings = [b for b in candidate.get("pointBindings", []) if b["id"] != payload["id"]]
        new_pb: dict[str, Any] = {
            "kind": "PointBinding",
            "id": payload["id"],
            "revision": payload.get("revision", "rev-001"),
            "pointId": payload["pointId"],
            "assetId": payload["assetId"],
            "roleId": payload["roleId"],
            "protocol": payload["protocol"],
            "protocolAddress": payload["protocolAddress"],
        }
        if payload.get("portId"):
            new_pb["portId"] = payload["portId"]
        bindings.append(new_pb)
        candidate["pointBindings"] = bindings
        rep = validate_site_config(candidate)
        if not rep.passed:
            return {"staged": False, "report": rep.to_dict(), "draft": self.get_draft_view()}
        self._drafts[self.current_env] = candidate
        return {"staged": True, "report": rep.to_dict(), "draft": self.get_draft_view()}

    def stage_draft_role_mapping(
        self,
        *,
        role_id: str,
        asset_id: str,
        active: bool = True,
    ) -> dict[str, Any]:
        """暂存 DEC-04 物理资产在制造角色下的主备激活切换至草稿。"""
        candidate = json.loads(json.dumps(self._ensure_draft()))
        assets_by_id = {str(a["id"]): a for a in candidate.get("physicalAssets", []) if "id" in a}
        target_asset = assets_by_id.get(asset_id)
        if target_asset is None:
            rep = ValidationReport()
            rep.add_error(E_NOT_FOUND, f"未找到物理资产 {asset_id!r}", path="$.assetRoleMappings")
            return {"staged": False, "report": rep.to_dict(), "draft": self.get_draft_view()}

        target_class = target_asset.get("assetClass")
        mappings = candidate.get("assetRoleMappings", [])
        found = False
        for m in mappings:
            if m.get("roleId") != role_id:
                continue
            if m.get("assetId") == asset_id:
                m["active"] = bool(active)
                found = True
            elif active and target_class and assets_by_id.get(m.get("assetId", ""), {}).get("assetClass") == target_class:
                m["active"] = False

        if not found:
            rep = ValidationReport()
            rep.add_error(
                E_NOT_FOUND,
                f"未在 assetRoleMappings 中找到 ({role_id}, {asset_id}) 挂接关系。",
                path="$.assetRoleMappings",
            )
            return {"staged": False, "report": rep.to_dict(), "draft": self.get_draft_view()}

        rep = validate_site_config(candidate)
        if not rep.passed:
            return {"staged": False, "report": rep.to_dict(), "draft": self.get_draft_view()}
        self._drafts[self.current_env] = candidate
        return {"staged": True, "report": rep.to_dict(), "draft": self.get_draft_view()}

    # --- 3.3 现场连接（一条连接 = 一个物理资产）：列表、详情、草稿变更 ---

    def _stage_candidate(self, cand: dict[str, Any], local_rep: ValidationReport) -> dict[str, Any]:
        """局部校验与整份站点配置校验通过后才暂存到草稿。"""
        if not local_rep.passed:
            return {"staged": False, "report": local_rep.to_dict(), "draft": self.get_draft_view()}
        full = validate_site_config(cand)
        if not full.passed:
            return {"staged": False, "report": full.to_dict(), "draft": self.get_draft_view()}
        self._drafts[self.current_env] = cand
        return {"staged": True, "report": full.to_dict(), "draft": self.get_draft_view()}

    def _effective_cfg(self) -> dict[str, Any]:
        return self._drafts.get(self.current_env) or self.site_config

    def _asset_status_map(self, cfg: dict[str, Any]) -> dict[str, dict[str, Any]]:
        """由入账样本时间推导每个资产的状态（接收中 / 断流 / 无数据）。"""
        now = datetime.now(timezone.utc)
        ts_by_asset: dict[str, list[datetime]] = {}
        for rec in self.ledger.list_parameter_records(limit=500):
            aid = (rec.get("physicalAssetRef") or {}).get("id")
            raw_ts = rec.get("receivedAt") or rec.get("occurredAt")
            if not aid or not raw_ts:
                continue
            dt, rep = validate_rfc3339(raw_ts, "ts", required=False)
            if dt is not None and rep.passed:
                ts_by_asset.setdefault(aid, []).append(dt)
        result: dict[str, dict[str, Any]] = {}
        for conn in cfg.get("assetConnections", []):
            aid = conn["assetId"]
            bound = {b["pointId"] for b in cfg.get("pointBindings", []) if b.get("assetId") == aid}
            intervals = [
                int(c["intervalBeforeAlarmMs"])
                for c in cfg.get("edgeConditions", []) or []
                if c.get("conditionType") == "condition.alarm" and c.get("pointId") in bound
            ]
            default_stale = int((cfg.get("governancePolicies") or {}).get("defaultStaleThresholdMs", 15000))
            threshold = min(intervals) if intervals else default_stale
            st = conn_lib.derive_status(ts_by_asset.get(aid, []), now, threshold)
            st["staleThresholdMs"] = threshold
            result[aid] = st
        return result

    def list_asset_connections(self) -> dict[str, Any]:
        cfg = self._effective_cfg()
        draft = self._drafts.get(self.current_env)
        rows = conn_lib.build_rows(
            cfg,
            self._asset_status_map(cfg),
            base_cfg=self.site_config if draft is not None else None,
        )
        return {
            "environment": self.current_env,
            "hasDraft": draft is not None,
            "isReadOnly": self.site_config.get("environment") == "prod",
            "items": rows,
        }

    def get_asset_connection(self, name: str) -> dict[str, Any]:
        cfg = self._effective_cfg()
        conn = next((c for c in cfg.get("assetConnections", []) if c.get("name") == name), None)
        if conn is None:
            raise ConditionEngineError(E_NOT_FOUND, f"未找到连接 {name}。", status_code=404)
        rows = {r["name"]: r for r in self.list_asset_connections()["items"]}
        asset = next(a for a in cfg["physicalAssets"] if a["id"] == conn["assetId"])
        bindings = [b for b in cfg.get("pointBindings", []) if b.get("assetId") == conn["assetId"]]
        ports = []
        for p in asset.get("ports", []):
            used = [
                b
                for b in bindings
                if b.get("portId") == p["portId"] or b.get("protocolAddress") == p.get("protocolAddress")
            ]
            ports.append(
                {
                    **p,
                    "bindingIds": [b["id"] for b in used],
                    "boundPointIds": [b["pointId"] for b in used],
                }
            )
        return {
            **rows[name],
            "settings": conn.get("settings", {}),
            "bindingProtocol": conn_lib.CONNECTION_PROTOCOLS[conn["protocol"]],
            "asset": {k: v for k, v in asset.items() if k != "ports"},
            "ports": ports,
            "bindings": bindings,
            "assetRoleMappings": [m for m in cfg.get("assetRoleMappings", []) if m.get("assetId") == conn["assetId"]],
            "dataPoints": cfg.get("dataPoints", []),
        }

    def get_asset_connection_usage(self, name: str) -> dict[str, Any]:
        usage = conn_lib.build_usage(self._effective_cfg(), name)
        if usage is None:
            raise ConditionEngineError(E_NOT_FOUND, f"未找到连接 {name}。", status_code=404)
        return usage

    def stage_draft_connection(self, payload: dict[str, Any]) -> dict[str, Any]:
        cand, rep = conn_lib.apply_connection_upsert(self._ensure_draft(), payload)
        return self._stage_candidate(cand, rep)

    def stage_draft_connection_delete(self, name: str) -> dict[str, Any]:
        cand, rep = conn_lib.apply_connection_delete(self._ensure_draft(), name)
        return self._stage_candidate(cand, rep)

    def stage_draft_port(self, payload: dict[str, Any]) -> dict[str, Any]:
        action = str(payload.get("action") or "upsert").lower()
        asset_id = str(payload.get("assetId") or "")
        if action == "delete":
            cand, rep = conn_lib.apply_port_delete(self._ensure_draft(), asset_id, str(payload.get("portId") or ""))
        else:
            cand, rep = conn_lib.apply_port_upsert(self._ensure_draft(), asset_id, payload.get("port") or {})
        return self._stage_candidate(cand, rep)

    def stage_draft_ports_csv(self, asset_id: str, raw_text: str) -> dict[str, Any]:
        cand, rep, count = conn_lib.apply_ports_csv(self._ensure_draft(), asset_id, raw_text)
        res = self._stage_candidate(cand, rep)
        res["imported"] = count if res["staged"] else 0
        return res

    def stage_draft_binding_delete(self, binding_id: str) -> dict[str, Any]:
        cand = json.loads(json.dumps(self._ensure_draft()))
        before = len(cand.get("pointBindings", []))
        cand["pointBindings"] = [b for b in cand.get("pointBindings", []) if b.get("id") != binding_id]
        rep = ValidationReport()
        if len(cand["pointBindings"]) == before:
            rep.add_error(E_NOT_FOUND, f"草稿中未找到点位绑定 {binding_id!r}", path="$.bindingId")
        return self._stage_candidate(cand, rep)

    def stage_draft_condition(self, payload: dict[str, Any]) -> dict[str, Any]:
        """暂存新增或修改受控边缘预处理规则到草稿（严禁 condition.custom）。"""
        draft = json.loads(json.dumps(self._ensure_draft()))
        points_by_id = {str(p["id"]): p for p in draft.get("dataPoints", []) if "id" in p}
        action = str(payload.get("action") or "upsert").lower()
        conds = list(draft.get("edgeConditions") or default_demo_edge_conditions())

        if action == "delete":
            cid = str(payload.get("conditionId") or "").strip()
            new_conds = [c for c in conds if str(c.get("conditionId")) != cid]
            if len(new_conds) == len(conds):
                raise ConditionEngineError(E_NOT_FOUND, f"草稿中未找到规则 {cid}。", status_code=404)
            draft["edgeConditions"] = new_conds
        else:
            normalized = EdgeConditionEngine.validate_condition_spec(payload, points_by_id)
            cid = normalized["conditionId"]
            new_conds = [c for c in conds if str(c.get("conditionId")) != cid]
            new_conds.append(normalized)
            draft["edgeConditions"] = new_conds

        self._drafts[self.current_env] = draft
        return {"staged": True, "draft": self.get_draft_view()}

    def stage_draft_policies(self, payload: dict[str, Any]) -> dict[str, Any]:
        """校验并暂存第二层业务策略门禁参数至当前环境草稿。"""
        if self.site_config.get("environment") == "prod":
            rep = ValidationReport()
            rep.add_error(E_CONFIG_INVALID, "prod 环境禁止在线修改策略草稿", path="$.environment")
            return {"staged": False, "report": rep.to_dict(), "draft": self.get_draft_view()}

        draft = json.loads(json.dumps(self._ensure_draft()))
        current_pol = gov_cat.extract_effective_policies(draft)
        merged, rep = gov_cat.validate_and_normalize_policies(payload, current_pol)
        if not rep.passed:
            return {"staged": False, "report": rep.to_dict(), "draft": self.get_draft_view()}

        draft["maxClockSkewMs"] = merged["maxClockSkewMs"]
        draft["governancePolicies"] = {
            "defaultStaleThresholdMs": merged["defaultStaleThresholdMs"],
            "autoNcrOnToleranceFail": merged["autoNcrOnToleranceFail"],
        }
        full_rep = validate_site_config(draft)
        if not full_rep.passed:
            return {"staged": False, "report": full_rep.to_dict(), "draft": self.get_draft_view()}

        self._drafts[self.current_env] = draft
        return {
            "staged": True,
            "report": full_rep.to_dict(),
            "draft": self.get_draft_view(),
            "governance": self.get_governance_overview(),
        }

    def publish_draft(self, *, actor: str = "config-admin") -> dict[str, Any]:
        """先自动备份再原子发布草稿到运行态并刷新 DAG/Pipeline/EdgeConditionEngine。"""
        draft = self._drafts.get(self.current_env)
        if draft is None:
            return {
                "published": False,
                "reason": "当前没有待发布草稿。",
                "draft": self.get_draft_view(),
            }
        diff = self._compute_config_diff(self.site_config, draft)
        rep = self._save_and_reload_config(draft, action="PUBLISH_CONFIG_DRAFT", actor=actor, create_backup=True)
        return {
            "published": rep.passed,
            "diff": diff,
            "report": rep.to_dict(),
            "backups": self.list_config_backups(),
        }

    def discard_draft(self) -> dict[str, Any]:
        """丢弃当前环境未发布的草稿。"""
        self._drafts[self.current_env] = None
        return self.get_draft_view()

    def list_config_backups(self) -> list[dict[str, Any]]:
        """列出当前环境可用的历史自动备份快照（按时间倒序）。"""
        backups: list[dict[str, Any]] = []
        for path in sorted(self._backups_dir.glob(f"{self.current_env}_*.json"), reverse=True):
            try:
                doc = json.loads(path.read_text(encoding="utf-8"))
                cfg = doc.get("config", {})
                backups.append(
                    {
                        "backupName": doc.get("backupName", path.name),
                        "environment": doc.get("environment", self.current_env),
                        "createdAt": doc.get("createdAt"),
                        "reason": doc.get("reason", "AUTO"),
                        "configVersion": doc.get("configVersion", cfg.get("configVersion")),
                        "pointBindingsCount": len(cfg.get("pointBindings", [])),
                        "edgeConditionsCount": len(cfg.get("edgeConditions", [])),
                    }
                )
            except Exception:
                continue
        return backups

    def rollback_config(self, backup_name: str, *, actor: str = "config-admin") -> dict[str, Any]:
        """一键回滚到指定历史备份快照，并记录完整防篡改审计链。"""
        if not backup_name or Path(backup_name).name != backup_name or "/" in backup_name or "\\" in backup_name:
            raise ConditionEngineError(E_CONFIG_INVALID, f"非法备份文件名：{backup_name!r}", status_code=400)
        target = (self._backups_dir / backup_name).resolve()
        if target.parent != self._backups_dir.resolve() or not target.exists():
            raise ConditionEngineError(E_NOT_FOUND, f"未找到配置备份：{backup_name}", status_code=404)

        doc = json.loads(target.read_text(encoding="utf-8"))
        if doc.get("environment") != self.current_env:
            raise ConditionEngineError(
                E_CONFIG_INVALID,
                f"备份环境 {doc.get('environment')} 与当前环境 {self.current_env} 不匹配。",
                status_code=400,
            )
        restored_cfg = doc.get("config")
        if not isinstance(restored_cfg, dict):
            raise ConditionEngineError(E_CONFIG_INVALID, "备份文件内容已损坏。", status_code=400)

        rep = self._save_and_reload_config(
            restored_cfg,
            action=f"ROLLBACK_CONFIG:{backup_name}",
            actor=actor,
            create_backup=True,
        )
        return {
            "rolledBack": rep.passed,
            "restoredFrom": backup_name,
            "report": rep.to_dict(),
            "backups": self.list_config_backups(),
        }

    # --- 3.2 单点位 Test Read 与受控边缘预处理规则 ---

    def test_read_point(self, point_id: str) -> dict[str, Any]:
        """单点位测试读取：校验注册与绑定状态，返回最新采样值与规范元数据（禁止伪造实时值）。"""
        t0 = time.perf_counter()
        point = next((p for p in self.site_config.get("dataPoints", []) if p.get("id") == point_id), None)
        if point is None:
            raise ConditionEngineError(E_NOT_FOUND, f"未找到已注册点位 {point_id}。", status_code=404)

        binding = next(
            (b for b in self.site_config.get("pointBindings", []) if b.get("pointId") == point_id),
            None,
        )
        latest = self._latest_point_values.get(self.current_env, {}).get(point_id)
        if latest is None:
            # 回溯查询账本中是否已有持久化参数记录
            for rec in self.ledger.list_parameter_records(limit=50):
                if rec.get("parameterCode") == point_id or rec.get("pointId") == point_id:
                    latest = {
                        "value": rec.get("measuredValue"),
                        "unit": rec.get("engineeringUnit") or point.get("engineeringUnit"),
                        "evaluationResult": rec.get("evaluationResult"),
                        "dataOrigin": rec.get("dataOrigin"),
                        "authorityStatus": rec.get("authorityStatus"),
                        "occurredAt": rec.get("occurredAt"),
                        "receivedAt": rec.get("receivedAt"),
                        "recordedAt": rec.get("recordedAt"),
                        "workOrderId": rec.get("workOrderId"),
                    }
                    break

        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        attached_conditions = [
            c["conditionId"] for c in self.condition_engine.list_conditions() if c["pointId"] == point_id
        ]
        return {
            "pointId": point_id,
            "pointName": point.get("pointName"),
            "dataType": point.get("dataType"),
            "engineeringUnit": point.get("engineeringUnit"),
            "dataClass": point.get("dataClass"),
            "status": "SUCCESS" if latest is not None else "EMPTY",
            "hasValue": latest is not None,
            "executionTimeMs": elapsed_ms,
            "value": latest["value"] if latest else None,
            "evaluationResult": latest.get("evaluationResult") if latest else None,
            "binding": binding,
            "attachedConditions": attached_conditions,
            "message": (
                f"读取到最新入账/内存样本 {latest['value']} {point.get('engineeringUnit', '')}"
                if latest
                else "点位与协议绑定有效，当前尚未采集到运行样本（可在工作台触发采样后再读取）。"
            ),
            "metadata": {
                "pointId": point_id,
                "roleId": binding.get("roleId") if binding else (point.get("allowedRoles") or [None])[0],
                "assetId": binding.get("assetId") if binding else None,
                "protocolAddress": binding.get("protocolAddress") if binding else None,
                "dataOrigin": (latest or {}).get("dataOrigin") or self.site_config.get("defaultDataOrigin"),
                "authorityStatus": (latest or {}).get("authorityStatus") or self.site_config.get("defaultAuthorityStatus"),
                "occurredAt": (latest or {}).get("occurredAt"),
                "receivedAt": (latest or {}).get("receivedAt"),
                "recordedAt": (latest or {}).get("recordedAt"),
            },
        }

    def list_conditions(self) -> list[dict[str, Any]]:
        return self.condition_engine.list_conditions()

    def test_read_condition(
        self,
        condition_id: str,
        *,
        metric: str = "RAW",
        now_iso: str | None = None,
        synthetic_input: Any = None,
    ) -> dict[str, Any]:
        return self.condition_engine.test_read(
            condition_id,
            metric=metric,
            now_iso=now_iso,
            synthetic_input=synthetic_input,
        )

    def get_condition_index(self, condition_id: str) -> dict[str, Any]:
        return self.condition_engine.get_index_cache(condition_id)

    def reset_condition_index(self, condition_id: str) -> dict[str, Any]:
        return self.condition_engine.reset_index_cache(condition_id)

    def add_point_binding(self, payload: dict[str, Any], *, actor: str = "config-admin") -> ValidationReport:
        """受控新增或更新点位协议绑定（强校验后保存并刷新 DAG）。"""
        candidate = json.loads(json.dumps(self.site_config))
        bindings = [b for b in candidate.get("pointBindings", []) if b["id"] != payload["id"]]
        new_pb: dict[str, Any] = {
            "kind": "PointBinding",
            "id": payload["id"],
            "revision": payload.get("revision", "rev-001"),
            "pointId": payload["pointId"],
            "assetId": payload["assetId"],
            "roleId": payload["roleId"],
            "protocol": payload["protocol"],
            "protocolAddress": payload["protocolAddress"],
        }
        if payload.get("portId"):
            new_pb["portId"] = payload["portId"]
        bindings.append(new_pb)
        candidate["pointBindings"] = bindings
        return self._save_and_reload_config(candidate, action="UPSERT_POINT_BINDING", actor=actor)

    def import_bindings_csv(self, raw_text: str, *, actor: str = "csv-config-importer") -> tuple[int, ValidationReport]:
        """从受控 CSV 批量导表并校验写入点位绑定。"""
        report = ValidationReport()
        reader = csv.DictReader(io.StringIO(raw_text.lstrip("\ufeff")))
        candidate = json.loads(json.dumps(self.site_config))
        by_id = {b["id"]: b for b in candidate.get("pointBindings", [])}
        count = 0
        for idx, row in enumerate(reader, start=2):
            origin = row.get("data_origin", "").strip()
            auth = row.get("authority_status", "").strip()
            gov_rep = validate_governance(origin, auth, environment=self.current_env, path=f"$.csv.row[{idx}]")
            report.merge(gov_rep)
            bid = row["binding_id"].strip()
            by_id[bid] = {
                "kind": "PointBinding",
                "id": bid,
                "revision": row["binding_revision"].strip(),
                "pointId": row["point_id"].strip(),
                "assetId": row["asset_id"].strip(),
                "roleId": row["role_id"].strip(),
                "protocol": row["protocol"].strip(),
                "protocolAddress": row["protocol_address"].strip(),
            }
            count += 1
        if not report.passed:
            return 0, report
        candidate["pointBindings"] = list(by_id.values())
        save_rep = self._save_and_reload_config(candidate, action="IMPORT_POINT_BINDINGS_CSV", actor=actor)
        report.merge(save_rep)
        return count, report

    def delete_config_node(self, node_id: str, *, actor: str = "config-admin") -> ValidationReport:
        """先查内存 DAG 影响面：凡被下游引用一律阻断删除（409）。"""
        dag_rep = self.dag.check_delete_allowed(node_id)
        if not dag_rep.passed:
            return dag_rep

        if ":" not in node_id:
            rep = ValidationReport()
            rep.add_error(E_NOT_FOUND, f"非法节点标识 {node_id!r}，格式应为 type:id")
            return rep

        node_type, raw_id = node_id.split(":", 1)
        candidate = json.loads(json.dumps(self.site_config))
        removed = False
        if node_type == "binding":
            before_n = len(candidate.get("pointBindings", []))
            candidate["pointBindings"] = [b for b in candidate.get("pointBindings", []) if b["id"] != raw_id]
            removed = len(candidate["pointBindings"]) < before_n
        elif node_type == "asset":
            before_n = len(candidate.get("physicalAssets", []))
            candidate["physicalAssets"] = [a for a in candidate.get("physicalAssets", []) if a["id"] != raw_id]
            removed = len(candidate["physicalAssets"]) < before_n
        elif node_type == "point":
            before_n = len(candidate.get("dataPoints", []))
            candidate["dataPoints"] = [p for p in candidate.get("dataPoints", []) if p["id"] != raw_id]
            removed = len(candidate["dataPoints"]) < before_n

        if not removed:
            rep = ValidationReport()
            rep.add_error(E_NOT_FOUND, f"未在当前配置中找到无引用节点 {node_id!r}")
            return rep
        return self._save_and_reload_config(candidate, action="DELETE_UNREFERENCED_NODE", actor=actor)

    # --- 4. 试点防错与质量包工作台 ---

    def import_sample_work_order_excel(self, xlsx_path: Path | None = None, *, actor: str = "workbench-operator") -> tuple[list[dict[str, Any]], ValidationReport]:
        """导入受控 Excel 工单并写入统一账本。"""
        target = xlsx_path or (self.root_dir / "data" / "golden" / "excel" / "work_order_import.xlsx")
        return import_work_orders_from_excel(
            target,
            site_config=self.site_config,
            ledger=self.ledger,
            schema_validator=self.schema_validator,
            relation_registry=self.relation_registry,
            actor=actor,
        )

    def get_station_workbench(self, role_id: str = "role-tightening-03") -> dict[str, Any]:
        """聚合返回试点工位当站防错视图所需的工单上下文、参数、NCR 与质量门状态。"""
        wo_ctx = self.ledger.query_active_work_order_context(role_id)
        sn_id = wo_ctx["productSnId"] if wo_ctx else None
        params = self.ledger.list_parameter_records(role_id=role_id, limit=50)
        ncrs = self.ledger.list_nonconformances(product_sn_id=sn_id) if sn_id else self.ledger.list_nonconformances()
        gates = self.ledger.list_quality_gate_releases(product_sn_id=sn_id) if sn_id else self.ledger.list_quality_gate_releases()
        active_mappings = [
            m for m in self.site_config.get("assetRoleMappings", []) if m.get("roleId") == role_id
        ]
        return {
            "environment": self.current_env,
            "roleId": role_id,
            "activeWorkOrder": wo_ctx,
            "assetMappings": active_mappings,
            "parameterRecords": params,
            "nonconformances": ncrs,
            "qualityGateReleases": gates,
            "lookupMaps": self.lookup_maps.list_tables(),
        }

    def simulate_station_action(
        self,
        *,
        mode: str,
        custom_value: float | None = None,
        actor: str = "workbench-simulator",
    ) -> dict[str, Any]:
        """在工作台模拟工位报数、超差拦截、T09/T10 异常注入或 DEC-04 设备换机。"""
        if mode == "swap_asset":
            candidate = json.loads(json.dumps(self.site_config))
            mappings = candidate.get("assetRoleMappings", [])
            nutrunner_ids = [
                a["id"] for a in candidate.get("physicalAssets", []) if a.get("assetClass") == "ElectricNutrunner"
            ]
            current_active = next(
                (m["assetId"] for m in mappings if m.get("active") is True and m["assetId"] in nutrunner_ids),
                nutrunner_ids[0] if nutrunner_ids else "asset-nutrunner-07",
            )
            next_asset = next((aid for aid in nutrunner_ids if aid != current_active), current_active)
            for m in mappings:
                if m["assetId"] in nutrunner_ids:
                    m["active"] = m["assetId"] == next_asset
            # 同时把拧紧点位绑定同步切到新资产，确保通过 config_loader 引用检查
            for pb in candidate.get("pointBindings", []):
                if pb.get("pointId") in ("pt-torque-nm", "pt-angle-deg", "pt-station-state"):
                    pb["assetId"] = next_asset
            save_rep = self._save_and_reload_config(candidate, action="SWAP_PHYSICAL_ASSET", actor=actor)
            meta_frame = build_asset_swap_metadata_frame(new_asset_id=next_asset)
            self.ledger.record_pipeline_activity(
                tx_id=f"tx-{uuid.uuid4().hex[:10]}",
                pipeline_id=candidate["pipelines"][0]["id"],
                stage="DEC04_AssetSwap",
                status="METADATA_REFRESHED",
                stop_info=f"{current_active} -> {next_asset}",
            )
            return {
                "accepted": save_rep.passed,
                "mode": mode,
                "previousAssetId": current_active,
                "activeAssetId": next_asset,
                "metadataFrame": meta_frame,
                "report": save_rep.to_dict(),
            }

        seq = len(self.ledger.list_parameter_records(limit=500)) + 1
        if mode == "normal_pass":
            val = float(custom_value) if custom_value is not None else 32.15
            sample = build_tightening_sample(point_id="pt-torque-nm", value=val, unit="N·m", sequence_number=seq)
            sample["rawControllerCode"] = "OK"
        elif mode == "leak_fail":
            val = float(custom_value) if custom_value is not None else 8.8e-9
            sample = build_tightening_sample(
                point_id="pt-helium-leak-rate", value=val, unit="Pa·m3/s", sequence_number=seq
            )
            sample["rawAlarmCode"] = "LEAK_EXCEED"
        elif mode == "t09_unknown_point":
            sample = build_tightening_sample(point_id="pt-unregistered-99", value=10.0, unit="N·m", sequence_number=seq)
        elif mode == "t10_clock_skew":
            sample = build_tightening_sample(
                point_id="pt-torque-nm", value=32.22, unit="N·m", sequence_number=seq, clock_skew_ms=15000
            )
        else:
            raise ValueError(f"不支持的模拟模式：{mode!r}")

        res = self.runner.process_telemetry_sample(sample, actor=actor, force_emit=True)
        lookup_info = None
        if "rawControllerCode" in sample:
            lookup_info = self.lookup_maps.resolve("nutrunner_cycle_code", sample["rawControllerCode"])
        elif "rawAlarmCode" in sample:
            lookup_info = self.lookup_maps.resolve("helium_leak_alarm_code", sample["rawAlarmCode"])

        condition_updates: dict[str, Any] | None = None
        if res.accepted and res.parameter_record:
            rec = res.parameter_record
            self._latest_point_values[self.current_env][sample["pointId"]] = {
                "value": rec.get("measuredValue"),
                "unit": rec.get("engineeringUnit"),
                "evaluationResult": rec.get("evaluationResult"),
                "dataOrigin": rec.get("dataOrigin"),
                "authorityStatus": rec.get("authorityStatus"),
                "occurredAt": rec.get("occurredAt"),
                "receivedAt": rec.get("receivedAt"),
                "recordedAt": rec.get("recordedAt"),
            }
            condition_updates = self.condition_engine.ingest_point_value(
                sample["pointId"],
                rec.get("measuredValue"),
                occurred_at=rec.get("occurredAt"),
                received_at=rec.get("receivedAt"),
                source_meta={
                    "dataOrigin": rec.get("dataOrigin"),
                    "authorityStatus": rec.get("authorityStatus"),
                },
            )
            if res.metric_topic and res.metric_frame:
                self.record_live_uns_message(
                    topic=res.metric_topic,
                    namespace="telemetry",
                    data_class="metric",
                    publisher_id=sample.get("publisherId", "simulator_edge"),
                    data_origin=str(rec.get("dataOrigin")),
                    authority_status=str(rec.get("authorityStatus")),
                    payload=res.metric_frame,
                )
            biz_topic = next(
                (t for t in self.site_config.get("topicContracts", {}) if "/business/" in t),
                f"{self.current_env}/uns/{self.site_config['enterprise']}/{self.site_config['site']}/business/execution/v1",
            )
            self.record_live_uns_message(
                topic=biz_topic,
                namespace="business",
                data_class="ProcessParameterRecorded",
                publisher_id="deterministic_pipeline",
                data_origin=str(rec.get("dataOrigin")),
                authority_status=str(rec.get("authorityStatus")),
                payload=rec,
            )
            if res.ncr_record:
                self.record_live_uns_message(
                    topic=biz_topic,
                    namespace="business",
                    data_class="NonconformanceCreated",
                    publisher_id="deterministic_pipeline",
                    data_origin=str(res.ncr_record.get("dataOrigin")),
                    authority_status=str(res.ncr_record.get("authorityStatus")),
                    payload=res.ncr_record,
                )

        return {
            "accepted": res.accepted,
            "mode": mode,
            "txId": res.tx_id,
            "parameterRecord": res.parameter_record,
            "ncrRecord": res.ncr_record,
            "lookupResolution": lookup_info,
            "conditionUpdates": condition_updates,
            "report": res.report.to_dict(),
        }

    def replay_vc_bundle(
        self,
        bundle: dict[str, Any],
        *,
        publish_to_emqx: bool = False,
        actor: str = "vc-replay-adapter",
    ) -> dict[str, Any]:
        """在 vc/sim 隔离环境下回放虚拟调试导出包（严禁跨环境污染 test/demo/prod）。"""
        res = replay_vc_export_bundle(
            bundle,
            site_config=self.site_config,
            runner=self.runner,
            schema_validator=self.schema_validator,
            condition_engine=self.condition_engine,
            on_live_message=self.record_live_uns_message,
            publish_to_emqx=publish_to_emqx,
            actor=actor,
        )
        for pid, val in (res.get("latestPointUpdates") or {}).items():
            self._latest_point_values.setdefault(self.current_env, {})[pid] = val
        return res

    def run_saf_resilience_cycle(self) -> dict[str, Any]:
        """演示连接级 Store-and-Forward 断网入队与恢复按序冲洗到 4 段固定管道。"""
        base_seq = len(self.ledger.list_parameter_records(limit=500)) + 100
        samples = [
            build_tightening_sample(point_id="pt-torque-nm", value=32.05, unit="N·m", sequence_number=base_seq),
            build_tightening_sample(point_id="pt-torque-nm", value=32.28, unit="N·m", sequence_number=base_seq + 1),
        ]
        metric_topic = next(
            t for t in self.site_config["topicContracts"] if t.endswith("/role-tightening-03/metric/v1")
        )
        enqueued = 0
        for sp in samples:
            if self.saf.enqueue(message_key=f"saf:{sp['recordId']}", topic=metric_topic, payload=sp):
                enqueued += 1
        stats_during_outage = self.saf.stats()

        drain_res = self.saf.drain_to(
            lambda _topic, payload: self.runner.process_telemetry_sample(
                payload, actor="saf-recovery", force_emit=True
            ).accepted
        )
        for sp in samples:
            self.condition_engine.ingest_point_value(
                sp["pointId"],
                sp["value"],
                occurred_at=sp.get("occurredAt"),
                received_at=sp.get("receivedAt"),
                source_meta={
                    "dataOrigin": sp.get("dataOrigin"),
                    "authorityStatus": sp.get("authorityStatus"),
                },
            )
            self.record_live_uns_message(
                topic=metric_topic,
                namespace="telemetry",
                data_class="metric",
                publisher_id="saf-recovery",
                data_origin=str(sp.get("dataOrigin")),
                authority_status=str(sp.get("authorityStatus")),
                payload=sp,
            )
        return {
            "enqueuedDuringOutage": enqueued,
            "statsDuringOutage": stats_during_outage,
            "drainResult": drain_res,
            "statsAfterRecovery": self.saf.stats(),
        }

    # --- 5. 外部依赖健康探测、Outbox Relay 与实时 UNS 消息环形观测 ---

    def record_live_uns_message(
        self,
        *,
        topic: str,
        namespace: str,
        data_class: str,
        publisher_id: str,
        data_origin: str,
        authority_status: str,
        payload: dict[str, Any],
    ) -> None:
        buf = self._live_uns_messages.setdefault(self.current_env, deque(maxlen=50))
        buf.appendleft(
            {
                "msgId": f"msg-{uuid.uuid4().hex[:10]}",
                "observedAt": utc_now_rfc3339(),
                "environment": self.current_env,
                "topic": topic,
                "namespace": namespace,
                "dataClass": data_class,
                "publisherId": publisher_id,
                "dataOrigin": data_origin,
                "authorityStatus": authority_status,
                "payloadSummary": {
                    k: payload.get(k)
                    for k in ("id", "recordId", "pointId", "parameterCode", "measuredValue", "value", "evaluationResult", "status", "occurredAt")
                    if k in payload
                },
                "payload": payload,
            }
        )

    def list_live_uns_messages(self, *, limit: int = 50, namespace: str | None = None) -> list[dict[str, Any]]:
        buf = list(self._live_uns_messages.get(self.current_env, ()))
        if namespace:
            buf = [m for m in buf if m.get("namespace") == namespace]
        return buf[: max(1, min(limit, 50))]

    def probe_connections(self) -> dict[str, Any]:
        """非阻塞短超时探测 EMQX / IoTDB / SQLite 统一账本连接状态（离线不抛异常）。"""
        # 1. EMQX TCP 1883
        emqx_t0 = time.perf_counter()
        emqx_ok = False
        emqx_detail = "TCP 127.0.0.1:1883 连接就绪"
        try:
            with socket.create_connection(("127.0.0.1", 1883), timeout=0.8):
                emqx_ok = True
        except OSError as exc:
            emqx_detail = f"离线（{type(exc).__name__}）"
        emqx_ms = round((time.perf_counter() - emqx_t0) * 1000.0, 2)

        # 2. Apache IoTDB HTTP /ping (禁用系统代理，避免 Windows 本地环回被代理劫持)
        iotdb_t0 = time.perf_counter()
        iotdb_ok = False
        iotdb_detail = "HTTP 127.0.0.1:18080/ping 就绪"
        try:
            with httpx.Client(trust_env=False, timeout=1.0) as client:
                resp = client.get("http://127.0.0.1:18080/ping")
            if resp.status_code == 200:
                iotdb_ok = True
            else:
                iotdb_detail = f"HTTP {resp.status_code}"
        except Exception as exc:
            iotdb_detail = f"离线（{type(exc).__name__}）"
        iotdb_ms = round((time.perf_counter() - iotdb_t0) * 1000.0, 2)

        # 3. SQLite 统一账本与 Outbox 状态
        ledger_t0 = time.perf_counter()
        pending_outbox = len(self.ledger.fetch_pending_outbox(limit=500))
        audit_ok, audit_errs = verify_audit_chain(self.ledger.conn)
        audit_count_row = self.ledger.conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()
        audit_count = int(audit_count_row[0]) if audit_count_row else 0
        ledger_ms = round((time.perf_counter() - ledger_t0) * 1000.0, 2)

        return {
            "checkedAt": utc_now_rfc3339(),
            "environment": self.current_env,
            "connections": [
                {
                    "id": "emqx",
                    "name": "EMQX 5.8 MQTT Broker",
                    "endpoint": "mqtt://127.0.0.1:1883",
                    "status": "online" if emqx_ok else "offline",
                    "latencyMs": emqx_ms,
                    "detail": emqx_detail,
                },
                {
                    "id": "iotdb",
                    "name": "Apache IoTDB 1.3.3",
                    "endpoint": "http://127.0.0.1:18080/ping",
                    "status": "online" if iotdb_ok else "offline",
                    "latencyMs": iotdb_ms,
                    "detail": iotdb_detail,
                },
                {
                    "id": "sqlite_ledger",
                    "name": "SQLite 统一账本 & Outbox",
                    "endpoint": str(self.runtime_dir / f"{self.current_env}_ledger.db"),
                    "status": "online",
                    "latencyMs": ledger_ms,
                    "detail": f"待投递 Outbox {pending_outbox} 条 · 审计链 {'完整' if audit_ok else '异常'}（{audit_count} 条）",
                    "pendingOutbox": pending_outbox,
                },
            ],
        }

    def relay_outbox_to_emqx(self, *, limit: int = 100) -> dict[str, Any]:
        """受控触发 Outbox 到 EMQX 投递，Broker 离线时保留 PENDING 不报错崩溃。"""
        pending = self.ledger.fetch_pending_outbox(limit=limit)
        if not pending:
            return {
                "attempted": 0,
                "published": 0,
                "rejected": 0,
                "failed": 0,
                "brokerReachable": None,
                "pendingRemaining": 0,
                "results": [],
                "message": "当前无 PENDING 状态 Outbox 消息需要投递。",
            }

        try:
            with socket.create_connection(("127.0.0.1", 1883), timeout=0.8):
                broker_ok = True
        except OSError:
            broker_ok = False

        if not broker_ok:
            return {
                "attempted": 0,
                "published": 0,
                "rejected": 0,
                "failed": 0,
                "brokerReachable": False,
                "pendingRemaining": len(pending),
                "results": [],
                "message": f"EMQX (127.0.0.1:1883) 当前不可达，已安全保留 {len(pending)} 条 PENDING Outbox 记录。",
            }

        relay = OutboxRelay(
            ledger=self.ledger,
            site_config=self.site_config,
            broker_host="127.0.0.1",
            broker_port=1883,
        )
        results = relay.relay_pending(limit=limit)
        remaining = len(self.ledger.fetch_pending_outbox(limit=500))
        return {
            "attempted": len(results),
            "published": sum(1 for r in results if r.get("status") == "PUBLISHED"),
            "rejected": sum(1 for r in results if r.get("status") == "REJECTED"),
            "failed": sum(1 for r in results if r.get("status") == "FAILED"),
            "brokerReachable": True,
            "pendingRemaining": remaining,
            "results": results,
            "message": f"已向 EMQX 投递 {len(results)} 条 Outbox 消息，当前剩余 PENDING {remaining} 条。",
        }

    def get_phase0_review_summary(self) -> dict[str, Any]:
        """返回 DEC-01 至 DEC-04 业务确权状态（严格标记未正式签署项为 candidate_not_approved）。"""
        return {
            "overallAuthorityStatus": "candidate_not_approved",
            "reviewSheetPath": "docs/reviews/pilot_business_review_sheet.md",
            "excelTemplatePath": "data/templates/pilot_owner_review_template.xlsx",
            "decisions": [
                {
                    "id": "DEC-01",
                    "topic": "工单版本冻结方式",
                    "baseline": "方案 C（引用受控 kind+id+revision + 关键公差上下限快照写入工单上下文）",
                    "owner": "工艺 / 生产计划 Owner",
                    "authorityStatus": "candidate_not_approved",
                },
                {
                    "id": "DEC-02",
                    "topic": "核心主数据权威源与发布白名单",
                    "baseline": "PLM 管工艺与工程基线；MES/受控Excel 释单；Edge/MES 报执行；QMS 独占质量门放行；时序库禁发",
                    "owner": "PLM / ERP / MES / QMS 管护人",
                    "authorityStatus": "candidate_not_approved",
                },
                {
                    "id": "DEC-03",
                    "topic": "首期单件追溯最小颗粒度",
                    "baseline": "WorkOrder + ProductSN + Operation + workPointCode + 关键 materialLotRef",
                    "owner": "质量 / 总装制造 Owner",
                    "authorityStatus": "candidate_not_approved",
                },
                {
                    "id": "DEC-04",
                    "topic": "试点工位与换机映射口径",
                    "baseline": "UNS 路径永久绑 ManufacturingRole（role-tightening-03），PhysicalAsset 换机改有效期映射",
                    "owner": "设备 / 车间工艺 Owner",
                    "authorityStatus": "candidate_not_approved",
                },
            ],
        }

    # --- Phase 3 Wave 3A：设备型号模板 / 本体投影 / FDL ---

    def list_device_profiles(self) -> dict[str, Any]:
        cfg = self._effective_cfg()
        draft = self._drafts.get(self.current_env)
        tables = self.lookup_maps.list_tables()
        return {
            "environment": self.current_env,
            "hasDraft": draft is not None,
            "isReadOnly": self.site_config.get("environment") == "prod",
            "items": dp_lib.list_device_profiles_view(cfg, tables),
            "lookupMapKeys": sorted(tables.keys()),
            "dataPoints": [{"id": p["id"], "pointName": p.get("pointName")} for p in cfg.get("dataPoints", [])],
            "roles": [{"id": r["id"], "displayName": r.get("displayName", r["id"])} for r in cfg.get("manufacturingRoles", [])],
        }

    def stage_draft_device_profile(self, payload: dict[str, Any]) -> dict[str, Any]:
        cand, rep = dp_lib.apply_device_profile_upsert(self._ensure_draft(), payload, self.lookup_maps.list_tables())
        return self._stage_candidate(cand, rep)

    def stage_delete_device_profile(self, profile_id: str) -> dict[str, Any]:
        cand, rep = dp_lib.apply_device_profile_delete(self._ensure_draft(), profile_id)
        return self._stage_candidate(cand, rep)

    def stage_instantiate_from_profile(self, payload: dict[str, Any]) -> dict[str, Any]:
        cand, rep, summary = dp_lib.apply_instantiate_from_profile(self._ensure_draft(), payload)
        out = self._stage_candidate(cand, rep)
        out["instantiated"] = summary if out.get("staged") else None
        return out

    def get_ontology_projection(self, *, fmt: str = "graph_json") -> dict[str, Any]:
        mv = self.get_readonly_models_view() if fmt == "openmetadata" else None
        return project_ontology(
            ledger=self.ledger,
            site_config=self.site_config,
            relation_registry=self.relation_registry,
            models_view=mv,
            fmt=fmt,
        )

    def list_fdl_records(self, *, limit: int = 100, record_type: str | None = None) -> dict[str, Any]:
        items = self.ledger.list_fdl_records(limit=limit, record_type=record_type)
        return {
            "appendOnlyEnforced": True,
            "environment": self.current_env,
            "count": len(items),
            "items": items,
        }

    def append_fdl_proposal(self, payload: dict[str, Any]) -> tuple[dict[str, Any] | None, ValidationReport]:
        return self.ledger.append_fdl_record(
            record_type="PROPOSAL",
            source_actor_type=str(payload.get("sourceActorType") or "AI_AGENT"),
            actor_id=str(payload.get("actorId") or "cdm-ai-advisor"),
            target_kind=str(payload.get("targetKind") or "WorkOrder"),
            target_id=str(payload.get("targetId") or ""),
            summary=str(payload.get("summary") or ""),
            context=payload.get("context") if isinstance(payload.get("context"), dict) else {},
        )

    def append_fdl_decision(self, payload: dict[str, Any]) -> tuple[dict[str, Any] | None, ValidationReport]:
        rec_type = str(payload.get("recordType") or "DECISION")
        if rec_type not in ("DECISION", "OUTCOME"):
            rec_type = "DECISION"
        return self.ledger.append_fdl_record(
            record_type=rec_type,
            source_actor_type=str(payload.get("sourceActorType") or "HUMAN"),
            actor_id=str(payload.get("actorId") or "qa-lead-wang"),
            target_kind=str(payload.get("targetKind") or "WorkOrder"),
            target_id=str(payload.get("targetId") or ""),
            summary=str(payload.get("summary") or ""),
            context=payload.get("context") if isinstance(payload.get("context"), dict) else {},
            parent_feedback_id=payload.get("parentFeedbackId"),
            decision_code=payload.get("decisionCode") or ("RECORDED" if rec_type == "OUTCOME" else None),
        )

    # --- Wave 3：UDL / FDL 与外部编号映射只读服务 ---

    def get_anchor_bundle(
        self,
        *,
        site_id: str | None,
        temporal_group: str = "historical_current_state",
        as_of: str | None = None,
        allow_non_production: bool = False,
    ) -> dict[str, Any]:
        """只读导出冻结主档快照包，不写入账本或业务事实。"""
        from control_plane.anchor_bundle import export_anchor_bundle_from_ledger

        return export_anchor_bundle_from_ledger(
            self.ledger,
            site_id="" if site_id is None else site_id,
            temporal_group=temporal_group,
            as_of=as_of,
            allow_non_production=allow_non_production,
        )

    def verify_anchor_bundle(self, bundle: Any) -> ValidationReport:
        """只读复验已导出的 AnchorBundle 与其哈希回执。"""
        from control_plane.anchor_bundle import verify_anchor_bundle

        return verify_anchor_bundle(bundle)

    def list_external_id_maps(
        self,
        *,
        external_system: str | None = None,
        external_id: str | None = None,
        target_kind: str | None = None,
        target_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """只读查询外部编号映射列表。"""
        return self.ledger.list_external_id_maps(
            external_system=external_system,
            external_id=external_id,
            target_kind=target_kind,
            target_id=target_id,
        )

    def validate_external_id_maps(self, records: Any) -> ValidationReport:
        """只读校验外部编号映射批次，不写入映射簿。"""
        from control_plane.anchor_bundle import validate_external_id_map_batch

        return validate_external_id_map_batch(records)

    def get_fdl_calibration(
        self,
        *,
        window_start: str | None,
        window_end: str | None,
        role_id: str | None = None,
        operation_def_id: str | None = None,
        allow_non_production: bool = False,
    ) -> dict[str, Any]:
        """只读聚合现场实绩校准包，不改写任何原始事实记录。"""
        return query_fdl_calibration_from_ledger(
            self.ledger,
            window_start=window_start,
            window_end=window_end,
            role_id=role_id,
            operation_def_id=operation_def_id,
            allow_non_production=allow_non_production,
        )
