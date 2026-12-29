"""BL-002 / v0.4 S3：离线渲染编排 CLI（只读快照 → PNG / report.html / render-manifest.json）。

硬边界：
- 仅执行随仓固定脚本 `scripts/blender_render_quality_report.py`，禁止传入任意脚本；
- 传递至渲染器的 `render-input.json` 严禁包含数据库路径、凭据或主密钥；
- 找不到 Blender 时明确返回 `BLENDER_NOT_FOUND` 且不留半成品目录；
- 全程不写入账本或审计链。
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import html
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
from typing import Any, Callable

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from control_plane.visualization import (
    BOUNDARY_TEXT,
    VisualizationError,
    build_product_visual_view,
    resolve_visual_assets_dir,
    sha256_bytes,
    sha256_file,
    validate_asset_bundle,
)

RENDER_SCHEMA_VERSION = "cdm-uns-visual-render/v1"
RENDER_PROFILE_VERSION = "visual-report-v1"
FIXED_BLENDER_SCRIPT = ROOT_DIR / "scripts" / "blender_render_quality_report.py"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"

RendererRunner = Callable[[dict[str, Any], Path, Path, float], str]


class RenderReportError(Exception):
    """离线渲染编排异常。"""

    def __init__(self, code: str, message: str, *, details: Any = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details


def resolve_blender_executable(explicit_exe: str | None = None) -> str:
    """解析顺序：--blender-exe → CDM_UNS_BLENDER_EXE → PATH 中的 blender。"""
    candidates: list[str] = []
    if explicit_exe:
        candidates.append(explicit_exe)
    env_exe = os.environ.get("CDM_UNS_BLENDER_EXE", "").strip()
    if env_exe:
        candidates.append(env_exe)
    which_exe = shutil.which("blender")
    if which_exe:
        candidates.append(which_exe)

    for cand in candidates:
        p = Path(cand)
        if p.is_file():
            return str(p.resolve())
        resolved = shutil.which(cand)
        if resolved:
            return resolved
    raise RenderReportError(
        "BLENDER_NOT_FOUND",
        "未在宿主机找到可用的 Blender 可执行文件（已检查参数、CDM_UNS_BLENDER_EXE 与 PATH）",
    )


def _validate_png_file(path: Path) -> tuple[int, int, str]:
    if not path.is_file():
        raise RenderReportError("RENDER_ARTIFACT_MISSING", f"缺少渲染输出图片：{path.name}")
    data = path.read_bytes()
    if len(data) < 24 or not data.startswith(PNG_MAGIC):
        raise RenderReportError("RENDER_ARTIFACT_INVALID", f"渲染输出不是有效 PNG：{path.name}")
    width, height = struct.unpack_from(">II", data, 16)
    if width <= 0 or height <= 0:
        raise RenderReportError("RENDER_ARTIFACT_INVALID", f"PNG 尺寸非法：{path.name} ({width}x{height})")
    return int(width), int(height), sha256_bytes(data)


def _default_blender_runner(
    blender_exe: str,
    render_input_path: Path,
    images_dir: Path,
    timeout_sec: float,
) -> str:
    cmd = [
        blender_exe,
        "--background",
        "--python",
        str(FIXED_BLENDER_SCRIPT),
        "--",
        "--input",
        str(render_input_path),
        "--output",
        str(images_dir),
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise RenderReportError("RENDER_TIMEOUT", f"Blender 渲染超时（>{timeout_sec}s）") from exc
    if proc.returncode != 0:
        raise RenderReportError(
            "BLENDER_RENDER_FAILED",
            f"Blender 子进程退出码非零：{proc.returncode}",
            details={"stderr": proc.stderr[-800:], "stdout": proc.stdout[-400:]},
        )
    ver_proc = subprocess.run(
        [blender_exe, "--version"],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    first_line = (ver_proc.stdout or "blender").splitlines()[0].strip() if ver_proc.returncode == 0 else "blender"
    return first_line or "blender"


def _build_report_html(
    *,
    view: dict[str, Any],
    quality_pkg: dict[str, Any],
    manifest: dict[str, Any],
) -> str:
    esc = html.escape
    status_label = {
        "pass": "合格",
        "failed": "超差 / 存在未关闭异常",
        "no_data": "暂无数据",
        "neutral": "纯结构示意",
    }
    imgs_html = "\n".join(
        f'<figure class="img-card"><img src="{esc(art["path"])}" alt="{esc(art["kind"])}" />'
        f'<figcaption>{esc(art["kind"])}（{art["width"]}×{art["height"]}，SHA-256: <code>{esc(art["sha256"][:16])}…</code>）</figcaption></figure>'
        for art in manifest["artifacts"]
    )
    nodes_rows = "\n".join(
        f'<tr><td>{esc(n["displayName"])}</td>'
        f'<td>{esc(status_label.get(n["status"], n["status"]))}</td>'
        f'<td>{len(n["refs"]["parameterRecordIds"])}</td>'
        f'<td>{len(n["refs"]["inspectionRecordIds"])}</td>'
        f'<td>{len(n["refs"]["materialConsumptionIds"])}</td>'
        f'<td>{len(n["refs"]["nonconformanceIds"])}</td></tr>'
        for n in view["nodes"]
    )
    missing_nodes = [n["displayName"] for n in view["nodes"] if n["status"] == "no_data"]
    failed_nodes = [n["displayName"] for n in view["nodes"] if n["status"] == "failed"]
    alerts_html = ""
    if failed_nodes or missing_nodes or manifest["warnings"]:
        alerts_html = (
            '<div class="alert-box">'
            f'<div><strong>异常 / 失败节点：</strong>{esc("、".join(failed_nodes) if failed_nodes else "无")}</div>'
            f'<div><strong>暂无数据节点：</strong>{esc("、".join(missing_nodes) if missing_nodes else "无")}</div>'
            f'<div><strong>渲染告警：</strong>{esc("；".join(manifest["warnings"]) if manifest["warnings"] else "无")}</div>'
            "</div>"
        )
    pkg_summary = quality_pkg.get("summary") or {}
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <title>单件质量可视化报告 · {esc(str(view["productSnId"]))}</title>
  <style>
    body {{ font-family: -apple-system, "Segoe UI", sans-serif; margin: 24px; color: #0f172a; background: #f8fafc; }}
    .card {{ background: #fff; border: 1px solid #cbd5e1; border-radius: 8px; padding: 16px; margin-bottom: 16px; }}
    .banner {{ background: #fef3c7; border: 1px solid #f59e0b; padding: 10px 14px; border-radius: 8px; margin-bottom: 16px; }}
    .alert-box {{ background: #fee2e2; border: 1px solid #ef4444; padding: 10px 14px; border-radius: 8px; margin-bottom: 16px; }}
    .img-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 12px; }}
    .img-card {{ margin: 0; border: 1px solid #cbd5e1; border-radius: 6px; padding: 8px; background: #fff; }}
    .img-card img {{ width: 100%; height: auto; display: block; }}
    table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
    th, td {{ border: 1px solid #cbd5e1; padding: 6px 8px; text-align: left; }}
    code {{ font-size: 12px; background: #f1f5f9; padding: 1px 4px; border-radius: 4px; }}
  </style>
</head>
<body>
  <h1>单件质量可视化报告</h1>
  <div class="banner"><strong>边界声明：</strong>{esc(manifest["boundary"])}</div>
  <div class="card">
    <div><strong>产品序列号：</strong>{esc(str(view["productSnId"]))} · <strong>工单号：</strong>{esc(str(view.get("workOrderCode") or "-"))} · <strong>产品编码：</strong>{esc(str(view.get("productCode") or "-"))}</div>
    <div><strong>质量包汇总：</strong>过程实测 {esc(str(pkg_summary.get("parameterCount", 0)))} 条 · 异常单 {esc(str(pkg_summary.get("ncrCount", 0)))} 条 · 质量门放行 {esc(str(pkg_summary.get("qualityGateCount", 0)))} 条</div>
    <div><strong>规范快照哈希：</strong><code>{esc(manifest["sourceSnapshotSha256"])}</code></div>
    <div><strong>质量包导出哈希：</strong><code>{esc(manifest["qualityPackageSha256"])}</code></div>
    <div><strong>模型资产：</strong><code>{esc(manifest["assetId"])}@{esc(manifest["assetVersion"])}</code> · <strong>渲染器：</strong>{esc(manifest["renderer"]["name"])} ({esc(manifest["renderer"]["version"])})</div>
  </div>
  {alerts_html}
  <div class="card"><h2>渲染视图</h2><div class="img-grid">{imgs_html}</div></div>
  <div class="card">
    <h2>节点状态与证据汇总</h2>
    <table>
      <thead><tr><th>工位 / 部件节点</th><th>派生状态</th><th>过程参数</th><th>质量检验</th><th>物料消耗</th><th>异常单</th></tr></thead>
      <tbody>{nodes_rows}</tbody>
    </table>
  </div>
</body>
</html>
"""


