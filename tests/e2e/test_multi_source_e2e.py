"""v0.6 多源字段受控拼装：真实浏览器 E2E 回归与排版联动测试。"""

from __future__ import annotations

import pytest

from tests.e2e.support import (
    ERP_CONN,
    PLM_CONN,
    assembly_row,
    candidate_row,
    click_candidate_promote,
    open_integrations_candidates,
    seed_conflict_scenario,
    seed_layout_scenario,
    seed_origin_mix_scenario,
    seed_promotion_scenario,
    switch_identity,
)

pytestmark = pytest.mark.e2e


def _assert_no_clean_console_errors(page) -> None:
    # 403/409 是业务预期分支，不把浏览器网络面板记录当作页面脚本错误；
    # 这里只保留 pageerror 的严格检查入口，供需要时扩展。
    assert not getattr(page, "_e2e_page_errors", [])


def _attach_page_errors(page) -> None:
    page._e2e_page_errors = []
    page.on("pageerror", lambda exc: page._e2e_page_errors.append(str(exc)))


def test_promotion_stages_then_completes_and_links_provenance_panel(live_app, page_factory, artifact_dir):
    base_url, ids = live_app(seed_promotion_scenario)
    page = page_factory(1440, 1000)
    _attach_page_errors(page)
    open_integrations_candidates(page, base_url)

    # 1）操作员在候选详情点击提升：后端拒绝，页面不能误报成功或产生拼装记录
    page.click(f'[data-candidate-detail="{ids["erp"]}"]')
    page.wait_for_selector("#candidateDetailCard")
    card = page.locator("#candidateDetailCard")
    assert "只读候选" in card.inner_text()
    click_candidate_promote(page)
    page.wait_for_selector("#govIntegrationsRoot .api-error-box")
    error_text = page.locator("#govIntegrationsRoot .api-error-box").inner_text()
    assert "当前角色无权执行" in error_text
    assert "治理审批人" in error_text
    assert assembly_row(page, ids["wo_id"]).count() == 0
    assert "只读候选" in candidate_row(page, ids["erp"]).inner_text()

    # 2）切换治理审批人后提升 ERP 候选：ERP 先到，进入待拼齐
    switch_identity(page, "governance-approver", "治理审批人", "governance-approver")
    click_candidate_promote(page)
    staged_box = page.locator("#candidateDetailCard .ok-box", has_text="已送入拼装区")
    staged_box.wait_for()
    assert "PLM 工艺路线与冻结公差" in staged_box.inner_text()
    row = assembly_row(page, ids["wo_id"])
    row.wait_for()
    row_text = row.inner_text()
    assert "待拼齐" in row_text
    assert "PLM 工艺路线与冻结公差：待到达" in row_text
    assert "ERP 工单计划信息：已就绪" in row_text
    assert "已送入拼装待补齐" in candidate_row(page, ids["erp"]).inner_text()

    # 3）PLM 候选补齐：生成正式修订 rev-001，拼装面板与候选状态联动更新
    page.click(f'[data-candidate-detail="{ids["plm"]}"]')
    page.wait_for_function(
        """id => {
          const card = document.getElementById('candidateDetailCard');
          return card && card.textContent.includes(id);
        }""",
        arg=ids["plm"],
    )
    click_candidate_promote(page)
    promoted_box = page.locator("#candidateDetailCard .ok-box", has_text="已拼齐并生成正式修订")
    promoted_box.wait_for()
    page.wait_for_function(
        """woId => {
          const panel = [...document.querySelectorAll('#govIntegrationsRoot .card')].find((card) =>
            card.querySelector('h3') && card.querySelector('h3').textContent.includes('多源拼装进度与血缘'));
          const row = panel && [...panel.querySelectorAll('tr')].find((tr) => tr.textContent.includes(woId));
          return row && row.textContent.includes('已拼齐生效') && row.textContent.includes('rev-001');
        }""",
        arg=ids["wo_id"],
    )
    row = assembly_row(page, ids["wo_id"])
    row_text = row.inner_text()
    assert "已拼齐生效" in row_text
    assert "rev-001" in row_text
    assert "待到达" not in row_text
    assert "已转为正式对象" in candidate_row(page, ids["erp"]).inner_text()
    assert "已转为正式对象" in candidate_row(page, ids["plm"]).inner_text()

    # 4）查看血缘详情：面板内字段血缘、计算字段和版本联动展示
    row.locator("[data-assembly-detail]").click()
    page.wait_for_selector("#assemblyDetailCard")
    detail = page.locator("#assemblyDetailCard")
    detail_text = detail.inner_text()
    assert f"拼装血缘详情 · {ids['wo_id']}" in detail_text
    assert "已拼齐生效" in detail_text
    assert "rev-001" in detail_text
    assert "ERP 权威写入" in detail_text and "PLM 权威写入" in detail_text
    assert "系统自动计算（只读）" in detail_text
    assert "生产工单号" in detail_text and "WO-E2E-PROMO-001" in detail_text
    assert "计划数量" in detail_text and "10" in detail_text
    assert "采用工艺路线" in detail_text
    assert "公差规格数量" in detail_text and "2" in detail_text
    assert "冻结公差规格" in detail_text
    order_status_row = detail.locator("tbody tr", has_text="工单状态").inner_text()
    assert "已下达" in order_status_row and "以正式修订为准" not in order_status_row

    # 业务视角默认隐藏技术编码；切到工程视角后技术折叠块展开
    assert page.locator("#assemblyDetailCard .tech-only").first.evaluate("el => getComputedStyle(el).display") == "none"
    page.click("#btnViewEngineering")
    page.wait_for_function("document.documentElement.getAttribute('data-view-mode') === 'engineering'")
    assert page.locator("#assemblyDetailCard .tech-only").first.evaluate("el => getComputedStyle(el).display") != "none"
    assert page.locator("#assemblyDetailCard details.tech-details").first.evaluate("el => el.open") is True
    detail.scroll_into_view_if_needed()
    page.screenshot(path=str(artifact_dir / "e2e-promotion-provenance-engineering.png"))

    page.click("#btnViewBusiness")
    page.wait_for_function("document.documentElement.getAttribute('data-view-mode') === 'business'")
    _assert_no_clean_console_errors(page)


