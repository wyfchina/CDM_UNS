/* 控制面界面中文术语映射（展示层唯一口径，对照 docs/glossary.md §8）。
 * 机器枚举值、字段名、错误码保持英文原值，仅在展示层映射为中文；新增术语须先补入本表。 */

const I18N_ZH = {
  connStatus: { RECEIVING: '接收中', STALE: '断流', NO_DATA: '无数据' },
  connStatusTone: { RECEIVING: 'ok', STALE: 'warn', NO_DATA: 'muted' },
  dataOrigin: { synthetic_demo: '模拟演示数据', simulation: '仿真数据', production: '生产数据' },
  authority: { candidate_not_approved: '候选·未确权', field_verified: '现场已核验', approved: '已批准' },
  protocol: { 'opc.tcp': 'OPC UA TCP', mqtt: 'MQTT', 'modbus.tcp': 'Modbus TCP', 'rest.client': 'REST 客户端' },
  draftState: { ADDED: '新增', MODIFIED: '修改', REMOVED: '移除' },
  draftTone: { ADDED: 'ok', MODIFIED: 'warn', REMOVED: 'danger' },
  assetClass: { ElectricNutrunner: '电动拧紧枪', HeliumLeakDetector: '氦质谱检漏仪', GenericDevice: '通用设备' },
  calibration: { VALID: '有效', EXPIRED: '已过期', PENDING: '待校准' },
  section: {
    pointBindings: '点位绑定',
    physicalAssets: '物理资产',
    assetConnections: '连接',
    deviceProfiles: '设备型号模板',
    assetRoleMappings: '角色挂接',
    edgeConditions: '边缘预处理规则',
    maxClockSkewMs: '时钟偏差容忍上限',
    governancePolicies: '业务策略门禁',
  },
  conditionType: {
    'condition.aggregate': '聚合',
    'condition.deadband': '死区',
    'condition.alarm': '断流告警',
  },
  workspace: {
    factory: '工厂控制面',
    governance: '标准与门禁治理',
  },
  writeStatus: {
    approved: '已批准启用',
    pendingReview: '二期候选待审',
  },
  guardStatus: {
    ACTIVE: '强制生效',
    TAMPER_ALERT: '检测到篡改',
  },
  fdlType: {
    PROPOSAL: '优化/处置建议',
    DECISION: '人工审批决断',
    OUTCOME: '现场实效复盘',
  },
  fdlActor: {
    AI_AGENT: 'AI 助手',
    HUMAN: '人工专家',
    SYSTEM: '规则系统',
  },
  fdlDecision: {
    APPROVED: '批准采纳',
    REJECTED: '驳回不采纳',
    DEFERRED: '暂缓观察',
    RECORDED: '已留存实效',
  },
  resultCode: {
    PASS: '合格',
    FAIL: '不合格',
  },
  timeQuality: {
    OK: '时间正常',
    CLOCK_SKEW_EXCEEDED: '时钟偏差过大',
  },
  ncrStatus: {
    CREATED: '待处置',
    IN_REVIEW: '评审中',
    CLOSED: '已关闭',
  },
  disposition: {
    REWORK: '返工复检',
    USE_AS_IS: '让步接收',
    SCRAP: '报废隔离',
  },
  condRunStatus: {
    IDLE: '尚未运行',
    SUCCESS: '运行正常',
    FAILED: '执行失败',
  },
  serviceHealth: {
    online: '运行正常',
    offline: '未连接',
    degraded: '状态异常',
  },
  unsNamespace: {
    telemetry: '设备运行采集',
    business: '业务单据事件',
    engineering: '工程标准变更',
  },
  dataClass: {
    metric: '测量指标',
    state: '运行状态',
    alarm: '设备告警',
    event: '作业事件',
    health: '设备健康',
    metadata: '设备档案',
    setpoint: '工艺设定',
    parameter: '过程参数',
  },
  pipelineStage: {
    Stage1_MergeRead: '工单与设备匹配',
    Stage2_Dedup: '重复信号过滤',
    Stage2_OnChangeFilter: '重复信号过滤',
    Stage3_CoreValidate: '标准与公差校验',
    Stage3_CoreValidation: '标准与公差校验',
    Stage4_LedgerCommit: '台账与质量包入账',
    Stage4_LedgerOutbox: '台账入账与消息排队',
    Stage4_Completed: '校验入账完成',
    DEC04_AssetSwap: '主备设备切换',
    OutboxRelay: '消息投递',
  },
  pipelineStatus: {
    COMMITTED: '已入账',
    DEDUP_SKIPPED: '已过滤重复',
    REJECTED: '已拦截拒收',
    FAILED: '执行失败',
    COMPLETED: '已完成',
    SUCCESS: '正常完成',
    METADATA_REFRESHED: '设备档案已刷新',
  },
  auditAction: {
    PUBLISH_CONFIG_DRAFT: '发布现场配置',
    ROLLBACK_CONFIG: '回滚历史配置',
    IMPORT_WORK_ORDERS: '导入生产工单',
    IMPORT_WORK_ORDER_EXCEL: '导入 Excel 生产工单',
    IMPORT_PRODUCT_SN: '导入单件产品档案',
    AUTO_TRIGGER_NCR: '超差自动开单',
    DISPOSE_NCR: '处置关闭异常单',
    DISPOSE_NONCONFORMANCE: '处置关闭不合格品单',
    RECORD_PROCESS_PARAMETER: '存档过程实测记录',
    RELEASE_QUALITY_GATE: '质量门签发放行',
    LOCK_AS_BUILT_RELATION: '锁定单件实装谱系',
    APPEND_FDL_PROPOSAL: '新增优化建议',
    APPEND_FDL_DECISION: '新增专家决断',
    APPEND_FDL_OUTCOME: '新增实效复盘',
    UPSERT_POINT_BINDING: '保存测点绑定',
    IMPORT_POINT_BINDINGS_CSV: '批量导入绑定',
    DELETE_UNREFERENCED_NODE: '清理无引用配置节点',
    SWAP_PHYSICAL_ASSET: '切换主备设备',
  },
  ruleCode: {
    T02: '版本号保护',
    T05: '放行权限校验',
    T06: '数据源真伪校验',
    T07: '发布权限校验',
    T09: '未登记测点拦截',
    T10: '时钟偏差提醒',
    AUDIT: '防篡改存证',
    COND: '预处理规范校验',
  },
  mcpTool: {
    cdm_list_standard_documents: '查询全部标准单据目录',
    cdm_get_canonical_relations: '查询单据关联规范',
    cdm_get_governance_gates: '查询两层门禁与策略',
    cdm_query_product_traceability: '按单件号查全流程追溯',
    cdm_query_work_order_context: '按工位查工单与公差',
    cdm_validate_candidate_payload: '预检数据是否符合标准',
  },
  objectKind: {
    ManufacturingRole: '制造工位角色',
    PhysicalAsset: '物理设备资产',
    DataPointDefinition: '标准测点定义',
    PointBinding: '设备端口映射',
    BOPRoute: '工艺路线',
    OperationDefinition: '标准工序定义',
    ProcessStandard: '工艺参数标准',
    WorkOrder: '生产工单',
    ProductSN: '单件产品序列号',
    MaterialLot: '物料批次',
    OperationExecution: '工序现场执行记录',
    ProcessParameterRecord: '过程参数实测记录',
    InspectionRecord: '质量检验记录',
    Nonconformance: '不合格品处置单',
    QualityGateRelease: '质量门放行签核',
    AsBuiltRelation: '单件实装谱系',
    SiteConfiguration: '现场产线配置',
    FeedbackRecord: '反馈档案记录',
  },
  env: {
    test: '测试环境',
    demo: '演示环境',
    vc: '虚拟调试环境',
    sim: '仿真环境',
    prod: '生产环境',
  },
  pointName: {
    'pt-torque-nm': '拧紧峰值扭矩',
    'pt-angle-deg': '拧紧终转角',
    'pt-helium-leak-rate': '氦质谱检漏漏率',
  },
  roleName: {
    'role-tightening-03': '总装拧紧与氦检漏工位',
  },
  assetName: {
    'asset-nutrunner-07': '7号电动拧紧枪',
    'asset-nutrunner-08': '8号备用电动拧紧枪',
    'asset-helium-02': '2号氦质谱检漏仪',
  },
  publisherName: {
    qms_publisher: '授权质量放行角色',
    mes_publisher: '生产执行系统（无放行权）',
    edge_app_publisher: '现场采集应用',
    plm_publisher: '工艺规划系统',
    simulator_edge: '模拟采集端',
  },
};

