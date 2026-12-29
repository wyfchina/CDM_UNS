"""sc-cdm-core 轻量通用适配客户端（零额外第三方依赖）。

仅使用 Python 标准库与包内契约模块，面向所有接入 CDM_UNS 的专业应用提供：
1. 本地回环免代理、远端保留默认代理策略的 5 条只读 HTTP 接口封装；
2. 零网络调用的 `AnchorBundle` 全量离线校验（结构、Schema、防渗漏、假设、映射与哈希）；
3. `ExternalIdMap` 双向查表与版本/动态别名/冲突护栏；
4. 供各应用接入 PR 复用的 R6 四项自动化准入门禁（G2–G5）。

严禁导入 `httpx`、`requests`、`fastapi` 或仓库上层业务模块。
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from datetime import datetime
import ipaddress
import json
import re
from typing import Any
import urllib.error
import urllib.parse
import urllib.request

from .linter import (
    scan_anchor_leakage,
    scan_assumptions,
    scan_domain_view_leakage,
)
from .validator import validate_anchor_bundle
from .views import (
    HASH_SPEC_VERSION,
    build_hash_receipt,
    compute_envelope_sha256,
    compute_input_hashes,
    get_view_hash_key,
    verify_input_hashes,
)

ANCHOR_BUNDLE_VERSION = "anchor-bundle/v1"
DYNAMIC_REVISION_ALIASES: frozenset[str] = frozenset(
    {
        "latest",
        "current",
        "head",
        "active",
        "default",
        "draft",
        "newest",
        "draft-latest",
    }
)
EXTERNAL_ID_MAP_STATUSES: frozenset[str] = frozenset({"ACTIVE", "DEPRECATED"})
TEMPORAL_GROUPS: frozenset[str] = frozenset(
    {
        "historical_current_state",
        "planned_future",
        "projected_suggestion",
    }
)

_KIND_PATTERN = re.compile(r"^[A-Z][A-Za-z0-9]{1,63}$")
_RFC3339_PATTERN = re.compile(
    r"^\d{4}-\d{2}-\d{2}[Tt]\d{2}:\d{2}:\d{2}(\.\d+)?([Zz]|[+-]\d{2}:\d{2})$"
)


class CdmCoreClientError(Exception):
    """通用客户端与离线校验统一异常。"""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        status_code: int | None = None,
        path: str | None = None,
        details: Any = None,
    ) -> None:
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.message = message
        self.status_code = status_code
        self.path = path
        self.details = details


@dataclass(frozen=True)
class LocalVerifyResult:
    """`AnchorBundle` 本地离线全量校验结果。"""

    passed: bool
    errors: list[str] = field(default_factory=list)
    input_hashes: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "errors": list(self.errors),
            "inputHashes": dict(self.input_hashes),
        }


def _is_non_empty_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _has_control_or_surrounding_whitespace(value: str) -> bool:
    return (
        any(ord(char) < 0x20 or ord(char) == 0x7F for char in value)
        or value != value.strip()
    )


def _parse_rfc3339(value: Any) -> datetime | None:
    if not isinstance(value, str) or _RFC3339_PATTERN.fullmatch(value) is None:
        return None
    normalized = value[:-1] + "+00:00" if value[-1] in ("Z", "z") else value
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed


def is_loopback_url(url: str) -> bool:
    """判断 URL 主机是否为本地回环地址（`localhost` / `127.0.0.0/8` / `::1`）。"""
    if not isinstance(url, str) or not url.strip():
        return False
    try:
        parsed = urllib.parse.urlparse(url.strip())
    except ValueError:
        return False
    host = parsed.hostname
    if not host:
        return False
    host_lower = host.lower().rstrip(".")
    if host_lower == "localhost" or host_lower.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host_lower).is_loopback
    except ValueError:
        return False


def _normalize_target_ref(raw_ref: Any, *, path: str) -> dict[str, str]:
    if not isinstance(raw_ref, dict):
        raise CdmCoreClientError(
            "E_EXTERNAL_ID_MAP_INVALID",
            "targetRef 必须是包含 kind、id、revision 的对象",
            path=path,
        )
    normalized: dict[str, str] = {}
    for field_name in ("kind", "id", "revision"):
        value = raw_ref.get(field_name)
        field_path = f"{path}.{field_name}"
        if not _is_non_empty_str(value):
            raise CdmCoreClientError(
                "E_EXTERNAL_ID_MAP_INVALID",
                f"targetRef 缺少或存在非法字段 {field_name}",
                path=field_path,
            )
        if _has_control_or_surrounding_whitespace(value):
            raise CdmCoreClientError(
                "E_EXTERNAL_ID_MAP_INVALID",
                f"targetRef.{field_name} 不允许包含控制字符或首尾空白",
                path=field_path,
            )
        normalized[field_name] = value

    if _KIND_PATTERN.fullmatch(normalized["kind"]) is None:
        raise CdmCoreClientError(
            "E_EXTERNAL_ID_MAP_INVALID",
            f"targetRef.kind 不符合大写开头编码规范：{normalized['kind']!r}",
            path=f"{path}.kind",
        )
    if normalized["revision"].lower() in DYNAMIC_REVISION_ALIASES:
        raise CdmCoreClientError(
            "E_EXTERNAL_ID_MAP_INVALID",
            f"targetRef.revision 禁止使用动态修订别名 {normalized['revision']!r}",
            path=f"{path}.revision",
        )
    return normalized


def _normalize_map_record(record: Any, *, path: str) -> dict[str, Any]:
    if not isinstance(record, dict):
        raise CdmCoreClientError(
            "E_EXTERNAL_ID_MAP_INVALID",
            "外部编号映射记录必须是 JSON 对象（dict）",
            path=path,
        )
    normalized: dict[str, Any] = {}
    for field_name in ("externalSystem", "externalId"):
        value = record.get(field_name)
        if not _is_non_empty_str(value) or _has_control_or_surrounding_whitespace(value):
            raise CdmCoreClientError(
                "E_EXTERNAL_ID_MAP_INVALID",
                f"{field_name} 必须是非空且无控制字符/首尾空白的字符串",
                path=f"{path}.{field_name}",
            )
        normalized[field_name] = value

    has_version = "externalVersion" in record and record.get("externalVersion") is not None
    if has_version:
        version_value = record.get("externalVersion")
        if (
            not _is_non_empty_str(version_value)
            or _has_control_or_surrounding_whitespace(version_value)
        ):
            raise CdmCoreClientError(
                "E_EXTERNAL_ID_MAP_INVALID",
                "externalVersion 存在时必须是非空且无控制字符/首尾空白的字符串",
                path=f"{path}.externalVersion",
            )
        normalized["externalVersion"] = version_value

    mapping_value = record.get("mappingRef")
    if has_version and not _is_non_empty_str(mapping_value):
        raise CdmCoreClientError(
            "E_EXTERNAL_ID_MAP_INVALID",
            "存在 externalVersion 时必须提供非空 mappingRef，防止外部版本与内部修订混淆",
            path=f"{path}.mappingRef",
        )
    if "mappingRef" in record and mapping_value is not None:
        if (
            not _is_non_empty_str(mapping_value)
            or _has_control_or_surrounding_whitespace(mapping_value)
        ):
            raise CdmCoreClientError(
                "E_EXTERNAL_ID_MAP_INVALID",
                "mappingRef 存在时必须是非空且无控制字符/首尾空白的字符串",
                path=f"{path}.mappingRef",
            )
        normalized["mappingRef"] = mapping_value

    status = record.get("status")
    if status not in EXTERNAL_ID_MAP_STATUSES:
        raise CdmCoreClientError(
            "E_EXTERNAL_ID_MAP_INVALID",
            f"status 仅允许 ACTIVE 或 DEPRECATED，实际为 {status!r}",
            path=f"{path}.status",
        )
    normalized["status"] = status
    normalized["targetRef"] = _normalize_target_ref(
        record.get("targetRef"),
        path=f"{path}.targetRef",
    )
    return normalized


class ExternalIdLookup:
    """外部编号映射双向索引与冲突/别名校验器。"""

    def __init__(self, records_by_key: dict[tuple[str, str, str], dict[str, Any]]) -> None:
        self._by_key = records_by_key
        self._by_target: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
        for record in records_by_key.values():
            target = record["targetRef"]
            triple = (target["kind"], target["id"], target["revision"])
            self._by_target.setdefault(triple, []).append(record)
        for triple in self._by_target:
            self._by_target[triple].sort(key=self._record_sort_key)

    @staticmethod
    def _record_sort_key(record: dict[str, Any]) -> tuple[str, str, str, str, str]:
        return (
            record["externalSystem"],
            record["externalId"],
            record.get("externalVersion", ""),
            record.get("mappingRef", ""),
            record["status"],
        )

    @classmethod
    def from_records(cls, records: list[dict[str, Any]]) -> ExternalIdLookup:
        if not isinstance(records, list):
            raise CdmCoreClientError(
                "E_EXTERNAL_ID_MAP_INVALID",
                "externalIdMaps 必须是数组",
                path="$.externalIdMaps",
            )
        by_key: dict[tuple[str, str, str], dict[str, Any]] = {}
        for index, raw_record in enumerate(records):
            normalized = _normalize_map_record(
                raw_record, path=f"$.externalIdMaps[{index}]"
            )
            key = (
                normalized["externalSystem"],
                normalized["externalId"],
                normalized.get("externalVersion", ""),
            )
            existing = by_key.get(key)
            if existing is not None:
                if existing["targetRef"] != normalized["targetRef"]:
                    raise CdmCoreClientError(
                        "E_EXTERNAL_ID_MAP_CONFLICT",
                        f"外部键 {key} 指向冲突目标：{existing['targetRef']} vs {normalized['targetRef']}",
                        path=f"$.externalIdMaps[{index}]",
                        details={
                            "externalKey": list(key),
                            "existingTargetRef": copy.deepcopy(existing["targetRef"]),
                            "incomingTargetRef": copy.deepcopy(normalized["targetRef"]),
                        },
                    )
                by_key[key] = normalized
            else:
                by_key[key] = normalized
        return cls(by_key)

    def resolve_to_anchor(
        self,
        external_system: str,
        external_id: str,
        external_version: str | None = None,
    ) -> dict[str, str] | None:
        key = (external_system, external_id, external_version or "")
        record = self._by_key.get(key)
        if record is None:
            return None
        return copy.deepcopy(record["targetRef"])

    def resolve_from_anchor(
        self,
        kind: str,
        obj_id: str,
        revision: str,
    ) -> list[dict[str, Any]]:
        matches = self._by_target.get((kind, obj_id, revision), [])
        return [copy.deepcopy(item) for item in matches]

    def to_records(self) -> list[dict[str, Any]]:
        records = sorted(self._by_key.values(), key=self._record_sort_key)
        return [copy.deepcopy(item) for item in records]


NON_PRODUCTION_ORIGINS: frozenset[str] = frozenset({"simulation", "synthetic_demo"})


def extract_fdl_bucket_metrics(
    bucket: dict[str, Any],
    feed: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """从 FDL 校准统计桶提取统一指标，兼容平台嵌套结构与旧平铺结构。

    - 节拍优先读 `cycleTimeSec.mean`，回退 `cycleTimeAvgSec` / `avgCycleTimeSec`；
    - 换型优先读 `changeoverTimeSec.{mean, sampleCount}`，回退 `changeoverAvgSec` / `avgChangeoverSec` / `changeoverCount`；
    - 良率优先读 `yieldMetrics.firstPassYield`（标注 `yieldBasis="firstPassYield"`），
      其次 `yieldMetrics.finalYield`，再回退平铺 `yieldRate`；
    - 无样本时显式返回 `yieldCalibrated=False`；
    - 仅当 `operationDefId is None` 且具备真实换型证据（`unitMode == "Changeover"`
      或换型样本数 > 0 或换型均值非空）时，`isDeviceLevelChangeover=True`。
    """
    ct_obj = bucket.get("cycleTimeSec")
    if isinstance(ct_obj, dict):
        ct_avg = ct_obj.get("mean")
        ct_count = ct_obj.get("sampleCount")
    else:
        ct_avg = bucket.get("cycleTimeAvgSec")
        if ct_avg is None:
            ct_avg = bucket.get("avgCycleTimeSec")
        ct_count = bucket.get("cycleTimeSampleCount")

    co_obj = bucket.get("changeoverTimeSec")
    if isinstance(co_obj, dict):
        co_avg = co_obj.get("mean")
        co_count = co_obj.get("sampleCount")
    else:
        co_avg = bucket.get("changeoverAvgSec")
        if co_avg is None:
            co_avg = bucket.get("avgChangeoverSec")
        co_count = bucket.get("changeoverCount")

    ym_obj = bucket.get("yieldMetrics")
    yield_rate: float | None = None
    yield_basis: str | None = None
    yield_pass: int | None = None
    yield_fail: int | None = None
    yield_sample_count: int | None = None
    if isinstance(ym_obj, dict):
        yield_pass = int(ym_obj["passCount"]) if ym_obj.get("passCount") is not None else None
        yield_fail = int(ym_obj["failCount"]) if ym_obj.get("failCount") is not None else None
        if ym_obj.get("evaluatedCount") is not None:
            yield_sample_count = int(ym_obj["evaluatedCount"])
        elif yield_pass is not None or yield_fail is not None:
            yield_sample_count = (yield_pass or 0) + (yield_fail or 0)
        if ym_obj.get("firstPassYield") is not None:
            yield_rate = float(ym_obj["firstPassYield"])
            yield_basis = "firstPassYield"
        elif ym_obj.get("finalYield") is not None:
            yield_rate = float(ym_obj["finalYield"])
            yield_basis = "finalYield"
    elif bucket.get("yieldRate") is not None:
        yield_rate = float(bucket["yieldRate"])
        yield_basis = "yieldRate"

    mtbf = bucket.get("mtbfSec")
    mttr = bucket.get("mttrSec")
    availability = bucket.get("availability")
    if (mtbf is None or mttr is None or availability is None) and isinstance(feed, dict):
        rel_list = feed.get("reliabilityByAsset") or []
        b_asset = bucket.get("assetId")
        if b_asset and isinstance(rel_list, list):
            for rel in rel_list:
                if isinstance(rel, dict) and rel.get("assetId") == b_asset:
                    if mtbf is None:
                        mtbf = rel.get("mtbfSec")
                    if mttr is None:
                        mttr = rel.get("mttrSec")
                    if availability is None:
                        availability = rel.get("availability")
                    break

    co_count_int = int(co_count) if co_count is not None else None
    is_device_changeover = (
        bucket.get("operationDefId") is None
        and (
            str(bucket.get("unitMode") or "") == "Changeover"
            or (co_count_int is not None and co_count_int > 0)
            or co_avg is not None
        )
    )
    return {
        "cycleTimeAvgSec": float(ct_avg) if ct_avg is not None else None,
        "cycleTimeSampleCount": int(ct_count) if ct_count is not None else None,
        "changeoverAvgSec": float(co_avg) if co_avg is not None else None,
        "changeoverCount": co_count_int,
        "yieldRate": yield_rate,
        "yieldBasis": yield_basis,
        "yieldPassCount": yield_pass,
        "yieldFailCount": yield_fail,
        "yieldSampleCount": yield_sample_count,
        "yieldCalibrated": yield_rate is not None,
        "mtbfSec": float(mtbf) if mtbf is not None else None,
        "mttrSec": float(mttr) if mttr is not None else None,
        "availability": float(availability) if availability is not None else None,
        "unitMode": bucket.get("unitMode"),
        "isDeviceLevelChangeover": is_device_changeover,
    }


def verify_anchor_bundle_local(bundle: dict[str, Any]) -> LocalVerifyResult:
    """纯本地离线校验 `AnchorBundle`（零网络调用）。"""
    if not isinstance(bundle, dict):
        return LocalVerifyResult(
            passed=False,
            errors=["$: AnchorBundle 必须是 JSON 对象（dict）"],
        )

    errors: list[str] = []
    if bundle.get("bundleVersion") != ANCHOR_BUNDLE_VERSION:
        errors.append(
            f"$.bundleVersion: 必须为 {ANCHOR_BUNDLE_VERSION!r}，实际为 {bundle.get('bundleVersion')!r}"
        )
    if not _is_non_empty_str(bundle.get("siteId")):
        errors.append("$.siteId: 必须是非空字符串")
    temporal_group = bundle.get("temporalGroup")
    if not isinstance(temporal_group, str) or temporal_group not in TEMPORAL_GROUPS:
        errors.append(
            f"$.temporalGroup: 必须属于 {sorted(TEMPORAL_GROUPS)}，实际为 {temporal_group!r}"
        )
    if _parse_rfc3339(bundle.get("asOf")) is None:
        errors.append(
            f"$.asOf: 必须为带时区的 RFC3339 时间戳，实际为 {bundle.get('asOf')!r}"
        )

    anchors = bundle.get("anchors")
    anchor_index: set[tuple[str, str, str]] = set()
    valid_anchors_for_hash: dict[str, Any] = {}
    if not isinstance(anchors, dict):
        errors.append("$.anchors: 必须是 {锚点类型: [锚点对象, ...]} 对象")
    else:
        valid_anchors_for_hash = anchors
        for message in validate_anchor_bundle(anchors):
            errors.append(f"$.anchors: {message}")
        for kind_key in sorted(anchors, key=str):
            items = anchors.get(kind_key)
            if not isinstance(items, list):
                continue
            for index, anchor in enumerate(items):
                if not isinstance(anchor, dict):
                    continue
                triple = (anchor.get("kind"), anchor.get("id"), anchor.get("revision"))
                if all(isinstance(part, str) and part for part in triple):
                    anchor_index.add(triple)  # type: ignore[arg-type]
                for message in scan_anchor_leakage(anchor):
                    errors.append(f"$.anchors.{kind_key}[{index}]: {message}")
                if (
                    anchor.get("dataOrigin") in NON_PRODUCTION_ORIGINS
                    and anchor.get("authorityStatus") == "approved"
                ):
                    errors.append(
                        f"$.anchors.{kind_key}[{index}]: [E_GOV_DEMO_APPROVED_FORBIDDEN] "
                        f"非生产数据（dataOrigin={anchor.get('dataOrigin')!r}）禁止标记为 approved 生产批准状态"
                    )

    domain_views = bundle.get("domainViews")
    if domain_views is not None:
        if not isinstance(domain_views, dict):
            errors.append("$.domainViews: 必须是 {视图域: 视图文档} 对象")
            domain_views = None
        else:
            for domain in sorted(domain_views, key=str):
                if not isinstance(domain, str) or not domain:
                    errors.append("$.domainViews: 视图域名必须是非空字符串")
                    continue
                for message in scan_domain_view_leakage(
                    domain_views[domain], anchor_index
                ):
                    errors.append(f"$.domainViews.{domain}: {message}")

    assumptions = bundle.get("assumptions")
    if assumptions is not None:
        for message in scan_assumptions(assumptions):
            errors.append(f"$.assumptions: {message}")

    external_id_maps = bundle.get("externalIdMaps")
    if external_id_maps is not None:
        try:
            ExternalIdLookup.from_records(external_id_maps)
        except CdmCoreClientError as exc:
            errors.append(f"$.externalIdMaps: [{exc.code}] {exc.message}")

    recomputed_hashes: dict[str, str] = {}
    if isinstance(anchors, dict):
        recomputed_hashes = compute_input_hashes(
            valid_anchors_for_hash,
            assumptions=assumptions,
            domain_views=domain_views,
        )

    hash_receipt = bundle.get("hashReceipt")
    if not isinstance(hash_receipt, dict):
        errors.append("$.hashReceipt: 缺失或非对象，无法校验分视图哈希回执")
    else:
        spec_version = hash_receipt.get("hashSpecVersion")
        if spec_version != HASH_SPEC_VERSION:
            errors.append(
                f"$.hashReceipt.hashSpecVersion: 必须为 {HASH_SPEC_VERSION!r}，实际为 {spec_version!r}"
            )
        expected_hashes = hash_receipt.get("inputHashes")
        if not isinstance(expected_hashes, dict):
            errors.append("$.hashReceipt.inputHashes: 必须是 JSON 对象（dict）")
        elif isinstance(anchors, dict):
            for message in verify_input_hashes(expected_hashes, recomputed_hashes):
                errors.append(f"$.hashReceipt.inputHashes: {message}")
        expected_env_sha = hash_receipt.get("envelopeSha256")
        actual_env_sha = compute_envelope_sha256(bundle)
        if not isinstance(expected_env_sha, str) or not expected_env_sha:
            errors.append(
                "$.hashReceipt.envelopeSha256: [E_ANCHOR_BUNDLE_HASH_MISMATCH] "
                f"缺少包头摘要 envelopeSha256，期望 {actual_env_sha!r}"
            )
        elif expected_env_sha != actual_env_sha:
            errors.append(
                "$.hashReceipt.envelopeSha256: [E_ANCHOR_BUNDLE_HASH_MISMATCH] "
                f"包头摘要不匹配：期望 {expected_env_sha!r}，实际 {actual_env_sha!r}（包头、关系或外部映射已变更）"
            )

    return LocalVerifyResult(
        passed=not errors,
        errors=errors,
        input_hashes=recomputed_hashes,
    )


class CdmUnsReadonlyClient:
    """`CDM_UNS` 5 条只读 UDL/FDL HTTP 接口的零三方依赖轻量客户端。"""

    def __init__(
        self,
        base_url: str,
        *,
        timeout: float = 15.0,
        headers: dict[str, str] | None = None,
        bypass_proxy_for_loopback: bool = True,
    ) -> None:
        if not _is_non_empty_str(base_url):
            raise CdmCoreClientError(
                "E_CLIENT_CONFIG_INVALID",
                "base_url 必须是非空字符串",
            )
        self.base_url = base_url.strip().rstrip("/")
        self.timeout = float(timeout)
        self.headers = dict(headers) if headers else {}
        self.bypass_proxy_for_loopback = bool(bypass_proxy_for_loopback)

    def _build_opener(self) -> urllib.request.OpenerDirector:
        if self.bypass_proxy_for_loopback and is_loopback_url(self.base_url):
            return urllib.request.build_opener(urllib.request.ProxyHandler({}))
        return urllib.request.build_opener()

    def _request_json(
        self,
        method: str,
        path: str,
        *,
        query: dict[str, Any] | None = None,
        body: Any = None,
    ) -> dict[str, Any]:
        url = f"{self.base_url}{path}"
        if query:
            encoded_pairs: list[tuple[str, str]] = []
            for key, value in query.items():
                if value is None:
                    continue
                if isinstance(value, bool):
                    encoded_pairs.append((key, "true" if value else "false"))
                else:
                    encoded_pairs.append((key, str(value)))
            if encoded_pairs:
                url = f"{url}?{urllib.parse.urlencode(encoded_pairs)}"

        req_headers = {"Accept": "application/json", **self.headers}
        data: bytes | None = None
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            req_headers["Content-Type"] = "application/json; charset=utf-8"

        request = urllib.request.Request(
            url,
            data=data,
            headers=req_headers,
            method=method.upper(),
        )
        opener = self._build_opener()
        try:
            with opener.open(request, timeout=self.timeout) as response:
                raw_text = response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            raw_err = ""
            try:
                raw_err = exc.read().decode("utf-8", errors="replace")
            except OSError:
                raw_err = str(exc.reason)
            parsed_err: Any = None
            try:
                parsed_err = json.loads(raw_err) if raw_err else None
            except ValueError:
                parsed_err = None
            if isinstance(parsed_err, dict):
                code = str(parsed_err.get("errorCode") or f"E_HTTP_{exc.code}")
                message = str(
                    parsed_err.get("message")
                    or parsed_err.get("detail")
                    or raw_err
                    or exc.reason
                )
                err_path = parsed_err.get("path")
                details = parsed_err.get("report") if "report" in parsed_err else parsed_err
            else:
                code = f"E_HTTP_{exc.code}"
                message = raw_err or str(exc.reason)
                err_path = None
                details = None
            raise CdmCoreClientError(
                code,
                message,
                status_code=exc.code,
                path=str(err_path) if err_path is not None else None,
                details=details,
            ) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise CdmCoreClientError(
                "E_NETWORK_ERROR",
                f"请求 {method.upper()} {path} 失败：{exc}",
                details={"url": url},
            ) from exc

        try:
            payload = json.loads(raw_text)
        except ValueError as exc:
            raise CdmCoreClientError(
                "E_CLIENT_INVALID_JSON",
                f"接口返回非 JSON 响应：{exc}",
                path=path,
            ) from exc
        if not isinstance(payload, dict):
            raise CdmCoreClientError(
                "E_CLIENT_INVALID_JSON",
                "接口响应必须是 JSON 对象（dict）",
                path=path,
            )
        return payload

    def fetch_anchor_bundle(
        self,
        *,
        site_id: str,
        temporal_group: str = "historical_current_state",
        as_of: str | None = None,
        allow_non_production: bool = False,
        verify_local: bool = True,
    ) -> dict[str, Any]:
        bundle = self._request_json(
            "GET",
            "/api/v1/anchor-bundle",
            query={
                "siteId": site_id,
                "temporalGroup": temporal_group,
                "asOf": as_of,
                "allowNonProduction": allow_non_production,
            },
        )
        if verify_local:
            result = verify_anchor_bundle_local(bundle)
            if not result.passed:
                code = (
                    "E_ANCHOR_BUNDLE_HASH_MISMATCH"
                    if any("$.hashReceipt" in err for err in result.errors)
                    else "E_ANCHOR_BUNDLE_INVALID"
                )
                raise CdmCoreClientError(
                    code,
                    "；".join(result.errors),
                    path="$.anchorBundle",
                    details=result.to_dict(),
                )
        return bundle

    def verify_anchor_bundle_remote(self, bundle: dict[str, Any]) -> dict[str, Any]:
        return self._request_json("POST", "/api/v1/anchor-bundle/verify", body=bundle)

    def fetch_external_id_maps(
        self,
        *,
        external_system: str | None = None,
        external_id: str | None = None,
        target_kind: str | None = None,
        target_id: str | None = None,
    ) -> dict[str, Any]:
        return self._request_json(
            "GET",
            "/api/v1/external-id-maps",
            query={
                "externalSystem": external_system,
                "externalId": external_id,
                "targetKind": target_kind,
                "targetId": target_id,
            },
        )

    def validate_external_id_maps_remote(
        self,
        items: list[dict[str, Any]],
    ) -> dict[str, Any]:
        return self._request_json(
            "POST",
            "/api/v1/external-id-maps/validate",
            body={"items": items},
        )

    def fetch_fdl_calibration(
        self,
        *,
        window_start: str,
        window_end: str,
        role_id: str | None = None,
        operation_def_id: str | None = None,
        allow_non_production: bool = False,
    ) -> dict[str, Any]:
        return self._request_json(
            "GET",
            "/api/v1/fdl/calibration",
            query={
                "windowStart": window_start,
                "windowEnd": window_end,
                "roleId": role_id,
                "operationDefId": operation_def_id,
                "allowNonProduction": allow_non_production,
            },
        )


def run_app_integration_gates(
    *,
    bundle: dict[str, Any],
    mutated_view_domain: str,
    mutated_view_doc: dict[str, Any],
    forbidden_anchor_field: tuple[str, str, Any] = (
        "MaterialDefinition",
        "plannedVolumePerPeriod",
        1000,
    ),
) -> dict[str, Any]:
    """执行 R6 自动化准入门禁（G2–G5），全程仅操作深拷贝副本。"""
    base_bundle = copy.deepcopy(bundle)
    baseline = verify_anchor_bundle_local(base_bundle)

    # G2：篡改 anchorSha256 必被拒绝
    tampered = copy.deepcopy(base_bundle)
    tampered_receipt = tampered.get("hashReceipt")
    g2_hash_rejected = False
    g2_errors: list[str] = []
    if (
        isinstance(tampered_receipt, dict)
        and isinstance(tampered_receipt.get("inputHashes"), dict)
        and isinstance(tampered_receipt["inputHashes"].get("anchorSha256"), str)
    ):
        original_hash = tampered_receipt["inputHashes"]["anchorSha256"]
        tampered_receipt["inputHashes"]["anchorSha256"] = (
            "0" * 64 if original_hash != "0" * 64 else "f" * 64
        )
        g2_res = verify_anchor_bundle_local(tampered)
        g2_errors = g2_res.errors
        g2_hash_rejected = (not g2_res.passed) and any(
            "anchorSha256" in err for err in g2_res.errors
        )

    # G3：动态修订别名与同键异目标冲突映射必被拒绝
    alias_rejected = False
    conflict_rejected = False
    try:
        ExternalIdLookup.from_records(
            [
                {
                    "externalSystem": "GATE_PROBE",
                    "externalId": "ALIAS-01",
                    "targetRef": {
                        "kind": "Site",
                        "id": "site-gate",
                        "revision": "latest",
                    },
                    "status": "ACTIVE",
                }
            ]
        )
    except CdmCoreClientError as exc:
        alias_rejected = exc.code == "E_EXTERNAL_ID_MAP_INVALID"

    try:
        ExternalIdLookup.from_records(
            [
                {
                    "externalSystem": "GATE_PROBE",
                    "externalId": "CONFLICT-01",
                    "targetRef": {
                        "kind": "Site",
                        "id": "site-a",
                        "revision": "rev-001",
                    },
                    "status": "ACTIVE",
                },
                {
                    "externalSystem": "GATE_PROBE",
                    "externalId": "CONFLICT-01",
                    "targetRef": {
                        "kind": "Site",
                        "id": "site-b",
                        "revision": "rev-001",
                    },
                    "status": "ACTIVE",
                },
            ]
        )
    except CdmCoreClientError as exc:
        conflict_rejected = exc.code == "E_EXTERNAL_ID_MAP_CONFLICT"
    g3_passed = alias_rejected and conflict_rejected

    # G2b：仅篡改包头 siteId 而不重算 envelopeSha256 必被拒绝
    tampered_header = copy.deepcopy(base_bundle)
    tampered_header["siteId"] = (
        f"{tampered_header.get('siteId')}-tampered"
        if tampered_header.get("siteId")
        else "site-tampered"
    )
    g2b_res = verify_anchor_bundle_local(tampered_header)
    g2b_rejected = (not g2b_res.passed) and any(
        "envelopeSha256" in err for err in g2b_res.errors
    )

    # G4：往主锚点注入专属/非法字段必被防渗漏拦截
    target_kind, leak_key, leak_value = forbidden_anchor_field
    leaked = copy.deepcopy(base_bundle)
    g4_leakage_rejected = False
    g4_errors: list[str] = []
    if isinstance(leaked.get("anchors"), dict):
        target_items = leaked["anchors"].get(target_kind)
        if isinstance(target_items, list) and target_items and isinstance(target_items[0], dict):
            target_items[0][leak_key] = copy.deepcopy(leak_value)
            leaked["hashReceipt"] = build_hash_receipt(
                leaked["anchors"],
                assumptions=leaked.get("assumptions"),
                domain_views=leaked.get("domainViews"),
                envelope=leaked,
            )
            g4_res = verify_anchor_bundle_local(leaked)
            g4_errors = g4_res.errors
            g4_leakage_rejected = (not g4_res.passed) and any(
                leak_key in err for err in g4_res.errors
            )

    # G5：仅修改指定专业视图时，仅对应视图哈希改变，anchorSha256 与其余视图/假设严格不变
    mutated_views = copy.deepcopy(base_bundle.get("domainViews") or {})
    mutated_views[mutated_view_domain] = copy.deepcopy(mutated_view_doc)
    base_hashes = baseline.input_hashes
    mutated_hashes = compute_input_hashes(
        base_bundle.get("anchors"),
        assumptions=base_bundle.get("assumptions"),
        domain_views=mutated_views,
    )
    target_hash_key = get_view_hash_key(mutated_view_domain)
    anchor_stable = (
        "anchorSha256" in base_hashes
        and base_hashes.get("anchorSha256") == mutated_hashes.get("anchorSha256")
    )
    target_changed = base_hashes.get(target_hash_key) != mutated_hashes.get(target_hash_key)
    other_keys = [
        key for key in base_hashes if key not in {"anchorSha256", target_hash_key}
    ]
    others_stable = all(base_hashes.get(k) == mutated_hashes.get(k) for k in other_keys)
    g5_passed = baseline.passed and anchor_stable and target_changed and others_stable

    gates = {
        "G2_tampered_hash_rejected": {
            "passed": baseline.passed and g2_hash_rejected and g2b_rejected,
            "errors": g2_errors,
            "envelopeTamperRejected": g2b_rejected,
        },
        "G3_map_conflict_and_alias_rejected": {
            "passed": g3_passed,
            "aliasRejected": alias_rejected,
            "conflictRejected": conflict_rejected,
        },
        "G4_anchor_leakage_rejected": {
            "passed": baseline.passed and g4_leakage_rejected,
            "targetKind": target_kind,
            "injectedKey": leak_key,
            "errors": g4_errors,
        },
        "G5_view_hash_isolation": {
            "passed": g5_passed,
            "mutatedViewDomain": mutated_view_domain,
            "targetHashKey": target_hash_key,
            "anchorStable": anchor_stable,
            "targetChanged": target_changed,
            "othersStable": others_stable,
        },
    }
    return {
        "overallPassed": all(gate["passed"] for gate in gates.values()),
        "baseline": baseline.to_dict(),
        "gates": gates,
    }