def test_conflict_quarantine_notice_authorization_and_resolution_linkage(live_app, page_factory, artifact_dir):
    base_url, ids = live_app(seed_conflict_scenario)
    page = page_factory(1440, 1000)
    _attach_page_errors(page)
    open_integrations_candidates(page, base_url)
    switch_identity(page, "governance-approver", "治理审批人", "governance-approver")

    # 1）同版本不同内容冲突：409 后页面显示隔离编号、候选隔离状态和冲突拼装行
    page.click(f'[data-candidate-detail="{ids["keep"]}"]')
    page.wait_for_selector("#candidateDetailCard")
    click_candidate_promote(page)
    page.wait_for_selector("#govIntegrationsRoot .api-error-box")
    error_text = page.locator("#govIntegrationsRoot .api-error-box").inner_text()
    assert "同一版本号下的内容与已生效版本不一致" in error_text
    assert "erp_plan" not in error_text
    page.wait_for_function(
        """woId => {
          const panel = [...document.querySelectorAll('#govIntegrationsRoot .card')].find((card) =>
            card.querySelector('h3') && card.querySelector('h3').textContent.includes('多源拼装进度与血缘'));
          const row = panel && [...panel.querySelectorAll('tr')].find((tr) => tr.textContent.includes(woId));
          return row && row.textContent.includes('存在冲突待裁决');
        }""",
        arg=ids["keep_id"],
    )
    integration_text = page.locator("#govIntegrationsRoot").inner_text()
    assert "本次数据已进入隔离区" in integration_text
    assert "隔离编号" in integration_text
    assert "已隔离" in candidate_row(page, ids["keep"]).inner_text()
    assert "存在冲突待裁决" in assembly_row(page, ids["keep_id"]).inner_text()

    # 2）打开冲突血缘详情：三段式说明、裁决理由输入、两个裁决动作齐全
    assembly_row(page, ids["keep_id"]).locator("[data-assembly-detail]").click()
    page.wait_for_selector("#assemblyDetailCard")
    detail = page.locator("#assemblyDetailCard")
    detail_text = detail.inner_text()
    assert "存在冲突待裁决" in detail_text
    assert "什么时候触发" in detail_text
    assert "系统会做什么" in detail_text
    assert "现场怎么处理" in detail_text
    assert "dataOrigin=" not in detail_text
    assert "同一版本号下的内容与已生效版本不一致" in detail_text
    # 本地修复回归：冲突卡片展示来源系统、字段组及逐字段前后值差异表
    assert "冲突来源系统" in detail_text
    assert "企业资源计划系统" in detail_text
    assert "冲突字段组" in detail_text
    assert "当前生效值" in detail_text and "本次传入值" in detail_text
    hash_row = detail.locator("tbody tr", has_text="冻结公差指纹").inner_text()
    assert "…" in hash_row
    assert detail.locator("#assemblyResolveReason").count() == 1
    keep_btn = detail.locator('[data-assembly-resolve="KEEP_CURRENT_ACTIVE"]')
    accept_btn = detail.locator('[data-assembly-resolve="ACCEPT_INCOMING_AS_NEXT_REVISION"]')
    assert keep_btn.is_enabled() and accept_btn.is_enabled()
    detail.scroll_into_view_if_needed()
    page.screenshot(path=str(artifact_dir / "e2e-conflict-three-step-panel.png"))

    # 3）只读审计角色不可裁决：页面给出业务化越权说明，不改变冲突状态
    switch_identity(page, "auditor", "只读审计", "auditor-1")
    keep_btn = page.locator('#assemblyDetailCard [data-assembly-resolve="KEEP_CURRENT_ACTIVE"]')
    keep_btn.click()
    denied = page.locator("#assemblyDetailCard .api-error-box", has_text="当前角色无权执行")
    denied.wait_for()
    assert "裁决多源拼装冲突" in denied.inner_text()
    assert "治理审批人" in denied.inner_text()
    assert "存在冲突待裁决" in page.locator("#assemblyDetailCard").inner_text()

    # 4）治理审批人保留当前有效版本：冲突解除、版本保持 rev-001
    switch_identity(page, "governance-approver", "治理审批人", "governance-approver")
    page.locator('#assemblyDetailCard [data-assembly-resolve="KEEP_CURRENT_ACTIVE"]').click()
    kept = page.locator("#assemblyDetailCard .ok-box", has_text="已保留当前有效版本")
    kept.wait_for()
    page.wait_for_function(
        """woId => {
          const panel = [...document.querySelectorAll('#govIntegrationsRoot .card')].find((card) =>
            card.querySelector('h3') && card.querySelector('h3').textContent.includes('多源拼装进度与血缘'));
          const row = panel && [...panel.querySelectorAll('tr')].find((tr) => tr.textContent.includes(woId));
          return row && row.textContent.includes('已拼齐生效') && row.textContent.includes('rev-001');
        }""",
        arg=ids["keep_id"],
    )
    detail_text = page.locator("#assemblyDetailCard").inner_text()
    assert "已拼齐生效" in detail_text
    assert "rev-001" in detail_text
    assert "rev-002" not in detail_text.split("最新正式修订")[1][:30]

    # 5）第二条冲突：未填写理由不能接受新修订；填写理由后生成 rev-002
    page.click(f'[data-candidate-detail="{ids["accept"]}"]')
    page.wait_for_function(
        """id => {
          const card = document.getElementById('candidateDetailCard');
          return card && card.textContent.includes(id);
        }""",
        arg=ids["accept"],
    )
    click_candidate_promote(page)
    page.wait_for_selector("#govIntegrationsRoot .api-error-box")
    page.wait_for_function(
        """woId => {
          const panel = [...document.querySelectorAll('#govIntegrationsRoot .card')].find((card) =>
            card.querySelector('h3') && card.querySelector('h3').textContent.includes('多源拼装进度与血缘'));
          const row = panel && [...panel.querySelectorAll('tr')].find((tr) => tr.textContent.includes(woId));
          return row && row.textContent.includes('存在冲突待裁决');
        }""",
        arg=ids["accept_id"],
    )
    assembly_row(page, ids["accept_id"]).locator("[data-assembly-detail]").click()
    page.wait_for_function(
        """woId => {
          const card = document.getElementById('assemblyDetailCard');
          return card && card.textContent.includes(woId) && card.textContent.includes('存在冲突待裁决');
        }""",
        arg=ids["accept_id"],
    )
    accept_btn = page.locator('#assemblyDetailCard [data-assembly-resolve="ACCEPT_INCOMING_AS_NEXT_REVISION"]')
    accept_btn.click()
    blank_reason = page.locator("#assemblyDetailCard .api-error-box", has_text="必须填写裁决理由")
    blank_reason.wait_for()
    assert "rev-002" not in assembly_row(page, ids["accept_id"]).inner_text()

    page.fill("#assemblyResolveReason", "经质量与工艺会签，采用新计划数量")
    page.locator('#assemblyDetailCard [data-assembly-resolve="ACCEPT_INCOMING_AS_NEXT_REVISION"]').click()
    accepted = page.locator("#assemblyDetailCard .ok-box", has_text="已确认以本次片段生成新的正式修订")
    accepted.wait_for()
    page.wait_for_function(
        """woId => {
          const panel = [...document.querySelectorAll('#govIntegrationsRoot .card')].find((card) =>
            card.querySelector('h3') && card.querySelector('h3').textContent.includes('多源拼装进度与血缘'));
          const row = panel && [...panel.querySelectorAll('tr')].find((tr) => tr.textContent.includes(woId));
          return row && row.textContent.includes('已拼齐生效') && row.textContent.includes('rev-002');
        }""",
        arg=ids["accept_id"],
    )
    detail_text = page.locator("#assemblyDetailCard").inner_text()
    assert "rev-002" in detail_text
    assert "计划数量" in detail_text and "777" in detail_text
    assert "已转为正式对象" in candidate_row(page, ids["accept"]).inner_text()
    page.screenshot(path=str(artifact_dir / "e2e-conflict-resolved-rev002.png"))
    _assert_no_clean_console_errors(page)


