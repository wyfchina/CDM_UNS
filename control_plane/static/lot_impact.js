/* PC-6 物料批次影响分析：场景引导、批次同步、影响评估、缺口阻断、批次处置与围堵关闭。 */
(function () {
  'use strict';

  const UI = window.UI;
  const esc = UI.esc;
  const TAB_ID = 'lot-impact';
  const TARGET_SCENARIO = 'material-lot-impact';
  const LOT_TRANSITIONS = {
    AVAILABLE: ['HOLD', 'BLOCKED', 'QUARANTINED', 'RELEASED', 'SCRAPPED'],
    HOLD: ['AVAILABLE', 'BLOCKED', 'QUARANTINED', 'RELEASED', 'SCRAPPED'],
    BLOCKED: ['HOLD', 'QUARANTINED', 'RELEASED', 'SCRAPPED'],
    QUARANTINED: ['AVAILABLE', 'HOLD', 'BLOCKED', 'RELEASED', 'SCRAPPED'],
    RELEASED: ['SCRAPPED'],
    SCRAPPED: [],
  };
  const state = {
    loaded: false,
    loading: false,
    scenario: null,
    scenarioError: null,
    lots: [],
    lotsError: null,
    selectedLotId: '',
    assessment: null,
    detailError: null,
    busy: false,
    actionError: null,
    actionMessage: '',
    form: {
      lotId: '',
      reason: '',
      toStatus: '',
      dispositionReason: '',
    },
    keys: { sync: '', disposition: '', contain: '', close: '' },
    viewTab: 'assessment',
    eventForm: {
      eventId: `evt-lot-ui-${Date.now()}`,
      eventType: 'MaterialLotDispositionChanged',
      lotId: '',
      toStatus: 'HOLD',
      reason: '',
      sourceVersion: '1',
      productSnId: '',
      quantity: '',
      unitOfMeasure: '',
      workPointCode: '',
    },
    eventBusy: false,
    eventError: null,
    eventMessage: '',
    eventResults: [],
  };

  function ensureActionKey(name) {
    if (!state.keys[name]) {
      state.keys[name] = `lot-ui-${name}-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
    }
    return state.keys[name];
  }

  function rootEl() {
    return document.getElementById('lotImpactRoot');
  }

  function isActive() {
    const panel = document.getElementById(`tab-${TAB_ID}`);
    return Boolean(panel && panel.classList.contains('active'));
  }

  function currentScenarioId() {
    if (!state.scenario) return '';
    return String(state.scenario.scenarioId || state.scenario.scenario || '');
  }

  function scenarioName() {
    return (state.scenario && (state.scenario.name || state.scenario.scenarioName)) || '当前场景';
  }

  function identityHint() {
    if (!window.Identity) return '';
    const identity = window.Identity.getIdentity();
    return `${window.Identity.roleDisplayName(identity.role)}（${identity.actorId}）`;
  }

  function num(value) {
    const n = Number(value);
    return Number.isFinite(n) ? (Math.round(n * 1000) / 1000).toString() : '-';
  }

  function allowedNextStatuses(lotStatus) {
    return LOT_TRANSITIONS[String(lotStatus || '').toUpperCase()] || [];
  }

  function renderScenarioGuidance() {
    if (state.scenarioError) {
      return `<div class="card">${UI.errorBox(state.scenarioError)}</div>`;
    }
    if (!state.scenario) {
      return `<div class="card"><div class="empty-state">正在确认当前业务场景…</div></div>`;
    }
    if (currentScenarioId() !== TARGET_SCENARIO) {
      return `<div class="card">
        <div class="card-head"><h3>请先切换到物料批次影响分析场景</h3>${UI.badge('当前场景不匹配', 'warn')}</div>
        <div class="kv-box">
          <div><strong>当前场景：</strong>${esc(scenarioName())}</div>
          <div><strong>本页用途：</strong>按物料批次反向查找受影响单件、核对数量平衡并执行隔离围堵与关闭。</div>
          <div><strong>现场处理：</strong>请先切换到「物料批次影响分析与隔离处置」场景；切换后返回本页，系统会自动读取已同步批次。</div>
        </div>
        ${UI.tech('查看当前场景技术标识', `<div>当前场景标识：<code>${esc(currentScenarioId() || '-')}</code> · 目标场景标识：<code>${esc(TARGET_SCENARIO)}</code></div>`)}
      </div>`;
    }
    return '';
  }

  function renderLotsPicker() {
    const lots = state.lots || [];
    const chips = lots.slice(0, 8).map((lot) => `<button type="button" class="chip-btn ${lot.lotId === state.selectedLotId ? 'active' : ''}" data-lot-id="${esc(lot.lotId)}">${esc(lot.lotId)}</button>`).join('');
    return `${chips ? `<div class="chip-row"><span class="hint">已同步批次：</span>${chips}</div>` : ''}`;
  }

  function renderSyncCard() {
    const guidance = state.lots.length
      ? ''
      : `<div class="kv-box" style="margin-bottom:10px;">
          <div><strong>还没有已同步的批次。</strong>输入物料批次号后点击「同步批次并评估」，系统会读取批次主数据、消耗记录与实装谱系并自动开始影响评估。</div>
          <div class="hint">演示数据可用批次：<code>lot-sim-bolt-002</code>（完整批次）或 <code>lot-sim-seal-003</code>（存在缺口示例）。</div>
        </div>`;
    return `<div class="card">
      <div class="card-head"><h3>同步物料批次并评估</h3><span class="hint">当前身份：${esc(identityHint())}</span></div>
      ${guidance}
      <div class="lot-sync-row">
        <label class="field-label" style="flex:1;min-width:220px;">物料批次号
          <input id="lotIdInput" name="lotId" value="${esc(state.form.lotId || state.selectedLotId)}" placeholder="例如：lot-sim-bolt-002" />
        </label>
        <button type="button" class="btn primary" id="btnLotSync" ${state.busy ? 'disabled' : ''}>${state.busy ? '正在处理…' : '同步批次并评估'}</button>
        <button type="button" class="btn secondary" id="btnLotRefresh">刷新批次列表</button>
      </div>
      ${renderLotsPicker()}
      <div class="hint" style="margin-top:8px;">同步与评估需要批次影响分析控制员身份；如果提示无权操作，请在顶栏切换角色后重试。</div>
      ${state.lotsError ? `<div style="margin-top:10px;">${UI.errorBox(state.lotsError)}</div>` : ''}
    </div>`;
  }

  function gapsBlockHtml(assessment) {
    const gaps = Array.isArray(assessment.gaps) ? assessment.gaps : [];
    const complete = Boolean(assessment.impactScopeComplete);
    if (complete) {
      return `<div class="kv-box ok-box"><strong>影响范围核对完整：</strong>未发现阻断缺口，可以继续执行批次处置与围堵。</div>`;
    }
    const items = gaps.length
      ? `<ul class="gap-list">${gaps.map((gap) => {
          const kindLabel = gap.entityKind ? zhObjectKind(gap.entityKind) : '待核对单据';
          const entity = gap.entityId ? ` · ${kindLabel} ${gap.entityId}` : '';
          return `<li><strong>${esc(zhGapCode(gap.code))}</strong>${esc(entity)}<span class="tech-only"> <code>${esc(gap.code || '')}</code></span></li>`;
        }).join('')}</ul>`
      : '<div class="hint">存在未列明的核对缺口，请查看技术明细。</div>';
    return `<div class="kv-box danger-box">
      <div><strong>影响范围未完整（共 ${esc(gaps.length || assessment.gapCount || 0)} 项缺口）：</strong>存在缺口时不得宣称全覆盖，系统禁止围堵与关闭。</div>
      ${items}
      <div class="rule-steps">
        <div><strong>什么时候触发：</strong>受影响单件、工序执行、过程参数、检验、质量放行、单件实装谱系或数量平衡存在缺失。</div>
        <div><strong>系统会做什么：</strong>保留缺口清单并将影响范围标记为未完整，禁用围堵与关闭动作。</div>
        <div><strong>现场怎么处理：</strong>先核对来源系统补齐缺失记录，再重新同步或重新评估；缺口清零后再处置批次并围堵。</div>
      </div>
    </div>`;
  }

  function renderAssessment(assessment) {
    if (!assessment) return '';
    const status = assessment.status;
    const lotStatus = String(assessment.lotStatus || '').toUpperCase();
    const complete = Boolean(assessment.impactScopeComplete);
    const gaps = Array.isArray(assessment.gaps) ? assessment.gaps : [];
    const balance = assessment.quantityBalance || {};
    const inv = balance.inventory || {};
    const affected = Array.isArray(assessment.affectedProducts) ? assessment.affectedProducts : [];
    const canAssess = status === 'OPEN' || status === 'ASSESSED';
    const canContain = status === 'ASSESSED';
    const containmentBlockedByGaps = canContain && !complete;
    const lotReadyForContain = ['HOLD', 'BLOCKED', 'QUARANTINED'].includes(lotStatus);
    const containDisabled = containmentBlockedByGaps || !lotReadyForContain || state.busy;
    const canClose = status === 'CONTAINED';

    const affectedRows = affected.length ? `<div class="table-wrap"><table class="data-table">
      <thead><tr><th>受影响单件</th><th>流转状态</th><th>生命周期</th><th>物料消耗</th><th>单件实装谱系</th><th>数据溯源</th></tr></thead>
      <tbody>${affected.map((item) => {
        const trace = item.traceability || {};
        const consumptions = Array.isArray(item.consumptions) ? item.consumptions : [];
        const qty = consumptions.reduce((sum, c) => sum + (Number(c.consumedQuantity) || 0), 0);
        const asBuilt = Array.isArray(item.asBuiltRelations) ? item.asBuiltRelations.length : 0;
        const missing = Boolean(item.missing);
        return `<tr>
          <td><strong>${esc(item.productSnId || '-')}</strong>${missing ? ` ${UI.badge('产品档案缺失', 'danger')}` : ''}</td>
          <td>${esc(missing ? '未知' : zhFlowStage(item.flowStage))}</td>
          <td>${esc(missing ? '-' : zhLifecycleState(item.lifecycleState))}</td>
          <td>${missing ? '-' : `${consumptions.length} 条${qty ? ` · 合计 ${num(qty)}` : ''}`}</td>
          <td>${missing ? '-' : `${asBuilt} 条`}</td>
          <td>${missing ? UI.badge('无法确认', 'danger') : (trace.provenanceComplete ? UI.badge('全链路数据溯源完整', 'ok') : UI.badge('来源凭据待补全', 'warn'))}</td>
        </tr>`;
      }).join('')}</tbody>
    </table></div>` : UI.empty('未识别到受影响单件', '可能尚未同步到物料消耗或单件实装谱系记录，请检查缺口清单。');

    const containButton = canContain ? `<button type="button" class="btn primary" id="btnLotContain" ${containDisabled ? 'disabled' : ''} title="${containmentBlockedByGaps ? '存在阻断缺口时禁止围堵' : (!lotReadyForContain ? '请先将批次处置为暂扣、冻结或隔离' : '围堵受影响产品')}">围堵受影响批次</button>` : '';
    const closeButton = canClose ? `<button type="button" class="btn primary" id="btnLotClose" ${state.busy ? 'disabled' : ''}>关闭影响处置</button>` : '';
    const assessButton = canAssess ? `<button type="button" class="btn secondary" id="btnLotAssess" ${state.busy ? 'disabled' : ''}>${status === 'OPEN' ? '开始评估' : '重新评估'}</button>` : '';
    const containHint = canContain && containmentBlockedByGaps
      ? '存在阻断缺口，围堵按钮已禁用；请先补齐缺口并重新评估。'
      : (canContain && !lotReadyForContain ? '请先在下方执行批次处置，把批次状态改为暂扣、冻结或隔离，再执行围堵。' : '');

    return `
      <div class="card">
        <div class="card-head">
          <h3>批次 ${esc(assessment.lotId)} 影响评估 <span class="tech-only">${esc(assessment.assessmentId || '')}</span></h3>
          <div class="actions-inline">
            ${UI.badge(`评估：${zhLotImpactStatus(status)}`, UI.statusTone(status))}
            ${UI.badge(`批次：${zhLotStatus(lotStatus)}`, UI.statusTone(lotStatus))}
            ${complete ? UI.badge('影响范围完整', 'ok') : UI.badge('影响范围未完整', 'danger')}
          </div>
        </div>
        <div class="kv-box" style="margin-bottom:10px;">
          <div><strong>评估版本：</strong>第 ${esc(assessment.revision || 1)} 版 · <strong>生成时间：</strong>${esc(UI.fmtTime(assessment.assessedAt || assessment.generatedAt || assessment.updatedAt || assessment.createdAt))} · <strong>受影响单件：</strong>${esc(assessment.affectedProductCount ?? affected.length)} 件</div>
          ${assessment.triggerEventId ? `<div><strong>触发事件：</strong>${esc(assessment.triggerEventId)}</div>` : ''}
        </div>
        <div class="lot-action-bar">
          <label class="field-label" style="flex:1;min-width:220px;">处置/围堵原因
            <input id="lotReason" name="reason" value="${esc(state.form.reason)}" placeholder="例如：供应商来料批次复核，需隔离排查" />
          </label>
          <div class="actions-inline">
            ${assessButton}
            ${containButton}
            ${closeButton}
          </div>
        </div>
        ${containHint ? `<div class="hint" style="margin-top:6px;">${esc(containHint)}</div>` : ''}
        ${containmentBlockedByGaps ? `<div class="rule-steps" style="margin-top:8px;">
          <div><strong>什么时候触发：</strong>评估已给出结论，但影响范围仍有缺口。</div>
          <div><strong>系统会做什么：</strong>禁止围堵受影响批次，避免把不完整范围当作已覆盖。</div>
          <div><strong>现场怎么处理：</strong>先补齐缺失记录并重新评估，确认缺口清零后再执行围堵。</div>
        </div>` : ''}
        ${state.actionError ? `<div style="margin-top:10px;">${UI.errorBox(state.actionError)}</div>` : ''}
        ${state.actionMessage ? `<div class="kv-box" style="margin-top:10px;"><strong>最近一次操作：</strong>${esc(state.actionMessage)}</div>` : ''}
      </div>

      <div class="grid-2">
        <div class="card">
          <div class="card-head"><h3>影响范围完整性</h3>${complete ? UI.badge('未发现阻断缺口', 'ok') : UI.badge(`${gaps.length} 项缺口`, 'danger')}</div>
          ${gapsBlockHtml(assessment)}
        </div>
        <div class="card">
          <div class="card-head"><h3>数量平衡核对</h3>${balance.balanced ? UI.badge('数量平衡', 'ok') : UI.badge('数量不平衡', 'danger')}</div>
          <div class="kv-box">
            <div><strong>批次总量：</strong>${esc(num(balance.totalQuantity))} · <strong>已消耗：</strong>${esc(num(balance.consumedQuantity))} · <strong>剩余：</strong>${esc(num(balance.remainingQuantity))}</div>
            <div><strong>库存分解：</strong>现场在场 ${esc(num(inv.atSite))} · 已入库 ${esc(num(inv.stocked))} · 在途 ${esc(num(inv.inTransit))} · 合计 ${esc(num(inv.total))}</div>
            <div><strong>受影响产品流向：</strong>${Object.keys(balance.productsByFlowStage || {}).map((stage) => `${zhFlowStage(stage)} ${balance.productsByFlowStage[stage]}`).join(' · ') || '暂无'}</div>
          </div>
        </div>
      </div>

      <div class="card">
        <div class="card-head"><h3>受影响单件清单</h3><span class="hint">共 ${affected.length} 件</span></div>
        ${affectedRows}
      </div>

      <div class="card">
        <div class="card-head"><h3>批次状态处置</h3>${UI.badge(zhLotStatus(lotStatus), UI.statusTone(lotStatus))}</div>
        <p class="hint">批次处置只变更批次隔离/放行状态并保留审计记录，不替代质量管理系统（QMS）的质量处置结论。</p>
        <form id="formLotDisposition" class="lot-sync-row">
          <label class="field-label" style="min-width:180px;">处置后的批次状态
            <select name="toStatus" id="lotToStatus">
              ${allowedNextStatuses(lotStatus).length
                ? allowedNextStatuses(lotStatus).map((status) => `<option value="${esc(status)}"${status === state.form.toStatus ? ' selected' : ''}>${esc(zhLotStatus(status))}</option>`).join('')
                : '<option value="">当前状态没有可执行的后续处置</option>'}
            </select>
          </label>
          <label class="field-label" style="flex:1;min-width:220px;">处置原因
            <input name="dispositionReason" id="lotDispositionReason" value="${esc(state.form.dispositionReason)}" placeholder="说明隔离、冻结或放行的依据" />
          </label>
          <button type="submit" class="btn secondary" ${allowedNextStatuses(lotStatus).length && !state.busy ? '' : 'disabled'}>确认批次处置</button>
        </form>
      </div>

      ${UI.tech('查看影响评估原始数据与技术字段', UI.techJson('评估结果原始数据', assessment))}
    `;
  }

  function renderEventsPanel() {
    const form = state.eventForm;
    const isDisposition = form.eventType === 'MaterialLotDispositionChanged';
    const resultRows = state.eventResults.length ? `<div class="table-wrap"><table class="data-table">
      <thead><tr><th>提交时间</th><th>事件编号 / 批次</th><th>处理结果</th><th>评估摘要</th><th>操作</th></tr></thead>
      <tbody>${state.eventResults.map((item, index) => {
        const statusLabel = item.status === 'DUPLICATE_IGNORED' ? '重复事件已忽略' : '已处理并重新评估';
        const assessment = item.assessment || {};
        return `<tr>
          <td>${esc(UI.fmtTime(item.submittedAt))}</td>
          <td><strong>${esc(item.eventId)}</strong><div class="hint">${esc(item.eventType === 'MaterialLotDispositionChanged' ? '批次处置变更' : '物料消耗记录')} · 批次 ${esc(item.lotId || '-')}</div></td>
          <td>${UI.badge(statusLabel, item.status === 'DUPLICATE_IGNORED' ? 'warn' : 'ok')}</td>
          <td>${item.assessment ? `${esc(zhLotImpactStatus(assessment.status))} · ${assessment.impactScopeComplete ? '影响范围完整' : `存在 ${(assessment.gaps || []).length} 项缺口`} · 受影响 ${esc(assessment.affectedProductCount ?? 0)} 件` : '<span class="hint">未返回评估摘要</span>'}</td>
          <td>${item.lotId ? `<button type="button" class="btn secondary sm" data-event-open-lot="${esc(item.lotId)}">查看该批次评估</button>` : '-'}</td>
        </tr>`;
      }).join('')}</tbody>
    </table></div>` : UI.empty('尚未通过事件重算', '提交一条外部事件后，系统会记录处理结果与对应的评估摘要。');

    return `<div class="card">
      <div class="card-head"><h3>投递批次影响事件并重算</h3><span class="hint">当前身份：${esc(identityHint())}</span></div>
      <p class="hint">用于模拟上游质量或生产系统推送批次变更：系统按事件编号做幂等识别；同一事件重复投递不会重复入账，相同编号但内容不同会被识别为冲突并拒绝。</p>
      <form id="formLotEvent" class="form-grid">
        <label>事件编号（幂等标识）
          <input name="eventId" value="${esc(form.eventId)}" required />
        </label>
        <label>事件类型
          <select name="eventType" id="lotEventType">
            <option value="MaterialLotDispositionChanged"${isDisposition ? ' selected' : ''}>批次处置变更</option>
            <option value="MaterialConsumptionRecorded"${!isDisposition ? ' selected' : ''}>物料消耗记录</option>
          </select>
        </label>
        <label>物料批次号
          <input name="lotId" value="${esc(form.lotId || state.selectedLotId)}" placeholder="例如：lot-sim-bolt-002" required />
        </label>
        <label>来源版本
          <input name="sourceVersion" value="${esc(form.sourceVersion)}" placeholder="默认 1" />
        </label>
        ${isDisposition ? `
          <label>处置后的批次状态
            <select name="toStatus">${['HOLD', 'BLOCKED', 'QUARANTINED', 'RELEASED', 'AVAILABLE', 'SCRAPPED'].map((status) => `<option value="${esc(status)}"${status === form.toStatus ? ' selected' : ''}>${esc(zhLotStatus(status))}</option>`).join('')}</select>
          </label>
          <label>处置原因
            <input name="reason" value="${esc(form.reason)}" placeholder="说明外部事件触发批次状态变更的原因" />
          </label>
        ` : `
          <label>受影响单件序列号
            <input name="productSnId" value="${esc(form.productSnId)}" placeholder="例如：sn-sim-2026-001" required />
          </label>
          <label>消耗数量
            <input name="quantity" value="${esc(form.quantity)}" type="number" step="any" min="0" required placeholder="例如：2" />
          </label>
          <label>计量单位（可选）
            <input name="unitOfMeasure" value="${esc(form.unitOfMeasure)}" placeholder="例如：EA" />
          </label>
          <label>工位编号（可选）
            <input name="workPointCode" value="${esc(form.workPointCode)}" placeholder="留空使用默认工位" />
          </label>
        `}
        <div class="span-2 actions-inline">
          <button type="submit" class="btn primary" ${state.eventBusy ? 'disabled' : ''}>${state.eventBusy ? '正在处理事件…' : '投递事件并重算评估'}</button>
          <button type="button" class="btn secondary" id="btnLotEventNewId">生成新事件编号</button>
          <span class="hint">事件编号同时作为幂等标识；需要验证重复拦截时可再次提交同一编号。</span>
        </div>
      </form>
      ${state.eventError ? `<div style="margin-top:10px;">${UI.errorBox(state.eventError)}</div>` : ''}
      ${state.eventMessage ? `<div class="kv-box ok-box" style="margin-top:10px;">${esc(state.eventMessage)}</div>` : ''}
    </div>
    <div class="card">
      <div class="card-head"><h3>事件处理记录</h3><span class="hint">共 ${state.eventResults.length} 条（本页会话内）</span></div>
      ${resultRows}
    </div>`;
  }

  function render() {
    const root = rootEl();
    if (!root) return;
    const scenarioMismatch = state.scenario && currentScenarioId() !== TARGET_SCENARIO;
    root.innerHTML = `
      <div class="page-header">
        <div>
          <h1 class="page-title">物料批次影响分析</h1>
          <p class="page-subtitle">输入物料批次号反向查找受影响单件，核对数量平衡与影响范围完整性，并按受控流程完成批次处置、围堵与关闭。</p>
        </div>
        <div class="actions-inline">
          <button type="button" class="btn secondary" id="btnLotReload">刷新当前页</button>
        </div>
      </div>
      ${state.loading ? '<div class="card"><div class="empty-state">正在读取批次影响数据…</div></div>' : ''}
      ${renderScenarioGuidance()}
      ${!state.loading && !scenarioMismatch && state.scenario ? `<div class="seg gov-integration-tabs">
        <button type="button" class="seg-btn ${state.viewTab === 'assessment' ? 'active' : ''}" data-lot-tab="assessment">批次评估与处置</button>
        <button type="button" class="seg-btn ${state.viewTab === 'events' ? 'active' : ''}" data-lot-tab="events">事件重算</button>
      </div>` : ''}
      ${!state.loading && !scenarioMismatch && state.scenario && state.viewTab === 'events' ? renderEventsPanel() : ''}
      ${!state.loading && !scenarioMismatch && state.viewTab === 'assessment' && state.scenario ? renderSyncCard() : ''}
      ${!state.loading && !scenarioMismatch && state.viewTab === 'assessment' && state.detailError ? `<div class="card">${UI.errorBox(state.detailError)}</div>` : ''}
      ${!state.loading && !scenarioMismatch && state.viewTab === 'assessment' && state.assessment ? renderAssessment(state.assessment) : ''}
      ${UI.boundaryNote()}
    `;
    UI.refreshTechDetails();
  }

  async function loadDetail(lotId, { renderAfter = true } = {}) {
    const id = String(lotId || '').trim();
    if (!id) return null;
    state.selectedLotId = id;
    state.form.lotId = id;
    try {
      state.assessment = await apiJson(`/api/v1/lot-impact/lots/${encodeURIComponent(id)}`);
      state.detailError = null;
    } catch (err) {
      state.assessment = null;
      state.detailError = err;
    }
    if (renderAfter) render();
    return state.assessment;
  }

  async function loadLots({ renderAfter = true, selectDefault = true } = {}) {
    try {
      const data = await apiJson('/api/v1/lot-impact/lots');
      state.lots = Array.isArray(data.items) ? data.items : [];
      state.lotsError = null;
    } catch (err) {
      state.lots = [];
      state.lotsError = err;
    }
    if (state.selectedLotId && !state.lots.some((lot) => lot.lotId === state.selectedLotId)) {
      state.selectedLotId = '';
    }
    if (selectDefault && !state.selectedLotId && state.lots.length) {
      state.selectedLotId = state.lots[0].lotId;
      state.form.lotId = state.selectedLotId;
      await loadDetail(state.selectedLotId, { renderAfter: false });
    }
    if (renderAfter) render();
  }

  async function loadAll({ preserveDetail = true } = {}) {
    state.loading = true;
    state.scenarioError = null;
    state.actionError = null;
    state.detailError = null;
    render();
    try {
      state.scenario = await apiJson('/api/v1/scenario');
    } catch (err) {
      state.scenario = null;
      state.scenarioError = err;
      state.loading = false;
      render();
      return;
    }
    if (currentScenarioId() !== TARGET_SCENARIO) {
      state.lots = [];
      state.assessment = null;
      state.loading = false;
      render();
      return;
    }
    await loadLots({ renderAfter: false, selectDefault: true });
    if (state.selectedLotId && !preserveDetail) await loadDetail(state.selectedLotId, { renderAfter: false });
    state.loading = false;
    render();
  }

  async function syncLot() {
    const input = document.getElementById('lotIdInput');
    const lotId = String((input && input.value) || state.form.lotId || '').trim();
    if (!lotId) {
      state.actionError = new Error('请填写物料批次号后再同步。');
      render();
      return;
    }
    if (!window.confirm(`确认同步物料批次 ${lotId} 并重新评估影响范围？\n当前身份：${identityHint()}`)) return;
    state.busy = true;
    state.actionError = null;
    state.actionMessage = '';
    state.detailError = null;
    render();
    try {
      const payload = { lotId, idempotencyKey: ensureActionKey('sync') };
      const body = window.Identity
        ? window.Identity.withActor(payload)
        : { ...payload, actor: 'lot-controller-1', role: 'lot-controller' };
      const result = await apiJson('/api/v1/lot-impact/sync', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
      state.keys.sync = '';
      state.selectedLotId = result.lotId || lotId;
      state.form.lotId = state.selectedLotId;
      state.assessment = result;
      state.actionMessage = `批次 ${state.selectedLotId} 已同步并完成评估：${zhLotImpactStatus(result.status)}，${result.impactScopeComplete ? '影响范围完整' : `存在 ${(result.gaps || []).length} 项缺口`}。`;
      window.showToast?.(state.actionMessage);
      state.busy = false;
      await loadLots({ renderAfter: false, selectDefault: false });
      render();
    } catch (err) {
      state.busy = false;
      state.actionError = err;
      window.showToast?.(`批次同步未完成：${err.message}`, true);
      render();
    }
  }

  async function runAction(action) {
    const lotId = state.selectedLotId || (state.assessment && state.assessment.lotId);
    if (!lotId) return;
    if (action === 'contain' && state.assessment && !state.assessment.impactScopeComplete) return;
    if (action === 'contain') {
      if (!window.confirm(`确认执行受影响批次围堵？\n批次：${lotId}\n系统会将受影响单件置为暂扣状态并写入审计，请确认影响范围已完整。`)) return;
    } else if (action === 'close') {
      if (!window.confirm(`确认关闭批次 ${lotId} 的影响处置？\n关闭后处置记录保留且不可继续围堵，如需再次处置须重新评估。`)) return;
    } else if (action === 'assess') {
      if (!window.confirm(`确认对批次 ${lotId} ${state.assessment && state.assessment.status === 'OPEN' ? '开始评估' : '重新评估'}？`)) return;
    }
    state.busy = true;
    state.actionError = null;
    state.actionMessage = '';
    render();
    try {
      const reason = (state.form.reason || '').trim();
      let result;
      if (action === 'assess') {
        result = await apiJson(`/api/v1/lot-impact/lots/${encodeURIComponent(lotId)}/assess`, { method: 'POST' });
        state.assessment = result;
        state.actionMessage = `评估完成：${zhLotImpactStatus(result.status)}，${result.impactScopeComplete ? '影响范围完整' : `存在 ${(result.gaps || []).length} 项缺口`}。`;
      } else if (action === 'contain') {
        const payload = { reason, idempotencyKey: ensureActionKey('contain') };
        const body = window.Identity ? window.Identity.withActor(payload) : { ...payload, actor: 'lot-controller-1', role: 'lot-controller' };
        result = await apiJson(`/api/v1/lot-impact/lots/${encodeURIComponent(lotId)}/contain`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
        });
        state.keys.contain = '';
        state.assessment = result;
        state.actionMessage = '已完成受影响批次围堵，受影响单件已置为暂扣状态并留存审计记录。';
      } else if (action === 'close') {
        const payload = { reason, idempotencyKey: ensureActionKey('close') };
        const body = window.Identity ? window.Identity.withActor(payload) : { ...payload, actor: 'lot-controller-1', role: 'lot-controller' };
        result = await apiJson(`/api/v1/lot-impact/lots/${encodeURIComponent(lotId)}/close`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
        });
        state.keys.close = '';
        state.assessment = result;
        state.actionMessage = '批次影响处置已关闭。';
      }
      window.showToast?.(state.actionMessage);
      state.busy = false;
      await loadLots({ renderAfter: false, selectDefault: false });
      if (state.selectedLotId) await loadDetail(state.selectedLotId, { renderAfter: false });
      render();
    } catch (err) {
      state.busy = false;
      state.actionError = err;
      window.showToast?.(`操作未完成：${err.message}`, true);
      render();
    }
  }

  async function submitDisposition(form) {
    const lotId = state.selectedLotId;
    if (!lotId) return;
    const toStatus = String(form.toStatus || '').trim();
    if (!toStatus) {
      state.actionError = new Error('请选择处置后的批次状态。');
      render();
      return;
    }
    const currentStatus = state.assessment ? state.assessment.lotStatus : '';
    if (!window.confirm(`确认将批次 ${lotId} 状态由「${zhLotStatus(currentStatus)}」变更为「${zhLotStatus(toStatus)}」？\n处置会写入审计记录并影响后续围堵条件。`)) return;
    state.busy = true;
    state.actionError = null;
    state.actionMessage = '';
    render();
    try {
      const payload = {
        toStatus,
        reason: String(form.dispositionReason || '').trim(),
        idempotencyKey: ensureActionKey('disposition'),
      };
      const body = window.Identity ? window.Identity.withActor(payload) : { ...payload, actor: 'lot-controller-1', role: 'lot-controller' };
      const result = await apiJson(`/api/v1/lot-impact/lots/${encodeURIComponent(lotId)}/dispositions`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
      state.keys.disposition = '';
      state.actionMessage = `批次 ${lotId} 状态已变更为：${zhLotStatus(result.lotStatus || toStatus)}。`;
      window.showToast?.(state.actionMessage);
      state.busy = false;
      await loadLots({ renderAfter: false, selectDefault: false });
      await loadDetail(lotId, { renderAfter: false });
      render();
    } catch (err) {
      state.busy = false;
      state.actionError = err;
      window.showToast?.(`批次处置未完成：${err.message}`, true);
      render();
    }
  }

  async function submitLotEvent(form) {
    const eventId = String(form.eventId || '').trim();
    const eventType = String(form.eventType || '').trim();
    const lotId = String(form.lotId || '').trim();
    const sourceVersion = String(form.sourceVersion || '1').trim() || '1';
    if (!eventId || !eventType || !lotId) {
      state.eventError = new Error('请填写事件编号、事件类型和物料批次号。');
      state.eventMessage = '';
      render();
      return;
    }
    const data = { eventType, lotId, sourceVersion };
    if (eventType === 'MaterialLotDispositionChanged') {
      data.toStatus = String(form.toStatus || 'HOLD').trim();
      data.reason = String(form.reason || '').trim();
    } else {
      const productSnId = String(form.productSnId || '').trim();
      const quantity = Number(form.quantity);
      if (!productSnId) {
        state.eventError = new Error('请填写受影响单件序列号。');
        state.eventMessage = '';
        render();
        return;
      }
      if (!Number.isFinite(quantity) || quantity <= 0) {
        state.eventError = new Error('消耗数量必须是大于 0 的数字。');
        state.eventMessage = '';
        render();
        return;
      }
      data.productSnId = productSnId;
      data.quantity = quantity;
      if (String(form.unitOfMeasure || '').trim()) data.unitOfMeasure = String(form.unitOfMeasure).trim();
      if (String(form.workPointCode || '').trim()) data.workPointCode = String(form.workPointCode).trim();
    }
    if (!window.confirm(`确认投递批次影响事件 ${eventId}？\n事件类型：${eventType === 'MaterialLotDispositionChanged' ? '批次处置变更' : '物料消耗记录'}\n批次：${lotId}`)) return;
    const envelope = {
      id: eventId,
      type: eventType,
      source: 'ui-lot-impact',
      time: new Date().toISOString(),
      data,
    };
    state.eventBusy = true;
    state.eventError = null;
    state.eventMessage = '';
    render();
    try {
      const payload = window.Identity ? window.Identity.withActor({ envelope }) : { envelope };
      const result = await apiJson('/api/v1/lot-impact/events', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      const duplicate = Boolean(result.duplicate || result.status === 'DUPLICATE_IGNORED');
      state.eventResults.unshift({
        submittedAt: new Date().toISOString(),
        eventId: result.eventId || eventId,
        eventType: result.eventType || eventType,
        lotId: result.lotId || lotId,
        status: result.status || (duplicate ? 'DUPLICATE_IGNORED' : 'PROCESSED'),
        duplicate,
        assessment: result.assessment || null,
        raw: result,
      });
      state.eventMessage = duplicate
        ? '该事件编号已处理过，本次作为重复事件忽略，未重复入账。'
        : `事件已处理并触发重新评估${result.assessment ? `：${zhLotImpactStatus(result.assessment.status)}，${result.assessment.impactScopeComplete ? '影响范围完整' : `存在 ${(result.assessment.gaps || []).length} 项缺口`}` : ''}。`;
      window.showToast?.(state.eventMessage);
      if (result.assessment && result.lotId) {
        state.selectedLotId = result.lotId;
        state.form.lotId = result.lotId;
        state.assessment = result.assessment;
        state.detailError = null;
        await loadLots({ renderAfter: false, selectDefault: false });
      }
      state.eventBusy = false;
      render();
    } catch (err) {
      state.eventBusy = false;
      state.eventError = err;
      window.showToast?.(`事件处理未完成：${err.message}`, true);
      render();
    }
  }

  function bind() {
    const root = rootEl();
    if (!root) return;
    root.addEventListener('click', (event) => {
      if (event.target.closest('#btnLotReload')) {
        loadAll();
        return;
      }
      if (event.target.closest('#btnLotRefresh')) {
        state.loading = true;
        render();
        loadLots().then(() => { state.loading = false; render(); }).catch(() => { state.loading = false; render(); });
        return;
      }
      const tabBtn = event.target.closest('[data-lot-tab]');
      if (tabBtn) {
        state.viewTab = tabBtn.dataset.lotTab;
        render();
        return;
      }
      if (event.target.closest('#btnLotEventNewId')) {
        state.eventForm.eventId = `evt-lot-ui-${Date.now()}`;
        state.eventError = null;
        state.eventMessage = '';
        render();
        return;
      }
      const openLotBtn = event.target.closest('[data-event-open-lot]');
      if (openLotBtn) {
        state.viewTab = 'assessment';
        loadDetail(openLotBtn.dataset.eventOpenLot);
        return;
      }
      if (event.target.closest('#btnLotSync')) {
        syncLot();
        return;
      }
      if (event.target.closest('#btnLotAssess')) {
        runAction('assess');
        return;
      }
      if (event.target.closest('#btnLotContain')) {
        runAction('contain');
        return;
      }
      if (event.target.closest('#btnLotClose')) {
        runAction('close');
        return;
      }
      const chip = event.target.closest('[data-lot-id]');
      if (chip) {
        state.form.lotId = chip.dataset.lotId;
        state.actionError = null;
        loadDetail(chip.dataset.lotId);
      }
    });
    root.addEventListener('input', (event) => {
      const target = event.target;
      if (!target) return;
      if (target.closest('#formLotEvent')) {
        const key = target.name;
        if (key && Object.prototype.hasOwnProperty.call(state.eventForm, key)) state.eventForm[key] = target.value;
        return;
      }
      if (target.id === 'lotIdInput') {
        state.form.lotId = target.value;
        state.keys.sync = '';
      } else if (target.id === 'lotReason') {
        state.form.reason = target.value;
        state.keys.contain = '';
        state.keys.close = '';
      } else if (target.id === 'lotDispositionReason') {
        state.form.dispositionReason = target.value;
        state.keys.disposition = '';
      }
    });
    root.addEventListener('change', (event) => {
      if (event.target.id === 'lotToStatus') {
        state.form.toStatus = event.target.value;
        state.keys.disposition = '';
      } else if (event.target.id === 'lotEventType') {
        state.eventForm.eventType = event.target.value;
        state.eventError = null;
        state.eventMessage = '';
        render();
      }
    });
    root.addEventListener('submit', (event) => {
      event.preventDefault();
      if (event.target.id === 'formLotDisposition') {
        submitDisposition(Object.fromEntries(new FormData(event.target).entries()));
      } else if (event.target.id === 'formLotEvent') {
        submitLotEvent(Object.fromEntries(new FormData(event.target).entries()));
      }
    });
    document.addEventListener('cdm:actor-changed', () => {
      if (isActive() && state.loaded) loadAll();
    });
    document.addEventListener('cdm:view-mode-changed', () => {
      if (isActive() && state.loaded) render();
    });
  }

  async function onShow() {
    state.loaded = true;
    await loadAll();
  }

  window.LotImpactUI = { onShow, reload: loadAll };
  bind();
}());