"""现场连接（assetConnections）目录、规范化与草稿变更辅助函数。

一条「连接」对应一个物理资产（PhysicalAsset）：协议端点配置在连接里，设备侧可连的
协议端口（ports）挂在资产上，每个端口再绑定标准测点（PointBinding）。

本模块属控制面层，只处理现场配置层（site config）字典，不触碰 CDM 核心对象定义；
所有函数均对入参做深拷贝，由 ControlPlaneService 统一走 validate_site_config 强校验后再暂存或发布。
"""

from __future__ import annotations

import copy
import csv
from datetime import datetime, timezone
import io
import re
from typing import Any
import uuid

from core.config_loader import CONNECTION_PROTOCOLS, build_config_dag
from core.errors import E_CONFIG_DELETE_BLOCKED, E_CONFIG_INVALID, E_NOT_FOUND
from core.report import ValidationReport

ASSET_CLASS_OPTIONS = [
    {"value": "ElectricNutrunner", "label": "电动拧紧枪"},
    {"value": "HeliumLeakDetector", "label": "氦质谱检漏仪"},
    {"value": "GenericDevice", "label": "通用设备"},
]
CALIBRATION_OPTIONS = ["VALID", "EXPIRED", "PENDING"]

_UNIT_OPTIONS = [
    {"value": "ms", "label": "毫秒"},
    {"value": "s", "label": "秒"},
    {"value": "min", "label": "分钟"},
    {"value": "h", "label": "小时"},
]


def _f(
    key: str,
    label: str,
    ftype: str,
    default: Any,
    group: str,
    *,
    options: list[dict[str, str]] | None = None,
    hint: str | None = None,
) -> dict[str, Any]:
    return {
        "key": key,
        "label": label,
        "type": ftype,
        "default": default,
        "group": group,
        "options": options,
        "hint": hint,
    }


_STORE_FORWARD = _f(
    "storeForward",
    "启用断网缓存转发",
    "switch",
    False,
    "断网缓存转发",
    hint="断网时先落盘排队，恢复后按序补发",
)

