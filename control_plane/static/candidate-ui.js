/* 候选版新页面共用展示助手：统一业务语言徽标、错误框、时间与技术明细。 */
(function () {
  'use strict';

  const esc = (value) => String(value == null ? '' : value).replace(/[&<>"']/g, (ch) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[ch]));

  function badge(text, tone = 'muted') {
    return `<span class="badge ${esc(tone)}">${esc(text)}</span>`;
  }

  function statusTone(status) {
    const value = String(status || '').toUpperCase();
    if (/^(COMPLETED|SUCCEEDED|HEALTHY|ACTIVE|EFFECTIVE|CONFIRMED|ASSESSED|APPROVED)$/.test(value)) return 'ok';
    if (/^(FAILED|ERROR|BLOCKED|REJECTED|STALE|QUARANTINED|UNHEALTHY|OVER_CONSUMED)$/.test(value)) return 'danger';
    if (/^(RUNNING|PENDING|NEEDS_RECONCILIATION|SCHEDULED|SUBMITTED|DRAFT|OPEN|PARTIAL|WARNING|HOLD)$/.test(value)) return 'warn';
    if (/^(CONTAINED|CLOSED|ROLLED_BACK|SKIPPED|REVOKED|EXPIRED)$/.test(value)) return 'muted';
    return 'info';
  }

  function fmtTime(value) {
    if (!value) return '-';
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return String(value);
    return date.toLocaleString('zh-CN', { hour12: false });
  }

  function errorBox(err) {
    if (typeof renderApiErrorBox === 'function') return renderApiErrorBox(err);
    return `<div class="api-error-box">${esc(err && err.message ? err.message : '操作未完成，请稍后重试。')}</div>`;
  }

  function tech(title, innerHtml) {
    if (typeof renderTechDetails === 'function') return renderTechDetails(title, innerHtml);
    return `<details class="tech-details"><summary>${esc(title)}</summary><div class="tech-details-body">${innerHtml}</div></details>`;
  }

  function techJson(title, value) {
    const safe = typeof sanitizeTechValue === 'function' ? sanitizeTechValue(value) : value;
    return tech(title, `<pre class="code-box">${esc(JSON.stringify(safe, null, 2))}</pre>`);
  }

  function empty(text, hint = '') {
    return `<div class="empty-state"><div>${esc(text)}</div>${hint ? `<div class="hint">${esc(hint)}</div>` : ''}</div>`;
  }

  function listOrEmpty(items, renderFn, emptyText, emptyHint = '') {
    if (!Array.isArray(items) || !items.length) return empty(emptyText, emptyHint);
    return items.map(renderFn).join('');
  }

  function refreshTechDetails() {
    if (typeof renderTechDetails === 'function') renderTechDetails();
    const mode = document.documentElement.getAttribute('data-view-mode') || 'business';
    document.querySelectorAll('details.tech-details').forEach((details) => { details.open = mode === 'engineering'; });
  }

  function refreshActiveTabIf(tabId) {
    if (typeof switchMainTab !== 'function') return;
    const active = document.querySelector('.tab-panel.active');
    if (active && active.id === `tab-${tabId}`) switchMainTab(tabId);
  }

  function boundaryNote() {
    return `<div class="kv-box candidate-boundary" style="margin-top:14px;"><strong>候选版边界：</strong>当前仅代表模拟契约环境已验证，不代表任何客户真实系统已连通或现场验收完成；所有演示/仿真数据不得直接作为正式生产放行依据。</div>`;
  }

  window.UI = {
    esc, badge, statusTone, fmtTime, errorBox, tech, techJson, empty, listOrEmpty,
    refreshTechDetails, refreshActiveTabIf, boundaryNote,
  };
}());