function zhConnStatus(code) { return I18N_ZH.connStatus[code] || code || '-'; }
function zhDataOrigin(v) { return I18N_ZH.dataOrigin[v] || v || '-'; }
function zhAuthority(v) { return I18N_ZH.authority[v] || v || '-'; }
function zhProtocol(v) { return I18N_ZH.protocol[v] || v || '-'; }
function zhAssetClass(v) { return I18N_ZH.assetClass[v] || v || '-'; }
function zhDraftState(v) { return I18N_ZH.draftState[v] || v || ''; }
function zhSection(v) { return I18N_ZH.section[v] || v; }
function zhConditionType(v) { return I18N_ZH.conditionType[v] || v; }
function zhWriteStatus(v) { return I18N_ZH.writeStatus[v] || v || '-'; }
function zhGuardStatus(v) { return I18N_ZH.guardStatus[v] || v || '-'; }
function zhFdlType(v) { return I18N_ZH.fdlType[v] || v || '-'; }
function zhFdlActor(v) { return I18N_ZH.fdlActor[v] || v || '-'; }
function zhFdlDecision(v) { return I18N_ZH.fdlDecision[v] || v || '-'; }
function zhResultCode(v) { return I18N_ZH.resultCode[v] || v || '-'; }
function zhTimeQuality(v) { return I18N_ZH.timeQuality[v] || v || '-'; }
function zhNcrStatus(v) { return I18N_ZH.ncrStatus[v] || v || '-'; }
function zhDisposition(v) { return I18N_ZH.disposition[v] || v || '-'; }
function zhCondRunStatus(v) { return I18N_ZH.condRunStatus[v] || v || '尚未运行'; }
function zhServiceHealth(v) { return I18N_ZH.serviceHealth[v] || v || '-'; }
function zhUnsNamespace(v) { return I18N_ZH.unsNamespace[v] || v || '-'; }
function zhDataClass(v) { return I18N_ZH.dataClass[v] || v || '-'; }
function zhPipelineStage(v) { return I18N_ZH.pipelineStage[v] || v || '-'; }
function zhPipelineStatus(v) { return I18N_ZH.pipelineStatus[v] || v || '-'; }
function zhAuditAction(v) {
  if (v && String(v).startsWith('ROLLBACK_CONFIG')) return '回滚历史配置';
  return I18N_ZH.auditAction[v] || v || '-';
}
function zhEnv(v) { return I18N_ZH.env[v] || v || '-'; }
function zhStopInfo(text) {
  if (!text) return '处理完成';
  return String(text)
    .replace(/result=PASS/g, '公差合格')
    .replace(/result=FAIL/g, '公差不合格')
    .replace(/timeQuality=OK/g, '时间正常')
    .replace(/timeQuality=CLOCK_SKEW_EXCEEDED/g, '时钟偏差过大')
    .replace(/CLOCK_SKEW_EXCEEDED/g, '时钟偏差过大')
    .replace(/\bPASS\b/g, '合格')
    .replace(/\bFAIL\b/g, '不合格');
}
function zhRuleCode(v) { return I18N_ZH.ruleCode[v] || v || '-'; }
function zhMcpTool(v) { return I18N_ZH.mcpTool[v] || v || '-'; }
function zhObjectKind(v) { return I18N_ZH.objectKind[v] || v || '-'; }
function zhPointName(v) { return I18N_ZH.pointName[v] || v || '-'; }
function zhRoleName(v) { return I18N_ZH.roleName[v] || v || '-'; }
function zhAssetName(v) { return I18N_ZH.assetName[v] || v || '-'; }
function zhPublisherName(v) { return I18N_ZH.publisherName[v] || v || '-'; }

function isEngineeringView() {
  return document.documentElement.getAttribute('data-view-mode') === 'engineering';
}

function renderTechDetails(summary, innerHtml) {
  const openAttr = isEngineeringView() ? ' open' : '';
  return `<details class="tech-details"${openAttr}><summary>${escapeHtml(summary)}</summary><div class="tech-details-body">${innerHtml}</div></details>`;
}

const BACKUP_REASON_ZH = {
  PUBLISH_CONFIG_DRAFT: '发布草稿前备份',
  UPSERT_POINT_BINDING: '保存点位绑定前备份',
  IMPORT_POINT_BINDINGS_CSV: 'CSV 导入绑定前备份',
  DELETE_UNREFERENCED_NODE: '删除无引用节点前备份',
  SWAP_PHYSICAL_ASSET: '切换物理资产前备份',
};
function zhBackupReason(v) {
  if (!v) return '-';
  if (v.startsWith('ROLLBACK_CONFIG')) return '回滚前备份';
  return BACKUP_REASON_ZH[v] || v;
}