CONNECTION_CATALOG: list[dict[str, Any]] = [
    {
        "protocol": "opc.tcp",
        "label": "OPC UA TCP",
        "group": "OPC",
        "fields": [
            _f("host", "主机", "text", "", "连接端点"),
            _f("port", "端口", "number", 4840, "连接端点"),
            _f("path", "路径", "text", "", "连接端点"),
            _f(
                "mode",
                "模式",
                "select",
                "subscribe",
                "订阅",
                options=[{"value": "subscribe", "label": "订阅"}, {"value": "poll", "label": "轮询"}],
            ),
            _f("subscriptionRate", "订阅周期", "number", 1, "订阅"),
            _f("subscriptionRateUnit", "周期单位", "select", "s", "订阅", options=_UNIT_OPTIONS),
            _f(
                "security",
                "安全模式",
                "select",
                "None",
                "OPC UA 设置",
                options=[
                    {"value": "None", "label": "无"},
                    {"value": "Sign", "label": "签名"},
                    {"value": "SignAndEncrypt", "label": "签名并加密"},
                ],
            ),
            _f(
                "authType",
                "认证方式",
                "select",
                "anonymous",
                "OPC UA 设置",
                options=[{"value": "anonymous", "label": "匿名"}, {"value": "userPassword", "label": "用户名密码"}],
            ),
            _f("credentialRef", "凭据引用名", "text", "", "OPC UA 设置", hint="只填引用名，密码与令牌不落盘"),
            _f("connectTimeoutSec", "连接超时（秒）", "number", 5, "OPC UA 设置"),
            _f("requestTimeoutMs", "请求超时（毫秒）", "number", 5000, "OPC UA 设置"),
            _f("maxItemsPerRead", "单次最大读取点数", "number", 512, "OPC UA 设置"),
            _f("sessionName", "会话名称", "text", "", "OPC UA 设置"),
            _f(
                "browseIdentifierMode",
                "浏览标识模式",
                "select",
                "NodeId",
                "OPC UA 设置",
                options=[{"value": "NodeId", "label": "节点标识"}, {"value": "BrowseName", "label": "浏览名称"}],
            ),
            _STORE_FORWARD,
        ],
    },
    {
        "protocol": "mqtt",
        "label": "MQTT",
        "group": "流式传输",
        "fields": [
            _f("host", "主机", "text", "", "连接端点"),
            _f("port", "端口", "number", 1883, "连接端点"),
            _f("clientId", "客户端标识", "text", "", "MQTT 设置"),
            _f("username", "用户名", "text", "", "MQTT 设置"),
            _f("credentialRef", "凭据引用名", "text", "", "MQTT 设置", hint="只填引用名，密码与令牌不落盘"),
            _f("connectTimeoutSec", "连接超时（秒）", "number", 10, "MQTT 设置"),
            _f("keepAliveSec", "心跳间隔（秒）", "number", 60, "MQTT 设置"),
            _f("requestTimeoutMs", "请求超时（毫秒）", "number", 5000, "MQTT 设置"),
            _f("maxInflight", "最大在途消息数", "number", 1000, "MQTT 设置"),
            _f("maxMessagesPerSecond", "每秒最大接收消息数（0 不限）", "number", 0, "MQTT 设置"),
            _f("useSsl", "启用 SSL", "switch", False, "MQTT 设置"),
            _f("inputDiscoveryTopic", "输入发现主题", "text", "", "MQTT 设置"),
            _f("cleanSession", "清除会话", "switch", True, "MQTT 设置"),
            _f("flattenModeledValues", "展平建模值", "switch", False, "MQTT 设置"),
            _STORE_FORWARD,
        ],
    },
    {
        "protocol": "modbus.tcp",
        "label": "Modbus TCP",
        "group": "Modbus",
        "fields": [
            _f("host", "主机", "text", "", "连接端点"),
            _f("port", "端口", "number", 502, "连接端点"),
            _f("unitId", "从站地址", "number", 1, "Modbus 设置"),
            _f("timeoutMs", "超时（毫秒）", "number", 3000, "Modbus 设置"),
            _f("pollIntervalMs", "轮询周期（毫秒）", "number", 1000, "Modbus 设置"),
            _f(
                "byteOrder",
                "字节序",
                "select",
                "bigEndian",
                "Modbus 设置",
                options=[{"value": "bigEndian", "label": "大端"}, {"value": "littleEndian", "label": "小端"}],
            ),
            _STORE_FORWARD,
        ],
    },
    {
        "protocol": "rest.client",
        "label": "REST 客户端",
        "group": "HTTP",
        "fields": [
            _f("baseUrl", "基础地址", "text", "", "连接端点"),
            _f(
                "authType",
                "认证方式",
                "select",
                "none",
                "REST 设置",
                options=[{"value": "none", "label": "无"}, {"value": "bearer", "label": "令牌引用"}],
            ),
            _f("credentialRef", "凭据引用名", "text", "", "REST 设置", hint="只填引用名，密码与令牌不落盘"),
            _f("timeoutMs", "超时（毫秒）", "number", 5000, "REST 设置"),
            _f("pollIntervalMs", "轮询周期（毫秒）", "number", 5000, "REST 设置"),
            _STORE_FORWARD,
        ],
    },
]

_CATALOG_BY_PROTOCOL = {c["protocol"]: c for c in CONNECTION_CATALOG}
assert set(_CATALOG_BY_PROTOCOL) == set(CONNECTION_PROTOCOLS)


def protocol_catalog() -> list[dict[str, Any]]:
    """返回前端渲染表单所需的协议目录（含字段、默认值与分组）。"""
    out = []
    for c in CONNECTION_CATALOG:
        out.append({**c, "bindingProtocol": CONNECTION_PROTOCOLS[c["protocol"]]})
    return out


