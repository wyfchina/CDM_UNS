/* CDM_UNS Control Hub 前端逻辑（HighByte Intelligence Hub 风格 · 零构建原生 ES6） */

const state = {
  workspace: 'factory',
  activeTab: 'workbench',
  roleId: 'role-tightening-03',
  lastPackage: null,
  selectedCondId: null,
  lastConfig: null,
  lastDraftView: null,
  lastConditions: [],
  lastRequestId: '',
};

function showToast(msg, isError = false) {
  const el = document.getElementById('toastArea');
  el.textContent = msg;
  el.className = isError ? 'toast error' : 'toast';
  clearTimeout(showToast._timer);
  showToast._timer = setTimeout(() => { el.className = 'toast hidden'; }, 4200);
}

function _currentApiIdentity() {
  if (window.Identity && typeof window.Identity.getIdentity === 'function') {
    return window.Identity.getIdentity();
  }
  return { role: 'operator', actorId: 'operator-1' };
}

function sanitizeTechValue(value, depth = 0) {
  if (value == null || depth > 4) return value == null ? value : '[内容省略]';
  if (Array.isArray(value)) return value.slice(0, 30).map((item) => sanitizeTechValue(item, depth + 1));
  if (typeof value === 'object') {
    const out = {};
    Object.keys(value).slice(0, 40).forEach((key) => {
      if (/secret|password|passwd|token|apikey|api_key|ciphertext|privatekey|private_key/i.test(key)) {
        out[key] = '[已脱敏]';
      } else {
        out[key] = sanitizeTechValue(value[key], depth + 1);
      }
    });
    return out;
  }
  if (typeof value === 'string' && value.length > 600) return `${value.slice(0, 600)}…`;
  return value;
}

function _apiRequestPath(url) {
  try {
    const parsed = new URL(String(url), location.origin);
    return `${parsed.pathname}${parsed.search}`;
  } catch (_) {
    return String(url);
  }
}

function _syncJsonBodyWithIdentity(body, identity) {
  if (typeof body !== 'string' || !body.trim().startsWith('{')) return body;
  try {
    const parsed = JSON.parse(body);
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return body;
    let changed = false;
    if (Object.prototype.hasOwnProperty.call(parsed, 'actor')) {
      parsed.actor = identity.actorId;
      changed = true;
    }
    if (Object.prototype.hasOwnProperty.call(parsed, 'role')) {
      parsed.role = identity.role;
      changed = true;
    }
    return changed ? JSON.stringify(parsed) : body;
  } catch (_) {
    return body;
  }
}

function _collectErrorItems(body) {
  const items = [];
  const add = (list) => {
    if (!Array.isArray(list)) return;
    list.forEach((item) => {
      if (item && typeof item === 'object') items.push(item);
      else if (item) items.push({ message: String(item) });
    });
  };
  if (!body || typeof body !== 'object') return items;
  add(body.issues);
  if (body.report && typeof body.report === 'object') add(body.report.issues);
  if (body.validation && typeof body.validation === 'object') {
    add(body.validation.issues);
    add(body.validation.errors);
  }
  add(body.errors);
  return items;
}

function _forbiddenMessage(action) {
  if (action && window.Identity && typeof window.Identity.rolesForAction === 'function') {
    const names = window.Identity.rolesForAction(action).map((role) => role.displayName).filter(Boolean);
    const actionText = window.Identity.actionLabel ? window.Identity.actionLabel(action) : action;
    if (names.length) {
      return `当前角色无权执行「${actionText}」。请在顶栏切换为：${names.join('、')} 后重试。`;
    }
  }
  return '当前角色无权执行该操作。请在顶栏切换为具备相应权限的角色后重试。';
}

class ApiError extends Error {
  constructor(payload) {
    super(payload.message || '请求未成功');
    this.name = 'ApiError';
    this.status = payload.status;
    this.errorCode = payload.errorCode || '';
    this.errorCategory = payload.errorCategory || '';
    this.detail = payload.detail || '';
    this.report = payload.report || null;
    this.issues = payload.issues || [];
    this.validation = payload.validation || null;
    this.errors = payload.errors || [];
    this.result = payload.result || null;
    this.body = payload.body || {};
    this.requestId = payload.requestId || '';
    this.path = payload.path || '';
    this.method = payload.method || 'GET';
    this.action = payload.action || '';
    this.requestBody = payload.requestBody || null;
  }
}
window.ApiError = ApiError;

function normalizeApiFailure({ status, body, requestId, path, method, requestBody }) {
  const safeBody = body && typeof body === 'object' ? body : {};
  const issues = _collectErrorItems(safeBody);
  const firstIssue = issues.find((item) => item.context && item.context.action) || issues[0] || null;
  const action = (firstIssue && firstIssue.context && firstIssue.context.action) || '';
  const detail = typeof safeBody.detail === 'string' ? safeBody.detail : '';
  const errorText = typeof safeBody.error === 'string' ? safeBody.error : '';
  const batch = (safeBody.batch && typeof safeBody.batch === 'object')
    ? safeBody.batch
    : (safeBody.result && safeBody.result.batch && typeof safeBody.result.batch === 'object' ? safeBody.result.batch : null);
  const batchFailed = Boolean(batch && batch.status === 'FAILED');
  const errorItems = issues.length ? issues : (Array.isArray(safeBody.errors) ? safeBody.errors : []);
  const errorCode = safeBody.errorCode || (firstIssue && firstIssue.code) || '';
  let message = '';
  if (status === 403) {
    message = _forbiddenMessage(action);
  } else if (errorItems.length && !detail && (status === 422 || (Array.isArray(safeBody.errors) && safeBody.errors.length && !safeBody.report))) {
    message = `校验未通过（共 ${errorItems.length} 项），请修正后重试。`;
  } else if (detail) {
    message = detail;
  } else if (firstIssue && (firstIssue.message || firstIssue.code)) {
    message = firstIssue.message || firstIssue.code;
  } else if (errorText) {
    message = errorText;
  } else if (batchFailed) {
    message = `增量同步未完成：${batch.errorMessage || '来源系统未返回成功结果'}`;
  } else if (errorItems.length) {
    const first = errorItems[0];
    message = first.message || first.code || `校验未通过（共 ${errorItems.length} 项），请修正后重试。`;
  } else {
    message = `请求未成功（HTTP ${status}），请稍后重试。`;
  }
  return new ApiError({
    message, status, errorCode,
    errorCategory: safeBody.errorCategory || '',
    detail, report: safeBody.report || null, issues: errorItems,
    validation: safeBody.validation || null,
    errors: Array.isArray(safeBody.errors) ? safeBody.errors : [],
    result: safeBody.result || null, body: safeBody,
    requestId, path, method, action, requestBody,
  });
}

async function apiJson(url, options = {}) {
  const identity = _currentApiIdentity();
  const method = String(options.method || 'GET').toUpperCase();
  const path = _apiRequestPath(url);
  const headers = new Headers(options.headers || {});
  headers.set('X-Actor-Id', identity.actorId);
  headers.set('X-Actor-Role', identity.role);
  let body = _syncJsonBodyWithIdentity(options.body, identity);
  if (typeof body === 'string' && body.trim() && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json');
  }
  let requestBody = null;
  if (typeof body === 'string' && body.trim()) {
    try { requestBody = sanitizeTechValue(JSON.parse(body)); } catch (_) { requestBody = '[非结构化请求体]'; }
  }
  const resp = await fetch(url, { ...options, headers, body });
  const requestId = resp.headers.get('X-Request-Id') || '';
  if (requestId) state.lastRequestId = requestId;
  const text = await resp.text();
  let parsed = {};
  if (text) {
    try {
      parsed = JSON.parse(text);
    } catch (_) {
      parsed = { detail: text.slice(0, 500) };
    }
  }
  if (!resp.ok) {
    throw normalizeApiFailure({ status: resp.status, body: parsed, requestId, path, method, requestBody });
  }
  return parsed;
}

