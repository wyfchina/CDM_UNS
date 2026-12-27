/* PC-1 治理变更审批闭环 + PC-3 专业系统接入工作台（统一使用全局 apiJson / 身份上下文 / ApiError）。 */
(function () {
  'use strict';

  const UI = window.UI;
  const esc = UI.esc;

  const CHANGE_RISK_LABELS = { HIGH: '高风险', MEDIUM: '中风险', LOW: '低风险', NONE: '无变更影响' };
  const DATA_ORIGIN_LABELS = { synthetic_demo: '模拟演示数据', simulation: '仿真数据', production: '生产数据', integration_dataset: '接入数据集' };
  const QUARANTINE_STAGE_LABELS = {
    SYNC_INGEST: '同步接收被拒绝',
    MAPPING_TARGET_KIND: '映射目标类型无法识别',
    MAPPING_VALIDATION: '映射字段校验未通过',
    MAPPING_EXECUTE: '映射转换未通过',
    CANDIDATE_PROMOTE: '候选提升被拒绝',
    ASSEMBLY_COMPUTED_READONLY: '自动计算字段只读拦截',
    ASSEMBLY_AUTHORITY: '字段权威范围拦截',
    ASSEMBLY_GROUP_INCOMPLETE: '字段组必填内容不完整',
    ASSEMBLY_CONFLICT_LOCK: '对象存在待裁决冲突',
    ASSEMBLY_TERMINAL_STATE: '终态对象禁止改版',
    ASSEMBLY_VERSION_FORMAT: '来源版本格式不符合要求',
    ASSEMBLY_STALE_VERSION: '来源版本过旧被拦截',
    ASSEMBLY_CONTENT_CONFLICT: '同版本内容冲突已隔离',
    ASSEMBLY_ORIGIN_MIX: '生产与仿真数据混拼被拦截',
    ASSEMBLY_BASELINE_CONFLICT: '与既有正式对象不一致',
    ASSEMBLY_PROMOTION_VALIDATION: '正式修订落库校验未通过',
    ASSEMBLY_COMPUTED_EVAL: '自动计算字段求值失败',
    ASSEMBLY_RESOLVE_CONFLICT: '冲突裁决未完成',
  };
  const QUARANTINE_STATUS_LABELS = { OPEN: '待处理', RESOLVED: '已处理', CLOSED: '已关闭' };
  const DATASET_IDENTITY_LABELS = { ACCEPTED: '已接收', DUPLICATE: '重复已拦截', REJECTED: '已拒绝', CONFLICT: '冲突已隔离' };

  const state = {
    // 治理变更
    changes: [],
    changesError: null,
    changesLoaded: false,
    selectedChangeId: '',
    selectedChange: null,
    changeDetailError: null,
    newChangeOpen: false,
    changeBusy: false,
    changeActionError: null,
    changeActionMessage: '',
    changeForm: { title: '', description: '', requestedBy: '', targetVersion: '' },
    changeAction: { effectiveFrom: '', backupName: '' },
    // 专业系统接入
    integrationTab: 'connectors',
    integrationLoaded: false,
    sectionLoaded: { connectors: false, calls: false, datasets: false, mappings: false, candidates: false, analysis: false },
    connectors: [],
    calls: [],
    datasets: [],
    mappings: [],
    candidates: [],
    assemblies: [],
    selectedAssemblyKey: '',
    selectedAssemblyDetail: null,
    assemblyDetailError: null,
    assemblyReason: '',
    assemblyResolveKey: '',
    assemblyBusy: false,
    assemblyActionError: null,
    assemblyActionMessage: '',
    candidateActionMessage: '',
    candidateQuarantineId: '',
    quarantine: [],
    batches: [],
    analysis: null,
    errors: {},
    actionError: null,
    actionMessage: '',
    // 健康检查
    healthResults: {},
    healthBusy: {},
    // 调用
    selectedCallId: '',
    selectedCall: null,
    callDetailError: null,
    callActionError: null,
    callActionNote: '',
    callReconcileResolution: 'SUCCEEDED',
    callReconcileResponse: '',
    callForm: { connectorId: '', operation: 'read-work-orders', idempotencyKey: `ui-call-${Date.now()}`, payload: '{}', maxAttempts: 3 },
    callResult: null,
    callResultError: null,
    // 数据集与同步
    datasetForm: { connectorId: '', sourceRecordId: '', sourceVersion: '1', payload: '{}' },
    datasetBusy: false,
    datasetFormError: null,
    datasetFormMessage: '',
    syncConnectorId: '',
    syncCursor: null,
    syncCursorError: null,
    syncBusy: false,
    syncResult: null,
    syncError: null,
    // 映射
    mappingForm: { connectorId: '', sourcePath: '', targetKind: 'WorkOrder', targetField: '', mappingVersion: 'v1', transform: '{}', enumMap: '{}' },
    mappingValidation: null,
    mappingValidationError: null,
    mappingBusy: false,
    mappingExecuteForm: { connectorId: '', mappingVersion: 'v1' },
    mappingExecuteResult: null,
    mappingExecuteError: null,
    // 候选
    selectedCandidateId: '',
    selectedCandidate: null,
    candidateError: null,
    candidateBusy: false,
  };

  function identity() {
    return window.Identity ? window.Identity.getIdentity() : { actorId: 'operator-1', role: 'operator' };
  }

  function roleLabel(roleId) {
    return window.Identity ? window.Identity.roleDisplayName(roleId) : (zhRoleLabel(roleId) || roleId || '-');
  }

  function actorPayload(payload = {}) {
    return window.Identity ? window.Identity.withActor(payload, true) : { ...payload, actor: 'operator-1', role: 'operator' };
  }

  function friendlyAssemblyError(err) {
    const code = err && err.errorCode;
    const mapped = code && typeof I18N_ZH !== 'undefined' && I18N_ZH.assemblyError
      ? I18N_ZH.assemblyError[code]
      : '';
    return mapped ? Object.assign({}, err, { message: mapped }) : err;
  }

  function actorOnly(payload = {}) {
    return window.Identity ? window.Identity.withActor(payload, false) : { ...payload, actor: 'operator-1' };
  }

  function valueOf(formEl) {
    return Object.fromEntries(new FormData(formEl).entries());
  }

  function parseJsonObject(text, label) {
    if (!String(text || '').trim()) return {};
    let parsed;
    try {
      parsed = JSON.parse(text);
    } catch (_) {
      throw new Error(`${label}不是有效的 JSON，请检查格式后重试。`);
    }
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
      throw new Error(`${label}必须是 JSON 对象。`);
    }
    return parsed;
  }

  const KNOWN_SYSTEM_KINDS = ['ERP', 'PLM', 'MES', 'WMS', 'QMS', 'CDM_UNS'];

  function normalizeSystemKind(raw) {
    const code = String(raw || '').trim().toUpperCase();
    return KNOWN_SYSTEM_KINDS.includes(code) ? code : '';
  }

  function inferSystemKind(record) {
    if (!record || typeof record !== 'object') return '';
    const reg = record.connectorId ? connectorById(record.connectorId) : null;
    if (reg && reg.systemKind) {
      const fromReg = normalizeSystemKind(reg.systemKind);
      if (fromReg) return fromReg;
    }
    const payload = (record.payload && typeof record.payload === 'object') ? record.payload : {};
    const directCandidates = [
      record.sourceSystem,
      payload.sourceSystem,
      payload.candidate && payload.candidate.sourceSystem,
      record.candidate && record.candidate.sourceSystem,
    ];
    for (const candidate of directCandidates) {
      const normalized = normalizeSystemKind(candidate);
      if (normalized) return normalized;
    }
    const groupId = String(payload.groupId || record.groupId || '').trim().toLowerCase();
    if (groupId) {
      const prefix = groupId.split('_')[0];
      const fromGroup = normalizeSystemKind(prefix);
      if (fromGroup) return fromGroup;
    }
    const hints = [
      record.sourceLocation && record.sourceLocation.sourceDb,
      payload.sourceLocation && payload.sourceLocation.sourceDb,
      record.connectorId,
    ];
    for (const hint of hints) {
      const text = String(hint || '').toLowerCase();
      if (!text) continue;
      for (const code of ['erp', 'plm', 'mes', 'wms', 'qms']) {
        if (new RegExp(`(^|[^a-z])${code}([^a-z]|$)`).test(text)) {
          return code.toUpperCase();
        }
      }
    }
    return '';
  }

  function systemDisplayLabel(systemKind) {
    const code = normalizeSystemKind(systemKind);
    if (!code) return '';
    const label = code === 'CDM_UNS' ? '本平台' : zhSystemKind(code);
    return `${label}（${code}）`;
  }

  function connectorById(connectorId) {
    return state.connectors.find((item) => item.connectorId === connectorId) || null;
  }

  function connectorLabel(connectorId, connector = null, record = null) {
    const item = connector || connectorById(connectorId);
    if (!item) {
      const inferred = inferSystemKind(record || { connectorId });
      if (inferred) {
        const label = inferred === 'CDM_UNS' ? '本平台' : zhSystemKind(inferred);
        return `${label}（${inferred} · 历史连接）`;
      }
      return '未登记连接器';
    }
    const kind = zhSystemKind(item.systemKind || 'UNKNOWN');
    const sameKind = state.connectors.filter((c) => c.systemKind === item.systemKind);
    const index = sameKind.findIndex((c) => c.connectorId === item.connectorId) + 1;
    return sameKind.length > 1 ? `${kind}接入 ${index}` : `${kind}接入`;
  }

  function connectorOptions(selectedId, { placeholder = '请选择连接器' } = {}) {
    const options = [`<option value="">${esc(placeholder)}</option>`];
    state.connectors.forEach((connector) => {
      options.push(`<option value="${esc(connector.connectorId)}"${connector.connectorId === selectedId ? ' selected' : ''}>${esc(connectorLabel(connector.connectorId, connector))}</option>`);
    });
    return options.join('');
  }

  function objectKindLabel(kind) {
    const mapped = zhObjectKind(kind);
    return mapped && mapped !== kind ? mapped : '业务对象';
  }

  function objectKindOptions(selected) {
    const kinds = Object.keys((window.I18N_ZH && I18N_ZH.objectKind) || {});
    const list = kinds.length ? kinds : ['WorkOrder', 'ProductSN', 'MaterialLot', 'OperationExecution', 'InspectionRecord', 'QualityGateRelease'];
    return list.map((kind) => `<option value="${esc(kind)}"${kind === selected ? ' selected' : ''}>${esc(objectKindLabel(kind))}</option>`).join('');
  }

  function changeRiskLabel(level) {
    return CHANGE_RISK_LABELS[String(level || '').toUpperCase()] || '风险待确认';
  }

  function changeStatusBadge(status) {
    return UI.badge(zhGovernanceStatus(status), UI.statusTone(status));
  }

  function integrationOperationLabel(operation) {
    return window.zhIntegrationOperation ? zhIntegrationOperation(operation) : '外部系统调用';
  }

  function dataOriginLabel(value) {
    return DATA_ORIGIN_LABELS[String(value || '')] || '业务来源数据';
  }

  function quarantineStageLabel(value) {
    return QUARANTINE_STAGE_LABELS[String(value || '')] || '数据隔离待核对';
  }

  function quarantineStatusLabel(value) {
    return QUARANTINE_STATUS_LABELS[String(value || '').toUpperCase()] || '待处理';
  }

  function diffSummaryText(differences) {
    if (!differences || typeof differences !== 'object') return '';
    const parts = [];
    Object.entries(differences).forEach(([field, diff]) => {
      if (!diff || typeof diff !== 'object') return;
      const oldVal = Object.prototype.hasOwnProperty.call(diff, 'active')
        ? diff.active
        : diff.baseline;
      const newVal = diff.incoming;
      parts.push(`${zhAssemblyField(field)}：${assemblyValueText(field, oldVal)} → ${assemblyValueText(field, newVal)}`);
    });
    return parts.join('；');
  }

  function quarantineReasonLabel(item) {
    const code = item && item.errorCode;
    const assemblyErrors = (typeof I18N_ZH !== 'undefined' && I18N_ZH.assemblyError) || {};
    let baseReason = '数据需人工核对';
    if (code && assemblyErrors[code]) baseReason = assemblyErrors[code];
    else if (item && item.stage && QUARANTINE_STAGE_LABELS[item.stage]) baseReason = QUARANTINE_STAGE_LABELS[item.stage];

    const payload = (item && item.payload && typeof item.payload === 'object') ? item.payload : {};
    const prefixes = [];
    const sysCode = inferSystemKind(item);
    if (sysCode) prefixes.push(systemDisplayLabel(sysCode));
    if (payload.groupId) prefixes.push(zhAssemblyGroup(payload.groupId));
    const head = prefixes.length ? `${prefixes.join(' · ')}：${baseReason}` : baseReason;
    const diffText = diffSummaryText(payload.differences);
    return diffText ? `${head}（${diffText}）` : head;
  }

  function datasetIdentityLabel(value) {
    return DATASET_IDENTITY_LABELS[String(value || '').toUpperCase()] || '已接收';
  }

  function assemblyGroupReady(assembly, groupId) {
    const present = Array.isArray(assembly && assembly.presentGroups) ? assembly.presentGroups : [];
    return present.includes(groupId);
  }

  function assemblyValueText(field, value) {
    if (value == null || value === '') return '—';
    if (Array.isArray(value)) return `共 ${value.length} 项`;
    if (typeof value === 'object') return '业务对象（见技术详情）';
    if (typeof value === 'boolean') return value ? '是' : '否';
    if (field === 'orderStatus' && typeof zhOrderStatus === 'function') return zhOrderStatus(value);
    if (field === 'receivedAt') return UI.fmtTime(value);
    if (field === 'frozenToleranceSha256' && /^[0-9a-f]{64}$/i.test(String(value))) {
      const text = String(value);
      return `${text.slice(0, 12)}…${text.slice(-8)}`;
    }
    return String(value);
  }

  function assemblySourceText(meta) {
    if (!meta || !meta.originMode) return '来源待确认';
    if (meta.originMode === 'INBOUND_CONTRIBUTION' || meta.originMode === 'CONTROLLED_ACTION') {
      const sys = String(meta.sourceSystem || '').trim().toUpperCase();
      if (sys) {
        return `${sys} ${meta.originMode === 'INBOUND_CONTRIBUTION' ? '权威写入' : '受控动作写入'}`;
      }
    }
    return zhAssemblyOriginMode(meta.originMode);
  }

  function assemblyFieldValue(detail, fieldName) {
    const prov = detail && detail.latestProvenance ? detail.latestProvenance : null;
    const computed = (detail && detail.latestComputedFields) || {};
    if (Object.prototype.hasOwnProperty.call(computed, fieldName)) return computed[fieldName];
    const contributions = Array.isArray(detail && detail.contributions) ? detail.contributions : [];
    for (const item of contributions) {
      if (item.status !== 'ACTIVE') continue;
      const fields = item.fields && typeof item.fields === 'object' ? item.fields : {};
      if (Object.prototype.hasOwnProperty.call(fields, fieldName)) return fields[fieldName];
    }
    const official = detail && detail.latestOfficialObject;
    if (official && Object.prototype.hasOwnProperty.call(official, fieldName)) return official[fieldName];
    if (prov && prov.fieldProvenance && prov.fieldProvenance[fieldName]) {
      const source = prov.fieldProvenance[fieldName];
      return source.sourceValue != null ? source.sourceValue : '以正式修订为准';
    }
    return '以正式修订为准';
  }

  function validationSummaryHtml(validation, fallbackError = null) {
    if (fallbackError) return UI.errorBox(fallbackError);
    if (!validation) return '';
    if (validation.passed) {
      return `<div class="kv-box ok-box"><strong>校验通过：</strong>映射配置符合目标对象字段规则。</div>`;
    }
    const errors = Array.isArray(validation.errors) ? validation.errors : [];
    const issues = Array.isArray(validation.issues) ? validation.issues : [];
    const all = errors.length ? errors : issues;
    const items = all.length ? `<ul class="gap-list">${all.map((item) => {
      const field = item.field || (item.path || '');
      const message = item.message || item.code || '配置项不符合要求';
      return `<li>${esc(message)}${field ? `<span class="tech-only"> · <code>${esc(field)}</code></span>` : ''}</li>`;
    }).join('')}</ul>` : '<div class="hint">存在未展开的校验问题，请查看技术明细。</div>';
    return `<div class="kv-box danger-box">
      <div><strong>校验未通过（共 ${esc(all.length)} 项）：</strong>请逐项修正映射配置后重新校验。</div>
      ${items}
      ${UI.tech('查看映射校验原始返回', UI.techJson('映射校验结果', validation))}
    </div>`;
  }

  function summarizeImpact(impact) {
    const data = impact && typeof impact === 'object' ? impact : {};
    const sections = Array.isArray(data.affectedSections) ? data.affectedSections : [];
    const items = Array.isArray(data.items) ? data.items : [];
    if (!sections.length && !items.length) return '未检测到配置差异';
    const labels = sections.map((section) => {
      const mapped = zhSection(section);
      return mapped && mapped !== section ? mapped : '配置项';
    });
    return labels.length ? `涉及 ${labels.join('、')}` : `涉及 ${items.length} 项配置调整`;
  }

  function backupNamesFor(change) {
    const container = change && (change.publishResult || change.rollbackResult || {});
    const backups = Array.isArray(container.backups) ? container.backups : [];
    return backups.map((item) => {
      if (typeof item === 'string') return item;
      return item.backupName || item.name || item.backup || '';
    }).filter(Boolean);
  }

  // ======================================================================
  // PC-1 治理变更审批闭环
  // ======================================================================
  function decorateGovernanceError(err) {
    if (!err || typeof err !== 'object') return err;
    const raw = err.detail || err.message || '';
    let friendly = '';
    if (err.status === 403) return err; // ApiError 已带角色切换提示
    if (/审批角色不符合/.test(raw)) friendly = '当前身份不是该变更单要求的审批角色，请切换为治理审批人或对应审批岗位后重试。';
    else if (/只有 SUBMITTED/.test(raw)) friendly = '该变更单当前不是待审批状态，不能重复审批。';
    else if (/只有 APPROVED/.test(raw)) friendly = '该变更单当前不是已批准待应用状态，不能应用。';
    else if (/只有 SCHEDULED/.test(raw)) friendly = '该变更单尚未进入待激活状态，不能激活。';
    else if (/只有已生效/.test(raw)) friendly = '只有已生效的变更单可以回滚。';
    else if (/关联草稿已变化|STALE/i.test(raw)) friendly = '关联配置草稿已发生变化，变更单已失效并标记为需重审；请重新创建变更单并审批。';
    else if (/契约兼容性/.test(raw)) friendly = '变更未通过契约兼容性门禁，请先处理兼容问题后重新创建变更单。';
    else if (/回滚失败/.test(raw)) friendly = '回滚未成功，请核对备份名称与备份文件后重试。';
    else if (/审批角色/.test(raw)) friendly = '当前身份不符合该变更单的审批角色要求，请切换角色后重试。';
    if (friendly) {
      err.detail = raw;
      err.message = friendly;
    }
    return err;
  }

  function changeTable() {
    if (state.changesError) return UI.errorBox(state.changesError);
    if (!state.changes.length) return UI.empty('还没有治理变更单', '点击「新建变更单」发起一条受控变更，随后按审批、应用、激活或回滚顺序处理。');
    return `<div class="table-wrap"><table class="data-table">
      <thead><tr><th>变更标题</th><th>状态</th><th>申请人</th><th>审批角色</th><th>生效时间</th><th>影响范围</th><th>操作</th></tr></thead>
      <tbody>${state.changes.map((change) => {
        const selected = change.changeId === state.selectedChangeId;
        return `<tr class="${selected ? 'row-selected' : ''}">
          <td><strong>${esc(change.title || '未命名变更')}</strong><div class="hint"><span class="tech-only">${esc(change.changeId || '')}</span></div></td>
          <td>${changeStatusBadge(change.status)}</td>
          <td>${esc(change.requestedBy || '-')}</td>
          <td>${esc(roleLabel(change.approvalRole))}</td>
          <td>${esc(change.effectiveFrom ? UI.fmtTime(change.effectiveFrom) : '审批时确定')}</td>
          <td>${esc(summarizeImpact(change.impact))}</td>
          <td><button type="button" class="btn secondary sm" data-change-id="${esc(change.changeId)}">${selected ? '查看中' : '查看详情'}</button></td>
        </tr>`;
      }).join('')}</tbody>
    </table></div>`;
  }

  function renderChangeDetail() {
    if (state.changeDetailError) return `<div class="card">${UI.errorBox(state.changeDetailError)}</div>`;
    const change = state.selectedChange;
    if (!change) return `<div class="card"><div class="card-head"><h3>变更单详情</h3></div>${UI.empty('选择一条变更单查看详情、影响范围与审批记录')}</div>`;
    const status = change.status;
    const impact = change.impact || {};
    const compatibility = change.compatibility || {};
    const sections = Array.isArray(impact.affectedSections) ? impact.affectedSections : [];
    const impactRows = Array.isArray(impact.items) ? impact.items : [];
    const backupNames = backupNamesFor(change);
    const identityNow = identity();
    const canApprove = status === 'SUBMITTED';
    const canApply = status === 'APPROVED';
    const canActivate = status === 'SCHEDULED';
    const canRollback = status === 'EFFECTIVE';

    const impactList = impactRows.length ? `<ul class="gap-list">${impactRows.map((item) => {
      const sec = zhSection(item.section);
      return `<li>${esc(sec && sec !== item.section ? sec : '配置项')}：${esc(item.beforeCount ?? '-')} 项 → ${esc(item.afterCount ?? '-')} 项</li>`;
    }).join('')}</ul>` : `<div class="hint">当前草稿与运行配置一致，未检测到配置项增减。</div>`;

    let actionArea = '';
    if (canApprove) {
      actionArea = `<div class="change-action-box">
        <div class="card-head"><h3>审批变更单</h3><span class="hint">当前身份：${esc(roleLabel(identityNow.role))} · 要求审批角色：${esc(roleLabel(change.approvalRole))}</span></div>
        <p class="hint">审批通过后变更单进入「已批准待应用」；若审批角色不匹配，后端会拒绝并保留原状态。</p>
        <div class="lot-sync-row">
          <label class="field-label" style="flex:1;min-width:220px;">计划生效时间（可选）
            <input id="govEffectiveFrom" value="${esc(state.changeAction.effectiveFrom)}" placeholder="留空表示批准后可由具备权限的角色立即应用；例如 2026-12-31T08:00:00Z" />
          </label>
          <button type="button" class="btn primary" id="btnGovApprove" ${state.changeBusy ? 'disabled' : ''}>审批通过</button>
        </div>
      </div>`;
    } else if (canApply) {
      actionArea = `<div class="change-action-box">
        <div class="card-head"><h3>应用变更</h3><span class="hint">当前身份：${esc(roleLabel(identityNow.role))}</span></div>
        <p class="hint">应用会将已批准变更的配置草稿发布为生效配置；若草稿在审批后发生变化，变更单会被标记为需重审并拒绝应用。</p>
        <button type="button" class="btn primary" id="btnGovApply" ${state.changeBusy ? 'disabled' : ''}>应用变更</button>
      </div>`;
    } else if (canActivate) {
      actionArea = `<div class="change-action-box">
        <div class="card-head"><h3>激活定时变更</h3><span class="hint">当前身份：${esc(roleLabel(identityNow.role))}</span></div>
        <p class="hint">该变更已排期，点击激活后立即发布生效配置并写入审计。</p>
        <button type="button" class="btn primary" id="btnGovActivate" ${state.changeBusy ? 'disabled' : ''}>激活定时变更</button>
      </div>`;
    } else if (canRollback) {
      actionArea = `<div class="change-action-box">
        <div class="card-head"><h3>回滚已生效变更</h3><span class="hint">当前身份：${esc(roleLabel(identityNow.role))}</span></div>
        <p class="hint">回滚会恢复发布前备份的配置；请确认备份名称并二次确认，系统将保留回滚审计记录。</p>
        <div class="lot-sync-row">
          <label class="field-label" style="flex:1;min-width:240px;">回滚备份名称
            <input id="govRollbackBackup" list="govRollbackBackupList" value="${esc(state.changeAction.backupName || (backupNames[0] || ''))}" placeholder="输入或选择发布前备份名称" />
            <datalist id="govRollbackBackupList">${backupNames.map((name) => `<option value="${esc(name)}"></option>`).join('')}</datalist>
          </label>
          <button type="button" class="btn danger" id="btnGovRollback" ${state.changeBusy ? 'disabled' : ''}>确认回滚</button>
        </div>
        ${backupNames.length ? `<div class="hint">本次发布可用备份：${esc(backupNames.join('、'))}</div>` : '<div class="hint">当前回执未列明备份名称；可在「配置变更与回滚」页面查看历史快照名称。</div>'}
      </div>`;
    } else if (status === 'ROLLED_BACK') {
      actionArea = `<div class="kv-box"><strong>变更已回滚：</strong>${esc(UI.fmtTime(change.rolledBackAt))} · 操作人：${esc(change.rolledBackBy || '-')}</div>`;
    } else if (status === 'STALE') {
      actionArea = `<div class="kv-box danger-box"><strong>变更单需要重审：</strong>关联草稿已发生变化，原快照失效。请重新创建变更单并完成审批，不要继续使用旧变更单。</div>`;
    }

    return `<div class="card">
      <div class="card-head">
        <h3>变更单详情：${esc(change.title || '未命名变更')}</h3>
        <div class="actions-inline">${changeStatusBadge(status)}<span class="tech-only"><code>${esc(change.changeId || '')}</code></span></div>
      </div>
      <div class="kv-box">
        <div><strong>变更说明：</strong>${esc(change.description || '未填写说明')}</div>
        <div><strong>提出人：</strong>${esc(change.requestedBy || '-')} · <strong>提出时间：</strong>${esc(UI.fmtTime(change.createdAt))} · <strong>要求审批角色：</strong>${esc(roleLabel(change.approvalRole))}</div>
        <div><strong>目标配置版本：</strong>${esc(change.targetVersion || '-')} · <strong>计划生效时间：</strong>${esc(change.effectiveFrom ? UI.fmtTime(change.effectiveFrom) : '未设置')}</div>
        <div><strong>审批记录：</strong>${change.approvedBy ? `${esc(change.approvedBy)} 于 ${esc(UI.fmtTime(change.approvedAt))} 审批通过` : '尚未审批'}</div>
        <div><strong>应用与激活：</strong>${change.appliedAt ? `应用于 ${esc(UI.fmtTime(change.appliedAt))}` : '尚未应用'}${change.activatedAt ? ` · 激活于 ${esc(UI.fmtTime(change.activatedAt))}（${esc(change.activatedBy || '-')}）` : ''}${change.rolledBackAt ? ` · 回滚于 ${esc(UI.fmtTime(change.rolledBackAt))}（${esc(change.rolledBackBy || '-')}）` : ''}</div>
        ${change.rolledBackAt ? `<div><strong>回滚备份：</strong>${esc(change.rollbackBackup || '-')}</div>` : ''}
      </div>
      <div class="grid-2" style="margin-top:10px;">
        <div>
          <div><strong>影响范围：</strong>${esc(changeRiskLabel(impact.riskLevel))} · ${esc(summarizeImpact(impact))}</div>
          ${impactList}
        </div>
        <div>
          <div><strong>契约兼容性：</strong>${compatibility.passed === false ? UI.badge('存在兼容性问题', 'danger') : UI.badge('兼容性检查通过', 'ok')}</div>
          ${Array.isArray(compatibility.issues) && compatibility.issues.length ? `<ul class="gap-list">${compatibility.issues.map((issue) => {
            const text = issue.code === 'E_TOPIC_CONTRACT_REMOVED'
              ? '移除了已发布的主题契约，需确认下游订阅方不受影响'
              : issue.code === 'E_PROD_DIRECT_CHANGE'
                ? '生产环境不能直接应用非生产草稿'
                : '兼容性检查未通过，请核对变更内容';
            return `<li>${esc(text)}<span class="tech-only"> <code>${esc(issue.code || '')}</code></span></li>`;
          }).join('')}</ul>` : '<div class="hint">未发现契约兼容性问题。</div>'}
          ${Array.isArray(impact.checks) && impact.checks.length ? `<div class="hint" style="margin-top:6px;">发布前核对：${esc(impact.checks.join('；'))}</div>` : ''}
        </div>
      </div>
      ${UI.tech('查看变更单快照哈希与审计技术明细', `
        <div>变更编号：<code>${esc(change.changeId || '-')}</code> · 草稿快照哈希：<code>${esc(change.draftSha256 || '-')}</code></div>
        <div>审批角色：<code>${esc(change.approvalRole || '-')}</code> · 回滚备份：<code>${esc(change.rollbackBackup || '-')}</code></div>
        ${UI.techJson('变更单原始数据', change)}
      `)}
      ${state.changeActionError ? `<div style="margin-top:10px;">${UI.errorBox(state.changeActionError)}</div>` : ''}
      ${state.changeActionMessage ? `<div class="kv-box ok-box" style="margin-top:10px;">${esc(state.changeActionMessage)}</div>` : ''}
      ${actionArea}
    </div>`;
  }

  function renderChanges() {
    const root = document.getElementById('govChangesRoot');
    if (!root) return;
    const identityNow = identity();
    root.innerHTML = `
      <div class="page-header">
        <div>
          <h1 class="page-title">变更与生效（治理变更单）</h1>
          <p class="page-subtitle">管理治理变更单的创建、审批、应用、激活与回滚；与「配置变更与回滚」不同，这里保留完整的审批快照与治理审计链路。</p>
        </div>
        <div class="actions-inline">
          <span class="hint">当前身份：${esc(roleLabel(identityNow.role))}（${esc(identityNow.actorId)}）</span>
          <button type="button" class="btn secondary" id="btnGovRefreshChanges">刷新变更单</button>
          <button type="button" class="btn primary" id="btnGovNewChange">＋ 新建变更单</button>
        </div>
      </div>
      <div id="govNewChangeForm" class="card ${state.newChangeOpen ? '' : 'hidden'}">
        <div class="card-head"><h3>新建治理变更单</h3><button type="button" class="btn secondary sm" id="btnGovCancelChange">收起</button></div>
        <form id="formGovNewChange" class="form-grid">
          <label>变更标题<input name="title" value="${esc(state.changeForm.title)}" required placeholder="例如：调整质量门放行规则" /></label>
          <label>申请人<input name="requestedBy" value="${esc(state.changeForm.requestedBy || identityNow.actorId)}" required placeholder="默认使用当前身份标识" /></label>
          <label>目标配置版本（可选）<input name="targetVersion" value="${esc(state.changeForm.targetVersion)}" placeholder="留空由系统生成" /></label>
          <label class="span-2">变更说明<textarea name="description" rows="3" placeholder="说明变更目的、影响范围和验证方式">${esc(state.changeForm.description)}</textarea></label>
          <div class="span-2 actions-inline">
            <button type="submit" class="btn primary" ${state.changeBusy ? 'disabled' : ''}>提交变更单</button>
            <span class="hint">提交后会固定当前草稿快照哈希；后续草稿变化会使变更单进入需重审状态。</span>
          </div>
        </form>
      </div>
      <div class="card">
        <div class="card-head"><h3>变更单列表</h3><span class="hint">共 ${state.changes.length} 项</span></div>
        ${changeTable()}
      </div>
      ${renderChangeDetail()}
      ${UI.boundaryNote()}
    `;
    UI.refreshTechDetails();
  }

  async function loadChanges({ preserveSelection = true } = {}) {
    try {
      const data = await apiJson('/api/v1/governance/change-requests');
      state.changes = Array.isArray(data.items) ? data.items : (Array.isArray(data.changeRequests) ? data.changeRequests : []);
      state.changesError = null;
    } catch (err) {
      state.changesError = err;
      state.changes = [];
    }
    state.changesLoaded = true;
    if (!preserveSelection) {
      state.selectedChangeId = '';
      state.selectedChange = null;
    }
    if (state.selectedChangeId) {
      const found = state.changes.find((item) => item.changeId === state.selectedChangeId);
      if (found) {
        state.selectedChange = state.selectedChange && state.selectedChange.changeId === found.changeId ? { ...found, ...state.selectedChange } : found;
      } else {
        state.selectedChangeId = '';
        state.selectedChange = null;
      }
    }
    if (!state.selectedChangeId && state.changes.length) {
      state.selectedChangeId = state.changes[0].changeId;
      state.selectedChange = state.changes[0];
    }
  }

  async function loadChangeDetail(changeId) {
    if (!changeId) return;
    state.selectedChangeId = changeId;
    state.changeDetailError = null;
    state.changeActionError = null;
    state.changeActionMessage = '';
    try {
      const data = await apiJson(`/api/v1/governance/change-requests/${encodeURIComponent(changeId)}`);
      state.selectedChange = data.changeRequest || state.changes.find((item) => item.changeId === changeId) || null;
      state.changeAction.backupName = '';
    } catch (err) {
      state.changeDetailError = err;
      state.selectedChange = state.changes.find((item) => item.changeId === changeId) || null;
    }
    renderChanges();
  }

  async function createChangeRequest(formEl) {
    const data = valueOf(formEl);
    const title = String(data.title || '').trim();
    const current = identity();
    const requestedBy = String(data.requestedBy || '').trim() || current.actorId;
    if (!title) {
      state.changeActionError = new Error('请填写变更标题。');
      renderChanges();
      return;
    }
    state.changeBusy = true;
    state.changeActionError = null;
    state.changeActionMessage = '';
    renderChanges();
    try {
      const body = { title, description: String(data.description || '').trim(), requestedBy };
      if (String(data.targetVersion || '').trim()) body.targetVersion = String(data.targetVersion).trim();
      const result = await apiJson('/api/v1/governance/change-requests', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
      const created = result.changeRequest || result;
      state.changeForm = { title: '', description: '', requestedBy: '', targetVersion: '' };
      state.newChangeOpen = false;
      state.selectedChangeId = created.changeId || '';
      state.selectedChange = created;
      state.changeActionMessage = '变更单已提交，等待审批。';
      window.showToast?.(state.changeActionMessage);
      state.changeBusy = false;
      await loadChanges({ preserveSelection: true });
      if (state.selectedChangeId) await loadChangeDetail(state.selectedChangeId);
    } catch (err) {
      state.changeBusy = false;
      state.changeActionError = decorateGovernanceError(err);
      window.showToast?.(`变更单提交失败：${err.message}`, true);
      renderChanges();
    }
  }

  async function runChangeAction(action) {
    const change = state.selectedChange;
    if (!change) return;
    const changeId = change.changeId;
    const current = identity();
    const confirmText = {
      approve: '确认审批通过该治理变更单？',
      apply: '确认应用该已批准变更并发布配置草稿？',
      activate: '确认立即激活该定时变更并发布配置？',
      rollback: '确认回滚该已生效变更？回滚会恢复发布前配置并写入审计。',
    }[action];
    if (!window.confirm(`${confirmText}\n当前身份：${roleLabel(current.role)}（${current.actorId}）`)) return;

    let body;
    if (action === 'approve') {
      body = actorPayload({ effectiveFrom: (state.changeAction.effectiveFrom || '').trim() || null });
    } else if (action === 'rollback') {
      const backupName = (state.changeAction.backupName || '').trim();
      if (!backupName) {
        state.changeActionError = new Error('请先填写或选择回滚备份名称。');
        state.changeActionMessage = '';
        renderChanges();
        return;
      }
      body = actorPayload({ backupName });
    } else {
      body = actorPayload({});
    }
    state.changeBusy = true;
    state.changeActionError = null;
    state.changeActionMessage = '';
    renderChanges();
    const endpointBase = `/api/v1/governance/change-requests/${encodeURIComponent(changeId)}`;
    let endpoint;
    if (action === 'approve') endpoint = `${endpointBase}/approve`;
    else if (action === 'apply') endpoint = `${endpointBase}/apply`;
    else if (action === 'activate') endpoint = `${endpointBase}/activate`;
    else endpoint = `${endpointBase}/rollback`;
    try {
      const result = await apiJson(endpoint, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
      const updated = result.changeRequest || result;
      state.selectedChange = { ...(state.selectedChange || {}), ...updated };
      state.selectedChangeId = updated.changeId || changeId;
      state.changeActionMessage = {
        approve: '变更单已审批通过，下一步可应用变更。',
        apply: updated.status === 'SCHEDULED' ? '变更已按计划时间排期，等待激活。' : '变更已应用并生效。',
        activate: '定时变更已激活并生效。',
        rollback: '变更已回滚并保留审计记录。',
      }[action];
      if (body.backupName) state.changeAction.backupName = body.backupName;
      window.showToast?.(state.changeActionMessage);
      state.changeBusy = false;
      await loadChanges({ preserveSelection: true });
      renderChanges();
    } catch (err) {
      state.changeBusy = false;
      state.changeActionError = decorateGovernanceError(err);
      window.showToast?.(`变更操作未完成：${err.message}`, true);
      // 409 冲突后重新读取服务端状态，绝不覆盖旧状态为成功
      await loadChanges({ preserveSelection: true });
      renderChanges();
    }
  }

  // ======================================================================
  // PC-3 专业系统接入工作台
  // ======================================================================
  function integrationErrorBox(section) {
    const err = state.errors && state.errors[section];
    return err ? UI.errorBox(err) : '';
  }

  function renderIntegrationHeader() {
    const identityNow = identity();
    const tabs = [
      ['connectors', '连接器与健康'],
      ['calls', '调用与对账'],
      ['datasets', '数据集与同步'],
      ['mappings', '映射工作台'],
      ['candidates', '候选与隔离'],
      ['analysis', '接入即分析'],
    ];
    return `<div class="page-header">
      <div>
        <h1 class="page-title">专业系统接入</h1>
        <p class="page-subtitle">在治理工作面统一管理连接器健康、外部调用与人工核对、数据集与增量同步、映射校验确认执行、只读候选提升与隔离区。</p>
      </div>
      <div class="actions-inline">
        <span class="hint">当前身份：${esc(roleLabel(identityNow.role))}（${esc(identityNow.actorId)}）</span>
        <button type="button" class="btn secondary" id="btnGovRefreshIntegrations">刷新当前页</button>
      </div>
    </div>
    <div class="seg gov-integration-tabs">
      ${tabs.map(([key, label]) => `<button type="button" class="seg-btn ${state.integrationTab === key ? 'active' : ''}" data-integration-tab="${key}">${esc(label)}</button>`).join('')}
    </div>
    ${state.actionError ? UI.errorBox(state.actionError) : ''}
    ${state.actionMessage ? `<div class="kv-box ok-box" style="margin-bottom:10px;">${esc(state.actionMessage)}</div>` : ''}`;
  }

  function renderConnectorsTab() {
    const connectors = state.connectors || [];
    const rows = connectors.length ? `<div class="table-wrap"><table class="data-table">
      <thead><tr><th>连接器</th><th>外部系统</th><th>能力摘要</th><th>健康状态</th><th>最近检查</th><th>操作</th></tr></thead>
      <tbody>${connectors.map((connector) => {
        const id = connector.connectorId;
        const result = state.healthResults[id];
        const busy = Boolean(state.healthBusy[id]);
        const healthy = result && result.passed === true;
        const statusText = busy ? '正在检查' : (result ? zhConnectorHealth(result.status || (healthy ? 'HEALTHY' : 'UNHEALTHY')) : '尚未检查');
        const tone = busy ? 'warn' : (healthy ? 'ok' : (result ? 'danger' : 'muted'));
        const caps = Array.isArray(connector.capabilities) ? connector.capabilities : [];
        const capLabels = [];
        if (caps.includes('health')) capLabels.push('支持健康检查');
        if (caps.includes('incremental')) capLabels.push('支持增量同步');
        if (caps.includes('pagination')) capLabels.push('支持分页读取');
        if (caps.length && !capLabels.length) capLabels.push('支持受控读取');
        return `<tr>
          <td><strong>${esc(connectorLabel(id, connector))}</strong>${connectorLabel(id, connector).includes('接入 ') ? '' : ''}<span class="tech-only"> · <code>${esc(id)}</code></span></td>
          <td>${esc(zhSystemKind(connector.systemKind))}</td>
          <td>${esc(capLabels.join('、') || '受控接入')}</td>
          <td>${UI.badge(statusText, tone)}</td>
          <td>${esc(result && result.checkedAt ? UI.fmtTime(result.checkedAt) : '未检查')}</td>
          <td><button type="button" class="btn secondary sm" data-action="health" data-connector-id="${esc(id)}" ${busy ? 'disabled' : ''}>${busy ? '检查中…' : '检查连接'}</button></td>
        </tr>
        ${result && !healthy && !busy ? `<tr><td colspan="6">${UI.errorBox(result.error || new Error(result.message || '连接检查未通过，外部系统暂时不可用。'))}</td></tr>` : ''}
        ${result && healthy ? `<tr><td colspan="6"><div class="kv-box ok-box"><strong>连接检查通过：</strong>${esc(UI.fmtTime(result.checkedAt))} 已确认外部系统可用。${UI.tech('查看健康检查原始回执', UI.techJson('健康检查结果', result))}</div></td></tr>` : ''}`;
      }).join('')}</tbody>
    </table></div>` : UI.empty('尚未读取到连接器目录', '请刷新当前页；若当前环境未注册连接器，需要由平台管理员完成配置。');

    return `<div class="card">
      <div class="card-head"><h3>连接器与健康</h3><span class="hint">共 ${connectors.length} 个连接器</span></div>
      ${integrationErrorBox('connectors')}
      ${rows}
      ${UI.tech('查看连接器原始元数据', UI.techJson('连接器目录', connectors))}
    </div>`;
  }

  function callNeedsAction(call) {
    if (!call) return false;
    if (call.reconciliationStatus === 'RESOLVED_MANUALLY') return false;
    return ['NEEDS_RECONCILIATION', 'PENDING', 'FAILED'].includes(String(call.status || '').toUpperCase());
  }

  function renderCallDetail() {
    if (state.callDetailError) return `<div class="card">${UI.errorBox(state.callDetailError)}</div>`;
    const call = state.selectedCall;
    if (!call) return '';
    const history = Array.isArray(call.retryHistory) ? call.retryHistory : [];
    const needsAction = callNeedsAction(call);
    return `<div class="card" id="callDetailCard">
      <div class="card-head">
        <h3>外部调用明细 <span class="tech-only"><code>${esc(call.callId || '')}</code></span></h3>
        <div class="actions-inline">
          ${UI.badge(zhIntegrationStatus(call.status), UI.statusTone(call.status))}
          ${call.reconciliationStatus === 'RESOLVED_MANUALLY' ? UI.badge('已人工核对', 'ok') : ''}
        </div>
      </div>
      <div class="kv-box" style="margin-bottom:10px;">
        <div><strong>连接器：</strong>${esc(connectorLabel(call.connectorId))} · <strong>操作：</strong>${esc(integrationOperationLabel(call.operation))} · <strong>尝试次数：</strong>${esc(call.attempts ?? 0)}</div>
        <div><strong>错误分类：</strong>${esc(call.errorCategory ? '外部调用未确认' : '无')} · <strong>错误说明：</strong>${esc(call.errorMessage || '无')}</div>
      </div>
      <div class="trace-fact-row">
        <strong>重试与恢复历史</strong>
        ${history.length ? `<ul class="gap-list">${history.map((item) => `<li>${esc(UI.fmtTime(item.at || item.recordedAt || item.timestamp))} · 第 ${esc(item.attempt ?? '-')} 次尝试 · ${esc(zhIntegrationStatus(item.status || item.outcome || '-'))}${item.note ? ` · ${esc(item.note)}` : ''}</li>`).join('')}</ul>` : '<div class="hint">暂无重试记录。</div>'}
      </div>
      ${needsAction ? `<div class="change-action-box" style="margin-top:10px;">
        <div class="card-head"><h3>人工核对与续跑恢复</h3><span class="hint">未确认的调用不会显示为成功</span></div>
        <p class="hint">先核对来源系统实际结果：确认已成功或确认已拒绝后登记人工核对结论；若外部系统恢复且调用可重试，可填写说明后执行续跑恢复。</p>
        <form id="formCallReconcile" class="form-grid">
          <label>人工核对结论
            <select name="resolution">
              <option value="SUCCEEDED"${state.callReconcileResolution === 'SUCCEEDED' ? ' selected' : ''}>确认外部已完成（登记为成功）</option>
              <option value="REJECTED"${state.callReconcileResolution === 'REJECTED' ? ' selected' : ''}>确认外部未执行或被拒绝</option>
            </select>
          </label>
          <label>核对说明<input name="note" value="${esc(state.callActionNote)}" placeholder="说明核对依据，例如：已在来源系统工单列表确认生成" /></label>
          <label class="span-2">外部响应内容（可选，JSON 对象）<textarea name="response" rows="3" placeholder="留空则沿用原响应记录">${esc(state.callReconcileResponse)}</textarea></label>
          <div class="span-2 actions-inline">
            <button type="submit" class="btn primary" ${state.busy ? 'disabled' : ''}>提交人工核对结论</button>
            <button type="button" class="btn secondary" id="btnCallResume" ${state.busy ? 'disabled' : ''}>续跑恢复</button>
          </div>
        </form>
        ${state.callActionError ? `<div style="margin-top:8px;">${UI.errorBox(state.callActionError)}</div>` : ''}
      </div>` : ''}
      ${UI.tech('查看调用请求、响应与重试技术明细', UI.techJson('外部调用原始数据', call))}
    </div>`;
  }

  function renderCallsTab() {
    const calls = state.calls || [];
    const rows = calls.length ? `<div class="table-wrap"><table class="data-table">
      <thead><tr><th>调用时间</th><th>连接器 / 操作</th><th>状态</th><th>尝试次数</th><th>人工核对</th><th>操作</th></tr></thead>
      <tbody>${calls.map((call) => `<tr class="${call.callId === state.selectedCallId ? 'row-selected' : ''}">
        <td>${esc(UI.fmtTime(call.createdAt))}</td>
        <td><strong>${esc(connectorLabel(call.connectorId))}</strong><div class="hint">${esc(integrationOperationLabel(call.operation))}</div></td>
        <td>${UI.badge(zhIntegrationStatus(call.status), UI.statusTone(call.status))}</td>
        <td>${esc(call.attempts ?? 0)}</td>
        <td>${call.reconciliationStatus === 'RESOLVED_MANUALLY' ? UI.badge('已人工核对', 'ok') : (callNeedsAction(call) ? UI.badge('需要人工核对', 'warn') : UI.badge('无需处理', 'muted'))}</td>
        <td><button type="button" class="btn secondary sm" data-call-detail="${esc(call.callId)}">查看详情</button></td>
      </tr>`).join('')}</tbody>
    </table></div>` : UI.empty('暂无外部调用记录', '连接器发起读取、同步或手工调用后会记录在这里。');

    const callResultHtml = state.callResultError
      ? UI.errorBox(state.callResultError)
      : (state.callResult ? `<div class="kv-box ${state.callResult.ok ? 'ok-box' : 'danger-box'}" style="margin-top:10px;">
          <div><strong>最近一次手工调用：</strong>${esc(zhIntegrationStatus(state.callResult.status))} · ${state.callResult.ok ? '已确认成功' : '未确认成功，需人工核对或重试'} · 尝试 ${esc(state.callResult.attempts ?? 0)} 次</div>
          ${state.callResult.message ? `<div class="hint">${esc(state.callResult.message)}</div>` : ''}
          ${UI.tech('查看手工调用技术回执', UI.techJson('调用结果', state.callResult.result || state.callResult))}
        </div>` : '');

    return `<div class="card">
      <div class="card-head"><h3>外部调用与对账</h3><span class="hint">共 ${calls.length} 条</span></div>
      ${integrationErrorBox('calls')}
      ${rows}
    </div>
    ${renderCallDetail()}
    <details class="tech-details" ${isEngineeringView() ? 'open' : ''}>
      <summary>手工调用入口（高级操作，仅工程视角默认展开）</summary>
      <div class="tech-details-body">
        <div class="card">
          <div class="card-head"><h3>发起一次外部系统调用</h3><span class="hint">仅用于验证连接器与异常路径</span></div>
          <form id="formIntegrationCall" class="form-grid">
            <label>连接器<select name="connectorId">${connectorOptions(state.callForm.connectorId)}</select></label>
            <label>调用操作<input name="operation" value="${esc(state.callForm.operation)}" required placeholder="例如：read-work-orders" /></label>
            <label>幂等标识<input name="idempotencyKey" value="${esc(state.callForm.idempotencyKey)}" required /></label>
            <label>最大尝试次数<input name="maxAttempts" type="number" min="1" max="5" value="${esc(state.callForm.maxAttempts)}" /></label>
            <label class="span-2">调用载荷（JSON 对象）<textarea name="payload" rows="4">${esc(state.callForm.payload)}</textarea></label>
            <div class="span-2"><button type="submit" class="btn secondary" ${state.busy ? 'disabled' : ''}>发起外部调用</button></div>
          </form>
          ${callResultHtml}
        </div>
      </div>
    </details>`;
  }

  function renderDatasetsTab() {
    const datasets = state.datasets || [];
    const batches = state.batches || [];
    const cursor = state.syncCursor;
    const syncConnectorId = state.syncConnectorId || (state.connectors[0] && state.connectors[0].connectorId) || '';
    const datasetRows = datasets.length ? `<div class="table-wrap"><table class="data-table">
      <thead><tr><th>来源记录</th><th>来源版本</th><th>接入连接器</th><th>接收时间</th><th>幂等结果</th><th>摘要</th></tr></thead>
      <tbody>${datasets.map((item) => `<tr>
        <td><strong>${esc(item.sourceRecordId || '-')}</strong></td>
        <td>第 ${esc(item.sourceVersion || '1')} 版</td>
        <td>${esc(connectorLabel(item.connectorId, null, item))}</td>
        <td>${esc(UI.fmtTime(item.receivedAt))}</td>
        <td>${UI.badge(datasetIdentityLabel(item.identityStatus), item.identityStatus === 'DUPLICATE' ? 'warn' : 'ok')}</td>
        <td>${UI.tech('查看数据集内容', UI.techJson('数据集载荷', item))}</td>
      </tr>`).join('')}</tbody>
    </table></div>` : UI.empty('还没有接入数据集', '触发新增数据集或增量同步后，记录会出现在这里。');

    const batchRows = batches.length ? `<div class="table-wrap"><table class="data-table">
      <thead><tr><th>开始时间</th><th>连接器 / 操作</th><th>状态</th><th>接收 / 新增 / 重复 / 拒绝</th><th>结束时间</th></tr></thead>
      <tbody>${batches.map((batch) => `<tr>
        <td>${esc(UI.fmtTime(batch.startedAt))}</td>
        <td><strong>${esc(connectorLabel(batch.connectorId))}</strong><div class="hint">${esc(integrationOperationLabel(batch.operation))}</div></td>
        <td>${UI.badge(zhSyncBatchStatus(batch.status), UI.statusTone(batch.status))}${batch.errorMessage ? `<div class="hint">${esc(batch.errorMessage)}</div>` : ''}</td>
        <td>${esc(batch.recordsReceived ?? 0)} / ${esc(batch.recordsCreated ?? 0)} / ${esc(batch.recordsDuplicate ?? 0)} / ${esc(batch.recordsRejected ?? 0)}</td>
        <td>${esc(batch.finishedAt ? UI.fmtTime(batch.finishedAt) : '尚未完成')}</td>
      </tr>`).join('')}</tbody>
    </table></div>` : UI.empty('暂无同步批次记录');

    const syncResultHtml = state.syncError
      ? `<div style="margin-top:10px;">${UI.errorBox(state.syncError)}</div>`
      : (state.syncResult ? (() => {
          const batch = state.syncResult.batch || {};
          const failed = String(batch.status || '').toUpperCase() === 'FAILED';
          return `<div class="kv-box ${failed ? 'danger-box' : 'ok-box'}" style="margin-top:10px;">
            <div><strong>增量同步结果：</strong>${esc(zhSyncBatchStatus(batch.status))} · 新增 ${esc(state.syncResult.created ?? batch.recordsCreated ?? 0)} 条 · 重复 ${esc(state.syncResult.duplicate ?? batch.recordsDuplicate ?? 0)} 条 · 拒绝 ${esc(state.syncResult.rejected ?? batch.recordsRejected ?? 0)} 条</div>
            ${UI.tech('查看同步结果技术明细', UI.techJson('增量同步结果', state.syncResult))}
          </div>`;
        })() : '');

    return `<div class="card">
      <div class="card-head"><h3>数据集</h3><span class="hint">共 ${datasets.length} 条</span></div>
      ${integrationErrorBox('datasets')}
      ${datasetRows}
      ${state.datasetFormError ? `<div style="margin-top:10px;">${UI.errorBox(state.datasetFormError)}</div>` : ''}
      ${state.datasetFormMessage ? `<div class="kv-box ok-box" style="margin-top:10px;">${esc(state.datasetFormMessage)}</div>` : ''}
      <details class="tech-details" ${isEngineeringView() ? 'open' : ''}>
        <summary>新增数据集（登记一条来源记录）</summary>
        <div class="tech-details-body">
          <form id="formIntegrationDataset" class="form-grid">
            <label>接入连接器<select name="connectorId">${connectorOptions(state.datasetForm.connectorId)}</select></label>
            <label>来源记录编号<input name="sourceRecordId" value="${esc(state.datasetForm.sourceRecordId)}" required placeholder="例如：wo-ext-001" /></label>
            <label>来源版本<input name="sourceVersion" value="${esc(state.datasetForm.sourceVersion)}" placeholder="默认 1" /></label>
            <label class="span-2">数据集载荷（JSON 对象）<textarea name="payload" rows="4">${esc(state.datasetForm.payload)}</textarea></label>
            <div class="span-2"><button type="submit" class="btn secondary" ${state.datasetBusy ? 'disabled' : ''}>登记数据集</button></div>
          </form>
        </div>
      </details>
    </div>
    <div class="card">
      <div class="card-head"><h3>增量同步与游标</h3><span class="hint">游标查询按当前选定连接器携带连接器编号</span></div>
      <div class="lot-sync-row">
        <label class="field-label" style="min-width:220px;flex:1;">当前连接器
          <select id="syncConnectorSelect">${connectorOptions(syncConnectorId)}</select>
        </label>
        <button type="button" class="btn secondary" id="btnSyncCursorRefresh">刷新游标</button>
        <button type="button" class="btn primary" id="btnSyncIncremental" ${state.syncBusy ? 'disabled' : ''}>${state.syncBusy ? '正在同步…' : '触发增量同步'}</button>
      </div>
      <div class="kv-box" style="margin-top:10px;">
        ${state.syncCursorError ? UI.errorBox(state.syncCursorError) : (cursor ? `
          <div><strong>连接器：</strong>${esc(connectorLabel(cursor.connectorId || syncConnectorId))} · <strong>同步位置：</strong>${cursor.cursor ? '已建立增量游标' : '尚未建立增量游标'}${cursor.cursor ? ` <span class="tech-only"><code>${esc(cursor.cursor)}</code></span>` : ''}</div>
          <div><strong>最近更新：</strong>${esc(cursor.updatedAt ? UI.fmtTime(cursor.updatedAt) : '尚未同步')} · <strong>最近批次：</strong>${esc(cursor.lastBatchId || '-')}</div>
          ${UI.tech('查看游标技术明细', UI.techJson('增量同步游标', cursor))}
        ` : `<div class="hint">${syncConnectorId ? '请刷新游标查看当前同步位置。' : '请先选择连接器。'}</div>`)}
      </div>
      ${syncResultHtml}
    </div>
    <div class="card">
      <div class="card-head"><h3>同步批次记录</h3><span class="hint">共 ${batches.length} 条</span></div>
      ${batchRows}
    </div>`;
  }

  function renderMappingsTab() {
    const mappings = state.mappings || [];
    const rows = mappings.length ? `<div class="table-wrap"><table class="data-table">
      <thead><tr><th>连接器</th><th>映射版本</th><th>目标对象</th><th>来源与目标字段</th><th>状态</th><th>确认记录</th><th>操作</th></tr></thead>
      <tbody>${mappings.map((mapping) => `<tr>
        <td>${esc(connectorLabel(mapping.connectorId))}</td>
        <td>${esc(mapping.mappingVersion || 'v1')}</td>
        <td>${esc(objectKindLabel(mapping.targetKind))}</td>
        <td class="tech-only"><code>${esc(mapping.sourcePath || '')}</code> → <code>${esc(mapping.targetField || '')}</code></td>
        <td>${UI.badge(zhMappingStatus(mapping.status), UI.statusTone(mapping.status))}</td>
        <td>${mapping.confirmedBy ? `${esc(mapping.confirmedBy)} · ${esc(UI.fmtTime(mapping.confirmedAt))}` : '尚未确认'}</td>
        <td class="actions-inline">
          <button type="button" class="btn secondary sm" data-mapping-validate="${esc(mapping.mappingId)}">校验</button>
          ${mapping.status !== 'CONFIRMED' ? `<button type="button" class="btn secondary sm" data-mapping-confirm="${esc(mapping.mappingId)}">确认</button>` : ''}
        </td>
      </tr>`).join('')}</tbody>
    </table></div>` : UI.empty('暂无映射配置', '可在下方「配置映射（工程）」中创建并校验一条映射规则。');

    const validationHtml = state.mappingValidationError
      ? UI.errorBox(state.mappingValidationError)
      : validationSummaryHtml(state.mappingValidation);

    const executeResult = state.mappingExecuteError
      ? UI.errorBox(state.mappingExecuteError)
      : (state.mappingExecuteResult ? (() => {
          const q = state.mappingExecuteResult.quarantinedCount ?? 0;
          const c = state.mappingExecuteResult.candidateCount ?? 0;
          const d = state.mappingExecuteResult.duplicateCandidateCount ?? 0;
          return `<div class="kv-box ${q ? 'danger-box' : 'ok-box'}" style="margin-top:10px;">
            <div><strong>映射执行结果：</strong>处理数据集 ${esc(state.mappingExecuteResult.datasetCount ?? 0)} 条 · 生成只读候选 ${esc(c)} 条 · 重复候选 ${esc(d)} 条 · 进入隔离区 ${esc(q)} 条</div>
            <div class="hint">${q ? '存在被隔离的数据集，请前往「候选与隔离」查看原因，不会静默丢弃。' : '未产生隔离记录；候选对象仍需逐个查看并受控提升，不能直接视为正式事实。'}</div>
            ${UI.tech('查看映射执行技术明细', UI.techJson('映射执行回执', state.mappingExecuteResult))}
          </div>`;
        })() : '');

    return `<div class="card">
      <div class="card-head"><h3>映射工作台</h3><span class="hint">共 ${mappings.length} 条映射</span></div>
      ${integrationErrorBox('mappings')}
      ${rows}
      ${validationHtml ? `<div style="margin-top:10px;">${validationHtml}</div>` : ''}
    </div>
    <div class="card">
      <div class="card-head"><h3>执行已确认映射</h3></div>
      <p class="hint">执行前须至少有一条已确认映射；未通过校验或目标类型不明确的数据集将进入隔离区。需要确认后执行。</p>
      <div class="lot-sync-row">
        <label class="field-label" style="min-width:200px;flex:1;">连接器
          <select id="mappingExecConnector">${connectorOptions(state.mappingExecuteForm.connectorId)}</select>
        </label>
        <label class="field-label" style="min-width:140px;">映射版本
          <input id="mappingExecVersion" value="${esc(state.mappingExecuteForm.mappingVersion)}" placeholder="v1" />
        </label>
        <button type="button" class="btn primary" id="btnMappingExecute" ${state.mappingBusy ? 'disabled' : ''}>执行映射转换</button>
      </div>
      ${executeResult}
    </div>
    <details class="tech-details" ${isEngineeringView() ? 'open' : ''}>
      <summary>配置映射（工程）</summary>
      <div class="tech-details-body">
        <div class="card">
          <div class="card-head"><h3>创建映射规则</h3><span class="hint">来源字段与目标字段为技术配置</span></div>
          <form id="formMappingCreate" class="form-grid">
            <label>连接器<select name="connectorId">${connectorOptions(state.mappingForm.connectorId)}</select></label>
            <label>映射版本<input name="mappingVersion" value="${esc(state.mappingForm.mappingVersion)}" placeholder="v1" /></label>
            <label>来源字段路径<input name="sourcePath" value="${esc(state.mappingForm.sourcePath)}" required placeholder="例如：workOrder.id" /></label>
            <label>目标对象<select name="targetKind">${objectKindOptions(state.mappingForm.targetKind)}</select></label>
            <label>目标字段<input name="targetField" value="${esc(state.mappingForm.targetField)}" required placeholder="例如：id" /></label>
            <label>转换规则（JSON 对象，可选）<textarea name="transform" rows="2">${esc(state.mappingForm.transform)}</textarea></label>
            <label>枚举映射（JSON 对象，可选）<textarea name="enumMap" rows="2">${esc(state.mappingForm.enumMap)}</textarea></label>
            <div class="span-2 actions-inline">
              <button type="button" class="btn secondary" id="btnMappingValidateForm" ${state.mappingBusy ? 'disabled' : ''}>校验配置</button>
              <button type="submit" class="btn primary" ${state.mappingBusy ? 'disabled' : ''}>保存为草稿映射</button>
            </div>
          </form>
        </div>
      </div>
    </details>`;
  }

  function renderCandidateDetail() {
    const candidate = state.selectedCandidate;
    if (!candidate) return state.candidateError ? `<div class="card">${UI.errorBox(state.candidateError)}</div>` : '';
    const canPromote = String(candidate.status || '').toUpperCase() === 'READ_ONLY_CANDIDATE';
    const quarantineNotice = state.candidateQuarantineId
      ? `<div class="kv-box danger-box" style="margin-top:8px;"><strong>本次数据已进入隔离区：</strong>隔离编号 <code>${esc(state.candidateQuarantineId)}</code>。系统没有覆盖已生效数据，请由治理审批人在「多源拼装进度与血缘」中裁决。</div>`
      : '';
    return `<div class="card" id="candidateDetailCard">
      <div class="card-head">
        <h3>只读候选详情 <span class="tech-only"><code>${esc(candidate.candidateId || '')}</code></span></h3>
        <div class="actions-inline">
          ${UI.badge(zhCandidateStatus(candidate.status), UI.statusTone(candidate.status))}
          <button type="button" class="btn secondary sm" id="btnCandidateClose">收起</button>
        </div>
      </div>
      <div class="kv-box">
        <div><strong>目标对象：</strong>${esc(objectKindLabel(candidate.targetKind))} · <strong>业务标识：</strong>${esc(candidate.targetId || '-')}</div>
        <div><strong>来源连接器：</strong>${esc(connectorLabel(candidate.connectorId, null, candidate))} · <strong>来源记录：</strong>${esc(candidate.sourceRecordId || '-')}（第 ${esc(candidate.sourceVersion || '1')} 版）</div>
        <div><strong>数据来源：</strong>${esc(dataOriginLabel(candidate.dataOrigin))} · <strong>权威状态：</strong>${esc(zhAuthority(candidate.authorityStatus || 'candidate_not_approved'))}</div>
        <div><strong>生成时间：</strong>${esc(UI.fmtTime(candidate.createdAt))}${candidate.promotedAt ? ` · 提升时间：${esc(UI.fmtTime(candidate.promotedAt))}（${esc(candidate.promotedBy || '-')}）` : ''}</div>
      </div>
      <div class="hint" style="margin-top:8px;">候选对象处于只读状态，不能直接进入正式事实。提升时会校验权威归属矩阵与字段组归属，冲突会被隔离并保留原候选状态。</div>
      ${state.candidateError ? `<div style="margin-top:8px;">${UI.errorBox(state.candidateError)}</div>` : ''}
      ${quarantineNotice}
      ${state.candidateActionMessage ? `<div class="kv-box ok-box" style="margin-top:8px;">${esc(state.candidateActionMessage)}</div>` : ''}
      ${candidate.validation && candidate.validation.passed === false ? `<div class="kv-box danger-box" style="margin-top:8px;"><strong>候选校验存在问题：</strong>${esc((candidate.validation.errors || []).map((e) => e.message).join('；') || '请查看技术明细')}</div>` : ''}
      ${state.candidateBusy ? `<div class="hint" style="margin-top:8px;">正在处理候选操作…</div>` : ''}
      <div class="actions-inline" style="margin-top:10px;">
        ${canPromote ? `<button type="button" class="btn primary" id="btnCandidatePromote" data-candidate-id="${esc(candidate.candidateId)}" ${state.candidateBusy ? 'disabled' : ''}>提升为正式对象 / 送入拼装</button>` : `<span class="hint">该候选已完成提升或不再处于可提升状态。</span>`}
      </div>
      ${UI.tech('查看候选对象原始数据与校验明细', UI.techJson('候选详情', candidate))}
    </div>`;
  }

  function renderAssemblyDetail() {
    if (state.assemblyDetailError) return `<div class="card">${UI.errorBox(state.assemblyDetailError)}</div>`;
    const detail = state.selectedAssemblyDetail;
    if (!detail) return '';
    const assembly = detail.assembly || {};
    const prov = detail.latestProvenance || null;
    const fieldProv = (prov && prov.fieldProvenance) || {};
    const computedProv = (prov && prov.computedProvenance) || {};
    const computedFields = detail.latestComputedFields || {};
    const rows = [];
    Object.entries(fieldProv).forEach(([field, meta]) => {
      if (Object.prototype.hasOwnProperty.call(computedFields, field)) return;
      const source = assemblySourceText(meta);
      const rawValue = assemblyFieldValue(detail, field);
      const displayValue = assemblyValueText(field, rawValue);
      const hiddenRaw = field === 'frozenToleranceSha256' && rawValue && displayValue !== String(rawValue)
        ? `<div class="tech-only"><code>${esc(rawValue)}</code></div>`
        : '';
      rows.push(`<tr>
        <td><strong>${esc(zhAssemblyField(field))}</strong><div class="tech-only"><code>${esc(field)}</code></div></td>
        <td>${esc(displayValue)}${hiddenRaw}</td>
        <td>${esc(source)}</td>
        <td>${esc((meta && meta.sourceVersion) || '—')}</td>
        <td>${esc(UI.fmtTime(meta && (meta.recordedAt || meta.observedAt)))}</td>
      </tr>`);
    });
    Object.entries(computedFields).forEach(([field, value]) => {
      const cmeta = computedProv[field] || {};
      const displayValue = assemblyValueText(field, value);
      const hiddenRaw = field === 'frozenToleranceSha256' && value && displayValue !== String(value)
        ? `<div class="tech-only"><code>${esc(value)}</code></div>`
        : '';
      rows.push(`<tr>
        <td><strong>${esc(zhAssemblyField(field))}</strong><div class="tech-only"><code>${esc(field)}</code></div></td>
        <td>${esc(displayValue)}${hiddenRaw}</td>
        <td>${esc(zhAssemblyOriginMode('ASSEMBLY_COMPUTED'))}</td>
        <td>${esc(cmeta.formulaVersion || '—')}</td>
        <td>${esc(UI.fmtTime(prov && prov.recordedAt))}</td>
      </tr>`);
    });
    const fieldTable = rows.length ? `<div class="table-wrap"><table class="data-table">
      <thead><tr><th>字段中文名</th><th>当前值</th><th>权威来源或计算依据</th><th>来源版本</th><th>更新时间</th></tr></thead>
      <tbody>${rows.join('')}</tbody>
    </table></div>` : `<div class="hint">当前修订尚未生成逐字段血缘，待拼齐生成正式修订后展示。</div>`;

    let conflictCard = '';
    if (String(assembly.status || '').toUpperCase() === 'CONFLICTED') {
      const contributions = Array.isArray(detail.contributions) ? detail.contributions : [];
      const conflictContribution = contributions.find((item) => item.status === 'CONFLICTED') || {};
      const activeContribution = contributions.find(
        (item) => item.status === 'ACTIVE' && conflictContribution.groupId && item.groupId === conflictContribution.groupId
      ) || null;
      const otherActiveContribution = contributions.find(
        (item) => item.status === 'ACTIVE' && (!conflictContribution.groupId || item.groupId !== conflictContribution.groupId)
      ) || null;
      const originBlocked = assembly.conflictReason === 'E_ASSEMBLY_ORIGIN_MIX_FORBIDDEN';
      const conflictSysCode = inferSystemKind(conflictContribution);
      const conflictSysText = conflictSysCode ? systemDisplayLabel(conflictSysCode) : '待识别系统';
      const conflictGroupText = conflictContribution.groupId ? zhAssemblyGroup(conflictContribution.groupId) : '待识别字段组';
      const conflictVersionText = conflictContribution.sourceVersion ? `第 ${conflictContribution.sourceVersion} 版` : '—';

      const incomingFields = (conflictContribution.fields && typeof conflictContribution.fields === 'object')
        ? conflictContribution.fields
        : {};
      const activeFields = (activeContribution && activeContribution.fields && typeof activeContribution.fields === 'object')
        ? activeContribution.fields
        : (detail.latestOfficialObject && typeof detail.latestOfficialObject === 'object' ? detail.latestOfficialObject : {});
      const diffRows = [];
      if (!originBlocked) {
        Object.keys(incomingFields).sort().forEach((field) => {
          const oldVal = Object.prototype.hasOwnProperty.call(activeFields, field) ? activeFields[field] : undefined;
          const newVal = incomingFields[field];
          if (JSON.stringify(oldVal) !== JSON.stringify(newVal)) {
            diffRows.push(`<tr>
              <td><strong>${esc(zhAssemblyField(field))}</strong><div class="tech-only"><code>${esc(field)}</code></div></td>
              <td>${esc(assemblyValueText(field, oldVal))}</td>
              <td>${esc(assemblyValueText(field, newVal))}</td>
            </tr>`);
          }
        });
      }
      const existingOriginLabel = otherActiveContribution && otherActiveContribution.dataOrigin
        ? dataOriginLabel(otherActiveContribution.dataOrigin)
        : (detail.latestOfficialObject && detail.latestOfficialObject.dataOrigin ? dataOriginLabel(detail.latestOfficialObject.dataOrigin) : '已有数据来源');
      const incomingOriginLabel = conflictContribution.dataOrigin ? dataOriginLabel(conflictContribution.dataOrigin) : '新传入数据来源';
      const diffSection = originBlocked
        ? `<div class="hint" style="margin-top:6px;"><strong>来源差异：</strong>当前已存片段为「${esc(existingOriginLabel)}」，本次传入为「${esc(incomingOriginLabel)}」，禁止混拼。</div>`
        : (diffRows.length
          ? `<div class="table-wrap" style="margin-top:8px;"><table class="data-table">
              <thead><tr><th>冲突字段</th><th>当前生效值</th><th>本次传入值</th></tr></thead>
              <tbody>${diffRows.join('')}</tbody>
            </table></div>`
          : '');

      conflictCard = `<div class="kv-box danger-box" style="margin:10px 0;">
        <div><strong>存在冲突待裁决：</strong>${esc(zhAssemblyError(assembly.conflictReason))}</div>
        <div style="margin-top:6px;"><strong>冲突来源系统：</strong>${esc(conflictSysText)} · <strong>冲突字段组：</strong>${esc(conflictGroupText)} · <strong>冲突版本号：</strong>${esc(conflictVersionText)}</div>
        ${diffSection}
        <div style="margin-top:8px;"><strong>什么时候触发</strong></div>
        <div>同一对象收到与已生效版本不一致的内容，或首次拼装值与既有正式对象不一致时触发；生产数据与仿真演示数据混拼属于不可放行红线。</div>
        <div style="margin-top:6px;"><strong>系统会做什么</strong></div>
        <div>系统隔离本次冲突片段并锁定该对象，不会覆盖已生效的正式数据，所有裁决都会写入审计。</div>
        <div style="margin-top:6px;"><strong>现场怎么处理</strong></div>
        <div>请治理审批人在下方选择「保留现有有效版本」或填写理由后「确认以本次片段生成新修订」；来源混拼红线只能保留现有版本。</div>
        <div style="margin-top:8px;">
          <label for="assemblyResolveReason"><strong>裁决理由：</strong></label>
          <input type="text" id="assemblyResolveReason" value="${esc(state.assemblyReason)}" placeholder="确认以本次片段生成新修订时必填" style="min-width:280px;" ${state.assemblyBusy ? 'disabled' : ''}>
        </div>
        ${originBlocked ? `<div class="hint" style="margin-top:6px;color:var(--danger-text);">当前冲突为生产数据与仿真演示数据混拼，禁止确认生成新修订。</div>` : ''}
        <div class="actions-inline" style="margin-top:10px;">
          <button type="button" class="btn primary" data-assembly-resolve="KEEP_CURRENT_ACTIVE" data-assembly-kind="${esc(assembly.targetKind)}" data-assembly-id="${esc(assembly.targetId)}" data-contribution-id="${esc(conflictContribution.contributionId || '')}" ${state.assemblyBusy ? 'disabled' : ''}>保留现有有效版本（驳回本次冲突片段）</button>
          <button type="button" class="btn secondary" data-assembly-resolve="ACCEPT_INCOMING_AS_NEXT_REVISION" data-assembly-kind="${esc(assembly.targetKind)}" data-assembly-id="${esc(assembly.targetId)}" data-contribution-id="${esc(conflictContribution.contributionId || '')}" ${state.assemblyBusy || originBlocked ? 'disabled' : ''}>确认以本次片段生成新修订（须填写裁决理由）</button>
        </div>
      </div>`;
    }
    const groupMap = (typeof I18N_ZH !== 'undefined' && I18N_ZH.assemblyGroup)
      ? I18N_ZH.assemblyGroup
      : { erp_plan: 'ERP 工单计划信息', plm_process: 'PLM 工艺路线与冻结公差', mes_execution: '生产执行状态（现场受控动作）' };
    const groupChips = Object.keys(groupMap)
      .map((gid) => `<span class="badge ${assemblyGroupReady(assembly, gid) ? 'ok' : 'warn'}">${esc(zhAssemblyGroup(gid))}：${assemblyGroupReady(assembly, gid) ? '已就绪' : '待到达'}</span>`)
      .join(' ');
    return `<div class="card" id="assemblyDetailCard">
      <div class="card-head">
        <h3>拼装血缘详情 · ${esc(assembly.targetId || '-')}</h3>
        <div class="actions-inline">
          ${UI.badge(zhAssemblyStatus(assembly.status), UI.statusTone(assembly.status))}
          <button type="button" class="btn secondary sm" id="btnAssemblyClose">收起</button>
        </div>
      </div>
      <div class="kv-box">
        <div><strong>目标对象：</strong>${esc(objectKindLabel(assembly.targetKind))} · <strong>业务标识：</strong>${esc(assembly.targetId || '-')}</div>
        <div><strong>拼装方式：</strong>多源字段互斥拼装 · <strong>最新正式修订：</strong>${esc(assembly.lastPromotedRevision || '尚未生成')}</div>
        <div class="chip-row" style="margin-top:6px;">${groupChips}</div>
      </div>
      ${state.assemblyActionError ? `<div style="margin-top:8px;">${UI.errorBox(state.assemblyActionError)}</div>` : ''}
      ${state.assemblyActionMessage ? `<div class="kv-box ok-box" style="margin-top:8px;">${esc(state.assemblyActionMessage)}</div>` : ''}
      ${conflictCard}
      <div style="margin-top:10px;">${fieldTable}</div>
      ${UI.tech('查看技术契约（规范字段 / 接口路由 / 错误码 / 代码位置）', UI.techJson('拼装详情与技术血缘', detail))}
    </div>`;
  }

  function renderAssemblyPanel() {
    const assemblies = state.assemblies || [];
    const rows = assemblies.length ? `<div class="table-wrap"><table class="data-table">
      <thead><tr><th>目标对象 / 业务标识</th><th>拼装状态</th><th>字段组就绪情况</th><th>最新正式修订</th><th>操作</th></tr></thead>
      <tbody>${assemblies.map((assembly) => {
        const present = Array.isArray(assembly.presentGroups) ? assembly.presentGroups : [];
        const missing = Array.isArray(assembly.missingRequiredGroups) ? assembly.missingRequiredGroups : [];
        const groupIds = Array.from(new Set([...present, ...missing]));
        const chips = groupIds.length
          ? groupIds.map((gid) => `<span class="badge ${present.includes(gid) ? 'ok' : 'warn'}">${esc(zhAssemblyGroup(gid))}：${present.includes(gid) ? '已就绪' : '待到达'}</span>`).join(' ')
          : '<span class="hint">尚未收到字段组</span>';
        const key = `${assembly.targetKind}:${assembly.targetId}`;
        return `<tr class="${state.selectedAssemblyKey === key ? 'row-selected' : ''}">
          <td><strong>${esc(assembly.targetId || '-')}</strong><div class="hint">${esc(objectKindLabel(assembly.targetKind))}</div></td>
          <td>${UI.badge(zhAssemblyStatus(assembly.status), UI.statusTone(assembly.status))}</td>
          <td><div class="chip-row">${chips}</div></td>
          <td>${esc(assembly.lastPromotedRevision || '尚未生成')}</td>
          <td><button type="button" class="btn secondary sm" data-assembly-detail="${esc(key)}" data-assembly-kind="${esc(assembly.targetKind)}" data-assembly-id="${esc(assembly.targetId)}">查看血缘与冲突</button></td>
        </tr>`;
      }).join('')}</tbody>
    </table></div>` : UI.empty('暂无跨系统拼装对象', '当来源系统分批推送同一业务对象的不同字段组时，拼装进度会显示在这里。');
    return `<div class="card">
      <div class="card-head"><h3>多源拼装进度与血缘</h3><div class="actions-inline"><span class="hint">跨系统字段分组拼齐后生成正式修订</span><span class="hint">共 ${assemblies.length} 条</span></div></div>
      ${integrationErrorBox('assemblies')}
      ${rows}
    </div>
    ${renderAssemblyDetail()}`;
  }

  function renderCandidatesTab() {
    const candidates = state.candidates || [];
    const quarantine = state.quarantine || [];
    const candidateRows = candidates.length ? `<div class="table-wrap"><table class="data-table">
      <thead><tr><th>目标对象 / 业务标识</th><th>来源连接器</th><th>状态</th><th>权威状态</th><th>生成时间</th><th>操作</th></tr></thead>
      <tbody>${candidates.map((candidate) => `<tr class="${candidate.candidateId === state.selectedCandidateId ? 'row-selected' : ''}">
        <td><strong>${esc(candidate.targetId || '未命名候选')}</strong><div class="hint">${esc(objectKindLabel(candidate.targetKind))}</div></td>
        <td>${esc(connectorLabel(candidate.connectorId, null, candidate))}</td>
        <td>${UI.badge(zhCandidateStatus(candidate.status), UI.statusTone(candidate.status))}</td>
        <td>${esc(zhAuthority(candidate.authorityStatus || 'candidate_not_approved'))}</td>
        <td>${esc(UI.fmtTime(candidate.createdAt))}</td>
        <td><button type="button" class="btn secondary sm" data-candidate-detail="${esc(candidate.candidateId)}">查看详情</button></td>
      </tr>`).join('')}</tbody>
    </table></div>` : UI.empty('暂无只读候选对象', '完成映射确认并执行映射转换后，候选对象会出现在这里。');

    const quarantineRows = quarantine.length ? `<div class="table-wrap"><table class="data-table">
      <thead><tr><th>来源记录</th><th>来源连接器</th><th>隔离环节</th><th>原因</th><th>状态</th><th>隔离时间</th></tr></thead>
      <tbody>${quarantine.map((item) => `<tr>
        <td><strong>${esc(item.sourceRecordId || '-')}</strong><div class="hint">第 ${esc(item.sourceVersion || '1')} 版</div></td>
        <td>${esc(connectorLabel(item.connectorId, null, item))}</td>
        <td>${esc(quarantineStageLabel(item.stage))}</td>
        <td>${esc(quarantineReasonLabel(item))}${item.message ? `<div class="tech-only"><code>${esc(item.message)}</code></div>` : ''}</td>
        <td>${UI.badge(quarantineStatusLabel(item.status), item.status === 'OPEN' ? 'warn' : 'muted')}</td>
        <td>${esc(UI.fmtTime(item.createdAt))}</td>
      </tr>`).join('')}</tbody>
    </table></div>` : UI.empty('隔离区暂无记录', '映射校验、目标类型识别或同步接收失败的数据会进入隔离区并保留原因。');

    return `<div class="card">
      <div class="card-head"><h3>只读候选对象</h3><div class="actions-inline"><span class="hint">候选不得直接进入正式事实</span><span class="hint">共 ${candidates.length} 条</span></div></div>
      ${integrationErrorBox('candidates')}
      ${candidateRows}
    </div>
    ${renderCandidateDetail()}
    ${renderAssemblyPanel()}
    <div class="card">
      <div class="card-head"><h3>隔离区记录</h3><span class="hint">共 ${quarantine.length} 条</span></div>
      ${quarantineRows}
    </div>`;
  }

  function renderAnalysisTab() {
    const analysis = state.analysis;
    if (integrationErrorBox('analysis')) {
      return `<div class="card"><div class="card-head"><h3>接入即分析</h3></div>${integrationErrorBox('analysis')}</div>`;
    }
    if (!analysis) return `<div class="card"><div class="card-head"><h3>接入即分析</h3></div>${UI.empty('尚未读取到候选分析结果', '刷新当前页后查看接入数据集生成的只读候选统计。')}</div>`;
    const counts = analysis.objectCounts || {};
    const entries = Object.entries(counts);
    const cards = entries.length ? entries.map(([kind, count]) => `<div class="candidate-card">
      <strong>${esc(objectKindLabel(kind))}</strong>
      <div class="kv-val" style="font-size:22px;font-weight:700;">${esc(count)}</div>
      <div class="hint">只读候选对象</div>
    </div>`).join('') : UI.empty('暂无候选分析数据', '接入并执行映射转换后，这里会按对象类型汇总只读候选数量。');
    const byStatus = analysis.candidatesByStatus || analysis.statusCounts || {};
    return `<div class="card">
      <div class="card-head"><h3>接入即分析（只读）</h3>${UI.badge('只读候选，不得直接进入正式事实', 'warn')}</div>
      <div class="kv-box" style="margin-bottom:10px;">
        <div><strong>分析来源：</strong>${esc(analysis.source ? '接入数据集汇总分析' : '接入数据集汇总分析')} · <strong>分析时间：</strong>${esc(UI.fmtTime(analysis.generatedAt || analysis.analyzedAt || analysis.createdAt))}</div>
        <div><strong>边界声明：</strong>本页只统计由数据集和映射生成的只读候选对象，不改变正式账本；候选必须逐个查看并受控提升，且不能绕过权威归属矩阵。</div>
        ${Object.keys(byStatus).length ? `<div><strong>候选状态分布：</strong>${Object.entries(byStatus).map(([status, count]) => `${esc(zhCandidateStatus(status))} ${esc(count)}`).join(' · ')}</div>` : ''}
      </div>
      <div class="grid-3">${cards}</div>
      ${UI.tech('查看接入即分析原始数据', UI.techJson('接入即分析结果', analysis))}
    </div>`;
  }

  function renderIntegrations() {
    const root = document.getElementById('govIntegrationsRoot');
    if (!root) return;
    const body = state.integrationTab === 'connectors'
      ? renderConnectorsTab()
      : state.integrationTab === 'calls'
        ? renderCallsTab()
        : state.integrationTab === 'datasets'
          ? renderDatasetsTab()
          : state.integrationTab === 'mappings'
            ? renderMappingsTab()
            : state.integrationTab === 'candidates'
              ? renderCandidatesTab()
              : renderAnalysisTab();
    root.innerHTML = `${renderIntegrationHeader()}${state.integrationLoaded ? body : '<div class="card"><div class="empty-state">正在读取专业系统接入数据…</div></div>'}${UI.boundaryNote()}`;
    UI.refreshTechDetails();
  }

  async function loadIntegrationSection(section) {
    const errors = state.errors || (state.errors = {});
    try {
      if (section === 'connectors') {
        const data = await apiJson('/api/v1/integrations/connectors');
        state.connectors = Array.isArray(data.connectors) ? data.connectors : (Array.isArray(data.items) ? data.items : []);
        if (!state.syncConnectorId && state.connectors.length) state.syncConnectorId = state.connectors[0].connectorId;
        if (!state.callForm.connectorId && state.connectors.length) state.callForm.connectorId = state.connectors[0].connectorId;
        if (!state.datasetForm.connectorId && state.connectors.length) state.datasetForm.connectorId = state.connectors[0].connectorId;
        if (!state.mappingForm.connectorId && state.connectors.length) state.mappingForm.connectorId = state.connectors[0].connectorId;
        if (!state.mappingExecuteForm.connectorId && state.connectors.length) state.mappingExecuteForm.connectorId = state.connectors[0].connectorId;
      } else if (section === 'calls') {
        const data = await apiJson('/api/v1/integrations/calls?limit=100');
        state.calls = Array.isArray(data.items) ? data.items : [];
      } else if (section === 'datasets') {
        const [datasetResult, batchResult] = await Promise.allSettled([
          apiJson('/api/v1/integrations/datasets'),
          apiJson('/api/v1/integrations/sync/batches?limit=100'),
        ]);
        if (datasetResult.status === 'fulfilled') {
          state.datasets = Array.isArray(datasetResult.value.items) ? datasetResult.value.items : [];
        } else {
          throw datasetResult.reason;
        }
        state.batches = batchResult.status === 'fulfilled' && Array.isArray(batchResult.value.items) ? batchResult.value.items : [];
        if (batchResult.status === 'rejected') errors.batches = batchResult.reason;
        if (state.syncConnectorId) await loadSyncCursor(state.syncConnectorId, { renderAfter: false });
      } else if (section === 'mappings') {
        const data = await apiJson('/api/v1/integrations/mappings');
        state.mappings = Array.isArray(data.items) ? data.items : [];
      } else if (section === 'candidates') {
        const [candResult, quarResult, assemblyResult] = await Promise.allSettled([
          apiJson('/api/v1/integrations/candidates'),
          apiJson('/api/v1/integrations/quarantine'),
          apiJson('/api/v1/integrations/assemblies'),
        ]);
        if (candResult.status === 'fulfilled') {
          state.candidates = Array.isArray(candResult.value.items) ? candResult.value.items : [];
        } else {
          throw candResult.reason;
        }
        state.quarantine = quarResult.status === 'fulfilled' && Array.isArray(quarResult.value.items) ? quarResult.value.items : [];
        if (quarResult.status === 'rejected') errors.quarantine = quarResult.reason;
        state.assemblies = assemblyResult.status === 'fulfilled' && Array.isArray(assemblyResult.value.items) ? assemblyResult.value.items : [];
        if (assemblyResult.status === 'rejected') errors.assemblies = assemblyResult.reason;
      } else if (section === 'analysis') {
        const data = await apiJson('/api/v1/integrations/instant-analysis');
        state.analysis = data;
      }
      errors[section] = null;
      state.sectionLoaded[section] = true;
    } catch (err) {
      errors[section] = err;
      state.sectionLoaded[section] = true;
    }
  }

  async function loadIntegrationAll() {
    const sections = ['connectors', 'calls', 'datasets', 'mappings', 'candidates', 'analysis'];
    await Promise.allSettled(sections.map((section) => loadIntegrationSection(section)));
    // 连接器可能较晚返回；再补一次游标加载，确保携带 connectorId 启动首屏同步位置
    if (state.syncConnectorId && !state.syncCursor && !state.syncCursorError) {
      await loadSyncCursor(state.syncConnectorId, { renderAfter: false });
    }
    state.integrationLoaded = true;
  }

  async function loadSyncCursor(connectorId, { renderAfter = true } = {}) {
    const id = String(connectorId || state.syncConnectorId || '').trim();
    if (!id) {
      state.syncCursor = null;
      state.syncCursorError = new Error('请先选择连接器，再查询增量游标。');
      if (renderAfter) renderIntegrations();
      return;
    }
    state.syncConnectorId = id;
    try {
      state.syncCursor = await apiJson(`/api/v1/integrations/sync/cursors?connectorId=${encodeURIComponent(id)}`);
      state.syncCursorError = null;
    } catch (err) {
      state.syncCursor = null;
      state.syncCursorError = err;
    }
    if (renderAfter) renderIntegrations();
  }

  async function checkConnectorHealth(connectorId) {
    if (!connectorId) return;
    state.healthBusy[connectorId] = true;
    renderIntegrations();
    try {
      const result = await apiJson(`/api/v1/integrations/connectors/${encodeURIComponent(connectorId)}/health`);
      state.healthResults[connectorId] = { ...result, passed: result.passed !== false, checkedAt: result.checkedAt || new Date().toISOString() };
    } catch (err) {
      const body = err && err.body && typeof err.body === 'object' ? err.body : {};
      state.healthResults[connectorId] = {
        passed: false,
        status: body.status || 'UNHEALTHY',
        checkedAt: body.checkedAt || new Date().toISOString(),
        error: err,
        errorCode: err.errorCode || '',
        requestId: err.requestId || '',
      };
    }
    state.healthBusy[connectorId] = false;
    renderIntegrations();
  }

  async function loadCallDetail(callId) {
    if (!callId) return;
    state.selectedCallId = callId;
    state.callDetailError = null;
    state.callActionError = null;
    try {
      state.selectedCall = await apiJson(`/api/v1/integrations/calls/${encodeURIComponent(callId)}`);
    } catch (err) {
      state.selectedCall = null;
      state.callDetailError = err;
    }
    renderIntegrations();
  }

  async function submitReconcile(formEl) {
    const call = state.selectedCall;
    if (!call) return;
    const data = valueOf(formEl);
    const resolution = String(data.resolution || '').trim();
    let responsePayload;
    try {
      responsePayload = parseJsonObject(data.response, '外部响应内容');
    } catch (err) {
      state.callActionError = err;
      renderIntegrations();
      return;
    }
    if (!window.confirm(`确认将本次外部调用的人工核对结论登记为「${resolution === 'SUCCEEDED' ? '确认外部已完成' : '确认外部未执行或被拒绝'}」？`)) return;
    state.actionError = null;
    state.callActionError = null;
    state.actionMessage = '';
    renderIntegrations();
    try {
      const payload = actorPayload({
        resolution,
        note: String(data.note || '').trim(),
      });
      if (Object.keys(responsePayload).length) payload.response = responsePayload;
      const updated = await apiJson(`/api/v1/integrations/calls/${encodeURIComponent(call.callId)}/reconcile`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      state.selectedCall = updated;
      state.callActionNote = '';
      state.callReconcileResponse = '';
      state.actionMessage = `人工核对结论已登记：${zhIntegrationStatus(updated.status)}。`;
      window.showToast?.(state.actionMessage);
      await loadIntegrationSection('calls');
      renderIntegrations();
    } catch (err) {
      state.callActionError = err;
      window.showToast?.(`人工核对未完成：${err.message}`, true);
      renderIntegrations();
    }
  }

  async function resumeCall() {
    const call = state.selectedCall;
    if (!call) return;
    if (!window.confirm('确认按原调用记录续跑恢复？仅可重试的未确认调用会被重新执行。')) return;
    state.callActionError = null;
    state.actionMessage = '';
    renderIntegrations();
    try {
      const updated = await apiJson(`/api/v1/integrations/calls/${encodeURIComponent(call.callId)}/resume`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(actorPayload({ note: state.callActionNote.trim() })),
      });
      state.selectedCall = updated;
      state.actionMessage = `续跑恢复已返回：${zhIntegrationStatus(updated.status)}。`;
      window.showToast?.(state.actionMessage);
      await loadIntegrationSection('calls');
      renderIntegrations();
    } catch (err) {
      state.callActionError = err;
      window.showToast?.(`续跑恢复未完成：${err.message}`, true);
      renderIntegrations();
    }
  }

  async function submitManualCall(formEl) {
    const data = valueOf(formEl);
    let payload;
    try {
      payload = parseJsonObject(data.payload, '调用载荷');
    } catch (err) {
      state.callResultError = err;
      state.callResult = null;
      renderIntegrations();
      return;
    }
    const connectorId = String(data.connectorId || '').trim();
    const operation = String(data.operation || '').trim();
    const idempotencyKey = String(data.idempotencyKey || '').trim();
    if (!connectorId || !operation || !idempotencyKey) {
      state.callResultError = new Error('请填写连接器、调用操作和幂等标识。');
      state.callResult = null;
      renderIntegrations();
      return;
    }
    state.callResultError = null;
    state.callResult = null;
    state.busy = true;
    renderIntegrations();
    try {
      const result = await apiJson('/api/v1/integrations/call', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(actorPayload({
          connectorId, operation, payload, idempotencyKey,
          maxAttempts: Math.max(1, Math.min(5, Number(data.maxAttempts) || 3)),
        })),
      });
      const passed = result.passed === true && String(result.status || '').toUpperCase() === 'SUCCEEDED';
      state.callResult = {
        ok: passed,
        status: result.status || (passed ? 'SUCCEEDED' : 'NEEDS_RECONCILIATION'),
        attempts: result.attempts,
        replayed: result.replayed,
        message: passed ? '外部调用已确认成功。' : '外部调用未确认成功，请查看调用列表并执行人工核对确认或续跑恢复。',
        result,
      };
      state.callForm.idempotencyKey = `ui-call-${Date.now()}`;
      if (passed) window.showToast?.('外部调用已确认成功');
      else window.showToast?.('外部调用未确认成功，需人工核对', true);
      state.busy = false;
      await loadIntegrationSection('calls');
      renderIntegrations();
    } catch (err) {
      state.busy = false;
      state.callResultError = err;
      state.callForm.idempotencyKey = `ui-call-${Date.now()}`;
      window.showToast?.(`外部调用未完成：${err.message}`, true);
      await loadIntegrationSection('calls');
      renderIntegrations();
    }
  }

  async function submitDataset(formEl) {
    const data = valueOf(formEl);
    let payload;
    try {
      payload = parseJsonObject(data.payload, '数据集载荷');
    } catch (err) {
      state.datasetFormError = err;
      state.datasetFormMessage = '';
      renderIntegrations();
      return;
    }
    const connectorId = String(data.connectorId || '').trim();
    const sourceRecordId = String(data.sourceRecordId || '').trim();
    if (!connectorId || !sourceRecordId) {
      state.datasetFormError = new Error('请选择连接器并填写来源记录编号。');
      state.datasetFormMessage = '';
      renderIntegrations();
      return;
    }
    state.datasetBusy = true;
    state.datasetFormError = null;
    state.datasetFormMessage = '';
    renderIntegrations();
    try {
      const body = { connectorId, sourceRecordId, payload };
      if (String(data.sourceVersion || '').trim()) body.sourceVersion = String(data.sourceVersion).trim();
      const result = await apiJson('/api/v1/integrations/datasets', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
      const duplicate = Boolean(result.duplicate || (result.dataset && result.dataset.duplicate));
      state.datasetFormMessage = duplicate
        ? '该来源记录版本已接收过，本次按重复记录拦截，未重复入账。'
        : `数据集已接收：${result.dataset ? result.dataset.datasetId : sourceRecordId}`;
      if (duplicate) window.showToast?.(state.datasetFormMessage, true);
      else window.showToast?.('数据集已登记');
      state.datasetForm.sourceRecordId = '';
      state.datasetForm.payload = '{}';
      state.datasetBusy = false;
      await loadIntegrationSection('datasets');
      renderIntegrations();
    } catch (err) {
      state.datasetBusy = false;
      state.datasetFormError = err;
      window.showToast?.(`数据集登记未完成：${err.message}`, true);
      renderIntegrations();
    }
  }

  async function runIncrementalSync() {
    const connectorId = state.syncConnectorId || (document.getElementById('syncConnectorSelect') || {}).value || '';
    if (!connectorId) {
      state.syncError = new Error('请先选择连接器再触发增量同步。');
      state.syncResult = null;
      renderIntegrations();
      return;
    }
    state.syncBusy = true;
    state.syncError = null;
    state.syncResult = null;
    renderIntegrations();
    try {
      const result = await apiJson('/api/v1/integrations/sync/incremental', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(actorPayload({ connectorId })),
      });
      const failed = String((result.batch && result.batch.status) || '').toUpperCase() === 'FAILED';
      state.syncResult = result;
      if (failed) {
        state.syncError = new Error((result.batch && result.batch.errorMessage) || '增量同步失败，未完成更新。');
      } else {
        window.showToast?.('增量同步已完成，批次记录已刷新');
      }
      state.syncBusy = false;
      await loadSyncCursor(connectorId, { renderAfter: false });
      await loadIntegrationSection('datasets');
      renderIntegrations();
    } catch (err) {
      state.syncBusy = false;
      state.syncError = err;
      state.syncResult = err && err.body && typeof err.body === 'object' ? err.body : null;
      window.showToast?.(`增量同步未完成：${err.message}`, true);
      await loadSyncCursor(connectorId, { renderAfter: false });
      await loadIntegrationSection('datasets');
      renderIntegrations();
    }
  }

  function mappingPayloadFromForm(formEl) {
    const data = valueOf(formEl);
    return {
      connectorId: String(data.connectorId || '').trim(),
      sourcePath: String(data.sourcePath || '').trim(),
      targetKind: String(data.targetKind || '').trim(),
      targetField: String(data.targetField || '').trim(),
      mappingVersion: String(data.mappingVersion || 'v1').trim() || 'v1',
      transform: parseJsonObject(data.transform, '转换规则'),
      enumMap: parseJsonObject(data.enumMap, '枚举映射'),
    };
  }

  async function validateMappingPayload(payload) {
    if (!payload.connectorId || !payload.sourcePath || !payload.targetKind || !payload.targetField) {
      state.mappingValidation = { passed: false, errors: [{ message: '请完整填写连接器、来源字段路径、目标对象和目标字段。', field: '' }] };
      state.mappingValidationError = null;
      renderIntegrations();
      return;
    }
    state.mappingBusy = true;
    state.mappingValidation = null;
    state.mappingValidationError = null;
    state.actionError = null;
    state.actionMessage = '';
    renderIntegrations();
    try {
      const result = await apiJson('/api/v1/integrations/mappings/validate', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      state.mappingValidation = { ...result, passed: result.passed !== false, errors: Array.isArray(result.errors) ? result.errors : [] };
      state.mappingBusy = false;
      renderIntegrations();
    } catch (err) {
      state.mappingBusy = false;
      if (err && err.status === 422) {
        state.mappingValidation = {
          passed: false,
          errors: Array.isArray(err.errors) ? err.errors : [],
          issues: Array.isArray(err.issues) ? err.issues : [],
          raw: err.body || {},
        };
        state.mappingValidationError = null;
      } else {
        state.mappingValidationError = err;
      }
      renderIntegrations();
    }
  }

  async function validateMappingById(mappingId) {
    const mapping = state.mappings.find((item) => item.mappingId === mappingId);
    if (!mapping) return;
    await validateMappingPayload({
      connectorId: mapping.connectorId,
      sourcePath: mapping.sourcePath,
      targetKind: mapping.targetKind,
      targetField: mapping.targetField,
      mappingVersion: mapping.mappingVersion || 'v1',
      transform: mapping.transform || {},
      enumMap: mapping.enumMap || {},
    });
  }

  async function createMapping(formEl) {
    let payload;
    try {
      payload = mappingPayloadFromForm(formEl);
    } catch (err) {
      state.mappingValidationError = err;
      state.mappingValidation = null;
      renderIntegrations();
      return;
    }
    if (!payload.connectorId || !payload.sourcePath || !payload.targetKind || !payload.targetField) {
      state.mappingValidation = { passed: false, errors: [{ message: '请完整填写连接器、来源字段路径、目标对象和目标字段。', field: '' }] };
      state.mappingValidationError = null;
      renderIntegrations();
      return;
    }
    state.mappingBusy = true;
    state.mappingValidationError = null;
    state.actionError = null;
    state.actionMessage = '';
    renderIntegrations();
    try {
      await apiJson('/api/v1/integrations/mappings', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      state.actionMessage = '映射规则已保存为草稿，请校验并确认后再执行。';
      state.mappingForm.sourcePath = '';
      state.mappingForm.targetField = '';
      window.showToast?.(state.actionMessage);
      state.mappingBusy = false;
      await loadIntegrationSection('mappings');
      renderIntegrations();
    } catch (err) {
      state.mappingBusy = false;
      state.mappingValidationError = err;
      window.showToast?.(`映射保存未完成：${err.message}`, true);
      renderIntegrations();
    }
  }

  async function confirmMapping(mappingId) {
    if (!mappingId) return;
    if (!window.confirm('确认启用该映射规则？确认后将参与后续候选转换，操作会写入审计。')) return;
    state.mappingBusy = true;
    state.mappingValidationError = null;
    state.actionError = null;
    state.actionMessage = '';
    renderIntegrations();
    try {
      await apiJson(`/api/v1/integrations/mappings/${encodeURIComponent(mappingId)}/confirm`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(actorPayload({})),
      });
      state.actionMessage = '映射规则已确认启用。';
      window.showToast?.(state.actionMessage);
      state.mappingBusy = false;
      await loadIntegrationSection('mappings');
      renderIntegrations();
    } catch (err) {
      state.mappingBusy = false;
      state.mappingValidationError = err;
      window.showToast?.(`映射确认未完成：${err.message}`, true);
      renderIntegrations();
    }
  }

  async function executeMappings() {
    const connectorId = state.mappingExecuteForm.connectorId || (document.getElementById('mappingExecConnector') || {}).value || '';
    const mappingVersion = state.mappingExecuteForm.mappingVersion || (document.getElementById('mappingExecVersion') || {}).value || 'v1';
    if (!connectorId) {
      state.mappingExecuteError = new Error('请先选择要执行映射的连接器。');
      state.mappingExecuteResult = null;
      renderIntegrations();
      return;
    }
    if (!window.confirm(`确认对「${connectorLabel(connectorId)}」执行已确认映射？未通过校验的数据集将进入隔离区。`)) return;
    state.mappingBusy = true;
    state.mappingExecuteError = null;
    state.mappingExecuteResult = null;
    renderIntegrations();
    try {
      const result = await apiJson('/api/v1/integrations/mappings/execute', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(actorPayload({ connectorId, mappingVersion: mappingVersion.trim() || 'v1' })),
      });
      state.mappingExecuteResult = result;
      state.mappingBusy = false;
      await Promise.allSettled([loadIntegrationSection('candidates'), loadIntegrationSection('analysis')]);
      renderIntegrations();
    } catch (err) {
      state.mappingBusy = false;
      state.mappingExecuteError = err;
      renderIntegrations();
    }
  }

  async function loadCandidateDetail(candidateId) {
    if (!candidateId) return;
    state.selectedCandidateId = candidateId;
    state.candidateError = null;
    state.candidateActionMessage = '';
    state.candidateQuarantineId = '';
    try {
      state.selectedCandidate = await apiJson(`/api/v1/integrations/candidates/${encodeURIComponent(candidateId)}`);
    } catch (err) {
      state.selectedCandidate = null;
      state.candidateError = err;
    }
    renderIntegrations();
  }

  function promoteOutcomeMessage(result) {
    const outcome = String((result && result.outcome) || '').toUpperCase();
    const missing = Array.isArray(result && result.assembly && result.assembly.missingRequiredGroups)
      ? result.assembly.missingRequiredGroups
      : [];
    if (outcome === 'STAGED_INCOMPLETE') {
      const missingText = missing.length ? `（缺少：${missing.map((gid) => zhAssemblyGroup(gid)).join('、')}）` : '';
      return `已送入拼装区，当前等待缺失来源补齐${missingText}`;
    }
    if (outcome === 'BASELINE_ADOPTED') return '已与现有正式对象对齐并完成基线接管（未新增空修订）';
    if (outcome === 'IDEMPOTENT_REPLAY') return '内容与当前生效版本一致，已幂等忽略';
    if (outcome === 'PROMOTED') return '已拼齐并生成正式修订';
    return zhAssemblyOutcome(outcome || 'PROMOTED');
  }

  async function loadAssemblyDetail(targetKind, targetId) {
    if (!targetKind || !targetId) return;
    state.selectedAssemblyKey = `${targetKind}:${targetId}`;
    state.assemblyDetailError = null;
    state.assemblyActionError = null;
    state.assemblyActionMessage = '';
    state.assemblyReason = '';
    state.assemblyResolveKey = `assembly-resolve-${targetKind}-${targetId}-${Date.now()}`;
    try {
      state.selectedAssemblyDetail = await apiJson(
        `/api/v1/integrations/assemblies/${encodeURIComponent(targetKind)}/${encodeURIComponent(targetId)}`
      );
    } catch (err) {
      state.selectedAssemblyDetail = null;
      state.assemblyDetailError = err;
    }
    renderIntegrations();
  }

  async function resolveAssemblyConflict(targetKind, targetId, decision, contributionId) {
    if (!targetKind || !targetId || !decision) return;
    const reason = String(state.assemblyReason || '').trim();
    if (decision === 'ACCEPT_INCOMING_AS_NEXT_REVISION' && !reason) {
      state.assemblyActionError = new Error('确认以本次片段生成新修订时，必须填写裁决理由。');
      state.assemblyActionMessage = '';
      renderIntegrations();
      return;
    }
    state.assemblyBusy = true;
    state.assemblyActionError = null;
    state.assemblyActionMessage = '';
    renderIntegrations();
    try {
      const result = await apiJson(
        `/api/v1/integrations/assemblies/${encodeURIComponent(targetKind)}/${encodeURIComponent(targetId)}/resolve-conflict`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(actorPayload({
            decision,
            contributionId: contributionId || undefined,
            reason: reason || (decision === 'KEEP_CURRENT_ACTIVE' ? '保留当前有效版本' : ''),
            idempotencyKey: state.assemblyResolveKey || `assembly-resolve-${Date.now()}`,
          })),
        }
      );
      state.assemblyActionMessage = zhAssemblyOutcome(result.outcome || decision);
      const successMessage = state.assemblyActionMessage;
      state.assemblyReason = '';
      state.assemblyResolveKey = `assembly-resolve-${targetKind}-${targetId}-${Date.now()}`;
      window.showToast?.(successMessage);
      state.assemblyBusy = false;
      await Promise.allSettled([
        loadAssemblyDetail(targetKind, targetId),
        loadIntegrationSection('candidates'),
        loadIntegrationSection('analysis'),
      ]);
      state.assemblyActionMessage = successMessage;
      renderIntegrations();
    } catch (err) {
      state.assemblyBusy = false;
      state.assemblyActionError = friendlyAssemblyError(err);
      window.showToast?.(`冲突裁决未完成：${zhAssemblyError(err && err.errorCode) || err.message}`, true);
      renderIntegrations();
    }
  }

  async function promoteCandidate(candidateId) {
    if (!candidateId) return;
    if (!window.confirm('确认将该只读候选提升为正式对象或送入多源拼装区？系统将校验权威归属矩阵与字段组归属，冲突时不会覆盖已生效数据。')) return;
    state.candidateBusy = true;
    state.candidateError = null;
    state.candidateActionMessage = '';
    state.candidateQuarantineId = '';
    state.actionError = null;
    state.actionMessage = '';
    renderIntegrations();
    try {
      const result = await apiJson(`/api/v1/integrations/candidates/${encodeURIComponent(candidateId)}/promote`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(actorPayload({})),
      });
      const outcome = String(result.outcome || '').toUpperCase();
      state.selectedCandidate = result.candidate || { ...(state.selectedCandidate || {}), status: outcome === 'PROMOTED' ? 'PROMOTED' : 'STAGED_IN_ASSEMBLY' };
      state.candidateActionMessage = promoteOutcomeMessage(result);
      state.actionMessage = state.candidateActionMessage;
      window.showToast?.(state.candidateActionMessage);
      state.candidateBusy = false;
      await Promise.allSettled([loadIntegrationSection('candidates'), loadIntegrationSection('analysis')]);
      if (result.assembly && result.assembly.targetKind && result.assembly.targetId) {
        state.selectedAssemblyKey = `${result.assembly.targetKind}:${result.assembly.targetId}`;
      }
      renderIntegrations();
    } catch (err) {
      state.candidateBusy = false;
      state.candidateError = friendlyAssemblyError(err);
      const quarantineId = err && err.body && err.body.quarantineId ? err.body.quarantineId : '';
      state.candidateQuarantineId = quarantineId;
      state.candidateActionMessage = '';
      state.actionMessage = '';
      const friendly = zhAssemblyError(err && err.errorCode) || err.message;
      window.showToast?.(`候选提升未完成：${friendly}`, true);
      await Promise.allSettled([loadIntegrationSection('candidates'), loadIntegrationSection('analysis')]);
      renderIntegrations();
    }
  }

  // ======================================================================
  // 事件绑定与模块入口
  // ======================================================================
  function bindChangesRoot() {
    const root = document.getElementById('govChangesRoot');
    if (!root) return;
    root.addEventListener('click', (event) => {
      if (event.target.closest('#btnGovNewChange')) {
        state.newChangeOpen = !state.newChangeOpen;
        renderChanges();
        return;
      }
      if (event.target.closest('#btnGovCancelChange')) {
        state.newChangeOpen = false;
        renderChanges();
        return;
      }
      if (event.target.closest('#btnGovRefreshChanges')) {
        state.changesError = null;
        loadChanges({ preserveSelection: true }).then(renderChanges);
        return;
      }
      const rowBtn = event.target.closest('[data-change-id]');
      if (rowBtn) {
        loadChangeDetail(rowBtn.dataset.changeId);
        return;
      }
      if (event.target.closest('#btnGovApprove')) { runChangeAction('approve'); return; }
      if (event.target.closest('#btnGovApply')) { runChangeAction('apply'); return; }
      if (event.target.closest('#btnGovActivate')) { runChangeAction('activate'); return; }
      if (event.target.closest('#btnGovRollback')) { runChangeAction('rollback'); }
    });
    root.addEventListener('input', (event) => {
      const target = event.target;
      if (!target) return;
      if (target.closest('#formGovNewChange')) {
        if (target.name === 'title') state.changeForm.title = target.value;
        else if (target.name === 'description') state.changeForm.description = target.value;
        else if (target.name === 'requestedBy') state.changeForm.requestedBy = target.value;
        else if (target.name === 'targetVersion') state.changeForm.targetVersion = target.value;
      } else if (target.id === 'govEffectiveFrom') {
        state.changeAction.effectiveFrom = target.value;
      } else if (target.id === 'govRollbackBackup') {
        state.changeAction.backupName = target.value;
      }
    });
    root.addEventListener('submit', (event) => {
      if (event.target.id === 'formGovNewChange') {
        event.preventDefault();
        createChangeRequest(event.target);
      }
    });
  }

  function bindIntegrationsRoot() {
    const root = document.getElementById('govIntegrationsRoot');
    if (!root) return;
    root.addEventListener('click', (event) => {
      const tabBtn = event.target.closest('[data-integration-tab]');
      if (tabBtn) {
        state.integrationTab = tabBtn.dataset.integrationTab;
        renderIntegrations();
        if (!state.sectionLoaded[state.integrationTab]) {
          loadIntegrationSection(state.integrationTab).then(renderIntegrations);
        }
        return;
      }
      if (event.target.closest('#btnGovRefreshIntegrations')) {
        state.actionError = null;
        state.integrationLoaded = false;
        renderIntegrations();
        loadIntegrationAll().then(renderIntegrations);
        return;
      }
      const healthBtn = event.target.closest('[data-action="health"]');
      if (healthBtn) { checkConnectorHealth(healthBtn.dataset.connectorId); return; }
      const callDetailBtn = event.target.closest('[data-call-detail]');
      if (callDetailBtn) { loadCallDetail(callDetailBtn.dataset.callDetail); return; }
      if (event.target.closest('#btnCallResume')) { resumeCall(); return; }
      if (event.target.closest('#btnSyncCursorRefresh')) {
        loadSyncCursor(state.syncConnectorId || (document.getElementById('syncConnectorSelect') || {}).value || '');
        return;
      }
      if (event.target.closest('#btnSyncIncremental')) { runIncrementalSync(); return; }
      const validateBtn = event.target.closest('[data-mapping-validate]');
      if (validateBtn) { validateMappingById(validateBtn.dataset.mappingValidate); return; }
      const confirmBtn = event.target.closest('[data-mapping-confirm]');
      if (confirmBtn) { confirmMapping(confirmBtn.dataset.mappingConfirm); return; }
      if (event.target.closest('#btnMappingValidateForm')) {
        const formEl = document.getElementById('formMappingCreate');
        if (!formEl) return;
        try {
          validateMappingPayload(mappingPayloadFromForm(formEl));
        } catch (err) {
          state.mappingValidationError = err;
          state.mappingValidation = null;
          renderIntegrations();
        }
        return;
      }
      if (event.target.closest('#btnMappingExecute')) { executeMappings(); return; }
      const candBtn = event.target.closest('[data-candidate-detail]');
      if (candBtn) { loadCandidateDetail(candBtn.dataset.candidateDetail); return; }
      if (event.target.closest('#btnCandidateClose')) {
        state.selectedCandidateId = '';
        state.selectedCandidate = null;
        state.candidateError = null;
        renderIntegrations();
        return;
      }
      const promoteBtn = event.target.closest('#btnCandidatePromote');
      if (promoteBtn) { promoteCandidate(promoteBtn.dataset.candidateId); return; }
      const assemblyBtn = event.target.closest('[data-assembly-detail]');
      if (assemblyBtn) { loadAssemblyDetail(assemblyBtn.dataset.assemblyKind, assemblyBtn.dataset.assemblyId); return; }
      if (event.target.closest('#btnAssemblyClose')) {
        state.selectedAssemblyKey = '';
        state.selectedAssemblyDetail = null;
        state.assemblyDetailError = null;
        state.assemblyActionError = null;
        state.assemblyActionMessage = '';
        renderIntegrations();
        return;
      }
      const resolveBtn = event.target.closest('[data-assembly-resolve]');
      if (resolveBtn) {
        resolveAssemblyConflict(
          resolveBtn.dataset.assemblyKind,
          resolveBtn.dataset.assemblyId,
          resolveBtn.dataset.assemblyResolve,
          resolveBtn.dataset.contributionId || ''
        );
      }
    });
    root.addEventListener('input', (event) => {
      const target = event.target;
      if (!target) return;
      if (target.closest('#formIntegrationCall')) {
        if (target.name === 'connectorId') state.callForm.connectorId = target.value;
        else if (target.name === 'operation') state.callForm.operation = target.value;
        else if (target.name === 'idempotencyKey') state.callForm.idempotencyKey = target.value;
        else if (target.name === 'payload') state.callForm.payload = target.value;
        else if (target.name === 'maxAttempts') state.callForm.maxAttempts = target.value;
      } else if (target.closest('#formIntegrationDataset')) {
        if (target.name === 'connectorId') state.datasetForm.connectorId = target.value;
        else if (target.name === 'sourceRecordId') state.datasetForm.sourceRecordId = target.value;
        else if (target.name === 'sourceVersion') state.datasetForm.sourceVersion = target.value;
        else if (target.name === 'payload') state.datasetForm.payload = target.value;
      } else if (target.closest('#formMappingCreate')) {
        if (target.name === 'connectorId') state.mappingForm.connectorId = target.value;
        else if (target.name === 'mappingVersion') state.mappingForm.mappingVersion = target.value;
        else if (target.name === 'sourcePath') state.mappingForm.sourcePath = target.value;
        else if (target.name === 'targetKind') state.mappingForm.targetKind = target.value;
        else if (target.name === 'targetField') state.mappingForm.targetField = target.value;
        else if (target.name === 'transform') state.mappingForm.transform = target.value;
        else if (target.name === 'enumMap') state.mappingForm.enumMap = target.value;
      } else if (target.closest('#formCallReconcile')) {
        if (target.name === 'note') state.callActionNote = target.value;
        else if (target.name === 'response') state.callReconcileResponse = target.value;
      } else if (target.id === 'mappingExecVersion') {
        state.mappingExecuteForm.mappingVersion = target.value;
      } else if (target.id === 'assemblyResolveReason') {
        state.assemblyReason = target.value;
      }
    });
    root.addEventListener('change', (event) => {
      const target = event.target;
      if (!target) return;
      if (target.id === 'syncConnectorSelect') {
        state.syncConnectorId = target.value;
        state.syncResult = null;
        state.syncError = null;
        loadSyncCursor(target.value);
      } else if (target.id === 'mappingExecConnector') {
        state.mappingExecuteForm.connectorId = target.value;
      } else if (target.id === 'formCallReconcile' || (target.closest && target.closest('#formCallReconcile') && target.name === 'resolution')) {
        state.callReconcileResolution = target.value;
      }
    });
    root.addEventListener('submit', (event) => {
      event.preventDefault();
      const formEl = event.target;
      if (formEl.id === 'formIntegrationCall') submitManualCall(formEl);
      else if (formEl.id === 'formIntegrationDataset') submitDataset(formEl);
      else if (formEl.id === 'formMappingCreate') createMapping(formEl);
      else if (formEl.id === 'formCallReconcile') submitReconcile(formEl);
    });
  }

  async function loadActiveIntegrationForView() {
    if (!state.integrationTab) return;
    if (!state.sectionLoaded[state.integrationTab]) {
      await loadIntegrationSection(state.integrationTab);
    }
    renderIntegrations();
  }

  function refreshGovernanceOnModeChange() {
    if (document.getElementById('tab-gov-changes')?.classList.contains('active') && state.changesLoaded) renderChanges();
    if (document.getElementById('tab-gov-integrations')?.classList.contains('active') && state.integrationLoaded) renderIntegrations();
  }

  function bindGlobalEvents() {
    document.addEventListener('cdm:actor-changed', () => {
      if (document.getElementById('tab-gov-changes')?.classList.contains('active')) renderChanges();
      if (document.getElementById('tab-gov-integrations')?.classList.contains('active')) renderIntegrations();
    });
    document.addEventListener('cdm:view-mode-changed', () => {
      refreshGovernanceOnModeChange();
    });
  }

  bindChangesRoot();
  bindIntegrationsRoot();
  bindGlobalEvents();

  window.GovernanceIntegration = {
    async onShow(tabId) {
      if (tabId === 'gov-changes') {
        if (!state.changesLoaded) {
          renderChanges();
          await loadChanges({ preserveSelection: true });
        }
        renderChanges();
        return;
      }
      if (tabId === 'gov-integrations') {
        if (!state.integrationLoaded) {
          renderIntegrations();
          await loadIntegrationAll();
        } else {
          await loadActiveIntegrationForView();
          return;
        }
        renderIntegrations();
      }
    },
    reloadChanges: loadChanges,
    reloadIntegrations: loadIntegrationAll,
  };
}());