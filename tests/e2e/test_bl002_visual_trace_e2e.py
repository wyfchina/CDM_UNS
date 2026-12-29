"""BL-002 / v0.4 单件 3D 履历真实浏览器 E2E 验收。"""

from __future__ import annotations

import pytest

from tests.e2e.support import seed_layout_scenario

pytestmark = pytest.mark.e2e


def _seed_visual_trace_product(integration) -> dict[str, str]:
    # 沿用既有 E2E fixture 机制启动 live_app，测试内再经由工作台接口造出试点 SN
    return seed_layout_scenario(integration)


def test_visual_trace_renders_3d_canvas_legend_and_node_interaction(live_app, page_factory, artifact_dir) -> None:
    base_url, _ids = live_app(_seed_visual_trace_product)
    page = page_factory(1440, 1000)
    page_errors: list[str] = []
    page.on("pageerror", lambda exc: page_errors.append(str(exc)))

    # 通过控制面工作台接口造出含合格扭矩与超标氦检漏（未关闭 NCR）的试点产品
    page.goto(base_url, wait_until="networkidle")
    res_ok = page.evaluate(
        """async () => {
          const r1 = await fetch('/api/v1/workbench/work-orders/import', { method: 'POST' });
          const r2 = await fetch('/api/v1/workbench/simulate', {
            method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify({mode:'normal_pass'})
          });
          const r3 = await fetch('/api/v1/workbench/simulate', {
            method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify({mode:'leak_fail'})
          });
          return r1.ok && r2.ok && r3.ok;
        }"""
    )
    assert res_ok is True

    page.click('[data-tab="visual-trace"]')
    page.wait_for_selector("#visualTraceCanvas")

    text = page.locator("#visualTraceRoot").inner_text()
    assert "单件 3D 履历" in text
    assert "3D 视图为账本快照的派生展示，不构成制造事实或质量裁定" in text
    assert "合格" in text and "超差 / 存在未关闭异常" in text and "暂无数据" in text
    assert "拧紧作业点" in text and "氦检漏作业点" in text

    # 点击氦检漏节点，确认右侧明细卡展示异常记录
    page.locator('button[data-visual-node="WorkPoint_HeliumLeak"]').click()
    page.wait_for_function(
        "document.getElementById('visualNodeDetail') && document.getElementById('visualNodeDetail').textContent.includes('氦检漏作业点')"
    )
    detail_text = page.locator("#visualNodeDetail").inner_text()
    assert "超差 / 存在未关闭异常" in detail_text
    assert "异常处置单" in detail_text

    # 确认无整页横向溢出、无脚本报错
    assert page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1")
    page.screenshot(path=str(artifact_dir / "e2e-bl002-visual-trace.png"))
    assert not page_errors, page_errors
