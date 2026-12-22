/* 上游标准与门禁治理面逻辑（同款 HighByte 视觉骨架 · 多视图单据 / 图谱 / 两层门禁） */

(function () {
  const REL_POS_STORAGE_KEY = 'cdm_uns_rel_node_pos_v1';

  function loadSavedNodePositions() {
    try {
      const raw = localStorage.getItem(REL_POS_STORAGE_KEY);
      if (!raw) return {};
      const parsed = JSON.parse(raw);
      return parsed && typeof parsed === 'object' ? parsed : {};
    } catch (_) {
      return {};
    }
  }

  function saveNodePositions(posMap) {
    try {
      localStorage.setItem(REL_POS_STORAGE_KEY, JSON.stringify(posMap || {}));
    } catch (_) {
      // 忽略无存储权限环境的写入失败
    }
  }

  const gs = {
    modelsData: null,
    govData: null,
    domainFilter: '',
    docSearch: '',
    relMode: 'graph',
    relLabelsAll: false,
    selectedRelKind: 'ProcessParameterRecord',
    nodePositions: loadSavedNodePositions(),
    drawer: null, // { mode: 'object', kind, tab } | { mode: 'rule', ruleId, returnKind }
    lookupSearch: '',
    policyTab: 'hard',
    projFormat: 'graph_json',
    projData: null,
    mcpTools: [],
    mcpSelectedTool: 'cdm_list_standard_documents',
    mcpArgsText: '{}',
    mcpResult: null,
    fdlData: null,
    fdlDecisionParent: '',
  };

  let relNodeClickTimer = null;
  let relDragState = null;
  let suppressNodeClickUntil = 0;

  function el(id) { return document.getElementById(id); }

  function hideRuleTooltip() {
    const tip = el('govRuleTooltip');
    if (tip) {
      tip.className = 'rule-tooltip hidden';
    }
  }

  function showRuleTooltip(rule, evt) {
    const tip = el('govRuleTooltip');
    if (!tip || !rule) return;
    const isPlanned = rule.implementationStatus !== 'enforced';
    const statusText = rule.statusLabelZh || (isPlanned ? '后续规划' : '已生效');
    tip.className = `rule-tooltip ${isPlanned ? 'planned' : ''}`;
    tip.innerHTML = `
      <div class="rule-tooltip-head">
        <span>${escapeHtml(rule.labelZh)}</span>
        <span class="badge ${isPlanned ? 'planned' : 'warn'}">${escapeHtml(statusText)}</span>
      </div>
      <div>${escapeHtml(rule.briefSummary || rule.triggerWhenZh || rule.conditionSummary)}</div>
      <div class="rule-tooltip-hint">双击规则连线或标签，查看业务说明与现场处理方式</div>
    `;
    const pad = 14;
    const rectW = 320;
    const rectH = 120;
    const left = Math.min(window.innerWidth - rectW - 12, evt.clientX + pad);
    const top = Math.min(window.innerHeight - rectH - 12, evt.clientY + pad);
    tip.style.left = `${Math.max(12, left)}px`;
    tip.style.top = `${Math.max(12, top)}px`;
  }

  function openObjectDrawer(kind, tab = 'fields') {
    hideRuleTooltip();
    gs.drawer = { mode: 'object', kind, tab };
    renderDrawer();
  }

  function openRuleDrawer(ruleId, returnKind = null) {
    hideRuleTooltip();
    gs.drawer = { mode: 'rule', ruleId, returnKind };
    renderDrawer();
  }

  function closeDrawer() {
    hideRuleTooltip();
    gs.drawer = null;
    renderDrawer();
  }

  function renderDrawer() {
    const backdrop = el('govDrawerBackdrop');
    const panel = el('govSideDrawer');
    if (!backdrop || !panel) return;
    if (!gs.drawer || !gs.modelsData) {
      backdrop.classList.add('hidden');
      panel.classList.add('hidden');
      panel.setAttribute('aria-hidden', 'true');
      panel.innerHTML = '';
      return;
    }

    const objects = gs.modelsData.objects || [];
    const graph = gs.modelsData.relationGraph || { ruleEdges: [], nodes: [] };
    const ruleEdges = graph.ruleEdges || [];
    const objByKind = {};
    objects.forEach((o) => { objByKind[o.kind] = o; });

    if (gs.drawer.mode === 'object') {
      const obj = objByKind[gs.drawer.kind];
      if (!obj) {
        closeDrawer();
        return;
      }
      const tab = gs.drawer.tab || 'fields';
      const relations = (gs.modelsData.canonicalRelations || []).filter((r) =>
        (r.approvedEndpointPairs || []).some(
          (p) => p.sourceKind === obj.kind || p.targetKind === obj.kind
        )
      );
      const relatedRules = ruleEdges.filter(
        (r) => r.sourceKind === obj.kind || r.targetKind === obj.kind
      );
      const actionSpec = obj.actionSpec || {
        mode: 'upstream_readonly',
        summary: '上游标准同步只读，无本地写动作。',
        businessSummaryZh: '该单据由上游系统统一制定并同步下发，现场只能查看与引用，不能修改内容。',
        actions: [],
      };
      const eng = isEngineeringView();

      let bodyHtml = '';
      if (tab === 'fields') {
        const rows = (obj.fields || [])
          .map(
            (f) => `
          <tr>
            <td class="fw">${escapeHtml(f.labelZh)}</td>
            <td class="tech-only"><code>${escapeHtml(f.name)}</code></td>
            <td class="tech-only">${escapeHtml(f.typeLabel)}</td>
            <td>${f.required ? '<span class="badge ok">必填</span>' : '<span class="badge muted">可选</span>'}</td>
            <td>${escapeHtml(f.description)}</td>
          </tr>`
          )
          .join('');
        bodyHtml = `
          <div class="hint" style="margin-bottom:10px;">
            除下表核心业务栏目外，每张单据均会自动补充单据编号、版本、数据来源（模拟或生产）、确权状态与登记时间。
          </div>
          <div class="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>业务栏目</th>
                  <th class="tech-only">规范字段名</th>
                  <th class="tech-only">类型</th>
                  <th>是否必填</th>
                  <th>业务说明</th>
                </tr>
              </thead>
              <tbody>${rows || '<tr><td colspan="5" class="empty-cell">仅包含系统自动记录的通用单据信息。</td></tr>'}</tbody>
            </table>
          </div>
          ${renderTechDetails(
            '查看技术细节：通用元数据字段与契约源文件',
            `<div><strong>通用继承字段：</strong><code>id</code>、<code>revision</code>、<code>dataOrigin</code>、<code>authorityStatus</code> 及三类时间戳。</div>
             <div style="margin-top:6px;"><strong>Schema 源文件：</strong><code>${escapeHtml(obj.schemaFile || '-')}</code></div>`
          )}`;
      } else if (tab === 'sample') {
        const bizRows = obj.businessSampleRows || [];
        const kvRowsHtml = bizRows.length
          ? bizRows
              .map(
                (row) => `
              <div class="biz-kv-row">
                <div class="biz-kv-label">${escapeHtml(row.label)}</div>
                <div class="biz-kv-val">${escapeHtml(row.value)}</div>
              </div>`
              )
              .join('')
          : '<div class="hint" style="padding:12px;">当前单据暂无中文业务单据样例。</div>';
        bodyHtml = `
          <div class="hint" style="margin-bottom:8px;">以下为现场人员日常看到的中文业务单据内容示例（非真实生产工单）：</div>
          <div class="biz-kv-card">${kvRowsHtml}</div>
          ${renderTechDetails(
            '查看技术细节：原始 JSON 报文与契约文件',
            `<div style="margin-bottom:8px;"><strong>契约源文件：</strong><code>${escapeHtml(obj.schemaFile || '-')}</code></div>
             <pre class="code-box">${escapeHtml(JSON.stringify(obj.sampleRecord || {}, null, 2))}</pre>`
          )}`;
      } else if (tab === 'relations') {
        const relRows = relations
          .map((r) => {
            const pairBtns = (r.approvedEndpointPairs || [])
              .map((p) => {
                const sLabel = eng ? `${zhObjectKind(p.sourceKind)} (${p.sourceKind})` : zhObjectKind(p.sourceKind);
                const tLabel = eng ? `${zhObjectKind(p.targetKind)} (${p.targetKind})` : zhObjectKind(p.targetKind);
                const sBtn = `<span class="name-link drawer-obj-jump" data-kind="${escapeHtml(p.sourceKind)}">${escapeHtml(sLabel)}</span>`;
                const tBtn = `<span class="name-link drawer-obj-jump" data-kind="${escapeHtml(p.targetKind)}">${escapeHtml(tLabel)}</span>`;
                return `${sBtn} → ${tBtn}`;
              })
              .join('；');
            return `
              <tr>
                <td>${escapeHtml(r.description)}</td>
                <td>${pairBtns}</td>
                <td><span class="badge ${r.writeStatus === 'approved' ? 'ok' : 'warn'}">${escapeHtml(zhWriteStatus(r.writeStatus))}</span></td>
                <td class="tech-only"><code>${escapeHtml(r.relationFamily)}</code></td>
              </tr>`;
          })
          .join('');

        const topicCategories = [];
        (obj.relatedTopics || []).forEach((t) => {
          const ns = t.includes('/telemetry/') ? 'telemetry' : (t.includes('/engineering/') ? 'engineering' : 'business');
          const label = zhUnsNamespace(ns);
          if (!topicCategories.includes(label)) topicCategories.push(label);
        });
        const nsChips = topicCategories.map((c) => `<span class="tag-chip">${escapeHtml(c)}</span>`).join(' ');
        const rawTopicChips = (obj.relatedTopics || [])
          .map((t) => `<span class="tag-chip"><code>${escapeHtml(t)}</code></span>`)
          .join(' ');
        bodyHtml = `
          <h4 class="subhead" style="margin-top:0;">参与的消息分类</h4>
          <div style="margin-bottom:14px;">${nsChips || '<span class="hint">仅作为静态基准参照，不直接外发实时消息</span>'}</div>
          <h4 class="subhead">关联的业务单据与台账连接（${relations.length} 条 · 点击单据名称可跳转）</h4>
          <div class="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>业务关联说明</th>
                  <th>关联方向</th>
                  <th>启用状态</th>
                  <th class="tech-only">关系族编码</th>
                </tr>
              </thead>
              <tbody>${relRows || '<tr><td colspan="4" class="empty-cell">暂无直接关联单据。</td></tr>'}</tbody>
            </table>
          </div>
          ${renderTechDetails(
            '查看技术细节：UNS 消息主题路径',
            `<div>${rawTopicChips || '<span class="hint">暂无关联主题</span>'}</div>`
          )}`;
      } else {
        const acts = actionSpec.actions || [];
        const modeBadge = actionSpec.mode === 'controlled_local'
          ? `<span class="badge ok">含 ${acts.length} 项受控业务动作</span>`
          : '<span class="badge muted">上游同步只读（现场不可改写）</span>';
        const actionsHtml = acts.length
          ? acts.map((a) => {
              const title = a.businessActionName || a.actionName;
              const triggerText = a.businessTriggerZh || a.triggerType;
              const actorsText = (a.allowedActors || []).map((x) => zhPublisherName(x)).join(' / ');
              const entryText = a.businessEntryZh || a.endpointOrTopic;
              const gateList = a.businessGatesZh || a.submissionGates || [];
              const outcomeText = a.businessOutcomeZh || a.stateTransition;
              return `
                <div class="action-card">
                  <div class="action-card-head">
                    <strong>${escapeHtml(title)}</strong>
                    <code class="tech-only">${escapeHtml(a.actionId)}</code>
                  </div>
                  <div class="hint">触发方式：${escapeHtml(triggerText)} · 经办角色：${escapeHtml(actorsText)}</div>
                  <div style="margin-top:6px;"><strong>操作入口：</strong>${escapeHtml(entryText)}</div>
                  <div style="margin-top:6px;"><strong>系统卡控条件：</strong>
                    <ul style="margin:4px 0 0 18px;padding:0;">
                      ${gateList.map((g) => `<li>${escapeHtml(g)}</li>`).join('')}
                    </ul>
                  </div>
                  <div style="margin-top:6px;"><strong>处理后单据变化：</strong>${escapeHtml(outcomeText)}</div>
                  ${renderTechDetails(
                    '查看技术细节：接口路由、动作编码与状态迁移',
                    `<div><strong>动作编码：</strong><code>${escapeHtml(a.actionId)}</code></div>
                     <div style="margin-top:4px;"><strong>接口/主题：</strong><code>${escapeHtml(a.endpointOrTopic)}</code></div>
                     <div style="margin-top:4px;"><strong>状态迁移：</strong>${escapeHtml(a.stateTransition)}</div>
                     <div style="margin-top:4px;"><strong>程序校验门禁：</strong>${escapeHtml((a.submissionGates || []).join('；'))}</div>`
                  )}
                </div>`;
            }).join('')
          : `<div class="kv-box">${escapeHtml(actionSpec.businessSummaryZh || actionSpec.summary)}</div>`;

        const rulesHtml = relatedRules.length
          ? relatedRules.map((r) => {
            const isPlanned = r.implementationStatus !== 'enforced';
            const statusText = r.statusLabelZh || (isPlanned ? '后续规划' : '已生效');
            return `
              <div class="rule-mini-row drawer-rule-jump" data-rule-id="${escapeHtml(r.ruleId)}">
                <div>
                  <div class="fw">${escapeHtml(r.businessTitle || r.labelZh)} <code class="tech-only" style="margin-left:6px;">${escapeHtml(r.ruleId)}</code></div>
                  <div class="hint" style="margin-top:3px;">${escapeHtml(zhObjectKind(r.sourceKind))} → ${escapeHtml(zhObjectKind(r.targetKind))} · ${escapeHtml(r.briefSummary || r.triggerWhenZh || r.conditionSummary)}</div>
                </div>
                <span class="badge ${isPlanned ? 'planned' : 'warn'}">${escapeHtml(statusText)}</span>
              </div>`;
          }).join('')
          : '<div class="hint">当前单据暂未直接挂载跨单据业务规则。</div>';

        bodyHtml = `
          <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:8px;">
            <h4 class="subhead" style="margin:0;">受控现场操作与卡控条件</h4>
            ${modeBadge}
          </div>
          <div class="hint" style="margin-bottom:10px;">${escapeHtml(actionSpec.businessSummaryZh || actionSpec.summary)}</div>
          ${actionsHtml}
          <h4 class="subhead" style="margin-top:16px;">关联的跨单据卡控规则（${relatedRules.length} 条 · 点击查看三段说明）</h4>
          ${rulesHtml}
        `;
      }

      panel.innerHTML = `
        <div class="drawer-head">
          <div>
            <div class="drawer-title">
              <span>${escapeHtml(obj.displayName)}</span>
              <code class="tech-only">${escapeHtml(obj.kind)}</code>
              <span class="badge info">${escapeHtml(obj.domainLabel)}</span>
            </div>
            <div class="hint" style="margin-top:4px;">${escapeHtml(obj.businessSummary)} · 主责归属：${escapeHtml(obj.authoritySource)}</div>
          </div>
          <button id="btnCloseGovDrawer" type="button" class="btn secondary sm">关闭 ×</button>
        </div>
        <div class="drawer-tabs">
          <button type="button" class="page-tab ${tab === 'fields' ? 'active' : ''}" data-dtab="fields">业务字段</button>
          <button type="button" class="page-tab ${tab === 'sample' ? 'active' : ''}" data-dtab="sample">数据样例</button>
          <button type="button" class="page-tab ${tab === 'relations' ? 'active' : ''}" data-dtab="relations">关联与路由</button>
          <button type="button" class="page-tab ${tab === 'rules_actions' ? 'active' : ''}" data-dtab="rules_actions">规则与受控动作</button>
        </div>
        <div class="drawer-body">${bodyHtml}</div>
      `;
    } else {
      const rule = ruleEdges.find((r) => r.ruleId === gs.drawer.ruleId) || ruleEdges[0];
      if (!rule) {
        closeDrawer();
        return;
      }
      const isPlanned = rule.implementationStatus !== 'enforced';
      const statusText = rule.statusLabelZh || (isPlanned ? '后续规划' : '已生效');
      const srcObj = objByKind[rule.sourceKind];
      const tgtObj = objByKind[rule.targetKind];
      const returnObj = gs.drawer.returnKind ? objByKind[gs.drawer.returnKind] : null;
      const relatedActions = []
        .concat((srcObj && srcObj.actionSpec && srcObj.actionSpec.actions) || [])
        .concat((tgtObj && tgtObj.actionSpec && tgtObj.actionSpec.actions) || []);

      const actCards = relatedActions.length
        ? relatedActions.map((a) => `
          <div class="action-card">
            <div class="action-card-head">
              <strong>${escapeHtml(a.businessActionName || a.actionName)}</strong>
              <code class="tech-only">${escapeHtml(a.actionId)}</code>
            </div>
            <div class="hint">操作入口：${escapeHtml(a.businessEntryZh || a.endpointOrTopic)}</div>
            <div style="margin-top:4px;">${escapeHtml(a.businessOutcomeZh || a.stateTransition)}</div>
            ${renderTechDetails(
              '查看技术细节：接口路径与状态流转',
              `<div><strong>入口：</strong><code>${escapeHtml(a.endpointOrTopic)}</code></div>
               <div style="margin-top:4px;"><strong>状态迁移：</strong>${escapeHtml(a.stateTransition)}</div>`
            )}
          </div>`).join('')
        : '<div class="hint">关联单据当前无本地受控写入动作。</div>';

      panel.innerHTML = `
        <div class="drawer-head">
          <div>
            ${returnObj ? `<div style="margin-bottom:6px;"><a id="btnDrawerBackToObj" class="name-link">← 返回 ${escapeHtml(returnObj.displayName)}</a></div>` : ''}
            <div class="drawer-title">
              <span>${escapeHtml(rule.businessTitle || rule.ruleName)}</span>
              <code class="tech-only">${escapeHtml(rule.ruleId)}</code>
              <span class="badge ${isPlanned ? 'planned' : 'warn'}">${escapeHtml(statusText)}</span>
            </div>
            <div class="hint" style="margin-top:6px;">
              关联单据：
              <span class="name-link drawer-obj-jump" data-kind="${escapeHtml(rule.sourceKind)}">${escapeHtml(srcObj ? srcObj.displayName : zhObjectKind(rule.sourceKind))}</span>
              →
              <span class="name-link drawer-obj-jump" data-kind="${escapeHtml(rule.targetKind)}">${escapeHtml(tgtObj ? tgtObj.displayName : zhObjectKind(rule.targetKind))}</span>
            </div>
          </div>
          <button id="btnCloseGovDrawer" type="button" class="btn secondary sm">关闭 ×</button>
        </div>
        <div class="drawer-body">
          <div class="rule-3step">
            <div class="rule-step-box">
              <div class="rule-step-title">① 什么时候触发</div>
              <div>${escapeHtml(rule.triggerWhenZh || rule.conditionSummary)}</div>
            </div>
            <div class="rule-step-box">
              <div class="rule-step-title">② 系统会做什么</div>
              <div>${escapeHtml(rule.systemActionZh || rule.actionSummary)}</div>
            </div>
            <div class="rule-step-box">
              <div class="rule-step-title">③ 现场怎么处理</div>
              <div>${escapeHtml(rule.siteHandlingZh || rule.exampleScenarioZh || rule.exampleScenario)}</div>
            </div>
          </div>
          ${rule.exampleScenarioZh ? `<div class="kv-box" style="margin-top:10px;"><strong>典型现场场景：</strong>${escapeHtml(rule.exampleScenarioZh)}</div>` : ''}
          ${renderTechDetails(
            '查看技术细节：规则编码、判定表达式与源码落点',
            `<div><strong>规则编号：</strong><code>${escapeHtml(rule.ruleId)}</code> · <strong>治理层级：</strong>${escapeHtml(rule.ruleLayer)}</div>
             <div style="margin-top:6px;"><strong>技术触发条件：</strong>${escapeHtml(rule.conditionSummary)}</div>
             <div style="margin-top:6px;"><strong>技术拦截动作：</strong>${escapeHtml(rule.actionSummary)}</div>
             <div style="margin-top:6px;"><strong>技术场景示例：</strong>${escapeHtml(rule.exampleScenario)}</div>
             <div style="margin-top:6px;"><strong>源码与规则落点：</strong><code>${escapeHtml(rule.codeRef)}</code></div>`
          )}
          <div class="actions-inline" style="margin:12px 0 4px;">
            <button id="btnDrawerJumpPolicy" type="button" class="btn primary sm" data-pol-tab="${escapeHtml(rule.linkedPolicyTab || 'hard')}">前往两层门禁与策略 →</button>
          </div>
          <h4 class="subhead">关联现场受控动作（点击顶部单据可切换四页签）</h4>
          ${actCards}
        </div>
      `;
    }

    backdrop.classList.remove('hidden');
    panel.classList.remove('hidden');
    panel.setAttribute('aria-hidden', 'false');

    const closeBtn = el('btnCloseGovDrawer');
    if (closeBtn) closeBtn.addEventListener('click', closeDrawer);

    panel.querySelectorAll('.page-tab[data-dtab]').forEach((btn) => {
      btn.addEventListener('click', () => {
        if (gs.drawer && gs.drawer.mode === 'object') {
          gs.drawer.tab = btn.dataset.dtab;
          renderDrawer();
        }
      });
    });
    panel.querySelectorAll('.drawer-obj-jump').forEach((link) => {
      link.addEventListener('click', () => {
        openObjectDrawer(link.dataset.kind, 'fields');
      });
    });
    panel.querySelectorAll('.drawer-rule-jump').forEach((row) => {
      row.addEventListener('click', () => {
        const ret = gs.drawer && gs.drawer.mode === 'object' ? gs.drawer.kind : null;
        openRuleDrawer(row.dataset.ruleId, ret);
      });
    });
    const backBtn = el('btnDrawerBackToObj');
    if (backBtn && gs.drawer && gs.drawer.returnKind) {
      backBtn.addEventListener('click', () => {
        openObjectDrawer(gs.drawer.returnKind, 'rules_actions');
      });
    }
    const jumpPol = el('btnDrawerJumpPolicy');
    if (jumpPol) {
      jumpPol.addEventListener('click', () => {
        gs.policyTab = jumpPol.dataset.polTab === 'policy' ? 'policy' : 'hard';
        closeDrawer();
        if (window.switchMainTab) {
          window.switchMainTab('gov-policies');
        }
        renderPolicies();
      });
    }
  }

  async function load() {
    const [models, gov, proj, mcpRes, fdlRes] = await Promise.all([
      apiJson('/api/v1/models'),
      apiJson('/api/v1/governance/overview'),
      apiJson(`/api/v1/projection/ontology?format=${encodeURIComponent(gs.projFormat)}`),
      apiJson('/api/v1/mcp/tools'),
      apiJson('/api/v1/fdl/records'),
    ]);
    gs.modelsData = models;
    gs.govData = gov;
    gs.projData = proj;
    gs.mcpTools = mcpRes.tools || [];
    gs.fdlData = fdlRes;
    renderAll();
  }

  function renderAll() {
    if (!gs.modelsData || !gs.govData) return;
    renderDocs();
    renderRelations();
    renderLookups();
    renderPolicies();
    renderReleases();
    renderProjectionAndMcp();
    renderFdl();
  }

  /* 1. 标准单据（列表 + 点击右侧滑出四页签详情抽屉） */
  function renderDocs() {
    const root = el('govDocsRoot');
    if (!root || !gs.modelsData) return;
    const objects = gs.modelsData.objects || [];

    const domains = gs.modelsData.domainOrder || [];
    const q = gs.docSearch.trim().toLowerCase();
    const filtered = objects.filter((o) => {
      if (gs.domainFilter && o.domainLabel !== gs.domainFilter) return false;
      if (!q) return true;
      return `${o.displayName} ${o.kind} ${o.businessSummary} ${o.authoritySource}`.toLowerCase().includes(q);
    });

    const pills = ['']
      .concat(domains)
      .map((d) => {
        const label = d || `全部 (${objects.length})`;
        const active = gs.domainFilter === d ? 'active' : '';
        return `<button type="button" class="pill-filter ${active}" data-dom="${escapeHtml(d)}">${escapeHtml(label)}</button>`;
      })
      .join('');

    const rowsHtml = filtered
      .map((o) => {
        const acts = (o.actionSpec && o.actionSpec.actions) || [];
        const actBadge = acts.length
          ? `<span class="badge ok">含 ${acts.length} 项受控操作</span>`
          : '<span class="badge muted">上游同步只读</span>';
        return `
      <tr>
        <td>
          <span class="name-link doc-open-link" data-kind="${escapeHtml(o.kind)}">${escapeHtml(o.displayName)}</span>
          <div class="hint tech-only"><code>${escapeHtml(o.kind)}</code></div>
        </td>
        <td><span class="badge info">${escapeHtml(o.domainLabel)}</span></td>
        <td>${escapeHtml(o.businessSummary)}</td>
        <td class="nowrap">${escapeHtml(o.authoritySource)}</td>
        <td class="nowrap">${actBadge}</td>
        <td class="nowrap">${(o.fields || []).filter((f) => f.required).length} 项必填</td>
      </tr>`;
      })
      .join('');

    root.innerHTML = `
      <div class="page-header">
        <div>
          <h1 class="page-title">标准单据目录（核心 4 大业务域 · 16 类单据）</h1>
          <div class="page-subtitle">统一定义生产现场所需的核心单据栏目、来源权威系统与操作边界；点击任意单据名称在右侧滑出四页签详情。</div>
        </div>
        <div class="actions-inline">
          <input id="govDocSearchInput" type="search" class="search-box" placeholder="搜索单据名称…" value="${escapeHtml(gs.docSearch)}" />
        </div>
      </div>

      <div class="filter-pills">${pills}</div>

      <div class="card list-card">
        <div class="table-wrap">
          <table class="conn-table">
            <thead>
              <tr>
                <th>单据名称</th>
                <th>所属业务域</th>
                <th>业务用途</th>
                <th>权威来源</th>
                <th>操作边界</th>
                <th>必填项</th>
              </tr>
            </thead>
            <tbody>${rowsHtml || '<tr><td colspan="6" class="empty-cell">没有匹配的标准单据。</td></tr>'}</tbody>
          </table>
        </div>
        <div class="list-foot">
          <span class="hint">显示 ${filtered.length} / ${objects.length} 张标准业务单据 · 点击名称在右侧滑出四页签详情</span>
        </div>
      </div>
    `;

    root.querySelectorAll('.pill-filter').forEach((btn) => {
      btn.addEventListener('click', () => {
        gs.domainFilter = btn.dataset.dom || '';
        renderDocs();
      });
    });
    const searchEl = el('govDocSearchInput');
    if (searchEl) {
      searchEl.addEventListener('input', (e) => {
        gs.docSearch = e.target.value;
        renderDocs();
        const next = el('govDocSearchInput');
        if (next) {
          next.focus();
          next.setSelectionRange(gs.docSearch.length, gs.docSearch.length);
        }
      });
    }
    root.querySelectorAll('.doc-open-link').forEach((link) => {
      link.addEventListener('click', () => {
        openObjectDrawer(link.dataset.kind, 'fields');
      });
    });
  }

  function toSvgPoint(svgEl, clientX, clientY) {
    const ctm = svgEl && svgEl.getScreenCTM ? svgEl.getScreenCTM() : null;
    if (!ctm || !svgEl.createSVGPoint) return { x: clientX, y: clientY };
    const pt = svgEl.createSVGPoint();
    pt.x = clientX;
    pt.y = clientY;
    return pt.matrixTransform(ctm.inverse());
  }

  function getPositionedNodes(graph) {
    const nodesById = {};
    const list = (graph.nodes || []).map((n) => {
      const custom = gs.nodePositions && gs.nodePositions[n.id];
      const x = custom && Number.isFinite(custom.x) ? custom.x : n.x;
      const y = custom && Number.isFinite(custom.y) ? custom.y : n.y;
      const merged = Object.assign({}, n, { x, y });
      nodesById[n.id] = merged;
      return merged;
    });
    return { list, nodesById };
  }

  function buildRelGraphLayers(graph, sel, positionedNodes, nodesById, focusRules) {
    const colTitles = ['工程定义', '生产工单', '现场执行', '质量追溯']
      .map((title, idx) => {
        const x = 105 + idx * 265;
        return `<text x="${x}" y="22" text-anchor="middle" font-size="12" font-weight="700" fill="var(--text-muted)">${escapeHtml(title)}</text>`;
      })
      .join('');

    const tSlots = [0.46, 0.56, 0.36, 0.64, 0.50];
    let relLabelSlot = 0;
    const edgePathParts = [];
    const edgeLabelParts = [];

    (graph.edges || []).forEach((e, idx) => {
      const a = nodesById[e.sourceKind];
      const b = nodesById[e.targetKind];
      if (!a || !b) return;
      const related = !sel || e.sourceKind === sel || e.targetKind === sel;
      const isPending = e.writeStatus !== 'approved';
      const stroke = related
        ? (isPending ? 'var(--warn)' : 'var(--cyan)')
        : 'var(--border-strong)';
      const opacity = related ? '0.92' : '0.30';
      const width = related ? '2.0' : '1.2';
      const dash = isPending ? 'stroke-dasharray="5 3"' : '';
      const sameColumn = Math.abs(a.x - b.x) < 120;

      let x1; let y1; let x2; let y2; let mx; let my;
      if (sameColumn) {
        x1 = a.x + 82;
        y1 = a.y;
        x2 = b.x + 82;
        y2 = b.y;
        const span = Math.abs(b.y - a.y);
        const arcOut = Math.min(80, Math.max(48, span * 0.45));
        mx = Math.max(a.x, b.x) + 82 + arcOut;
        my = (y1 + y2) / 2;
      } else {
        x1 = a.x + (b.x > a.x ? 82 : -82);
        y1 = a.y;
        x2 = b.x + (b.x > a.x ? -82 : 82);
        y2 = b.y;
        const archOffset = ((idx % 3) - 1) * 14;
        mx = (x1 + x2) / 2;
        my = (y1 + y2) / 2 + archOffset;
      }

      const marker = related
        ? (isPending ? 'url(#relArrowWarn)' : 'url(#relArrow)')
        : 'url(#relArrowMuted)';
      edgePathParts.push(
        `<path d="M ${x1} ${y1} Q ${mx} ${my} ${x2} ${y2}" fill="none" stroke="${stroke}" stroke-opacity="${opacity}" stroke-width="${width}" ${dash} marker-end="${marker}" />`
      );

      const showLabel = gs.relLabelsAll || related;
      if (showLabel) {
        const t = sameColumn ? 0.5 : (related ? tSlots[relLabelSlot++ % tSlots.length] : 0.5);
        const mt = 1 - t;
        const lx = mt * mt * x1 + 2 * mt * t * mx + t * t * x2;
        const ly = mt * mt * y1 + 2 * mt * t * my + t * t * y2;
        const eng = isEngineeringView();
        const labelText = eng
          ? (e.edgeLabel || `${e.verbZh || e.relationFamily} · ${e.cardinalityShort || e.cardinality}`)
          : (e.verbZh || e.relationFamily);
        const pillW = Math.max(76, labelText.length * 10.5 + 18);
        const pillStroke = related ? (isPending ? 'var(--warn)' : 'var(--cyan)') : 'var(--border-strong)';
        const pillTextColor = related ? 'var(--text-strong)' : 'var(--text-muted)';
        const pillOpacity = related ? '1' : '0.80';
        edgeLabelParts.push(`
          <g opacity="${pillOpacity}" style="pointer-events:none;">
            <rect x="${(lx - pillW / 2).toFixed(1)}" y="${(ly - 11).toFixed(1)}" width="${pillW}" height="22" rx="11" fill="var(--bg-surface)" stroke="${pillStroke}" stroke-width="1.2" />
            <text x="${lx.toFixed(1)}" y="${(ly + 3.5).toFixed(1)}" text-anchor="middle" font-size="11" font-weight="600" fill="${pillTextColor}">${escapeHtml(labelText)}</text>
          </g>`);
      }
    });

    const rulePathParts = [];
    const ruleLabelParts = [];
    focusRules.forEach((r) => {
      const a = nodesById[r.sourceKind];
      const b = nodesById[r.targetKind];
      if (!a || !b) return;
      const isPlanned = r.implementationStatus !== 'enforced';
      const stroke = isPlanned ? 'var(--rule-planned)' : 'var(--rule-enforced)';
      const dash = isPlanned ? 'stroke-dasharray="4 3 1.5 3"' : 'stroke-dasharray="7 4"';
      const marker = isPlanned ? 'url(#relArrowPlanned)' : 'url(#relArrowRule)';
      const sameColumn = Math.abs(a.x - b.x) < 120;

      let x1; let y1; let x2; let y2; let mx; let my;
      const off = Number(r.curveOffset || 60);
      if (sameColumn) {
        if (r.curveSide === 'left') {
          x1 = a.x - 82;
          y1 = a.y;
          x2 = b.x - 82;
          y2 = b.y;
          mx = Math.min(a.x, b.x) - 82 - off;
          my = (y1 + y2) / 2;
        } else {
          x1 = a.x + 82;
          y1 = a.y;
          x2 = b.x + 82;
          y2 = b.y;
          mx = Math.max(a.x, b.x) + 82 + off;
          my = (y1 + y2) / 2;
        }
      } else {
        x1 = a.x + (b.x > a.x ? 82 : -82);
        y1 = a.y;
        x2 = b.x + (b.x > a.x ? -82 : 82);
        y2 = b.y;
        const signed = r.curveSide === 'top' ? -Math.abs(off) : Math.abs(off);
        mx = (x1 + x2) / 2;
        my = (y1 + y2) / 2 + signed;
      }

      const pathD = `M ${x1} ${y1} Q ${mx} ${my} ${x2} ${y2}`;
      rulePathParts.push(
        `<path d="${pathD}" fill="none" stroke="transparent" stroke-width="14" class="rel-rule-hit" data-rule-id="${escapeHtml(r.ruleId)}" />` +
        `<path d="${pathD}" fill="none" stroke="${stroke}" stroke-opacity="0.96" stroke-width="2.2" ${dash} marker-end="${marker}" style="pointer-events:none;" />`
      );

      const t = 0.5;
      const mt = 1 - t;
      const lx = mt * mt * x1 + 2 * mt * t * mx + t * t * x2;
      const ly = mt * mt * y1 + 2 * mt * t * my + t * t * y2;
      const pillW = Math.max(92, r.labelZh.length * 10.5 + 22);
      const pillBg = isPlanned ? 'var(--rule-planned-bg)' : 'var(--rule-enforced-bg)';
      ruleLabelParts.push(`
        <g class="rel-rule-hit" data-rule-id="${escapeHtml(r.ruleId)}">
          <rect x="${(lx - pillW / 2).toFixed(1)}" y="${(ly - 12).toFixed(1)}" width="${pillW}" height="24" rx="12" fill="${pillBg}" stroke="${stroke}" stroke-width="1.6" />
          <text x="${lx.toFixed(1)}" y="${(ly + 3.8).toFixed(1)}" text-anchor="middle" font-size="11" font-weight="700" fill="${stroke}">${escapeHtml(r.labelZh)}</text>
        </g>`);
    });

    const nodesSvg = positionedNodes
      .map((n) => {
        const isSel = n.id === sel;
        const isLinked = !sel || (graph.edges || []).some(
          (e) => (e.sourceKind === sel && e.targetKind === n.id) || (e.targetKind === sel && e.sourceKind === n.id)
        ) || focusRules.some(
          (r) => (r.sourceKind === sel && r.targetKind === n.id) || (r.targetKind === sel && r.sourceKind === n.id)
        );
        const stroke = isSel ? 'var(--brand-teal)' : (isLinked ? 'var(--primary)' : 'var(--border-strong)');
        const sw = isSel ? '2.4' : '1.3';
        const opacity = isSel || isLinked ? '1' : '0.45';
        return `
          <g class="rel-node" data-kind="${escapeHtml(n.id)}" opacity="${opacity}">
            <rect x="${n.x - 82}" y="${n.y - 24}" width="164" height="48" rx="7" fill="var(--bg-surface)" stroke="${stroke}" stroke-width="${sw}" />
            <text x="${n.x}" y="${n.y + 4}" text-anchor="middle" font-size="12" font-weight="600" fill="var(--text-strong)" class="${isEngineeringView() ? 'hidden' : ''}">${escapeHtml(n.displayName)}</text>
            <text x="${n.x}" y="${n.y - 4}" text-anchor="middle" font-size="12" font-weight="600" fill="var(--text-strong)" class="tech-only">${escapeHtml(n.displayName)}</text>
            <text x="${n.x}" y="${n.y + 14}" text-anchor="middle" font-size="11" fill="var(--text-dim)" class="tech-only">${escapeHtml(n.id)}</text>
          </g>`;
      })
      .join('');

    return `${colTitles}${edgePathParts.join('')}${rulePathParts.join('')}${nodesSvg}${edgeLabelParts.join('')}${ruleLabelParts.join('')}`;
  }

  /* 2. 关系图谱（极简焦点图 + 节点可拖拽 + 规则悬停气泡 + 双击右侧抽屉） */
  function renderRelations() {
    hideRuleTooltip();
    const root = el('govRelationsRoot');
    if (!root || !gs.modelsData) return;
    const graph = gs.modelsData.relationGraph || { domains: [], nodes: [], edges: [], ruleEdges: [] };
    const ruleEdges = graph.ruleEdges || [];
    const forbidden = gs.modelsData.forbiddenBroadRelations || [];
    const { list: positionedNodes, nodesById } = getPositionedNodes(graph);

    const forbiddenChips = forbidden
      .map((f) => `<span class="tag-chip"><code>${escapeHtml(f)}</code></span>`)
      .join('');

    let mainHtml = '';
    if (gs.relMode === 'table') {
      const rows = (gs.modelsData.canonicalRelations || [])
        .map((r) => {
          const pairs = (r.approvedEndpointPairs || [])
            .map((p) => `${zhObjectKind(p.sourceKind)} → ${zhObjectKind(p.targetKind)}`)
            .join('；');
          return `
            <tr>
              <td class="tech-only"><code>${escapeHtml(r.relationFamily)}</code></td>
              <td>${escapeHtml(pairs)}</td>
              <td><span class="badge ${r.writeStatus === 'approved' ? 'ok' : 'warn'}">${escapeHtml(zhWriteStatus(r.writeStatus))}</span></td>
              <td class="nowrap tech-only">${escapeHtml(r.cardinality)}</td>
              <td>${escapeHtml(r.description)}</td>
            </tr>`;
        })
        .join('');
      const ruleRows = ruleEdges
        .map((r) => {
          const srcMeta = nodesById[r.sourceKind];
          const tgtMeta = nodesById[r.targetKind];
          const statusCls = r.implementationStatus === 'enforced' ? 'warn' : 'planned';
          const statusText = r.statusLabelZh || (r.implementationStatus === 'enforced' ? '已生效' : '后续规划');
          return `
            <tr class="rel-table-rule-row" data-rule-id="${escapeHtml(r.ruleId)}" style="cursor:pointer;">
              <td class="tech-only"><code>${escapeHtml(r.ruleId)}</code></td>
              <td class="fw">${escapeHtml(r.labelZh)}</td>
              <td>${escapeHtml(srcMeta ? srcMeta.displayName : r.sourceKind)} → ${escapeHtml(tgtMeta ? tgtMeta.displayName : r.targetKind)}</td>
              <td><span class="badge ${statusCls}">${escapeHtml(statusText)}</span></td>
              <td>${escapeHtml(r.briefSummary || r.triggerWhenZh || r.conditionSummary)}</td>
              <td class="tech-only"><code>${escapeHtml(r.codeRef)}</code></td>
            </tr>`;
        })
        .join('');
      mainHtml = `
        <div class="card list-card">
          <div class="card-head"><h3>单据关联白名单</h3></div>
          <div class="table-wrap">
            <table>
              <thead><tr><th class="tech-only">关系族标识</th><th>单据关联方向</th><th>启用状态</th><th class="nowrap tech-only">基数</th><th>业务说明</th></tr></thead>
              <tbody>${rows}</tbody>
            </table>
          </div>
        </div>
        <div class="card list-card">
          <div class="card-head">
            <h3>跨单据流转规则与门禁清单</h3>
            <span class="hint">点击任意规则行在右侧滑出「什么时候触发 → 系统做什么 → 现场怎么处理」完整说明</span>
          </div>
          <div class="table-wrap">
            <table>
              <thead><tr><th class="tech-only">规则 ID</th><th>规则名称</th><th>影响链路</th><th>状态</th><th>业务说明</th><th class="tech-only">代码落点</th></tr></thead>
              <tbody>${ruleRows}</tbody>
            </table>
          </div>
        </div>`;
    } else {
      const sel = gs.selectedRelKind;
      const focusRules = ruleEdges.filter(
        (r) => r.sourceKind === sel || r.targetKind === sel
      );
      const layersHtml = buildRelGraphLayers(graph, sel, positionedNodes, nodesById, focusRules);

      const relatedEdges = (graph.edges || []).filter(
        (e) => e.sourceKind === sel || e.targetKind === sel
      );
      const selNode = nodesById[sel] || { displayName: sel, id: sel };

      mainHtml = `
        <div class="card">
          <div class="tab-toolbar" style="margin-bottom:8px;">
            <div class="rel-legend">
              <span class="rel-legend-item"><i class="leg-line solid"></i>单据事实关系（${(graph.edges || []).length}）</span>
              <span class="rel-legend-item"><i class="leg-line dashed"></i>焦点流转规则（悬停看摘要 · 双击看处理方法）</span>
              <span class="rel-legend-item"><i class="leg-line planned"></i>后续规划规则</span>
            </div>
            <div class="actions-inline">
              <button id="btnResetRelLayout" type="button" class="btn secondary sm">重置布局</button>
              <div class="seg">
                <button type="button" class="seg-btn ${!gs.relLabelsAll ? 'active' : ''}" data-rlabel="focus">焦点关系标签</button>
                <button type="button" class="seg-btn ${gs.relLabelsAll ? 'active' : ''}" data-rlabel="all">全部关系标签</button>
              </div>
            </div>
          </div>
          <div class="rel-graph-wrap">
            <svg id="relGraphSvg" class="rel-svg" viewBox="0 0 1160 570" xmlns="http://www.w3.org/2000/svg">
              <defs>
                <marker id="relArrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
                  <path d="M 1 1 L 9 5 L 1 9 z" fill="var(--cyan)" />
                </marker>
                <marker id="relArrowWarn" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
                  <path d="M 1 1 L 9 5 L 1 9 z" fill="var(--warn)" />
                </marker>
                <marker id="relArrowMuted" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
                  <path d="M 1 1 L 9 5 L 1 9 z" fill="var(--border-strong)" />
                </marker>
                <marker id="relArrowRule" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
                  <path d="M 1 1 L 9 5 L 1 9 z" fill="var(--rule-enforced)" />
                </marker>
                <marker id="relArrowPlanned" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
                  <path d="M 1 1 L 9 5 L 1 9 z" fill="var(--rule-planned)" />
                </marker>
              </defs>
              <g id="relGraphLayers">${layersHtml}</g>
            </svg>
          </div>
          <div class="rel-footer-strip">
            <div>
              <strong>焦点单据：</strong>${escapeHtml(selNode.displayName)}<code class="tech-only">（${escapeHtml(sel)}）</code>
              · 关联 ${relatedEdges.length} 条单据关系 / ${focusRules.length} 条流转规则
              <span class="hint">（单击切换焦点 · 拖拽节点避开遮挡 · 双击节点或规则在右侧查看详情）</span>
            </div>
            <button id="btnOpenFocusObjDrawer" type="button" class="btn secondary sm">打开单据四页签详情 →</button>
          </div>
        </div>`;
    }

    root.innerHTML = `
      <div class="page-header">
        <div>
          <h1 class="page-title">业务主线关系图谱</h1>
          <div class="page-subtitle">实线表达单据之间的标准关联，点选焦点单据后自动浮现关联的判定与放行规则；节点可自由拖拽规避遮挡。</div>
        </div>
        <div class="seg">
          <button type="button" class="seg-btn ${gs.relMode === 'graph' ? 'active' : ''}" data-rmode="graph">图谱视图</button>
          <button type="button" class="seg-btn ${gs.relMode === 'table' ? 'active' : ''}" data-rmode="table">明细表视图</button>
        </div>
      </div>

      ${mainHtml}

      <div class="card">
        <div class="card-head"><h3>禁止使用的模糊关联（门禁自动拦截）</h3></div>
        <div class="hint" style="margin-bottom:8px;">为避免“万能关联表”破坏质量追溯准确性，系统明确禁止使用语义含糊的通用关联关系。</div>
        <div class="tech-only">${forbiddenChips}</div>
      </div>
    `;

    root.querySelectorAll('[data-rmode]').forEach((btn) => {
      btn.addEventListener('click', () => {
        gs.relMode = btn.dataset.rmode;
        renderRelations();
      });
    });
    root.querySelectorAll('[data-rlabel]').forEach((btn) => {
      btn.addEventListener('click', () => {
        gs.relLabelsAll = btn.dataset.rlabel === 'all';
        renderRelations();
      });
    });
    const resetBtn = el('btnResetRelLayout');
    if (resetBtn) {
      resetBtn.addEventListener('click', () => {
        gs.nodePositions = {};
        saveNodePositions(gs.nodePositions);
        renderRelations();
        showToast('已恢复默认 4 列标准布局');
      });
    }
    const svgEl = el('relGraphSvg');
    root.querySelectorAll('.rel-node').forEach((nodeEl) => {
      nodeEl.addEventListener('pointerdown', (evt) => {
        if (evt.button !== 0 || !svgEl) return;
        const kind = nodeEl.dataset.kind;
        const cur = nodesById[kind];
        if (!cur) return;
        const pt = toSvgPoint(svgEl, evt.clientX, evt.clientY);
        relDragState = {
          kind,
          svgEl,
          graph,
          sel: gs.selectedRelKind,
          focusRules: ruleEdges.filter((r) => r.sourceKind === gs.selectedRelKind || r.targetKind === gs.selectedRelKind),
          startClientX: evt.clientX,
          startClientY: evt.clientY,
          offsetX: cur.x - pt.x,
          offsetY: cur.y - pt.y,
          moved: false,
        };
      });
      nodeEl.addEventListener('click', (evt) => {
        if (Date.now() < suppressNodeClickUntil) return;
        const kind = nodeEl.dataset.kind;
        if (evt.detail >= 2) {
          clearTimeout(relNodeClickTimer);
          openObjectDrawer(kind, 'fields');
          return;
        }
        clearTimeout(relNodeClickTimer);
        relNodeClickTimer = setTimeout(() => {
          gs.selectedRelKind = kind;
          renderRelations();
        }, 190);
      });
      nodeEl.addEventListener('dblclick', () => {
        if (Date.now() < suppressNodeClickUntil) return;
        clearTimeout(relNodeClickTimer);
        openObjectDrawer(nodeEl.dataset.kind, 'fields');
      });
    });
    const ruleById = {};
    ruleEdges.forEach((r) => { ruleById[r.ruleId] = r; });
    root.querySelectorAll('.rel-rule-hit').forEach((elHit) => {
      const rid = elHit.dataset.ruleId;
      elHit.addEventListener('mouseenter', (evt) => {
        if (!relDragState || !relDragState.moved) showRuleTooltip(ruleById[rid], evt);
      });
      elHit.addEventListener('mousemove', (evt) => {
        if (!relDragState || !relDragState.moved) showRuleTooltip(ruleById[rid], evt);
      });
      elHit.addEventListener('mouseleave', hideRuleTooltip);
      elHit.addEventListener('dblclick', () => {
        openRuleDrawer(rid, null);
      });
    });
    root.querySelectorAll('.rel-table-rule-row').forEach((row) => {
      row.addEventListener('click', () => {
        openRuleDrawer(row.dataset.ruleId, null);
      });
    });
    const focusBtn = el('btnOpenFocusObjDrawer');
    if (focusBtn) {
      focusBtn.addEventListener('click', () => {
        openObjectDrawer(gs.selectedRelKind, 'rules_actions');
      });
    }
  }

  /* 3. 代码对照表（清晰区分标准主数据 vs 设备模板专属） */
  function renderLookups() {
    const root = el('govLookupsRoot');
    if (!root || !gs.modelsData) return;
    const tables = gs.modelsData.lookupMapTables || [];
    const q = gs.lookupSearch.trim().toLowerCase();

    function buildTableCards(list) {
      return list
        .map((tbl) => {
          const rows = (tbl.rows || []).filter((r) => {
            if (!q) return true;
            return `${tbl.tableTitle} ${tbl.tableKey} ${r.rawCode} ${r.mappedLabel} ${r.meaning}`.toLowerCase().includes(q);
          });
          if (q && rows.length === 0) return '';
          const trs = rows
            .map(
              (r) => `
            <tr>
              <td><code>${escapeHtml(r.rawCode)}</code></td>
              <td class="fw">${escapeHtml(r.mappedLabel)}</td>
              <td>${escapeHtml(r.meaning)}</td>
            </tr>`
            )
            .join('');
          const scopeBadge = tbl.boundProfileId
            ? `<span class="badge ok">设备型号通用代码表</span><code class="tech-only" style="margin-left:6px;">${escapeHtml(tbl.boundProfileId)}</code>`
            : `<span class="badge info">来源：${escapeHtml(tbl.sourceDevice)}</span>`;
          return `
            <div class="card">
              <div class="card-head">
                <h3>${escapeHtml(tbl.tableTitle)} <code class="tech-only" style="margin-left:6px;">${escapeHtml(tbl.tableKey)}</code></h3>
                ${scopeBadge}
              </div>
              <div class="hint" style="margin-bottom:10px;">${escapeHtml(tbl.usageStatement)}</div>
              <div class="table-wrap">
                <table>
                  <thead><tr><th>设备原始代码</th><th>规范短标签</th><th>中文业务含义</th></tr></thead>
                  <tbody>${trs}</tbody>
                </table>
              </div>
            </div>`;
        })
        .join('');
    }

    const masterCards = buildTableCards(tables.filter((t) => t.scopeCategory !== 'device_profile'));
    const deviceCards = buildTableCards(tables.filter((t) => t.scopeCategory === 'device_profile'));

    root.innerHTML = `
      <div class="page-header">
        <div>
          <h1 class="page-title">代码对照表（标准主数据 vs 设备型号专属）</h1>
          <div class="page-subtitle">只做语义翻译、绝不替代公差判定：企业主数据代码由上游标准面统管，设备型号专属代码随「设备模板」在接入层复用。</div>
        </div>
        <div class="actions-inline">
          <input id="govLookupSearchInput" type="search" class="search-box" placeholder="搜索设备代码或中文含义…" value="${escapeHtml(gs.lookupSearch)}" />
        </div>
      </div>
      ${masterCards ? `<h4 class="subhead">企业主数据代码表（上游标准层）</h4>${masterCards}` : ''}
      ${deviceCards ? `<h4 class="subhead">设备型号模板专属代码表（接入层按设备型号模板复用）</h4>${deviceCards}` : ''}
      ${!masterCards && !deviceCards ? '<div class="card"><div class="hint">没有匹配的代码对照条目。</div></div>' : ''}
    `;

    const sEl = el('govLookupSearchInput');
    if (sEl) {
      sEl.addEventListener('input', (e) => {
        gs.lookupSearch = e.target.value;
        renderLookups();
        const next = el('govLookupSearchInput');
        if (next) {
          next.focus();
          next.setSelectionRange(gs.lookupSearch.length, gs.lookupSearch.length);
        }
      });
    }
  }

  /* 4. 两层门禁与策略 */
  function renderPolicies() {
    const root = el('govPoliciesRoot');
    if (!root || !gs.govData) return;
    const gov = gs.govData;
    const hard = gov.hardGuardrails || [];
    const pols = gov.configurablePolicies || [];
    const isRo = gov.isReadOnly;

    let bodyHtml = '';
    if (gs.policyTab === 'hard') {
      const eng = isEngineeringView();
      const rows = hard
        .map(
          (r) => `
        <tr>
          <td class="tech-only"><code>${escapeHtml(r.ruleId)}</code></td>
          <td class="fw">${escapeHtml(r.title)}</td>
          <td class="nowrap">${escapeHtml(eng ? r.scope : (r.businessScopeZh || r.scope))}</td>
          <td>
            <div>${escapeHtml(eng ? r.mechanism : (r.businessMechanismZh || r.mechanism))}</div>
            <div class="hint" style="margin-top:3px;">不可关闭原因：${escapeHtml(eng ? r.cannotDisableReason : (r.businessReasonZh || r.cannotDisableReason))}</div>
            ${renderTechDetails(
              '查看技术细节：底层守卫位置与规则编码',
              `<div><strong>规则编码：</strong><code>${escapeHtml(r.ruleId)}</code></div>
               <div style="margin-top:4px;"><strong>程序生效范围：</strong>${escapeHtml(r.scope)}</div>
               <div style="margin-top:4px;"><strong>技术实现机制：</strong>${escapeHtml(r.mechanism)}</div>
               <div style="margin-top:4px;"><strong>工程约束依据：</strong>${escapeHtml(r.cannotDisableReason)}</div>`
            )}
          </td>
          <td><span class="badge ${r.status === 'ACTIVE' ? 'ok' : 'danger'}">${escapeHtml(zhGuardStatus(r.status))}</span></td>
          <td class="nowrap fw">${r.interceptCount} 次</td>
        </tr>`
        )
        .join('');
      bodyHtml = `
        <div class="card list-card">
          <div class="hint" style="margin-bottom:10px;">
            第一层底线红线固化在系统核心卡控与台账约束中，现场界面透明可见但不可关闭，保障跨厂数据底线。
          </div>
          <div class="table-wrap">
            <table>
              <thead><tr><th class="tech-only">规则编码</th><th>红线名称</th><th>生效范围</th><th>守卫机制与不可关闭原因</th><th>状态</th><th>累计拦截</th></tr></thead>
              <tbody>${rows}</tbody>
            </table>
          </div>
        </div>`;
    } else {
      const eff = gov.draftPolicies || gov.effectivePolicies || {};
      const lines = pols
        .map((p) => {
          if (p.type === 'boolean') {
            const checked = eff[p.key] ? 'checked' : '';
            return `
              <div class="form-line">
                <label>${escapeHtml(p.title)}</label>
                <div class="ctl ctl-block">
                  <label class="switch">
                    <input id="pol-${escapeHtml(p.key)}" type="checkbox" ${checked} ${isRo ? 'disabled' : ''} />
                    <span class="slider"></span>
                    <span class="switch-text">${eff[p.key] ? '已开启（推荐）' : '已关闭'} · 默认开启</span>
                  </label>
                  <div class="hint">${escapeHtml(p.impactDesc)}（当前原型期核心管道保持开启自动建单）</div>
                </div>
              </div>`;
          }
          return `
            <div class="form-line">
              <label>${escapeHtml(p.title)}</label>
              <div class="ctl">
                <input id="pol-${escapeHtml(p.key)}" type="number" min="${p.min}" max="${p.max}" value="${escapeHtml(eff[p.key])}" ${isRo ? 'disabled' : ''} />
                <div class="hint">允许范围：${p.min}–${p.max} ${escapeHtml(p.unit)} · 默认 ${p.defaultValue}。${escapeHtml(p.impactDesc)}</div>
              </div>
            </div>`;
        })
        .join('');

      bodyHtml = `
        <div class="card tab-body">
          <div class="card-head">
            <h3>第二层业务策略门禁 <span class="tech-only">（当前隔离环境：${escapeHtml(gov.environment)}）</span></h3>
            <span class="badge ${gov.hasDraft ? 'warn' : 'ok'}">${gov.hasDraft ? '含未发布草稿值' : '运行态已生效'}</span>
          </div>
          <div class="hint" style="margin-bottom:14px;">
            第二层策略允许按工厂/产线节奏受控微调；所有修改先进入草稿，经全量配置校验与差异核对后自动备份发布。
          </div>
          <form id="formGovPolicies">
            ${lines}
            <div class="wizard-actions" style="justify-content:flex-start;">
              <button type="submit" class="btn primary" ${isRo ? 'disabled' : ''}>校验并暂存策略草稿</button>
            </div>
          </form>
        </div>`;
    }

    root.innerHTML = `
      <div class="page-header">
        <div>
          <h1 class="page-title">两层门禁与业务策略</h1>
          <div class="page-subtitle">第一层底线红线「透明不可关」，第二层业务策略「受控草稿可调」，兼顾数据合规与现场灵活度。</div>
        </div>
      </div>

      <div class="page-tabs">
        <button type="button" class="page-tab ${gs.policyTab === 'hard' ? 'active' : ''}" data-ptab="hard">第一层 · 底线硬红线（透明审计）</button>
        <button type="button" class="page-tab ${gs.policyTab === 'soft' ? 'active' : ''}" data-ptab="soft">第二层 · 业务策略门禁（受控可调）</button>
      </div>

      ${bodyHtml}
    `;

    root.querySelectorAll('.page-tab').forEach((btn) => {
      btn.addEventListener('click', () => {
        gs.policyTab = btn.dataset.ptab;
        renderPolicies();
      });
    });

    const form = el('formGovPolicies');
    if (form) {
      form.addEventListener('submit', async (e) => {
        e.preventDefault();
        const payload = {
          maxClockSkewMs: Number(el('pol-maxClockSkewMs').value),
          defaultStaleThresholdMs: Number(el('pol-defaultStaleThresholdMs').value),
          autoNcrOnToleranceFail: Boolean(el('pol-autoNcrOnToleranceFail').checked),
        };
        try {
          await apiJson('/api/v1/config/draft/policies', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload),
          });
          showToast('第二层业务策略已校验并暂存至草稿，请在顶部确认差异后发布');
          await refreshAll();
        } catch (err) {
          showToast(err.message, true);
        }
      });
    }
  }

  /* 5. 标准包与发版 */
  function renderReleases() {
    const root = el('govReleasesRoot');
    if (!root || !gs.govData) return;
    const pkg = gs.govData.standardPackage || {};
    const val = gs.govData.contractValidationSummary;

    const stepsHtml = (pkg.releaseFlow || [])
      .map(
        (s) => `
      <div class="release-step-card">
        <div class="release-step-no">${s.step}</div>
        <div class="fw" style="margin-bottom:4px;">${escapeHtml(s.title)}</div>
        <div class="hint">${escapeHtml(s.desc)}</div>
      </div>`
      )
      .join('');

    const valHtml = val
      ? `<span class="badge ${val.overallPassed ? 'ok' : 'danger'}">${val.overallPassed ? '全量契约通过' : '存在未通过项'}（${val.passedCount}/${val.totalCount}）</span> · 最近执行：<code>${escapeHtml(val.generatedAt || '-')}</code>`
      : '<span class="badge muted">尚未生成离线契约报告</span>';

    root.innerHTML = `
      <div class="page-header">
        <div>
          <h1 class="page-title">标准包版本与上下游发版边界</h1>
          <div class="page-subtitle">回答「核心单据标准在哪里管」：由上游标准工作面统一评审冻结版本，下游工厂控制面拉取版本包执行。</div>
        </div>
      </div>

      <div class="hero-card">
        <div class="hero-icon">
          <svg width="22" height="22" viewBox="0 0 16 16" fill="currentColor"><path d="M8 1.5 2 4.5v7l6 3 6-3v-7l-6-3zm0 1.6 4.2 2.1L8 7.3 3.8 5.2 8 3.1z"/></svg>
        </div>
        <div class="hero-main">
          <div class="hero-title">
            <span>${escapeHtml(pkg.packageName || '')}</span>
            <span class="badge info">${escapeHtml(pkg.packageVersion || '')}</span>
            <span class="badge info tech-only">${escapeHtml(pkg.unsTopicVersion || '')}</span>
          </div>
          <div class="hero-meta hint">
            当前状态：${escapeHtml(pkg.status || '')} · 标准管护人：${escapeHtml(pkg.upstreamOwner || '')}
          </div>
        </div>
      </div>

      <div class="card">
        <div class="card-head"><h3>标准包修订与下发四步流程</h3></div>
        <div class="release-steps">${stepsHtml}</div>
      </div>

      <div class="card">
        <div class="card-head"><h3>自动化契约校验门禁状态</h3></div>
        <div class="kv-box">
          <div><strong>消费方范围：</strong>${escapeHtml(pkg.downstreamConsumer || '')}</div>
          <div style="margin-top:6px;"><strong>离线全量契约门禁 <span class="tech-only">（validate_contracts.py）</span>：</strong>${valHtml}</div>
        </div>
      </div>
    `;
  }

  /* 6. 外部数据导出与只读查询服务 */
  function renderProjectionAndMcp() {
    const root = el('govProjectionRoot');
    if (!root) return;
    const eng = isEngineeringView();
    const p = gs.projData || {};
    const counts = p.counts || {};
    const meta = p.projectionMeta || {};
    const previewText = p.format === 'neo4j_cypher'
      ? (p.cypherScript || '')
      : JSON.stringify(p, null, 2);

    const fmtLabelMap = {
      graph_json: '关系图数据包',
      openmetadata: '资产目录包',
      neo4j_cypher: '图谱导入脚本',
    };
    const toolOpts = (gs.mcpTools || [])
      .map((t) => {
        const label = eng ? `${zhMcpTool(t.name)} (${t.name})` : zhMcpTool(t.name);
        return `<option value="${escapeHtml(t.name)}" ${t.name === gs.mcpSelectedTool ? 'selected' : ''}>${escapeHtml(label)}</option>`;
      })
      .join('');
    const selTool = (gs.mcpTools || []).find((t) => t.name === gs.mcpSelectedTool);
    let mcpSummaryHtml = '<div class="hint" style="margin-bottom:8px;">选择查询项目后点击「执行只读查询」，即可按统一标准安全读取单据与追溯数据。</div>';
    if (gs.mcpResult) {
      const r = gs.mcpResult;
      const statusMsg = r.error
        ? `查询提示：${escapeHtml(r.error)}`
        : '已完成只读检索（数据未写入或修改任何生产台账）。';
      mcpSummaryHtml = `<div class="kv-box" style="margin-bottom:8px;"><strong>查询结果：</strong>${statusMsg}</div>`;
    }

    root.innerHTML = `
      <div class="page-header">
        <div>
          <h1 class="page-title">外部数据导出与只读查询服务 <span class="badge muted tech-only">本体投影与只读 MCP</span></h1>
          <div class="page-subtitle">将已验干净的制造事实、过程曲线档案与现场配置血缘单向导出给企业目录或智能助手，绝不反向改写生产台账。</div>
        </div>
        <div class="actions-inline">
          <div class="seg">
            <button type="button" class="seg-btn ${gs.projFormat === 'graph_json' ? 'active' : ''}" data-pfmt="graph_json">关系图数据包</button>
            <button type="button" class="seg-btn ${gs.projFormat === 'openmetadata' ? 'active' : ''}" data-pfmt="openmetadata">资产目录包</button>
            <button type="button" class="seg-btn ${gs.projFormat === 'neo4j_cypher' ? 'active' : ''}" data-pfmt="neo4j_cypher">图谱导入脚本</button>
          </div>
          <button id="btnDownloadProjection" type="button" class="btn primary">导出数据包</button>
        </div>
      </div>

      <div class="grid-4">
        <div class="kpi-card"><div class="kpi-label">已存档单据节点</div><div class="kpi-val">${counts.nodes ?? 0}</div></div>
        <div class="kpi-card"><div class="kpi-label">单据关联关系</div><div class="kpi-val">${counts.edges ?? 0}</div></div>
        <div class="kpi-card"><div class="kpi-label">高精度时序指针</div><div class="kpi-val">${counts.iotdbPointers ?? 0}</div></div>
        <div class="kpi-card"><div class="kpi-label">设备采集链路数</div><div class="kpi-val">${counts.configLineage ?? 0}</div></div>
      </div>

      <div class="grid-2">
        <div class="card">
          <div class="card-head">
            <h3>只读导出预览（${escapeHtml(fmtLabelMap[gs.projFormat] || gs.projFormat)}<span class="tech-only"> · ${escapeHtml(gs.projFormat)}</span>）</h3>
            <span class="badge ok">仅单向只读导出</span>
          </div>
          <div class="hint" style="margin-bottom:8px;">来源标记：${escapeHtml(zhDataOrigin(meta.dataOrigin))} · 确权状态：${escapeHtml(zhAuthority(meta.authorityStatus))}</div>
          <div class="kv-box" style="margin-bottom:8px;">当前包内包含 <strong>${counts.nodes ?? 0}</strong> 个单据节点、<strong>${counts.edges ?? 0}</strong> 条关联关系与 <strong>${counts.iotdbPointers ?? 0}</strong> 条曲线档案索引，可直接下载交付外部目录平台。</div>
          ${renderTechDetails(
            '查看技术细节：导出报文原始预览',
            `<pre class="code-box" style="max-height:360px;">${escapeHtml(previewText)}</pre>`
          )}
        </div>

        <div class="card">
          <div class="card-head">
            <h3>只读智能检索与预检工具 <span class="tech-only">（MCP · JSON-RPC 2.0）</span></h3>
            <span class="badge ok">${(gs.mcpTools || []).length} 个只读工具</span>
          </div>
          <div class="hint" style="margin-bottom:10px;">
            企业智能助手与质量分析工具可通过只读接口查询标准单据与全流程追溯记录，所有工具均物理禁止修改台账或控制设备。
            <span class="tech-only">（接口：<code>POST /api/v1/mcp</code> / <code>scripts/run_readonly_mcp.py</code>）</span>
          </div>
          <label class="field-label">选择查询项目
            <select id="mcpToolSelect">${toolOpts}</select>
          </label>
          <div class="hint" style="margin-bottom:8px;">${escapeHtml(selTool ? selTool.description : '')}</div>
          <div class="actions-inline" style="margin:8px 0;">
            <button id="btnCallMcpTool" type="button" class="btn primary">执行只读查询</button>
          </div>
          ${mcpSummaryHtml}
          ${renderTechDetails(
            '查看技术细节：查询参数（JSON）与原始返回报文',
            `<label class="field-label">调用参数（JSON）
               <textarea id="mcpArgsInput" rows="3" class="textarea">${escapeHtml(gs.mcpArgsText)}</textarea>
             </label>
             <pre class="code-box" style="max-height:220px;margin-top:8px;">${escapeHtml(gs.mcpResult ? JSON.stringify(gs.mcpResult, null, 2) : '点击「执行只读查询」后在此查看原始返回报文。')}</pre>`
          )}
        </div>
      </div>
    `;

    root.querySelectorAll('[data-pfmt]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        gs.projFormat = btn.dataset.pfmt;
        gs.projData = await apiJson(`/api/v1/projection/ontology?format=${encodeURIComponent(gs.projFormat)}`);
        renderProjectionAndMcp();
      });
    });

    el('btnDownloadProjection').addEventListener('click', () => {
      const ext = gs.projFormat === 'neo4j_cypher' ? 'cypher' : 'json';
      const content = gs.projFormat === 'neo4j_cypher'
        ? (p.cypherScript || '')
        : JSON.stringify(p, null, 2);
      const blob = new Blob([content], { type: 'text/plain;charset=utf-8' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `cdm-uns-projection-${gs.projFormat}.${ext}`;
      a.click();
      URL.revokeObjectURL(url);
      showToast(`已导出只读投影文件 cdm-uns-projection-${gs.projFormat}.${ext}`);
    });

    el('mcpToolSelect').addEventListener('change', (e) => {
      gs.mcpSelectedTool = e.target.value;
      const defaults = {
        cdm_list_standard_documents: '{}',
        cdm_get_canonical_relations: '{"object_kind": "WorkOrder"}',
        cdm_get_governance_gates: '{}',
        cdm_query_product_traceability: '{"product_sn_id": "sn-thruster-0009"}',
        cdm_query_work_order_context: '{"role_id": "role-tightening-03"}',
        cdm_validate_candidate_payload: '{"data_class": "metric", "payload": {"dataClass": "metric"}}',
      };
      gs.mcpArgsText = defaults[gs.mcpSelectedTool] || '{}';
      renderProjectionAndMcp();
    });

    el('btnCallMcpTool').addEventListener('click', async () => {
      try {
        gs.mcpArgsText = el('mcpArgsInput').value;
        const parsedArgs = JSON.parse(gs.mcpArgsText || '{}');
        const res = await apiJson('/api/v1/mcp', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            jsonrpc: '2.0',
            id: Date.now(),
            method: 'tools/call',
            params: { name: gs.mcpSelectedTool, arguments: parsedArgs },
          }),
        });
        gs.mcpResult = res.result && res.result.structuredContent ? res.result.structuredContent : res;
        renderProjectionAndMcp();
      } catch (err) {
        showToast(err.message, true);
      }
    });
  }

  /* 7. 只增不改反馈档案（FDL） */
  function renderFdl() {
    const root = el('govFdlRoot');
    if (!root) return;
    const eng = isEngineeringView();
    const fdl = gs.fdlData || { items: [] };
    const items = fdl.items || [];
    const proposals = items.filter((i) => i.recordType === 'PROPOSAL');
    const objList = (gs.modelsData && gs.modelsData.objects) || [];
    const kindOpts = (objList.length
      ? objList.map((o) => ({ kind: o.kind, name: o.displayName }))
      : Object.keys(I18N_ZH.objectKind).map((k) => ({ kind: k, name: I18N_ZH.objectKind[k] })))
      .map((o) => `<option value="${escapeHtml(o.kind)}" ${o.kind === 'MaterialLot' ? 'selected' : ''}>${escapeHtml(eng ? `${o.name} (${o.kind})` : o.name)}</option>`)
      .join('');

    const rows = items
      .map(
        (r) => `
      <tr>
        <td class="tech-only"><code>${escapeHtml(r.feedbackId)}</code>${r.parentFeedbackId ? `<div class="hint">关联：<code>${escapeHtml(r.parentFeedbackId)}</code></div>` : ''}</td>
        <td><span class="badge ${r.recordType === 'PROPOSAL' ? 'info' : 'ok'}">${escapeHtml(zhFdlType(r.recordType))}</span></td>
        <td>${escapeHtml(zhFdlActor(r.sourceActorType))}<span class="tech-only">（${escapeHtml(r.actorId)}）</span></td>
        <td>
          <strong>${escapeHtml(zhObjectKind(r.targetKind))}</strong>
          <div class="hint">单据号：${escapeHtml(r.targetId)}</div>
          <div class="hint tech-only"><code>${escapeHtml(r.targetKind)}:${escapeHtml(r.targetId)}</code></div>
        </td>
        <td>${escapeHtml(r.summary)}</td>
        <td>${r.decisionCode ? `<span class="badge ok">${escapeHtml(zhFdlDecision(r.decisionCode))}</span>` : '-'}</td>
        <td class="nowrap">${escapeHtml(r.createdAt)}</td>
      </tr>`
      )
      .join('');

    const parentOpts = ['<option value="">独立记录（不关联历史建议）</option>']
      .concat(proposals.map((p) => `<option value="${escapeHtml(p.feedbackId)}" ${p.feedbackId === gs.fdlDecisionParent ? 'selected' : ''}>${eng ? `${escapeHtml(p.feedbackId)} · ` : ''}${escapeHtml(zhObjectKind(p.targetKind))} · ${escapeHtml(p.summary.slice(0, 22))}</option>`))
      .join('');

    root.innerHTML = `
      <div class="page-header">
        <div>
          <h1 class="page-title">只增不改反馈档案 <span class="tech-only">（FDL · Append-Only）</span></h1>
          <div class="page-subtitle">独立记录智能分析建议、质量专家审批决断与现场改善实效；系统永久留痕不可删改，严禁混入或污染生产实测台账。</div>
        </div>
        <span class="badge ok">系统永久留痕 · 只增不改</span>
      </div>

      <div class="grid-2">
        <div class="card">
          <div class="card-head"><h3>登记一条优化或处置建议 <span class="tech-only">(PROPOSAL)</span></h3></div>
          <form id="formFdlProposal" class="stack-form">
            <div class="form-row">
              <label>建议来源
                <select name="sourceActorType">
                  <option value="AI_AGENT">AI 助手</option>
                  <option value="SYSTEM">规则系统</option>
                  <option value="HUMAN">人工专家</option>
                </select>
              </label>
              <label>提出人 / 分析模块 <input name="actorId" required value="cdm-ai-advisor" /></label>
            </div>
            <div class="form-row">
              <label>关联单据类型 <select name="targetKind">${kindOpts}</select></label>
              <label>关联单据编号 <input name="targetId" required value="lot-bolt-202612" /></label>
            </div>
            <label>建议内容与原因说明 <input name="summary" required placeholder="连续 2 次高扭矩告警，建议暂停领用该批次螺栓并复检" /></label>
            <button type="submit" class="btn primary">追加写入建议</button>
          </form>
        </div>

        <div class="card">
          <div class="card-head"><h3>专家审批决断与实效复盘 <span class="tech-only">(DECISION / OUTCOME)</span></h3></div>
          <form id="formFdlDecision" class="stack-form">
            <div class="form-row">
              <label>记录类型
                <select name="recordType">
                  <option value="DECISION">人工审批决断</option>
                  <option value="OUTCOME">现场实效复盘</option>
                </select>
              </label>
              <label>审批结论
                <select name="decisionCode">
                  <option value="APPROVED">批准采纳</option>
                  <option value="REJECTED">驳回不采纳</option>
                  <option value="DEFERRED">暂缓观察</option>
                  <option value="RECORDED">已留存实效</option>
                </select>
              </label>
            </div>
            <div class="form-row">
              <label>关联原建议 <select name="parentFeedbackId">${parentOpts}</select></label>
              <label>审批 / 复盘负责人 <input name="actorId" required value="qa-lead-wang" /></label>
            </div>
            <div class="form-row">
              <label>关联单据类型 <select name="targetKind">${kindOpts}</select></label>
              <label>关联单据编号 <input name="targetId" required value="lot-bolt-202612" /></label>
            </div>
            <label>决断依据或现场改善实效 <input name="summary" required placeholder="经现场抽检确认来料超差，已批准在质量系统冻结该批次" /></label>
            <button type="submit" class="btn primary">追加写入决断记录</button>
          </form>
        </div>
      </div>

      <div class="card list-card">
        <div class="card-head">
          <h3>只增不改闭环记录流水（共 ${items.length} 条）</h3>
        </div>
        <div class="table-wrap">
          <table>
            <thead><tr><th class="tech-only">档案编码</th><th>记录类型</th><th>发起角色</th><th>关联单据</th><th>内容摘要</th><th>审批结论</th><th>登记时间</th></tr></thead>
            <tbody>${rows || '<tr><td colspan="7" class="empty-cell">尚无反馈档案记录；可在上方追加第一条建议或人工审批决断。</td></tr>'}</tbody>
          </table>
        </div>
      </div>
    `;

    el('formFdlProposal').addEventListener('submit', async (e) => {
      e.preventDefault();
      const raw = Object.fromEntries(new FormData(e.target).entries());
      try {
        const res = await apiJson('/api/v1/fdl/proposals', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(raw),
        });
        gs.fdlDecisionParent = res.record.feedbackId;
        showToast(`已追加建议记录 ${res.record.feedbackId}`);
        await refreshAll();
      } catch (err) {
        showToast(err.message, true);
      }
    });

    el('formFdlDecision').addEventListener('submit', async (e) => {
      e.preventDefault();
      const raw = Object.fromEntries(new FormData(e.target).entries());
      if (!raw.parentFeedbackId) delete raw.parentFeedbackId;
      try {
        const res = await apiJson('/api/v1/fdl/decisions', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(raw),
        });
        showToast(`已追加审批/复盘记录 ${res.record.feedbackId}（已同步审计链）`);
        await refreshAll();
      } catch (err) {
        showToast(err.message, true);
      }
    });
  }

  window.addEventListener('pointermove', (evt) => {
    if (!relDragState) return;
    if (!relDragState.moved) {
      const dist = Math.hypot(evt.clientX - relDragState.startClientX, evt.clientY - relDragState.startClientY);
      if (dist <= 5) return;
      relDragState.moved = true;
      clearTimeout(relNodeClickTimer);
      hideRuleTooltip();
      document.body.classList.add('rel-dragging');
    }
    const pt = toSvgPoint(relDragState.svgEl, evt.clientX, evt.clientY);
    const nx = Math.max(90, Math.min(1070, Math.round(pt.x + relDragState.offsetX)));
    const ny = Math.max(56, Math.min(540, Math.round(pt.y + relDragState.offsetY)));
    gs.nodePositions[relDragState.kind] = { x: nx, y: ny };
    const layersG = el('relGraphLayers');
    if (layersG) {
      const { list: positionedNodes, nodesById } = getPositionedNodes(relDragState.graph);
      layersG.innerHTML = buildRelGraphLayers(
        relDragState.graph,
        relDragState.sel,
        positionedNodes,
        nodesById,
        relDragState.focusRules
      );
    }
  });

  function finishRelDrag() {
    if (!relDragState) return;
    const wasMoved = relDragState.moved;
    relDragState = null;
    document.body.classList.remove('rel-dragging');
    if (wasMoved) {
      suppressNodeClickUntil = Date.now() + 260;
      saveNodePositions(gs.nodePositions);
      renderRelations();
    }
  }

  window.addEventListener('pointerup', finishRelDrag);
  window.addEventListener('pointercancel', finishRelDrag);

  const backdrop = el('govDrawerBackdrop');
  if (backdrop) backdrop.addEventListener('click', closeDrawer);
  document.addEventListener('keydown', (evt) => {
    if (evt.key === 'Escape' && gs.drawer) {
      closeDrawer();
    }
  });
  ['btnViewBusiness', 'btnViewEngineering'].forEach((btnId) => {
    const btn = el(btnId);
    if (btn) {
      btn.addEventListener('click', () => {
        setTimeout(() => {
          if (gs.modelsData && gs.govData) {
            renderAll();
            if (gs.drawer) renderDrawer();
          }
        }, 0);
      });
    }
  });

  window.Gov = {
    load,
    onShow: async function () {
      if (!gs.modelsData || !gs.govData) {
        await load();
        return;
      }
      renderAll();
    },
  };
})();
