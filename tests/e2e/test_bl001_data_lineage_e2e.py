"""BL-001 数据归属与通道流向图真实浏览器 E2E 验收。"""

from __future__ import annotations

import pytest

from tests.e2e.support import seed_layout_scenario

pytestmark = pytest.mark.e2e


def test_data_lineage_swimlane_renders_and_switches_view_modes(live_app, page_factory, artifact_dir) -> None:
    base_url, _ids = live_app(seed_layout_scenario)
    page = page_factory(1440, 1000)
    page_errors: list[str] = []
    page.on("pageerror", lambda exc: page_errors.append(str(exc)))

    page.goto(base_url, wait_until="networkidle")
    page.click("#btnWsGovernance")
    page.wait_for_selector('[data-tab="gov-lineage"]')
    page.click('[data-tab="gov-lineage"]')
    page.wait_for_selector(".lineage-matrix-table")

    text = page.locator("#govLineageRoot").inner_text()
    assert "数据归属与通道流向图" in text
    assert "只读自动投影说明" in text
    assert "上泳道" in text and "下泳道" in text
    assert "生产工单" in text
    assert "已连通" not in text

    # 点击工单某个字段组列头，验证详情卡联动
    page.locator('[data-lineage-col="WorkOrder::plm_process"]').first.click()
    page.wait_for_selector("#lineageDetailCard")
    detail_text = page.locator("#lineageDetailCard").inner_text()
    assert "PLM 工艺路线与冻结公差" in detail_text
    assert "产品生命周期管理" in detail_text

    # 业务视角无横向溢出、隐藏技术标识
    assert page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1")
    assert page.locator("#lineageDetailCard .tech-only").first.evaluate("el => getComputedStyle(el).display") == "none"

    # 切至工程视角展开技术标识与折叠块
    page.click("#btnViewEngineering")
    page.wait_for_function("document.documentElement.getAttribute('data-view-mode') === 'engineering'")
    assert page.locator("#lineageDetailCard .tech-only").first.evaluate("el => getComputedStyle(el).display") != "none"
    assert page.locator("#lineageDetailCard details.tech-details").first.evaluate("el => el.open") is True

    page.screenshot(path=str(artifact_dir / "e2e-bl001-data-lineage.png"))
    assert not page_errors, page_errors