function renderApiErrorBox(err) {
  const message = err && err.message ? err.message : '操作未完成，请稍后重试。';
  if (!err || typeof err !== 'object') return `<div class="api-error-box">${escapeHtml(message)}</div>`;
  const identity = _currentApiIdentity();
  const lines = [
    `<div><strong>错误码：</strong><code>${escapeHtml(err.errorCode || '-')}</code></div>`,
    `<div><strong>接口路径：</strong><code>${escapeHtml(err.method || 'GET')} ${escapeHtml(err.path || '-')}</code></div>`,
    `<div><strong>当前角色：</strong><code>${escapeHtml(identity.role)}</code> · 身份：<code>${escapeHtml(identity.actorId)}</code></div>`,
    `<div><strong>请求编号：</strong><code>${escapeHtml(err.requestId || '未返回')}</code></div>`,
  ];
  if (err.status) lines.push(`<div><strong>HTTP 状态：</strong><code>${escapeHtml(err.status)}</code></div>`);
  if (err.detail && err.detail !== message) lines.push(`<div><strong>后端详情：</strong>${escapeHtml(err.detail)}</div>`);
  if (Array.isArray(err.errors) && err.errors.length) {
    lines.push(`<div><strong>校验明细：</strong><pre class="code-box">${escapeHtml(JSON.stringify(sanitizeTechValue(err.errors), null, 2))}</pre></div>`);
  }
  const issueList = Array.isArray(err.issues) ? err.issues : [];
  const extraIssues = issueList.filter((item) => !(Array.isArray(err.errors) && err.errors.includes(item)));
  if (extraIssues.length || err.report) {
    const reportIssues = (err.report && Array.isArray(err.report.issues)) ? err.report.issues : [];
    const merged = extraIssues.length ? extraIssues : reportIssues;
    if (merged.length) {
      lines.push(`<div><strong>校验 / 授权问题明细：</strong><pre class="code-box">${escapeHtml(JSON.stringify(sanitizeTechValue(merged), null, 2))}</pre></div>`);
    }
  }
  if (err.result && err.result.batch) {
    lines.push(`<div><strong>批次处理结果：</strong><pre class="code-box">${escapeHtml(JSON.stringify(sanitizeTechValue(err.result.batch), null, 2))}</pre></div>`);
  } else if (err.report && !(Array.isArray(err.issues) && err.issues.length)) {
    lines.push(`<div><strong>后端报告：</strong><pre class="code-box">${escapeHtml(JSON.stringify(sanitizeTechValue(err.report), null, 2))}</pre></div>`);
  }
  if (err.requestId) {
    lines.push(`<div><button type="button" class="btn secondary sm btn-view-request-log" data-request-id="${escapeHtml(err.requestId)}">按此请求编号查看系统日志</button></div>`);
  }
  return `<div class="api-error-box"><div class="api-error-msg">${escapeHtml(message)}</div>${renderTechDetails('查看技术排查信息', lines.join(''))}</div>`;
}

document.addEventListener('click', (event) => {
  const btn = event.target.closest && event.target.closest('.btn-view-request-log');
  if (!btn) return;
  const requestId = btn.dataset.requestId || '';
  if (window.DeploymentUI && typeof window.DeploymentUI.focusRequestLog === 'function') {
    window.DeploymentUI.focusRequestLog(requestId);
  } else if (typeof switchMainTab === 'function') {
    switchMainTab('ops');
  }
});

