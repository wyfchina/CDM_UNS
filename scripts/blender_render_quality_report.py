"""Blender 4.x 离线渲染脚本（BL-002 / v0.4 S3）。

运行约束：
- 仅在 Blender Python 子进程内执行，禁止导入 sqlite3、ledger 或任何凭据模块；
- 仅接收 `--input <render-input.json>` 与 `--output <images_dir>`；
- 不打开数据库，不发送网络请求。
"""

from __future__ import annotations

import json
from pathlib import Path
import sys

STATUS_RGBA: dict[str, tuple[float, float, float, float]] = {
    "pass": (0.13, 0.77, 0.37, 1.0),
    "failed": (0.94, 0.27, 0.27, 1.0),
    "no_data": (0.58, 0.64, 0.72, 1.0),
    "neutral": (0.39, 0.45, 0.55, 1.0),
}


def _parse_args(argv: list[str]) -> tuple[Path, Path]:
    if "--" in argv:
        argv = argv[argv.index("--") + 1 :]
    input_path: str | None = None
    output_dir: str | None = None
    i = 0
    while i < len(argv):
        if argv[i] == "--input" and i + 1 < len(argv):
            input_path = argv[i + 1]
            i += 2
        elif argv[i] == "--output" and i + 1 < len(argv):
            output_dir = argv[i + 1]
            i += 2
        else:
            i += 1
    if not input_path or not output_dir:
        raise SystemExit("用法: blender --background --python blender_render_quality_report.py -- --input <json> --output <dir>")
    return Path(input_path), Path(output_dir)


def main() -> None:
    import bpy  # type: ignore[import-not-found]
    from mathutils import Vector  # type: ignore[import-not-found]

    input_path, output_dir = _parse_args(sys.argv[1:])
    payload = json.loads(input_path.read_text(encoding="utf-8"))
    output_dir.mkdir(parents=True, exist_ok=True)

    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(payload["modelPath"]))

    nodes_by_name = {n["nodeName"]: n for n in payload.get("nodes", [])}
    for obj in bpy.data.objects:
        if obj.type != "MESH" or obj.name not in nodes_by_name:
            continue
        status = str(nodes_by_name[obj.name].get("status") or "no_data")
        rgba = STATUS_RGBA.get(status, STATUS_RGBA["no_data"])
        mat = bpy.data.materials.new(name=f"Mat_{obj.name}_{status}")
        mat.use_nodes = True
        bsdf = mat.node_tree.nodes.get("Principled BSDF")
        if bsdf is not None:
            bsdf.inputs["Base Color"].default_value = rgba
        if obj.data.materials:
            obj.data.materials[0] = mat
        else:
            obj.data.materials.append(mat)

    light_data = bpy.data.lights.new(name="KeyLight", type="SUN")
    light_data.energy = 3.0
    light_obj = bpy.data.objects.new(name="KeyLight", object_data=light_data)
    bpy.context.collection.objects.link(light_obj)
    light_obj.location = (3.0, -3.0, 4.0)

    scene = bpy.context.scene
    scene.render.image_settings.file_format = "PNG"
    scene.render.resolution_x = int(payload.get("width", 1280))
    scene.render.resolution_y = int(payload.get("height", 800))

    cam_data = bpy.data.cameras.new(name="ReportCamera")
    cam_obj = bpy.data.objects.new(name="ReportCamera", object_data=cam_data)
    bpy.context.collection.objects.link(cam_obj)
    scene.camera = cam_obj

    cameras = {c["preset"]: c for c in payload.get("cameras", [])}
    render_jobs: list[tuple[str, str]] = [("overview.png", "overview")]
    for node in payload.get("nodes", []):
        target = node.get("target") or {}
        if target.get("kind") == "workPoint" and target.get("workPointCode"):
            preset = str(node.get("cameraPreset") or "overview")
            safe_wp = str(target["workPointCode"]).lower().replace("/", "-")
            render_jobs.append((f"wp-{safe_wp}.png", preset))

    for file_name, preset in render_jobs:
        cam_cfg = cameras.get(preset) or {"position": [0.0, 1.5, 2.5], "target": [0.0, 0.55, 0.0]}
        # glTF Y-up → Blender Z-up
        px, py, pz = cam_cfg["position"]
        tx, ty, tz = cam_cfg["target"]
        cam_obj.location = Vector((px, -pz, py))
        direction = Vector((tx, -tz, ty)) - cam_obj.location
        cam_obj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
        scene.render.filepath = str(output_dir / file_name)
        bpy.ops.render.render(write_still=True)


if __name__ == "__main__":
    main()
