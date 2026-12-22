/* 连接管理界面（一条连接 = 一个物理资产）：列表 / 新建向导 / 详情（概览·输入端口·统计·引用关系）。
 * 所有修改一律先写入草稿，经顶部「待发布」条查看差异后才生效。界面文案全部中文（见 i18n.js）。 */

(function () {
  const C = {
    view: 'list',
    detailTab: 'overview',
    name: null,
    catalog: null,
    assetClassOptions: [],
    calibrationOptions: [],
    list: [],
    hasDraft: false,
    isReadOnly: false,
    page: 1,
    pageSize: 10,
    sortAsc: true,
    search: '',
    tagFilter: '',
    selected: new Set(),
    detail: null,
    usage: null,
    usageView: 'table',
    inputsView: 'list',
    portSearch: '',
    selPort: null,
    selPoint: null,
    editingPort: null,
    showPortForm: false,
    showCsv: false,
    wizStep: 1,
    wiz: null,
    impact: null,
  };

  const root = () => document.getElementById('connectionsRoot');
  const esc = (s) => escapeHtml(s);

  // ---------- 公共小组件 ----------
  function statusPill(code) {
    const tone = I18N_ZH.connStatusTone[code] || 'muted';
    return `<span class="status-pill tone-${tone}"><i class="dot"></i>${esc(zhConnStatus(code))}</span>`;
  }
  function draftBadge(st) {
    if (!st) return '';
    return `<span class="badge ${I18N_ZH.draftTone[st] || 'muted'}">${esc(zhDraftState(st))}（草稿）</span>`;
  }
  function icon(path, size = 16) {
    return `<svg width="${size}" height="${size}" viewBox="0 0 16 16" fill="currentColor"><path d="${path}"/></svg>`;
  }
  const ICON_PLUG = 'M6 1v3H4v2a4 4 0 0 0 3 3.87V13H5v1.5h6V13H9V9.87A4 4 0 0 0 12 6V4h-2V1H8.5v3h-1V1H6z';
  const ICON_BACK = 'M10.5 2.5 5 8l5.5 5.5 1-1L7 8l4.5-4.5-1-1z';

  function computeUri(protocol, s) {
    const host = s.host || '';
    const port = s.port ?? '';
    if (protocol === 'opc.tcp') {
      const path = String(s.path || '').replace(/^\/+|\/+$/g, '');
      return `opc.tcp://${host}:${port}${path ? '/' + path : ''}`;
    }
    if (protocol === 'mqtt') return `${s.useSsl ? 'mqtts' : 'mqtt'}://${host}:${port}`;
    if (protocol === 'modbus.tcp') return `modbus+tcp://${host}:${port}`;
    return s.baseUrl || '';
  }

  function fmtTime(iso) {
    if (!iso) return '无';
    const dt = new Date(iso);
    if (Number.isNaN(dt.getTime())) return iso;
    const p = (n) => String(n).padStart(2, '0');
    return `${dt.getFullYear()}-${p(dt.getMonth() + 1)}-${p(dt.getDate())} ${p(dt.getHours())}:${p(dt.getMinutes())}:${p(dt.getSeconds())}`;
  }

  function sourceTag(row) {
    return `<span class="src-tag" title="${esc(row.dataOrigin || '')}">${esc(zhDataOrigin(row.dataOrigin))}</span>`;
  }

  function impactBox() {
    if (!C.impact) return '';
    const lines = (C.impact.dependents || []).map((d) => `<li><code>${esc(d)}</code></li>`).join('');
    return `<div class="impact-box"><strong>删除被阻断：</strong>${esc(C.impact.message)}
      ${lines ? `<ul>${lines}</ul>` : ''}
      <button class="btn secondary sm" data-act="dismiss-impact">知道了</button></div>`;
  }

  // ---------- 数据加载 ----------
  async function ensureCatalog() {
    if (C.catalog) return;
    const res = await apiJson('/api/v1/asset-connections/protocols');
    C.catalog = res.items;
    C.assetClassOptions = res.assetClassOptions;
    C.calibrationOptions = res.calibrationOptions;
  }

  async function loadList() {
    const res = await apiJson('/api/v1/asset-connections');
    C.list = res.items || [];
    C.hasDraft = res.hasDraft;
    C.isReadOnly = res.isReadOnly;
  }

  async function loadDetail() {
    try {
      const [d, u] = await Promise.all([
        apiJson(`/api/v1/asset-connections/${encodeURIComponent(C.name)}`),
        apiJson(`/api/v1/asset-connections/${encodeURIComponent(C.name)}/usage`),
      ]);
      C.detail = d;
      C.usage = u;
    } catch (err) {
      C.detail = null;
      C.view = 'list';
      showToast(err.message, true);
    }
  }

  async function refresh() {
    await ensureCatalog();
    await loadList();
    if (C.view === 'detail') await loadDetail();
    render();
  }

  function visible() {
    const panel = document.getElementById('tab-connections');
    return panel && panel.classList.contains('active');
  }

  // ---------- 渲染分发 ----------
  function render() {
    const el = root();
    if (!el) return;
    if (C.view === 'wizard') el.innerHTML = renderWizard();
    else if (C.view === 'detail' && C.detail) el.innerHTML = renderDetail();
    else el.innerHTML = renderList();
    bind(el);
    if (C.view === 'detail' && C.detailTab === 'inputs' && C.inputsView === 'wire') {
      requestAnimationFrame(drawWires);
    }
  }

  // ---------- 列表页 ----------
  function renderList() {
    const kw = C.search.trim().toLowerCase();
    let rows = C.list.filter(
      (r) =>
        (!kw || r.name.toLowerCase().includes(kw) || String(r.assetId).toLowerCase().includes(kw)) &&
        (!C.tagFilter || (r.tags || []).includes(C.tagFilter)),
    );
    rows.sort((a, b) => a.name.localeCompare(b.name, 'zh') * (C.sortAsc ? 1 : -1));
    const total = rows.length;
    const pages = Math.max(1, Math.ceil(total / C.pageSize));
    C.page = Math.min(C.page, pages);
    const from = total ? (C.page - 1) * C.pageSize : 0;
    const slice = rows.slice(from, from + C.pageSize);
    const allTags = [...new Set(C.list.flatMap((r) => r.tags || []))];
    const selCount = C.selected.size;
    const allChecked = slice.length > 0 && slice.every((r) => C.selected.has(r.name));

    const body = slice
      .map((r) => {
        const removed = r.draftState === 'REMOVED';
        return `<tr class="${removed ? 'row-removed' : ''}">
          <td class="col-check"><input type="checkbox" data-act="row-check" data-name="${esc(r.name)}" ${C.selected.has(r.name) ? 'checked' : ''} ${removed || C.isReadOnly ? 'disabled' : ''} /></td>
          <td>${removed ? `<span>${esc(r.name)}</span>` : `<a class="name-link" data-act="open" data-name="${esc(r.name)}">${esc(r.name)}</a>`} ${draftBadge(r.draftState)}
            <div class="hint">${esc(zhAssetClass(r.assetClass))}<span class="tech-only"> · <code>${esc(r.assetId)}</code></span></div></td>
          <td>${esc(zhProtocol(r.protocol))}</td>
          <td>${statusPill(r.status)} ${sourceTag(r)}</td>
          <td>${r.portCount ?? 0}</td>
          <td>${(r.tags || []).map((t) => `<span class="tag-chip">${esc(t)}</span>`).join('') || '<span class="hint">—</span>'}</td>
        </tr>`;
      })
      .join('');

    const pageBtns = Array.from({ length: pages }, (_, i) => i + 1)
      .map((p) => `<button class="page-btn ${p === C.page ? 'active' : ''}" data-act="page" data-page="${p}">${p}</button>`)
      .join('');

    return `
      ${impactBox()}
      <div class="page-header">
        <div>
          <h1 class="page-title">连接</h1>
          <div class="page-subtitle">一条连接对应一个物理资产；协议端点在概览中配置，输入端口绑定到标准测点。</div>
        </div>
        <div class="actions-inline">
          <select id="connTagFilter" class="select-auto">
            <option value="">标签筛选：全部</option>
            ${allTags.map((t) => `<option value="${esc(t)}" ${C.tagFilter === t ? 'selected' : ''}>${esc(t)}</option>`).join('')}
          </select>
          <input id="connSearch" class="search-box" type="search" placeholder="搜索名称或资产…" value="${esc(C.search)}" />
          <div class="menu-wrap">
            <button class="btn secondary" data-act="toggle-actions" ${selCount ? '' : 'disabled'}>批量操作 ▾</button>
            <div id="connActionsMenu" class="menu hidden"><button data-act="bulk-delete">删除所选（${selCount}）</button></div>
          </div>
          <button class="btn primary" data-act="new" ${C.isReadOnly ? 'disabled' : ''}>＋ 新建连接</button>
        </div>
      </div>
      <div class="card list-card">
        <div class="breadcrumb">根目录</div>
        <div class="table-wrap">
          <table class="conn-table">
            <thead><tr>
              <th class="col-check"><input type="checkbox" data-act="check-all" ${allChecked ? 'checked' : ''} ${C.isReadOnly ? 'disabled' : ''} /></th>
              <th><a class="sort-link" data-act="sort">名称 ${C.sortAsc ? '↑' : '↓'}</a></th>
              <th>协议</th><th>状态</th><th>端口数</th><th>标签</th>
            </tr></thead>
            <tbody>${body || `<tr><td colspan="6" class="empty-cell">暂无连接，点击右上角「新建连接」创建。</td></tr>`}</tbody>
          </table>
        </div>
        <div class="list-foot">
          <span class="hint">显示第 ${total ? from + 1 : 0} 至 ${from + slice.length} 条，共 ${total} 条</span>
          <div class="pager"><button class="page-btn" data-act="page" data-page="${Math.max(1, C.page - 1)}">‹</button>${pageBtns}<button class="page-btn" data-act="page" data-page="${Math.min(pages, C.page + 1)}">›</button></div>
        </div>
        <div class="hint foot-note">状态由「最近入账样本 + 断流看门狗」推导，当前数据源为模拟器，不代表真实设备连通。</div>
      </div>`;
  }

  // ---------- 表单字段渲染 ----------
  function protocolSpec(protocol) {
    return (C.catalog || []).find((c) => c.protocol === protocol);
  }

  function renderFields(protocol, settings, disabled) {
    const spec = protocolSpec(protocol);
    if (!spec) return '';
    const groups = [];
    spec.fields.forEach((f) => {
      let g = groups.find((x) => x.title === f.group);
      if (!g) { g = { title: f.group, fields: [] }; groups.push(g); }
      g.fields.push(f);
    });
    return groups
      .map((g) => `
        <div class="form-section-title">${esc(g.title)}</div>
        ${g.fields.map((f) => fieldRow(f, settings[f.key] ?? f.default, disabled)).join('')}`)
      .join('');
  }

  function fieldRow(f, val, disabled) {
    let ctl;
    const dis = disabled ? 'disabled' : '';
    if (f.type === 'select') {
      ctl = `<select data-key="${f.key}" ${dis}>${(f.options || []).map((o) => `<option value="${esc(o.value)}" ${o.value === val ? 'selected' : ''}>${esc(o.label)}</option>`).join('')}</select>`;
    } else if (f.type === 'switch') {
      ctl = `<label class="switch"><input type="checkbox" data-key="${f.key}" ${val ? 'checked' : ''} ${dis} /><span class="slider"></span><span class="switch-text">${val ? '开' : '关'}</span></label>`;
    } else if (f.type === 'number') {
      ctl = `<input type="number" data-key="${f.key}" value="${esc(val)}" ${dis} />`;
    } else {
      ctl = `<input type="text" data-key="${f.key}" value="${esc(val)}" ${dis} />`;
    }
    return `<div class="form-line"><label>${esc(f.label)}</label><div class="ctl">${ctl}${f.hint ? `<div class="hint">${esc(f.hint)}</div>` : ''}</div></div>`;
  }

  function collectSettings(scope, protocol) {
    const spec = protocolSpec(protocol);
    const out = {};
    spec.fields.forEach((f) => {
      const el = scope.querySelector(`[data-key="${f.key}"]`);
      if (!el) return;
      if (f.type === 'switch') out[f.key] = el.checked;
      else if (f.type === 'number') out[f.key] = el.value === '' ? f.default : Number(el.value);
      else out[f.key] = el.value;
    });
    return out;
  }

  // ---------- 新建向导 ----------
  function newWiz() {
    return {
      name: '', description: '', groupAs: '', tags: '',
      assetMode: 'existing', assetId: '',
      newAsset: { assetSerialNumber: '', assetClass: 'ElectricNutrunner', calibrationStatus: 'VALID' },
      roleId: '', protocol: '', settings: {},
    };
  }

  function freeAssets() {
    const used = new Set(C.list.filter((r) => r.draftState !== 'REMOVED').map((r) => r.assetId));
    return ((state.lastConfig && state.lastConfig.physicalAssets) || []).filter((a) => !used.has(a.id));
  }

  function renderWizard() {
    const w = C.wiz;
    const steps = `<div class="stepper">
      <div class="step ${C.wizStep === 1 ? 'active' : 'done'}"><span class="step-no">1</span>基本信息</div>
      <div class="step-line"></div>
      <div class="step ${C.wizStep === 2 ? 'active' : ''}"><span class="step-no">2</span>协议</div></div>`;
    let body;
    if (C.wizStep === 1) {
      const free = freeAssets();
      const roles = (state.lastConfig && state.lastConfig.manufacturingRoles) || [];
      body = `
        <div class="form-line"><label>名称 <b class="req">*</b></label><div class="ctl"><input id="wizName" type="text" value="${esc(w.name)}" /><div id="wizNameErr" class="field-err hidden">必填</div></div></div>
        <div class="form-line"><label>描述</label><div class="ctl"><textarea id="wizDesc" rows="2">${esc(w.description)}</textarea></div></div>
        <div class="form-line"><label>所属分组</label><div class="ctl"><input id="wizGroup" type="text" value="${esc(w.groupAs)}" placeholder="如：总装一线" /></div></div>
        <div class="form-line"><label>标签</label><div class="ctl"><input id="wizTags" type="text" value="${esc(w.tags)}" placeholder="多个标签用逗号分隔" /></div></div>
        <div class="form-section-title">物理资产</div>
        <div class="form-line"><label>资产来源</label><div class="ctl">
          <label class="radio"><input type="radio" name="wizAssetMode" value="existing" ${w.assetMode === 'existing' ? 'checked' : ''} /> 选择已有资产（尚未建立连接）</label>
          <label class="radio"><input type="radio" name="wizAssetMode" value="new" ${w.assetMode === 'new' ? 'checked' : ''} /> 新建物理资产</label>
        </div></div>
        ${w.assetMode === 'existing' ? `
          <div class="form-line"><label>物理资产</label><div class="ctl">
            <select id="wizAssetId"><option value="">请选择…</option>${free.map((a) => `<option value="${esc(a.id)}" ${w.assetId === a.id ? 'selected' : ''}>${esc(a.id)}（${esc(zhAssetClass(a.assetClass))}）</option>`).join('')}</select>
            ${free.length ? '' : '<div class="hint">所有资产均已建立连接，请选择「新建物理资产」。</div>'}</div></div>` : `
          <div class="form-line"><label>设备序列号 <b class="req">*</b></label><div class="ctl"><input id="wizSerial" type="text" value="${esc(w.newAsset.assetSerialNumber)}" /></div></div>
          <div class="form-line"><label>设备类别 <b class="req">*</b></label><div class="ctl"><select id="wizClass">${C.assetClassOptions.map((o) => `<option value="${esc(o.value)}" ${w.newAsset.assetClass === o.value ? 'selected' : ''}>${esc(o.label)}</option>`).join('')}</select></div></div>
          <div class="form-line"><label>校准状态</label><div class="ctl"><select id="wizCalib">${C.calibrationOptions.map((c) => `<option value="${esc(c)}" ${w.newAsset.calibrationStatus === c ? 'selected' : ''}>${esc(I18N_ZH.calibration[c] || c)}</option>`).join('')}</select></div></div>`}
        <div class="form-line"><label>挂接制造角色</label><div class="ctl">
          <select id="wizRole"><option value="">暂不挂接</option>${roles.map((r) => `<option value="${esc(r.id)}" ${w.roleId === r.id ? 'selected' : ''}>${esc(r.id)}（备用挂接）</option>`).join('')}</select>
          <div class="hint">挂接后为备用状态，切换为主用请在连接概览中操作；未挂接角色的资产无法绑定测点。</div></div></div>
        <div class="wizard-actions"><button class="btn secondary" data-act="wiz-cancel">取消</button><button class="btn primary" data-act="wiz-next">下一步</button></div>`;
    } else {
      const groups = {};
      C.catalog.forEach((c) => { (groups[c.group] = groups[c.group] || []).push(c); });
      body = `
        <div class="form-line"><label>协议 <b class="req">*</b></label><div class="ctl">
          <select id="wizProtocol"><option value="">请选择…</option>
            ${Object.entries(groups).map(([g, items]) => `<optgroup label="${esc(g)}">${items.map((c) => `<option value="${esc(c.protocol)}" ${w.protocol === c.protocol ? 'selected' : ''}>${esc(zhProtocol(c.protocol))}</option>`).join('')}</optgroup>`).join('')}
          </select></div></div>
        <div id="wizFields">${w.protocol ? renderFields(w.protocol, w.settings, false) : ''}</div>
        <div class="wizard-actions"><button class="btn secondary" data-act="wiz-prev">上一步</button><button class="btn primary" data-act="wiz-create" ${w.protocol ? '' : 'disabled'}>创建（写入草稿）</button></div>`;
    }
    return `
      <div class="back-link"><a data-act="wiz-cancel">${icon(ICON_BACK, 12)} 连接</a></div>
      <div class="page-header"><div><h1 class="page-title">新建连接</h1><div class="page-subtitle">创建后写入草稿，需在顶部「待发布」条中发布才会生效。</div></div></div>
      <div class="card wizard-card">${steps}${body}</div>`;
  }

  // ---------- 详情页 ----------
  function renderDetail() {
    const d = C.detail;
    const tabs = [['overview', '概览'], ['inputs', '输入端口'], ['stats', '统计'], ['usage', '引用关系']];
    let pane = '';
    if (C.detailTab === 'overview') pane = renderOverview();
    else if (C.detailTab === 'inputs') pane = renderInputs();
    else if (C.detailTab === 'stats') pane = renderStats();
    else pane = renderUsage();
    return `
      ${impactBox()}
      <div class="back-link"><a data-act="back">${icon(ICON_BACK, 12)} 连接</a></div>
      <div class="hero-card">
        <div class="hero-icon">${icon(ICON_PLUG, 26)}</div>
        <div class="hero-main">
          <div class="hero-title">${esc(d.name)} ${draftBadge(d.draftState)}</div>
          <div class="hint">${esc(d.description || '无描述')}</div>
          <div class="hero-meta">
            <span class="tag-chip">${esc(zhProtocol(d.protocol))}</span>
            <span class="tag-chip">${esc(zhAssetClass(d.assetClass))} · ${esc(d.assetSerialNumber || d.assetId)}</span>
            ${(d.tags || []).map((t) => `<span class="tag-chip">${esc(t)}</span>`).join('')}
          </div>
        </div>
        <div class="hero-side">
          <div>${statusPill(d.status)} ${sourceTag(d)}</div>
          <button class="btn danger sm" data-act="delete-one" ${C.isReadOnly ? 'disabled' : ''}>删除连接</button>
        </div>
      </div>
      <div class="page-tabs">${tabs.map(([k, l]) => `<button class="page-tab ${C.detailTab === k ? 'active' : ''}" data-act="tab" data-tab="${k}">${l}</button>`).join('')}</div>
      <div class="card tab-body">${pane}</div>`;
  }

  function renderOverview() {
    const d = C.detail;
    const dis = C.isReadOnly;
    const roleRows = (d.assetRoleMappings || [])
      .map((m) => `<div class="role-line"><span class="badge ${m.active ? 'ok' : 'muted'}">${m.active ? '主用' : '备用'}</span>
        <span>${esc(zhRoleName(m.roleId))}<span class="tech-only"> (<code>${esc(m.roleId)}</code>)</span></span>
        ${!m.active && !dis ? `<button class="btn secondary sm" data-act="activate-role" data-role="${esc(m.roleId)}">暂存切换为主用</button>` : ''}</div>`)
      .join('') || '<div class="hint">该资产尚未挂接制造角色，无法绑定测点。</div>';
    return `
      <form id="connForm">
        <div class="tab-toolbar"><span class="fw">基本信息</span>
          <div class="actions-inline"><button type="button" class="btn secondary" data-act="reset-form" ${dis ? 'disabled' : ''}>重置</button><button type="submit" class="btn primary" ${dis ? 'disabled' : ''}>保存（写入草稿）</button></div></div>
        <div class="form-line"><label>名称 <b class="req">*</b></label><div class="ctl"><input name="name" type="text" value="${esc(d.name)}" ${dis ? 'disabled' : ''} /></div></div>
        <div class="form-line"><label>描述</label><div class="ctl"><textarea name="description" rows="2" ${dis ? 'disabled' : ''}>${esc(d.description)}</textarea></div></div>
        <div class="form-line"><label>所属分组</label><div class="ctl"><input name="groupAs" type="text" value="${esc(d.groupAs)}" ${dis ? 'disabled' : ''} /></div></div>
        <div class="form-line"><label>标签</label><div class="ctl"><input name="tags" type="text" value="${esc((d.tags || []).join(', '))}" placeholder="多个标签用逗号分隔" ${dis ? 'disabled' : ''} /></div></div>
        <div class="form-section-title">状态</div>
        <div class="form-line"><label>连接状态</label><div class="ctl">${statusPill(d.status)} ${sourceTag(d)} <span class="badge muted">${esc(zhAuthority(d.authorityStatus))}</span>
          <div class="hint">${d.lastSampleAt ? `最近样本：${esc(fmtTime(d.lastSampleAt))}` : '尚无入账样本'}；断流阈值 ${d.staleThresholdMs ?? 15000} 毫秒</div></div></div>
        <div class="form-section-title">协议</div>
        <div class="form-line"><label>协议</label><div class="ctl"><input type="text" value="${esc(zhProtocol(d.protocol))}" disabled /><div class="hint">创建后协议不可更改</div></div></div>
        <div class="form-line"><label>地址（只读）</label><div class="ctl"><input id="connUri" type="text" value="${esc(computeUri(d.protocol, d.settings))}" disabled /></div></div>
        ${renderFields(d.protocol, d.settings, dis)}
        <div class="form-section-title">所属工位挂接（主备切换不改工位）</div>
        <div class="ctl-block">${roleRows}</div>
      </form>`;
  }

  // 输入端口：列表 / 连线图
  function boundPointsOf(port) {
    return (port.boundPointIds || []).map((pid, i) => ({ pid, bid: (port.bindingIds || [])[i] }));
  }

  function renderInputs() {
    const d = C.detail;
    const dis = C.isReadOnly;
    const seg = `<div class="seg"><button class="seg-btn ${C.inputsView === 'list' ? 'active' : ''}" data-act="inputs-view" data-v="list">列表</button><button class="seg-btn ${C.inputsView === 'wire' ? 'active' : ''}" data-act="inputs-view" data-v="wire">连线图</button></div>`;
    const kw = C.portSearch.trim().toLowerCase();
    const ports = d.ports.filter((p) => !kw || p.portId.toLowerCase().includes(kw) || (p.portName || '').toLowerCase().includes(kw));
    const portForm = C.showPortForm ? renderPortForm() : '';
    const csv = C.showCsv ? `<div class="subpanel"><div class="fw">CSV 导入端口</div>
      <div class="hint">表头：port_id,port_name,protocol_address,compatible_point_ids（多个测点用 ; 分隔）</div>
      <textarea id="portCsv" rows="4">port_id,port_name,protocol_address,compatible_point_ids\n</textarea>
      <div class="actions-inline"><button class="btn primary sm" data-act="csv-import">校验并写入草稿</button><button class="btn secondary sm" data-act="csv-close">收起</button></div></div>` : '';
    const toolbar = `<div class="tab-toolbar"><span class="fw">输入端口</span><div class="actions-inline">${seg}
      <input id="portSearch" class="search-box" type="search" placeholder="搜索端口…" value="${esc(C.portSearch)}" />
      <button class="btn secondary" data-act="csv-open" ${dis ? 'disabled' : ''}>CSV 导入</button>
      <button class="btn primary" data-act="port-new" ${dis ? 'disabled' : ''}>＋ 新建端口</button></div></div>`;
    const testRead = `<div class="subpanel"><div class="fw">测点试读取结果</div><div id="pointReadBox" class="kv-box">在列表中点击测点旁的「测试读取」，只读取已存档实测记录，无记录时如实显示为空。</div></div>`;
    return `${toolbar}${portForm}${csv}${C.inputsView === 'list' ? renderPortTable(ports) : renderWire(ports)}${testRead}`;
  }

  function renderPortForm() {
    const e = C.editingPort;
    const pts = C.detail.dataPoints || [];
    return `<div class="subpanel"><div class="fw">${e ? '编辑端口' : '新建端口'}</div>
      <div class="form-row">
        <label>端口标识 <b class="req">*</b><input id="pfId" type="text" value="${esc(e ? e.portId : '')}" ${e ? 'disabled' : ''} placeholder="port-torque" /></label>
        <label>端口名称<input id="pfName" type="text" value="${esc(e ? e.portName : '')}" /></label>
        <label>协议地址 <b class="req">*</b><input id="pfAddr" type="text" value="${esc(e ? e.protocolAddress : '')}" placeholder="ns=2;s=Station3.TorquePeak" /></label>
      </div>
      <div class="form-line"><label>兼容测点</label><div class="ctl chips-check">${pts.map((p) => `<label class="chk"><input type="checkbox" data-pt="${esc(p.id)}" ${e && (e.compatiblePointIds || []).includes(p.id) ? 'checked' : ''} /> ${esc(p.id)}（${esc(p.pointName)}）</label>`).join('')}</div></div>
      <div class="actions-inline"><button class="btn primary sm" data-act="port-save">保存（写入草稿）</button><button class="btn secondary sm" data-act="port-cancel">取消</button></div></div>`;
  }

  function renderPortTable(ports) {
    const d = C.detail;
    const dis = C.isReadOnly;
    const rows = ports.map((p) => {
      const cand = (d.dataPoints || []).filter((pt) =>
        (p.compatiblePointIds || []).includes(pt.id) && !(p.boundPointIds || []).includes(pt.id));
      const bound = boundPointsOf(p).map((b) => `<span class="tag-chip bound">${esc(zhPointName(b.pid))}<span class="tech-only"> (<code>${esc(b.pid)}</code>)</span><button class="chip-x" title="移除绑定" data-act="unbind" data-bid="${esc(b.bid)}" ${dis ? 'disabled' : ''}>×</button>
        <button class="chip-x" title="测试读取" data-act="point-read" data-pid="${esc(b.pid)}">测试读取</button></span>`).join('') || '<span class="hint">未绑定</span>';
      return `<tr>
        <td class="tech-only"><code>${esc(p.portId)}</code></td><td>${esc(p.portName)}</td><td class="tech-only"><code>${esc(p.protocolAddress)}</code></td>
        <td>${(p.compatiblePointIds || []).map((x) => `<span class="tag-chip">${esc(zhPointName(x))}</span>`).join('') || '<span class="hint">不限</span>'}</td>
        <td>${bound}</td>
        <td>${cand.length && !dis ? `<select class="select-auto" data-bind-select="${esc(p.portId)}">${cand.map((c) => `<option value="${esc(c.id)}">${esc(zhPointName(c.id))}</option>`).join('')}</select>
          <button class="btn secondary sm" data-act="bind" data-port="${esc(p.portId)}">绑定</button>` : '<span class="hint">—</span>'}</td>
        <td class="nowrap"><button class="btn secondary sm" data-act="port-edit" data-port="${esc(p.portId)}" ${dis ? 'disabled' : ''}>编辑</button>
          <button class="btn danger sm" data-act="port-delete" data-port="${esc(p.portId)}" ${dis ? 'disabled' : ''}>删除</button></td></tr>`;
    }).join('');
    return `<div class="table-wrap"><table class="conn-table"><thead><tr><th class="tech-only">端口标识</th><th>端口名称</th><th class="tech-only">协议地址</th><th>兼容测点</th><th>已绑定测点</th><th>绑定</th><th>操作</th></tr></thead>
      <tbody>${rows || '<tr><td colspan="7" class="empty-cell">暂无端口，请新建端口或通过表格导入。</td></tr>'}</tbody></table></div>`;
  }

  function compat(port, pointId) {
    const d = C.detail;
    const pt = (d.dataPoints || []).find((p) => p.id === pointId);
    if (!pt) return { ok: false, reason: '未知测点' };
    const roleId = (pt.allowedRoles || [])[0];
    if (!(d.assetRoleMappings || []).some((m) => m.roleId === roleId)) {
      return { ok: false, reason: `资产未挂接角色 ${roleId}` };
    }
    if ((pt.allowedAssetClasses || []).length && !pt.allowedAssetClasses.includes(d.assetClass)) {
      return { ok: false, reason: `设备类不匹配：${zhAssetClass(d.assetClass)}` };
    }
    if ((port.compatiblePointIds || []).length && !port.compatiblePointIds.includes(pointId)) {
      return { ok: false, reason: `端口仅兼容 ${port.compatiblePointIds.join('、')}` };
    }
    return { ok: true, reason: '预检通过', roleId };
  }

  function renderWire(ports) {
    const d = C.detail;
    const left = ports.map((p) => `<div class="port-row ${C.selPort === p.portId ? 'selected' : ''}" data-act="sel-port" data-port="${esc(p.portId)}">
      <div><strong>${esc(p.portName)}</strong> <code class="tech-only">${esc(p.portId)}</code><div class="hint tech-only"><code>${esc(p.protocolAddress)}</code></div></div>
      <span class="port-anchor" data-anchor-port="${esc(p.portId)}"></span></div>`).join('') || '<div class="hint">暂无端口</div>';
    const curPort = d.ports.find((p) => p.portId === C.selPort);
    const right = (d.dataPoints || []).map((pt) => {
      const c = curPort ? compat(curPort, pt.id) : { ok: true };
      return `<div class="point-slot-row ${C.selPoint === pt.id ? 'selected' : ''} ${curPort && !c.ok ? 'incompatible' : ''}" data-act="sel-point" data-pid="${esc(pt.id)}">
        <span class="port-anchor" data-anchor-point="${esc(pt.id)}"></span>
        <div style="flex:1"><strong>${esc(pt.pointName)}</strong> <span class="hint">（${esc(pt.engineeringUnit)}）</span><code class="tech-only">${esc(pt.id)}</code>
        <div class="hint">工位：${esc((pt.allowedRoles || []).map(zhRoleName).join('、'))} · 限 ${esc((pt.allowedAssetClasses || []).map(zhAssetClass).join('、') || '任意')}</div></div>
        <button class="btn secondary sm" data-act="point-read" data-pid="${esc(pt.id)}">测试读取</button></div>`;
    }).join('');
    let bar = '';
    if (curPort && C.selPoint) {
      const c = compat(curPort, C.selPoint);
      bar = `<div class="quick-stage-bar ${c.ok ? '' : 'compat-error'}"><span class="badge ${c.ok ? 'ok' : 'danger'}">${esc(c.ok ? '兼容可连线' : c.reason)}</span>
        <span><code>${esc(curPort.portId)}</code> → <code>${esc(C.selPoint)}</code></span>
        <button class="btn primary sm" data-act="wire-stage" ${c.ok && !C.isReadOnly ? '' : 'disabled'}>暂存连线到草稿</button>
        <button class="btn secondary sm" data-act="wire-clear">清空选择</button></div>`;
    } else {
      bar = '<div class="hint wire-tip">先点击左侧设备端口，再点击右侧标准测点；实线=主用资产，灰色虚线=备用资产，琥珀虚线=草稿待发布。</div>';
    }
    return `<div class="wiring-stage"><div class="wiring-columns">
      <div><div class="wiring-col-title">设备端口</div>${left}</div>
      <div class="wire-mid"><div class="wiring-col-title" style="text-align:center">点位绑定</div><svg id="wireSvg" class="wiring-svg"></svg></div>
      <div><div class="wiring-col-title">标准测点</div>${right}</div></div>${bar}</div>`;
  }

  function drawWires() {
    const svg = document.getElementById('wireSvg');
    const d = C.detail;
    if (!svg || !d) return;
    const rect = svg.getBoundingClientRect();
    if (rect.width < 10) return;
    svg.setAttribute('viewBox', `0 0 ${Math.round(rect.width)} ${Math.max(200, Math.round(rect.height))}`);
    const cs = getComputedStyle(document.documentElement);
    const cAct = cs.getPropertyValue('--wire-active').trim();
    const cStd = cs.getPropertyValue('--wire-standby').trim();
    const cDraft = cs.getPropertyValue('--wire-draft').trim();
    const draftIds = new Set(((state.lastDraftView && state.lastDraftView.diff && state.lastDraftView.diff.items) || [])
      .filter((i) => i.section === 'pointBindings' && i.changeType !== 'REMOVED').map((i) => i.itemId));
    const active = !!d.isActiveAsset;
    let out = '';
    (d.bindings || []).forEach((b) => {
      const port = d.ports.find((p) => (b.portId && p.portId === b.portId) || p.protocolAddress === b.protocolAddress);
      if (!port) return;
      const l = document.querySelector(`[data-anchor-port="${CSS.escape(port.portId)}"]`);
      const r = document.querySelector(`[data-anchor-point="${CSS.escape(b.pointId)}"]`);
      if (!l || !r) return;
      const lr = l.getBoundingClientRect();
      const rr = r.getBoundingClientRect();
      const x1 = 4; const x2 = rect.width - 4;
      const y1 = lr.top + lr.height / 2 - rect.top;
      const y2 = rr.top + rr.height / 2 - rect.top;
      const isDraft = draftIds.has(b.id);
      const color = isDraft ? cDraft : (active ? cAct : cStd);
      const dash = isDraft || !active ? 'stroke-dasharray="5,4"' : '';
      const mx = (x1 + x2) / 2;
      out += `<g><path d="M ${x1} ${y1} C ${mx} ${y1}, ${mx} ${y2}, ${x2} ${y2}" fill="none" stroke="${color}" stroke-width="2.4" ${dash} />
        <text x="${mx}" y="${(y1 + y2) / 2 - 5}" text-anchor="middle" font-size="10" fill="${color}">${esc(b.id)}</text></g>`;
    });
    svg.innerHTML = out;
  }

  function renderStats() {
    const d = C.detail;
    const card = (l, v, hint) => `<div class="kpi-card"><div class="kpi-label">${l}</div><div class="kpi-val">${v}</div>${hint ? `<div class="hint">${hint}</div>` : ''}</div>`;
    return `<div class="tab-toolbar"><span class="fw">统计</span><button class="btn secondary" data-act="stats-refresh">刷新</button></div>
      <div class="grid-4">
        ${card('健康', d.status === 'STALE' ? '否' : '是', '非断流即视为健康')}
        ${card('状态', esc(zhConnStatus(d.status)), '由最近入账样本推导')}
        ${card('最近样本时间', `<span class="kpi-val-sm">${esc(fmtTime(d.lastSampleAt))}</span>`)}
        ${card('累计入账样本数', d.sampleCount ?? 0, '统计范围：账本最近 500 条参数记录')}
        ${card('断流次数', d.staleGapCount ?? 0, `相邻样本间隔超过 ${d.staleThresholdMs ?? 15000} 毫秒计一次`)}
        ${card('数据来源', esc(zhDataOrigin(d.dataOrigin)), esc(zhAuthority(d.authorityStatus)))}
      </div>
      <div class="hint">本项目不连接真实设备，样本来自模拟器；统计不包含写入类指标（不回写设备）。</div>`;
  }

  function renderUsage() {
    const u = C.usage;
    const seg = `<div class="seg"><button class="seg-btn ${C.usageView === 'table' ? 'active' : ''}" data-act="usage-view" data-v="table">表格</button><button class="seg-btn ${C.usageView === 'graph' ? 'active' : ''}" data-act="usage-view" data-v="graph">图</button></div>`;
    const head = `<div class="tab-toolbar"><span class="fw">${esc(C.name)} 的引用关系</span>${seg}</div>`;
    if (C.usageView === 'table') {
      const rows = u.rows.map((r) => `<tr><td>${esc(r.relationship)}</td><td>${esc(r.name)}</td><td>${esc(r.type)}</td></tr>`).join('');
      return `${head}<div class="table-wrap"><table class="conn-table"><thead><tr><th>关系</th><th>名称</th><th>类型</th></tr></thead>
        <tbody>${rows || '<tr><td colspan="3" class="empty-cell">暂无关联对象</td></tr>'}</tbody></table></div>`;
    }
    const others = u.graph.nodes.filter((n) => n.id !== 'center');
    const colors = { 制造角色: '#00988a', 点位绑定: '#0d7497', 标准测点: '#21ade0', 边缘预处理规则: '#efb100', 'UNS 主题契约': '#9b7bd8' };
    const ROW = 40;
    const W = 900;
    const H = Math.max(200, others.length * ROW + 30);
    const cx = 110;
    const cy = H / 2;
    const short = (s, n) => (s.length > n ? `${s.slice(0, n - 1)}…` : s);
    const lines = others.map((n, i) => {
      const yy = 24 + i * ROW;
      const col = colors[n.type] || '#758695';
      const e = u.graph.edges.find((x) => x.to === n.id);
      const text = `${e ? e.label : ''} · ${n.type}：${short(n.label, 52)}`;
      return `<path d="M ${cx + 60} ${cy} C 260 ${cy}, 260 ${yy}, 330 ${yy}" fill="none" stroke="${col}" stroke-width="1.6" />
        <rect x="330" y="${yy - 14}" width="560" height="28" rx="6" fill="none" stroke="${col}" />
        <text x="342" y="${yy + 4}" font-size="11" fill="currentColor">${esc(text)}</text>`;
    }).join('');
    return `${head}<div class="usage-graph"><svg viewBox="0 0 ${W} ${H}" width="100%" style="max-width:${W}px;color:var(--text)">
      <rect x="${cx - 60}" y="${cy - 18}" width="120" height="36" rx="8" fill="var(--primary)" />
      <text x="${cx}" y="${cy + 4}" text-anchor="middle" font-size="12" fill="#fff">${esc(short(C.name, 14))}</text>${lines}</svg></div>`;
  }

  // ---------- 事件处理 ----------
  function reportMessage(err) { return err && err.message ? err.message : String(err); }

  async function stage(url, method, body, okMsg) {
    try {
      await apiJson(url, {
        method,
        headers: { 'Content-Type': 'application/json' },
        body: body === undefined ? undefined : JSON.stringify(body),
      });
      showToast(okMsg);
      await loadConfig();
      await refresh();
      return true;
    } catch (err) {
      showToast(reportMessage(err), true);
      return false;
    }
  }

  async function deleteConnection(name) {
    const resp = await fetch(`/api/v1/config/draft/connections/${encodeURIComponent(name)}`, { method: 'DELETE' });
    const body = await resp.json();
    if (resp.ok) return { ok: true };
    const issues = (body.report && body.report.issues) || [];
    return {
      ok: false,
      blocked: resp.status === 409,
      message: issues[0] ? issues[0].message : (body.detail || '删除失败'),
      dependents: issues[0] && issues[0].context ? issues[0].context.dependents : [],
    };
  }

  function bind(el) {
    if (!el.dataset.clickBound) {
      el.addEventListener('click', onClick);
      el.dataset.clickBound = '1';
    }
    const search = el.querySelector('#connSearch');
    if (search) search.addEventListener('input', (e) => { C.search = e.target.value; C.page = 1; render(); const s = root().querySelector('#connSearch'); s.focus(); s.setSelectionRange(s.value.length, s.value.length); });
    const tagSel = el.querySelector('#connTagFilter');
    if (tagSel) tagSel.addEventListener('change', (e) => { C.tagFilter = e.target.value; C.page = 1; render(); });
    const psearch = el.querySelector('#portSearch');
    if (psearch) psearch.addEventListener('input', (e) => { C.portSearch = e.target.value; render(); const s = root().querySelector('#portSearch'); s.focus(); s.setSelectionRange(s.value.length, s.value.length); });
    const form = el.querySelector('#connForm');
    if (form) {
      form.addEventListener('submit', onSaveOverview);
      form.addEventListener('input', () => {
        const s = collectSettings(form, C.detail.protocol);
        const uri = form.querySelector('#connUri');
        if (uri) uri.value = computeUri(C.detail.protocol, s);
      });
      form.addEventListener('change', (e) => {
        if (e.target.type === 'checkbox') {
          const t = e.target.parentElement.querySelector('.switch-text');
          if (t) t.textContent = e.target.checked ? '开' : '关';
        }
      });
    }
    // 向导
    const mode = el.querySelectorAll('input[name="wizAssetMode"]');
    mode.forEach((r) => r.addEventListener('change', (e) => { captureWiz1(); C.wiz.assetMode = e.target.value; render(); }));
    const proto = el.querySelector('#wizProtocol');
    if (proto) {
      proto.addEventListener('change', (e) => {
        C.wiz.protocol = e.target.value;
        const spec = protocolSpec(C.wiz.protocol);
        C.wiz.settings = spec ? Object.fromEntries(spec.fields.map((f) => [f.key, f.default])) : {};
        render();
      });
    }
    const wf = el.querySelector('#wizFields');
    if (wf) wf.addEventListener('change', (e) => {
      if (e.target.type === 'checkbox') {
        const t = e.target.parentElement.querySelector('.switch-text');
        if (t) t.textContent = e.target.checked ? '开' : '关';
      }
    });
  }

  function captureWiz1() {
    const q = (id) => document.getElementById(id);
    if (!q('wizName')) return;
    const w = C.wiz;
    w.name = q('wizName').value;
    w.description = q('wizDesc').value;
    w.groupAs = q('wizGroup').value;
    w.tags = q('wizTags').value;
    w.roleId = q('wizRole').value;
    if (q('wizAssetId')) w.assetId = q('wizAssetId').value;
    if (q('wizSerial')) {
      w.newAsset = {
        assetSerialNumber: q('wizSerial').value,
        assetClass: q('wizClass').value,
        calibrationStatus: q('wizCalib').value,
      };
    }
  }

  async function onSaveOverview(e) {
    e.preventDefault();
    const d = C.detail;
    const f = e.target;
    const fd = new FormData(f);
    const name = String(fd.get('name') || '').trim();
    const body = {
      originalName: d.name,
      name,
      description: fd.get('description'),
      groupAs: fd.get('groupAs'),
      tags: String(fd.get('tags') || '').split(/[,，]/).map((s) => s.trim()).filter(Boolean),
      protocol: d.protocol,
      settings: collectSettings(f, d.protocol),
    };
    if (await stage('/api/v1/config/draft/connections', 'POST', body, '连接已保存到草稿，发布后生效')) {
      C.name = name;
      await loadDetail();
      render();
    }
  }

  async function onClick(e) {
    const t = e.target.closest('[data-act]');
    if (!t) return;
    const act = t.dataset.act;
    if (act !== 'toggle-actions') {
      const m = document.getElementById('connActionsMenu');
      if (m) m.classList.add('hidden');
    }
    const q = (id) => document.getElementById(id);
    switch (act) {
      case 'dismiss-impact': C.impact = null; render(); break;
      case 'open': C.name = t.dataset.name; C.view = 'detail'; C.detailTab = 'overview'; C.selPort = null; C.selPoint = null; await loadDetail(); render(); break;
      case 'back': C.view = 'list'; C.impact = null; render(); break;
      case 'new': C.view = 'wizard'; C.wizStep = 1; C.wiz = newWiz(); render(); break;
      case 'sort': C.sortAsc = !C.sortAsc; render(); break;
      case 'page': C.page = Number(t.dataset.page); render(); break;
      case 'row-check': t.checked ? C.selected.add(t.dataset.name) : C.selected.delete(t.dataset.name); render(); break;
      case 'check-all': {
        const rows = [...root().querySelectorAll('[data-act="row-check"]:not([disabled])')];
        rows.forEach((r) => (t.checked ? C.selected.add(r.dataset.name) : C.selected.delete(r.dataset.name)));
        render();
        break;
      }
      case 'toggle-actions': q('connActionsMenu').classList.toggle('hidden'); break;
      case 'bulk-delete': {
        const names = [...C.selected];
        if (!names.length || !window.confirm(`确认将所选 ${names.length} 条连接写入草稿删除？`)) break;
        let blocked = null;
        for (const n of names) {
          const r = await deleteConnection(n);
          if (r.ok) C.selected.delete(n);
          else if (!blocked) blocked = { name: n, ...r };
        }
        C.impact = blocked ? { message: `连接「${blocked.name}」${blocked.message}`, dependents: blocked.dependents } : null;
        await loadConfig();
        await refresh();
        showToast(blocked ? '部分连接因被引用无法删除' : '已将所选连接写入草稿删除', !!blocked);
        break;
      }
      case 'delete-one': {
        if (!window.confirm(`确认将连接「${C.name}」写入草稿删除？`)) break;
        const r = await deleteConnection(C.name);
        if (r.ok) {
          showToast('已写入草稿删除，发布后生效');
          C.view = 'list';
          await loadConfig();
          await refresh();
        } else {
          C.impact = { message: r.message, dependents: r.dependents };
          showToast(r.blocked ? '连接被引用，无法删除' : r.message, true);
          render();
        }
        break;
      }
      case 'tab': C.detailTab = t.dataset.tab; render(); break;
      case 'reset-form': render(); break;
      case 'activate-role':
        await stage('/api/v1/config/draft/role-mapping', 'POST', { roleId: t.dataset.role, assetId: C.detail.assetId, active: true }, '已暂存主备切换，发布后生效');
        break;
      // 向导
      case 'wiz-cancel': C.view = 'list'; render(); break;
      case 'wiz-prev': C.wizStep = 1; render(); break;
      case 'wiz-next': {
        captureWiz1();
        if (!C.wiz.name.trim()) { q('wizNameErr').classList.remove('hidden'); break; }
        if (C.wiz.assetMode === 'existing' && !C.wiz.assetId) { showToast('请选择物理资产，或改为新建物理资产', true); break; }
        if (C.wiz.assetMode === 'new' && !C.wiz.newAsset.assetSerialNumber.trim()) { showToast('新建物理资产必须填写设备序列号', true); break; }
        C.wizStep = 2; render();
        break;
      }
      case 'wiz-create': {
        const w = C.wiz;
        const settings = collectSettings(q('wizFields'), w.protocol);
        const body = {
          name: w.name.trim(),
          description: w.description,
          groupAs: w.groupAs,
          tags: String(w.tags || '').split(/[,，]/).map((s) => s.trim()).filter(Boolean),
          protocol: w.protocol,
          settings,
          roleId: w.roleId || undefined,
        };
        if (w.assetMode === 'existing') body.assetId = w.assetId;
        else body.newAsset = { ...w.newAsset, assetSerialNumber: w.newAsset.assetSerialNumber.trim() };
        if (await stage('/api/v1/config/draft/connections', 'POST', body, '连接已创建并写入草稿，发布后生效')) {
          C.name = body.name; C.view = 'detail'; C.detailTab = 'overview';
          await loadDetail(); render();
        }
        break;
      }
      // 输入端口
      case 'inputs-view': C.inputsView = t.dataset.v; render(); break;
      case 'port-new': C.editingPort = null; C.showPortForm = true; render(); break;
      case 'port-edit': C.editingPort = C.detail.ports.find((p) => p.portId === t.dataset.port); C.showPortForm = true; render(); break;
      case 'port-cancel': C.showPortForm = false; C.editingPort = null; render(); break;
      case 'port-save': {
        const compatIds = [...root().querySelectorAll('[data-pt]:checked')].map((x) => x.dataset.pt);
        const ok = await stage('/api/v1/config/draft/ports', 'POST', {
          action: 'upsert',
          assetId: C.detail.assetId,
          port: { portId: q('pfId').value.trim(), portName: q('pfName').value.trim(), protocolAddress: q('pfAddr').value.trim(), compatiblePointIds: compatIds },
        }, '端口已写入草稿');
        if (ok) { C.showPortForm = false; C.editingPort = null; render(); }
        break;
      }
      case 'port-delete':
        if (window.confirm(`确认将端口「${t.dataset.port}」写入草稿删除？`)) {
          await stage('/api/v1/config/draft/ports', 'POST', { action: 'delete', assetId: C.detail.assetId, portId: t.dataset.port }, '端口删除已写入草稿');
        }
        break;
      case 'csv-open': C.showCsv = true; render(); break;
      case 'csv-close': C.showCsv = false; render(); break;
      case 'csv-import':
        if (await stage('/api/v1/config/draft/ports/csv', 'POST', { assetId: C.detail.assetId, csvText: q('portCsv').value }, 'CSV 端口已写入草稿')) {
          C.showCsv = false; render();
        }
        break;
      case 'bind': {
        const sel = root().querySelector(`[data-bind-select="${CSS.escape(t.dataset.port)}"]`);
        const port = C.detail.ports.find((p) => p.portId === t.dataset.port);
        if (sel && port) await stageBinding(port, sel.value);
        break;
      }
      case 'unbind':
        await stage(`/api/v1/config/draft/bindings/${encodeURIComponent(t.dataset.bid)}`, 'DELETE', undefined, '绑定移除已写入草稿');
        break;
      case 'point-read': {
        try {
          const res = await apiJson(`/api/v1/config/test-read/point/${encodeURIComponent(t.dataset.pid)}`, { method: 'POST' });
          const box = q('pointReadBox');
          if (box) {
            const valStr = res.value === undefined || res.value === null ? '空（暂无记录）' : `${res.value} ${res.engineeringUnit || ''}`;
            box.innerHTML = `
              <div><strong>测点：</strong>${esc(zhPointName(t.dataset.pid))} · <strong>最新值：</strong>${esc(valStr)} · <strong>耗时：</strong>${res.executionTimeMs} 毫秒</div>
              ${renderTechDetails('查看原始读取报文（JSON）', `<pre class="code-box">${esc(JSON.stringify(res, null, 2))}</pre>`)}`;
          }
          showToast(`测点 ${zhPointName(t.dataset.pid)} 读取：${res.status === 'SUCCESS' ? '成功' : res.status === 'EMPTY' ? '空（暂无样本）' : '失败'}（${res.executionTimeMs} 毫秒）`, res.status === 'FAILED');
        } catch (err) { showToast(reportMessage(err), true); }
        break;
      }
      case 'sel-port': C.selPort = t.dataset.port; render(); break;
      case 'sel-point': if (!e.target.closest('[data-act="point-read"]')) { C.selPoint = t.dataset.pid; render(); } break;
      case 'wire-clear': C.selPort = null; C.selPoint = null; render(); break;
      case 'wire-stage': {
        const port = C.detail.ports.find((p) => p.portId === C.selPort);
        if (port && C.selPoint && (await stageBinding(port, C.selPoint))) { C.selPort = null; C.selPoint = null; render(); }
        break;
      }
      case 'stats-refresh': await refresh(); showToast('统计已刷新'); break;
      case 'usage-view': C.usageView = t.dataset.v; render(); break;
      default: break;
    }
  }

  async function stageBinding(port, pointId) {
    const d = C.detail;
    const c = compat(port, pointId);
    if (!c.ok) { showToast(c.reason, true); return false; }
    const existing = (d.bindings || []).find((b) => b.pointId === pointId);
    const short = d.assetId.replace(/^asset-/, '');
    const body = {
      id: existing ? existing.id : `pb-${(state.lastConfig || {}).environment || 'env'}-${short}-${pointId.replace(/^pt-/, '')}`,
      revision: 'rev-001',
      pointId,
      assetId: d.assetId,
      portId: port.portId,
      roleId: c.roleId,
      protocol: d.bindingProtocol,
      protocolAddress: port.protocolAddress,
    };
    return stage('/api/v1/config/draft/bindings', 'POST', body, '连线已通过校验并写入草稿');
  }

  // ---------- 对外接口 ----------
  window.Conn = {
    onShow() { refresh(); },
    onConfigChanged() {
      if (!visible() || C.view === 'wizard') return;
      const ae = document.activeElement;
      if (ae && root().contains(ae) && /INPUT|TEXTAREA|SELECT/.test(ae.tagName)) return;
      refresh();
    },
    reset() { C.view = 'list'; C.name = null; C.detail = null; C.selected.clear(); C.impact = null; C.catalog = null; },
  };
})();