function escapeHtml(raw) {
  return String(raw ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;');
}

function switchWorkspace(ws, targetTab) {
  state.workspace = ws === 'governance' ? 'governance' : 'factory';
  document.getElementById('btnWsFactory').classList.toggle('active', state.workspace === 'factory');
  document.getElementById('btnWsGovernance').classList.toggle('active', state.workspace === 'governance');
  document.getElementById('navFactory').classList.toggle('hidden', state.workspace !== 'factory');
  document.getElementById('navGovernance').classList.toggle('hidden', state.workspace !== 'governance');
  const fallback = state.workspace === 'governance' ? 'gov-docs' : 'workbench';
  switchMainTab(targetTab || fallback);
}

function switchMainTab(tabId) {
  state.activeTab = tabId;
  if (tabId.startsWith('gov-') && state.workspace !== 'governance') {
    switchWorkspace('governance', tabId);
    return;
  }
  if (!tabId.startsWith('gov-') && state.workspace !== 'factory') {
    switchWorkspace('factory', tabId);
    return;
  }
  document.querySelectorAll('#sidebar .nav-item').forEach((b) => {
    b.classList.toggle('active', b.dataset.tab === tabId);
  });
  document.querySelectorAll('.tab-panel').forEach((p) => {
    p.classList.toggle('active', p.id === `tab-${tabId}`);
  });
  if (tabId === 'connections' && window.Conn) {
    window.Conn.onShow();
  }
  if (tabId === 'device-profiles' && window.DeviceProfiles) {
    window.DeviceProfiles.onShow();
  }
  if (tabId === 'changes') {
    loadConfig();
  }
  if (tabId.startsWith('gov-') && window.Gov) {
    window.Gov.onShow();
  }
  if (tabId === 'gov-lineage' && window.DataLineageUI) {
    window.DataLineageUI.onShow();
  }
  if ((tabId === 'gov-changes' || tabId === 'gov-integrations') && window.GovernanceIntegration) {
    window.GovernanceIntegration.onShow(tabId);
  }
  const candidateModules = {
    'closed-loop': window.ClosedLoopUI,
    'traceability': window.TraceabilityUI,
    'visual-trace': window.VisualTraceUI,
    'lot-impact': window.LotImpactUI,
    'ops': window.DeploymentUI,
  };
  if (candidateModules[tabId] && typeof candidateModules[tabId].onShow === 'function') {
    candidateModules[tabId].onShow();
  }
}

function refreshLegacyModulesForActiveTab() {
  const tabId = state.activeTab;
  if (tabId === 'connections' && window.Conn) window.Conn.onShow();
  if (tabId === 'device-profiles' && window.DeviceProfiles) window.DeviceProfiles.onShow();
  if (tabId === 'changes') loadConfig();
  if (tabId.startsWith('gov-') && window.Gov) window.Gov.onShow();
  if (tabId === 'gov-lineage' && window.DataLineageUI) window.DataLineageUI.onShow();
  if ((tabId === 'gov-changes' || tabId === 'gov-integrations') && window.GovernanceIntegration) {
    window.GovernanceIntegration.onShow(tabId);
  }
}

function switchSubtab(containerId, subtabId) {
  const container = document.getElementById(containerId);
  if (!container) return;
  container.querySelectorAll('.subtab-btn').forEach((b) => {
    b.classList.toggle('active', b.dataset.subtab === subtabId);
  });
  const parentCard = container.parentElement;
  parentCard.querySelectorAll('.subtab-pane').forEach((pane) => {
    pane.classList.toggle('active', pane.id === `subtab-${subtabId}`);
  });
}

function applyViewMode(mode) {
  const m = mode === 'engineering' ? 'engineering' : 'business';
  const previous = document.documentElement.getAttribute('data-view-mode') || '';
  document.documentElement.setAttribute('data-view-mode', m);
  localStorage.setItem('cdm_uns_view_mode', m);
  const bBiz = document.getElementById('btnViewBusiness');
  const bEng = document.getElementById('btnViewEngineering');
  if (bBiz) bBiz.classList.toggle('active', m === 'business');
  if (bEng) bEng.classList.toggle('active', m === 'engineering');
  document.querySelectorAll('details.tech-details').forEach((d) => {
    d.open = m === 'engineering';
  });
  if (previous && previous !== m) {
    document.dispatchEvent(new CustomEvent('cdm:view-mode-changed', {
      detail: { mode: m, previous, activeTab: state.activeTab },
    }));
  }
}

function applyTheme(theme) {
  const t = theme === 'light' ? 'light' : 'dark';
  document.documentElement.setAttribute('data-theme', t);
  localStorage.setItem('cdm_uns_theme', t);
  const icon = document.getElementById('themeIcon');
  if (icon) icon.textContent = t === 'dark' ? '☀ 亮色' : '🌙 深色';
}

async function loadHealth() {
  const [h, v] = await Promise.all([
    apiJson('/api/v1/health'),
    apiJson('/api/v1/validation/status'),
  ]);
  document.getElementById('envSelect').value = h.environment;
  document.getElementById('authorityBadge').textContent = zhAuthority(h.authorityStatus);
  const p0Badge = document.getElementById('phase0StatusBadge');
  if (p0Badge) p0Badge.textContent = zhAuthority(h.authorityStatus);
  const auditEl = document.getElementById('auditBadge');
  auditEl.textContent = h.auditChainValid ? '审计链完整' : '审计链异常';
  auditEl.className = h.auditChainValid ? 'badge ok' : 'badge danger';
  renderValidationStatus(v);
  const govBody = document.getElementById('govNoticeBody');
  if (govBody) {
    govBody.innerHTML = `
      <div><strong>当前数据来源：</strong>${escapeHtml(zhDataOrigin(h.dataOrigin))}</div>
      <div><strong>业务确权状态：</strong>${escapeHtml(zhAuthority(h.authorityStatus))}（未获业务四方正式签字前，严禁当作正式生产放行依据）</div>
      <div><strong>分级验证状态：</strong>${escapeHtml(v.statusLabel)}（当前场景：${escapeHtml(v.currentScenario.name)}；仅代表通用模拟器契约环境已验证，不代表客户真实系统已连通或现场验收完成）</div>
      <div><strong>防错与隔离保障：</strong>系统与底层台账双重拦阻测试数据冒充生产记录，变更全程留痕可审计。</div>
      ${renderTechDetails('查看技术环境参数', `<div><strong>隔离环境编码：</strong><code>${escapeHtml(h.environment)}</code></div><div><strong>原始来源枚举：</strong><code>${escapeHtml(h.dataOrigin)}</code> / <code>${escapeHtml(h.authorityStatus)}</code></div>`)}
    `;
  }
}

function renderValidationStatus(v) {
  const badge = document.getElementById('validationBadge');
  if (badge) {
    badge.textContent = v.statusLabel || '模拟契约已验证';
    badge.className = v.status === 'simulated_contract_verified' ? 'badge info' : 'badge warn';
  }
  const levelsHtml = (v.levels || []).map((lv) => `
    <tr>
      <td><strong>${escapeHtml(lv.label)}</strong></td>
      <td><span class="badge ${lv.verified ? 'ok' : 'muted'}">${lv.verified ? '已验证' : '未执行 / 未验证'}</span></td>
      <td>${escapeHtml(lv.scope || '')}</td>
      <td><span class="tech-only"><code>${escapeHtml(lv.evidence || '')}</code></span></td>
    </tr>`).join('');
  const scenariosHtml = (v.scenarios || []).map((s) => `
    <div class="card" style="margin-top:8px;">
      <div style="display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap;">
        <strong>${escapeHtml(s.name)} <span class="tech-only"><code>${escapeHtml(s.scenarioId)}</code></span>${s.active ? '（当前场景）' : ''}</strong>
        <span class="badge ${s.verificationStatus === 'simulated_contract_verified' ? 'ok' : 'warn'}">${escapeHtml(s.verificationLabel)}</span>
      </div>
      <div class="hint" style="margin:4px 0;">验证环境：${escapeHtml(s.environment || v.environment.label)} · 协议：${escapeHtml((s.protocols || []).join(' / '))}</div>
      <div class="table-wrap"><table><thead><tr><th>用例编号</th><th>用例说明</th><th>协议</th><th>证据</th></tr></thead>
        <tbody>
          ${(s.cases || []).map((c) => `<tr><td><code>${escapeHtml(c.caseId)}</code></td><td>${escapeHtml(c.description)}</td><td>${escapeHtml((c.protocols || []).join(' / '))}</td><td><code>${escapeHtml(c.evidence || '')}</code></td></tr>`).join('')}
        </tbody>
      </table></div>
      <div class="hint" style="margin-top:4px;">场景证据：${(s.evidence || []).map((e) => `<code>${escapeHtml(e)}</code>`).join(' · ')}</div>
    </div>`).join('');
  const protocolsHtml = (v.protocols || []).map((p) => `
    <tr>
      <td><strong>${escapeHtml(p.protocol)}</strong></td>
      <td><span class="badge ok">${escapeHtml(p.label)}</span></td>
      <td>${escapeHtml((p.caseIds || []).join(', '))}</td>
      <td>${escapeHtml(p.caseSummary || '')}</td>
      <td><code>${escapeHtml(p.evidence || '')}</code></td>
    </tr>`).join('');
  const evidenceHtml = (v.evidenceChecks || []).map((e) => `
    <li><code>${escapeHtml(e.path)}</code> ${e.present ? '<span class="badge ok">存在</span>' : '<span class="badge warn">缺失</span>'}</li>`).join('');
  const contract = v.contractTestSummary || {};
  const fullHtml = `
    <div><strong>总体状态：</strong><span class="badge ${v.status === 'simulated_contract_verified' ? 'ok' : 'warn'}">${escapeHtml(v.statusLabel)}</span>
      <span class="hint">产品候选版 ${escapeHtml(v.version)} · 清单版本 ${escapeHtml(v.manifestVersion || '-')}</span></div>
    <div style="margin-top:4px;"><strong>当前环境：</strong>${escapeHtml(v.environment.label)}（隔离环境编码：<code>${escapeHtml(v.environment.runtimeEnvironment || '-')}</code>；客户环境：否；生产环境：否）</div>
    <div><strong>当前场景：</strong>${escapeHtml(v.currentScenario.name)}（<code>${escapeHtml(v.currentScenario.scenarioId)}</code>；${escapeHtml(v.currentScenario.verificationLabel)}）</div>
    <div><strong>契约测试摘要：</strong>共 ${contract.total ?? '-'} 项，通过 ${contract.passed ?? '-'}，失败 ${contract.failed ?? '-'}，跳过 ${contract.skipped ?? '-'}；证据 <code>${escapeHtml(contract.reportPath || '')}</code></div>
    <div class="hint" style="margin:6px 0;"><strong>边界声明：</strong>${escapeHtml(v.disclaimer || '')}</div>
    <h4 class="subhead">三级验证状态</h4>
    <div class="table-wrap"><table><thead><tr><th>验证级别</th><th>状态</th><th>范围</th><th>证据 / 说明</th></tr></thead><tbody>${levelsHtml}</tbody></table></div>
    <h4 class="subhead">场景、协议、用例与证据</h4>
    ${scenariosHtml}
    <h4 class="subhead">协议契约测试集</h4>
    <div class="table-wrap"><table><thead><tr><th>协议</th><th>状态</th><th>用例编号</th><th>覆盖内容</th><th>报告</th></tr></thead><tbody>${protocolsHtml}</tbody></table></div>
    <h4 class="subhead">验证证据清单</h4>
    <ul style="margin:4px 0 0 18px;padding:0;">${evidenceHtml}</ul>
    <div class="hint" style="margin-top:6px;">已知限制：${(v.knownLimitations || []).map((x) => escapeHtml(x)).join('；')}</div>
    ${renderTechDetails('查看原始验证状态（JSON）', `<pre class="code-box">${escapeHtml(JSON.stringify(v, null, 2))}</pre>`)}
  `;
  const modalBody = document.getElementById('validationBody');
  if (modalBody) modalBody.innerHTML = fullHtml;
  const card = document.getElementById('validationStatusCard');
  if (card) {
    card.innerHTML = `
      <div class="card-head">
        <h3>候选版分级验证状态</h3>
        <button id="btnOpenValidationFromCard" type="button" class="btn secondary sm">查看完整用例与证据</button>
      </div>
      <div><strong>总体状态：</strong><span class="badge ${v.status === 'simulated_contract_verified' ? 'ok' : 'warn'}">${escapeHtml(v.statusLabel)}</span>
        <span class="hint">产品候选版 ${escapeHtml(v.version)} · 环境：${escapeHtml(v.environment.label)}</span></div>
      <div style="margin-top:4px;"><strong>当前场景：</strong>${escapeHtml(v.currentScenario.name)}（${escapeHtml(v.currentScenario.verificationLabel)}）</div>
      <div class="hint" style="margin-top:4px;">${escapeHtml(v.disclaimer || '')}</div>
      <div class="hint" style="margin-top:4px;">契约测试：${contract.passed ?? '-'}/${contract.total ?? '-'} 通过 · 场景：${(v.scenarios || []).map((s) => `${escapeHtml(s.name)}（${escapeHtml(s.verificationLabel)}）`).join('、')}</div>`;
    const openBtn = document.getElementById('btnOpenValidationFromCard');
    if (openBtn) openBtn.addEventListener('click', () => document.getElementById('validationModal').classList.remove('hidden'));
  }
}

async function loadWorkbench() {
  const wb = await apiJson(`/api/v1/workbench/station/${encodeURIComponent(state.roleId)}`);
  const woBox = document.getElementById('activeWoBox');
  if (!wb.activeWorkOrder) {
    woBox.innerHTML = '当前工位暂无激活工单，请先点击右上角「导入样例工单」。';
  } else {
    const wo = wb.activeWorkOrder;
    const specs = (wo.frozenToleranceSpecs || [])
      .map((s) => `<li><strong>${escapeHtml(zhPointName(s.pointId))}</strong><span class="tech-only">（<code>${escapeHtml(s.pointId)}</code> / ${escapeHtml(s.workPointCode)}）</span>：目标 ${s.targetValue}，合格区间 [${s.lowerLimit} ~ ${s.upperLimit} ${escapeHtml(s.engineeringUnit)}]</li>`)
      .join('');
    woBox.innerHTML = `
      <div><strong>生产工单号：</strong>${escapeHtml(wo.workOrderCode)}<span class="tech-only">（<code>${escapeHtml(wo.workOrderRef.id)}@${escapeHtml(wo.workOrderRef.revision)}</code>）</span></div>
      <div><strong>产品序列号：</strong>${escapeHtml(wo.productSn)}<span class="tech-only">（<code>${escapeHtml(wo.productSnId)}</code> · BOP <code>${escapeHtml(wo.adoptedBopRouteRef.id)}@${escapeHtml(wo.adoptedBopRouteRef.revision)}</code>）</span></div>
      <div><strong>工单锁定公差要求：</strong><ul style="margin:4px 0 0 18px;padding:0;">${specs}</ul></div>`;
    document.getElementById('qgrSnInput').value = wo.productSnId;
  }

  document.getElementById('assetMappingBox').innerHTML = (wb.assetMappings || []).map((m) => `
    <span class="chip">${escapeHtml(zhAssetName(m.assetId))}（${m.active ? '当前主用' : '备用'}）<span class="tech-only"> · <code>${escapeHtml(m.assetId)}</code></span></span>
  `).join('');

  document.querySelector('#tblParams tbody').innerHTML = (wb.parameterRecords || []).map((r) => `
    <tr>
      <td class="tech-only"><code>${escapeHtml(r.id)}</code></td>
      <td><strong>${escapeHtml(zhPointName(r.pointId))}</strong><span class="tech-only"><div class="hint"><code>${escapeHtml(r.pointId)}</code> / ${escapeHtml(r.workPointCode)}</div></span></td>
      <td>${escapeHtml(r.physicalAssetRef ? zhAssetName(r.physicalAssetRef.id) : '-')}<span class="tech-only">${r.physicalAssetRef ? `<div class="hint"><code>${escapeHtml(r.physicalAssetRef.id)}</code></div>` : ''}</span></td>
      <td><strong>${r.measuredValue}</strong> ${escapeHtml(r.engineeringUnit)}</td>
      <td><span class="badge ${r.resultCode === 'PASS' ? 'ok' : 'danger'}">${escapeHtml(zhResultCode(r.resultCode))}</span></td>
      <td><span class="badge ${r.timeQualityStatus === 'OK' ? 'ok' : 'warn'}">${escapeHtml(zhTimeQuality(r.timeQualityStatus))}</span><span class="tech-only"> (${r.clockSkewMs || 0} ms)</span></td>
      <td>${escapeHtml(r.occurredAt)}</td>
    </tr>
  `).join('');

  const ncrBox = document.getElementById('ncrListBox');
  if (!wb.nonconformances || wb.nonconformances.length === 0) {
    ncrBox.innerHTML = '<div class="hint">暂无待处理的异常记录（尝试点击上方「模拟氦检漏超标」可自动开出）。</div>';
  } else {
    ncrBox.innerHTML = wb.nonconformances.map((n) => `
      <div class="ncr-item">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
          <span><strong>${escapeHtml(n.ncrNumber)}</strong><span class="tech-only">（<code>${escapeHtml(n.id)}@${escapeHtml(n.revision)}</code>）</span></span>
          <span class="badge ${n.ncrStatus === 'CLOSED' ? 'ok' : 'warn'}">${escapeHtml(zhNcrStatus(n.ncrStatus))}</span>
        </div>
        <div class="hint" style="margin:4px 0;">${escapeHtml(n.defectSummary)}</div>
        ${n.ncrStatus !== 'CLOSED' ? `
          <div class="actions-inline" style="margin-top:6px;">
            <select class="ncr-disp" data-ncr="${escapeHtml(n.id)}" style="width:auto;">
              <option value="REWORK">返工复检</option>
              <option value="USE_AS_IS">让步接收</option>
              <option value="SCRAP">报废隔离</option>
            </select>
            <button class="btn primary sm btn-close-ncr" data-ncr="${escapeHtml(n.id)}">确认处置并关闭异常单</button>
          </div>` : `<div>处置结论：<strong>${escapeHtml(zhDisposition(n.disposition))}</strong></div>`}
      </div>
    `).join('');
    ncrBox.querySelectorAll('.btn-close-ncr').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const ncrId = btn.dataset.ncr;
        const disp = ncrBox.querySelector(`.ncr-disp[data-ncr="${ncrId}"]`).value;
        try {
          await apiJson(`/api/v1/workbench/ncr/${encodeURIComponent(ncrId)}/dispose`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              disposition: disp,
              ncrStatus: 'CLOSED',
              summaryNote: '试点工作台复检闭环',
              actor: _currentApiIdentity().actorId,
              role: _currentApiIdentity().role,
            }),
          });
          showToast(`已处置关闭异常单 ${ncrId}`);
          await refreshAll();
        } catch (err) {
          showToast(err.message, true);
        }
      });
    });
  }
}

