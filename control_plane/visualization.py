"""BL-002 单件产品 3D 履历与质量报告自动出图只读引擎（v0.4 S1–S3 核心）。

严格约束：
- 只读解析资产清单、绑定清单、GLB 节点结构与账本单件事实快照；
- 不打开写事务，不写审计链，不修改任何业务对象；
- 随仓默认示意资产存放在 `profiles/visual_assets/`（避免触发 `data/` 只读门禁），
  支持通过参数或 `CDM_UNS_VISUAL_ASSETS_DIR` 覆盖。
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import struct
from typing import Any

CATALOG_SCHEMA_VERSION = "cdm-uns-visual-catalog/v1"
ASSET_SCHEMA_VERSION = "cdm-uns-visual-asset/v1"
BINDING_SCHEMA_VERSION = "cdm-uns-visual-binding/v1"
VIEW_SCHEMA_VERSION = "cdm-uns-visual-view/v1"
BOUNDARY_TEXT = "3D 视图状态为基于账本快照的派生展示，不构成制造事实或质量裁定"

ALLOWED_STATIC_FILES: dict[str, str] = {
    "model.glb": "model/gltf-binary",
    "asset-manifest.json": "application/json; charset=utf-8",
    "bindings.json": "application/json; charset=utf-8",
}

ALLOWED_TARGET_KINDS = frozenset(
    {"productInstance", "operation", "workPoint", "materialSlot", "static"}
)

SNAPSHOT_FACT_FIELDS = (
    "productSnId",
    "product",
    "workOrder",
    "process",
    "executions",
    "materialConsumptions",
    "parameters",
    "inspections",
    "qualityReleases",
    "asBuiltRelations",
    "canonicalRelations",
)

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_VISUAL_ASSETS_DIR = _REPO_ROOT / "profiles" / "visual_assets"


class VisualizationError(Exception):
    """可视化资产校验、解析或查询错误。"""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        details: Any = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def resolve_visual_assets_dir(
    *,
    assets_dir: str | Path | None = None,
    runtime_dir: str | Path | None = None,
) -> Path:
    """按优先级解析 3D 资产根目录：显式参数 → 环境变量 → runtime_dir → profiles/visual_assets。"""
    if assets_dir is not None:
        return Path(assets_dir).resolve()
    env_dir = os.environ.get("CDM_UNS_VISUAL_ASSETS_DIR", "").strip()
    if env_dir:
        return Path(env_dir).resolve()
    if runtime_dir is not None:
        candidate = Path(runtime_dir) / "visual_assets"
        if candidate.is_dir():
            return candidate.resolve()
    return DEFAULT_VISUAL_ASSETS_DIR.resolve()


def _validate_safe_segment(value: str, label: str) -> str:
    text = str(value or "").strip()
    if not text or not _SAFE_ID_RE.match(text) or ".." in text:
        raise VisualizationError(
            400,
            "VISUAL_ASSET_BAD_REQUEST",
            f"非法的{label}标识：{value!r}",
        )
    return text


def _safe_child_path(root: Path, rel_path: str, *, code: str = "VISUAL_ASSET_INVALID") -> Path:
    if not isinstance(rel_path, str) or not rel_path.strip():
        raise VisualizationError(422, code, "资产清单文件路径不能为空")
    raw = rel_path.strip()
    if raw.startswith(("/", "\\")) or ":" in raw or "\\" in raw:
        raise VisualizationError(422, code, f"资产文件路径必须为安全的相对路径：{raw!r}")
    parts = Path(raw).parts
    if any(p in ("..", ".") for p in parts):
        raise VisualizationError(422, code, f"资产文件路径禁止包含目录跳转：{raw!r}")
    root_resolved = root.resolve()
    target = (root_resolved / raw).resolve()
    try:
        target.relative_to(root_resolved)
    except ValueError as exc:
        raise VisualizationError(422, code, f"资产文件路径越出目录边界：{raw!r}") from exc
    return target


def _make_box_geometry(
    cx: float, cy: float, cz: float, sx: float, sy: float, sz: float
) -> tuple[list[tuple[float, float, float]], list[tuple[int, int, int]]]:
    hx, hy, hz = sx / 2.0, sy / 2.0, sz / 2.0
    verts = [
        (cx - hx, cy - hy, cz - hz),
        (cx + hx, cy - hy, cz - hz),
        (cx + hx, cy + hy, cz - hz),
        (cx - hx, cy + hy, cz - hz),
        (cx - hx, cy - hy, cz + hz),
        (cx + hx, cy - hy, cz + hz),
        (cx + hx, cy + hy, cz + hz),
        (cx - hx, cy + hy, cz + hz),
    ]
    tris = [
        (0, 2, 1), (0, 3, 2),  # back
        (4, 5, 6), (4, 6, 7),  # front
        (0, 1, 5), (0, 5, 4),  # bottom
        (2, 3, 7), (2, 7, 6),  # top
        (0, 4, 7), (0, 7, 3),  # left
        (1, 2, 6), (1, 6, 5),  # right
    ]
    return verts, tris


def build_illustrative_workstation_glb() -> bytes:
    """用纯 Python 标准库生成确定性的二进制 glTF 2.0（.glb）示意工位模型。

    明确包含 4 个空间位置错开的节点：
    - Product_Assembly
    - WorkPoint_Tightening
    - WorkPoint_HeliumLeak
    - MaterialSlot_Housing
    """
    node_specs: list[tuple[str, tuple[float, float, float], tuple[float, float, float], list[float]]] = [
        ("Product_Assembly", (0.0, 0.55, 0.0), (0.9, 0.55, 0.65), [0.48, 0.56, 0.64, 1.0]),
        ("WorkPoint_Tightening", (0.35, 0.92, 0.22), (0.28, 0.28, 0.28), [0.22, 0.62, 0.85, 1.0]),
        ("WorkPoint_HeliumLeak", (-0.36, 0.92, 0.22), (0.28, 0.28, 0.28), [0.22, 0.72, 0.62, 1.0]),
        ("MaterialSlot_Housing", (0.0, 0.16, 0.0), (1.15, 0.22, 0.82), [0.34, 0.42, 0.50, 1.0]),
    ]

    bin_chunks = bytearray()
    buffer_views: list[dict[str, Any]] = []
    accessors: list[dict[str, Any]] = []
    meshes: list[dict[str, Any]] = []
    materials: list[dict[str, Any]] = []
    nodes: list[dict[str, Any]] = []

    def _pad4(buf: bytearray) -> None:
        while len(buf) % 4 != 0:
            buf.append(0)

    for idx, (name, center, size, color) in enumerate(node_specs):
        verts, tris = _make_box_geometry(center[0], center[1], center[2], size[0], size[1], size[2])
        _pad4(bin_chunks)
        pos_offset = len(bin_chunks)
        min_xyz = [min(v[i] for v in verts) for i in range(3)]
        max_xyz = [max(v[i] for v in verts) for i in range(3)]
        for vx, vy, vz in verts:
            bin_chunks.extend(struct.pack("<fff", vx, vy, vz))
        pos_len = len(bin_chunks) - pos_offset
        buffer_views.append(
            {"buffer": 0, "byteOffset": pos_offset, "byteLength": pos_len, "target": 34962}
        )
        pos_accessor_idx = len(accessors)
        accessors.append(
            {
                "bufferView": len(buffer_views) - 1,
                "componentType": 5126,  # FLOAT
                "count": len(verts),
                "type": "VEC3",
                "min": [round(x, 6) for x in min_xyz],
                "max": [round(x, 6) for x in max_xyz],
            }
        )

        _pad4(bin_chunks)
        idx_offset = len(bin_chunks)
        for a, b, c in tris:
            bin_chunks.extend(struct.pack("<HHH", a, b, c))
        idx_len = len(bin_chunks) - idx_offset
        _pad4(bin_chunks)
        buffer_views.append(
            {"buffer": 0, "byteOffset": idx_offset, "byteLength": idx_len, "target": 34963}
        )
        idx_accessor_idx = len(accessors)
        accessors.append(
            {
                "bufferView": len(buffer_views) - 1,
                "componentType": 5123,  # UNSIGNED_SHORT
                "count": len(tris) * 3,
                "type": "SCALAR",
                "min": [0],
                "max": [len(verts) - 1],
            }
        )

        materials.append(
            {
                "name": f"Mat_{name}",
                "pbrMetallicRoughness": {
                    "baseColorFactor": color,
                    "metallicFactor": 0.15,
                    "roughnessFactor": 0.65,
                },
            }
        )
        meshes.append(
            {
                "name": name,
                "primitives": [
                    {
                        "attributes": {"POSITION": pos_accessor_idx},
                        "indices": idx_accessor_idx,
                        "material": idx,
                    }
                ],
            }
        )
        nodes.append({"name": name, "mesh": idx})

    gltf_doc = {
        "asset": {
            "version": "2.0",
            "generator": "CDM_UNS illustrative GLB generator v1",
            "copyright": "Illustrative geometry only; not authoritative CAD.",
        },
        "scene": 0,
        "scenes": [{"name": "WorkstationScene", "nodes": list(range(len(nodes)))}],
        "nodes": nodes,
        "meshes": meshes,
        "materials": materials,
        "accessors": accessors,
        "bufferViews": buffer_views,
        "buffers": [{"byteLength": len(bin_chunks)}],
    }
    json_bytes = json.dumps(gltf_doc, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    while len(json_bytes) % 4 != 0:
        json_bytes += b" "

    total_len = 12 + 8 + len(json_bytes) + 8 + len(bin_chunks)
    header = struct.pack("<III", 0x46546C67, 2, total_len)  # 'glTF', version 2
    json_chunk = struct.pack("<II", len(json_bytes), 0x4E4F534A) + json_bytes  # 'JSON'
    bin_chunk = struct.pack("<II", len(bin_chunks), 0x004E4942) + bytes(bin_chunks)  # 'BIN\0'
    return header + json_chunk + bin_chunk


def parse_glb_structure(data: bytes) -> dict[str, Any]:
    """解析二进制 glTF 2.0 结构并校验魔数、版本、chunk 边界与节点列表。"""
    if len(data) < 20:
        raise VisualizationError(422, "VISUAL_ASSET_INVALID", "GLB 文件过短，不是有效的二进制 glTF 2.0")
    magic, version, total_length = struct.unpack_from("<III", data, 0)
    if magic != 0x46546C67:
        raise VisualizationError(422, "VISUAL_ASSET_INVALID", "GLB 魔数无效，仅支持二进制 glTF 2.0")
    if version != 2:
        raise VisualizationError(422, "VISUAL_ASSET_INVALID", f"不支持的 glTF 版本：{version}")
    if total_length != len(data):
        raise VisualizationError(422, "VISUAL_ASSET_INVALID", "GLB 文件声明长度与实际字节数不一致")

    offset = 12
    gltf_json: dict[str, Any] | None = None
    has_bin = False
    while offset < len(data):
        if offset + 8 > len(data):
            raise VisualizationError(422, "VISUAL_ASSET_INVALID", "GLB chunk 头部越界")
        chunk_len, chunk_type = struct.unpack_from("<II", data, offset)
        offset += 8
        if offset + chunk_len > len(data):
            raise VisualizationError(422, "VISUAL_ASSET_INVALID", "GLB chunk 内容越界")
        chunk_bytes = data[offset : offset + chunk_len]
        offset += chunk_len
        if chunk_type == 0x4E4F534A:  # JSON
            try:
                parsed = json.loads(chunk_bytes.decode("utf-8"))
            except Exception as exc:  # noqa: BLE001
                raise VisualizationError(422, "VISUAL_ASSET_INVALID", f"GLB JSON chunk 解析失败：{exc}") from exc
            if not isinstance(parsed, dict):
                raise VisualizationError(422, "VISUAL_ASSET_INVALID", "GLB JSON 根节点必须为对象")
            gltf_json = parsed
        elif chunk_type == 0x004E4942:  # BIN
            has_bin = True

    if gltf_json is None:
        raise VisualizationError(422, "VISUAL_ASSET_INVALID", "GLB 缺少 JSON chunk")
    nodes = gltf_json.get("nodes") or []
    if not isinstance(nodes, list):
        raise VisualizationError(422, "VISUAL_ASSET_INVALID", "GLB nodes 必须为数组")
    node_names: list[str] = []
    duplicate_names: set[str] = set()
    seen: set[str] = set()
    for node in nodes:
        if isinstance(node, dict) and node.get("name"):
            nm = str(node["name"])
            if nm in seen:
                duplicate_names.add(nm)
            seen.add(nm)
            node_names.append(nm)
    return {
        "gltfVersion": version,
        "hasBinChunk": has_bin,
        "nodeNames": node_names,
        "duplicateNodeNames": sorted(duplicate_names),
        "meshCount": len(gltf_json.get("meshes") or []),
    }


def _read_json(path: Path, *, code: str) -> dict[str, Any]:
    if not path.is_file():
        raise VisualizationError(422, code, f"缺少必要清单文件：{path.name}")
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise VisualizationError(422, code, f"清单 JSON 解析失败（{path.name}）：{exc}") from exc
    if not isinstance(doc, dict):
        raise VisualizationError(422, code, f"清单文件根节点必须为对象：{path.name}")
    return doc


def validate_catalog(assets_dir: Path) -> dict[str, Any]:
    catalog_path = assets_dir / "catalog.json"
    doc = _read_json(catalog_path, code="VISUAL_CATALOG_INVALID")
    if doc.get("schemaVersion") != CATALOG_SCHEMA_VERSION:
        raise VisualizationError(
            422,
            "VISUAL_CATALOG_INVALID",
            f"资产目录版本不匹配，期望 {CATALOG_SCHEMA_VERSION}",
        )
    assets = doc.get("assets")
    if not isinstance(assets, list):
        raise VisualizationError(422, "VISUAL_CATALOG_INVALID", "catalog.json 缺少有效的 assets 数组")
    for entry in assets:
        if not isinstance(entry, dict):
            raise VisualizationError(422, "VISUAL_CATALOG_INVALID", "catalog.json 条目必须为对象")
        _validate_safe_segment(str(entry.get("assetId") or ""), "assetId")
        _validate_safe_segment(str(entry.get("assetVersion") or ""), "assetVersion")
        if not isinstance(entry.get("active"), bool):
            raise VisualizationError(422, "VISUAL_CATALOG_INVALID", "catalog.json 条目缺少布尔字段 active")
        applies_to = entry.get("appliesTo")
        if not isinstance(applies_to, dict):
            raise VisualizationError(422, "VISUAL_CATALOG_INVALID", "catalog.json 条目缺少 appliesTo 对象")
    return doc


def validate_asset_bundle(
    assets_dir: Path,
    asset_id: str,
    asset_version: str,
) -> dict[str, Any]:
    safe_id = _validate_safe_segment(asset_id, "assetId")
    safe_ver = _validate_safe_segment(asset_version, "assetVersion")
    bundle_dir = _safe_child_path(assets_dir, f"{safe_id}/{safe_ver}", code="VISUAL_ASSET_INVALID")
    if not bundle_dir.is_dir():
        raise VisualizationError(404, "VISUAL_ASSET_NOT_FOUND", f"未找到模型资产目录：{safe_id}/{safe_ver}")

    manifest_path = bundle_dir / "asset-manifest.json"
    manifest = _read_json(manifest_path, code="VISUAL_ASSET_INVALID")
    required_manifest = (
        "schemaVersion",
        "assetId",
        "assetVersion",
        "format",
        "modelFile",
        "modelSha256",
        "bindingsFile",
        "bindingsSha256",
    )
    missing = [k for k in required_manifest if not manifest.get(k)]
    if missing:
        raise VisualizationError(422, "VISUAL_ASSET_INVALID", f"资产清单缺少必填字段：{', '.join(missing)}")
    if manifest["schemaVersion"] != ASSET_SCHEMA_VERSION:
        raise VisualizationError(422, "VISUAL_ASSET_INVALID", f"资产清单 schemaVersion 必须为 {ASSET_SCHEMA_VERSION}")
    if manifest["assetId"] != safe_id or manifest["assetVersion"] != safe_ver:
        raise VisualizationError(422, "VISUAL_ASSET_INVALID", "资产清单中的 assetId / assetVersion 与目录不一致")
    if manifest["format"] != "glb":
        raise VisualizationError(422, "VISUAL_ASSET_INVALID", f"首版仅支持 glb 格式，收到：{manifest['format']}")

    model_path = _safe_child_path(bundle_dir, str(manifest["modelFile"]))
    bindings_path = _safe_child_path(bundle_dir, str(manifest["bindingsFile"]))
    if not model_path.is_file():
        raise VisualizationError(422, "VISUAL_ASSET_INVALID", f"缺少模型文件：{manifest['modelFile']}")
    if not bindings_path.is_file():
        raise VisualizationError(422, "VISUAL_ASSET_INVALID", f"缺少绑定文件：{manifest['bindingsFile']}")

    expected_model_sha = str(manifest["modelSha256"])
    expected_bindings_sha = str(manifest["bindingsSha256"])
    if not _SHA256_RE.match(expected_model_sha) or not _SHA256_RE.match(expected_bindings_sha):
        raise VisualizationError(422, "VISUAL_ASSET_INVALID", "资产清单中的 SHA-256 格式无效")

    model_bytes = model_path.read_bytes()
    actual_model_sha = sha256_bytes(model_bytes)
    if actual_model_sha != expected_model_sha:
        raise VisualizationError(422, "VISUAL_ASSET_INVALID", "model.glb SHA-256 与资产清单不一致")

    bindings_bytes = bindings_path.read_bytes()
    actual_bindings_sha = sha256_bytes(bindings_bytes)
    if actual_bindings_sha != expected_bindings_sha:
        raise VisualizationError(422, "VISUAL_ASSET_INVALID", "bindings.json SHA-256 与资产清单不一致")

    glb_info = parse_glb_structure(model_bytes)
    try:
        bindings = json.loads(bindings_bytes.decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise VisualizationError(422, "VISUAL_ASSET_INVALID", f"bindings.json 解析失败：{exc}") from exc
    if not isinstance(bindings, dict) or bindings.get("schemaVersion") != BINDING_SCHEMA_VERSION:
        raise VisualizationError(422, "VISUAL_ASSET_INVALID", f"绑定清单 schemaVersion 必须为 {BINDING_SCHEMA_VERSION}")
    if not bindings.get("bindingId"):
        raise VisualizationError(422, "VISUAL_ASSET_INVALID", "绑定清单缺少 bindingId")
    if bindings.get("assetId") != safe_id or bindings.get("assetVersion") != safe_ver:
        raise VisualizationError(422, "VISUAL_ASSET_INVALID", "绑定清单中的 assetId / assetVersion 与资产清单不一致")

    cameras = bindings.get("cameras") or []
    if not isinstance(cameras, list):
        raise VisualizationError(422, "VISUAL_ASSET_INVALID", "bindings.json cameras 必须为数组")
    camera_presets = {str(c["preset"]) for c in cameras if isinstance(c, dict) and c.get("preset")}

    nodes = bindings.get("nodes")
    if not isinstance(nodes, list) or not nodes:
        raise VisualizationError(422, "VISUAL_ASSET_INVALID", "bindings.json nodes 必须为非空数组")

    glb_node_set = set(glb_info["nodeNames"])
    dup_glb_nodes = set(glb_info["duplicateNodeNames"])
    seen_bindings: set[str] = set()
    for node in nodes:
        if not isinstance(node, dict) or not node.get("nodeName") or not node.get("displayName"):
            raise VisualizationError(422, "VISUAL_ASSET_INVALID", "绑定节点缺少 nodeName 或 displayName")
        nm = str(node["nodeName"])
        if nm in seen_bindings:
            raise VisualizationError(422, "VISUAL_ASSET_INVALID", f"绑定清单存在重复 nodeName：{nm}")
        seen_bindings.add(nm)
        if nm not in glb_node_set:
            raise VisualizationError(422, "VISUAL_ASSET_INVALID", f"绑定节点在 GLB 模型中不存在：{nm}")
        if nm in dup_glb_nodes:
            raise VisualizationError(422, "VISUAL_ASSET_INVALID", f"GLB 模型中存在重复节点名：{nm}")
        target = node.get("target")
        if not isinstance(target, dict) or target.get("kind") not in ALLOWED_TARGET_KINDS:
            raise VisualizationError(422, "VISUAL_ASSET_INVALID", f"绑定节点 target.kind 无效：{nm}")
        t_kind = target["kind"]
        if t_kind == "workPoint" and not target.get("workPointCode"):
            raise VisualizationError(422, "VISUAL_ASSET_INVALID", f"workPoint 绑定缺少 workPointCode：{nm}")
        if t_kind == "operation" and not (target.get("operationDefId") or target.get("operationCode")):
            raise VisualizationError(422, "VISUAL_ASSET_INVALID", f"operation 绑定缺少 operationDefId 或 operationCode：{nm}")
        cam_preset = node.get("cameraPreset")
        if cam_preset and cam_preset not in camera_presets:
            raise VisualizationError(422, "VISUAL_ASSET_INVALID", f"绑定节点引用了未知相机预设：{cam_preset}")

    return {
        "assetId": safe_id,
        "assetVersion": safe_ver,
        "bundleDir": bundle_dir,
        "manifestPath": manifest_path,
        "bindingsPath": bindings_path,
        "modelPath": model_path,
        "manifest": manifest,
        "bindings": bindings,
        "glbInfo": glb_info,
        "modelSha256": actual_model_sha,
        "bindingsSha256": actual_bindings_sha,
    }


def list_visual_catalog(*, assets_dir: Path) -> dict[str, Any]:
    """返回可用资产目录及逐项健康校验状态（单个损坏资产不阻断列表）。"""
    catalog = validate_catalog(assets_dir)
    warnings: list[dict[str, Any]] = []
    items: list[dict[str, Any]] = []
    for entry in catalog["assets"]:
        a_id = str(entry["assetId"])
        a_ver = str(entry["assetVersion"])
        valid = True
        error_msg = None
        title = a_id
        model_sha = None
        bindings_sha = None
        node_count = 0
        try:
            validated = validate_asset_bundle(assets_dir, a_id, a_ver)
            title = str(validated["manifest"].get("title") or a_id)
            model_sha = validated["modelSha256"]
            bindings_sha = validated["bindingsSha256"]
            node_count = len(validated["bindings"].get("nodes") or [])
        except VisualizationError as exc:
            valid = False
            error_msg = exc.message
            warnings.append(
                {
                    "assetId": a_id,
                    "assetVersion": a_ver,
                    "errorCode": exc.code,
                    "message": exc.message,
                }
            )
        items.append(
            {
                "assetId": a_id,
                "assetVersion": a_ver,
                "title": title,
                "active": entry["active"],
                "appliesTo": entry["appliesTo"],
                "valid": valid,
                "error": error_msg,
                "modelSha256": model_sha,
                "bindingsSha256": bindings_sha,
                "nodeCount": node_count,
                "manifestUrl": f"/api/v1/visualization/assets/{a_id}/{a_ver}/asset-manifest.json",
                "bindingUrl": f"/api/v1/visualization/assets/{a_id}/{a_ver}/bindings.json",
                "modelUrl": f"/api/v1/visualization/assets/{a_id}/{a_ver}/model.glb",
            }
        )
    return {
        "schemaVersion": CATALOG_SCHEMA_VERSION,
        "readonly": True,
        "assets": items,
        "warnings": warnings,
        "boundary": BOUNDARY_TEXT,
    }


def compute_source_snapshot_sha256(trace_payload: dict[str, Any]) -> str:
    """按 v0.4 §8.1 对 11 个规范事实字段计算稳定哈希，严格排除 generatedAt。"""
    canonical_subset = {field: trace_payload.get(field) for field in SNAPSHOT_FACT_FIELDS}
    raw = json.dumps(
        canonical_subset,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")
    return sha256_bytes(raw)


def _match_wp_codes(target: dict[str, Any]) -> set[str]:
    codes: set[str] = set()
    if target.get("workPointCode"):
        codes.add(str(target["workPointCode"]))
    for alias in target.get("workPointCodeAliases") or []:
        if alias:
            codes.add(str(alias))
    return codes


def derive_node_status(
    *,
    target_kind: str,
    parameters: list[dict[str, Any]],
    inspections: list[dict[str, Any]],
    consumptions: list[dict[str, Any]],
    open_ncrs: list[dict[str, Any]],
) -> str:
    """严格按 v0.4 §6 派生展示状态：failed > pass > no_data > neutral。"""
    if target_kind == "static":
        return "neutral"

    has_fail = False
    has_evidence = False

    if open_ncrs:
        has_fail = True
    for p in parameters:
        obj = p.get("object") or p
        has_evidence = True
        if str(obj.get("resultCode") or "").upper() == "FAIL":
            has_fail = True
    for insp in inspections:
        obj = insp.get("object") or insp
        has_evidence = True
        res = str(obj.get("inspectionResult") or "").upper()
        if res in {"FAIL", "REJECT", "REJECTED", "NG"}:
            has_fail = True
    if has_fail:
        return "failed"
    if has_evidence:
        return "pass"
    if consumptions:
        return "no_data"
    return "no_data"


def _read_product_nonconformances(service: Any, product_sn_id: str) -> list[dict[str, Any]]:
    """只读查询该产品 SN 关联的不合格品记录。"""
    try:
        rows = service._current_objects("Nonconformance")
    except Exception:  # noqa: BLE001
        return []
    matched: list[dict[str, Any]] = []
    for obj in rows:
        sn_ref = obj.get("productSnRef") or {}
        if str(sn_ref.get("id") or obj.get("productSnId") or "") == product_sn_id:
            matched.append(obj)
    return matched


def _select_catalog_asset(
    catalog: dict[str, Any],
    *,
    asset_id: str | None,
    scenario_id: str,
    product_code: str,
) -> dict[str, Any]:
    assets = catalog["assets"]
    if asset_id:
        safe_id = _validate_safe_segment(asset_id, "assetId")
        matches = [a for a in assets if a["assetId"] == safe_id and a["active"]]
        if not matches:
            matches = [a for a in assets if a["assetId"] == safe_id]
        if not matches:
            raise VisualizationError(404, "VISUAL_ASSET_NOT_FOUND", f"未找到指定模型资产：{safe_id}")
        if len(matches) > 1:
            raise VisualizationError(409, "VISUAL_ASSET_AMBIGUOUS", f"存在多个同 ID 模型资产版本：{safe_id}")
        return matches[0]

    matches = []
    for a in assets:
        if not a.get("active"):
            continue
        applies = a.get("appliesTo") or {}
        sc_ids = {str(x) for x in (applies.get("scenarioIds") or [])}
        p_codes = {str(x) for x in (applies.get("productCodes") or [])}
        sc_ok = bool(scenario_id and scenario_id in sc_ids)
        pc_ok = bool(product_code and product_code in p_codes)
        if pc_ok or sc_ok:
            matches.append(a)
    if not matches:
        raise VisualizationError(
            404,
            "VISUAL_ASSET_NOT_FOUND",
            f"未找到适用于场景 {scenario_id or '-'} / 产品 {product_code or '-'} 的激活 3D 资产",
        )
    if len(matches) > 1:
        raise VisualizationError(
            409,
            "VISUAL_ASSET_AMBIGUOUS",
            "当前产品匹配到多个激活 3D 资产，请显式指定 assetId",
            details=[f"{m['assetId']}@{m['assetVersion']}" for m in matches],
        )
    return matches[0]


def build_product_visual_view(
    service: Any,
    product_sn_id: str,
    *,
    asset_id: str | None = None,
    assets_dir: str | Path | None = None,
) -> dict[str, Any]:
    """构建单件产品只读 3D 履历视图模型（cdm-uns-visual-view/v1）。"""
    from control_plane.closed_loop import ClosedLoopService

    resolved_dir = resolve_visual_assets_dir(
        assets_dir=assets_dir,
        runtime_dir=getattr(service, "runtime_dir", None),
    )
    loop = ClosedLoopService(service)
    try:
        trace = loop.product_history(product_sn_id)
    except KeyError as exc:
        raise VisualizationError(404, "PRODUCT_NOT_FOUND", f"产品单件不存在：{product_sn_id}") from exc
    finally:
        loop.close()

    product_obj = ((trace.get("product") or {}).get("object")) or {}
    wo_obj = (((trace.get("workOrder") or {}).get("snapshot") or {}).get("object")) or {}
    product_code = str(wo_obj.get("productCode") or product_obj.get("productCode") or "")
    scenario_id = str((getattr(service, "scenario", None) or {}).get("scenarioId") or "")

    catalog = validate_catalog(resolved_dir)
    selected = _select_catalog_asset(
        catalog,
        asset_id=asset_id,
        scenario_id=scenario_id,
        product_code=product_code,
    )
    validated = validate_asset_bundle(
        resolved_dir,
        str(selected["assetId"]),
        str(selected["assetVersion"]),
    )

    snapshot_sha = compute_source_snapshot_sha256(trace)
    executions = list(trace.get("executions") or [])
    parameters = list(trace.get("parameters") or [])
    inspections = list(trace.get("inspections") or [])
    consumptions = list(trace.get("materialConsumptions") or [])
    ncrs = _read_product_nonconformances(service, product_sn_id)

    param_by_id = {str((p.get("object") or {}).get("id") or p.get("id") or ""): p for p in parameters}

    def _param_wp(param_fact: dict[str, Any]) -> str:
        obj = param_fact.get("object") or {}
        return str(obj.get("workPointCode") or "")

    def _ncr_matches_wp(ncr_obj: dict[str, Any], wp_codes: set[str]) -> bool:
        if not wp_codes:
            return False
        if str(ncr_obj.get("workPointCode") or "") in wp_codes:
            return True
        trigger_id = str((ncr_obj.get("triggerRef") or {}).get("id") or "")
        if trigger_id and trigger_id in param_by_id:
            return _param_wp(param_by_id[trigger_id]) in wp_codes
        return False

    summary = {"totalNodes": 0, "pass": 0, "failed": 0, "no_data": 0, "neutral": 0}
    nodes_out: list[dict[str, Any]] = []
    for bind_node in validated["bindings"]["nodes"]:
        target = bind_node["target"]
        t_kind = str(target["kind"])
        wp_codes = _match_wp_codes(target)

        if t_kind == "static":
            m_execs, m_params, m_insps, m_cons, m_ncrs = [], [], [], [], []
        elif t_kind == "productInstance":
            m_execs, m_params, m_insps, m_cons, m_ncrs = executions, parameters, inspections, consumptions, ncrs
        elif t_kind == "operation":
            op_id = str(target.get("operationDefId") or "")
            op_code = str(target.get("operationCode") or "")
            m_execs = [
                e for e in executions
                if (op_id and str((e.get("object") or {}).get("operationDefRef", {}).get("id") or "") == op_id)
                or (op_code and str((e.get("object") or {}).get("operationCode") or "") == op_code)
            ]
            exec_ids = {str(e.get("id") or "") for e in m_execs}
            m_params = [
                p for p in parameters
                if str(((p.get("object") or {}).get("executionRef") or {}).get("id") or "") in exec_ids
            ]
            m_insps = [
                i for i in inspections
                if str(((i.get("object") or {}).get("executionRef") or {}).get("id") or "") in exec_ids
            ]
            m_cons = []
            m_ncrs = [
                n for n in ncrs
                if str((n.get("triggerRef") or {}).get("id") or "") in {str(p.get("id") or "") for p in m_params}
            ]
        elif t_kind == "workPoint":
            m_execs = [e for e in executions if str((e.get("object") or {}).get("workPointCode") or "") in wp_codes]
            m_params = [p for p in parameters if _param_wp(p) in wp_codes]
            exec_ids = {str(e.get("id") or "") for e in m_execs}
            m_insps = [
                i for i in inspections
                if str((i.get("object") or {}).get("workPointCode") or "") in wp_codes
                or str(((i.get("object") or {}).get("executionRef") or {}).get("id") or "") in exec_ids
            ]
            m_cons = [
                c for c in consumptions
                if str((c.get("businessRecord") or {}).get("workPointCode") or "") in wp_codes
            ]
            m_ncrs = [n for n in ncrs if _ncr_matches_wp(n, wp_codes)]
        else:  # materialSlot
            m_execs = []
            m_params = []
            m_insps = []
            if wp_codes:
                m_cons = [
                    c for c in consumptions
                    if str((c.get("businessRecord") or {}).get("workPointCode") or "") in wp_codes
                ]
            else:
                m_cons = list(consumptions)
            m_ncrs = []

        open_ncrs = [n for n in m_ncrs if str(n.get("ncrStatus") or "").upper() != "CLOSED"]
        status = derive_node_status(
            target_kind=t_kind,
            parameters=m_params,
            inspections=m_insps,
            consumptions=m_cons,
            open_ncrs=open_ncrs,
        )
        summary["totalNodes"] += 1
        summary[status] += 1

        nodes_out.append(
            {
                "nodeName": bind_node["nodeName"],
                "displayName": bind_node["displayName"],
                "target": target,
                "status": status,
                "lotImpactFlag": False,
                "cameraPreset": bind_node.get("cameraPreset") or "overview",
                "refs": {
                    "operationExecutionIds": [str(e.get("id")) for e in m_execs if e.get("id")],
                    "parameterRecordIds": [str(p.get("id")) for p in m_params if p.get("id")],
                    "inspectionRecordIds": [str(i.get("id")) for i in m_insps if i.get("id")],
                    "materialConsumptionIds": [str(c.get("id")) for c in m_cons if c.get("id")],
                    "nonconformanceIds": [str(n.get("id")) for n in m_ncrs if n.get("id")],
                },
                "factsPreview": {
                    "parameters": [
                        {
                            "id": str(p.get("id") or ""),
                            "pointId": str((p.get("object") or {}).get("pointId") or ""),
                            "measuredValue": (p.get("object") or {}).get("measuredValue"),
                            "engineeringUnit": (p.get("object") or {}).get("engineeringUnit"),
                            "resultCode": (p.get("object") or {}).get("resultCode"),
                            "occurredAt": (p.get("object") or {}).get("occurredAt"),
                        }
                        for p in m_params
                    ],
                    "inspections": [
                        {
                            "id": str(i.get("id") or ""),
                            "inspectionType": (i.get("object") or {}).get("inspectionType"),
                            "inspectionResult": (i.get("object") or {}).get("inspectionResult"),
                            "summaryNote": (i.get("object") or {}).get("summaryNote"),
                        }
                        for i in m_insps
                    ],
                    "nonconformances": [
                        {
                            "id": str(n.get("id") or ""),
                            "ncrStatus": n.get("ncrStatus"),
                            "severity": n.get("severity"),
                            "disposition": n.get("disposition"),
                        }
                        for n in m_ncrs
                    ],
                    "materialConsumptions": [
                        {
                            "id": str(c.get("id") or ""),
                            "materialLotId": (c.get("businessRecord") or {}).get("materialLotId"),
                            "consumedQuantity": (c.get("businessRecord") or {}).get("consumedQuantity"),
                            "unitOfMeasure": (c.get("businessRecord") or {}).get("unitOfMeasure"),
                        }
                        for c in m_cons
                    ],
                },
            }
        )

    a_id = validated["assetId"]
    a_ver = validated["assetVersion"]
    return {
        "schemaVersion": VIEW_SCHEMA_VERSION,
        "productSnId": product_sn_id,
        "productCode": product_code,
        "workOrderCode": wo_obj.get("workOrderCode"),
        "generatedAt": _utc_now(),
        "sourceSnapshotSha256": snapshot_sha,
        "asset": {
            "assetId": a_id,
            "assetVersion": a_ver,
            "title": validated["manifest"].get("title") or a_id,
            "manifestUrl": f"/api/v1/visualization/assets/{a_id}/{a_ver}/asset-manifest.json",
            "bindingUrl": f"/api/v1/visualization/assets/{a_id}/{a_ver}/bindings.json",
            "modelUrl": f"/api/v1/visualization/assets/{a_id}/{a_ver}/model.glb",
            "modelSha256": validated["modelSha256"],
            "bindingsSha256": validated["bindingsSha256"],
            "illustrativeNote": (validated["manifest"].get("source") or {}).get("licenseNote")
            or "项目自制示意模型，仅用于只读可视化，不代表真实 CAD 几何",
        },
        "cameras": validated["bindings"].get("cameras") or [],
        "summary": summary,
        "nodes": nodes_out,
        "warnings": [],
        "boundary": BOUNDARY_TEXT,
    }


def resolve_static_asset_file(
    *,
    assets_dir: Path,
    asset_id: str,
    asset_version: str,
    file_name: str,
) -> tuple[Path, str, str]:
    """校验静态资产白名单与路径边界，返回 (文件绝对路径, Content-Type, ETag)。"""
    safe_id = _validate_safe_segment(asset_id, "assetId")
    safe_ver = _validate_safe_segment(asset_version, "assetVersion")
    clean_name = str(file_name or "").strip()
    if clean_name not in ALLOWED_STATIC_FILES:
        raise VisualizationError(
            400,
            "VISUAL_ASSET_BAD_REQUEST",
            f"不允许访问非白名单资产文件：{clean_name!r}",
        )
    bundle_dir = _safe_child_path(assets_dir, f"{safe_id}/{safe_ver}", code="VISUAL_ASSET_BAD_REQUEST")
    file_path = _safe_child_path(bundle_dir, clean_name, code="VISUAL_ASSET_BAD_REQUEST")
    if not file_path.is_file():
        raise VisualizationError(404, "VISUAL_ASSET_NOT_FOUND", f"资产文件不存在：{safe_id}/{safe_ver}/{clean_name}")
    etag = f'"{sha256_file(file_path)}"'
    return file_path, ALLOWED_STATIC_FILES[clean_name], etag


def write_default_illustrative_assets(target_dir: Path | None = None) -> dict[str, Any]:
    """生成并落盘默认示意资产至 profiles/visual_assets/（确定性输出）。"""
    out_root = Path(target_dir) if target_dir is not None else DEFAULT_VISUAL_ASSETS_DIR
    asset_id = "pilot-tightening-helium-workstation"
    asset_version = "1.0.0"
    bundle_dir = out_root / asset_id / asset_version
    bundle_dir.mkdir(parents=True, exist_ok=True)

    model_bytes = build_illustrative_workstation_glb()
    model_sha = sha256_bytes(model_bytes)
    (bundle_dir / "model.glb").write_bytes(model_bytes)

    bindings_doc = {
        "schemaVersion": BINDING_SCHEMA_VERSION,
        "bindingId": "pilot-tightening-helium-bindings",
        "assetId": asset_id,
        "assetVersion": asset_version,
        "nodes": [
            {
                "nodeName": "Product_Assembly",
                "displayName": "产品总成",
                "target": {"kind": "productInstance"},
                "cameraPreset": "overview",
            },
            {
                "nodeName": "WorkPoint_Tightening",
                "displayName": "拧紧作业点",
                "target": {
                    "kind": "workPoint",
                    "workPointCode": "WP-FLANGE-BOLT-01",
                    "workPointCodeAliases": ["WP-TIGHTEN-01"],
                },
                "cameraPreset": "tightening_closeup",
            },
            {
                "nodeName": "WorkPoint_HeliumLeak",
                "displayName": "氦检漏作业点",
                "target": {
                    "kind": "workPoint",
                    "workPointCode": "WP-SEAL-PORT-01",
                    "workPointCodeAliases": ["WP-HELIUM-LEAK-01"],
                },
                "cameraPreset": "leak_closeup",
            },
            {
                "nodeName": "MaterialSlot_Housing",
                "displayName": "壳体物料槽位",
                "target": {
                    "kind": "materialSlot",
                    "workPointCode": "WP-FLANGE-BOLT-01",
                    "workPointCodeAliases": ["WP-TIGHTEN-01"],
                },
                "cameraPreset": "overview",
            },
        ],
        "cameras": [
            {
                "preset": "overview",
                "position": [0.0, 1.5, 2.5],
                "target": [0.0, 0.55, 0.0],
                "projection": "perspective",
            },
            {
                "preset": "tightening_closeup",
                "position": [0.95, 1.25, 1.35],
                "target": [0.35, 0.92, 0.22],
                "projection": "perspective",
            },
            {
                "preset": "leak_closeup",
                "position": [-0.95, 1.25, 1.35],
                "target": [-0.36, 0.92, 0.22],
                "projection": "perspective",
            },
        ],
    }
    bindings_bytes = (json.dumps(bindings_doc, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    bindings_sha = sha256_bytes(bindings_bytes)
    (bundle_dir / "bindings.json").write_bytes(bindings_bytes)

    manifest_doc = {
        "schemaVersion": ASSET_SCHEMA_VERSION,
        "assetId": asset_id,
        "assetVersion": asset_version,
        "title": "拧紧与氦检漏工位示意模型",
        "format": "glb",
        "modelFile": "model.glb",
        "modelSha256": model_sha,
        "bindingsFile": "bindings.json",
        "bindingsSha256": bindings_sha,
        "units": "m",
        "coordinateSystem": "gltf-y-up",
        "appliesTo": {
            "scenarioIds": ["pilot-tightening-helium"],
            "productCodes": ["SAT-THRUSTER-ASSY", "THRUSTER-ASSY-01", "PROD-THRUSTER-X"],
        },
        "source": {
            "authoringTool": "CDM_UNS stdlib GLB generator",
            "sourceRevision": "illustrative-v1",
            "licenseNote": "项目自制示意模型，仅用于只读可视化，不代表真实 CAD 几何",
        },
    }
    (bundle_dir / "asset-manifest.json").write_text(
        json.dumps(manifest_doc, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )

    catalog_doc = {
        "schemaVersion": CATALOG_SCHEMA_VERSION,
        "assets": [
            {
                "assetId": asset_id,
                "assetVersion": asset_version,
                "active": True,
                "appliesTo": manifest_doc["appliesTo"],
            }
        ],
    }
    (out_root / "catalog.json").write_text(
        json.dumps(catalog_doc, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return {
        "assetsDir": str(out_root),
        "assetId": asset_id,
        "assetVersion": asset_version,
        "modelSha256": model_sha,
        "bindingsSha256": bindings_sha,
    }
