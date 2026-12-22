"""启动 Phase 2 轻量配置运维控制面与试点工作台本地服务。"""

from __future__ import annotations

from pathlib import Path
import sys

import uvicorn

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))


def main() -> None:
    uvicorn.run("control_plane.app:app", host="127.0.0.1", port=8092, reload=False)


if __name__ == "__main__":
    main()