async function loadConfig() {
  const [cfg, draftView, backupsRes, condsRes] = await Promise.all([
    apiJson('/api/v1/config'),
    apiJson('/api/v1/config/draft'),
    apiJson('/api/v1/config/backups'),
    apiJson('/api/v1/conditions'),
  ]);
  state.lastConfig = cfg;
  state.lastDraftView = draftView;
  state.lastConditions = condsRes.items || [];

  const modeTag = document.getElementById('configModeTag');
  if (cfg.isReadOnly) {
    modeTag.textContent = `${zhEnv(cfg.environment)} · 只读保护`;
    modeTag.className = 'badge danger';
  } else {
    modeTag.textContent = `${zhEnv(cfg.environment)} · 受控草稿`;
    modeTag.className = 'badge ok';
  }

  renderDraftBar(draftView);
  renderDraftAndBackups(draftView, backupsRes.items || []);
  renderConditionsTableAndDetail();

  document.getElementById('bindPointSelect').innerHTML = cfg.dataPoints.map((p) => `<option value="${escapeHtml(p.id)}">${escapeHtml(p.pointName)}（${escapeHtml(p.engineeringUnit)}）</option>`).join('');
  document.getElementById('condPointSelect').innerHTML = cfg.dataPoints.map((p) => `<option value="${escapeHtml(p.id)}">${escapeHtml(p.pointName)}（${escapeHtml(p.engineeringUnit)}）</option>`).join('');
  document.getElementById('bindAssetSelect').innerHTML = cfg.physicalAssets.map((a) => `<option value="${escapeHtml(a.id)}">${escapeHtml(zhAssetName(a.id))}（${escapeHtml(zhAssetClass(a.assetClass))}）</option>`).join('');
  document.getElementById('bindRoleSelect').innerHTML = cfg.manufacturingRoles.map((r) => `<option value="${escapeHtml(r.id)}">${escapeHtml(r.displayName || zhRoleName(r.id))}</option>`).join('');
  document.getElementById('dagDeleteSelect').innerHTML = cfg.dagNodes.map((n) => `<option value="${escapeHtml(n)}">${escapeHtml(n)}</option>`).join('');
  if (window.Conn) window.Conn.onConfigChanged();
}

function renderDraftBar(draftView) {
  const bar = document.getElementById('draftBar');
  const s = draftView && draftView.diff ? draftView.diff.summary : null;
  const n = s ? s.added + s.modified + s.removed : 0;
  if (!draftView || !draftView.hasDraft || n === 0) {
    bar.classList.add('hidden');
    return;
  }
  document.getElementById('draftBarText').textContent = `有 ${n} 项待发布变更（新增 ${s.added} · 修改 ${s.modified} · 移除 ${s.removed}）`;
  bar.classList.remove('hidden');
}

