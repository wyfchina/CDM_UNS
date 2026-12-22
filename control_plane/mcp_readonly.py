"""严格只读 MCP 查询服务端（Phase 3 Wave 3A）。

定位：
- 向企业开发 IDE、OpenMetadata/本体助手与智能体暴露 JSON-RPC 2.0 只读查询能力；
- 全部 6 个工具均声明 readOnlyHint=True、destructiveHint=False；
- 严禁提供任何写库、修改配置、质量门放行或反向控制设备工具。
"""

from __future__ import annotations

import json
from typing import Any

from core.governance import validate_governance, validate_three_timestamps
from core.report import ValidationReport

MCP_PROTOCOL_VERSION = "2024-11-05"

MCP_TOOLS: list[dict[str, Any]] = [
    {
        "name": "cdm_list_standard_documents",
        "description": "只读查询 4 域 16 张核心 CDM 标准单据目录、中文业务字段与样例结构。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "domain": {
                    "type": "string",
                    "description": "可选所属中文域过滤：工程定义 / 生产工单 / 现场执行 / 质量追溯",
                },
                "kind": {
                    "type": "string",
                    "description": "可选精确单据英文 kind（如 WorkOrder / ProcessParameterRecord）",
                },
            },
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
    },
    {
        "name": "cdm_get_canonical_relations",
        "description": "只读查询规范关系白名单、中文关系动词、基数约束及禁止使用的宽泛模糊关系。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "object_kind": {
                    "type": "string",
                    "description": "可选筛选涉及某对象（起点或终点）的关系列表",
                }
            },
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
    },
    {
        "name": "cdm_get_governance_gates",
        "description": "只读查询第一层底线硬红线（含实时拦截统计）与当前生效的第二层业务策略门禁。",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
    },
    {
        "name": "cdm_query_product_traceability",
        "description": "只读查询指定产品序列号的过程实测记录、不合格品单（NCR）与单件质量包摘要。",
        "inputSchema": {
            "type": "object",
            "required": ["product_sn_id"],
            "properties": {
                "product_sn_id": {"type": "string", "description": "产品序列号主键，如 sn-thruster-0009"}
            },
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
    },
    {
        "name": "cdm_query_work_order_context",
        "description": "只读查询工位当前激活工单、冻结工艺路线、公差上下限及物理资产挂接（MergeRead 上下文）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "role_id": {"type": "string", "description": "制造角色 ID，默认 role-tightening-03"}
            },
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
    },
    {
        "name": "cdm_validate_candidate_payload",
        "description": "纯只读预检候选运行帧（metric/state/parameter）是否符合 Schema、T06 来源红线与 T10 时间契约（绝不入库）。",
        "inputSchema": {
            "type": "object",
            "required": ["data_class", "payload"],
            "properties": {
                "data_class": {"type": "string", "enum": ["metric", "state", "parameter"]},
                "payload": {"type": "object", "description": "待预检运行帧 JSON 对象"},
            },
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
    },
]


class ReadonlyMCPServer:
    """基于 JSON-RPC 2.0 的 CDM_UNS 严格只读 MCP 查询处理器。"""

    def __init__(self, service: Any) -> None:
        self.svc = service

    def list_tools(self) -> list[dict[str, Any]]:
        return list(MCP_TOOLS)

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        args = arguments or {}
        if name == "cdm_list_standard_documents":
            mv = self.svc.get_readonly_models_view()
            objs = mv["objects"]
            if args.get("domain"):
                objs = [o for o in objs if o.get("domainLabel") == args["domain"]]
            if args.get("kind"):
                objs = [o for o in objs if o.get("kind") == args["kind"]]
            return {
                "readonly": True,
                "standardPackage": mv.get("standardPackage"),
                "count": len(objs),
                "objects": objs,
            }

        if name == "cdm_get_canonical_relations":
            mv = self.svc.get_readonly_models_view()
            graph = mv.get("relationGraph", {})
            edges = graph.get("edges", [])
            kind = args.get("object_kind")
            if kind:
                edges = [e for e in edges if e["sourceKind"] == kind or e["targetKind"] == kind]
            return {
                "readonly": True,
                "count": len(edges),
                "edges": edges,
                "forbiddenBroadRelations": mv.get("forbiddenBroadRelations", []),
            }

        if name == "cdm_get_governance_gates":
            return {"readonly": True, **self.svc.get_governance_overview()}

        if name == "cdm_query_product_traceability":
            sn_id = str(args.get("product_sn_id") or "").strip()
            if not sn_id:
                raise ValueError("product_sn_id 不能为空")
            pkg = self.svc.ledger.export_single_unit_quality_package(sn_id)
            return {"readonly": True, "productSnId": sn_id, "qualityPackage": pkg}

        if name == "cdm_query_work_order_context":
            role_id = str(args.get("role_id") or "role-tightening-03")
            return {"readonly": True, **self.svc.get_station_workbench(role_id)}

        if name == "cdm_validate_candidate_payload":
            dclass = str(args.get("data_class") or "")
            payload = args.get("payload")
            schema_map = {
                "metric": "runtime/metric.schema.json",
                "state": "runtime/state.schema.json",
                "parameter": "runtime/parameter.schema.json",
            }
            if dclass not in schema_map or not isinstance(payload, dict):
                raise ValueError("data_class 必须属于 metric/state/parameter 且 payload 必须为对象")
            rep = ValidationReport()
            rep.merge(self.svc.schema_validator.validate(schema_map[dclass], payload, path_prefix="$.payload"))
            rep.merge(
                validate_governance(
                    payload.get("dataOrigin"),
                    payload.get("authorityStatus"),
                    environment=self.svc.current_env,
                    path="$.payload",
                )
            )
            _, t_rep = validate_three_timestamps(
                payload.get("occurredAt"),
                payload.get("receivedAt"),
                max_clock_skew_ms=int(self.svc.site_config.get("maxClockSkewMs", 5000)),
                path="$.payload",
            )
            rep.merge(t_rep)
            return {"readonly": True, "persisted": False, "passed": rep.passed, "report": rep.to_dict()}

        raise KeyError(f"未知或禁止的 MCP 工具：{name!r}（本服务仅允许只读查询）")

    def handle_jsonrpc(self, req: dict[str, Any]) -> dict[str, Any] | None:
        """处理标准 MCP JSON-RPC 2.0 请求。"""
        req_id = req.get("id")
        method = str(req.get("method") or "")

        if method == "notifications/initialized":
            return None

        if method == "initialize":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {
                        "name": "cdm-uns-readonly-mcp",
                        "version": "0.3.0",
                    },
                },
            }

        if method == "tools/list":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"tools": self.list_tools()},
            }

        if method == "tools/call":
            params = req.get("params") or {}
            tool_name = str(params.get("name") or "")
            tool_args = params.get("arguments") or {}
            try:
                data = self.call_tool(tool_name, tool_args)
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False, indent=2)}],
                        "structuredContent": data,
                        "isError": False,
                    },
                }
            except KeyError as exc:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32601, "message": str(exc)},
                }
            except Exception as exc:  # noqa: BLE001
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": str(exc)}],
                        "isError": True,
                    },
                }

        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"不支持的 MCP 方法：{method!r}"},
        }
