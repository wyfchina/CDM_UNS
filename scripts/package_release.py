"""生成候选版版本化部署包与校验清单（PC-7）。

用法：
  python scripts/package_release.py --output-dir output/releases --version 0.2.0
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from control_plane.release_package import build_release_package  # noqa: E402
from control_plane.version import APP_VERSION  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成 CDM/UNS 产品候选版版本化部署包")
    parser.add_argument("--output-dir", default="output/releases", help="输出目录（默认 output/releases）")
    parser.add_argument("--version", default=APP_VERSION, help=f"部署包版本（默认 {APP_VERSION}）")
    parser.add_argument("--label", default="product-candidate", help="包名前缀标签（默认 product-candidate）")
    args = parser.parse_args(argv)
    result = build_release_package(args.output_dir, version=args.version, label=args.label)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())