function renderDraftAndBackups(draftView, backups) {
  const draftBox = document.getElementById('draftSummaryBox');
  if (!draftView || !draftView.hasDraft) {
    draftBox.textContent = '当前无未发布草稿；在「连接」页面修改连接、端口绑定、切换主备资产，或新增受控规则后，可在此查看差异并发布。';
  } else {
    const s = draftView.diff.summary;
    const rows = (draftView.diff.items || []).map((i) => `
      <div class="diff-row">
        <span class="badge ${I18N_ZH.draftTone[i.changeType] || 'muted'}">${escapeHtml(zhDraftState(i.changeType))}</span>
        <span class="diff-sec">${escapeHtml(zhSection(i.section))}</span>
        <code>${escapeHtml(i.itemId)}</code>
      </div>`).join('');
    draftBox.innerHTML = `
      <div><strong>待发布变更：</strong>新增 ${s.added} · 修改 ${s.modified} · 移除 ${s.removed}</div>
      <div class="diff-list">${rows || '草稿与运行态一致。'}</div>`;
  }

  const backupBox = document.getElementById('backupListBox');
  if (!backups.length) {
    backupBox.innerHTML = '<div class="hint">暂无历史快照，每次发布或修改配置前会自动创建备份。</div>';
    return;
  }
  backupBox.innerHTML = backups.map((b) => `
    <div class="backup-row">
      <div>
        <div><code>${escapeHtml(b.backupName)}</code></div>
        <div class="hint">${escapeHtml(b.createdAt)} · ${escapeHtml(zhBackupReason(b.reason))} · 绑定 ${b.pointBindingsCount} / 规则 ${b.edgeConditionsCount}</div>
      </div>
      <button type="button" class="btn secondary sm btn-rollback-backup" data-backup="${escapeHtml(b.backupName)}">一键回滚</button>
    </div>`).join('');

  backupBox.querySelectorAll('.btn-rollback-backup').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const name = btn.dataset.backup;
      try {
        await apiJson(`/api/v1/config/rollback/${encodeURIComponent(name)}`, { method: 'POST' });
        showToast(`已回滚至快照 ${name} 并记录 SHA-256 审计链`);
        await refreshAll();
      } catch (err) {
        showToast(err.message, true);
      }
    });
  });
}

function renderConditionsTableAndDetail() {
  const kw = (document.getElementById('condSearchInput').value || '').trim().toLowerCase();
  const typeFilter = document.getElementById('condFilterType').value;
  const filtered = state.lastConditions.filter((c) => {
    const matchKw = !kw || c.name.toLowerCase().includes(kw) || c.conditionId.toLowerCase().includes(kw) || c.pointId.toLowerCase().includes(kw);
    const matchType = !typeFilter || c.conditionType === typeFilter;
    return matchKw && matchType;
  });

  document.getElementById('condCountBadge').textContent = `${filtered.length} / ${state.lastConditions.length} 条`;
  if (!state.selectedCondId || !state.lastConditions.some((c) => c.conditionId === state.selectedCondId)) {
    state.selectedCondId = filtered.length ? filtered[0].conditionId : null;
  }

  const tbody = document.querySelector('#tblConditions tbody');
  tbody.innerHTML = filtered.map((c) => {
    const st = c.stats || {};
    const selCls = c.conditionId === state.selectedCondId ? 'row-selected' : '';
    return `
      <tr class="${selCls}" data-cond-row="${escapeHtml(c.conditionId)}" style="cursor:pointer;">
        <td><strong>${escapeHtml(c.name)}</strong><span class="tech-only"><div class="hint"><code>${escapeHtml(c.conditionId)}</code></div></span></td>
        <td><span class="badge info">${escapeHtml(zhConditionType(c.conditionType))}</span></td>
        <td>${escapeHtml(zhPointName(c.pointId))}<span class="tech-only"><div class="hint"><code>${escapeHtml(c.pointId)}</code></div></span></td>
        <td><span class="badge ${st.lastStatus === 'FAILED' ? 'danger' : st.lastStatus === 'SUCCESS' ? 'ok' : 'muted'}">${escapeHtml(zhCondRunStatus(st.lastStatus))}</span></td>
        <td>${c.indexSupported ? `${c.cacheSize} 条` : '<span class="hint">无需缓存</span>'}</td>
      </tr>`;
  }).join('');

  tbody.querySelectorAll('[data-cond-row]').forEach((tr) => {
    tr.addEventListener('click', () => {
      state.selectedCondId = tr.dataset.condRow;
      renderConditionsTableAndDetail();
    });
  });

  const cur = state.lastConditions.find((c) => c.conditionId === state.selectedCondId);
  if (!cur) {
    document.getElementById('condDetailTitle').textContent = '请选择左侧一条规则';
    document.getElementById('condDetailTypeBadge').textContent = '-';
    document.getElementById('condDetailMeta').innerHTML = '暂无匹配规则。';
    document.getElementById('condTestControls').innerHTML = '';
    return;
  }

  const st = cur.stats || {};
  document.getElementById('condDetailTitle').textContent = cur.name;
  document.getElementById('condDetailTypeBadge').textContent = zhConditionType(cur.conditionType);
  document.getElementById('condDetailMeta').innerHTML = `
    <div><strong>绑定测点：</strong>${escapeHtml(zhPointName(cur.pointId))} · <strong>关联工位：</strong>${escapeHtml(zhRoleName(cur.roleId))}</div>
    <div><strong>规则说明：</strong>${escapeHtml(cur.description || '-')}</div>
    <div><strong>运行统计：</strong>累计试运行 ${st.totalRuns || 0} 次 · 异常 ${st.failedRuns || 0} 次 · 最近耗时 ${st.lastExecutionTimeMs || 0} 毫秒 · 最近状态 <strong>${escapeHtml(zhCondRunStatus(st.lastStatus))}</strong></div>
    ${renderTechDetails('查看技术参数与规则编号', `<div>规则编号：<code>${escapeHtml(cur.conditionId)}</code> · 类型代码：<code>${escapeHtml(cur.conditionType)}</code> · 测点标识：<code>${escapeHtml(cur.pointId)}</code></div>`)}`;

  const isAgg = cur.conditionType === 'condition.aggregate';
  document.getElementById('condTestControls').innerHTML = `
    ${isAgg ? `
      <select id="condMetricSelect" style="width:auto;">
        <option value="RAW">原始值</option><option value="MIN">最小值</option>
        <option value="MAX">最大值</option><option value="AVG">平均值</option>
        <option value="DELTA">变化量</option><option value="COUNT">计数</option>
      </select>` : ''}
    <button id="btnRunSelectedTestRead" class="btn primary">立即试运行</button>`;

  document.getElementById('btnSelectedCondIndex').disabled = !cur.indexSupported;
  document.getElementById('btnSelectedCondReset').disabled = !cur.indexSupported;
  if (!cur.indexSupported) {
    document.getElementById('conditionIndexBox').textContent = '断流超时提醒仅监测最新心跳时间间隔，不缓存历史样本。';
  }

  document.getElementById('btnRunSelectedTestRead').addEventListener('click', async () => {
    const sel = document.getElementById('condMetricSelect');
    const metric = sel ? sel.value : 'RAW';
    try {
      const res = await apiJson(`/api/v1/conditions/${encodeURIComponent(cur.conditionId)}/test-read`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ metric }),
      });
      const valText = res.value === undefined || res.value === null ? '空（暂无入账样本）' : `${res.value} ${res.engineeringUnit || ''}`;
      document.getElementById('conditionTestResultBox').innerHTML = `
        <div><strong>试运行结果：</strong>${res.status === 'SUCCESS' ? '<span class="badge ok">运行正常</span>' : '<span class="badge danger">执行失败</span>'} · <strong>输出值：</strong>${escapeHtml(valText)} · <strong>耗时：</strong>${res.executionTimeMs} 毫秒</div>
        ${renderTechDetails('查看原始试运行报文（JSON）', `<pre class="code-box">${escapeHtml(JSON.stringify(res, null, 2))}</pre>`)}`;
      showToast(`${cur.name} 试运行：${res.status === 'SUCCESS' ? '成功' : '失败'}（${res.executionTimeMs} 毫秒）`, res.status === 'FAILED');
      await loadConfig();
    } catch (err) {
      showToast(err.message, true);
    }
  });
}

async function loadModelsAndUns() {
  const uns = await apiJson('/api/v1/uns/topology');
  const sections = Object.entries(uns.groups).map(([ns, items]) => `
    <h4 class="subhead">通道类别：${escapeHtml(zhUnsNamespace(ns))}（${items.length} 条）</h4>
    <table><thead><tr><th>消息通道路径</th><th>数据管护人</th><th>保障级别</th><th>保留期限</th><th>授权发送角色</th></tr></thead><tbody>
      ${items.map((it) => `<tr><td><code>${escapeHtml(it.topic)}</code></td><td>${escapeHtml(it.dataSteward)}</td><td>${escapeHtml(it.sla)}</td><td>${escapeHtml(it.retentionTier)}</td><td>${escapeHtml((it.publishers || []).map(zhPublisherName).join('、'))}<span class="tech-only"> (<code>${escapeHtml((it.publishers || []).join(', '))}</code>)</span></td></tr>`).join('')}
    </tbody></table>`).join('');
  document.getElementById('unsTopologyBox').innerHTML = `
    <div class="hint" style="margin-bottom:8px;">不同环境与业务通道严格隔离，非授权角色禁止向质量门放行等受控通道发布消息。</div>
    ${renderTechDetails('查看消息路由完整清单（Topic 路径与发布权限）', `<div class="hint" style="margin-bottom:8px;">${escapeHtml(uns.notice)} · 设备底层原生隔离示例：<code>${escapeHtml(uns.sparkplugBoundaryExample)}</code></div>${sections}`)}`;

  await loadLiveUnsMessages();
  if (window.Gov) await window.Gov.load();
}

