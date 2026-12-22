"""声明式设备型号模板（Device Profile）与一键实例化辅助函数（Phase 3 Wave 3A）。

定位：
- 把具体型号物理设备的通信端口清单与专属设备代码对照表（Lookup Maps）收拢为可复用模板；
- 严禁包含任意脚本表达式或修改 16 个核心 CDM 单据结构；
- 所有模板增删与实例化一律写入草稿，经 validate_site_config() 强校验与差异核对后才生效。
"""

from __future__ import annotations

import copy
import re
from typing import Any

from control_plane import connections as conn_lib
from core.config_loader import CONNECTION_PROTOCOLS
from core.errors import E_CONFIG_DELETE_BLOCKED, E_CONFIG_INVALID, E_NOT_FOUND
from core.report import ValidationReport

FORBIDDEN_PROFILE_KEYS = frozenset({"script", "expression", "code", "js", "customScript", "transformJs"})

DEFAULT_DEVICE_PROFILES: list[dict[str, Any]] = [
    {
        "kind": "DeviceProfile",
        "id": "dp-nutrunner-std",
        "revision": "rev-001",
        "name": "电动拧紧枪标准模板",
        "assetClass": "ElectricNutrunner",
        "protocol": "opc.tcp",
        "defaultPort": 4840,
        "lookupMapKey": "nutrunner_cycle_code",
        "scaleFactor": 1.0,
        "offset": 0.0,
        "description": "面向航空航天/精密总装电动拧紧枪，自动生成峰值扭矩、终转角与 PackML 状态三端口并关联拧紧控制器代码表。",
        "portTemplates": [
            {
                "portId": "port-torque",
                "portName": "峰值扭矩输出通道",
                "pointId": "pt-torque-nm",
                "addressTemplate": "ns=2;s=Station3.{device}.TorquePeak",
            },
            {
                "portId": "port-angle",
                "portName": "终转角输出通道",
                "pointId": "pt-angle-deg",
                "addressTemplate": "ns=2;s=Station3.{device}.FinalAngle",
            },
            {
                "portId": "port-packml",
                "portName": "PackML 工位状态通道",
                "pointId": "pt-station-state",
                "addressTemplate": "ns=2;s=Station3.{device}.PackMLState",
            },
        ],
    },
    {
        "kind": "DeviceProfile",
        "id": "dp-helium-std",
        "revision": "rev-001",
        "name": "氦质谱检漏仪标准模板",
        "assetClass": "HeliumLeakDetector",
        "protocol": "opc.tcp",
        "defaultPort": 4840,
        "lookupMapKey": "helium_leak_alarm_code",
        "scaleFactor": 1.0,
        "offset": 0.0,
        "description": "面向密封端口氦质谱检漏仪，自动生成漏率测点端口并关联检漏仪告警代码表。",
        "portTemplates": [
            {
                "portId": "port-leak",
                "portName": "氦质谱检漏率通道",
                "pointId": "pt-helium-leak-rate",
                "addressTemplate": "ns=2;s=Station3.{device}.LeakRate",
            }
        ],
    },
]


