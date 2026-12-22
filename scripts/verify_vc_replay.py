"""独立 vc/sim 虚拟调试回放与上游缺口拦截验证脚本（CLI）。

用法：
- 默认使用内置 vc 样例组跑全量回放 + BUG-CDM-001/002/003 拦截核验：
  .\.venv\Scripts\python.exe scripts\verify_vc_replay.py
- 验证外部仿真导出的 JSON 包：
  .\.venv\Scripts\python.exe scripts\verify_vc_replay.py --bundle <path-to-uns_export.json>

所有执行在独立临时目录隔离完成，绝不污染 output/runtime/ 日常运行账本。
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import tempfile
from typing import Any

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from adapters.vc_replay import load_vc_export_bundle
from control_plane.service import ControlPlaneService
from core.errors import E_GOV_NON_PROD_FIELD_VERIFIED_FORBIDDEN
from core.governance import validate_governance
from ledger.audit import verify_audit_chain


def _ts_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _build_default_bundles() -> dict[str, dict[str, Any]]:
    now = _ts_now()
    return {
        "NORMAL": {
            "scenarioMode": "NORMAL",
            "environment": "vc",
            "dataOrigin": "simulation",
            "authorityStatus": "candidate_not_approved",
            "runtimeFrames": [
                {
                    "dataClass": "state",
                    "schemaVersion": "0.3.0",
                    "roleId": "role-tightening-03",
                    "assetId": "asset-nutrunner-07",
                    "packmlState": "Execute",
                    "qualityCode": "Good",
                    "dataOrigin": "simulation",
                    "authorityStatus": "candidate_not_approved",
                    "occurredAt": now,
                    "receivedAt": now,
                },
                {
                    "dataClass": "metric",
                    "schemaVersion": "0.3.0",
                    "pointId": "pt-torque-nm",
                    "value": 32.1,
                    "unit": "N·m",
                    "sequenceNumber": 1,
                    "qualityCode": "Good",
                    "roleId": "role-tightening-03",
                    "assetId": "asset-nutrunner-07",
                    "dataOrigin": "simulation",
                    "authorityStatus": "candidate_not_approved",
                    "occurredAt": now,
                    "receivedAt": now,
                },
                {
                    "dataClass": "metric",
                    "schemaVersion": "0.3.0",
                    "pointId": "pt-helium-leak-rate",
                    "value": 2.5e-9,
                    "unit": "Pa·m3/s",
                    "sequenceNumber": 2,
                    "qualityCode": "Good",
                    "roleId": "role-tightening-03",
                    "assetId": "asset-helium-02",
                    "dataOrigin": "simulation",
                    "authorityStatus": "candidate_not_approved",
                    "occurredAt": now,
                    "receivedAt": now,
                },
            ],
            "cloudEvents": [
                {
                    "type": "ProcessParameterRecorded",
                    "data": {"torque": 32.1, "heliumLeakRate": 2.5e-9},
                }
            ],
        },
        "TORQUE_OUT_OF_TOLERANCE": {
            "scenarioMode": "TORQUE_OUT_OF_TOLERANCE",
            "environment": "vc",
            "dataOrigin": "simulation",
                    "authorityStatus": "candidate_not_approved",
            "runtimeFrames": [
                {
                    "dataClass": "metric",
                    "schemaVersion": "0.3.0",
                    "pointId": "pt-torque-nm",
                    "value": 35.8,
                    "unit": "N·m",
                    "sequenceNumber": 3,
                    "qualityCode": "Good",
                    "roleId": "role-tightening-03",
                    "assetId": "asset-nutrunner-07",
                    "dataOrigin": "simulation",
                    "authorityStatus": "candidate_not_approved",
                    "occurredAt": now,
                    "receivedAt": now,
                }
            ],
            "cloudEvents": [],
        },
        "ASSET_SWAP_08": {
            "scenarioMode": "ASSET_SWAP_08",
            "environment": "vc",
            "dataOrigin": "simulation",
            "authorityStatus": "candidate_not_approved",
            "runtimeFrames": [
                {
                    "dataClass": "metric",
                    "schemaVersion": "0.3.0",
                    "pointId": "pt-torque-nm",
                    "value": 32.05,
                    "unit": "N·m",
                    "sequenceNumber": 4,
                    "qualityCode": "Good",
                    "roleId": "role-tightening-03",
                    "assetId": "asset-nutrunner-08",
                    "dataOrigin": "simulation",
                    "authorityStatus": "candidate_not_approved",
                    "occurredAt": now,
                    "receivedAt": now,
                }
            ],
            "cloudEvents": [],
        },
    }


def _discover_latest_bundles(bundle_dir: Path) -> dict[str, Path]:
    """扫描目录中 uns_export_*.json，按 scenarioMode 选取文件名时间戳最新的一份。"""
    candidates: dict[str, list[tuple[int, Path]]] = {}
    for p in sorted(bundle_dir.glob("uns_export_*.json")):
        try:
            data = load_vc_export_bundle(p)
        except Exception:
            continue
        mode = str(data.get("scenarioMode") or "").strip()
        if not mode:
            continue
        stem_tail = p.stem.rsplit("_", 1)[-1]
        ts_rank = int(stem_tail) if stem_tail.isdigit() else int(p.stat().st_mtime_ns)
        candidates.setdefault(mode, []).append((ts_rank, p))
    return {mode: max(items, key=lambda x: x[0])[1] for mode, items in candidates.items()}


def run_verification(
    *,
    bundle_path: Path | None = None,
    bundle_dir: Path | None = None,
    publish_emqx: bool = False,
    report_out: Path | None = None,
) -> dict[str, Any]:
    scope = (
        "external_bundle_dir"
        if bundle_dir is not None
        else ("external_bundle" if bundle_path is not None else "builtin_vc_suite_and_bug_guards")
    )
    report: dict[str, Any] = {
        "generatedAt": _ts_now(),
        "verificationScope": scope,
        "overall_passed": True,
        "checks": {},
    }

    def record(name: str, passed: bool, details: Any) -> None:
        report["checks"][name] = {"passed": passed, "details": details}
        if not passed:
            report["overall_passed"] = False

    with tempfile.TemporaryDirectory() as tmp_str:
        svc = ControlPlaneService(runtime_dir=Path(tmp_str), initial_env="vc")
        try:
            # 1. 上游 3 个已知 Bug 核心拦截图谱核验
            bug001 = svc.schema_validator.validate(
                "runtime/parameter.schema.json",
                {
                    "dataClass": "parameter",
                    "schemaVersion": "0.3.0",
                    "parameterSetRef": {"kind": "ProcessStandard", "id": "std-1", "revision": "rev-001"},
                    "values": {"k": 1},
                    "occurredAt": _ts_now(),
                    "receivedAt": _ts_now(),
                },
            )
            bug002 = svc.schema_validator.validate(
                "runtime/metric.schema.json",
                {
                    "dataClass": "metric",
                    "schemaVersion": "0.3.0",
                    "pointId": "pt-torque-nm",
                    "value": 32.1,
                    "unit": "N·m",
                    "sequenceNumber": 1,
                    "qualityCode": "Good",
                    "dataOrigin": "simulation",
                    "authorityStatus": "candidate_not_approved",
                    "occurredAt": _ts_now(),
                    "receivedAt": _ts_now(),
                    "sampledAt": _ts_now(),
                },
            )
            bug003 = validate_governance("simulation", "field_verified", environment="vc")
            bugs_ok = (
                not bug001.passed
                and not bug002.passed
                and not bug003.passed
                and bug003.has_code(E_GOV_NON_PROD_FIELD_VERIFIED_FORBIDDEN)
            )
            record(
                "upstream_bug_guards_001_002_003",
                bugs_ok,
                {
                    "bug001Rejected": not bug001.passed,
                    "bug002Rejected": not bug002.passed,
                    "bug003Rejected": not bug003.passed,
                },
            )

            # 导入受控工单形成冻结公差上下文
            orders, wo_rep = svc.import_sample_work_order_excel()
            record("work_order_context_loaded", wo_rep.passed and len(orders) == 1, {"orders": len(orders)})

            if bundle_dir is not None:
                discovered = _discover_latest_bundles(bundle_dir)
                required_modes = (
                    "NORMAL",
                    "TORQUE_OUT_OF_TOLERANCE",
                    "CLAMP_TIMEOUT_FAULT",
                    "ASSET_SWAP_08",
                )
                missing = [m for m in required_modes if m not in discovered]
                record(
                    "external_bundle_dir_discovery",
                    len(missing) == 0,
                    {
                        "bundleDir": str(bundle_dir),
                        "selectedFiles": {k: v.name for k, v in discovered.items()},
                        "missingScenarios": missing,
                    },
                )
                if not missing:
                    # 1. NORMAL
                    r_norm = svc.replay_vc_bundle(
                        load_vc_export_bundle(discovered["NORMAL"]), publish_to_emqx=publish_emqx
                    )
                    norm_by_pt = {m["pointId"]: m for m in r_norm["acceptedMetrics"]}
                    conns = {c["assetId"]: c for c in svc.list_asset_connections()["items"]}
                    norm_emqx_ok = (not publish_emqx) or (
                        r_norm["emqxPublish"]["brokerReachable"] is True
                        and r_norm["emqxPublish"]["failed"] == 0
                    )
                    norm_ok = (
                        r_norm["accepted"] is True
                        and r_norm["rejectedCount"] == 0
                        and r_norm["acceptedStateCount"] == 3
                        and r_norm["acceptedMetricCount"] == 3
                        and r_norm["ignoredSimplifiedCloudEventsCount"] == 1
                        and norm_by_pt["pt-torque-nm"]["resultCode"] == "PASS"
                        and norm_by_pt["pt-helium-leak-rate"]["resultCode"] == "FAIL"
                        and norm_by_pt["pt-helium-leak-rate"]["ncrId"] is not None
                        and conns["asset-nutrunner-07"]["status"] in ("RECEIVING", "STALE")
                        and conns["asset-nutrunner-07"]["sampleCount"] >= 2
                        and conns["asset-helium-02"]["status"] in ("RECEIVING", "STALE")
                        and conns["asset-helium-02"]["sampleCount"] >= 1
                        and norm_emqx_ok
                    )
                    record(
                        "external_normal_replay",
                        norm_ok,
                        {
                            "file": discovered["NORMAL"].name,
                            "replayResult": r_norm,
                            "connectionStatuses": {
                                k: {
                                    "status": conns[k]["status"],
                                    "sampleCount": conns[k]["sampleCount"],
                                    "lastSampleAt": conns[k]["lastSampleAt"],
                                }
                                for k in ("asset-nutrunner-07", "asset-helium-02")
                            },
                            "observations": [
                                "氦检漏口径差 20 倍：仿真导出正常值 4.2e-8 Pa·m3/s（仿真上限 1e-7），对照 CDM_UNS 样例工单上限 5e-9 触发 FAIL 并自动建 NCR。",
                                "pt-angle-deg=180.2 deg 因样例工单未配置转角公差，管道按默认兜底范围记录放行。",
                            ],
                        },
                    )

                    # 2. TORQUE_OUT_OF_TOLERANCE
                    r_oot = svc.replay_vc_bundle(
                        load_vc_export_bundle(discovered["TORQUE_OUT_OF_TOLERANCE"]),
                        publish_to_emqx=publish_emqx,
                    )
                    oot_by_pt = {m["pointId"]: m for m in r_oot["acceptedMetrics"]}
                    oot_emqx_ok = (not publish_emqx) or (
                        r_oot["emqxPublish"]["brokerReachable"] is True
                        and r_oot["emqxPublish"]["failed"] == 0
                    )
                    oot_ok = (
                        r_oot["accepted"] is True
                        and r_oot["rejectedCount"] == 0
                        and r_oot["acceptedStateCount"] == 3
                        and r_oot["acceptedMetricCount"] == 2
                        and r_oot["acceptedStates"][-1]["packmlState"] == "Holding"
                        and oot_by_pt["pt-torque-nm"]["resultCode"] == "FAIL"
                        and oot_by_pt["pt-torque-nm"]["ncrId"] is not None
                        and r_oot["ignoredSimplifiedCloudEventsCount"] == 1
                        and oot_emqx_ok
                    )
                    record(
                        "external_torque_oot_replay",
                        oot_ok,
                        {"file": discovered["TORQUE_OUT_OF_TOLERANCE"].name, "replayResult": r_oot},
                    )

                    # 3. CLAMP_TIMEOUT_FAULT
                    r_clamp = svc.replay_vc_bundle(
                        load_vc_export_bundle(discovered["CLAMP_TIMEOUT_FAULT"]),
                        publish_to_emqx=publish_emqx,
                    )
                    clamp_emqx_ok = (not publish_emqx) or (
                        r_clamp["emqxPublish"]["brokerReachable"] is True
                        and r_clamp["emqxPublish"]["failed"] == 0
                    )
                    clamp_ok = (
                        r_clamp["accepted"] is True
                        and r_clamp["rejectedCount"] == 0
                        and r_clamp["acceptedStateCount"] == 2
                        and r_clamp["acceptedMetricCount"] == 0
                        and r_clamp["acceptedStates"][0]["packmlState"] == "Starting"
                        and r_clamp["acceptedStates"][1]["packmlState"] == "Stopped"
                        and r_clamp["ignoredSimplifiedCloudEventsCount"] == 1
                        and clamp_emqx_ok
                    )
                    record(
                        "external_clamp_timeout_replay",
                        clamp_ok,
                        {
                            "file": discovered["CLAMP_TIMEOUT_FAULT"].name,
                            "replayResult": r_clamp,
                            "observations": [
                                "该故障场景目前仅输出 PackML Stopped 状态帧 + 简化 NonconformanceCreated 事件，未携带规范 alarm 运行帧，因此底座记录了停机状态但未自动生成夹紧超时 NCR（需后续补齐 alarm 运行帧契约）。"
                            ],
                        },
                    )

                    # 4. ASSET_SWAP_08 (DEC-04)
                    swap_bundle = load_vc_export_bundle(discovered["ASSET_SWAP_08"])
                    r_swap_before = svc.replay_vc_bundle(swap_bundle, publish_to_emqx=publish_emqx)
                    mismatch_pts = {m["pointId"] for m in r_swap_before["assetMismatches"]}
                    sw_stage = svc.stage_draft_role_mapping(
                        role_id="role-tightening-03",
                        asset_id="asset-nutrunner-08",
                        active=True,
                    )
                    sw_pub = svc.publish_draft()
                    r_swap_after = svc.replay_vc_bundle(swap_bundle, publish_to_emqx=publish_emqx)
                    after_by_pt = {m["pointId"]: m for m in r_swap_after["acceptedMetrics"]}
                    swap_emqx_ok = (not publish_emqx) or (
                        r_swap_after["emqxPublish"]["brokerReachable"] is True
                        and r_swap_after["emqxPublish"]["failed"] == 0
                    )
                    swap_ok = (
                        r_swap_before["accepted"] is True
                        and {"pt-torque-nm", "pt-angle-deg"}.issubset(mismatch_pts)
                        and sw_stage["staged"] is True
                        and sw_pub["published"] is True
                        and r_swap_after["accepted"] is True
                        and len(r_swap_after["assetMismatches"]) == 0
                        and after_by_pt["pt-torque-nm"]["resolvedAssetId"] == "asset-nutrunner-08"
                        and after_by_pt["pt-angle-deg"]["resolvedAssetId"] == "asset-nutrunner-08"
                        and after_by_pt["pt-helium-leak-rate"]["resolvedAssetId"] == "asset-helium-02"
                        and swap_emqx_ok
                    )
                    record(
                        "external_asset_swap_08_dec04",
                        swap_ok,
                        {
                            "file": discovered["ASSET_SWAP_08"].name,
                            "beforeSwapMismatches": r_swap_before["assetMismatches"],
                            "afterSwapMetrics": r_swap_after["acceptedMetrics"],
                            "emqxPublishAfterSwap": r_swap_after["emqxPublish"],
                        },
                    )

                    # 5. 账本与审计链完整性核验
                    overview = svc.ledger.get_ledger_overview()
                    audit_ok, audit_errors = verify_audit_chain(svc.ledger.conn)
                    record(
                        "ledger_audit_chain_integrity",
                        audit_ok and len(audit_errors) == 0 and overview["parameterRecordCount"] >= 11,
                        {
                            "auditChainValid": audit_ok,
                            "auditChainErrors": audit_errors,
                            "ledgerOverview": overview,
                        },
                    )
            elif bundle_path is not None:
                ext_bundle = load_vc_export_bundle(bundle_path)
                res = svc.replay_vc_bundle(ext_bundle, publish_to_emqx=publish_emqx)
                record("external_bundle_replay", res.get("accepted", False), res)
            else:
                bundles = _build_default_bundles()
                # 场景 A: NORMAL
                r_norm = svc.replay_vc_bundle(bundles["NORMAL"], publish_to_emqx=publish_emqx)
                conns = {c["assetId"]: c for c in svc.list_asset_connections()["items"]}
                norm_ok = (
                    r_norm["accepted"] is True
                    and r_norm["acceptedMetricCount"] == 2
                    and all(m["resultCode"] == "PASS" for m in r_norm["acceptedMetrics"])
                    and r_norm["ignoredSimplifiedCloudEventsCount"] == 1
                    and conns["asset-nutrunner-07"]["status"] == "RECEIVING"
                )
                record("vc_scenario_normal", norm_ok, r_norm)

                # 场景 B: TORQUE_OUT_OF_TOLERANCE -> 自动建 NCR
                r_oot = svc.replay_vc_bundle(bundles["TORQUE_OUT_OF_TOLERANCE"], publish_to_emqx=publish_emqx)
                oot_ok = (
                    r_oot["accepted"] is True
                    and r_oot["acceptedMetrics"][0]["resultCode"] == "FAIL"
                    and r_oot["acceptedMetrics"][0]["ncrId"] is not None
                )
                record("vc_scenario_torque_oot_ncr", oot_ok, r_oot)

                # 场景 C: ASSET_SWAP_08 -> 首次报告不一致，切换主备并发布后归属 nutrunner-08
                r_swap_before = svc.replay_vc_bundle(bundles["ASSET_SWAP_08"], publish_to_emqx=publish_emqx)
                sw_stage = svc.stage_draft_role_mapping(
                    role_id="role-tightening-03",
                    asset_id="asset-nutrunner-08",
                    active=True,
                )
                sw_pub = svc.publish_draft()
                r_swap_after = svc.replay_vc_bundle(bundles["ASSET_SWAP_08"], publish_to_emqx=publish_emqx)
                swap_ok = (
                    len(r_swap_before["assetMismatches"]) == 1
                    and sw_stage["staged"] is True
                    and sw_pub["published"] is True
                    and len(r_swap_after["assetMismatches"]) == 0
                    and r_swap_after["acceptedMetrics"][0]["resolvedAssetId"] == "asset-nutrunner-08"
                )
                record(
                    "vc_scenario_asset_swap_dec04",
                    swap_ok,
                    {
                        "beforeSwapMismatches": r_swap_before["assetMismatches"],
                        "afterSwapMetric": r_swap_after["acceptedMetrics"],
                    },
                )
        finally:
            svc.close()

    out_path = report_out or (ROOT_DIR / "output" / "vc_replay_verification_report.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="独立 vc/sim 回放与契约防呆核验 CLI")
    parser.add_argument("--bundle", type=Path, default=None, help="外部仿真导出的单个 uns_export_*.json 路径")
    parser.add_argument("--bundle-dir", type=Path, default=None, help="扫描外部仿真导出目录中 4 类最新场景包")
    parser.add_argument("--report-out", type=Path, default=None, help="自定义输出核验报告路径")
    parser.add_argument("--publish-emqx", action="store_true", help="将通过校验的运行帧转发至本地 EMQX")
    args = parser.parse_args()

    res = run_verification(
        bundle_path=args.bundle,
        bundle_dir=args.bundle_dir,
        publish_emqx=args.publish_emqx,
        report_out=args.report_out,
    )
    print(f"VC replay verification overall_passed={res['overall_passed']}")
    for k, v in res["checks"].items():
        tag = "PASS" if v["passed"] else "FAIL"
        print(f"  [{tag}] {k}")
    written = args.report_out or (ROOT_DIR / "output" / "vc_replay_verification_report.json")
    print(f"Report written to: {written}")
    return 0 if res["overall_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
