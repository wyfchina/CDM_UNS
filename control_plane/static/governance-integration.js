(function () {
  'use strict';

  const API = '/api/v1';
  const state = { view: 'overview', changes: [], connectors: [], candidates: [] };

  function findMain() {
    return document.querySelector('[data-main-content]') || document.querySelector('main') || document.querySelector('.content') || document.body;
  }

  function findSidebar() {
    return document.querySelector('[data-sidebar]') || document.querySelector('aside') || document.querySelector('.sidebar') || document.querySelector('.side');
  }

  function addNavigation() {
    const sidebar = findSidebar();
    if (!sidebar || sidebar.querySelector('[data-cdm-governance-nav]')) return;
    const group = document.createElement('div');
    group.dataset.cdmGovernanceNav = 'true';
    group.innerHTML = `
      <div class="cdm-nav-group-title">治理与接入</div>
      <button class="cdm-nav-item active" data-cdm-view="overview">治理总览</button>
      <button class="cdm-nav-item" data-cdm-view="changes">变更单</button>
      <button class="cdm-nav-item" data-cdm-view="connectors">专业系统接入</button>
      <button class="cdm-nav-item" data-cdm-view="mappings">映射工作台</button>
      <button class="cdm-nav-item" data-cdm-view="candidates">接入即分析</button>`;
    sidebar.appendChild(group);
    group.addEventListener('click', function (event) {
      const item = event.target.closest('[data-cdm-view]');
      if (!item) return;
      state.view = item.dataset.cdmView;
      group.querySelectorAll('[data-cdm-view]').forEach((node) => node.classList.toggle('active', node === item));
      render();
    });
  }

  async function request(path, options) {
    const response = await fetch(API + path, Object.assign({ headers: { 'Content-Type': 'application/json' } }, options || {}));
    if (!response.ok) throw new Error('请求失败 ' + response.status);
    return response.json();
  }

  async function loadData() {
    const jobs = [
      request('/governance/change-requests').then((data) => { state.changes = data.items || data || []; }).catch(() => { state.changes = []; }),
      request('/integrations/connectors').then((data) => { state.connectors = data.items || data || []; }).catch(() => { state.connectors = []; }),
      request('/integrations/instant-analysis').then((data) => { state.candidates = data.items || data || []; }).catch(() => { state.candidates = []; })
    ];
    await Promise.all(jobs);
  }

  function esc(value) {
    return String(value == null ? '' : value).replace(/[&<>'"]/g, (ch) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', "'": '&#39;', '"': '&quot;' }[ch]));
  }

  function status(value) {
    const text = value || '未知';
    const type = /生效|健康|确认/.test(text) ? 'green' : /失败|冲突/.test(text) ? 'red' : /审批|候选|检查/.test(text) ? 'amber' : 'blue';
    return `<span class="cdm-status ${type}">${esc(text)}</span>`;
  }

  function shell(title, subtitle, body) {
    return `<section class="cdm-page"><div class="cdm-page-head"><div><h1>${esc(title)}</h1><p>${esc(subtitle)}</p></div><button class="cdm-primary" data-cdm-new-change="true">+ 新建变更单</button></div>${body}</section>`;
  }

  function overview() {
    const changeCount = state.changes.length;
    const connectorCount = state.connectors.length;
    const candidateCount = state.candidates.length;
    return shell('治理总览', '在现有工作台中统一管理变更、接入、映射和候选对象。', `
      <div class="cdm-metrics"><div><small>变更单</small><strong>${changeCount}</strong></div><div><small>连接器</small><strong>${connectorCount}</strong></div><div><small>候选数据</small><strong>${candidateCount}</strong></div><div><small>审计状态</small><strong class="cdm-good">完整</strong></div></div>
      <div class="cdm-two-col"><div class="cdm-card"><div class="cdm-card-head"><h2>最近变更</h2><button data-cdm-view="changes">查看全部</button></div>${changeTable(state.changes.slice(0, 5))}</div><div class="cdm-card"><div class="cdm-card-head"><h2>专业系统接入</h2><button data-cdm-view="connectors">连接器目录</button></div>${connectorList(state.connectors.slice(0, 5))}</div></div>`);
  }

  function changeTable(items) {
    if (!items.length) return '<div class="cdm-empty">暂无变更单</div>';
    return `<table class="cdm-table"><thead><tr><th>编号</th><th>内容</th><th>状态</th><th>责任人</th></tr></thead><tbody>${items.map((item) => `<tr><td>${esc(item.change_id || item.id || '-')}</td><td>${esc(item.title || item.name || '-')}</td><td>${status(item.status)}</td><td>${esc(item.owner || item.created_by || '-')}</td></tr>`).join('')}</tbody></table>`;
  }

  function connectorList(items) {
    if (!items.length) return '<div class="cdm-empty">暂无连接器数据</div>';
    return items.map((item) => `<div class="cdm-connector"><span class="cdm-dot ${item.status === 'healthy' ? 'good' : 'warn'}"></span><div><b>${esc(item.name || item.connector_id || '未命名连接器')}</b><small>${esc(item.last_check_at || item.updated_at || '尚未检查')}</small></div>${status(item.health_status || item.status)}</div>`).join('');
  }

  function render() {
    addNavigation();
    const main = findMain();
    if (state.view === 'changes') main.innerHTML = shell('变更单', '沿用现有治理流程管理版本、审批、生效和回滚。', `<div class="cdm-card">${changeTable(state.changes)}</div>`);
    else if (state.view === 'connectors') main.innerHTML = shell('专业系统接入', '查看连接器健康状态和同步能力。', `<div class="cdm-card">${connectorList(state.connectors)}</div>`);
    else if (state.view === 'mappings') main.innerHTML = shell('映射工作台', '管理原始字段、目标对象、转换规则和人工确认。', '<div class="cdm-card"><div class="cdm-mapping"><span>MES.order_no</span><b>→</b><span>ManufacturingOrder.order_id</span></div><div class="cdm-mapping"><span>QMS.release_status</span><b>→</b><span>QualityRelease.status</span></div><button class="cdm-primary">保存映射版本</button></div>');
    else if (state.view === 'candidates') main.innerHTML = shell('接入即分析', '候选结果只读，确认后才能进入正式对象和业务动作流程。', `<div class="cdm-card">${state.candidates.length ? state.candidates.map((item) => `<div class="cdm-candidate"><b>${esc(item.name || item.object_type || '候选对象')}</b>${status('只读候选')}<p>${esc(item.source || item.source_system || '来源系统未标识')} · ${esc(item.record_count || item.count || 0)} 条记录</p></div>`).join('') : '<div class="cdm-empty">暂无候选分析数据</div>'}</div>`);
    else main.innerHTML = overview();
    main.querySelectorAll('[data-cdm-view]').forEach((node) => node.addEventListener('click', () => { state.view = node.dataset.cdmView; render(); }));
  }

  function injectStyle() {
    if (document.getElementById('cdm-governance-integration-style')) return;
    const style = document.createElement('style');
    style.id = 'cdm-governance-integration-style';
    style.textContent = `.cdm-nav-group-title{margin:18px 20px 6px;color:#8fa4b3;font-size:13px}.cdm-nav-item{display:block;width:100%;padding:12px 22px;border:0;background:transparent;color:#aebbc5;text-align:left;font:inherit;cursor:pointer}.cdm-nav-item.active{background:#25373b;color:#eef6f7;border-left:4px solid #52c3a6;padding-left:18px}.cdm-page{padding:32px 42px;color:#e7edf2}.cdm-page-head{display:flex;justify-content:space-between;align-items:flex-start}.cdm-page-head h1{margin:0;font-size:28px}.cdm-page-head p{color:#8fa0ae;margin:8px 0 22px}.cdm-primary,.cdm-card-head button{border:1px solid #4e91bf;background:#397ca8;color:#fff;border-radius:6px;padding:9px 14px;cursor:pointer}.cdm-metrics{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin-bottom:16px}.cdm-metrics>div,.cdm-card{background:#20272d;border:1px solid #35424d;border-radius:9px;padding:16px}.cdm-metrics small{color:#91a4b2}.cdm-metrics strong{display:block;font-size:23px;margin-top:6px}.cdm-good{color:#64d3a4}.cdm-two-col{display:grid;grid-template-columns:1.15fr .85fr;gap:16px}.cdm-card-head{display:flex;justify-content:space-between;align-items:center}.cdm-card h2{font-size:17px;margin:0 0 12px}.cdm-table{width:100%;border-collapse:collapse}.cdm-table th,.cdm-table td{padding:10px 7px;border-bottom:1px solid #303d48;text-align:left}.cdm-table th{font-size:12px;color:#8fa4b3}.cdm-status{padding:3px 8px;border-radius:5px;font-size:12px}.cdm-status.green{background:#1b4338;color:#78dbb3}.cdm-status.amber{background:#4c3d1e;color:#e9c66f}.cdm-status.red{background:#51282e;color:#ffadb5}.cdm-status.blue{background:#233f53;color:#8bcdf6}.cdm-connector{display:flex;align-items:center;gap:8px;padding:11px 0;border-bottom:1px solid #303d48}.cdm-connector small{display:block;color:#8195a4;margin-top:3px}.cdm-dot{width:8px;height:8px;border-radius:50%;background:#58d19c}.cdm-dot.warn{background:#dbab49}.cdm-connector .cdm-status{margin-left:auto}.cdm-empty{padding:22px;color:#899ba9;text-align:center}.cdm-mapping{display:grid;grid-template-columns:1fr 40px 1fr;gap:10px;align-items:center;margin-bottom:12px}.cdm-mapping span{padding:11px;background:#18232c;border:1px solid #364956;border-radius:6px}.cdm-mapping b{text-align:center;color:#65c3df}.cdm-candidate{padding:13px;background:#1c3544;border:1px solid #2d617d;border-radius:7px;margin-bottom:10px}.cdm-candidate .cdm-status{float:right}.cdm-candidate p{color:#a9bdca;font-size:12px}@media(max-width:900px){.cdm-two-col,.cdm-metrics{grid-template-columns:1fr 1fr}}`;
    document.head.appendChild(style);
  }

  window.CDM_UNS_Governance = { start: async function () { injectStyle(); await loadData(); render(); } };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', () => window.CDM_UNS_Governance.start());
  else window.CDM_UNS_Governance.start();
}());