def default_settings(protocol: str) -> dict[str, Any]:
    spec = _CATALOG_BY_PROTOCOL[protocol]
    return {f["key"]: f["default"] for f in spec["fields"]}


def normalize_settings(protocol: str, raw: dict[str, Any] | None) -> tuple[dict[str, Any], list[str]]:
    """按协议目录补默认值、转换类型并丢弃未知键；返回 (settings, 错误列表)。"""
    spec = _CATALOG_BY_PROTOCOL.get(protocol)
    if spec is None:
        return {}, [f"不支持的连接协议 {protocol!r}"]
    raw = raw or {}
    errors: list[str] = []
    out: dict[str, Any] = {}
    for f in spec["fields"]:
        key = f["key"]
        val = raw.get(key, f["default"])
        if f["type"] == "number":
            if val in ("", None):
                val = f["default"]
            try:
                num = float(val)
                val = int(num) if num == int(num) else num
            except (TypeError, ValueError):
                errors.append(f"「{f['label']}」必须是数字，当前为 {val!r}")
                continue
            if val < 0:
                errors.append(f"「{f['label']}」不能小于 0")
                continue
        elif f["type"] == "switch":
            val = bool(val)
        elif f["type"] == "select":
            allowed = {o["value"] for o in (f["options"] or [])}
            if val not in allowed:
                errors.append(f"「{f['label']}」取值必须在 {sorted(allowed)} 内，当前为 {val!r}")
                continue
        else:
            val = str(val if val is not None else "").strip()
        out[key] = val
    return out, errors


def compute_uri(protocol: str, settings: dict[str, Any]) -> str:
    """由端点字段计算只读 URI（与 HighByte 的派生 Uri 字段一致）。"""
    host = settings.get("host", "")
    port = settings.get("port", "")
    if protocol == "opc.tcp":
        path = str(settings.get("path", "")).strip("/")
        return f"opc.tcp://{host}:{port}" + (f"/{path}" if path else "")
    if protocol == "mqtt":
        scheme = "mqtts" if settings.get("useSsl") else "mqtt"
        return f"{scheme}://{host}:{port}"
    if protocol == "modbus.tcp":
        return f"modbus+tcp://{host}:{port}"
    return str(settings.get("baseUrl", ""))


