(function () {
  'use strict';
  const state = { changes: [], connectors: [], datasets: [], mappings: [], analysis: null, loaded: false, integrationTab: 'connectors' };
  const esc = (v) => String(v == null ? '' : v).replace(/[&<>"']/g, (c) => ({ '&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;' }[c]));
  const status = (v) => {
    const t = v || '未知';
    const cls = /生效|健康|确认/.test(t) ? 'ok' : /失败|冲突/.test(t) ? 'danger' : /审批|候选|检查/.test(t) ? 'warn' : 'muted';
    return `<span class="badge ${cls}">${esc(t)}</span>`;
  };
  async function api(path, options) {
    const r = await fetch(path, Object.assign({ headers: { 'Content-Type': 'application/json' } }, options || {}));
    const body = await r.json();
    if (!r.ok) throw new Error(body.detail || `请求失败 ${r.status}`);
    return body;
  }
  async function load() {
    const [changes, connectors, datasets, mappings, analysis] = await Promise.allSettled([
      api('/api/v1/governance/change-requests'),
      api('/api/v1/integrations/connectors'),
      Promise.resolve({ items: [] }),
      api('/api/v1/integrations/mappings'),
      api('/api/v1/integrations/instant-analysis')
    ]);
    const asList = (value, keys) => {
      if (Array.isArray(value)) return value;
      for (const key of keys) if (Array.isArray(value && value[key])) return value[key];
      return [];
    };
    state.changes = changes.status === 'fulfilled' ? asList(changes.value, ['items', 'changeRequests']) : [];
    state.connectors = connectors.status === 'fulfilled' ? asList(connectors.value, ['items', 'connectors']) : [];
    state.datasets = datasets.status === 'fulfilled' ? asList(datasets.value, ['items', 'datasets']) : [];
    state.mappings = mappings.status === 'fulfilled' ? asList(mappings.value, ['items', 'mappings']) : [];
    state.analysis = analysis.status === 'fulfilled' ? analysis.value : null;
    state.loaded = true;
  }
  function changeTable(items) {
    if (!items.length) return '<div class="empty-state">暂无变更单</div>';
    return `<table class="data-table"><thead><tr><th>编号</th><th>变更内容</th><th>影响范围</th><th>状态</th><th>责任人</th></tr></thead><tbody>${items.map((x) => `<tr><td><code>${esc(x.change_id || x.id || '-')}</code></td><td>${esc(x.title || x.name || '-')}</td><td>${esc(x.impact_scope || x.scope || '-')}</td><td>${status(x.status)}</td><td>${esc(x.owner || x.created_by || '-')}</td></tr>`).join('')}</tbody></table>`;
  }
  function connectorList(items) {
    if (!items.length) return '<div class="empty-state">暂无连接器数据</div>';
    return `<div class="integration-list">${items.map((x) => { const name = x.name || x.connectorId || x.connector_id || `${x.systemKind || '系统'}连接器`; const stateText = x.healthStatus || x.health_status || x.status || '已登记'; return `<div class="integration-row"><span class="status-dot ${/healthy|online|connected/i.test(stateText) ? 'good' : 'warn'}"></span><div><strong>${esc(name)}</strong><small>${esc(x.lastCheckAt || x.last_check_at || x.updatedAt || x.updated_at || x.systemKind || '尚未检查')}</small></div><span class="spacer"></span>${status(stateText)}</div>`; }).join('')}</div>`;
  }
  function renderChanges() {
    const root = document.getElementById('govChangesRoot');
    if (!root) return;
    root.innerHTML = `<div class="page-header"><div><h1>变更与生效</h1><p>沿用现有门禁治理流程管理版本、审批、发布和回滚。</p></div><button class="btn primary" id="btnGovNewChange">＋ 新建变更单</button></div><div id="govNewChangeForm" class="card hidden"><div class="card-header"><h2>新建变更单</h2><button class="btn secondary sm" id="btnGovCancelChange">取消</button></div><form id="formGovNewChange" class="form-grid"><label>变更标题<input name="title" required placeholder="例如：调整质量门放行规则" /></label><label>申请人<input name="requestedBy" value="data-steward" required /></label><label class="span-2">变更说明<textarea name="description" rows="3" placeholder="说明变更目的、影响范围和验证方式"></textarea></label><div class="span-2"><button class="btn primary" type="submit">提交变更单</button></div></form></div><div class="card"><div class="card-header"><h2>变更单列表</h2><span class="hint">共 ${state.changes.length} 项</span></div>${changeTable(state.changes)}</div>`;
    const formBox = document.getElementById('govNewChangeForm');
    document.getElementById('btnGovNewChange')?.addEventListener('click', () => formBox.classList.toggle('hidden'));
    document.getElementById('btnGovCancelChange')?.addEventListener('click', () => formBox.classList.add('hidden'));
    document.getElementById('formGovNewChange')?.addEventListener('submit', async (event) => {
      event.preventDefault();
      const data = Object.fromEntries(new FormData(event.target).entries());
      try {
        await api('/api/v1/governance/change-requests', { method: 'POST', body: JSON.stringify(data) });
        await load();
        renderChanges();
        window.showToast?.('变更单已提交');
      } catch (error) {
        window.showToast?.(`变更单提交失败：${error.message}`, true);
      }
    });
  }
  function renderIntegrations() {
    const root = document.getElementById('govIntegrationsRoot');
    if (!root) return;
    const analysis = state.analysis || {};
    const counts = analysis.objectCounts || {};
    const analysisBody = Object.keys(counts).length ? Object.entries(counts).map(([key, value]) => `<div class="candidate-card"><strong>${esc(key)} <span class="badge muted">只读候选</span></strong><p>${esc(value)} 条记录 · 来源 ${esc(analysis.source || 'integration_datasets')}</p></div>`).join('') : `<div class="empty-state">暂无候选分析数据<div class="hint">数据集接入后将自动生成只读候选对象</div></div>`;
    root.innerHTML = `<div class="page-header"><div><h1>专业系统接入</h1><p>连接器、数据集、映射和接入即分析均在当前治理工作面中完成。</p></div><button class="btn primary" id="btnGovRefreshIntegrations">刷新状态</button></div><div class="seg gov-integration-tabs"><button class="seg-btn ${state.integrationTab === 'connectors' ? 'active' : ''}" data-integration-tab="connectors">连接器目录</button><button class="seg-btn ${state.integrationTab === 'datasets' ? 'active' : ''}" data-integration-tab="datasets">数据集浏览</button><button class="seg-btn ${state.integrationTab === 'mappings' ? 'active' : ''}" data-integration-tab="mappings">映射工作台</button><button class="seg-btn ${state.integrationTab === 'analysis' ? 'active' : ''}" data-integration-tab="analysis">接入即分析</button></div><div class="card">${state.integrationTab === 'connectors' ? `<div class="card-header"><h2>连接器目录</h2><span class="hint">${state.connectors.length} 个连接器</span></div>${connectorList(state.connectors)}` : state.integrationTab === 'datasets' ? `<div class="card-header"><h2>数据集浏览</h2><span class="hint">${state.datasets.length} 个数据集</span></div>${state.datasets.length ? `<table class="data-table"><thead><tr><th>数据集</th><th>来源</th><th>记录数</th><th>采集时间</th></tr></thead><tbody>${state.datasets.map((x) => `<tr><td>${esc(x.name || x.datasetId || '-')}</td><td>${esc(x.sourceSystem || x.source || '-')}</td><td>${esc(x.recordCount ?? x.count ?? '-')}</td><td>${esc(x.collectedAt || x.createdAt || '-')}</td></tr>`).join('')}</tbody></table>` : '<div class="empty-state">暂无数据集</div>'}` : state.integrationTab === 'mappings' ? `<div class="card-header"><h2>映射工作台</h2><span class="hint">${state.mappings.length} 个映射</span></div>${state.mappings.length ? `<table class="data-table"><thead><tr><th>映射名称</th><th>来源字段</th><th>目标对象</th><th>状态</th></tr></thead><tbody>${state.mappings.map((x) => `<tr><td>${esc(x.name || x.mappingId || '-')}</td><td>${esc(x.sourceField || x.source || '-')}</td><td>${esc(x.targetObject || x.target || '-')}</td><td>${status(x.status || '待确认')}</td></tr>`).join('')}</tbody></table>` : '<div class="empty-state">暂无映射配置</div>'}` : `<div class="card-header"><h2>接入即分析</h2><span class="badge muted">只读候选</span></div>${analysisBody}`}</div>`;
    document.getElementById('btnGovRefreshIntegrations')?.addEventListener('click', async () => { await load(); renderIntegrations(); });
    root.querySelectorAll('[data-integration-tab]').forEach((node) => node.addEventListener('click', () => { state.integrationTab = node.dataset.integrationTab; renderIntegrations(); }));
  }
  window.GovernanceIntegration = { onShow: async function (tabId) { if (!state.loaded) await load(); if (tabId === 'gov-changes') renderChanges(); if (tabId === 'gov-integrations') renderIntegrations(); } };
}());