def test_origin_mix_redline_blocks_accept_in_ui(live_app, page_factory, artifact_dir):
    base_url, ids = live_app(seed_origin_mix_scenario)
    page = page_factory(1440, 1000)
    _attach_page_errors(page)
    open_integrations_candidates(page, base_url)
    switch_identity(page, "governance-approver", "治理审批人", "governance-approver")

    page.click(f'[data-candidate-detail="{ids["plm"]}"]')
    page.wait_for_selector("#candidateDetailCard")
    click_candidate_promote(page)
    page.wait_for_selector("#govIntegrationsRoot .api-error-box")
    error_text = page.locator("#govIntegrationsRoot .api-error-box").inner_text()
    assert "生产数据与仿真演示数据禁止混合拼装" in error_text
    assert "dataOrigin" not in error_text
    assert "erp_plan" not in error_text
    assert "本次数据已进入隔离区" in page.locator("#govIntegrationsRoot").inner_text()

    page.wait_for_function(
        """woId => {
          const panel = [...document.querySelectorAll('#govIntegrationsRoot .card')].find((card) =>
            card.querySelector('h3') && card.querySelector('h3').textContent.includes('多源拼装进度与血缘'));
          const row = panel && [...panel.querySelectorAll('tr')].find((tr) => tr.textContent.includes(woId));
          return row && row.textContent.includes('存在冲突待裁决');
        }""",
        arg=ids["wo_id"],
    )
    assembly_row(page, ids["wo_id"]).locator("[data-assembly-detail]").click()
    page.wait_for_selector("#assemblyDetailCard")
    detail = page.locator("#assemblyDetailCard")
    detail_text = detail.inner_text()
    assert "生产数据与仿真演示数据混拼" in detail_text
    assert "禁止确认生成新修订" in detail_text
    assert detail.locator('[data-assembly-resolve="KEEP_CURRENT_ACTIVE"]').is_enabled()
    assert detail.locator('[data-assembly-resolve="ACCEPT_INCOMING_AS_NEXT_REVISION"]').is_disabled()
    detail.scroll_into_view_if_needed()
    page.screenshot(path=str(artifact_dir / "e2e-origin-mix-redline.png"))
    _assert_no_clean_console_errors(page)


