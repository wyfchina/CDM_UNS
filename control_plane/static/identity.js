/* 候选版统一身份上下文：顶栏角色选择、请求头/请求体同步、可操作范围摘要。 */
(function () {
  'use strict';

  const STORAGE_KEY = 'cdm_uns_identity_v1';
  const DEFAULT_ROLE = 'operator';
  const DEFAULT_ACTOR_BY_ROLE = {
    'operator': 'operator-1',
    'team-lead': 'team-lead-1',
    'quality-engineer': 'quality-engineer',
    'equipment-engineer': 'equipment-sim',
    'governance-approver': 'governance-approver',
    'platform-admin': 'platform-admin',
    'auditor': 'auditor-1',
    'lot-controller': 'lot-controller-1',
  };
  const FALLBACK_ROLES = [
    { roleId: 'operator', displayName: '操作员', actions: [] },
    { roleId: 'team-lead', displayName: '班组长', actions: [] },
    { roleId: 'quality-engineer', displayName: '质量人员', actions: [] },
    { roleId: 'equipment-engineer', displayName: '设备人员', actions: [] },
    { roleId: 'governance-approver', displayName: '治理审批人', actions: [] },
    { roleId: 'platform-admin', displayName: '平台管理员', actions: [] },
    { roleId: 'auditor', displayName: '只读审计', actions: [] },
    { roleId: 'lot-controller', displayName: '批次影响分析控制员', actions: [] },
  ];
  const ACTION_LABELS = {
    AdoptWorkOrder: '接收并锁定工单',
    ConfirmProduct: '确认单件身份',
    StartOperation: '开始工序执行',
    ConsumeMaterial: '登记物料消耗',
    RunClosedLoop: '执行单件制造闭环',
    ResumeClosedLoop: '续跑恢复制造闭环',
    IngestAsyncEvent: '接收异步业务事件',
    CreateNonconformance: '登记不合格项',
    DisposeNonconformance: '处置不合格项',
    RequestInspection: '提交检验申请',
    RequestQualityRelease: '申请质量放行',
    ApproveQualityRelease: '签核质量放行',
    RevokeQualityRelease: '撤回质量放行',
    RecordParameter: '记录过程参数',
    ApproveChangeRequest: '审批变更单',
    ApplyChangeRequest: '应用变更单',
    RollbackChangeRequest: '回滚已生效变更',
    ApplySourceRevision: '应用来源修订',
    PromoteIntegrationCandidate: '确认外部候选转为正式对象',
    ResolveAssemblyConflict: '裁决多源拼装冲突',
    ManageCredentials: '管理凭据',
    ViewSecurity: '查看凭据清单（已脱敏）',
    ManageDeployment: '管理部署信息',
    ViewDeployment: '查看部署与日志',
    BackupLedger: '备份账本',
    RestoreLedger: '恢复账本',
    ViewLotImpact: '查看批次影响评估',
    AssessLotImpact: '同步与评估物料批次',
    ApplyLotDisposition: '执行批次处置',
    ContainLotImpact: '围堵受影响批次',
    CloseLotImpact: '关闭批次影响处置',
    IngestLotImpactEvent: '接收批次影响事件',
  };

  const state = {
    roles: FALLBACK_ROLES.map((role) => ({ ...role, actions: [...role.actions] })),
    identity: { role: DEFAULT_ROLE, actorId: DEFAULT_ACTOR_BY_ROLE[DEFAULT_ROLE] },
    loaded: false,
  };

  function esc(value) {
    return String(value == null ? '' : value).replace(/[&<>"']/g, (ch) => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
    }[ch]));
  }

  function roleMeta(roleId) {
    return state.roles.find((role) => role.roleId === roleId) || null;
  }

  function roleDisplayName(roleId) {
    const meta = roleMeta(roleId);
    return meta ? meta.displayName : (roleId || '未识别角色');
  }

  function actorForRole(roleId) {
    return DEFAULT_ACTOR_BY_ROLE[roleId] || roleId || 'operator-1';
  }

  function actionLabel(action) {
    return ACTION_LABELS[action] || action;
  }

  function rolesForAction(action) {
    if (!action) return [];
    return state.roles.filter((role) => Array.isArray(role.actions) && role.actions.includes(action));
  }

  function actionSummary(roleId) {
    const meta = roleMeta(roleId);
    if (!meta || !Array.isArray(meta.actions) || !meta.actions.length) return '暂无可执行动作';
    const labels = [];
    meta.actions.forEach((action) => {
      const label = actionLabel(action);
      if (!labels.includes(label)) labels.push(label);
    });
    return labels.slice(0, 4).join('、') + (labels.length > 4 ? ` 等 ${labels.length} 类动作` : '');
  }

  function readStored() {
    try {
      const raw = localStorage.getItem(STORAGE_KEY);
      if (!raw) return null;
      const parsed = JSON.parse(raw);
      if (parsed && typeof parsed === 'object' && typeof parsed.role === 'string') {
        return { role: parsed.role, actorId: typeof parsed.actorId === 'string' ? parsed.actorId : '' };
      }
    } catch (_) {
      // 忽略损坏的本地缓存，回退到默认身份
    }
    return null;
  }

  function persist() {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(state.identity));
    } catch (_) {
      // 本地存储不可用时仍保持当前会话身份
    }
  }

  function normalizeIdentity() {
    if (!roleMeta(state.identity.role)) {
      state.identity = { role: DEFAULT_ROLE, actorId: actorForRole(DEFAULT_ROLE) };
    }
    if (!state.identity.actorId) {
      state.identity.actorId = actorForRole(state.identity.role);
    }
    persist();
  }

  function getIdentity() {
    return { role: state.identity.role, actorId: state.identity.actorId };
  }

  function withActor(payload, includeRole = true) {
    const copy = { ...(payload || {}) };
    const current = getIdentity();
    copy.actor = current.actorId;
    if (includeRole) copy.role = current.role;
    return copy;
  }

  function renderScope() {
    const pop = document.getElementById('identityScopePopover');
    if (!pop) return;
    const current = getIdentity();
    const meta = roleMeta(current.role);
    const actions = meta && Array.isArray(meta.actions) ? meta.actions : [];
    const actionItems = actions.length
      ? `<ul class="identity-action-list">${actions.map((action) => `<li>${esc(actionLabel(action))}</li>`).join('')}</ul>`
      : '<div class="hint">当前角色暂未登记可操作动作。</div>';
    pop.innerHTML = `
      <div class="identity-pop-head">
        <strong>${esc(roleDisplayName(current.role))}</strong>
        <button type="button" class="icon-btn identity-pop-close" id="btnIdentityScopeClose" aria-label="关闭范围说明">×</button>
      </div>
      <div class="identity-scope-summary">可操作范围：${esc(actionSummary(current.role))}</div>
      ${actionItems}
      <div class="hint">切换角色后，新发起的业务动作会按当前身份记录责任人并校验权限。</div>
      <details class="tech-details"><summary>查看身份与权限编码</summary>
        <div class="tech-details-body">
          <div>角色标识：<code>${esc(current.role)}</code> · 身份标识：<code>${esc(current.actorId)}</code></div>
          <div>动作编码：<code>${esc(actions.join(', ') || '-')}</code></div>
        </div>
      </details>`;
    document.getElementById('btnIdentityScopeClose')?.addEventListener('click', () => pop.classList.add('hidden'));
    const mode = document.documentElement.getAttribute('data-view-mode') || 'business';
    pop.querySelectorAll('details.tech-details').forEach((details) => { details.open = mode === 'engineering'; });
  }

  function renderSelect() {
    const select = document.getElementById('identitySelect');
    const current = getIdentity();
    if (select) {
      select.innerHTML = state.roles.map((role) => `<option value="${esc(role.roleId)}"${role.roleId === current.role ? ' selected' : ''}>${esc(role.displayName)}</option>`).join('');
      select.value = current.role;
      select.title = `当前操作身份：${roleDisplayName(current.role)}（${current.actorId}）；切换后将同步请求头、请求体与审计责任人`;
    }
    const summary = document.getElementById('identityScopeHint');
    if (summary) summary.textContent = actionSummary(current.role);
    renderScope();
  }

  function emitChange(previous) {
    const detail = { ...getIdentity(), displayName: roleDisplayName(getIdentity().role), previous };
    document.dispatchEvent(new CustomEvent('cdm:actor-changed', { detail }));
  }

  function setIdentity(next, options = {}) {
    const prev = getIdentity();
    const candidateRole = next && next.role && roleMeta(next.role) ? next.role : state.identity.role;
    let candidateActor = next && typeof next.actorId === 'string' && next.actorId.trim()
      ? next.actorId.trim()
      : (candidateRole === prev.role && prev.actorId ? prev.actorId : actorForRole(candidateRole));
    if (candidateRole !== prev.role && (!next || !next.actorId)) candidateActor = actorForRole(candidateRole);
    const updated = { role: candidateRole, actorId: candidateActor };
    const changed = updated.role !== prev.role || updated.actorId !== prev.actorId;
    state.identity = updated;
    persist();
    renderSelect();
    if (changed && !options.silent) emitChange(prev);
    return getIdentity();
  }

  async function loadRoles() {
    try {
      if (typeof apiJson === 'function') {
        const data = await apiJson('/api/v1/authorization/roles');
        if (data && Array.isArray(data.roles) && data.roles.length) {
          state.roles = data.roles.map((role) => ({
            roleId: String(role.roleId || ''),
            displayName: String(role.displayName || role.roleId || '未命名角色'),
            actions: Array.isArray(role.actions) ? role.actions.map(String) : [],
          })).filter((role) => role.roleId);
        }
      }
    } catch (_) {
      // 接口不可用时使用内置角色目录，避免阻断页面加载
    }
    state.loaded = true;
    const stored = readStored();
    if (stored && roleMeta(stored.role)) {
      state.identity = {
        role: stored.role,
        actorId: stored.actorId || actorForRole(stored.role),
      };
    } else {
      normalizeIdentity();
    }
    renderSelect();
    return state.roles.slice();
  }

  function init() {
    const select = document.getElementById('identitySelect');
    select?.addEventListener('change', (event) => {
      const role = event.target.value;
      setIdentity({ role, actorId: actorForRole(role) });
      const current = getIdentity();
      window.showToast?.(`已切换为${roleDisplayName(current.role)}（${actionSummary(current.role)}）`);
    });
    const scopeBtn = document.getElementById('btnIdentityScope');
    const pop = document.getElementById('identityScopePopover');
    scopeBtn?.addEventListener('click', (event) => {
      event.stopPropagation();
      if (!pop) return;
      pop.classList.toggle('hidden');
      if (!pop.classList.contains('hidden')) renderScope();
    });
    document.addEventListener('click', (event) => {
      if (!pop || pop.classList.contains('hidden')) return;
      if (event.target.closest('#identitySwitch') || event.target.closest('#identityScopePopover')) return;
      pop.classList.add('hidden');
    });
    document.addEventListener('cdm:view-mode-changed', () => renderScope());
  }

  window.Identity = {
    init,
    loadRoles,
    getIdentity,
    get: getIdentity,
    setIdentity,
    withActor,
    roles: () => state.roles.map((role) => ({ ...role, actions: [...role.actions] })),
    roleMeta,
    roleDisplayName,
    actorForRole,
    actionLabel,
    rolesForAction,
    actionSummary,
    isLoaded: () => state.loaded,
  };

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
}());