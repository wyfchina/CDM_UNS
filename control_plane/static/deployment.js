/* PC-5 部署与安全运维：部署概览、凭据保护、账本备份、结构化日志与按请求编号排查。 */
(function () {
  'use strict';

  const UI = window.UI;
  const esc = UI.esc;
  const CREDENTIAL_TYPES = ['api_key', 'oauth', 'token'];
  const SYSTEM_KINDS = ['MES', 'QMS', 'ERP', 'PLM', 'WMS', 'SCADA', 'SIMULATOR'];
  const LOG_EVENT_LABELS = {
    http_request: '接口访问',
    credential_stored: '凭据已保存',
    credential_rotated: '凭据已轮换',
    credential_revoked: '凭据已吊销',
    ledger_backup: '账本备份',
    websocket_connect: '实时通道连接',
    startup: '服务启动',
    shutdown: '服务停止',
  };
  const state = {
    loaded: false,
    loading: false,
    overview: null,
    overviewError: null,
    live: null,
    ready: null,
    validation: null,
    validationError: null,
    credentials: [],
    credentialsError: null,
    selectedCredentialId: '',
    logs: [],
    logsError: null,
    logsLoading: false,
    readyError: null,
    backupResult: null,
    backupError: null,
    busy: false,
    actionError: null,
    actionMessage: '',
    form: { backupLabel: 'manual-ui' },
    logFilters: { level: '', requestId: '', keyword: '' },
    pendingScrollToLogs: false,
  };

  function rootEl() {
    return document.getElementById('deploymentRoot');
  }

  function backupRootEl() {
    return document.getElementById('deploymentBackupRoot');
  }

  function isActive() {
    const panel = document.getElementById('tab-ops');
    return Boolean(panel && panel.classList.contains('active'));
  }

  function identityHint() {
    if (!window.Identity) return '';
    const identity = window.Identity.getIdentity();
    return `${window.Identity.roleDisplayName(identity.role)}（${identity.actorId}）`;
  }

  function logEventLabel(value) {
    const key = String(value || '');
    return LOG_EVENT_LABELS[key] || '系统运行记录';
  }

  function httpOutcomeLabel(statusCode) {
    const code = Number(statusCode);
    if (!Number.isFinite(code) || !code) return '-';
    if (code >= 500) return UI.badge('服务异常', 'danger');
    if (code >= 400) return UI.badge('请求未通过', 'warn');
    return UI.badge('处理成功', 'ok');
  }

  function scenarioLabel(scenarioId) {
    const known = {
      'pilot-tightening-helium': '拧紧与氦检漏单件质量闭环',
      'material-lot-impact': '物料批次影响分析与隔离处置',
    };
    if (!scenarioId) return '未配置';
    return known[scenarioId] || `${scenarioId}（未识别）`;
  }

  function friendlyRevision(rev) {
    if (!rev) return '未记录';
    const match = String(rev).match(/^rev-(\d+)$/i);
    return match ? `第 ${Number(match[1])} 版` : String(rev);
  }

  function renderOverviewCard() {
    const overview = state.overview;
    let body = '';
    if (state.overviewError) {
      body = UI.errorBox(state.overviewError);
    } else if (!overview) {
      body = UI.empty('正在读取部署概览…');
    } else {
      const deployment = overview.deployment || {};
      const config = overview.configuration || {};
      const storage = overview.storage || (overview.health && overview.health.checks && overview.health.checks.storage) || {};
      const healthStatus = String((overview.health && overview.health.status) || overview.status || '').toUpperCase();
      const healthy = healthStatus === 'OK' || healthStatus === 'HEALTHY' || healthStatus === 'UP';
      const liveOk = Boolean(state.live);
      const readyOk = Boolean(state.ready);
      const validation = state.validation;
      const contract = validation && validation.contractTestSummary ? validation.contractTestSummary : {};
      const validationHtml = validation
        ? `<div><strong>当前验证状态：</strong>${UI.badge(validation.statusLabel || '状态待确认', validation.status === 'simulated_contract_verified' ? 'ok' : 'warn')}
            <span class="hint">当前场景：${esc((validation.currentScenario && validation.currentScenario.name) || scenarioLabel(config.scenarioId))} · 契约测试 ${esc(contract.passed ?? '-')}/${esc(contract.total ?? '-')} 项通过</span></div>
          <div class="hint">${esc(validation.disclaimer || '仅代表候选版契约验证范围，不代表客户真实系统已连通或现场验收完成。')}</div>`
        : (state.validationError ? `<div><strong>当前验证状态：</strong>${UI.errorBox(state.validationError)}</div>` : '<div><strong>当前验证状态：</strong>正在读取…</div>');
      body = `<div class="kv-box">
          <div><strong>部署编号：</strong>${esc(deployment.deploymentId || '未登记（开发运行模式）')} · <strong>当前版本：</strong>${esc(overview.version || deployment.packageVersion || '-')} · <strong>运行环境：</strong>${esc(zhEnv(overview.environment))} · <strong>健康状态：</strong>${healthy ? UI.badge('运行正常', 'ok') : UI.badge('存在异常待确认', 'warn')}</div>
          <div><strong>企业 / 站点：</strong>${esc(config.enterprise || '未配置')} / ${esc(deployment.siteName || config.site || '未配置')} · <strong>当前场景：</strong>${esc(scenarioLabel(config.scenarioId))} · <strong>配置版本：</strong>${esc(friendlyRevision(config.configVersion))}</div>
          <div><strong>存活检查：</strong>${liveOk ? UI.badge('存活正常', 'ok') : UI.badge('存活待确认', 'warn')} · <strong>就绪检查：</strong>${readyOk ? UI.badge('服务就绪', 'ok') : UI.badge('尚未就绪', 'warn')}
            ${state.readyError ? `<span class="hint">${esc(state.readyError.message || '就绪检查未通过')}</span>` : ''}</div>
          <div><strong>存储方式：</strong>${storage.singleInstance ? '本地内嵌单实例存储（同一时刻仅一个服务实例写入）' : '受控持久化存储'} · <strong>数据持久化：</strong>${storage.path ? '已启用，重启不丢失业务记录' : '按部署配置运行'}</div>
          ${validationHtml}
        </div>
        ${UI.tech('查看部署编号、站点、存储路径与健康检查技术明细', `${UI.techJson('部署概览原始数据', overview)}${storage.path ? `<div class="hint" style="margin-top:6px;">存储引擎：SQLite 单实例 · 数据库路径：<code>${esc(storage.path)}</code></div>` : ''}`)}`;
    }
    return `<div class="card">
      <div class="card-head"><h3>部署与运行概览</h3><button type="button" class="btn secondary sm" id="btnOpsRefreshOverview">刷新概览</button></div>
      ${body}
    </div>`;
  }

  function selectedCredential() {
    return state.credentials.find((cred) => cred.credentialId === state.selectedCredentialId) || null;
  }

  function renderCredentialList() {
    if (state.credentialsError) return UI.errorBox(state.credentialsError);
    if (!state.credentials.length) return UI.empty('还没有登记连接器凭据', '可在下方新增第一条凭据；列表只显示脱敏元数据，不显示密钥明文。');
    return `<div class="table-wrap"><table class="data-table">
      <thead><tr><th>凭据</th><th>连接器编号</th><th>外部系统</th><th>凭据类型</th><th>状态</th><th>到期时间</th><th>最近更新</th><th>操作</th></tr></thead>
      <tbody>${state.credentials.map((cred) => {
        const selected = cred.credentialId === state.selectedCredentialId;
        const primary = cred.label || cred.credentialId;
        return `<tr class="${selected ? 'row-selected' : ''}">
          <td><strong>${esc(primary)}</strong>${cred.label ? ` <span class="tech-only">· <code>${esc(cred.credentialId)}</code></span>` : ''}</td>
          <td>${esc(cred.connectorId || '-')}</td>
          <td>${esc(zhSystemKind(cred.systemKind))}</td>
          <td>${esc(zhCredentialType(cred.credentialType))}</td>
          <td>${UI.badge(zhCredentialStatus(cred.status), UI.statusTone(cred.status))}</td>
          <td>${esc(UI.fmtTime(cred.expiresAt))}</td>
          <td>${esc(UI.fmtTime(cred.updatedAt || cred.rotatedAt || cred.createdAt))}</td>
          <td><button type="button" class="btn secondary sm" data-select-credential="${esc(cred.credentialId)}">轮换 / 吊销</button></td>
        </tr>`;
      }).join('')}</tbody>
    </table></div>`;
  }

  function renderCredentialForms() {
    const selected = selectedCredential();
    const systemOptions = SYSTEM_KINDS.map((kind) => `<option value="${esc(kind)}">${esc(zhSystemKind(kind))}</option>`).join('');
    const typeOptions = CREDENTIAL_TYPES.map((type) => `<option value="${esc(type)}">${esc(zhCredentialType(type))}</option>`).join('');
    const actionPanel = selected ? `
      <div class="card" id="credentialActionPanel">
        <div class="card-head"><h3>轮换或吊销凭据：${esc(selected.label || selected.credentialId)}</h3>${UI.badge(zhCredentialStatus(selected.status), UI.statusTone(selected.status))}</div>
        <p class="hint">轮换会生成新的加密记录并使旧密钥失效；吊销后连接器将无法再使用该凭据。操作回执和列表都不会显示密钥明文。</p>
        <form id="formCredentialRotate" class="form-grid">
          <label>新密钥值
            <input type="password" name="secret" autocomplete="new-password" placeholder="输入新的 API 密钥 / 令牌值" required />
            <span class="hint">提交后立即清空输入框，不在页面或本地存储中保留。</span>
          </label>
          <label>到期时间（可选）
            <input name="expiresAt" placeholder="例如：2027-12-31T23:59:59Z" />
          </label>
          <div class="span-2"><button type="submit" class="btn primary" ${state.busy ? 'disabled' : ''}>轮换密钥</button></div>
        </form>
        <form id="formCredentialRevoke" class="form-grid" style="margin-top:12px;">
          <label class="span-2">吊销原因
            <input name="reason" placeholder="例如：人员交接或疑似泄露，立即停用" />
          </label>
          <div class="span-2"><button type="submit" class="btn danger" ${state.busy ? 'disabled' : ''}>确认吊销凭据</button></div>
        </form>
      </div>` : `<div class="card" id="credentialActionPanel">
        <div class="card-head"><h3>轮换或吊销凭据</h3></div>
        ${UI.empty('请从上方凭据列表选择一条凭据', '选择后可轮换密钥或吊销凭据；输入框不会预先填充任何密钥内容。')}
      </div>`;
    return `<div class="grid-2">
      <div class="card">
        <div class="card-head"><h3>新增连接器凭据</h3><span class="hint">操作身份：${esc(identityHint())}</span></div>
        <p class="hint">密钥只提交给服务端加密保存；页面、日志和接口回执均不返回明文。需要平台管理员身份。</p>
        <form id="formCredentialCreate" class="form-grid">
          <label>凭据编号<input name="credentialId" placeholder="例如：cred-mes-ui-01" required /></label>
          <label>连接器编号<input name="connectorId" placeholder="例如：conn-mes-01" required /></label>
          <label>外部系统<select name="systemKind">${systemOptions}</select></label>
          <label>凭据类型<select name="credentialType">${typeOptions}</select></label>
          <label>凭据名称<input name="label" placeholder="例如：生产执行系统接口凭据" /></label>
          <label>到期时间（可选）<input name="expiresAt" placeholder="例如：2027-12-31T23:59:59Z" /></label>
          <label class="span-2">密钥值
            <input type="password" name="secret" autocomplete="new-password" placeholder="输入 API 密钥 / 令牌值（密文输入）" required />
            <span class="hint">创建成功后输入框会自动清空；服务端仅返回脱敏元数据。</span>
          </label>
          <div class="span-2"><button type="submit" class="btn primary" ${state.busy ? 'disabled' : ''}>保存凭据</button></div>
        </form>
      </div>
      ${actionPanel}
    </div>`;
  }

  function renderCredentialsCard() {
    return `<div class="card">
      <div class="card-head"><h3>连接器凭据保护</h3><div class="actions-inline"><span class="hint">共 ${state.credentials.length} 条</span><button type="button" class="btn secondary sm" id="btnOpsRefreshCredentials">刷新凭据</button></div></div>
      ${state.actionError ? UI.errorBox(state.actionError) : ''}
      ${state.actionMessage ? `<div class="kv-box ok-box" style="margin-bottom:10px;">${esc(state.actionMessage)}</div>` : ''}
      ${renderCredentialList()}
    </div>
    ${!state.credentialsError ? renderCredentialForms() : ''}`;
  }

  function renderBackupCard() {
    const result = state.backupResult;
    const resultHtml = result ? `<div class="kv-box ok-box" style="margin-top:10px;">
        <div><strong>备份已完成：</strong>${esc(UI.fmtTime(result.createdAt))} · 完整性校验：${result.integrity && result.integrity.passed !== false ? UI.badge('校验通过', 'ok') : UI.badge('待核对', 'warn')}</div>
        <div class="hint">备份文件已写入服务器受控备份目录，仅平台管理员可核对保存位置。</div>
        ${UI.tech('查看备份文件与校验技术明细', UI.techJson('账本备份回执', result))}
      </div>` : '';
    return `<div class="card">
      <div class="card-head"><h3>账本备份</h3><span class="hint">操作身份：${esc(identityHint())}</span></div>
      <p class="hint">执行一次账本一致性备份并校验完整性。需要平台管理员身份；备份文件保存在服务器备份目录。</p>
      <form id="formOpsBackup" class="form-grid">
        <label>备份说明<input name="label" value="${esc(state.form.backupLabel)}" placeholder="例如：升级前手动备份" /></label>
        <div class="actions-inline" style="align-self:end;"><button type="submit" class="btn primary" ${state.busy ? 'disabled' : ''}>执行账本备份</button></div>
      </form>
      ${state.backupError ? `<div style="margin-top:10px;">${UI.errorBox(state.backupError)}</div>` : ''}
      ${resultHtml}
    </div>`;
  }

  function filteredLogs() {
    const level = String(state.logFilters.level || '').toUpperCase();
    const requestId = String(state.logFilters.requestId || '').trim();
    const keyword = String(state.logFilters.keyword || '').trim().toLowerCase();
    return state.logs.filter((log) => {
      if (level && String(log.level || '').toUpperCase() !== level) return false;
      if (requestId && String(log.requestId || '') !== requestId) return false;
      if (keyword) {
        const haystack = [log.event, log.service, log.path, log.requestId, log.method, log.actor, log.role, log.statusCode]
          .filter((part) => part != null).join(' ').toLowerCase();
        if (!haystack.includes(keyword)) return false;
      }
      return true;
    });
  }

  function renderLogTable() {
    const wrap = document.getElementById('opsLogTableWrap');
    const count = document.getElementById('opsLogCount');
    if (!wrap) return;
    if (state.logsError) {
      wrap.innerHTML = UI.errorBox(state.logsError);
      if (count) count.textContent = '';
      return;
    }
    const logs = filteredLogs();
    if (count) count.textContent = `显示 ${logs.length} 条 / 共 ${state.logs.length} 条`;
    if (!logs.length) {
      wrap.innerHTML = UI.empty(state.logs.length ? '没有符合筛选条件的日志' : '暂无系统运行日志', state.logs.length ? '可清空筛选条件查看全部日志。' : '系统产生访问、凭据或备份操作后会记录在这里。');
      return;
    }
    const visible = logs.slice().reverse().slice(0, 300);
    wrap.innerHTML = `<div class="table-wrap"><table class="data-table log-table">
      <thead><tr><th>时间</th><th>级别</th><th>事项</th><th>结果</th><th>请求编号</th><th class="tech-only">服务 / 路径</th><th class="tech-only">状态码 / 耗时</th><th class="tech-only">操作身份</th></tr></thead>
      <tbody>${visible.map((log) => {
        const level = String(log.level || 'INFO').toUpperCase();
        const levelTone = level === 'ERROR' ? 'danger' : (level === 'WARNING' || level === 'WARN' ? 'warn' : 'info');
        const highlighted = state.logFilters.requestId && String(log.requestId || '') === state.logFilters.requestId.trim();
        return `<tr class="${highlighted ? 'row-highlight' : ''}">
          <td>${esc(UI.fmtTime(log.timestamp || log.recordedAt || log.time))}</td>
          <td>${UI.badge(zhLogLevel(level), levelTone)}</td>
          <td>${esc(logEventLabel(log.event))}${log.credentialId ? ` · ${esc(log.credentialId)}` : ''}${log.connectorId ? ` · ${esc(log.connectorId)}` : ''}</td>
          <td>${log.event === 'http_request' ? httpOutcomeLabel(log.statusCode) : UI.badge('已记录', 'info')}</td>
          <td><code>${esc(log.requestId || '-')}</code></td>
          <td class="tech-only">${esc(log.service || '-')} · <code>${esc(log.method || '')} ${esc(log.path || '-')}</code></td>
          <td class="tech-only"><code>${esc(log.statusCode ?? '-')}</code>${log.durationMs != null ? ` · ${esc(log.durationMs)} ms` : ''}</td>
          <td class="tech-only">${esc(log.actor || '-')} / <code>${esc(log.role || '-')}</code></td>
        </tr>`;
      }).join('')}</tbody>
    </table></div>
    ${logs.length > visible.length ? `<div class="hint">仅展示最近 ${visible.length} 条筛选结果，请缩小筛选范围查看更早记录。</div>` : ''}`;
    UI.refreshTechDetails();
  }

  function renderLogsCard() {
    return `<div class="card" id="opsLogCard">
      <div class="card-head">
        <h3>系统运行日志</h3>
        <div class="actions-inline">
          <span class="hint" id="opsLogCount"></span>
          <button type="button" class="btn secondary sm" id="btnOpsRefreshLogs">刷新日志</button>
        </div>
      </div>
      <div class="ops-log-filters">
        <label class="field-label">级别
          <select id="opsLogLevel">
            <option value="">全部级别</option>
            <option value="INFO"${state.logFilters.level === 'INFO' ? ' selected' : ''}>正常信息</option>
            <option value="WARNING"${state.logFilters.level === 'WARNING' ? ' selected' : ''}>提醒</option>
            <option value="ERROR"${state.logFilters.level === 'ERROR' ? ' selected' : ''}>错误</option>
          </select>
        </label>
        <label class="field-label" style="flex:1;min-width:200px;">请求编号
          <input id="opsLogRequestId" value="${esc(state.logFilters.requestId)}" placeholder="粘贴或输入请求编号" />
        </label>
        <label class="field-label" style="flex:1;min-width:180px;">关键字
          <input id="opsLogKeyword" value="${esc(state.logFilters.keyword)}" placeholder="按事项、路径或身份筛选" />
        </label>
        <button type="button" class="btn secondary" id="btnOpsLogClear">清空筛选</button>
      </div>
      <div id="opsLogTableWrap">${state.logsLoading ? '<div class="empty-state">正在读取系统日志…</div>' : ''}</div>
    </div>`;
  }

  function render() {
    const root = rootEl();
    const backupRoot = backupRootEl();
    const identityNow = identityHint();
    if (root) {
      root.innerHTML = `
        <div class="page-header">
          <div>
            <h2 class="page-title" style="font-size:20px;">部署与安全</h2>
            <p class="page-subtitle">核对当前部署与存储、保护连接器凭据；凭据明文不会在页面展示，管理操作由后端按角色校验。</p>
          </div>
          <div class="actions-inline">
            <span class="hint">当前身份：${esc(identityNow)}</span>
            <button type="button" class="btn secondary" id="btnOpsRefreshAll">刷新部署与凭据</button>
          </div>
        </div>
        ${state.loading ? '<div class="card"><div class="empty-state">正在读取部署与凭据数据…</div></div>' : ''}
        ${renderOverviewCard()}
        ${renderCredentialsCard()}
        ${UI.boundaryNote()}
      `;
    }
    if (backupRoot) {
      backupRoot.innerHTML = `
        <div class="page-header">
          <div>
            <h2 class="page-title" style="font-size:20px;">备份与日志</h2>
            <p class="page-subtitle">手动触发账本备份并核对完整性；按级别、请求编号与关键字定位系统运行日志。</p>
          </div>
          <div class="actions-inline">
            <span class="hint">当前身份：${esc(identityNow)}</span>
            <button type="button" class="btn secondary" id="btnOpsRefreshBackupPage">刷新备份与日志</button>
          </div>
        </div>
        <div class="grid-2">
          ${renderBackupCard()}
          <div class="card">
            <div class="card-head"><h3>安全运维边界</h3></div>
            <div class="kv-box">
              <div><strong>部署与日志查看：</strong>平台管理员、只读审计可查看部署概览、凭据脱敏清单与运行日志。</div>
              <div><strong>凭据管理：</strong>仅平台管理员可新增、轮换、吊销凭据，操作会写入审计并记录日志。</div>
              <div><strong>账本备份：</strong>仅平台管理员可执行；备份完成后可核对完整性校验结果。</div>
              <div><strong>排查方式：</strong>在任意失败提示中点击「按此请求编号查看系统日志」，会自动带入请求编号筛选本页日志。</div>
            </div>
          </div>
        </div>
        ${renderLogsCard()}
        ${UI.boundaryNote()}
      `;
    }
    UI.refreshTechDetails();
    renderLogTable();
    if (state.pendingScrollToLogs) {
      state.pendingScrollToLogs = false;
      requestAnimationFrame(() => document.getElementById('opsLogCard')?.scrollIntoView({ behavior: 'smooth', block: 'start' }));
    }
  }

  async function loadLogs({ renderAfter = false } = {}) {
    state.logsLoading = true;
    try {
      const data = await apiJson('/api/v1/ops/logs?limit=500');
      state.logs = Array.isArray(data.logs) ? data.logs : [];
      state.logsError = null;
    } catch (err) {
      state.logs = [];
      state.logsError = err;
    }
    state.logsLoading = false;
    if (renderAfter) render();
  }

  async function loadAll({ silent = false } = {}) {
    if (!silent) {
      state.loading = true;
      render();
    }
    state.loading = true;
    const [overviewResult, credsResult, liveResult, readyResult, validationResult] = await Promise.allSettled([
      apiJson('/api/v1/deployment/overview'),
      apiJson('/api/v1/security/credentials'),
      apiJson('/api/v1/health/live'),
      apiJson('/api/v1/health/ready'),
      apiJson('/api/v1/validation/status'),
      loadLogs({ renderAfter: false }),
    ]);
    state.overview = overviewResult.status === 'fulfilled' ? overviewResult.value : null;
    state.overviewError = overviewResult.status === 'rejected' ? overviewResult.reason : null;
    state.live = liveResult.status === 'fulfilled' ? liveResult.value : null;
    state.ready = readyResult.status === 'fulfilled' ? readyResult.value : null;
    state.readyError = readyResult.status === 'rejected' ? readyResult.reason : null;
    state.validation = validationResult.status === 'fulfilled' ? validationResult.value : null;
    state.validationError = validationResult.status === 'rejected' ? validationResult.reason : null;
    if (credsResult.status === 'fulfilled') {
      state.credentials = Array.isArray(credsResult.value.credentials) ? credsResult.value.credentials : [];
      state.credentialsError = null;
    } else {
      state.credentials = [];
      state.credentialsError = credsResult.reason;
    }
    if (state.selectedCredentialId && !state.credentials.some((cred) => cred.credentialId === state.selectedCredentialId)) {
      state.selectedCredentialId = '';
    }
    state.loading = false;
    render();
  }

  async function createCredential(formEl) {
    const data = Object.fromEntries(new FormData(formEl).entries());
    const secretValue = String(data.secret || '').trim();
    const credentialId = String(data.credentialId || '').trim();
    const connectorId = String(data.connectorId || '').trim();
    if (!credentialId || !connectorId) {
      state.actionError = new Error('请填写凭据编号和连接器编号。');
      render();
      return;
    }
    if (!secretValue) {
      state.actionError = new Error('请填写密钥值；页面不会显示或回显明文。');
      render();
      return;
    }
    state.busy = true;
    state.actionError = null;
    state.actionMessage = '';
    render();
    try {
      const payload = {
        credentialId, connectorId,
        systemKind: data.systemKind || 'MES',
        credentialType: data.credentialType || 'api_key',
        label: String(data.label || '').trim(),
        secret: { apiKey: secretValue },
      };
      if (String(data.expiresAt || '').trim()) payload.expiresAt = String(data.expiresAt).trim();
      const result = await apiJson('/api/v1/security/credentials', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      state.actionMessage = `凭据 ${result.credentialId || credentialId} 已加密保存；页面不显示密钥明文。`;
      window.showToast?.(state.actionMessage);
      state.selectedCredentialId = result.credentialId || credentialId;
      state.busy = false;
      state.actionError = null;
      await loadAll({ silent: true });
    } catch (err) {
      state.busy = false;
      state.actionError = err;
      window.showToast?.(`凭据保存未完成：${err.message}`, true);
      render();
    }
  }

  async function rotateCredential(formEl) {
    const credentialId = state.selectedCredentialId;
    if (!credentialId) return;
    const data = Object.fromEntries(new FormData(formEl).entries());
    const secretValue = String(data.secret || '').trim();
    if (!secretValue) {
      state.actionError = new Error('请填写新的密钥值。');
      render();
      return;
    }
    if (!window.confirm('确认轮换该凭据密钥？轮换完成后旧密钥立即失效，相关连接器需使用新密钥。')) return;
    state.busy = true;
    state.actionError = null;
    state.actionMessage = '';
    render();
    try {
      const payload = { secret: { apiKey: secretValue } };
      if (String(data.expiresAt || '').trim()) payload.expiresAt = String(data.expiresAt).trim();
      const result = await apiJson(`/api/v1/security/credentials/${encodeURIComponent(credentialId)}/rotate`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      state.actionMessage = `凭据 ${result.credentialId || credentialId} 已轮换，旧密钥已失效；输入框已清空。`;
      window.showToast?.(state.actionMessage);
      state.busy = false;
      state.actionError = null;
      await loadAll({ silent: true });
    } catch (err) {
      state.busy = false;
      state.actionError = err;
      window.showToast?.(`凭据轮换未完成：${err.message}`, true);
      render();
    }
  }

  async function revokeCredential(formEl) {
    const credentialId = state.selectedCredentialId;
    if (!credentialId) return;
    const data = Object.fromEntries(new FormData(formEl).entries());
    if (!window.confirm('确认吊销该凭据？吊销后使用该凭据的连接请求将被拒绝，且不可恢复。')) return;
    state.busy = true;
    state.actionError = null;
    state.actionMessage = '';
    render();
    try {
      const payload = { reason: String(data.reason || '').trim() };
      const result = await apiJson(`/api/v1/security/credentials/${encodeURIComponent(credentialId)}/revoke`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      state.actionMessage = `凭据 ${result.credentialId || credentialId} 已吊销，后续连接请求将被拒绝。`;
      window.showToast?.(state.actionMessage);
      state.busy = false;
      state.actionError = null;
      await loadAll({ silent: true });
    } catch (err) {
      state.busy = false;
      state.actionError = err;
      window.showToast?.(`凭据吊销未完成：${err.message}`, true);
      render();
    }
  }

  async function runBackup(formEl) {
    const data = Object.fromEntries(new FormData(formEl).entries());
    const label = String(data.label || '').trim() || '手动备份';
    state.busy = true;
    state.backupError = null;
    state.backupResult = null;
    render();
    try {
      const result = await apiJson('/api/v1/ops/ledger-backups', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ label }),
      });
      state.backupResult = result;
      state.busy = false;
      window.showToast?.('账本备份已完成，完整性校验回执已更新。');
      await loadAll({ silent: true });
    } catch (err) {
      state.busy = false;
      state.backupError = err;
      window.showToast?.(`账本备份未完成：${err.message}`, true);
      render();
    }
  }

  async function focusRequestLog(requestId) {
    state.logFilters.requestId = String(requestId || '');
    state.pendingScrollToLogs = true;
    if (typeof switchSubtab === 'function') switchSubtab('opsSubtabs', 'ops-backup');
    if (!isActive()) {
      if (typeof switchMainTab === 'function') switchMainTab('ops');
      return;
    }
    render();
    if (!state.loaded) {
      state.loaded = true;
      await loadAll();
    }
  }

  function bind() {
    const root = document.getElementById('tab-ops');
    if (!root) return;
    root.addEventListener('click', (event) => {
      if (event.target.closest('#btnOpsRefreshAll') || event.target.closest('#btnOpsRefreshOverview') || event.target.closest('#btnOpsRefreshCredentials') || event.target.closest('#btnOpsRefreshBackupPage')) { loadAll(); return; }
      if (event.target.closest('#btnOpsRefreshLogs')) {
        state.logsLoading = true;
        loadLogs({ renderAfter: false }).then(() => { render(); });
        return;
      }
      const selectBtn = event.target.closest('[data-select-credential]');
      if (selectBtn) {
        state.selectedCredentialId = selectBtn.dataset.selectCredential;
        state.actionError = null;
        render();
        requestAnimationFrame(() => document.getElementById('credentialActionPanel')?.scrollIntoView({ behavior: 'smooth', block: 'center' }));
        return;
      }
      if (event.target.closest('#btnOpsLogClear')) {
        state.logFilters = { level: '', requestId: '', keyword: '' };
        render();
      }
    });
    root.addEventListener('input', (event) => {
      const target = event.target;
      if (!target) return;
      if (target.id === 'opsLogRequestId') { state.logFilters.requestId = target.value; renderLogTable(); }
      else if (target.id === 'opsLogKeyword') { state.logFilters.keyword = target.value; renderLogTable(); }
      else if (target.name === 'label' && target.closest('#formOpsBackup')) { state.form.backupLabel = target.value; }
    });
    root.addEventListener('change', (event) => {
      if (event.target.id === 'opsLogLevel') {
        state.logFilters.level = event.target.value;
        renderLogTable();
      }
    });
    root.addEventListener('submit', (event) => {
      event.preventDefault();
      const formEl = event.target;
      if (formEl.id === 'formCredentialCreate') createCredential(formEl);
      else if (formEl.id === 'formCredentialRotate') rotateCredential(formEl);
      else if (formEl.id === 'formCredentialRevoke') revokeCredential(formEl);
      else if (formEl.id === 'formOpsBackup') runBackup(formEl);
    });
    document.addEventListener('cdm:actor-changed', () => {
      if (isActive() && state.loaded) loadAll({ silent: false });
    });
    document.addEventListener('cdm:view-mode-changed', () => {
      if (isActive() && state.loaded) render();
    });
  }

  async function onShow() {
    state.loaded = true;
    await loadAll();
  }

  window.DeploymentUI = { onShow, reload: loadAll, focusRequestLog };
  bind();
}());