def render_quality_report(
    service: Any,
    product_sn_id: str,
    *,
    output_dir: str | Path,
    asset_id: str | None = None,
    assets_dir: str | Path | None = None,
    blender_exe: str | None = None,
    timeout_sec: float = 120.0,
    width: int = 1280,
    height: int = 800,
    renderer_runner: RendererRunner | None = None,
    renderer_name: str = "blender",
) -> dict[str, Any]:
    """只读生成单件质量可视化报告产物目录（失败时自动清理临时目录）。"""
    out_base = Path(output_dir).resolve()
    out_base.mkdir(parents=True, exist_ok=True)

    # 1. 只读读取视图与质量包（未找到 Blender 时提前报错，不落盘半成品）
    resolved_blender = ""
    if renderer_runner is None:
        resolved_blender = resolve_blender_executable(blender_exe)

    resolved_assets = resolve_visual_assets_dir(
        assets_dir=assets_dir,
        runtime_dir=getattr(service, "runtime_dir", None),
    )
    view = build_product_visual_view(
        service,
        product_sn_id,
        asset_id=asset_id,
        assets_dir=resolved_assets,
    )
    validated = validate_asset_bundle(
        resolved_assets,
        view["asset"]["assetId"],
        view["asset"]["assetVersion"],
    )
    quality_pkg = service.ledger.export_single_unit_quality_package(product_sn_id)

    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    run_id = f"{view['sourceSnapshotSha256'][:12]}-{ts}"
    final_dir = out_base / run_id
    tmp_dir = out_base / f"{run_id}.tmp"
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir)
    if final_dir.exists():
        run_id = f"{run_id}-{os.getpid()}"
        final_dir = out_base / run_id
        tmp_dir = out_base / f"{run_id}.tmp"

    images_dir = tmp_dir / "images"
    images_dir.mkdir(parents=True, exist_ok=True)

    # 仅传递脱敏后的视图模型与模型路径，严禁包含 DB 路径/凭据/主密钥
    render_input = {
        "schemaVersion": "cdm-uns-visual-render-input/v1",
        "productSnId": product_sn_id,
        "sourceSnapshotSha256": view["sourceSnapshotSha256"],
        "assetId": view["asset"]["assetId"],
        "assetVersion": view["asset"]["assetVersion"],
        "modelPath": str(validated["modelPath"]),
        "modelSha256": validated["modelSha256"],
        "bindingsSha256": validated["bindingsSha256"],
        "width": int(width),
        "height": int(height),
        "cameras": view["cameras"],
        "nodes": [
            {
                "nodeName": n["nodeName"],
                "displayName": n["displayName"],
                "target": n["target"],
                "status": n["status"],
                "cameraPreset": n["cameraPreset"],
            }
            for n in view["nodes"]
        ],
    }
    render_input_path = tmp_dir / "render-input.json"
    render_input_path.write_text(
        json.dumps(render_input, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    try:
        if renderer_runner is not None:
            renderer_version = renderer_runner(render_input, render_input_path, images_dir, timeout_sec)
        else:
            renderer_version = _default_blender_runner(
                resolved_blender, render_input_path, images_dir, timeout_sec
            )

        expected_files: list[tuple[str, str]] = [("overview", "overview.png")]
        for n in view["nodes"]:
            target = n.get("target") or {}
            if target.get("kind") == "workPoint" and target.get("workPointCode"):
                safe_wp = str(target["workPointCode"]).lower().replace("/", "-")
                expected_files.append((f"workPoint:{target['workPointCode']}", f"wp-{safe_wp}.png"))

        artifacts: list[dict[str, Any]] = []
        for kind_label, fname in expected_files:
            png_path = images_dir / fname
            if not png_path.is_file():
                raise RenderReportError("RENDER_ARTIFACT_MISSING", f"渲染未生成预期图片：{fname}")
            w, h, f_sha = _validate_png_file(png_path)
            artifacts.append(
                {
                    "kind": kind_label,
                    "path": f"images/{fname}",
                    "sha256": f_sha,
                    "width": w,
                    "height": h,
                }
            )

        script_sha = sha256_file(FIXED_BLENDER_SCRIPT) if FIXED_BLENDER_SCRIPT.is_file() else ""
        manifest = {
            "schemaVersion": RENDER_SCHEMA_VERSION,
            "productSnId": product_sn_id,
            "sourceSnapshotSha256": view["sourceSnapshotSha256"],
            "qualityPackageSha256": quality_pkg.get("packageSha256") or "",
            "qualityPackageGeneratedAt": quality_pkg.get("generatedAt") or "",
            "assetId": view["asset"]["assetId"],
            "assetVersion": view["asset"]["assetVersion"],
            "modelSha256": validated["modelSha256"],
            "bindingsSha256": validated["bindingsSha256"],
            "renderProfileVersion": RENDER_PROFILE_VERSION,
            "renderer": {
                "name": renderer_name,
                "version": str(renderer_version),
                "scriptSha256": script_sha,
            },
            "generatedAt": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "artifacts": artifacts,
            "warnings": [],
            "boundary": BOUNDARY_TEXT,
        }
        (tmp_dir / "render-manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        (tmp_dir / "report.html").write_text(
            _build_report_html(view=view, quality_pkg=quality_pkg, manifest=manifest),
            encoding="utf-8",
        )
        os.replace(tmp_dir, final_dir)
    except Exception:
        if tmp_dir.exists():
            shutil.rmtree(tmp_dir, ignore_errors=True)
        raise

    return {
        "runId": run_id,
        "outputDir": str(final_dir),
        "manifestPath": str(final_dir / "render-manifest.json"),
        "reportPath": str(final_dir / "report.html"),
        "inputPath": str(final_dir / "render-input.json"),
        "manifest": manifest,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="BL-002 单件质量可视化报告离线渲染命令（只读）")
    parser.add_argument("--product-sn", required=True, help="产品序列号 ID")
    parser.add_argument("--asset-id", default=None, help="显式指定 3D 资产 ID")
    parser.add_argument("--output-dir", required=True, help="输出目录")
    parser.add_argument("--runtime-dir", default=None, help="控制面运行目录（默认为项目 runtime）")
    parser.add_argument("--env", default="test", help="隔离环境名称（test/demo/vc）")
    parser.add_argument("--assets-dir", default=None, help="覆盖 3D 资产根目录")
    parser.add_argument("--blender-exe", default=None, help="显式指定 Blender 可执行文件路径")
    parser.add_argument("--timeout-sec", type=float, default=120.0, help="渲染超时时间（秒）")
    args = parser.parse_args(argv)

    from control_plane.service import ControlPlaneService

    svc = ControlPlaneService(
        runtime_dir=Path(args.runtime_dir) if args.runtime_dir else None,
        initial_env=args.env,
    )
    try:
        result = render_quality_report(
            svc,
            args.product_sn,
            output_dir=args.output_dir,
            asset_id=args.asset_id,
            assets_dir=args.assets_dir,
            blender_exe=args.blender_exe,
            timeout_sec=args.timeout_sec,
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (RenderReportError, VisualizationError) as exc:
        err_payload = {"errorCode": exc.code, "message": exc.message, "details": getattr(exc, "details", None)}
        print(json.dumps(err_payload, ensure_ascii=False), file=sys.stderr)
        return 2
    finally:
        svc.close()


if __name__ == "__main__":
    raise SystemExit(main())
