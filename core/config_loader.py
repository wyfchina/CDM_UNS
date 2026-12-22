"""单一现场配置（config.json）加载、校验与内存依赖 DAG。

吸收 HighByte 工程控制面两项精华并对齐 CDM_UNS 红线：
1. 所有连接/资产/点位/管道/Topic 契约收敛于单份 config.json 并受核心强校验；
2. 内存构建依赖 DAG（PhysicalAsset → PointBinding → DataPoint → Role → Topic），
   在删除任意配置节点前执行引用影响检查并阻断破坏性删除。
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
from typing import Any

from core.errors import E_CONFIG_DELETE_BLOCKED, E_CONFIG_INVALID, E_POINT_ROLE_MISMATCH
from core.governance import validate_governance
from core.identity import validate_identity
from core.report import ValidationReport
from core.uns_rules import ALLOWED_ENVIRONMENTS, parse_and_validate_topic

_REQUIRED_CONTRACT_FIELDS = (
    "dataSteward",
    "sla",
    "securityClass",
    "replaySource",
    "retentionTier",
    "publishers",
    "allowedSchemaVersions",
)


# 现场连接协议受控清单：连接协议标识 -> PointBinding.protocol 取值（核心层仅定义规则，字段目录见控制面）
CONNECTION_PROTOCOLS: dict[str, str] = {
    "opc.tcp": "OPC_UA",
    "mqtt": "MQTT",
    "modbus.tcp": "MODBUS_TCP",
    "rest.client": "REST",
}


@dataclass
class ConfigDependencyDAG:
    """内存配置依赖有向无环图，支持影响面分析与删除前阻断。"""

    edges: dict[str, set[str]] = field(default_factory=dict)  # provider -> set(dependents)
    reverse_edges: dict[str, set[str]] = field(default_factory=dict)  # dependent -> set(providers)

    def add_dependency(self, provider: str, dependent: str) -> None:
        """登记 provider 被 dependent 引用。"""
        self.edges.setdefault(provider, set()).add(dependent)
        self.reverse_edges.setdefault(dependent, set()).add(provider)

    def get_direct_dependents(self, node_id: str) -> list[str]:
        """返回直接引用该节点的下游配置对象。"""
        return sorted(self.edges.get(node_id, set()))

    def get_transitive_dependents(self, node_id: str) -> list[str]:
        """广度优先计算传递依赖影响面。"""
        visited: set[str] = set()
        queue = list(self.edges.get(node_id, set()))
        while queue:
            cur = queue.pop(0)
            if cur in visited:
                continue
            visited.add(cur)
            queue.extend(self.edges.get(cur, set()))
        return sorted(visited)

    def check_delete_allowed(self, node_id: str) -> ValidationReport:
        """删除前引用阻断检查：若存在上游引用则拒绝直接删除。"""
        report = ValidationReport()
        dependents = self.get_transitive_dependents(node_id)
        if dependents:
            report.add_error(
                E_CONFIG_DELETE_BLOCKED,
                f"配置节点 {node_id!r} 正被 {len(dependents)} 个下游对象引用，禁止直接删除",
                path=f"$.nodes.{node_id}",
                context={"nodeId": node_id, "dependents": dependents},
            )
        return report


def build_config_dag(config: dict[str, Any]) -> ConfigDependencyDAG:
    """从站点配置构建 资产/点位/角色/管道/Topic 依赖 DAG。"""
    dag = ConfigDependencyDAG()

    for role in config.get("manufacturingRoles", []):
        role_node = f"role:{role['id']}"
        for binding in config.get("assetRoleMappings", []):
            if binding.get("roleId") == role["id"]:
                asset_node = f"asset:{binding['assetId']}"
                dag.add_dependency(asset_node, role_node)

    for dp in config.get("dataPoints", []):
        dp_node = f"point:{dp['id']}"
        for role_id in dp.get("allowedRoles", []):
            dag.add_dependency(dp_node, f"role:{role_id}")

    for pb in config.get("pointBindings", []):
        pb_node = f"binding:{pb['id']}"
        dag.add_dependency(f"asset:{pb['assetId']}", pb_node)
        dag.add_dependency(f"point:{pb['pointId']}", pb_node)
        dag.add_dependency(f"role:{pb['roleId']}", pb_node)

    for topic, contract in config.get("topicContracts", {}).items():
        topic_node = f"topic:{topic}"
        role_id = contract.get("roleId")
        if role_id:
            dag.add_dependency(f"role:{role_id}", topic_node)
        for pid in contract.get("boundPointIds", []):
            dag.add_dependency(f"point:{pid}", topic_node)

    for conn in config.get("assetConnections", []):
        if not isinstance(conn, dict) or not conn.get("id") or not conn.get("assetId"):
            continue
        conn_node = f"connection:{conn['id']}"
        dag.add_dependency(f"asset:{conn['assetId']}", conn_node)
        for pb in config.get("pointBindings", []):
            if pb.get("assetId") == conn["assetId"]:
                dag.add_dependency(conn_node, f"binding:{pb['id']}")

    for pipe in config.get("pipelines", []):
        pipe_node = f"pipeline:{pipe['id']}"
        if pipe.get("roleId"):
            dag.add_dependency(f"role:{pipe['roleId']}", pipe_node)
        for topic in pipe.get("outputTopics", []):
            dag.add_dependency(pipe_node, f"topic:{topic}")

    return dag


def validate_site_config(config: Any) -> ValidationReport:
    """全面校验站点 config.json 的治理合规性、Topic 契约与引用完整性。"""
    report = ValidationReport()
    if not isinstance(config, dict):
        report.add_error(E_CONFIG_INVALID, "站点配置必须为 JSON 对象", path="$")
        return report

    env = config.get("environment")
    if env not in ALLOWED_ENVIRONMENTS:
        report.add_error(
            E_CONFIG_INVALID,
            f"environment 必须属于 {sorted(ALLOWED_ENVIRONMENTS)}，当前为 {env!r}",
            path="$.environment",
        )

    # 配置本身也必须声明 dataOrigin 与 authorityStatus，且 prod 环境严禁混入 demo
    report.merge(
        validate_governance(
            config.get("dataOrigin"),
            config.get("authorityStatus"),
            environment=env if isinstance(env, str) else None,
            path="$",
        )
    )

    for required_key in (
        "configVersion",
        "enterprise",
        "site",
        "manufacturingRoles",
        "physicalAssets",
        "assetRoleMappings",
        "dataPoints",
        "pointBindings",
        "topicContracts",
        "pipelines",
    ):
        if required_key not in config:
            report.add_error(
                E_CONFIG_INVALID,
                f"站点配置缺少必填顶层键 {required_key}",
                path=f"$.{required_key}",
            )
    if not report.passed:
        return report

    role_ids: set[str] = set()
    for idx, role in enumerate(config.get("manufacturingRoles", [])):
        report.merge(validate_identity(role, path=f"$.manufacturingRoles[{idx}]"))
        if isinstance(role.get("id"), str):
            role_ids.add(role["id"])

    asset_ids: set[str] = set()
    assets_by_id: dict[str, dict[str, Any]] = {}
    for idx, asset in enumerate(config.get("physicalAssets", [])):
        report.merge(validate_identity(asset, path=f"$.physicalAssets[{idx}]"))
        if isinstance(asset.get("id"), str):
            asset_ids.add(asset["id"])
            assets_by_id[asset["id"]] = asset

    point_ids: set[str] = set()
    points_by_id: dict[str, dict[str, Any]] = {}
    for idx, dp in enumerate(config.get("dataPoints", [])):
        report.merge(validate_identity(dp, path=f"$.dataPoints[{idx}]"))
        if isinstance(dp.get("id"), str):
            point_ids.add(dp["id"])
            points_by_id[dp["id"]] = dp
        for r_id in dp.get("allowedRoles", []):
            if r_id not in role_ids:
                report.add_error(
                    E_CONFIG_INVALID,
                    f"dataPoint {dp.get('id')!r} 引用了未定义角色 {r_id!r}",
                    path=f"$.dataPoints[{idx}].allowedRoles",
                )

    role_asset_pairs: set[tuple[str, str]] = set()
    for idx, mapping in enumerate(config.get("assetRoleMappings", [])):
        if mapping.get("roleId") not in role_ids:
            report.add_error(
                E_CONFIG_INVALID,
                f"assetRoleMappings[{idx}] 引用了未知 roleId {mapping.get('roleId')!r}",
                path=f"$.assetRoleMappings[{idx}].roleId",
            )
        if mapping.get("assetId") not in asset_ids:
            report.add_error(
                E_CONFIG_INVALID,
                f"assetRoleMappings[{idx}] 引用了未知 assetId {mapping.get('assetId')!r}",
                path=f"$.assetRoleMappings[{idx}].assetId",
            )
        if isinstance(mapping.get("assetId"), str) and isinstance(mapping.get("roleId"), str):
            role_asset_pairs.add((mapping["assetId"], mapping["roleId"]))

    # 现场连接（assetConnections）：一条连接对应一个物理资产，协议受控，端口号合法
    conn_by_asset: dict[str, dict[str, Any]] = {}
    seen_conn_ids: set[str] = set()
    seen_conn_names: set[str] = set()
    for idx, conn in enumerate(config.get("assetConnections", []) or []):
        cpath = f"$.assetConnections[{idx}]"
        report.merge(validate_identity(conn, path=cpath))
        if not isinstance(conn, dict):
            continue
        cid = conn.get("id")
        cname = str(conn.get("name") or "").strip()
        caid = conn.get("assetId")
        cproto = conn.get("protocol")
        if isinstance(cid, str):
            if cid in seen_conn_ids:
                report.add_error(E_CONFIG_INVALID, f"重复的连接 ID：{cid!r}", path=f"{cpath}.id")
            seen_conn_ids.add(cid)
        if not cname:
            report.add_error(E_CONFIG_INVALID, "连接名称不能为空", path=f"{cpath}.name")
        elif cname in seen_conn_names:
            report.add_error(E_CONFIG_INVALID, f"重复的连接名称：{cname!r}", path=f"{cpath}.name")
        seen_conn_names.add(cname)
        if caid not in asset_ids:
            report.add_error(E_CONFIG_INVALID, f"连接引用未知 assetId={caid!r}", path=f"{cpath}.assetId")
        elif caid in conn_by_asset:
            report.add_error(E_CONFIG_INVALID, f"物理资产 {caid!r} 已存在连接，一个资产只允许一条连接", path=f"{cpath}.assetId")
        else:
            conn_by_asset[caid] = conn
        if cproto not in CONNECTION_PROTOCOLS:
            report.add_error(
                E_CONFIG_INVALID,
                f"连接协议必须属于 {sorted(CONNECTION_PROTOCOLS)}，当前为 {cproto!r}",
                path=f"{cpath}.protocol",
            )
        settings = conn.get("settings") or {}
        if not isinstance(settings, dict):
            report.add_error(E_CONFIG_INVALID, "连接 settings 必须为对象", path=f"{cpath}.settings")
        elif "port" in settings:
            port_v = settings.get("port")
            if isinstance(port_v, bool) or not isinstance(port_v, int) or not (1 <= port_v <= 65535):
                report.add_error(
                    E_CONFIG_INVALID,
                    f"连接端口必须为 1–65535 的整数，当前为 {port_v!r}",
                    path=f"{cpath}.settings.port",
                )
        if isinstance(settings, dict) and any(k in settings for k in ("password", "secret", "token")):
            report.add_error(
                E_CONFIG_INVALID,
                "连接配置严禁保存明文密码/令牌，请使用「凭据引用名」字段",
                path=f"{cpath}.settings",
            )

    # 资产端口（ports）：端口标识与协议地址在资产内唯一，兼容测点必须已登记
    for a_idx, asset in enumerate(config.get("physicalAssets", [])):
        ports = asset.get("ports")
        if ports is None:
            continue
        if not isinstance(ports, list):
            report.add_error(E_CONFIG_INVALID, "资产 ports 必须为数组", path=f"$.physicalAssets[{a_idx}].ports")
            continue
        seen_port_ids: set[str] = set()
        seen_addrs: set[str] = set()
        for p_idx, port in enumerate(ports):
            ppath = f"$.physicalAssets[{a_idx}].ports[{p_idx}]"
            pid_ = port.get("portId") if isinstance(port, dict) else None
            if not isinstance(pid_, str) or not pid_:
                report.add_error(E_CONFIG_INVALID, "端口缺少 portId", path=ppath)
                continue
            if pid_ in seen_port_ids:
                report.add_error(E_CONFIG_INVALID, f"资产内重复的端口标识 {pid_!r}", path=ppath)
            seen_port_ids.add(pid_)
            addr_ = port.get("protocolAddress")
            if addr_:
                if addr_ in seen_addrs:
                    report.add_error(E_CONFIG_INVALID, f"资产内重复的端口协议地址 {addr_!r}", path=ppath)
                seen_addrs.add(addr_)
            for cp in port.get("compatiblePointIds", []) or []:
                if cp not in point_ids:
                    report.add_error(E_CONFIG_INVALID, f"端口 {pid_!r} 的兼容测点 {cp!r} 未登记", path=ppath)

    seen_binding_ids: set[str] = set()
    seen_port_addrs: set[tuple[str, str, str]] = set()
    for idx, pb in enumerate(config.get("pointBindings", [])):
        report.merge(validate_identity(pb, path=f"$.pointBindings[{idx}]"))
        bid = pb.get("id")
        aid = pb.get("assetId")
        pid = pb.get("pointId")
        rid = pb.get("roleId")
        proto = str(pb.get("protocol") or "").strip()
        paddr = str(pb.get("protocolAddress") or "").strip()

        if isinstance(bid, str):
            if bid in seen_binding_ids:
                report.add_error(
                    E_CONFIG_INVALID,
                    f"存在重复的点位绑定 ID：{bid!r}",
                    path=f"$.pointBindings[{idx}].id",
                )
            seen_binding_ids.add(bid)

        if aid not in asset_ids:
            report.add_error(E_CONFIG_INVALID, f"点位绑定引用未知 assetId={aid!r}", path=f"$.pointBindings[{idx}]")
        if pid not in point_ids:
            report.add_error(E_CONFIG_INVALID, f"点位绑定引用未知 pointId={pid!r}", path=f"$.pointBindings[{idx}]")
        if rid not in role_ids:
            report.add_error(E_CONFIG_INVALID, f"点位绑定引用未知 roleId={rid!r}", path=f"$.pointBindings[{idx}]")

        # 规则 A：点位-角色白名单约束
        if pid in points_by_id and rid in role_ids:
            allowed_roles = points_by_id[pid].get("allowedRoles") or []
            if allowed_roles and rid not in allowed_roles:
                report.add_error(
                    E_POINT_ROLE_MISMATCH,
                    f"点位 {pid!r} 不允许绑定到角色 {rid!r}（allowedRoles={allowed_roles}）",
                    path=f"$.pointBindings[{idx}].roleId",
                )

        # 规则 B：资产-角色挂接约束（必须先在 assetRoleMappings 登记）
        if aid in asset_ids and rid in role_ids and (aid, rid) not in role_asset_pairs:
            report.add_error(
                E_CONFIG_INVALID,
                f"资产 {aid!r} 未在 assetRoleMappings 中挂接到角色 {rid!r}，禁止直接创建点位绑定",
                path=f"$.pointBindings[{idx}]",
            )

        # 规则 C：资产类别与显式端口兼容性约束（兼容未声明扩展字段的历史基线）
        if pid in points_by_id and aid in assets_by_id:
            allowed_classes = points_by_id[pid].get("allowedAssetClasses")
            asset_class = assets_by_id[aid].get("assetClass")
            if isinstance(allowed_classes, list) and len(allowed_classes) > 0 and asset_class not in allowed_classes:
                report.add_error(
                    E_CONFIG_INVALID,
                    f"物理资产 {aid!r}（类别 {asset_class!r}）与标准点位 {pid!r}（要求类别 {allowed_classes}）不兼容，严禁跨设备类误连",
                    path=f"$.pointBindings[{idx}].assetId",
                )

        port_id = pb.get("portId")
        if port_id and aid in assets_by_id:
            ports = assets_by_id[aid].get("ports")
            if isinstance(ports, list):
                matched_port = next((p for p in ports if p.get("portId") == port_id), None)
                if matched_port is None:
                    report.add_error(
                        E_CONFIG_INVALID,
                        f"资产 {aid!r} 不存在端口 {port_id!r}",
                        path=f"$.pointBindings[{idx}].portId",
                    )
                else:
                    compat_pts = matched_port.get("compatiblePointIds")
                    if isinstance(compat_pts, list) and len(compat_pts) > 0 and pid not in compat_pts:
                        report.add_error(
                            E_CONFIG_INVALID,
                            f"端口 {aid}.{port_id} 仅兼容点位 {compat_pts}，禁止连接到 {pid!r}",
                            path=f"$.pointBindings[{idx}].portId",
                        )

        # 规则 D：同一物理资产的同一协议地址不得冲突双绑
        if isinstance(aid, str) and proto and paddr:
            addr_key = (aid, proto, paddr)
            if addr_key in seen_port_addrs:
                report.add_error(
                    E_CONFIG_INVALID,
                    f"物理端口地址冲突：{aid} / {proto} / {paddr!r} 已被其他 PointBinding 占用",
                    path=f"$.pointBindings[{idx}].protocolAddress",
                )
            seen_port_addrs.add(addr_key)

        # 规则 E：资产已建立连接时，点位绑定协议必须与连接协议一致
        if isinstance(aid, str) and aid in conn_by_asset:
            expected_proto = CONNECTION_PROTOCOLS.get(conn_by_asset[aid].get("protocol"))
            if expected_proto and proto and proto not in (expected_proto, "SIMULATOR"):
                report.add_error(
                    E_CONFIG_INVALID,
                    f"资产 {aid!r} 的连接协议为 {expected_proto}（模拟源 SIMULATOR 除外），点位绑定协议 {proto!r} 不一致",
                    path=f"$.pointBindings[{idx}].protocol",
                )

    # 校验 topicContracts：环境隔离、语法、数据契约必填属性
    contracts = config.get("topicContracts", {})
    for topic, contract in contracts.items():
        parsed, t_rep = parse_and_validate_topic(topic, is_publish=True)
        report.merge(t_rep, prefix=f"$.topicContracts[{topic!r}]")
        if parsed and parsed.environment != env:
            report.add_error(
                E_CONFIG_INVALID,
                f"Topic {topic!r} 的环境段 {parsed.environment!r} 与当前配置环境 {env!r} 不匹配",
                path=f"$.topicContracts[{topic!r}]",
            )
        for req_field in _REQUIRED_CONTRACT_FIELDS:
            val = contract.get(req_field)
            if val is None or val == "" or (isinstance(val, list) and len(val) == 0):
                report.add_error(
                    E_CONFIG_INVALID,
                    f"Topic 契约 {topic!r} 缺少源头数据契约必填项 {req_field}",
                    path=f"$.topicContracts[{topic!r}].{req_field}",
                )
        for pid in contract.get("boundPointIds", []):
            if pid not in point_ids:
                report.add_error(
                    E_CONFIG_INVALID,
                    f"Topic 契约 {topic!r} 绑定了未登记点位 {pid!r}",
                    path=f"$.topicContracts[{topic!r}].boundPointIds",
                )

    return report


def load_site_config(config_path: Path) -> tuple[dict[str, Any], ConfigDependencyDAG, ValidationReport]:
    """加载站点配置文件并返回配置字典、内存 DAG 与校验报告。"""
    with config_path.open("r", encoding="utf-8") as fp:
        config = json.load(fp)
    report = validate_site_config(config)
    dag = build_config_dag(config) if isinstance(config, dict) and report.passed else ConfigDependencyDAG()
    return config, dag, report
