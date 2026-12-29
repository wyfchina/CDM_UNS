"""Playwright E2E 测试共享夹具。"""

from __future__ import annotations

import os
import socket
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any, Callable

import pytest
import uvicorn

from control_plane.app import create_app


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_ready(base_url: str, timeout: float = 15.0) -> None:
    deadline = time.time() + timeout
    last_error: Exception | None = None
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"{base_url}/api/v1/health/live", timeout=1.5) as resp:
                if resp.status == 200:
                    return
        except Exception as exc:  # pragma: no cover - 启动探测重试
            last_error = exc
            time.sleep(0.05)
    raise RuntimeError(f"E2E 控制面启动超时: {base_url}: {last_error}")


@pytest.fixture()
def live_app(tmp_path: Path):
    """启动独立临时运行目录的真实 HTTP 控制面，返回 base_url 与种子数据。"""

    started: list[tuple[uvicorn.Server, threading.Thread]] = []

    def _start(seed: Callable[[Any], Any] | None = None) -> tuple[str, Any]:
        runtime_dir = tmp_path / f"runtime-{len(started)}"
        app = create_app(runtime_dir=runtime_dir, initial_env="test")
        seeded = seed(app.state.service.integrations) if seed else None
        port = _free_port()
        config = uvicorn.Config(
            app,
            host="127.0.0.1",
            port=port,
            log_level="warning",
            access_log=False,
        )
        server = uvicorn.Server(config)
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        started.append((server, thread))
        base_url = f"http://127.0.0.1:{port}"
        _wait_ready(base_url)
        return base_url, seeded

    yield _start

    # 给予刚关闭页面的 WebSocket 断开帧一点时间，避免 uvicorn shutdown 时触发 InvalidState 竞态警告
    time.sleep(0.25)
    for server, thread in started:
        server.should_exit = True
    for _, thread in started:
        thread.join(timeout=5)


@pytest.fixture(scope="session")
def browser():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:  # pragma: no cover - 可选依赖
        pytest.skip("未安装 playwright，跳过真实浏览器 E2E 测试")

    candidates = [
        Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
        Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
        Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
        Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
    ]
    executable = next((p for p in candidates if p.exists()), None)

    pw = sync_playwright().start()
    try:
        if executable:
            browser = pw.chromium.launch(executable_path=str(executable), headless=True)
        else:  # pragma: no cover - 依赖 Playwright 自带浏览器
            browser = pw.chromium.launch(headless=True)
    except Exception as exc:  # pragma: no cover - 环境缺失时跳过
        pw.stop()
        pytest.skip(f"未找到可用浏览器，跳过真实浏览器 E2E 测试: {exc}")

    yield browser
    browser.close()
    pw.stop()


@pytest.fixture()
def page_factory(browser):
    """创建独立浏览器上下文，避免 localStorage 身份状态跨测试污染。"""

    contexts = []

    def _new(width: int = 1440, height: int = 1000):
        context = browser.new_context(
            viewport={"width": width, "height": height},
            locale="zh-CN",
            accept_downloads=True,
        )
        page = context.new_page()
        page.set_default_timeout(12000)
        contexts.append(context)
        return page

    yield _new
    for context in contexts:
        context.close()


@pytest.fixture()
def artifact_dir(tmp_path: Path) -> Path:
    raw = os.environ.get("CDM_E2E_ARTIFACT_DIR", "").strip()
    target = Path(raw) if raw else tmp_path / "e2e-artifacts"
    target.mkdir(parents=True, exist_ok=True)
    return target