def _slug(text: str, fallback: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-")
    return s[:48] or f"{fallback}-{uuid.uuid4().hex[:6]}"


def _reverse_protocol(binding_protocol: str | None) -> str:
    for conn_proto, bind_proto in CONNECTION_PROTOCOLS.items():
        if bind_proto == binding_protocol:
            return conn_proto
    return "opc.tcp"


def enrich_connections(cfg: dict[str, Any]) -> bool:
    """仅当配置完全没有 assetConnections 键时，为每个资产生成默认连接（运行态副本，不动 data/ 基线）。"""
    if "assetConnections" in cfg:
        return False
    class_label = {o["value"]: o["label"] for o in ASSET_CLASS_OPTIONS}
    conns: list[dict[str, Any]] = []
    used_names: set[str] = set()
    for asset in cfg.get("physicalAssets", []):
        aid = str(asset.get("id") or "")
        if not aid:
            continue
        bindings = [b for b in cfg.get("pointBindings", []) if b.get("assetId") == aid]
        protocol = _reverse_protocol(bindings[0].get("protocol") if bindings else None)
        name = str(asset.get("assetSerialNumber") or aid)
        if name in used_names:
            name = aid
        used_names.add(name)
        conns.append(
            {
                "kind": "AssetConnection",
                "id": f"conn-{_slug(aid.replace('asset-', ''), 'dev')}",
                "revision": "rev-001",
                "name": name,
                "description": f"{class_label.get(asset.get('assetClass'), asset.get('assetClass', '设备'))}（模拟演示连接）",
                "groupAs": "",
                "tags": [],
                "assetId": aid,
                "protocol": protocol,
                "settings": default_settings(protocol),
            }
        )
    cfg["assetConnections"] = conns
    return True


def _find_conn(cfg: dict[str, Any], name: str) -> dict[str, Any] | None:
    return next((c for c in cfg.get("assetConnections", []) if c.get("name") == name), None)


def _err(report: ValidationReport, msg: str, path: str = "$.assetConnections") -> None:
    report.add_error(E_CONFIG_INVALID, msg, path=path)


def apply_connection_upsert(
    cfg: dict[str, Any], payload: dict[str, Any]
) -> tuple[dict[str, Any], ValidationReport]:
    """新建或编辑一条连接；新建时可选择已有资产或同步新建物理资产，并可选挂接制造角色（备用）。"""
    report = ValidationReport()
    cand = copy.deepcopy(cfg)
    cand.setdefault("assetConnections", [])
    name = str(payload.get("name") or "").strip()
    if not name:
        _err(report, "连接名称为必填项", "$.name")
        return cand, report
    original = payload.get("originalName")
    tags = [str(t).strip() for t in (payload.get("tags") or []) if str(t).strip()]
    base = {
        "description": str(payload.get("description") or "").strip(),
        "groupAs": str(payload.get("groupAs") or "").strip(),
        "tags": tags,
    }

    if original:
        conn = _find_conn(cand, original)
        if conn is None:
            report.add_error(E_NOT_FOUND, f"未找到连接 {original!r}", path="$.originalName")
            return cand, report
        if payload.get("protocol") and payload["protocol"] != conn["protocol"]:
            _err(report, "连接创建后协议不可更改", "$.protocol")
            return cand, report
        if name != original and _find_conn(cand, name) is not None:
            _err(report, f"连接名称 {name!r} 已存在", "$.name")
            return cand, report
        settings, errs = normalize_settings(conn["protocol"], payload.get("settings"))
        for e in errs:
            _err(report, e, "$.settings")
        if report.passed:
            conn.update({"name": name, **base, "settings": settings})
        return cand, report

    # ---- 新建 ----
    protocol = payload.get("protocol")
    if protocol not in CONNECTION_PROTOCOLS:
        _err(report, f"协议必须属于 {sorted(CONNECTION_PROTOCOLS)}", "$.protocol")
        return cand, report
    if _find_conn(cand, name) is not None:
        _err(report, f"连接名称 {name!r} 已存在", "$.name")
        return cand, report
    settings, errs = normalize_settings(protocol, payload.get("settings"))
    for e in errs:
        _err(report, e, "$.settings")
    if not report.passed:
        return cand, report

    asset_id = payload.get("assetId")
    new_asset = payload.get("newAsset")
    if asset_id:
        if not any(a.get("id") == asset_id for a in cand.get("physicalAssets", [])):
            report.add_error(E_NOT_FOUND, f"未找到物理资产 {asset_id!r}", path="$.assetId")
            return cand, report
        if any(c.get("assetId") == asset_id for c in cand["assetConnections"]):
            _err(report, f"物理资产 {asset_id!r} 已存在连接，一个资产只允许一条连接", "$.assetId")
            return cand, report
    elif isinstance(new_asset, dict):
        serial = str(new_asset.get("assetSerialNumber") or "").strip()
        aclass = str(new_asset.get("assetClass") or "").strip()
        calib = str(new_asset.get("calibrationStatus") or "VALID").strip()
        if not serial or not aclass:
            _err(report, "新建物理资产必须填写序列号与设备类别", "$.newAsset")
            return cand, report
        if calib not in CALIBRATION_OPTIONS:
            _err(report, f"校准状态必须属于 {CALIBRATION_OPTIONS}", "$.newAsset.calibrationStatus")
            return cand, report
        asset_id = f"asset-{_slug(serial, 'dev')}"
        if any(a.get("id") == asset_id for a in cand.get("physicalAssets", [])):
            _err(report, f"物理资产 {asset_id!r} 已存在，请改选已有资产", "$.newAsset")
            return cand, report
        cand.setdefault("physicalAssets", []).append(
            {
                "kind": "PhysicalAsset",
                "id": asset_id,
                "revision": "rev-001",
                "assetSerialNumber": serial,
                "assetClass": aclass,
                "calibrationStatus": calib,
                "ports": [],
            }
        )
    else:
        _err(report, "请选择已有物理资产，或填写新建物理资产信息", "$.assetId")
        return cand, report

    role_id = payload.get("roleId")
    if role_id:
        if not any(r.get("id") == role_id for r in cand.get("manufacturingRoles", [])):
            report.add_error(E_NOT_FOUND, f"未找到制造角色 {role_id!r}", path="$.roleId")
            return cand, report
        cand.setdefault("assetRoleMappings", []).append(
            {
                "roleId": role_id,
                "assetId": asset_id,
                "assetRevision": "rev-001",
                "validFrom": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "validTo": None,
                "active": False,
            }
        )

    cand["assetConnections"].append(
        {
            "kind": "AssetConnection",
            "id": f"conn-{_slug(asset_id.replace('asset-', ''), 'dev')}",
            "revision": "rev-001",
            "name": name,
            **base,
            "assetId": asset_id,
            "protocol": protocol,
            "settings": settings,
        }
    )
    return cand, report


def apply_connection_delete(
    cfg: dict[str, Any], name: str
) -> tuple[dict[str, Any], ValidationReport]:
    """删除连接前走依赖 DAG：被点位绑定引用则阻断并列出影响范围。"""
    report = ValidationReport()
    cand = copy.deepcopy(cfg)
    conn = _find_conn(cand, name)
    if conn is None:
        report.add_error(E_NOT_FOUND, f"未找到连接 {name!r}", path="$.name")
        return cand, report
    node = f"connection:{conn['id']}"
    dag_rep = build_config_dag(cand).check_delete_allowed(node)
    if not dag_rep.passed:
        return cand, dag_rep
    cand["assetConnections"] = [c for c in cand["assetConnections"] if c is not conn]
    return cand, report


def _asset(cand: dict[str, Any], asset_id: str) -> dict[str, Any] | None:
    return next((a for a in cand.get("physicalAssets", []) if a.get("id") == asset_id), None)


def apply_port_upsert(
    cfg: dict[str, Any], asset_id: str, port: dict[str, Any]
) -> tuple[dict[str, Any], ValidationReport]:
    report = ValidationReport()
    cand = copy.deepcopy(cfg)
    asset = _asset(cand, asset_id)
    if asset is None:
        report.add_error(E_NOT_FOUND, f"未找到物理资产 {asset_id!r}", path="$.assetId")
        return cand, report
    conn = next((c for c in cand.get("assetConnections", []) if c.get("assetId") == asset_id), None)
    port_id = str(port.get("portId") or "").strip()
    addr = str(port.get("protocolAddress") or "").strip()
    if not port_id or not addr:
        _err(report, "端口标识与协议地址均为必填项", "$.port")
        return cand, report
    compat = [str(x).strip() for x in (port.get("compatiblePointIds") or []) if str(x).strip()]
    point_ids = {p.get("id") for p in cand.get("dataPoints", [])}
    for pid in compat:
        if pid not in point_ids:
            _err(report, f"兼容测点 {pid!r} 未登记", "$.port.compatiblePointIds")
    ports = asset.setdefault("ports", [])
    for p in ports:
        if p.get("portId") != port_id and p.get("protocolAddress") == addr:
            _err(report, f"协议地址 {addr!r} 已被端口 {p.get('portId')!r} 占用", "$.port.protocolAddress")
    if not report.passed:
        return cand, report
    entry = {
        "portId": port_id,
        "portName": str(port.get("portName") or port_id).strip(),
        "protocol": CONNECTION_PROTOCOLS[conn["protocol"]] if conn else "OPC_UA",
        "protocolAddress": addr,
        "direction": "OUT",
        "compatiblePointIds": compat,
    }
    for i, p in enumerate(ports):
        if p.get("portId") == port_id:
            ports[i] = entry
            break
    else:
        ports.append(entry)
    return cand, report


def apply_port_delete(
    cfg: dict[str, Any], asset_id: str, port_id: str
) -> tuple[dict[str, Any], ValidationReport]:
    report = ValidationReport()
    cand = copy.deepcopy(cfg)
    asset = _asset(cand, asset_id)
    if asset is None or not any(p.get("portId") == port_id for p in asset.get("ports", [])):
        report.add_error(E_NOT_FOUND, f"未找到端口 {asset_id}.{port_id}", path="$.portId")
        return cand, report
    port = next(p for p in asset["ports"] if p["portId"] == port_id)
    users = [
        b["id"]
        for b in cand.get("pointBindings", [])
        if b.get("assetId") == asset_id
        and (b.get("portId") == port_id or b.get("protocolAddress") == port.get("protocolAddress"))
    ]
    if users:
        report.add_error(
            E_CONFIG_DELETE_BLOCKED,
            f"端口 {port_id!r} 正被 {len(users)} 条点位绑定引用，请先移除绑定",
            path="$.portId",
            context={"dependents": [f"binding:{u}" for u in users]},
        )
        return cand, report
    asset["ports"] = [p for p in asset["ports"] if p.get("portId") != port_id]
    return cand, report


def parse_ports_csv(raw_text: str) -> list[dict[str, Any]]:
    """CSV 表头：port_id,port_name,protocol_address,compatible_point_ids（多个测点用 ; 或 | 分隔）。"""
    rows = []
    for row in csv.DictReader(io.StringIO(raw_text.lstrip("\ufeff"))):
        compat = re.split(r"[;|]", row.get("compatible_point_ids") or "")
        rows.append(
            {
                "portId": (row.get("port_id") or "").strip(),
                "portName": (row.get("port_name") or "").strip(),
                "protocolAddress": (row.get("protocol_address") or "").strip(),
                "compatiblePointIds": [c.strip() for c in compat if c.strip()],
            }
        )
    return rows


def apply_ports_csv(
    cfg: dict[str, Any], asset_id: str, raw_text: str
) -> tuple[dict[str, Any], ValidationReport, int]:
    report = ValidationReport()
    cand = copy.deepcopy(cfg)
    count = 0
    for port in parse_ports_csv(raw_text):
        cand, rep = apply_port_upsert(cand, asset_id, port)
        report.merge(rep)
        if not rep.passed:
            return cfg, report, 0
        count += 1
    return cand, report, count


# ---------- 状态推导与只读视图 ----------

def derive_status(
    timestamps: list[datetime], now: datetime, threshold_ms: int
) -> dict[str, Any]:
    """由入账样本时间序列推导状态：接收中 / 断流 / 无数据（不使用「已连通」）。"""
    if not timestamps:
        return {"status": "NO_DATA", "lastSampleAt": None, "sampleCount": 0, "staleGapCount": 0}
    ts = sorted(timestamps)
    last = ts[-1]
    age_ms = (now - last).total_seconds() * 1000.0
    gaps = sum(1 for a, b in zip(ts, ts[1:]) if (b - a).total_seconds() * 1000.0 > threshold_ms)
    return {
        "status": "STALE" if age_ms > threshold_ms else "RECEIVING",
        "lastSampleAt": last.isoformat().replace("+00:00", "Z"),
        "sampleCount": len(ts),
        "staleGapCount": gaps,
    }


def build_usage(cfg: dict[str, Any], name: str) -> dict[str, Any] | None:
    conn = _find_conn(cfg, name)
    if conn is None:
        return None
    aid = conn["assetId"]
    bindings = [b for b in cfg.get("pointBindings", []) if b.get("assetId") == aid]
    point_ids = sorted({b["pointId"] for b in bindings})
    rows: list[dict[str, str]] = []
    nodes = [{"id": "center", "label": name, "type": "连接"}]
    edges: list[dict[str, str]] = []

    def add(rel: str, nid: str, label: str, typ: str) -> None:
        rows.append({"relationship": rel, "name": label, "type": typ})
        nodes.append({"id": nid, "label": label, "type": typ})
        edges.append({"from": "center", "to": nid, "label": rel})

    for m in cfg.get("assetRoleMappings", []):
        if m.get("assetId") == aid:
            add("挂接于" + ("（主用）" if m.get("active") else "（备用）"), f"role:{m['roleId']}", m["roleId"], "制造角色")
    for b in bindings:
        add("提供绑定", f"binding:{b['id']}", b["id"], "点位绑定")
    for pid in point_ids:
        add("读取", f"point:{pid}", pid, "标准测点")
    for c in cfg.get("edgeConditions", []) or []:
        if c.get("pointId") in point_ids:
            add("被规则引用", f"cond:{c['conditionId']}", c["conditionId"], "边缘预处理规则")
    for topic, contract in (cfg.get("topicContracts") or {}).items():
        if set(contract.get("boundPointIds", [])) & set(point_ids):
            add("经由发布", f"topic:{topic}", topic, "UNS 主题契约")
    return {"name": name, "rows": rows, "graph": {"nodes": nodes, "edges": edges}}


def build_rows(
    cfg: dict[str, Any],
    status_by_asset: dict[str, dict[str, Any]],
    base_cfg: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """连接列表行；传入运行态 base_cfg 时按草稿相对运行态标注 新增 / 修改 / 移除。"""
    assets = {a["id"]: a for a in cfg.get("physicalAssets", [])}
    active_assets = {m["assetId"] for m in cfg.get("assetRoleMappings", []) if m.get("active")}
    base_by_id = {c["id"]: c for c in (base_cfg or {}).get("assetConnections", [])} if base_cfg else None
    rows: list[dict[str, Any]] = []
    for c in cfg.get("assetConnections", []):
        asset = assets.get(c["assetId"], {})
        st = status_by_asset.get(c["assetId"]) or derive_status([], datetime.now(timezone.utc), 15000)
        draft_state = None
        if base_by_id is not None:
            if c["id"] not in base_by_id:
                draft_state = "ADDED"
            elif base_by_id[c["id"]] != c or (
                _asset(base_cfg, c["assetId"]) != asset  # type: ignore[arg-type]
            ):
                draft_state = "MODIFIED"
        rows.append(
            {
                "id": c["id"],
                "name": c["name"],
                "description": c.get("description", ""),
                "groupAs": c.get("groupAs", ""),
                "tags": c.get("tags", []),
                "protocol": c["protocol"],
                "uri": compute_uri(c["protocol"], c.get("settings", {})),
                "assetId": c["assetId"],
                "assetClass": asset.get("assetClass"),
                "assetSerialNumber": asset.get("assetSerialNumber"),
                "isActiveAsset": c["assetId"] in active_assets,
                "portCount": len(asset.get("ports", [])),
                "dataOrigin": cfg.get("dataOrigin"),
                "authorityStatus": cfg.get("authorityStatus"),
                "draftState": draft_state,
                **st,
            }
        )
    if base_by_id is not None:
        cur_ids = {c["id"] for c in cfg.get("assetConnections", [])}
        for cid, c in base_by_id.items():
            if cid not in cur_ids:
                rows.append(
                    {
                        "id": cid,
                        "name": c["name"],
                        "description": c.get("description", ""),
                        "groupAs": c.get("groupAs", ""),
                        "tags": c.get("tags", []),
                        "protocol": c["protocol"],
                        "uri": compute_uri(c["protocol"], c.get("settings", {})),
                        "assetId": c["assetId"],
                        "portCount": 0,
                        "draftState": "REMOVED",
                        "status": "NO_DATA",
                        "lastSampleAt": None,
                        "sampleCount": 0,
                        "staleGapCount": 0,
                    }
                )
    return rows