async function loadLiveUnsMessages() {
  const ns = document.getElementById('liveUnsNsFilter').value;
  const qs = ns ? `?limit=50&namespace=${encodeURIComponent(ns)}` : '?limit=50';
  const res = await apiJson(`/api/v1/uns/live-messages${qs}`);
  const box = document.getElementById('liveUnsFeedBox');
  const items = res.items || [];
  if (!items.length) {
    box.innerHTML = '<div class="hint">尚无实时消息；在「试点防错工作台」触发工位采数或执行断网补传演练后将在此展示。</div>';
    return;
  }
  box.innerHTML = `
    <table>
      <thead><tr><th>接收时间</th><th>通道类别</th><th>数据种类</th><th>来源与确权</th><th class="tech-only">消息通道路径</th><th class="tech-only">关键内容</th></tr></thead>
      <tbody>
        ${items.map((m) => `
          <tr>
            <td>${escapeHtml(m.observedAt)}</td>
            <td><span class="badge info">${escapeHtml(zhUnsNamespace(m.namespace))}</span></td>
            <td>${escapeHtml(zhDataClass(m.dataClass))}</td>
            <td>${escapeHtml(zhDataOrigin(m.dataOrigin))} · ${escapeHtml(zhAuthority(m.authorityStatus))}</td>
            <td class="tech-only"><code>${escapeHtml(m.topic)}</code></td>
            <td class="tech-only"><code>${escapeHtml(JSON.stringify(m.payloadSummary))}</code></td>
          </tr>`).join('')}
      </tbody>
    </table>`;
}

async function loadConnectionsStatus() {
  const res = await apiJson('/api/v1/connections/status');
  document.getElementById('connectionsGrid').innerHTML = (res.connections || []).map((c) => `
    <div class="conn-card">
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:4px;">
        <strong>${escapeHtml(c.name)}</strong>
        <span class="badge ${c.status === 'online' ? 'ok' : 'warn'}">${escapeHtml(zhServiceHealth(c.status))} (${c.latencyMs} 毫秒)</span>
      </div>
      <div class="hint tech-only"><code>${escapeHtml(c.endpoint)}</code></div>
      <div style="margin-top:4px;">${escapeHtml(c.detail)}</div>
    </div>`).join('');
}

async function loadOpsAndAudit() {
  const ops = await apiJson('/api/v1/ops/overview');
  const l = ops.ledger;
  document.getElementById('opsKpiGrid').innerHTML = `
    <div class="kpi-card"><div class="kpi-label">已存档标准单据</div><div class="kpi-val">${l.cdmObjectCount}</div></div>
    <div class="kpi-card"><div class="kpi-label">待补发 / 已投递消息</div><div class="kpi-val">${l.outboxByStatus.PENDING} / ${l.outboxByStatus.PUBLISHED}</div></div>
    <div class="kpi-card"><div class="kpi-label">问题拦截总数</div><div class="kpi-val">${l.issueQueueCount}</div></div>
    <div class="kpi-card"><div class="kpi-label">防篡改审计记录</div><div class="kpi-val">${l.auditLogCount}</div></div>`;

  const saf = ops.storeAndForward || {};
  document.getElementById('safStatsBox').innerHTML = `
    <div><strong>当前待补传缓冲：</strong>${saf.pendingCount ?? 0} 条 · <strong>累计已恢复补传：</strong>${saf.totalDrained ?? 0} 条</div>
    ${renderTechDetails('查看底层断网缓冲详细参数（JSON）', `<pre class="code-box">${escapeHtml(JSON.stringify(saf, null, 2))}</pre>`)}`;

  const act = await apiJson('/api/v1/ops/activity?limit=25');
  document.querySelector('#tblActivity tbody').innerHTML = act.items.map((a) => {
    const rawInfo = a.stop_info || '';
    const zhInfo = zhStopInfo(rawInfo);
    const infoTech = rawInfo && zhInfo !== rawInfo ? ` <span class="tech-only"><code>${escapeHtml(rawInfo)}</code></span>` : '';
    return `
    <tr><td>${escapeHtml(a.recorded_at)}</td><td>${escapeHtml(zhPipelineStage(a.stage))}<span class="tech-only"> <code>${escapeHtml(a.stage)}</code></span></td><td><span class="badge ${a.status === 'FAILED' || a.status === 'REJECTED' ? 'danger' : 'ok'}">${escapeHtml(zhPipelineStatus(a.status))}</span></td><td>${escapeHtml(zhInfo)}${infoTech}</td></tr>`;
  }).join('');

  const iss = await apiJson('/api/v1/issues?limit=25');
  document.querySelector('#tblIssues tbody').innerHTML = iss.items.map((i) => `
    <tr><td><span class="badge warn">${escapeHtml(zhRuleCode(i.test_rule_code))}</span><span class="tech-only"> <code>${escapeHtml(i.test_rule_code)}</code></span></td><td class="tech-only"><code>${escapeHtml(i.error_code)}</code></td><td>${escapeHtml(i.summary)}</td><td>${escapeHtml(i.created_at)}</td></tr>
  `).join('');

  const passCount = Math.max(0, (act.items || []).filter((x) => x.status !== 'REJECTED' && x.status !== 'FAILED').length);
  const rejectCount = (iss.items || []).length;
  const totalBar = Math.max(1, passCount + rejectCount);
  const passW = Math.round((passCount / totalBar) * 320);
  const rejW = Math.max(0, 320 - passW);
  document.getElementById('pipelineSvgBar').innerHTML = `
    <div class="hint" style="margin-bottom:4px;"><strong>近期流转放行 vs 拦截分布：</strong>正常放行 ${passCount} 条 · 规则拦截 ${rejectCount} 条</div>
    <svg width="340" height="20" viewBox="0 0 340 20" role="img" aria-label="管道统计条">
      <rect x="0" y="3" width="${passW}" height="12" rx="3" fill="#007d52"></rect>
      <rect x="${passW}" y="3" width="${rejW}" height="12" rx="3" fill="#b13439"></rect>
    </svg>`;

  await loadConnectionsStatus();

  const p0 = await apiJson('/api/v1/reviews/phase0');
  document.getElementById('phase0ReviewBox').innerHTML = `
    <div class="hint" style="margin-bottom:8px;">以下关键业务口径待各业务部门负责人签字确权后，方可切换至正式生产使用。</div>
    <table><thead><tr><th>业务主题</th><th>当前工作口径</th><th>确权负责角色</th><th>确权状态</th></tr></thead><tbody>
      ${p0.decisions.map((d) => `<tr><td><strong>${escapeHtml(d.topic)}</strong><span class="tech-only"> (<code>${escapeHtml(d.id)}</code>)</span></td><td>${escapeHtml(d.baseline)}</td><td>${escapeHtml(d.owner)}</td><td><span class="badge warn">${escapeHtml(zhAuthority(d.authorityStatus))}</span></td></tr>`).join('')}
    </tbody></table>
    ${renderTechDetails('查看评审单与 Excel 填报模板文件位置', `<div>配套评审表：<code>${escapeHtml(p0.reviewSheetPath)}</code> · Excel 模板：<code>${escapeHtml(p0.excelTemplatePath)}</code></div>`)}`;

  const aud = await apiJson('/api/v1/audit?limit=30');
  document.querySelector('#tblAudit tbody').innerHTML = aud.items.map((a) => {
    const after = a.afterState || {};
    const resultBits = [];
    if (a.action === 'EXECUTE_BUSINESS_ACTION') {
      const st = String(after.status || '').toUpperCase();
      if (st === 'FAILED') resultBits.push('<span class="badge danger">动作失败已留存</span>');
      else if (st === 'REJECTED') resultBits.push('<span class="badge warn">动作被拒绝</span>');
      else if (st === 'SUCCEEDED') resultBits.push('<span class="badge ok">动作成功</span>');
      if (after.action) resultBits.push(`<span class="hint">${escapeHtml(zhAuditAction(after.action))}</span>`);
    } else if (String(a.action || '').startsWith('CLOSED_LOOP_')) {
      const st = String(after.status || '').toUpperCase();
      if (st) resultBits.push(`<span class="badge ${st === 'COMPLETED' ? 'ok' : (st === 'FAILED' ? 'danger' : 'warn')}">${escapeHtml(zhExecutionStatus(st))}</span>`);
    }
    const resultHtml = resultBits.length ? `<div style="margin-top:4px;">${resultBits.join(' ')}</div>` : '';
    return `
    <tr><td>${a.audit_seq}</td><td><strong>${escapeHtml(zhAuditAction(a.action))}</strong>${resultHtml}<span class="tech-only"> (<code>${escapeHtml(a.action)}</code>)</span></td><td>${escapeHtml(zhObjectKind(a.target_kind))}<span class="tech-only"> <code>${escapeHtml(a.target_kind)}:${escapeHtml(a.target_id)}@${escapeHtml(a.target_revision)}</code></span></td><td>${escapeHtml(a.actor)}</td><td class="tech-only"><code>${escapeHtml(a.record_sha256.slice(0, 16))}...</code></td><td>${escapeHtml(a.recorded_at)}</td></tr>
  `;
  }).join('');
}

