"""CDM_UNS 严格只读 MCP Server（stdio JSON-RPC 2.0 入口）。

用法：
  .\.venv\Scripts\python.exe scripts\run_readonly_mcp.py --env test
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from control_plane.mcp_readonly import ReadonlyMCPServer
from control_plane.service import ControlPlaneService


def main() -> int:
    parser = argparse.ArgumentParser(description="CDM_UNS 只读 MCP Server (stdio)")
    parser.add_argument("--env", default="test", choices=("test", "demo", "vc"), help="隔离环境名称")
    parser.add_argument("--runtime-dir", type=Path, default=None, help="运行态目录（默认 output/runtime）")
    args = parser.parse_args()

    svc = ControlPlaneService(runtime_dir=args.runtime_dir, initial_env=args.env)
    mcp = ReadonlyMCPServer(svc)
    try:
        for raw_line in sys.stdin:
            line = raw_line.strip()
            if not line:
                continue
            try:
                req = json.loads(line)
                resp = mcp.handle_jsonrpc(req)
            except Exception as exc:  # noqa: BLE001
                resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": str(exc)}}
            if resp is not None:
                sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
                sys.stdout.flush()
    finally:
        svc.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