def _slug(text: str, fallback: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-")
    return s[:40] or fallback


def enrich_device_profiles(cfg: dict[str, Any]) -> bool:
    """运行态自动补全默认设备型号模板，并在缺失时为演示资产挂接对应模板 ID（不动 data/ 基线）。"""
    changed = False
    if "deviceProfiles" not in cfg:
        cfg["deviceProfiles"] = copy.deepcopy(DEFAULT_DEVICE_PROFILES)
        changed = True
    profile_by_class = {
        str(p.get("assetClass")): str(p.get("id"))
        for p in cfg.get("deviceProfiles", [])
        if p.get("assetClass") and p.get("id")
    }
    for asset in cfg.get("physicalAssets", []):
        if not asset.get("deviceProfileId") and asset.get("assetClass") in profile_by_class:
            asset["deviceProfileId"] = profile_by_class[asset["assetClass"]]
            changed = True
    return changed


def list_device_profiles_view(cfg: dict[str, Any], lookup_tables: dict[str, Any]) -> list[dict[str, Any]]:
    """返回设备型号模板列表，附带已实例化物理资产数量与专属代码表条目数。"""
    assets = cfg.get("physicalAssets", [])
    rows: list[dict[str, Any]] = []
    for p in cfg.get("deviceProfiles", []):
        pid = p.get("id")
        instances = [a["id"] for a in assets if a.get("deviceProfileId") == pid]
        lkey = p.get("lookupMapKey") or ""
        lentries = lookup_tables.get(lkey, {}) if lkey else {}
        rows.append(
            {
                **p,
                "instanceCount": len(instances),
                "instanceAssetIds": instances,
                "lookupCodeCount": len(lentries),
            }
        )
    return rows


def apply_device_profile_upsert(
    cfg: dict[str, Any], payload: dict[str, Any], lookup_tables: dict[str, Any]
) -> tuple[dict[str, Any], ValidationReport]:
    """新建或更新声明式设备型号模板（严禁脚本字段，严格校验兼容测点与协议）。"""
    report = ValidationReport()
    cand = copy.deepcopy(cfg)
    enrich_device_profiles(cand)

    if any(k in payload for k in FORBIDDEN_PROFILE_KEYS):
        report.add_error(
            E_CONFIG_INVALID,
            "设备型号模板严禁包含任意脚本/表达式字段，仅支持声明式端口与静态代码对照表。",
            path="$.deviceProfiles",
        )
        return cand, report

    pid = str(payload.get("id") or "").strip() or f"dp-{_slug(payload.get('name', ''), 'custom')}"
    name = str(payload.get("name") or "").strip()
    asset_class = str(payload.get("assetClass") or "").strip()
    protocol = str(payload.get("protocol") or "").strip()
    if not name:
        report.add_error(E_CONFIG_INVALID, "设备型号模板名称不能为空", path="$.name")
    if not asset_class:
        report.add_error(E_CONFIG_INVALID, "设备类别不能为空", path="$.assetClass")
    if protocol not in CONNECTION_PROTOCOLS:
        report.add_error(
            E_CONFIG_INVALID,
            f"连接协议必须属于 {sorted(CONNECTION_PROTOCOLS)}",
            path="$.protocol",
        )

    default_port = payload.get("defaultPort", 4840)
    if isinstance(default_port, bool) or not isinstance(default_port, int) or not (1 <= default_port <= 65535):
        report.add_error(E_CONFIG_INVALID, "默认通信端口必须为 1–65535 的整数", path="$.defaultPort")

    lkey = str(payload.get("lookupMapKey") or "").strip()
    if lkey and lkey not in lookup_tables:
        report.add_error(E_CONFIG_INVALID, f"未找到设备代码对照表 {lkey!r}", path="$.lookupMapKey")

    point_ids = {p.get("id") for p in cand.get("dataPoints", [])}
    raw_ports = payload.get("portTemplates") or []
    if not isinstance(raw_ports, list) or len(raw_ports) == 0:
        report.add_error(E_CONFIG_INVALID, "设备型号模板至少需要 1 个端口定义", path="$.portTemplates")
    clean_ports: list[dict[str, Any]] = []
    seen_pids: set[str] = set()
    for idx, pt in enumerate(raw_ports if isinstance(raw_ports, list) else []):
        p_id = str(pt.get("portId") or "").strip()
        p_name = str(pt.get("portName") or p_id).strip()
        std_pt = str(pt.get("pointId") or "").strip()
        addr_tpl = str(pt.get("addressTemplate") or "").strip()
        if not p_id or not addr_tpl or not std_pt:
            report.add_error(E_CONFIG_INVALID, f"端口模板[{idx}] 缺少 portId / pointId / addressTemplate", path="$.portTemplates")
            continue
        if p_id in seen_pids:
            report.add_error(E_CONFIG_INVALID, f"端口模板重复 portId={p_id!r}", path="$.portTemplates")
        seen_pids.add(p_id)
        if std_pt not in point_ids:
            report.add_error(E_CONFIG_INVALID, f"端口模板引用了未登记标准测点 {std_pt!r}", path="$.portTemplates")
        clean_ports.append(
            {
                "portId": p_id,
                "portName": p_name,
                "pointId": std_pt,
                "addressTemplate": addr_tpl,
            }
        )

    if not report.passed:
        return cand, report

    entry = {
        "kind": "DeviceProfile",
        "id": pid,
        "revision": str(payload.get("revision") or "rev-001"),
        "name": name,
        "assetClass": asset_class,
        "protocol": protocol,
        "defaultPort": default_port,
        "lookupMapKey": lkey,
        "scaleFactor": float(payload.get("scaleFactor", 1.0)),
        "offset": float(payload.get("offset", 0.0)),
        "description": str(payload.get("description") or "").strip(),
        "portTemplates": clean_ports,
    }
    profiles = cand.setdefault("deviceProfiles", [])
    for i, cur in enumerate(profiles):
        if cur.get("id") == pid:
            profiles[i] = entry
            break
    else:
        profiles.append(entry)
    return cand, report


def apply_device_profile_delete(cfg: dict[str, Any], profile_id: str) -> tuple[dict[str, Any], ValidationReport]:
    """删除设备型号模板；若仍被物理资产实例引用则返回 E_CONFIG_DELETE_BLOCKED（409）。"""
    report = ValidationReport()
    cand = copy.deepcopy(cfg)
    enrich_device_profiles(cand)
    target = next((p for p in cand.get("deviceProfiles", []) if p.get("id") == profile_id), None)
    if target is None:
        report.add_error(E_NOT_FOUND, f"未找到设备型号模板 {profile_id!r}", path="$.profileId")
        return cand, report

    dependents = [a["id"] for a in cand.get("physicalAssets", []) if a.get("deviceProfileId") == profile_id]
    if dependents:
        report.add_error(
            E_CONFIG_DELETE_BLOCKED,
            f"设备型号模板 {profile_id!r} 正被 {len(dependents)} 台物理资产引用，禁止删除",
            path="$.deviceProfiles",
            context={"dependents": [f"asset:{aid}" for aid in dependents]},
        )
        return cand, report

    cand["deviceProfiles"] = [p for p in cand.get("deviceProfiles", []) if p.get("id") != profile_id]
    return cand, report


def apply_instantiate_from_profile(cfg: dict[str, Any], payload: dict[str, Any]) -> tuple[dict[str, Any], ValidationReport, dict[str, Any]]:
    """按声明式设备型号模板一键实例化：生成物理资产、物理端口、设备连接与可选工位挂接。"""
    report = ValidationReport()
    cand = copy.deepcopy(cfg)
    enrich_device_profiles(cand)
    conn_lib.enrich_connections(cand)

    profile_id = str(payload.get("profileId") or "").strip()
    profile = next((p for p in cand.get("deviceProfiles", []) if p.get("id") == profile_id), None)
    if profile is None:
        report.add_error(E_NOT_FOUND, f"未找到设备型号模板 {profile_id!r}", path="$.profileId")
        return cand, report, {}

    conn_name = str(payload.get("connectionName") or "").strip()
    asset_sn = str(payload.get("assetSerialNumber") or conn_name).strip()
    device_token = str(payload.get("deviceToken") or conn_name).strip()
    if not conn_name:
        report.add_error(E_CONFIG_INVALID, "连接名称（设备实例名）为必填项", path="$.connectionName")
    if not device_token:
        report.add_error(E_CONFIG_INVALID, "地址占位符标记 deviceToken 不能为空", path="$.deviceToken")

    asset_id = str(payload.get("assetId") or "").strip() or f"asset-{_slug(conn_name, 'dev')}"
    if any(a.get("id") == asset_id for a in cand.get("physicalAssets", [])):
        report.add_error(E_CONFIG_INVALID, f"物理资产 {asset_id!r} 已存在", path="$.assetId")
    if any(c.get("name") == conn_name for c in cand.get("assetConnections", [])):
        report.add_error(E_CONFIG_INVALID, f"连接名称 {conn_name!r} 已存在", path="$.connectionName")

    role_id = str(payload.get("roleId") or "").strip()
    if role_id and not any(r.get("id") == role_id for r in cand.get("manufacturingRoles", [])):
        report.add_error(E_CONFIG_INVALID, f"未知制造角色 {role_id!r}", path="$.roleId")

    protocol = profile["protocol"]
    raw_settings = dict(payload.get("settings") or {})
    if "host" not in raw_settings and payload.get("host"):
        raw_settings["host"] = payload["host"]
    if "port" not in raw_settings and payload.get("port") is not None:
        raw_settings["port"] = payload["port"]
    if "port" not in raw_settings and protocol != "rest.client":
        raw_settings["port"] = profile.get("defaultPort", 4840)

    settings, s_errs = conn_lib.normalize_settings(protocol, raw_settings)
    for err in s_errs:
        report.add_error(E_CONFIG_INVALID, err, path="$.settings")
    if not report.passed:
        return cand, report, {}

    bind_proto = CONNECTION_PROTOCOLS[protocol]
    ports = []
    for pt in profile.get("portTemplates", []):
        addr = str(pt["addressTemplate"]).replace("{device}", device_token)
        ports.append(
            {
                "portId": pt["portId"],
                "portName": pt["portName"],
                "protocol": bind_proto,
                "protocolAddress": addr,
                "direction": "OUT",
                "compatiblePointIds": [pt["pointId"]],
            }
        )

    asset_obj = {
        "kind": "PhysicalAsset",
        "id": asset_id,
        "revision": "rev-001",
        "assetSerialNumber": asset_sn,
        "assetClass": profile["assetClass"],
        "calibrationStatus": str(payload.get("calibrationStatus") or "VALID"),
        "deviceProfileId": profile_id,
        "ports": ports,
    }
    cand.setdefault("physicalAssets", []).append(asset_obj)

    conn_obj = {
        "kind": "AssetConnection",
        "id": f"conn-{_slug(asset_id.replace('asset-', ''), 'dev')}",
        "revision": "rev-001",
        "name": conn_name,
        "description": f"由模板「{profile['name']}」一键实例化",
        "groupAs": str(payload.get("groupAs") or ""),
        "tags": [profile_id],
        "assetId": asset_id,
        "protocol": protocol,
        "settings": settings,
    }
    cand.setdefault("assetConnections", []).append(conn_obj)

    if role_id:
        cand.setdefault("assetRoleMappings", []).append(
            {
                "roleId": role_id,
                "assetId": asset_id,
                "assetRevision": "rev-001",
                "validFrom": "2026-01-01T00:00:00Z",
                "validTo": None,
                "active": False,
            }
        )

    summary = {
        "profileId": profile_id,
        "assetId": asset_id,
        "connectionName": conn_name,
        "portCount": len(ports),
        "roleId": role_id or None,
    }
    return cand, report, summary
