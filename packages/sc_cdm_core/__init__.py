"""sc-cdm-core：跨产品共享轻量主锚点 Schema 包。

本包提供 Draft 2020-12 规范定义、主锚点校验器、双向命名空间防渗漏扫描器、
分视图哈希回执与纯函数来源映射，不依赖任何消息中间件、数据库、求解器或
仓库内上层业务模块。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .client import (
    ANCHOR_BUNDLE_VERSION,
    DYNAMIC_REVISION_ALIASES,
    EXTERNAL_ID_MAP_STATUSES,
    TEMPORAL_GROUPS,
    CdmCoreClientError,
    CdmUnsReadonlyClient,
    ExternalIdLookup,
    LocalVerifyResult,
    extract_fdl_bucket_metrics,
    is_loopback_url,
    run_app_integration_gates,
    verify_anchor_bundle_local,
)
from .linter import (
    ALLOWED_VIEW_DOMAINS,
    ANCHOR_FORBIDDEN_KEY_PREFIXES,
    AUTHORITY_KEY_OWNER,
    DOMAIN_VIEW_DOMAINS,
    VIEW_DOMAIN_ALLOWED_PREFIXES,
    scan_anchor_leakage,
    scan_assumptions,
    scan_domain_view_leakage,
)
from .origin_mapping import map_external_origin
from .validator import (
    get_anchor_allowed_keys,
    validate_anchor,
    validate_anchor_bundle,
)
from .views import (
    DOMAIN_VIEW_HASH_KEYS,
    HASH_SPEC_VERSION,
    build_hash_receipt,
    canonical_sha256,
    canonicalize_anchors,
    compute_envelope_sha256,
    compute_input_hashes,
    get_view_hash_key,
    verify_input_hashes,
)

__all__ = [
    "ALLOWED_VIEW_DOMAINS",
    "ANCHOR_BUNDLE_VERSION",
    "ANCHOR_FORBIDDEN_KEY_PREFIXES",
    "ANCHOR_SCHEMA_NAMES",
    "AUTHORITY_KEY_OWNER",
    "CdmCoreClientError",
    "CdmUnsReadonlyClient",
    "COMMON_SCHEMA_REL_PATH",
    "DOMAIN_VIEW_DOMAINS",
    "DOMAIN_VIEW_HASH_KEYS",
    "DYNAMIC_REVISION_ALIASES",
    "EXTERNAL_ID_MAP_STATUSES",
    "ExternalIdLookup",
    "HASH_SPEC_VERSION",
    "LocalVerifyResult",
    "SCHEMAS_DIR",
    "TEMPORAL_GROUPS",
    "VIEW_DOMAIN_ALLOWED_PREFIXES",
    "build_hash_receipt",
    "canonical_sha256",
    "canonicalize_anchors",
    "compute_envelope_sha256",
    "compute_input_hashes",
    "extract_fdl_bucket_metrics",
    "get_anchor_allowed_keys",
    "get_view_hash_key",
    "is_loopback_url",
    "load_schema",
    "map_external_origin",
    "run_app_integration_gates",
    "scan_anchor_leakage",
    "scan_assumptions",
    "scan_domain_view_leakage",
    "validate_anchor",
    "validate_anchor_bundle",
    "verify_anchor_bundle_local",
    "verify_input_hashes",
]

PACKAGE_DIR = Path(__file__).resolve().parent
SCHEMAS_DIR = PACKAGE_DIR / "schemas"
COMMON_SCHEMA_REL_PATH = "common/metadata.schema.json"
ANCHOR_SCHEMA_NAMES = (
    "Site",
    "ManufacturingRole",
    "PhysicalAsset",
    "MaterialDefinition",
    "BOMDefinition",
    "BOPRoute",
    "OperationDefinition",
    "CalendarProfile",
    "OrderDemand",
    "WorkOrder",
)


def load_schema(relative_path: str) -> dict[str, Any]:
    """按相对 `schemas/` 的路径加载一份 Schema 文档。"""
    normalized = str(relative_path).replace("\\", "/").lstrip("/")
    candidate = (SCHEMAS_DIR / normalized).resolve()
    try:
        candidate.relative_to(SCHEMAS_DIR)
    except ValueError as exc:
        raise ValueError(f"非法 Schema 路径：{relative_path}") from exc
    if not candidate.is_file():
        raise FileNotFoundError(f"未找到 Schema 文件：{relative_path}")
    return json.loads(candidate.read_text(encoding="utf-8"))