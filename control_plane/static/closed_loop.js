/* PC-4 单件制造闭环工作台：发起运行、历史运行列表、步骤明细、续跑恢复、源修订与异步事件。 */
(function () {
  'use strict';

  const UI = window.UI;
  const esc = UI.esc;
  const TAB_ID = 'closed-loop';
  const state = {
    loaded: false,
    loading: false,
    config: null,
    runs: [],
    selectedRunId: null,
    selectedRun: null,
    loadError: null,
    detailError: null,
    actionError: null,
    actionMessage: '',
    auxError: null,
    auxMessage: '',
    auxTab: 'revision',
    busy: false,
    form: {
      runKey: `pc4-ui-${Date.now()}`,
      workOrderId: '',
      productSnId: '',
      credentialRef: '',
      revisionWorkOrderId: '',
      revisionSourceVersion: '',
      revisionPayload: '{}',
      eventEnvelope: '{\n  "id": "evt-ui-001",\n  "type": "example.event",\n  "data": {}\n}',
      eventConsumerGroup: 'closed-loop-qms',
      eventTopic: '',
    },
  };

  function rootEl() {
    return document.getElementById('closedLoopRoot');
  }

  function isActive() {
    const panel = document.getElementById(`tab-${TAB_ID}`);
    return Boolean(panel && panel.classList.contains('active'));
  }

  function identitySummary() {
    if (!window.Identity) return '当前身份未初始化';
    const identity = window.Identity.getIdentity();
    return `${window.Identity.roleDisplayName(identity.role)}（${identity.actorId}）`;
  }

  function statusBadge(status) {
    return UI.badge(zhLoopRunStatus(status), UI.statusTone(status));
  }

  function stepStatusBadge(status) {
    return UI.badge(zhLoopStepStatus(status), UI.statusTone(status));
  }

  function stepResultText(step) {
    const result = step.result && typeof step.result === 'object' ? step.result : {};
    const external = step.externalCallId
      ? (step.status === 'COMPLETED' ? '外部系统调用已确认完成' : (step.status === 'NEEDS_RECONCILIATION' ? '外部系统调用结果待人工核对' : '外部系统调用未确认'))
      : '';
    let base = '等待前序步骤完成';
    if (step.status === 'FAILED' || step.status === 'REJECTED') base = '步骤未完成，需要核对后重新处理';
    else if (step.status === 'NEEDS_RECONCILIATION') base = '外部结果待确认，需人工核对';
    else if (step.status === 'COMPLETED') base = '步骤已确认完成';
    else if (step.status === 'RUNNING') base = '正在处理';
    else if (step.status === 'SKIPPED') base = '已跳过';
    const reason = result.errorMessage || step.errorMessage || '';
    return [base, external, reason].filter(Boolean).join('；');
  }

  function renderConfigCard() {
    const cfg = state.config;
    if (!cfg) {
      return `<div class="card"><div class="card-head"><h3>当前闭环配置</h3></div>${UI.empty('尚未读取到当前闭环配置', '请先确认当前场景配置了单件制造闭环。')}</div>`;
    }
    const stepNames = Array.isArray(cfg.steps) ? cfg.steps.map((step) => zhLoopStepName(step)) : [];
    const connectorNames = Array.isArray(cfg.connectors) ? cfg.connectors.map((name) => zhSystemKind(name)) : [];
    const simulator = cfg.simulator && typeof cfg.simulator === 'object' ? cfg.simulator : {};
    const simulatorReady = Boolean(simulator.baseUrl || simulator.url || simulator.apiKey || simulator.apiKeyRef);
    const credentialRef = simulator.credentialRef || cfg.credentialRef || '';
    return `<div class="card">
      <div class="card-head"><h3>当前闭环配置</h3>${UI.badge(`共 ${stepNames.length} 个步骤`, 'info')}</div>
      <div class="kv-box">
        <div><strong>覆盖环节：</strong>工单读取 → 工艺与工序准备 → 物料批次读取 → 单件确认与工序执行 → 过程参数与质量放行 → 单件制造履历生成</div>
        <div><strong>衔接系统：</strong>${esc(connectorNames.join('、') || '当前场景未列出外部系统')}</div>
        <div><strong>模拟器接入：</strong>${simulatorReady ? '当前场景已配置模拟器接入参数，由平台按安全配置调用' : '当前场景未单独列出模拟器地址，将按运行参数或平台默认配置解析'}</div>
        <div><strong>凭据引用：</strong>${credentialRef ? '已登记凭据引用，运行时由平台解析，页面不展示凭据明文' : '未登记默认凭据引用，可在发起运行时按需填写'}</div>
        <div><strong>运行方式：</strong>一次运行按固定步骤顺序推进；外部系统未确认或结果不明时进入人工核对，不会静默写入正式记录。</div>
      </div>
      ${UI.tech('查看闭环配置技术明细', `
        <div>场景标识：<code>${esc(cfg.scenarioId || '-')}</code> · 闭环标识：<code>${esc(cfg.loopId || '-')}</code> · 版本：<code>${esc(cfg.version || '-')}</code></div>
        <div>连接器：</div>
        ${UI.techJson('连接器配置', { simulator: cfg.simulator || {}, connectors: cfg.connectors || [], identifiers: cfg.identifiers || {} })}
        <div>步骤编码：</div>
        <pre class="code-box">${esc(JSON.stringify(cfg.steps || [], null, 2))}</pre>
      `)}
    </div>`;
  }

  function renderRunForm() {
    return `<div class="card">
      <div class="card-head"><h3>发起一次制造闭环</h3><span class="hint">当前身份：${esc(identitySummary())}</span></div>
      <p class="hint">把工单读取、单件确认、工序执行、质量放行与履历生成串成一次运行。若中途外部系统超时，会停在需要人工核对的步骤，可按原记录续跑恢复。</p>
      <form id="formClRun" class="form-grid">
        <label>本次运行标识
          <input name="runKey" value="${esc(state.form.runKey)}" placeholder="例如：pc4-ui-20261222-01" required />
          <span class="hint">同一运行标识重复提交不会重复生成业务记录，便于断网重试。</span>
        </label>
        <label>生产工单号（可选）
          <input name="workOrderId" value="${esc(state.form.workOrderId)}" placeholder="留空使用当前场景样例工单" />
        </label>
        <label>单件产品序列号（可选）
          <input name="productSnId" value="${esc(state.form.productSnId)}" placeholder="留空使用当前场景样例单件" />
        </label>
        <label>模拟器凭据引用（可选）
          <input name="credentialRef" value="${esc(state.form.credentialRef)}" placeholder="留空使用当前场景默认凭据配置" />
          <span class="hint">只填写凭据引用名称，不在此处填写密钥明文。</span>
        </label>
        <div class="span-2 actions-inline">
          <button type="submit" class="btn primary" ${state.busy ? 'disabled' : ''}>${state.busy ? '正在运行…' : '开始闭环运行'}</button>
          <span class="hint">需要操作员、班组长或平台管理员身份。</span>
        </div>
      </form>
      ${state.actionError ? UI.errorBox(state.actionError) : ''}
      ${state.actionMessage ? `<div class="kv-box" style="margin-top:10px;"><strong>最近一次结果：</strong>${esc(state.actionMessage)}</div>` : ''}
      ${UI.tech('查看角色与运行状态说明', `<div>所需动作编码：<code>RunClosedLoop</code>、<code>ResumeClosedLoop</code></div><div>当前角色：<code>${esc(window.Identity ? window.Identity.getIdentity().role : '-')}</code></div>`)}
    </div>`;
  }

  function renderRunsTable() {
    if (!state.runs.length) {
      return UI.empty('还没有闭环运行记录', '发起一次单件制造闭环后，运行记录会出现在这里，刷新页面也不会丢失。');
    }
    const rows = state.runs.map((run) => {
      const selected = run.runId === state.selectedRunId;
      return `<tr class="${selected ? 'row-selected' : ''}">
        <td>${esc(UI.fmtTime(run.createdAt))}</td>
        <td><div>${esc(run.workOrderId || '样例工单')}<span class="tech-only"> · ${esc(run.runId)}</span></div><div class="hint">单件：${esc(run.productSnId || '运行完成后回填')}</div></td>
        <td>${statusBadge(run.status)}</td>
        <td>${esc(run.completedStepCount ?? 0)} / ${esc(run.stepCount ?? 0)}</td>
        <td>${esc(run.currentStep ? zhLoopStepName(run.currentStep) : '全部步骤完成')}</td>
        <td><button type="button" class="btn secondary sm" data-action="view-run" data-run-id="${esc(run.runId)}">${selected ? '查看中' : '查看步骤'}</button></td>
      </tr>`;
    }).join('');
    return `<div class="table-wrap"><table class="data-table">
      <thead><tr><th>运行时间</th><th>工单 / 单件</th><th>状态</th><th>步骤进度</th><th>当前步骤</th><th>操作</th></tr></thead>
      <tbody>${rows}</tbody>
    </table></div>`;
  }

  function renderRunDetail() {
    if (state.detailError) return UI.errorBox(state.detailError);
    const run = state.selectedRun;
    if (!run) {
      return `<div class="card"><div class="card-head"><h3>运行步骤明细</h3></div>${UI.empty('选择一条运行记录查看步骤明细', '刷新页面后会保留当前选中的运行记录。')}</div>`;
    }
    const canResume = run.status === 'NEEDS_RECONCILIATION' || run.status === 'FAILED';
    const steps = Array.isArray(run.steps) ? run.steps : [];
    const stepRows = steps.length ? `<div class="table-wrap"><table class="data-table">
      <thead><tr><th>顺序</th><th>处理步骤</th><th>状态</th><th>处理说明</th><th>更新时间</th></tr></thead>
      <tbody>${steps.map((step) => `<tr>
        <td>${esc(step.sequenceNo)}</td>
        <td><strong>${esc(zhLoopStepName(step.stepName))}</strong><span class="tech-only"> <code>${esc(step.stepName)}</code></span></td>
        <td>${stepStatusBadge(step.status)}</td>
        <td>${esc(stepResultText(step))}${step.errorCode ? `<span class="tech-only"> <code>${esc(step.errorCode)}</code></span>` : ''}</td>
        <td>${esc(UI.fmtTime(step.updatedAt || step.createdAt))}</td>
      </tr>`).join('')}</tbody>
    </table></div>` : UI.empty('该运行暂无步骤记录');

    return `<div class="card">
      <div class="card-head">
        <h3>运行步骤明细 <span class="tech-only"><code>${esc(run.runId)}</code></span></h3>
        <div class="actions-inline">
          ${statusBadge(run.status)}
          ${canResume ? `<button type="button" class="btn primary sm" id="btnClResume" data-run-id="${esc(run.runId)}" ${state.busy ? 'disabled' : ''}>续跑恢复</button>` : ''}
        </div>
      </div>
      ${canResume ? `<div class="kv-box" style="margin-bottom:10px;"><strong>需要人工核对：</strong>系统在外部确认环节没有拿到明确结果，自动停在当前步骤。请核对来源系统状态后点击「续跑恢复」，系统会按原运行记录从断点继续，不会重复已确认步骤。</div>` : ''}
      <div class="kv-box" style="margin-bottom:10px;">
        <div><strong>运行时间：</strong>${esc(UI.fmtTime(run.createdAt))} · 最近更新：${esc(UI.fmtTime(run.updatedAt))}</div>
        <div><strong>生产工单：</strong>${esc(run.workOrderId || '样例工单')} · <strong>单件：</strong>${esc(run.productSnId || '待回填')}</div>
        <div><strong>步骤进度：</strong>${steps.filter((step) => step.status === 'COMPLETED').length} / ${steps.length} 步已完成</div>
      </div>
      ${stepRows}
      ${UI.tech('查看本次运行技术明细', `
        <div>运行编号：<code>${esc(run.runId)}</code> · 幂等标识：<code>${esc(run.idempotencyKey || '-')}</code></div>
        <div>场景：<code>${esc(run.scenarioId || '-')}</code> · 环境：<code>${esc(run.environment || '-')}</code></div>
        ${UI.techJson('步骤与结果原始数据', { steps, result: run.result || {} })}
      `)}
    </div>`;
  }

  function renderAdvancedCard() {
    const showRevision = state.auxTab !== 'event';
    return `<details class="tech-details" ${isEngineeringView() ? 'open' : ''}>
      <summary>来源修订与异步事件（高级操作）</summary>
      <div class="tech-details-body">
        <div class="seg" style="margin-bottom:10px;">
          <button type="button" class="seg-btn ${showRevision ? 'active' : ''}" data-cl-aux-tab="revision">来源修订</button>
          <button type="button" class="seg-btn ${!showRevision ? 'active' : ''}" data-cl-aux-tab="event">异步事件</button>
        </div>
        ${showRevision ? `<div class="card">
          <div class="card-head"><h3>应用来源修订</h3></div>
          <p class="hint">当上游工单发布新版本时，将新版本内容登记为来源修订，历史工单快照保持不被后续改版污染。需要治理审批人或平台管理员身份。</p>
          <form id="formClSourceRevision" class="form-grid">
            <label>工单号<input name="workOrderId" value="${esc(state.form.revisionWorkOrderId)}" placeholder="例如：wo-sim-2026-001" required /></label>
            <label>来源版本<input name="sourceVersion" value="${esc(state.form.revisionSourceVersion)}" placeholder="例如：2" required /></label>
            <label class="span-2">修订内容（JSON 对象）<textarea name="payload" rows="5" placeholder='{"changeNote": "..."}'>${esc(state.form.revisionPayload)}</textarea></label>
            <div class="span-2"><button type="submit" class="btn secondary" ${state.busy ? 'disabled' : ''}>应用来源修订</button></div>
          </form>
        </div>` : `<div class="card">
          <div class="card-head"><h3>投递异步事件</h3></div>
          <p class="hint">模拟外部系统事件进入闭环消费组；同一事件重复投递会被识别，不会重复入账。</p>
          <form id="formClAsyncEvent" class="form-grid">
            <label class="span-2">事件信封（JSON 对象）<textarea name="envelope" rows="5">${esc(state.form.eventEnvelope)}</textarea></label>
            <label>消费组<input name="consumerGroup" value="${esc(state.form.eventConsumerGroup)}" /></label>
            <label>主题（可选）<input name="topic" value="${esc(state.form.eventTopic)}" placeholder="留空由系统按事件类型路由" /></label>
            <div class="span-2"><button type="submit" class="btn secondary" ${state.busy ? 'disabled' : ''}>投递异步事件</button></div>
          </form>
        </div>`}
        ${state.auxError ? UI.errorBox(state.auxError) : ''}
        ${state.auxMessage ? `<div class="kv-box" style="margin-top:8px;">${esc(state.auxMessage)}</div>` : ''}
      </div>
    </details>`;
  }

  function render() {
    const root = rootEl();
    if (!root) return;
    root.innerHTML = `
      <div class="page-header">
        <div>
          <h1 class="page-title">单件制造闭环</h1>
          <p class="page-subtitle">把工单读取、单件确认、工序执行、质量放行到制造履历生成串成一次可追溯运行；中断后可基于原记录续跑恢复。</p>
        </div>
        <div class="actions-inline">
          <button type="button" class="btn secondary" id="btnClRefresh">刷新运行记录</button>
        </div>
      </div>
      ${state.loadError ? UI.errorBox(state.loadError) : ''}
      <div class="grid-2">
        ${renderRunForm()}
        ${renderConfigCard()}
      </div>
      <div class="card">
        <div class="card-head"><h3>历史运行记录</h3><span class="hint">共 ${state.runs.length} 条 · 刷新后保留选中记录</span></div>
        ${state.loading ? '<div class="empty-state">正在读取运行记录…</div>' : renderRunsTable()}
      </div>
      ${renderRunDetail()}
      ${renderAdvancedCard()}
      ${UI.boundaryNote()}
    `;
    UI.refreshTechDetails();
  }

  async function loadRunDetail(runId, { renderAfter = true } = {}) {
    if (!runId) return null;
    state.selectedRunId = runId;
    try {
      state.selectedRun = await apiJson(`/api/v1/closed-loop/runs/${encodeURIComponent(runId)}`);
      state.detailError = null;
    } catch (err) {
      state.detailError = err;
      state.selectedRun = null;
    }
    if (renderAfter) render();
    return state.selectedRun;
  }

  async function loadAll(options = {}) {
    if (state.loading) return;
    state.loading = true;
    state.loadError = null;
    if (!options.silent) render();
    const [configResult, runsResult] = await Promise.allSettled([
      apiJson('/api/v1/closed-loop/config'),
      apiJson('/api/v1/closed-loop/runs'),
    ]);
    state.config = configResult.status === 'fulfilled' ? configResult.value : state.config;
    if (configResult.status === 'rejected') state.loadError = configResult.reason;
    if (runsResult.status === 'fulfilled') {
      state.runs = Array.isArray(runsResult.value.items) ? runsResult.value.items : [];
    } else {
      state.runs = [];
      state.loadError = state.loadError || runsResult.reason;
    }
    state.loaded = true;
    if (state.selectedRunId && !state.runs.some((run) => run.runId === state.selectedRunId)) {
      state.selectedRunId = null;
      state.selectedRun = null;
    }
    if (!state.selectedRunId && state.runs.length) {
      await loadRunDetail(state.runs[0].runId, { renderAfter: false });
    } else if (state.selectedRunId) {
      await loadRunDetail(state.selectedRunId, { renderAfter: false });
    }
    state.loading = false;
    render();
  }

  async function submitRun(form) {
    const runKey = (form.runKey || '').trim();
    if (!runKey) {
      state.actionError = new Error('请填写本次运行标识。');
      render();
      return;
    }
    if (!window.confirm(`确认发起一次单件制造闭环运行？\n运行标识：${runKey}\n当前身份：${identitySummary()}`)) return;
    state.busy = true;
    state.actionError = null;
    state.actionMessage = '';
    render();
    const payload = { idempotencyKey: runKey };
    if ((form.workOrderId || '').trim()) payload.workOrderId = form.workOrderId.trim();
    if ((form.productSnId || '').trim()) payload.productSnId = form.productSnId.trim();
    if ((form.credentialRef || '').trim()) payload.credentialRef = form.credentialRef.trim();
    try {
      const result = await apiJson('/api/v1/closed-loop/run', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      state.selectedRunId = result.runId || null;
      state.selectedRun = result;
      state.actionMessage = `闭环运行已登记，当前状态：${zhLoopRunStatus(result.status)}${result.replayed ? '（重复提交已按原运行记录返回）' : ''}`;
      state.form.runKey = `pc4-ui-${Date.now()}`;
      window.showToast?.(state.actionMessage);
      state.busy = false;
      await loadAll({ silent: true });
    } catch (err) {
      state.busy = false;
      state.actionError = err;
      window.showToast?.(`闭环运行未完成：${err.message}`, true);
      render();
    }
  }

  async function resumeRun(runId) {
    if (!runId) return;
    if (!window.confirm(`确认按原运行记录续跑恢复？\n当前身份：${identitySummary()}\n系统会从断点继续，不会重复已确认步骤。`)) return;
    state.busy = true;
    state.actionError = null;
    state.detailError = null;
    render();
    try {
      const body = window.Identity ? window.Identity.withActor({}, false) : { actor: 'operator-1' };
      const result = await apiJson(`/api/v1/closed-loop/runs/${encodeURIComponent(runId)}/resume`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
      state.selectedRunId = result.runId || runId;
      state.selectedRun = result;
      state.actionMessage = `已按原运行记录续跑，当前状态：${zhLoopRunStatus(result.status)}`;
      window.showToast?.(state.actionMessage);
      state.busy = false;
      await loadAll({ silent: true });
    } catch (err) {
      state.busy = false;
      state.actionError = err;
      window.showToast?.(`续跑恢复未完成：${err.message}`, true);
      render();
    }
  }

  async function submitSourceRevision(form) {
    let payload;
    try {
      payload = JSON.parse(form.payload || '{}');
      if (!payload || typeof payload !== 'object' || Array.isArray(payload)) throw new Error('必须为 JSON 对象');
    } catch (_) {
      state.auxError = new Error('修订内容不是有效的 JSON 对象，请检查格式后重试。');
      render();
      return;
    }
    if (!window.confirm(`确认在工单 ${form.workOrderId} 上登记来源版本 ${form.sourceVersion}？\n历史工单快照将保持不被后续改版污染。`)) return;
    state.busy = true;
    state.auxError = null;
    state.auxMessage = '';
    render();
    try {
      const body = window.Identity
        ? window.Identity.withActor({ workOrderId: form.workOrderId.trim(), sourceVersion: form.sourceVersion.trim(), payload })
        : { workOrderId: form.workOrderId.trim(), sourceVersion: form.sourceVersion.trim(), payload, actor: 'operator-1', role: 'operator' };
      const result = await apiJson('/api/v1/closed-loop/source-revisions', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
      state.auxMessage = `来源修订已登记：工单 ${result.workOrderId || body.workOrderId}，来源版本 ${result.sourceVersion || body.sourceVersion}`;
      window.showToast?.(state.auxMessage);
      state.busy = false;
      await loadAll({ silent: true });
    } catch (err) {
      state.busy = false;
      state.auxError = err;
      window.showToast?.(`来源修订未完成：${err.message}`, true);
      render();
    }
  }

  async function submitAsyncEvent(form) {
    let envelope;
    try {
      envelope = JSON.parse(form.envelope || '{}');
      if (!envelope || typeof envelope !== 'object' || Array.isArray(envelope)) throw new Error('必须为 JSON 对象');
    } catch (_) {
      state.auxError = new Error('事件信封不是有效的 JSON 对象，请检查格式后重试。');
      render();
      return;
    }
    if (!window.confirm('确认向闭环消费组投递该异步事件？同一事件重复投递会被识别为重复并忽略。')) return;
    state.busy = true;
    state.auxError = null;
    state.auxMessage = '';
    render();
    try {
      const payload = {
        envelope,
        consumerGroup: (form.consumerGroup || '').trim() || 'closed-loop-qms',
      };
      if ((form.topic || '').trim()) payload.topic = form.topic.trim();
      const result = await apiJson('/api/v1/closed-loop/async-events', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      state.auxMessage = result.status === 'DUPLICATE_IGNORED'
        ? '该事件已处理过，本次作为重复事件忽略。'
        : `异步事件已处理，当前状态：${zhLoopRunStatus(result.status || 'PROCESSED')}`;
      window.showToast?.(state.auxMessage);
      state.busy = false;
      await loadAll({ silent: true });
    } catch (err) {
      state.busy = false;
      state.auxError = err;
      window.showToast?.(`异步事件未处理：${err.message}`, true);
      render();
    }
  }

  function bind() {
    const root = rootEl();
    if (!root) return;
    root.addEventListener('click', (event) => {
      const auxTabBtn = event.target.closest('[data-cl-aux-tab]');
      if (auxTabBtn) {
        state.auxTab = auxTabBtn.dataset.clAuxTab;
        state.auxError = null;
        state.auxMessage = '';
        render();
        return;
      }
      const refresh = event.target.closest('#btnClRefresh');
      if (refresh) {
        loadAll();
        return;
      }
      const viewBtn = event.target.closest('[data-action="view-run"]');
      if (viewBtn) {
        loadRunDetail(viewBtn.dataset.runId);
        return;
      }
      const resumeBtn = event.target.closest('#btnClResume');
      if (resumeBtn) {
        resumeRun(resumeBtn.dataset.runId);
      }
    });
    root.addEventListener('input', (event) => {
      const target = event.target;
      if (!target || !target.name) return;
      const formId = target.closest('form')?.id || '';
      if (formId === 'formClRun') {
        state.form[target.name] = target.value;
      } else if (formId === 'formClSourceRevision') {
        const key = target.name === 'workOrderId' ? 'revisionWorkOrderId' : target.name === 'sourceVersion' ? 'revisionSourceVersion' : 'revisionPayload';
        state.form[key] = target.value;
      } else if (formId === 'formClAsyncEvent') {
        const key = target.name === 'envelope' ? 'eventEnvelope' : target.name === 'consumerGroup' ? 'eventConsumerGroup' : 'eventTopic';
        state.form[key] = target.value;
      }
    });
    root.addEventListener('submit', (event) => {
      event.preventDefault();
      const formEl = event.target;
      const form = Object.fromEntries(new FormData(formEl).entries());
      if (formEl.id === 'formClRun') submitRun(form);
      else if (formEl.id === 'formClSourceRevision') submitSourceRevision(form);
      else if (formEl.id === 'formClAsyncEvent') submitAsyncEvent(form);
    });
    document.addEventListener('cdm:actor-changed', () => {
      if (isActive() && state.loaded) render();
    });
    document.addEventListener('cdm:view-mode-changed', () => {
      if (isActive() && state.loaded) render();
    });
  }

  async function onShow() {
    if (!state.loaded) render();
    await loadAll({ silent: state.loaded });
  }

  window.ClosedLoopUI = { onShow, reload: loadAll };
  bind();
}());