/* PC-4 单件制造履历：产品快捷选择、历史工单快照隔离、来源修订与全链路事实追溯。 */
(function () {
  'use strict';

  const UI = window.UI;
  const esc = UI.esc;
  const TAB_ID = 'traceability';
  const state = {
    loaded: false,
    loading: false,
    products: [],
    productsError: null,
    selectedSn: '',
    inputValue: '',
    history: null,
    historyError: null,
    qualityPackage: null,
    qualityPackageError: null,
    qualityPackageBusy: false,
    qualityOverview: null,
  };

  function rootEl() {
    return document.getElementById('traceabilityRoot');
  }

  function isActive() {
    const panel = document.getElementById(`tab-${TAB_ID}`);
    return Boolean(panel && panel.classList.contains('active'));
  }

  function friendlyRevision(rev) {
    if (!rev) return '未记录';
    const match = String(rev).match(/^rev-(\d+)$/i);
    return match ? `第 ${Number(match[1])} 版` : String(rev);
  }

  function sourceSystemLabel(value) {
    return zhSourceSystem(value);
  }

  function formedActionLabel(value) {
    const key = String(value || '').trim();
    if (!key) return '系统受控登记';
    if (key === 'UNKNOWN') return '系统受控登记';
    const mapped = zhAuditAction(key);
    return mapped && mapped !== key ? mapped : '系统受控登记';
  }

  function provenanceBadge(fact) {
    const ok = Boolean(fact && fact.provenanceComplete);
    return ok ? UI.badge('全链路数据溯源完整', 'ok') : UI.badge('来源凭据待补全', 'warn');
  }

  function factTitle(fact) {
    const obj = (fact && fact.object) || {};
    const kind = fact ? fact.kind : '';
    if (kind === 'OperationExecution') {
      return obj.operationName || obj.operationCode || obj.executionCode || '工序执行';
    }
    if (kind === 'ProcessParameterRecord') {
      const point = obj.pointId ? zhPointName(obj.pointId) : '';
      const value = obj.value != null ? `${obj.value}${obj.unit ? ` ${obj.unit}` : ''}` : '';
      return [point || '过程参数记录', value].filter(Boolean).join('：');
    }
    if (kind === 'InspectionRecord') {
      const result = obj.inspectionResult ? zhResultCode(obj.inspectionResult) : '';
      return [obj.inspectionType ? '质量检验' : '检验记录', result].filter(Boolean).join(' · ');
    }
    if (kind === 'QualityGateRelease') {
      return obj.gateCode ? `质量门放行 · ${obj.gateCode}` : '质量门放行签核';
    }
    if (kind === 'AsBuiltRelation') {
      const lot = obj.materialLotRef && (obj.materialLotRef.id || obj.materialLotId);
      return lot ? `单件实装谱系 · 物料批次 ${lot}` : '单件实装谱系';
    }
    if (kind === 'MaterialConsumption') {
      const b = fact.businessRecord || {};
      return `物料消耗${b.materialLotId ? ` · 批次 ${b.materialLotId}` : ''}${b.consumedQuantity != null ? ` · ${b.consumedQuantity}${b.unitOfMeasure ? ` ${b.unitOfMeasure}` : ''}` : ''}`;
    }
    if (kind === 'BOPRoute') return obj.routeName || obj.routeCode || '工艺路线';
    if (kind === 'OperationDefinition') return obj.operationName || obj.operationCode || '标准工序定义';
    if (kind === 'WorkOrder') return obj.workOrderCode || obj.id || '生产工单';
    if (kind === 'ProductSN') return obj.id || '单件产品';
    return zhObjectKind(kind);
  }

  function factMeta(fact) {
    const parts = [];
    parts.push(`来源：${sourceSystemLabel(fact.sourceSystem)}`);
    parts.push(`来源版本：第 ${esc(fact.sourceVersion || '1')} 版`);
    if (fact.responsibleActor) parts.push(`责任人：${esc(fact.responsibleActor)}`);
    parts.push(`形成动作：${esc(formedActionLabel(fact.formedAction))}`);
    if (fact.recordedAt) parts.push(`记录时间：${esc(UI.fmtTime(fact.recordedAt))}`);
    return `<div class="hint">${parts.join(' · ')}</div>`;
  }

  function factAbnormalBadge(fact) {
    const obj = (fact && fact.object) || {};
    const kind = fact ? fact.kind : '';
    if (kind === 'ProcessParameterRecord') {
      const badges = [];
      if (String(obj.resultCode || '').toUpperCase() === 'FAIL') badges.push(UI.badge('参数超差（不合格）', 'danger'));
      if (obj.timeQualityStatus && String(obj.timeQualityStatus).toUpperCase() !== 'OK') badges.push(UI.badge('时间质量提醒', 'warn'));
      return badges.join('');
    }
    if (kind === 'InspectionRecord') {
      const result = String(obj.inspectionResult || '').toUpperCase();
      if (result === 'FAIL') return UI.badge('检验不合格', 'danger');
      if (result === 'CONDITIONAL') return UI.badge('检验结论待确认', 'warn');
    }
    return '';
  }

  function isAbnormalFact(fact) {
    const obj = (fact && fact.object) || {};
    const kind = fact ? fact.kind : '';
    if (kind === 'ProcessParameterRecord') {
      return String(obj.resultCode || '').toUpperCase() === 'FAIL'
        || Boolean(obj.timeQualityStatus && String(obj.timeQualityStatus).toUpperCase() !== 'OK');
    }
    if (kind === 'InspectionRecord') {
      return ['FAIL', 'CONDITIONAL'].includes(String(obj.inspectionResult || '').toUpperCase());
    }
    return false;
  }

  function renderFactList(title, items, emptyText) {
    const list = Array.isArray(items) ? items : [];
    const body = list.length ? `<div class="trace-fact-list">${list.map((fact) => {
      const obj = fact.object || {};
      const label = factTitle(fact);
      const abnormal = factAbnormalBadge(fact);
      return `<div class="trace-fact-row ${isAbnormalFact(fact) ? 'trace-fact-abnormal' : ''}">
        <div class="trace-fact-head">
          <strong>${esc(label)}</strong>
          <span class="trace-fact-badges">${abnormal}${provenanceBadge(fact)}${fact.externalConfirmation ? UI.badge('外部已确认', 'ok') : ''}</span>
        </div>
        ${factMeta(fact)}
        ${obj.operationCode || obj.inspectionId || obj.executionId || obj.gateCode || obj.id || obj.recordId ? `<span class="tech-only"><code>${esc(obj.executionCode || obj.inspectionId || obj.gateCode || obj.recordId || obj.id || '')}</code></span>` : ''}
        ${isAbnormalFact(fact) ? `<div class="hint" style="margin-top:4px;">${fact.kind === 'ProcessParameterRecord' && String(obj.resultCode || '').toUpperCase() === 'FAIL' ? '该实测值超出工艺标准范围，已在履历中标记异常，请结合质量放行与不合格品记录处理。' : fact.kind === 'ProcessParameterRecord' ? '该记录采集时间质量存在偏差提醒，请核对采集时钟与记录时间。' : '该检验记录未给出合格结论，请关注后续处置与放行依据。'}</div>` : ''}
      </div>`;
    }).join('')}</div>` : UI.empty(emptyText);
    return `<div class="card"><div class="card-head"><h3>${esc(title)}</h3><span class="hint">${list.length} 条</span></div>${body}</div>`;
  }

  function renderTimeline(data) {
    const operations = Array.isArray(data.process && data.process.operations) ? data.process.operations : [];
    const executions = Array.isArray(data.executions) ? data.executions : [];
    const items = operations.map((op) => {
      const obj = op.object || {};
      const opCode = obj.operationCode || obj.id || '';
      const opId = obj.id || '';
      const execution = executions.find((fact) => {
        const eo = fact.object || {};
        const ref = eo.operationRef || eo.operationDefinitionRef || {};
        return (opCode && eo.operationCode === opCode) || (opId && (ref.id === opId || eo.operationDefinitionId === opId));
      }) || null;
      return { name: factTitle(op), code: opCode, execution };
    });
    if (!items.length) {
      executions.forEach((fact) => items.push({ name: factTitle(fact), code: (fact.object || {}).operationCode || '', execution: fact }));
    }
    if (!items.length) return UI.empty('暂无工序时间轴', '该单件履历尚未形成工序定义或工序执行记录。');
    return `<div class="trace-timeline">${items.map((item) => {
      const execution = item.execution;
      const eo = (execution && execution.object) || {};
      const rawStatus = execution ? (eo.status || eo.executionStatus || 'COMPLETED') : 'PENDING';
      const statusText = zhExecutionStatus(rawStatus);
      const tone = !execution ? 'muted' : (/FAIL|ABORT/i.test(String(rawStatus)) ? 'danger' : (/COMPLETED|DONE/i.test(String(rawStatus)) ? 'ok' : 'warn'));
      const startedAt = eo.startedAt || eo.started_at || (execution && execution.occurredAt);
      const endedAt = eo.completedAt || eo.endedAt || eo.finishedAt || null;
      const responsible = execution && execution.responsibleActor ? execution.responsibleActor : '-';
      return `<div class="trace-timeline-item">
        <div class="trace-timeline-dot ${tone}"></div>
        <div class="trace-timeline-body">
          <div class="trace-fact-head">
            <strong>${esc(item.name || '未命名工序')}</strong>
            <span class="trace-fact-badges">${UI.badge(existenceStatusLabel(execution, rawStatus), tone)}</span>
          </div>
          <div class="hint">${execution ? `开始：${esc(UI.fmtTime(startedAt))}${endedAt ? ` · 完成：${esc(UI.fmtTime(endedAt))}` : ''} · 责任人：${esc(responsible)}` : '尚未形成工序执行记录'}</div>
        </div>
      </div>`;
    }).join('')}</div>`;
  }

  function existenceStatusLabel(execution, rawStatus) {
    if (!execution) return zhExecutionStatus('PENDING');
    return zhExecutionStatus(rawStatus);
  }

  function openNonconformances() {
    const list = state.qualityOverview && Array.isArray(state.qualityOverview.nonconformances)
      ? state.qualityOverview.nonconformances
      : [];
    return list.filter((item) => String(item.status || '').toUpperCase() !== 'CLOSED');
  }

  function renderNonconformanceCard() {
    const list = state.qualityOverview && Array.isArray(state.qualityOverview.nonconformances)
      ? state.qualityOverview.nonconformances
      : [];
    if (!list.length) return '';
    const open = openNonconformances();
    return `<div class="card">
      <div class="card-head">
        <h3>不合格项记录</h3>
        ${open.length ? UI.badge(`存在 ${open.length} 项未关闭不合格项`, 'danger') : UI.badge('不合格项均已关闭', 'ok')}
      </div>
      <div class="table-wrap"><table class="data-table">
        <thead><tr><th>不合格项编号</th><th>状态</th><th>处置方式</th><th>问题说明</th><th>涉及物料批次</th></tr></thead>
        <tbody>${list.map((item) => {
          const closed = String(item.status || '').toUpperCase() === 'CLOSED';
          const id = item.ncrId || item.nonconformanceId || item.id || '-';
          const disposition = item.disposition || item.dispositionType || '';
          return `<tr class="${closed ? '' : 'trace-fact-abnormal'}">
            <td><strong>${esc(id)}</strong></td>
            <td>${UI.badge(zhNcrStatus(item.status || 'CREATED'), closed ? 'ok' : 'danger')}</td>
            <td>${esc(disposition ? zhDisposition(disposition) : '尚未处置')}</td>
            <td>${esc(item.reason || item.description || item.defectDescription || item.summaryNote || '未提供说明')}</td>
            <td>${esc(item.materialLotId || (item.materialLotRef && item.materialLotRef.id) || '-')}</td>
          </tr>`;
        }).join('')}</tbody>
      </table></div>
      ${open.length ? `<div class="rule-steps" style="margin-top:8px;">
        <div><strong>什么时候触发：</strong>单件过程参数超差或检验不合格后生成不合格品记录，且尚未完成处置闭环。</div>
        <div><strong>系统会做什么：</strong>在本履历中持续标记未关闭不合格项，并作为质量门放行的阻断依据。</div>
        <div><strong>现场怎么处理：</strong>由质量人员完成返工复检、让步接收或报废隔离处置，关闭不合格项后再核对质量放行状态。</div>
      </div>` : ''}
    </div>`;
  }

  function renderQualityPackageCard() {
    if (state.qualityPackageError) return `<div class="card">${UI.errorBox(state.qualityPackageError)}</div>`;
    if (!state.qualityPackage) return '';
    const pkg = state.qualityPackage;
    const summary = pkg.summary || {};
    return `<div class="card">
      <div class="card-head"><h3>已导出单件质量包</h3>${UI.badge('质量包已生成并下载', 'ok')}</div>
      <div class="kv-box">
        <div><strong>质量包归属单件：</strong>${esc(pkg.productSnId || state.selectedSn)} · <strong>生成时间：</strong>${esc(UI.fmtTime(pkg.generatedAt))}</div>
        <div><strong>内容概览：</strong>过程参数 ${esc(summary.parameterCount ?? 0)} 条（合格 ${esc(summary.passCount ?? 0)} 条、不合格 ${esc(summary.failCount ?? 0)} 条）· 不合格品记录 ${esc(summary.ncrCount ?? 0)} 条 · 质量放行 ${esc(summary.gateReleaseCount ?? 0)} 条 · 实装谱系 ${esc((pkg.asBuiltRelations || []).length)} 条</div>
      </div>
      ${UI.tech('查看质量包摘要与校验值', `<div>包体 SHA-256：<code>${esc(pkg.packageSha256 || '-')}</code></div>${UI.techJson('质量包内容', pkg)}`)}
    </div>`;
  }

  function renderHistory(data) {
    if (!data) return '';
    const workOrder = data.workOrder || {};
    const counts = data.counts || {};
    const snapshot = workOrder.snapshot || {};
    const snapshotObj = snapshot.object || {};
    const current = workOrder.current || {};
    const currentObj = current.object || {};
    const revisions = Array.isArray(workOrder.sourceRevisionHistory) ? workOrder.sourceRevisionHistory : [];
    const process = data.process || {};
    const route = process.bopRoute || {};
    const routeObj = route.object || {};
    const operations = Array.isArray(process.operations) ? process.operations : [];
    const facts = Array.isArray(data.facts) ? data.facts : [];

    const revisionRows = revisions.length ? `<div class="table-wrap"><table class="data-table">
      <thead><tr><th>工单版本</th><th>来源版本</th><th>用途</th><th>形成方式</th><th>记录时间</th></tr></thead>
      <tbody>${revisions.map((rev) => `<tr>
        <td>${esc(friendlyRevision(rev.revision))}</td>
        <td>第 ${esc(rev.sourceVersion || '1')} 版</td>
        <td>${rev.usedByProduct ? UI.badge('本单采用', 'ok') : ''}${rev.latest ? UI.badge('当前最新', 'info') : ''}${!rev.usedByProduct && !rev.latest ? '<span class="hint">历史版本</span>' : ''}</td>
        <td>${esc(formedActionLabel(rev.formedAction))}</td>
        <td>${esc(UI.fmtTime(rev.recordedAt))}</td>
      </tr>`).join('')}</tbody>
    </table></div>` : UI.empty('暂无来源修订记录');

    const opList = operations.length ? `<div class="trace-op-list">${operations.map((op) => `<span class="chip">${esc(factTitle(op))}</span>`).join('')}</div>` : '<span class="hint">采用时快照未包含工序定义</span>';

    const relations = Array.isArray(data.canonicalRelations) ? data.canonicalRelations : [];
    const relationRows = relations.length ? `<div class="table-wrap"><table class="data-table">
      <thead><tr><th>关系方向</th><th>关联单据</th><th>溯源状态</th><th>记录时间</th></tr></thead>
      <tbody>${relations.map((rel) => `<tr>
        <td>${esc(zhObjectKind(rel.sourceKind))} → ${esc(zhObjectKind(rel.targetKind))}</td>
        <td><span class="tech-only"><code>${esc(rel.edgeId || '')}</code></span>${esc(rel.sourceId || '')} → ${esc(rel.targetId || '')}</td>
        <td>${rel.provenanceComplete ? UI.badge('全链路数据溯源完整', 'ok') : UI.badge('关系来源凭据待补全', 'warn')}</td>
        <td>${esc(UI.fmtTime(rel.recordedAt))}</td>
      </tr>`).join('')}</tbody>
    </table></div>` : UI.empty('暂无规范关系记录');

    return `
      <div class="card">
        <div class="card-head">
          <h3>单件 ${esc(data.productSnId)} 制造履历</h3>
          <div class="actions-inline">
            ${data.provenanceComplete ? UI.badge('全链路数据溯源完整', 'ok') : UI.badge('部分记录来源凭据待补全', 'warn')}
            ${workOrder.historicalSnapshotUnchanged
              ? UI.badge('历史工单快照未受后续改版污染', 'ok')
              : UI.badge('工单快照按采用时版本展示', 'info')}
            ${openNonconformances().length ? UI.badge(`未关闭不合格项 ${openNonconformances().length} 项`, 'danger') : ''}
            <button type="button" class="btn secondary sm" id="btnTraceExportPackage" data-product-sn="${esc(data.productSnId)}" ${state.qualityPackageBusy ? 'disabled' : ''}>${state.qualityPackageBusy ? '正在生成质量包…' : '导出单件质量包'}</button>
          </div>
        </div>
        <div class="kv-box">
          <div><strong>单件产品：</strong>${esc(data.productSnId)} · <strong>生成时间：</strong>${esc(UI.fmtTime(data.generatedAt))}</div>
          <div><strong>采用工单：</strong>${esc(snapshotObj.workOrderCode || workOrder.snapshotRevision || '-')} · <strong>采用时版本：</strong>${esc(friendlyRevision(workOrder.snapshotRevision))} · <strong>当前最新版本：</strong>${esc(friendlyRevision(workOrder.currentRevision))}</div>
          <div><strong>履历概览：</strong>共 ${esc(counts.facts ?? facts.length)} 条可追溯事实 · 工序执行 ${esc(counts.executions ?? 0)} 条 · 物料消耗 ${esc(counts.materialConsumptions ?? 0)} 条 · 过程参数 ${esc(counts.parameters ?? 0)} 条 · 检验 ${esc(counts.inspections ?? 0)} 条 · 质量放行 ${esc(counts.qualityReleases ?? 0)} 条 · 单件实装谱系 ${esc(counts.asBuiltRelations ?? 0)} 条</div>
          <div><strong>快照隔离结论：</strong>${workOrder.historicalSnapshotUnchanged
            ? '当前工单已发布新版本，本单继续引用采用时快照；历史工单快照未受后续改版污染。'
            : '本单采用的工单快照与当前最新版本一致，未检测到后续改版覆盖历史记录。'}</div>
        </div>
        ${UI.tech('查看履历生成参数与工单版本技术明细', `
          <div>产品标识：<code>${esc(data.productSnId)}</code> · 生成时间：<code>${esc(data.generatedAt)}</code></div>
          <div>采用快照版本：<code>${esc(workOrder.snapshotRevision || '-')}</code> · 当前版本：<code>${esc(workOrder.currentRevision || '-')}</code> · 历史快照未受污染：<code>${esc(Boolean(workOrder.historicalSnapshotUnchanged))}</code></div>
          ${UI.techJson('工单快照与当前版本', { snapshot, current, sourceRevisionHistory: revisions })}
        `)}
      </div>

      ${renderQualityPackageCard()}
      ${renderNonconformanceCard()}

      <div class="card">
        <div class="card-head"><h3>工序时间轴</h3><span class="hint">按工艺路线顺序展示工序执行进展</span></div>
        ${renderTimeline(data)}
      </div>

      <div class="grid-2">
        <div class="card">
          <div class="card-head"><h3>生产工单与工艺上下文</h3></div>
          <div class="kv-box">
            <div><strong>工单：</strong>${esc(snapshotObj.workOrderCode || '-')} · 产品编码：${esc(snapshotObj.productCode || '-')} · 订单状态：${esc(zhOrderStatus(snapshotObj.orderStatus))}</div>
            <div><strong>工艺路线：</strong>${esc(routeObj.routeName || routeObj.routeCode || '采用时快照未包含工艺路线')}</div>
          </div>
          <div style="margin-top:8px;"><strong>采用工序：</strong></div>
          ${opList}
        </div>
        <div class="card">
          <div class="card-head"><h3>来源修订记录</h3><span class="hint">共 ${revisions.length} 个版本</span></div>
          ${revisionRows}
        </div>
      </div>

      <div class="grid-2">
        ${renderFactList('工序执行记录', data.executions, '暂无工序执行记录')}
        ${renderFactList('物料消耗记录', data.materialConsumptions, '暂无物料消耗记录')}
        ${renderFactList('过程参数实测记录', data.parameters, '暂无过程参数记录')}
        ${renderFactList('质量检验记录', data.inspections, '暂无质量检验记录')}
        ${renderFactList('质量放行签核', data.qualityReleases, '暂无质量放行记录')}
        ${renderFactList('单件实装谱系', data.asBuiltRelations, '暂无单件实装谱系记录')}
      </div>

      <div class="card">
        <div class="card-head"><h3>规范关系与证据链</h3><span class="hint">共 ${relations.length} 条</span></div>
        ${relationRows}
      </div>

      ${UI.tech('查看原始履历事实与技术字段', UI.techJson('履历事实全集', { facts, counts, product: data.product || {}, canonicalRelations: relations }))}
    `;
  }

  function renderProductPicker() {
    const products = state.products || [];
    const options = products.map((item) => {
      const label = [item.productSnId, item.workOrderCode ? `工单 ${item.workOrderCode}` : '', item.workOrderCode ? '' : ''].filter(Boolean).join(' · ');
      return `<option value="${esc(item.productSnId)}"${item.productSnId === state.selectedSn ? ' selected' : ''}>${esc(label)}</option>`;
    }).join('');
    const chips = products.slice(0, 8).map((item) => `<button type="button" class="chip-btn ${item.productSnId === state.selectedSn ? 'active' : ''}" data-product-sn="${esc(item.productSnId)}">${esc(item.productSnId)}</button>`).join('');
    return `<div class="card">
      <div class="card-head"><h3>选择或输入单件产品</h3><span class="hint">共 ${products.length} 个可查询单件</span></div>
      <div class="trace-picker-row">
        <label class="field-label" style="min-width:220px;flex:1;">从可查询清单点选
          <select id="traceProductSelect" ${products.length ? '' : 'disabled'}>
            ${products.length ? options : '<option value="">当前没有可查询的产品清单</option>'}
          </select>
        </label>
        <label class="field-label" style="min-width:220px;flex:1;">单件产品序列号
          <input id="traceProductInput" value="${esc(state.inputValue || state.selectedSn)}" placeholder="例如：sn-sim-2026-001" />
        </label>
        <button type="button" class="btn primary" id="btnTraceSearch">查询制造履历</button>
      </div>
      ${chips ? `<div class="chip-row"><span class="hint">快捷点选：</span>${chips}</div>` : ''}
      ${state.productsError ? `<div class="hint" style="margin-top:8px;">产品清单暂未读取成功，可直接输入单件序列号查询。${UI.tech('查看清单读取问题技术信息', UI.techJson('产品清单读取错误', { message: state.productsError.message || String(state.productsError), requestId: state.productsError.requestId || '' }))}</div>` : ''}
    </div>`;
  }

  function render() {
    const root = rootEl();
    if (!root) return;
    root.innerHTML = `
      <div class="page-header">
        <div>
          <h1 class="page-title">单件制造履历</h1>
          <p class="page-subtitle">按单件序列号查看从工单采用、工序执行、物料消耗到质量放行的完整事实链；历史工单快照与后续改版严格隔离。</p>
        </div>
        <div class="actions-inline">
          <button type="button" class="btn secondary" id="btnTraceRefresh">刷新产品清单</button>
        </div>
      </div>
      ${renderProductPicker()}
      ${state.loading ? '<div class="card"><div class="empty-state">正在读取单件制造履历…</div></div>' : ''}
      ${state.historyError ? `<div class="card">${UI.errorBox(state.historyError)}</div>` : ''}
      ${!state.loading && !state.historyError ? (state.history ? renderHistory(state.history) : UI.empty('请选择或输入单件产品序列号后查询制造履历')) : ''}
      ${UI.boundaryNote()}
    `;
    UI.refreshTechDetails();
  }

  async function loadProducts({ autoSelect = true } = {}) {
    try {
      const data = await apiJson('/api/v1/traceability/products');
      state.products = Array.isArray(data.items) ? data.items : [];
      state.productsError = null;
    } catch (err) {
      state.products = [];
      state.productsError = err;
    }
    if (autoSelect && !state.selectedSn && state.products.length) {
      await loadHistory(state.products[0].productSnId, { renderAfter: false });
    }
  }

  async function loadHistory(sn, { renderAfter = true } = {}) {
    const productSn = String(sn || '').trim();
    if (!productSn) {
      state.historyError = new Error('请选择或输入单件产品序列号。');
      if (renderAfter) render();
      return;
    }
    state.selectedSn = productSn;
    state.inputValue = productSn;
    state.qualityPackage = null;
    state.qualityPackageError = null;
    state.qualityPackageBusy = false;
    state.qualityOverview = null;
    state.loading = true;
    state.historyError = null;
    if (renderAfter) render();
    try {
      state.history = await apiJson(`/api/v1/traceability/products/${encodeURIComponent(productSn)}`);
      state.historyError = null;
      apiJson(`/api/v1/workbench/quality-package/${encodeURIComponent(productSn)}`).then((pkg) => {
        if (state.selectedSn === productSn && state.history) {
          state.qualityOverview = pkg;
          render();
        }
      }).catch(() => {});
    } catch (err) {
      state.history = null;
      if (err && err.status === 404) {
        const rawDetail = err.detail || '产品单件不存在';
        err.detail = rawDetail;
        err.message = '未找到该单件的制造履历：请核对单件产品序列号是否正确，或确认该单件已在当前环境中完成采用与制造。';
      }
      state.historyError = err;
    }
    state.loading = false;
    if (renderAfter) render();
  }

  function downloadJsonFile(filename, data) {
    try {
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json;charset=utf-8' });
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = filename;
      document.body.appendChild(link);
      link.click();
      document.body.removeChild(link);
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (_) {
      // 下载受浏览器策略限制时，质量包摘要与技术明细仍保留在页面中可查看
    }
  }

  async function exportQualityPackage(productSn) {
    const sn = String(productSn || state.selectedSn || '').trim();
    if (!sn) return;
    state.qualityPackageBusy = true;
    state.qualityPackageError = null;
    state.qualityPackage = null;
    render();
    try {
      const data = await apiJson(`/api/v1/workbench/quality-package/${encodeURIComponent(sn)}`);
      state.qualityPackage = data;
      downloadJsonFile(`quality-package-${sn}.json`, data);
      window.showToast?.('单件质量包已生成并开始下载');
    } catch (err) {
      state.qualityPackageError = err;
      window.showToast?.(`质量包导出未完成：${err.message}`, true);
    }
    state.qualityPackageBusy = false;
    render();
  }

  async function refreshAll() {
    state.loading = !state.history;
    render();
    await loadProducts({ autoSelect: true });
    if (state.selectedSn && !state.history) await loadHistory(state.selectedSn, { renderAfter: false });
    state.loading = false;
    render();
  }

  function bind() {
    const root = rootEl();
    if (!root) return;
    root.addEventListener('click', (event) => {
      if (event.target.closest('#btnTraceRefresh')) {
        refreshAll();
        return;
      }
      if (event.target.closest('#btnTraceSearch')) {
        const input = document.getElementById('traceProductInput');
        loadHistory(input ? input.value : state.inputValue);
        return;
      }
      if (event.target.closest('#btnTraceExportPackage')) {
        const btn = event.target.closest('#btnTraceExportPackage');
        exportQualityPackage(btn.dataset.productSn || state.selectedSn);
        return;
      }
      const chip = event.target.closest('[data-product-sn]');
      if (chip) {
        loadHistory(chip.dataset.productSn);
      }
    });
    root.addEventListener('change', (event) => {
      if (event.target.id === 'traceProductSelect') {
        state.inputValue = event.target.value;
        loadHistory(event.target.value);
      }
    });
    root.addEventListener('input', (event) => {
      if (event.target.id === 'traceProductInput') state.inputValue = event.target.value;
    });
    root.addEventListener('keydown', (event) => {
      if (event.target.id === 'traceProductInput' && event.key === 'Enter') {
        event.preventDefault();
        loadHistory(event.target.value);
      }
    });
    document.addEventListener('cdm:actor-changed', () => {
      if (isActive()) render();
    });
    document.addEventListener('cdm:view-mode-changed', () => {
      if (isActive()) render();
    });
  }

  async function onShow() {
    if (!state.loaded) {
      state.loaded = true;
      state.loading = true;
      render();
      await loadProducts({ autoSelect: true });
      state.loading = false;
      render();
      return;
    }
    if (state.selectedSn && !state.history && !state.loading) {
      await loadHistory(state.selectedSn);
    } else {
      render();
    }
  }

  window.TraceabilityUI = { onShow, reload: refreshAll };
  bind();
}());