@pytest.mark.parametrize(
    ("width", "height", "label"),
    [(1440, 1000, "desktop-1440"), (1280, 900, "desktop-1280"), (390, 844, "mobile-390")],
)
def test_layout_linkage_and_horizontal_scroll_by_viewport(live_app, page_factory, artifact_dir, width, height, label):
    base_url, ids = live_app(seed_layout_scenario)
    page = page_factory(width, height)
    _attach_page_errors(page)
    open_integrations_candidates(page, base_url)

    # 打开一条冲突拼装详情，让血缘/冲突卡片与表格同时处于页面中
    assembly_row(page, ids["keep_id"]).locator("[data-assembly-detail]").click()
    page.wait_for_selector("#assemblyDetailCard")

    # 顶栏：核心岗位切换与工作面切换不能被裁切；窄屏时允许状态区横向滚动
    page.locator("#btnWsGovernance").scroll_into_view_if_needed()
    topbar = page.evaluate(
        """() => {
          const bar = document.querySelector('.topbar');
          const brand = bar.querySelector('.brand');
          const cluster = bar.querySelector('.status-cluster');
          const rect = (sel) => {
            const el = document.querySelector(sel);
            const r = el.getBoundingClientRect();
            return {left: r.left, right: r.right, width: r.width, display: getComputedStyle(el).display};
          };
          return {
            viewportWidth: window.innerWidth,
            barSW: bar.scrollWidth,
            barCW: bar.clientWidth,
            brandSW: brand.scrollWidth,
            brandCW: brand.clientWidth,
            clusterOverflowX: getComputedStyle(cluster).overflowX,
            clusterSW: cluster.scrollWidth,
            clusterCW: cluster.clientWidth,
            wsFactory: rect('#btnWsFactory'),
            wsGovernance: rect('#btnWsGovernance'),
            identity: rect('#identitySelect'),
          };
        }"""
    )
    assert topbar["wsGovernance"]["display"] != "none"
    assert topbar["wsGovernance"]["left"] >= -1
    assert topbar["wsGovernance"]["right"] <= topbar["viewportWidth"] + 1
    if width <= 760:
        assert topbar["clusterOverflowX"] in ("auto", "scroll")
        assert topbar["barSW"] <= topbar["barCW"] + 1
    else:
        assert topbar["barSW"] <= topbar["barCW"] + 1
        assert topbar["identity"]["right"] <= topbar["viewportWidth"] + 1

    # 主内容区：有可用宽度、文档无横向溢出、卡片不超出主区域、表格由 table-wrap 承担横向滚动
    metrics = page.evaluate(
        """() => {
          const de = document.documentElement;
          const main = document.querySelector('.main-scroll');
          const mainRect = main.getBoundingClientRect();
          const cards = [...document.querySelectorAll('#govIntegrationsRoot .card')].map((el) => {
            const r = el.getBoundingClientRect();
            return {left: r.left, right: r.right, width: r.width};
          });
          const wraps = [...document.querySelectorAll('#govIntegrationsRoot .table-wrap')].map((el) => {
            const r = el.getBoundingClientRect();
            return {
              cw: el.clientWidth,
              sw: el.scrollWidth,
              overflowX: getComputedStyle(el).overflowX,
              left: r.left,
              right: r.right,
            };
          });
          return {
            docSW: de.scrollWidth,
            docCW: de.clientWidth,
            mainLeft: mainRect.left,
            mainRight: mainRect.right,
            mainWidth: mainRect.width,
            mainSW: main.scrollWidth,
            mainCW: main.clientWidth,
            cards,
            wraps,
          };
        }"""
    )
    assert metrics["docSW"] <= metrics["docCW"] + 1
    if width <= 760:
        assert metrics["mainWidth"] >= 290
    else:
        assert metrics["mainWidth"] >= 900
    assert metrics["mainSW"] <= metrics["mainCW"] + 1
    for card in metrics["cards"]:
        assert card["width"] > 0
        assert card["left"] >= metrics["mainLeft"] - 1
        assert card["right"] <= metrics["mainRight"] + 1
    assert metrics["wraps"], "应至少存在表格包装容器"
    for wrap in metrics["wraps"]:
        if wrap["sw"] > wrap["cw"] + 1:
            assert wrap["overflowX"] in ("auto", "scroll"), wrap
        assert wrap["right"] <= metrics["mainRight"] + 1

    # 关键交互控件在当前视口可见且可操作（滚动到控件后）
    keep_btn = page.locator('#assemblyDetailCard [data-assembly-resolve="KEEP_CURRENT_ACTIVE"]')
    keep_btn.scroll_into_view_if_needed()
    assert keep_btn.is_visible() and keep_btn.is_enabled()
    assert page.locator("#assemblyResolveReason").is_visible()
    page.screenshot(path=str(artifact_dir / f"e2e-layout-{label}.png"))

    # 分级验证弹窗：视口内显示、内容超出时可内部滚动
    page.locator("#btnValidationNotice").scroll_into_view_if_needed()
    page.click("#btnValidationNotice")
    modal = page.locator("#validationModal")
    modal.wait_for(state="visible")
    dialog = modal.locator(".modal-dialog")
    box = dialog.bounding_box()
    assert box is not None
    assert box["y"] >= -1
    assert box["y"] + box["height"] <= height + 1
    scroll_metrics = dialog.evaluate(
        """el => {
          const before = el.scrollTop;
          el.scrollTop = Math.max(40, Math.min(el.scrollHeight - el.clientHeight, 120));
          return {
            overflowY: getComputedStyle(el).overflowY,
            scrollHeight: el.scrollHeight,
            clientHeight: el.clientHeight,
            before,
            after: el.scrollTop,
          };
        }"""
    )
    assert scroll_metrics["overflowY"] in ("auto", "scroll")
    if scroll_metrics["scrollHeight"] > scroll_metrics["clientHeight"] + 1:
        assert scroll_metrics["after"] > scroll_metrics["before"]
    page.screenshot(path=str(artifact_dir / f"e2e-layout-{label}-validation-modal.png"))
    page.click("#btnCloseValidationModal")

    _assert_no_clean_console_errors(page)