async function refreshAll() {
  await Promise.all([
    loadHealth(),
    loadWorkbench(),
    loadConfig(),
    loadModelsAndUns(),
    loadOpsAndAudit(),
    window.DeviceProfiles ? window.DeviceProfiles.load() : Promise.resolve(),
  ]);
}

function connectWebSocket() {
  const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
  const ws = new WebSocket(`${proto}//${location.host}/ws/live`);
  const badge = document.getElementById('wsBadge');
  ws.onopen = () => {
    badge.textContent = '实时通道已连接';
    badge.className = 'badge ok';
  };
  ws.onmessage = async () => {
    await refreshAll();
  };
  ws.onclose = () => {
    badge.textContent = '实时通道已断开';
    badge.className = 'badge warn';
  };
}

document.addEventListener('DOMContentLoaded', async () => {
  applyTheme(localStorage.getItem('cdm_uns_theme') || 'dark');
  applyViewMode(localStorage.getItem('cdm_uns_view_mode') || 'business');
  if (window.Identity && typeof window.Identity.loadRoles === 'function') {
    await window.Identity.loadRoles();
  }

  document.addEventListener('cdm:actor-changed', () => {
    refreshLegacyModulesForActiveTab();
  });
  document.addEventListener('cdm:view-mode-changed', () => {
    refreshLegacyModulesForActiveTab();
  });

  document.getElementById('btnViewBusiness').addEventListener('click', () => applyViewMode('business'));
  document.getElementById('btnViewEngineering').addEventListener('click', () => applyViewMode('engineering'));

  document.getElementById('btnThemeToggle').addEventListener('click', () => {
    const cur = document.documentElement.getAttribute('data-theme') || 'dark';
    applyTheme(cur === 'dark' ? 'light' : 'dark');
  });

  document.getElementById('btnToggleSidebar').addEventListener('click', () => {
    document.getElementById('sidebar').classList.toggle('collapsed');
  });

  document.querySelectorAll('#sidebar .nav-item').forEach((btn) => {
    btn.addEventListener('click', () => switchMainTab(btn.dataset.tab));
  });

  document.getElementById('btnWsFactory').addEventListener('click', () => switchWorkspace('factory', 'workbench'));
  document.getElementById('btnWsGovernance').addEventListener('click', () => switchWorkspace('governance', 'gov-docs'));
  document.getElementById('btnGovNotice').addEventListener('click', () => {
    document.getElementById('govNoticeModal').classList.remove('hidden');
  });
  document.getElementById('btnCloseGovModal').addEventListener('click', () => {
    document.getElementById('govNoticeModal').classList.add('hidden');
  });
  document.getElementById('govNoticeModal').addEventListener('click', (e) => {
    if (e.target.id === 'govNoticeModal') {
      document.getElementById('govNoticeModal').classList.add('hidden');
    }
  });
  document.getElementById('btnValidationNotice').addEventListener('click', () => {
    document.getElementById('validationModal').classList.remove('hidden');
  });
  document.getElementById('btnCloseValidationModal').addEventListener('click', () => {
    document.getElementById('validationModal').classList.add('hidden');
  });
  document.getElementById('validationModal').addEventListener('click', (e) => {
    if (e.target.id === 'validationModal') {
      document.getElementById('validationModal').classList.add('hidden');
    }
  });

  document.querySelectorAll('.subtabs').forEach((container) => {
    container.querySelectorAll('.subtab-btn').forEach((btn) => {
      btn.addEventListener('click', () => switchSubtab(container.id, btn.dataset.subtab));
    });
  });

  document.getElementById('envSelect').addEventListener('change', async (e) => {
    await apiJson('/api/v1/environment', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ environment: e.target.value }),
    });
    if (window.Conn) window.Conn.reset();
    showToast(`已切换至隔离环境：${zhEnv(e.target.value)}`);
    await refreshAll();
  });

  document.getElementById('btnImportSampleWo').addEventListener('click', async () => {
    try {
      const res = await apiJson('/api/v1/workbench/work-orders/import', { method: 'POST' });
      showToast(`已导入受控样例工单 ${res.imported} 条`);
      await refreshAll();
    } catch (err) {
      showToast(err.message, true);
    }
  });

  document.getElementById('inputUploadXlsx').addEventListener('change', async (e) => {
    const file = e.target.files[0];
    if (!file) return;
    const fd = new FormData();
    fd.append('file', file);
    try {
      const res = await apiJson('/api/v1/workbench/work-orders/import', { method: 'POST', body: fd });
      showToast(`已上传导入 Excel 工单 ${res.imported} 条`);
      await refreshAll();
    } catch (err) {
      showToast(err.message, true);
    }
  });

  document.querySelectorAll('.sim-btn').forEach((btn) => {
    btn.addEventListener('click', async () => {
      try {
        const res = await apiJson('/api/v1/workbench/simulate', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ mode: btn.dataset.mode }),
        });
        const label = btn.textContent.trim();
        const statusHtml = res.accepted
          ? '<span class="badge ok">已校验入账</span>'
          : '<span class="badge danger">已被规则拦截</span>';
        const extra = res.ncrRecord ? ' · 已自动生成待处置异常单' : (res.activeAssetId ? ` · 当前设备：${escapeHtml(zhAssetName(res.activeAssetId))}` : '');
        document.getElementById('simResultBox').innerHTML = `
          <div><strong>执行演练：</strong>${escapeHtml(label)} · ${statusHtml}${extra}</div>
          ${renderTechDetails('查看原始返回报文（JSON）', `<pre class="code-box">${escapeHtml(JSON.stringify(res, null, 2))}</pre>`)}`;
        showToast(res.accepted ? `演练完成：${label}` : `已拦截：${label}`, !res.accepted);
        await refreshAll();
      } catch (err) {
        showToast(err.message, true);
      }
    });
  });

  document.getElementById('btnReleaseGate').addEventListener('click', async () => {
    try {
      const res = await apiJson('/api/v1/workbench/quality-gate/release', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          productSnId: document.getElementById('qgrSnInput').value.trim(),
          approverId: document.getElementById('qgrApproverInput').value.trim(),
          publisherId: document.getElementById('qgrPublisherSelect').value,
          actor: _currentApiIdentity().actorId,
          role: _currentApiIdentity().role,
        }),
      });
      document.getElementById('qualityPkgPreview').innerHTML = `
        <div><span class="badge ok">质量门放行已签发</span> 已锁定单件实装物料谱系与质量证据。</div>
        ${renderTechDetails('查看质量门放行原始回执（JSON）', `<pre class="code-box">${escapeHtml(JSON.stringify(res, null, 2))}</pre>`)}`;
      showToast('质量门放行并锁定单件实装谱系成功');
      await refreshAll();
    } catch (err) {
      showToast(err.message, true);
    }
  });

  document.getElementById('btnExportPackage').addEventListener('click', async () => {
    const sn = document.getElementById('qgrSnInput').value.trim();
    const pkg = await apiJson(`/api/v1/workbench/quality-package/${encodeURIComponent(sn)}`);
    document.getElementById('qualityPkgPreview').innerHTML = `
      <div><span class="badge ok">单件质量包已生成</span> 包含过程实测 ${pkg.summary ? pkg.summary.parameterCount : '-'} 条、异常单 ${pkg.summary ? pkg.summary.ncrCount : '-'} 条、放行签核 ${pkg.summary ? pkg.summary.qualityGateCount : '-'} 条。</div>
      ${renderTechDetails('查看质量包防伪指纹与原始结构（JSON）', `<div>SHA-256：<code>${escapeHtml(pkg.packageSha256)}</code></div><pre class="code-box">${escapeHtml(JSON.stringify(pkg, null, 2))}</pre>`)}`;
    const blob = new Blob([JSON.stringify(pkg, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `quality-package-${sn}.json`;
    a.click();
    URL.revokeObjectURL(url);
    showToast(`已生成并下载单件质量包（${sn}）`);
  });

  document.getElementById('formAddBinding').addEventListener('submit', async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    try {
      await apiJson('/api/v1/config/bindings', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(Object.fromEntries(fd.entries())),
      });
      showToast('新增点位绑定已通过核心校验并保存');
      await refreshAll();
    } catch (err) {
      showToast(err.message, true);
    }
  });

  document.getElementById('btnImportCsv').addEventListener('click', async () => {
    try {
      const res = await apiJson('/api/v1/config/bindings/csv', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ csvText: document.getElementById('csvBindingsInput').value }),
      });
      showToast(`CSV 批量导入 ${res.imported} 条绑定`);
      await refreshAll();
    } catch (err) {
      showToast(err.message, true);
    }
  });

  document.getElementById('btnDeleteNode').addEventListener('click', async () => {
    const nodeId = document.getElementById('dagDeleteSelect').value;
    const box = document.getElementById('dagImpactBox');
    try {
      await apiJson(`/api/v1/config/nodes/${encodeURIComponent(nodeId)}`, { method: 'DELETE' });
      box.textContent = `节点 ${nodeId} 无下游引用，已安全删除。`;
      showToast(`已删除无引用节点 ${nodeId}`);
      await refreshAll();
    } catch (err) {
      box.textContent = `DAG 引用阻断：${err.message}`;
      showToast(err.message, true);
    }
  });

  document.getElementById('btnPublishDraft').addEventListener('click', async () => {
    try {
      await apiJson('/api/v1/config/draft/publish', { method: 'POST' });
      showToast('配置草稿已自动备份并发布至运行态');
      await refreshAll();
    } catch (err) {
      showToast(err.message, true);
    }
  });

  document.getElementById('btnDiscardDraft').addEventListener('click', async () => {
    await apiJson('/api/v1/config/draft/discard', { method: 'POST' });
    showToast('已丢弃未发布草稿');
    await loadConfig();
  });

  document.getElementById('btnRefreshBackups').addEventListener('click', loadConfig);

  document.getElementById('btnDraftBarDiff').addEventListener('click', () => switchMainTab('changes'));
  document.getElementById('btnDraftBarPublish').addEventListener('click', async () => {
    try {
      await apiJson('/api/v1/config/draft/publish', { method: 'POST' });
      showToast('配置草稿已自动备份并发布至运行态');
      await refreshAll();
    } catch (err) {
      showToast(err.message, true);
    }
  });
  document.getElementById('btnDraftBarDiscard').addEventListener('click', async () => {
    await apiJson('/api/v1/config/draft/discard', { method: 'POST' });
    showToast('已丢弃未发布草稿');
    await refreshAll();
  });

  // Conditions 视图事件
  document.getElementById('condSearchInput').addEventListener('input', renderConditionsTableAndDetail);
  document.getElementById('condFilterType').addEventListener('change', renderConditionsTableAndDetail);
  document.getElementById('btnToggleNewCond').addEventListener('click', () => {
    document.getElementById('newConditionDrawer').classList.toggle('hidden');
  });
  document.getElementById('btnCloseNewCond').addEventListener('click', () => {
    document.getElementById('newConditionDrawer').classList.add('hidden');
  });

  document.getElementById('formStageCondition').addEventListener('submit', async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    const raw = Object.fromEntries(fd.entries());
    const payload = {
      action: 'upsert',
      conditionId: raw.conditionId,
      name: raw.name,
      conditionType: raw.conditionType,
      pointId: raw.pointId,
      enabled: true,
    };
    if (raw.conditionType === 'condition.aggregate') {
      payload.windowIntervalMs = Number(raw.windowIntervalMs || 15000);
    } else if (raw.conditionType === 'condition.deadband') {
      payload.deadbandMode = 'absolute';
      payload.deadbandValue = Number(raw.deadbandValue || 0.2);
    } else if (raw.conditionType === 'condition.alarm') {
      payload.alarmType = 'Time';
      payload.intervalBeforeAlarmMs = Number(raw.windowIntervalMs || 15000);
    }
    try {
      await apiJson('/api/v1/config/draft/conditions', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      showToast(`受控规则 ${raw.conditionId} 已暂存至草稿`);
      document.getElementById('newConditionDrawer').classList.add('hidden');
      await loadConfig();
    } catch (err) {
      showToast(err.message, true);
    }
  });

  document.getElementById('btnSelectedCondIndex').addEventListener('click', async () => {
    if (!state.selectedCondId) return;
    try {
      const res = await apiJson(`/api/v1/conditions/${encodeURIComponent(state.selectedCondId)}/index`);
      const entries = res.entries || [];
      document.getElementById('conditionIndexBox').innerHTML = `
        <div><strong>当前窗口缓存样本数：</strong>${entries.length} 条</div>
        ${renderTechDetails('查看原始缓存样本（JSON）', `<pre class="code-box">${escapeHtml(JSON.stringify(res, null, 2))}</pre>`)}`;
    } catch (err) {
      document.getElementById('conditionIndexBox').textContent = err.message;
      showToast(err.message, true);
    }
  });

  document.getElementById('btnSelectedCondReset').addEventListener('click', async () => {
    if (!state.selectedCondId) return;
    try {
      const res = await apiJson(`/api/v1/conditions/${encodeURIComponent(state.selectedCondId)}/reset-index`, { method: 'POST' });
      document.getElementById('conditionIndexBox').innerHTML = `
        <div><span class="badge ok">已清空窗口缓存</span></div>
        ${renderTechDetails('查看清理回执（JSON）', `<pre class="code-box">${escapeHtml(JSON.stringify(res, null, 2))}</pre>`)}`;
      showToast('已清空规则窗口缓存');
      await loadConfig();
    } catch (err) {
      showToast(err.message, true);
    }
  });

  document.getElementById('liveUnsNsFilter').addEventListener('change', loadLiveUnsMessages);
  document.getElementById('btnRefreshLiveUns').addEventListener('click', loadLiveUnsMessages);
  document.getElementById('btnProbeConnections').addEventListener('click', async () => {
    await loadConnectionsStatus();
    showToast('已刷新核心运行服务状态检查');
  });
  document.getElementById('btnRelayOutbox').addEventListener('click', async () => {
    const res = await apiJson('/api/v1/ops/outbox/relay', { method: 'POST' });
    document.getElementById('relayResultBox').innerHTML = `
      <div><span class="badge ${res.brokerReachable === false ? 'warn' : 'ok'}">${res.brokerReachable === false ? '消息总线未就绪' : '投递执行完成'}</span> · ${escapeHtml(res.message || '')}</div>
      ${renderTechDetails('查看待发消息投递回执（JSON）', `<pre class="code-box">${escapeHtml(JSON.stringify(res, null, 2))}</pre>`)}`;
    showToast(res.message || '待发业务消息投递执行完成', res.brokerReachable === false);
    await refreshAll();
  });

  document.getElementById('btnTestSaf').addEventListener('click', async () => {
    const res = await apiJson('/api/v1/ops/saf/test-cycle', { method: 'POST' });
    showToast(`断网缓冲演练完成，已恢复补传 ${res.drainResult.drained} 条`);
    await refreshAll();
  });

  document.getElementById('btnVerifyAudit').addEventListener('click', async () => {
    const res = await apiJson('/api/v1/audit/verify');
    document.getElementById('auditVerifyBox').innerHTML = `
      <div><span class="badge ${res.valid ? 'ok' : 'danger'}">${res.valid ? '全链存证完整无篡改' : '检测到存证异常'}</span> · 共核验 ${res.checkedCount ?? '-'} 条记录</div>
      ${renderTechDetails('查看底层哈希链核验详情（JSON）', `<pre class="code-box">${escapeHtml(JSON.stringify(res, null, 2))}</pre>`)}`;
    showToast(res.valid ? '审计存证链完整有效' : '审计存证链检测到异常', !res.valid);
  });

  await refreshAll();
  connectWebSocket();
});
