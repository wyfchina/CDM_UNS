/* BL-001 数据归属与通道流向图（VSM 4.0 泳道矩阵 · 只读自动投影视图）。 */
(function () {
  'use strict';

  const state = {
    data: null,
    loading: false,
    error: null,
    objectFilter: '',
    onlyAlerts: false,
    selectedColumnId: '',
  };

  function rootEl() {
    return document.getElementById('govLineageRoot');
  }

  function statusTone(status) {
    if (status === 'conflict' || status === 'missing_authority') return 'danger';
    if (status === 'manual_fallback' || status === 'pending') return 'warn';
    return 'ok';
  }

  function flattenColumns(objects) {
    const out = [];
    (objects || []).forEach((obj) => {
      (obj.columns || []).forEach((col) => {
        out.push(col);
      });
    });
    return out;
  }

  function filteredObjects() {
    const objs = (state.data && state.data.objects) || [];
    return objs
      .map((obj) => {
        if (state.objectFilter && obj.kind !== state.objectFilter) return null;
        const cols = (obj.columns || []).filter((c) => !state.onlyAlerts || c.hasAlert);
        if (!cols.length) return null;
        return { ...obj, columns: cols, columnCount: cols.length };
      })
      .filter(Boolean);
  }

  function renderSummaryCards(summary) {
    const s = summary || {};
    return `
      <div class="lineage-kpi-row">
        <div class="lineage-kpi"><div class="lineage-kpi-val">${escapeHtml(s.objectCount ?? 0)}</div><div class="lineage-kpi-label">受控核心单据</div></div>
        <div class="lineage-kpi"><div class="lineage-kpi-val">${escapeHtml(s.columnCount ?? 0)}</div><div class="lineage-kpi-label">字段归属分组</div></div>
        <div class="lineage-kpi"><div class="lineage-kpi-val">${escapeHtml(s.sourceLaneCount ?? 0)}</div><div class="lineage-kpi-label">权威来源泳道</div></div>
        <div class="lineage-kpi"><div class="lineage-kpi-val">${escapeHtml(s.consumerLaneCount ?? 0)}</div><div class="lineage-kpi-label">下游只读消费</div></div>
        <div class="lineage-kpi ${s.activeConflictCount > 0 ? 'alert' : ''}"><div class="lineage-kpi-val">${escapeHtml(s.activeConflictCount ?? 0)}</div><div class="lineage-kpi-label">冲突待裁决</div></div>
        <div class="lineage-kpi ${s.openQuarantineCount > 0 ? 'alert' : ''}"><div class="lineage-kpi-val">${escapeHtml(s.openQuarantineCount ?? 0)}</div><div class="lineage-kpi-label">未处理隔离</div></div>
      </div>
    `;
  }

  function renderMatrixTable(data, objs) {
    const cols = flattenColumns(objs);
    if (!cols.length) {
      return '<div class="lineage-empty">当前筛选条件下暂无字段归属分组，请取消「仅看异常预警」或切换其他单据。</div>';
    }
    const sourceLanes = data.sourceLanes || [];
    const consumerLanes = data.consumerLanes || [];

    const objHeaderCells = objs
      .map((obj) => `
        <th colspan="${obj.columnCount}" class="lineage-obj-head ${obj.hasAlert ? 'is-alert' : ''}">
          <div class="lineage-obj-title">${escapeHtml(obj.displayNameZh)}</div>
          <div class="lineage-obj-meta">
            ${obj.isMultiSourceAssembly ? '<span class="badge info">多源受控拼装</span>' : '<span class="badge muted">单据字段分工</span>'}
            <span class="tech-only"><code>${escapeHtml(obj.kind)}</code></span>
          </div>
        </th>`)
      .join('');

    const colHeaderCells = cols
      .map((col) => {
        const selected = col.columnId === state.selectedColumnId;
        const tone = statusTone(col.status);
        return `
          <th class="lineage-col-head ${selected ? 'is-selected' : ''} ${col.hasAlert ? 'is-alert' : ''}" data-lineage-col="${escapeHtml(col.columnId)}" tabindex="0" role="button" aria-label="查看 ${escapeHtml(col.objectNameZh)} 的 ${escapeHtml(col.displayNameZh)}">
            <div class="lineage-col-name">${escapeHtml(col.displayNameZh)}</div>
            <div class="lineage-col-badges">
              <span class="badge muted">${escapeHtml(zhLineageChannel(col.channelCode))}</span>
              <span class="badge ${tone}">${escapeHtml(zhLineageStatus(col.status))}</span>
            </div>
            <div class="lineage-col-origin">${escapeHtml(col.originLabelZh || zhDataOrigin(col.originCode))} · ${escapeHtml(col.fieldCount)} 项</div>
            <div class="tech-only"><code>${escapeHtml(col.groupKey)}</code></div>
          </th>`;
      })
      .join('');

    const sourceRows = sourceLanes
      .map((lane) => {
        const laneAlert = lane.hasAlert && !lane.isFallback;
        const laneWarn = lane.isFallback;
        const cells = cols
          .map((col) => {
            const isOwner = col.ownerSystem === lane.laneId;
            if (!isOwner) {
              return '<td class="lineage-cell is-empty"></td>';
            }
            const isAlert = col.status === 'conflict' || col.status === 'missing_authority';
            const cls = isAlert ? 'is-alert' : (laneWarn ? 'is-warn' : 'is-solid');
            return `
              <td class="lineage-cell ${cls} ${col.columnId === state.selectedColumnId ? 'is-selected' : ''}" data-lineage-col="${escapeHtml(col.columnId)}" title="${escapeHtml(col.ownerSystemZh)} → ${escapeHtml(col.objectNameZh)}（${escapeHtml(col.displayNameZh)}）">
                <svg class="lineage-glyph" viewBox="0 0 36 28" aria-hidden="true">
                  <line x1="18" y1="0" x2="18" y2="28" stroke="currentColor" stroke-width="2.4" />
                  <circle cx="18" cy="14" r="5" fill="currentColor" />
                </svg>
                <span class="lineage-cell-tag">${isAlert ? '异常' : '主源'}</span>
              </td>`;
          })
          .join('');
        return `
          <tr class="lineage-row-source ${laneAlert ? 'is-alert' : (laneWarn ? 'is-warn' : '')}">
            <th class="lineage-lane-head">
              <div class="lineage-lane-name">${escapeHtml(lane.displayNameZh)} ${laneWarn ? '<span class="badge warn">兜底提醒</span>' : ''}${laneAlert ? '<span class="badge danger">存在异常</span>' : ''}</div>
              <div class="lineage-lane-sub">${escapeHtml(zhLineageChannel(lane.channelCode))} · ${escapeHtml(lane.originLabelZh || '来源待确认')}</div>
              <div class="tech-only"><code>${escapeHtml(lane.laneId)}</code> · 已登记 ${escapeHtml(lane.connectorCount)} 个连接器</div>
            </th>
            ${cells}
          </tr>`;
      })
      .join('');

    const consumerRows = consumerLanes
      .map((lane) => {
        const cells = cols
          .map((col) => {
            const consumed = (col.consumerLaneIds || []).includes(lane.laneId);
            if (!consumed) {
              return '<td class="lineage-cell is-empty"></td>';
            }
            const isAlert = col.status === 'conflict';
            return `
              <td class="lineage-cell ${isAlert ? 'is-alert-dashed' : 'is-dashed'} ${col.columnId === state.selectedColumnId ? 'is-selected' : ''}" data-lineage-col="${escapeHtml(col.columnId)}" title="${escapeHtml(col.objectNameZh)}（${escapeHtml(col.displayNameZh)}） → ${escapeHtml(lane.displayNameZh)}">
                <svg class="lineage-glyph" viewBox="0 0 36 28" aria-hidden="true">
                  <line x1="18" y1="0" x2="18" y2="28" stroke="currentColor" stroke-width="2" stroke-dasharray="4 3" />
                  <circle cx="18" cy="14" r="4.5" fill="var(--bg-surface)" stroke="currentColor" stroke-width="2" />
                </svg>
                <span class="lineage-cell-tag">${isAlert ? '连带' : '只读'}</span>
              </td>`;
          })
          .join('');
        return `
          <tr class="lineage-row-consumer">
            <th class="lineage-lane-head">
              <div class="lineage-lane-name">${escapeHtml(lane.displayNameZh)}</div>
              <div class="lineage-lane-sub">${escapeHtml(lane.descriptionZh)}</div>
              <div class="tech-only"><code>${escapeHtml(lane.technicalEndpoint)}</code></div>
            </th>
            ${cells}
          </tr>`;
      })
      .join('');

    return `
      <div class="table-wrap lineage-matrix-wrap">
        <table class="lineage-matrix-table">
          <thead>
            <tr>
              <th class="lineage-corner" rowspan="2">
                <div class="lineage-corner-title">水平泳道 / 核心单据</div>
                <div class="lineage-corner-sub">上层为权威来源写入，下层为下游只读消费</div>
              </th>
              ${objHeaderCells}
            </tr>
            <tr>
              ${colHeaderCells}
            </tr>
          </thead>
          <tbody>
            <tr class="lineage-section-band"><th colspan="${cols.length + 1}">上泳道 · 权威来源系统（实线 = 权威写入 / 更新归属）</th></tr>
            ${sourceRows}
            <tr class="lineage-section-band"><th colspan="${cols.length + 1}">下泳道 · 下游只读业务消费（虚线 = 只读读取 / 导出消费）</th></tr>
            ${consumerRows}
          </tbody>
        </table>
      </div>
    `;
  }

  function renderDetailCard(data) {
    const allCols = flattenColumns(data.objects || []);
    const col = allCols.find((c) => c.columnId === state.selectedColumnId) || allCols[0];
    if (!col) return '';
    const consumerMap = {};
    (data.consumerLanes || []).forEach((l) => { consumerMap[l.laneId] = l; });
    const consumers = (col.consumerLaneIds || []).map((id) => consumerMap[id]).filter(Boolean);

    const guideHtml = col.alertGuideZh ? `
      <div class="lineage-alert-guide">
        <div class="lineage-guide-title">异常与处置三段式说明</div>
        <div><strong>什么时候触发：</strong>${escapeHtml(col.alertGuideZh.triggerWhenZh)}</div>
        <div><strong>系统会做什么：</strong>${escapeHtml(col.alertGuideZh.systemActionZh)}</div>
        <div><strong>现场怎么处理：</strong>${escapeHtml(col.alertGuideZh.siteHandlingZh)}</div>
      </div>
    ` : '';

    const fieldRows = (col.fields || [])
      .map((f) => `
        <tr>
          <td class="fw">${escapeHtml(f.labelZh)}</td>
          <td>${f.required ? '<span class="badge ok">必填</span>' : '<span class="badge muted">可选</span>'}</td>
          <td>${escapeHtml(f.descriptionZh)}</td>
          <td class="tech-only"><code>${escapeHtml(f.fieldName)}</code></td>
          <td class="tech-only"><code>${escapeHtml(f.sourceField)}</code></td>
        </tr>`)
      .join('');

    const consumerChips = consumers.length
      ? consumers.map((c) => `<span class="tag-chip">${escapeHtml(c.displayNameZh)}</span>`).join(' ')
      : '<span class="hint">暂无下游只读消费面</span>';

    return `
      <div id="lineageDetailCard" class="card">
        <div class="card-head">
          <h3>字段组归属详情 · ${escapeHtml(col.objectNameZh)} / ${escapeHtml(col.displayNameZh)}</h3>
          <span class="badge ${statusTone(col.status)}">${escapeHtml(zhLineageStatus(col.status))}</span>
        </div>
        <div class="grid-3" style="margin-bottom:10px;">
          <div class="kv-box"><strong>权威来源系统：</strong>${escapeHtml(col.ownerSystemZh)}</div>
          <div class="kv-box"><strong>写入与维护方式：</strong>${escapeHtml(zhLineageWriteMode(col.writeMode))}</div>
          <div class="kv-box"><strong>接入通道与来源：</strong>${escapeHtml(zhLineageChannel(col.channelCode))} · ${escapeHtml(col.originLabelZh || zhDataOrigin(col.originCode))}</div>
        </div>
        ${guideHtml}
        <h4 class="subhead">下游只读业务去向</h4>
        <div style="margin-bottom:12px;">${consumerChips}</div>
        <h4 class="subhead">包含业务栏目（共 ${escapeHtml(col.fieldCount)} 项）</h4>
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th>业务栏目</th>
                <th>是否必填</th>
                <th>业务说明</th>
                <th class="tech-only">规范字段名</th>
                <th class="tech-only">来源字段</th>
              </tr>
            </thead>
            <tbody>${fieldRows || '<tr><td colspan="5" class="empty-cell">当前分组暂无单独展开栏目。</td></tr>'}</tbody>
          </table>
        </div>
        ${renderTechDetails(
          '查看技术契约（字段组编码 / 接口路由 / 原始投影）',
          `<div><strong>对象类型：</strong><code>${escapeHtml(col.objectKind)}</code> · <strong>分组编码：</strong><code>${escapeHtml(col.groupKey)}</code></div>
           <div style="margin-top:4px;"><strong>只读投影接口：</strong><code>GET /api/v1/governance/data-lineage-matrix</code></div>
           <div style="margin-top:4px;"><strong>矩阵版本标识：</strong><code>${escapeHtml(data.matrixId || '-')}</code> · <code>${escapeHtml(data.schemaVersion || '-')}</code></div>
           <pre class="code-box" style="margin-top:8px;">${escapeHtml(JSON.stringify(col, null, 2))}</pre>`
        )}
      </div>
    `;
  }

  function render() {
    const root = rootEl();
    if (!root) return;
    if (state.loading && !state.data) {
      root.innerHTML = '<div class="card"><div class="hint">正在只读生成数据归属与通道流向图…</div></div>';
      return;
    }
    if (state.error) {
      root.innerHTML = `<div class="card">${renderApiErrorBox(state.error)}<div style="margin-top:10px;"><button type="button" class="btn secondary sm" id="btnRetryLineage">重新读取</button></div></div>`;
      const retry = document.getElementById('btnRetryLineage');
      if (retry) retry.addEventListener('click', load);
      return;
    }
    const data = state.data;
    if (!data) return;

    const allObjs = data.objects || [];
    const shownObjs = filteredObjects();
    const allCols = flattenColumns(shownObjs.length ? shownObjs : allObjs);
    if (!state.selectedColumnId || !allCols.some((c) => c.columnId === state.selectedColumnId)) {
      state.selectedColumnId = allCols.length ? allCols[0].columnId : '';
    }

    const objOptions = [
      '<option value="">全部核心单据</option>',
      ...allObjs.map((o) => `<option value="${escapeHtml(o.kind)}" ${state.objectFilter === o.kind ? 'selected' : ''}>${escapeHtml(o.displayNameZh)}</option>`),
    ].join('');

    root.innerHTML = `
      <div class="page-header">
        <div>
          <h1 class="page-title">数据归属与通道流向图</h1>
          <div class="page-subtitle">参照价值流信息流泳道结构，只读展示各核心单据的字段组归属系统、接入通道与下游消费去向</div>
        </div>
        <div class="actions-inline">
          <select id="lineageObjectFilter" aria-label="筛选核心单据">${objOptions}</select>
          <label class="lineage-check"><input id="lineageAlertOnly" type="checkbox" ${state.onlyAlerts ? 'checked' : ''} /> 仅看异常预警</label>
          <button type="button" id="btnRefreshLineage" class="btn secondary sm">刷新</button>
        </div>
      </div>

      <div class="lineage-boundary-bar">
        <strong>只读自动投影说明：</strong>${escapeHtml(data.boundary || '本视图由配置与运行态自动生成，不可手工编辑。')}
      </div>

      ${renderSummaryCards(data.summary)}

      <div class="card">
        <div class="card-head">
          <h3>信息流泳道总览矩阵</h3>
          <div class="lineage-legend">
            <span class="lineage-legend-item"><span class="lineage-line solid"></span>实线：权威写入归属</span>
            <span class="lineage-legend-item"><span class="lineage-line dashed"></span>虚线：下游只读消费</span>
            <span class="lineage-legend-item"><span class="lineage-dot danger"></span>红色：冲突隔离 / 缺少权威源</span>
            <span class="lineage-legend-item"><span class="lineage-dot warn"></span>琥珀色：待拼齐 / 手工兜底</span>
          </div>
        </div>
        ${renderMatrixTable(data, shownObjs)}
      </div>

      ${renderDetailCard(data)}
    `;

    const sel = document.getElementById('lineageObjectFilter');
    if (sel) {
      sel.addEventListener('change', (e) => {
        state.objectFilter = e.target.value;
        render();
      });
    }
    const chk = document.getElementById('lineageAlertOnly');
    if (chk) {
      chk.addEventListener('change', (e) => {
        state.onlyAlerts = Boolean(e.target.checked);
        render();
      });
    }
    const btnRefresh = document.getElementById('btnRefreshLineage');
    if (btnRefresh) btnRefresh.addEventListener('click', load);

    root.querySelectorAll('[data-lineage-col]').forEach((el) => {
      const selectCol = () => {
        state.selectedColumnId = el.getAttribute('data-lineage-col') || '';
        render();
      };
      el.addEventListener('click', selectCol);
      el.addEventListener('keydown', (evt) => {
        if (evt.key === 'Enter' || evt.key === ' ') {
          evt.preventDefault();
          selectCol();
        }
      });
    });
  }

  async function load() {
    state.loading = true;
    state.error = null;
    render();
    try {
      state.data = await apiJson('/api/v1/governance/data-lineage-matrix');
    } catch (err) {
      state.error = err;
    } finally {
      state.loading = false;
      render();
    }
  }

  document.addEventListener('cdm:view-mode-changed', (evt) => {
    if (evt && evt.detail && evt.detail.activeTab === 'gov-lineage' && state.data) {
      render();
    }
  });

  window.DataLineageUI = {
    load,
    onShow: async function () {
      await load();
    },
  };
})();
