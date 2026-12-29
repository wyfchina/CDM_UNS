/* 控制面界面中文术语映射（展示层唯一口径，对照 docs/glossary.md §8）。
 * 机器枚举值、字段名、错误码保持英文原值，仅在展示层映射为中文；新增术语须先补入本表。 */

const I18N_ZH = {
  connStatus: { RECEIVING: '接收中', STALE: '断流', NO_DATA: '无数据' },
  connStatusTone: { RECEIVING: 'ok', STALE: 'warn', NO_DATA: 'muted' },
  dataOrigin: { synthetic_demo: '模拟演示数据', simulation: '仿真数据', production: '生产数据', integration_dataset: '接入数据集' },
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
    ADOPT_WORK_ORDER: '接收并锁定工单',
    CONFIRM_PRODUCT: '确认单件身份',
    START_OPERATION: '开始工序执行',
    REQUEST_INSPECTION: '提交检验申请',
    CONSUME_MATERIAL: '登记物料消耗',
    REVOKE_QUALITY_RELEASE: '撤回质量放行',
    REVOKE_QUALITY_RELEASE_HOLD_PRODUCT: '撤回放行并暂扣单件',
    ATTACH_WORK_ORDER_PROCESS: '挂接工单工艺上下文',
    EXECUTE_BUSINESS_ACTION: '执行制造业务动作',
    CLOSED_LOOP_RUN: '执行单件制造闭环',
    CLOSED_LOOP_RESUME: '续跑恢复制造闭环',
    CLOSED_LOOP_ASYNC_EVENT: '接收异步业务事件',
    APPLY_SOURCE_REVISION: '应用来源修订',
    ACTIVATE_SITE_CONFIG: '激活现场配置',
    CREATE_CHANGE_REQUEST: '新建治理变更单',
    APPROVE_CHANGE_REQUEST: '审批治理变更单',
    SCHEDULE_CHANGE_REQUEST: '排期治理变更',
    APPLY_CHANGE_REQUEST: '应用治理变更',
    ACTIVATE_CHANGE_REQUEST: '激活治理变更',
    ROLLBACK_CHANGE_REQUEST: '回滚治理变更',
    CHANGE_REQUEST_STALE: '变更单失效待重审',
    STORE_CREDENTIAL: '保存连接器凭据',
    ROTATE_CREDENTIAL: '轮换连接器凭据',
    REVOKE_CREDENTIAL: '吊销连接器凭据',
    BACKUP_LEDGER: '备份账本',
    INTEGRATION_CALL: '调用外部系统',
    RESUME: '续跑恢复',
    INTEGRATION_CALL_RESUME: '续跑恢复外部调用',
    MANUAL_RECONCILE: '人工核对外部调用',
    INTEGRATION_CALL_RECONCILE: '人工核对外部调用',
    INTEGRATION_SYNC_BATCH: '执行增量同步批次',
    SAVE_INTEGRATION_MAPPING: '保存映射规则',
    CONFIRM_INTEGRATION_MAPPING: '确认映射规则',
    EXECUTE_INTEGRATION_MAPPING: '执行映射转换',
    PROMOTE_INTEGRATION_CANDIDATE: '外部候选转正式记录',
    PROMOTE_INTEGRATION_CANDIDATE_REJECTED: '候选提升被拒绝',
    RESOLVE_ASSEMBLY_CONFLICT: '裁决多源拼装冲突',
    PROMOTE_ASSEMBLED_OBJECT: '拼装生成正式修订',
    LOT_STATUS_INITIALIZED: '初始化批次状态',
    LOT_IMPACT_ASSESSMENT_OPENED: '打开批次影响评估',
    SYNC_LOT_IMPACT_FACT: '同步批次影响事实',
    LOT_IMPACT_SYNC: '同步物料批次影响',
    LOT_IMPACT_ASSESSED: '完成批次影响评估',
    LOT_STATUS_CHANGED: '变更批次状态',
    LOT_IMPACT_CONTAINED: '围堵受影响产品',
    LOT_IMPACT_CLOSED: '关闭批次影响处置',
    LOT_IMPACT_EVENT_INGESTED: '批次影响事件已处理',
    LOT_IMPACT_EVENT_REJECTED: '批次影响事件被拒绝',
    CONTAIN_AFFECTED_PRODUCT: '暂扣受影响单件',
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
    ProgramPackage: '受控程序包',
    ControlRecipe: '参数配方',
    ProcessBatch: '批处理单据',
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
  roleName: {
    'role-tightening-03': '总装拧紧与氦检漏工位',
    operator: '操作员',
    'team-lead': '班组长',
    'quality-engineer': '质量人员',
    'equipment-engineer': '设备人员',
    'governance-approver': '治理审批人',
    'platform-admin': '平台管理员',
    auditor: '只读审计',
    'lot-controller': '批次影响分析控制员',
  },
  governanceStatus: {
    SUBMITTED: '待审批',
    APPROVED: '已批准待应用',
    SCHEDULED: '已排期待激活',
    EFFECTIVE: '已生效',
    ROLLED_BACK: '已回滚',
    STALE: '草稿已变更需重审',
  },
  loopRunStatus: {
    RUNNING: '执行中',
    COMPLETED: '已完成',
    NEEDS_RECONCILIATION: '需要人工核对',
    REJECTED: '已拒绝',
    FAILED: '执行失败',
  },
  loopStepStatus: {
    PENDING: '待执行',
    RUNNING: '执行中',
    COMPLETED: '已完成',
    FAILED: '执行失败',
    NEEDS_RECONCILIATION: '需人工核对',
    REJECTED: '已拒绝',
    SKIPPED: '已跳过',
  },
  loopStepName: {
    read_work_order: '读取生产工单',
    read_bop_route: '读取工艺路线',
    read_operation_definitions: '读取工序标准',
    read_material_lot: '读取物料批次',
    attach_process: '挂接工艺上下文',
    adopt_work_order: '接收并锁定工单',
    confirm_product: '确认单件身份',
    read_product: '读取单件产品',
    start_operation: '开始工序执行',
    record_parameters: '记录过程参数',
    consume_material: '登记物料消耗',
    request_inspection: '提交质量检验',
    release_quality_gate: '签核质量放行',
    build_traceability: '生成单件制造履历',
  },
  lotImpactStatus: {
    OPEN: '待评估',
    ASSESSED: '已评估',
    CONTAINED: '已围堵',
    CLOSED: '已关闭',
  },
  lotStatus: {
    AVAILABLE: '可用',
    ALLOCATED: '已分配',
    CONSUMED: '已消耗',
    HOLD: '暂扣',
    BLOCKED: '已冻结',
    QUARANTINED: '已隔离',
    RELEASED: '已放行',
    SCRAPPED: '已报废',
  },
  flowStage: {
    AT_SITE: '现场在场',
    IN_STOCK: '库存',
    IN_TRANSIT: '在途',
    SHIPPED: '已发运',
    UNKNOWN: '状态未知',
  },
  gapCode: {
    MISSING_PRODUCT_OBJECT: '缺少受影响产品档案',
    MISSING_PRODUCT_FLOW_STATE: '缺少产品流转状态',
    MISSING_WORK_ORDER_OBJECT: '缺少工单上下文',
    MISSING_OPERATION_EXECUTION: '缺少工序执行记录',
    MISSING_PROCESS_PARAMETER_RECORD: '缺少过程参数记录',
    MISSING_INSPECTION_RECORD: '缺少检验记录',
    MISSING_QUALITY_GATE_RELEASE: '缺少质量放行记录',
    MISSING_AS_BUILT_RELATION: '缺少单件实装谱系',
    MISSING_CONSUMPTION_RECORD: '缺少物料消耗记录',
    MISSING_INVENTORY_BREAKDOWN: '缺少库存数量分解',
    QUANTITY_IMBALANCE: '数量不平衡',
    OVER_CONSUMED: '消耗数量超过批次总量',
    MISSING_FACT_PROVENANCE: '履历事实来源凭据不完整',
    TRACEABILITY_UNAVAILABLE: '单件履历暂不可用',
  },
  integrationStatus: {
    SUCCEEDED: '成功',
    FAILED: '失败',
    PENDING: '待重试',
    NEEDS_RECONCILIATION: '需要人工核对',
    REJECTED: '已拒绝',
    RESOLVED_MANUALLY: '已人工核对',
    RESOLVED: '已核对确认',
  },
  mappingStatus: {
    DRAFT: '草稿待确认',
    CONFIRMED: '已确认',
    VALIDATED: '已校验',
    REJECTED: '已拒绝',
  },
  candidateStatus: {
    READ_ONLY_CANDIDATE: '只读候选',
    PROMOTED: '已转为正式对象',
    REJECTED: '已拒绝',
    QUARANTINED: '已隔离',
    STAGED_IN_ASSEMBLY: '已送入拼装待补齐',
  },
  assemblyStatus: {
    INCOMPLETE: '待拼齐',
    PROMOTED: '已拼齐生效',
    CONFLICTED: '存在冲突待裁决',
  },
  contributionStatus: {
    ACTIVE: '当前生效',
    SUPERSEDED: '已被新版本替代',
    CONFLICTED: '冲突待裁决',
    REJECTED: '已驳回',
  },
  assemblyGroup: {
    erp_plan: 'ERP 工单计划信息',
    plm_process: 'PLM 工艺路线与冻结公差',
    mes_execution: '生产执行状态（现场受控动作）',
  },
  assemblyField: {
    workOrderId: '工单业务标识',
    workOrderCode: '生产工单号',
    productCode: '产品编码',
    targetQuantity: '计划数量',
    assignedRoleId: '执行岗位',
    adoptedBopRouteRef: '采用工艺路线',
    adoptedOperationRef: '采用标准工序',
    adoptedProcessStandards: '采用工艺标准',
    frozenToleranceSpecs: '冻结公差规格',
    orderStatus: '工单状态',
    receivedBy: '接收人',
    receivedAt: '接收时间',
    toleranceSpecCount: '公差规格数量',
    governedPointIds: '受控测点清单',
    frozenToleranceSha256: '冻结公差指纹',
    productSnId: '单件产品标识',
    productSn: '单件产品编码',
  },
  assemblyOriginMode: {
    INBOUND_CONTRIBUTION: '外部系统权威写入',
    CONTROLLED_ACTION: '现场受控动作写入',
    ASSEMBLY_METADATA: '系统拼装元数据',
    INITIAL_CONTROLLED_DEFAULT: '系统受控初始默认',
    EXISTING_OFFICIAL_BASELINE: '既有正式对象基线',
    ASSEMBLY_COMPUTED: '系统自动计算（只读）',
    assembly_computed: '系统自动计算（只读）',
    dynamic_derived_view: '动态派生视图（只读）',
  },
  assemblyOutcome: {
    STAGED_INCOMPLETE: '已送入拼装区，当前等待缺失来源补齐',
    BASELINE_ADOPTED: '已与现有正式对象对齐并完成基线接管（未新增空修订）',
    IDEMPOTENT_REPLAY: '内容与当前生效版本一致，已幂等忽略',
    PROMOTED: '已拼齐并生成正式修订',
    KEEP_CURRENT_ACTIVE: '已保留当前有效版本，本次冲突片段已驳回',
    ACCEPT_INCOMING_AS_NEXT_REVISION: '已确认以本次片段生成新的正式修订',
  },
  assemblyError: {
    E_ASSEMBLY_INCOMPLETE: '多源字段尚未拼齐，暂不能生成正式修订',
    E_ASSEMBLY_GROUP_INCOMPLETE: '当前来源缺少该字段组的必填内容',
    E_ASSEMBLY_GROUP_VIOLATION: '当前来源携带了不属于其权威范围的字段',
    E_ASSEMBLY_STALE_SOURCE_VERSION: '来源版本过旧或版本格式不符合要求',
    E_ASSEMBLY_VERSION_CONTENT_CONFLICT: '同一版本号下的内容与已生效版本不一致',
    E_ASSEMBLY_BASELINE_CONFLICT: '首次拼装值与既有正式对象不一致',
    E_ASSEMBLY_ORIGIN_MIX_FORBIDDEN: '生产数据与仿真演示数据禁止混合拼装',
    E_ASSEMBLY_TERMINAL_STATE_BLOCKED: '对象已处于完工或取消终态，禁止自动改版',
    E_ASSEMBLY_CONFLICT_UNRESOLVED: '当前没有可裁决的冲突，或冲突尚未处理',
    E_ASSEMBLY_COMPUTED_FIELD_READONLY: '系统自动计算字段只读，不能由外部来源写入',
    E_ASSEMBLY_COMPUTED_CYCLE_DETECTED: '自动计算字段存在循环依赖，配置不可用',
    E_ASSEMBLY_COMPUTED_EVAL_FAILED: '自动计算字段求值失败，请检查输入数据',
    E_MAPPING_VALIDATION: '字段内容不符合接入映射要求（如必填为空、数值或公差文本非法）',
    E_AUTHORITY_VIOLATION: '当前来源写入了不属于其负责范围的字段',
    E_UNIT_MISSING: '计量单位缺失，暂无法换算数量',
    E_UNIT_UNREGISTERED: '计量单位未登记，暂无法换算数量',
    E_POINT_UNREGISTERED: '测点尚未在站点注册，禁止接收该实测数据',
    E_QUALITY_OPEN_NCR_BLOCKED: '存在未关闭的不合格品处理单，质量门暂不能放行',
    E_TIME_INVALID_FORMAT: '时间格式不符合约定，无法判定数据时间质量',
    E_TIME_MISSING_TZ: '时间缺少时区信息，无法无歧义换算',
    E_DATASET_VERSION_CONFLICT: '同一版本号下的数据内容与已接收版本不一致',
    W_TIME_CLOCK_SKEW: '设备时钟偏差超过允许范围',
    W_TIME_TRANSPORT_DELAY: '采集或传输延迟超过允许范围',
    E_RESULT_LIMIT_EXCEEDED: '查询返回行数超过允许上限，已中止本次读取',
    E_TOLERANCE_INVALID_RANGE: '公差下限大于上限，上下限倒挂',
    E_TOLERANCE_TARGET_OUT_OF_RANGE: '目标值超出公差上下限范围',
    E_TOLERANCE_INVALID_NUMBER: '公差数值无效（不能为空、布尔值、无穷大或非数字）',
    E_TOLERANCE_UNIT_MISSING: '公差规格缺少工程单位',
    E_TOLERANCE_DUPLICATE_POINT: '同一工单内存在重复测点公差',
    E_TOLERANCE_SPEC_INVALID: '冻结公差规格格式无效',
    E_BUSINESS_CODE_INVALID: '业务编码不符合规范（不能为空、含换行/制表符、首尾空格或超过 128 字符）',
    E_OPERATION_STANDARD_REFS_REQUIRED: '进入执行冻结期的工序至少需要关联一项受控工艺标准，请先补充工艺标准再开工',
    E_ROLE_HIERARCHY_SCOPE_INCOMPLETE: '用于现场数据采集的制造工位必须补全企业、厂区、区域、工作中心与工作单元五级位置',
    E_GOV_ORIGIN_OVERRIDE_FORBIDDEN: '数据来源声明与连接器配置不一致，已隔离',
    E_IDENTITY_CONFLICT: '请求头与请求体中的操作人身份不一致，已拒绝',
    E_ASSET_HIERARCHY_CYCLE: '设备上下级关系形成了循环，请检查上级设备指向是否正确',
    E_ASSET_HIERARCHY_INVALID_PARENT: '上级设备引用无效，必须指向正确的设备对象且不能使用动态最新版本',
    E_ASSET_HIERARCHY_LEVEL_ORDER: '设备层级顺序不正确，上级设备必须高于下级设备且不能同级挂接',
    E_ASSET_HIERARCHY_MISSING_PARENT: '上级设备在当前设备清单中不存在，请先补全上级设备档案',
    E_PHASE_DUPLICATE_CODE: '同一工序内存在重复的工步编号，请确保每道工步编号唯一',
    E_PHASE_DUPLICATE_SEQUENCE: '同一工序内存在重复的工步顺序号，请为每道工步安排唯一顺序',
    E_PHASE_NOT_IN_DEFINITION: '现场执行的工步未在工序定义中声明，请核对标准工序步骤',
    E_PHASE_SEQUENCE_MISMATCH: '现场执行的工步顺序号与工序定义不一致，请按标准顺序执行',
    E_PHASE_INVALID_TIME_RANGE: '工步起止时间无效，必须带时区且完工时间不得早于开工时间',
    E_PROGRAM_PACKAGE_INVALID_PATH: '受控程序包内文件路径不安全，不能使用绝对路径、反斜杠或向上跳转目录',
    E_PROGRAM_PACKAGE_DUPLICATE_FILE: '受控程序包内存在同名文件，请只保留唯一一份程序文件',
    E_PROGRAM_PACKAGE_EMPTY_RELEASE: '正式发布的受控程序包至少需要包含一份程序文件',
    E_RECIPE_PARAM_INVALID_RANGE: '参数配方范围无效，参数列表不能为空且下限不能大于上限',
    E_RECIPE_PARAM_SETPOINT_OUT_OF_RANGE: '参数配方设定值超出了允许的上下限范围',
    E_RECIPE_PARAM_INVALID_NUMBER: '参数配方中的数值无效，必须填写有限的数字',
    E_RECIPE_PARAM_UNIT_MISSING: '参数配方缺少工程单位，请补充计量单位后再发布',
    E_RECIPE_PARAM_DUPLICATE_POINT: '同一工步下同一测点重复配置了配方参数，请只保留唯一配置',
    E_BATCH_EMPTY_MEMBERS: '整批处理单据至少需要包含一件产品，请先选择同炉或同槽产品',
    E_BATCH_DUPLICATE_MEMBER: '整批处理单据中同一件产品重复出现，请只保留一次',
    E_BATCH_INVALID_REF: '单据关联对象无效，请确认引用的对象类型正确、编号完整且未使用动态最新版本',
    E_BATCH_INVALID_TIME_RANGE: '批处理起止时间无效，必须带时区且完成时间不得早于开始时间',
    E_PACKML_INVALID_STATE: '设备运行状态无效，必须属于标准十七种运行状态之一且状态原因不能为空',
    E_PACKML_INVALID_UNIT_MODE: '设备运行模式无效，请选择生产、维修、手动、半自动、清洗或换型之一',
    E_ANCHOR_BUNDLE_INVALID: '主档快照包参数或内容不符合要求，暂不能生成或验证',
    E_ANCHOR_BUNDLE_HASH_MISMATCH: '主档快照包指纹校验不一致，内容可能已被改动',
    E_ANCHOR_BUNDLE_LEAKAGE: '主档快照包混入了只应属于专业视图或规划假设的内容，已拒绝',
    E_EXTERNAL_ID_MAP_INVALID: '外部编号映射记录无效，请检查编号、目标对象与版本信息',
    E_EXTERNAL_ID_MAP_CONFLICT: '同一外部编号版本指向了不同的内部对象，映射存在冲突',
    E_FDL_INVALID_WINDOW: '实绩校准窗口起止时间无效，请检查时间格式与时区且结束时间需晚于开始时间',
    E_FDL_INVALID_FILTER: '实绩校准筛选条件无效，工位角色和工序定义不能填写空白内容',
  },
  connectorHealth: {
    HEALTHY: '连接正常',
    UNHEALTHY: '连接异常',
    UNKNOWN: '尚未检查',
  },
  syncBatchStatus: {
    SUCCEEDED: '同步成功',
    FAILED: '同步失败',
    PARTIAL: '部分成功',
    RUNNING: '同步中',
  },
  credentialStatus: {
    ACTIVE: '有效',
    REVOKED: '已吊销',
    EXPIRED: '已过期',
  },
  credentialType: {
    api_key: 'API 密钥',
    oauth: '授权凭据',
    token: '访问令牌',
  },
  systemKind: {
    MES: '生产执行系统',
    QMS: '质量管理系统',
    ERP: '企业资源计划系统',
    PLM: '产品生命周期管理系统',
    WMS: '仓储管理系统',
    SCADA: '监控采集系统',
    DEVICE_GATEWAY: '设备接入网关',
    TIME_SERIES: '时序数据库',
    SIMULATOR: '模拟器',
    PDM: '产品数据管理系统',
    CMMS: '设备维护系统',
    EDGE_PIPELINE: '现场采集管道',
    CONTROL_PLANE: '控制面服务',
    UNKNOWN: '来源系统待确认',
  },
  logLevel: {
    DEBUG: '调试信息',
    INFO: '正常信息',
    WARNING: '提醒',
    WARN: '提醒',
    ERROR: '错误',
  },
  dataOriginTech: {
    synthetic_demo: '模拟演示数据',
    simulation: '仿真数据',
    production: '生产数据',
    integration_dataset: '接入数据集',
  },
  sourceSystem: {
    MES: '生产执行系统',
    QMS: '质量管理系统',
    ERP: '企业资源计划系统',
    PLM: '产品生命周期管理系统',
    WMS: '仓储管理系统',
    'SIM-MES': '模拟生产执行系统',
    'SIM-QMS': '模拟质量管理系统',
    'SIM-ERP': '模拟企业资源计划系统',
    'SIM-PLM': '模拟产品生命周期管理系统',
    'SIM-WMS': '模拟仓储管理系统',
    EDGE_PIPELINE: '现场采集管道',
    CONTROL_PLANE: '控制面服务',
    MANUAL_UI: '人工录入',
    SIMULATOR: '模拟器',
    EXCEL_ADAPTER: '受控表格导入',
    DEVICE_GATEWAY: '设备接入网关',
    TIME_SERIES: '时序数据库',
    UNKNOWN: '来源系统待确认',
  },
  executionStatus: {
    NOT_STARTED: '未开始',
    PENDING: '待执行',
    IN_PROGRESS: '进行中',
    RUNNING: '执行中',
    COMPLETED: '已完成',
    DONE: '已完成',
    FAILED: '执行异常',
    ABORTED: '已中止',
  },
  orderStatus: {
    RELEASED: '已下达',
    IN_PROGRESS: '执行中',
    COMPLETED: '已完工',
    CANCELLED: '已取消',
    CLOSED: '已关闭',
    UNKNOWN: '状态未知',
  },
  lifecycleState: {
    IN_PROCESS: '在制',
    HOLD: '暂扣',
    QUARANTINED: '已隔离',
    RELEASED: '已放行',
    SHIPPED: '已发运',
    SCRAPPED: '已报废',
    UNKNOWN: '状态未知',
  },
  integrationOperation: {
    'read-work-order': '读取生产工单',
    'read-work-orders': '读取生产工单列表',
    'incremental-work-orders': '增量同步生产工单',
    'read-product-sn': '读取单件产品',
    'read-material-lot': '读取物料批次',
    'read-material-consumptions': '读取物料消耗记录',
    'read-as-built-relations': '读取单件实装谱系',
    'read-bop-route': '读取工艺路线',
    'read-operation-definitions': '读取标准工序定义',
    'read-parameter-records': '读取过程参数记录',
    'read-inspections': '读取质量检验记录',
    'read-quality-gate-releases': '读取质量放行记录',
    'health-check': '健康检查',
    'health_check': '健康检查',
  },
  lineageStatus: {
    conflict: '冲突待裁决',
    missing_authority: '缺少权威源',
    manual_fallback: '手工兜底',
    pending: '待拼齐',
    active: '正常生效',
  },
  lineageWriteMode: {
    inbound_contribution: '上游权威写入',
    controlled_action_only: '现场受控动作更新',
    computed_readonly: '系统自动计算（只读）',
    inbound_readonly: '上游同步只读',
    bidirectional_controlled: '双向受控协同',
    manual_fallback: '人工表格兜底',
  },
  lineageChannel: {
    api_sync: '接口同步',
    api_and_stream: '接口与消息流',
    message_stream: '实时消息流',
    readonly_view: '只读视图',
    internal_compute: '平台内部受控计算',
    manual_excel: '人工表格导入',
    missing: '未配置接入通道',
  },
  visualStatus: {
    pass: '合格',
    failed: '超差 / 存在未关闭异常',
    no_data: '暂无数据',
    neutral: '纯结构示意',
  },
};

function zhConnStatus(code) { return I18N_ZH.connStatus[code] || code || '-'; }
function zhDataOrigin(v) { return I18N_ZH.dataOrigin[v] || (v ? zhUnknownValue(v) : '-'); }
function zhAuthority(v) { return I18N_ZH.authority[v] || (v ? zhUnknownValue(v) : '-'); }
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
  if (!v) return '-';
  const key = String(v);
  if (key.startsWith('ROLLBACK_CONFIG')) return '回滚历史配置';
  if (key.startsWith('PROMOTE_INTEGRATION_CANDIDATE:')) return '候选转正式记录';
  return I18N_ZH.auditAction[key] || `${key}（未识别）`;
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
function zhRoleName(v) { return I18N_ZH.roleName[v] || (v ? `${v}（未识别）` : '-'); }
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

function zhUnknownValue(value) {
  return `${value}（未识别）`;
}
function zhMap(group, value, fallback = '-') {
  const table = I18N_ZH[group] || {};
  if (value == null || value === '') return fallback;
  return table[value] || table[String(value).toUpperCase()] || zhUnknownValue(value);
}
function zhOrderStatus(v) { return zhMap('orderStatus', v, '状态待确认'); }
function zhLifecycleState(v) { return zhMap('lifecycleState', v, '状态待确认'); }
function zhGovernanceStatus(v) { return zhMap('governanceStatus', v, '未知状态'); }
function zhLoopRunStatus(v) { return zhMap('loopRunStatus', v, '未知状态'); }
function zhLoopStepStatus(v) { return zhMap('loopStepStatus', v, '未知状态'); }
function zhLoopStepName(v) { return zhMap('loopStepName', v, '处理步骤'); }
function zhLotImpactStatus(v) { return zhMap('lotImpactStatus', v, '未知状态'); }
function zhLotStatus(v) { return zhMap('lotStatus', v, '未知状态'); }
function zhFlowStage(v) { return zhMap('flowStage', v, '状态未知'); }
function zhGapCode(v) { return zhMap('gapCode', v, '待核对缺口'); }
function zhIntegrationStatus(v) { return zhMap('integrationStatus', v, '未知状态'); }
function zhMappingStatus(v) { return zhMap('mappingStatus', v, '待确认'); }
function zhCandidateStatus(v) { return zhMap('candidateStatus', v, '只读候选'); }
function _zhAssemblyMap(group, value, fallback) {
  if (value == null || value === '') return fallback;
  return (I18N_ZH[group] || {})[value] || fallback;
}
function zhAssemblyStatus(v) { return _zhAssemblyMap('assemblyStatus', v, '状态待确认'); }
function zhAssemblyGroup(v) { return _zhAssemblyMap('assemblyGroup', v, '待确认字段组'); }
function zhAssemblyField(v) { return _zhAssemblyMap('assemblyField', v, '业务字段'); }
function zhAssemblyOriginMode(v) { return _zhAssemblyMap('assemblyOriginMode', v, '来源待确认'); }
function zhAssemblyOutcome(v) { return _zhAssemblyMap('assemblyOutcome', v, '处理完成'); }
function zhAssemblyError(v) { return _zhAssemblyMap('assemblyError', v, '拼装处理未完成，请查看技术细节或联系管理员。'); }
function zhConnectorHealth(v) { return zhMap('connectorHealth', v, '尚未检查'); }
function zhSyncBatchStatus(v) { return zhMap('syncBatchStatus', v, '未知状态'); }
function zhCredentialStatus(v) { return zhMap('credentialStatus', v, '未知状态'); }
function zhCredentialType(v) { return zhMap('credentialType', v, '连接凭据'); }
function zhSystemKind(v) { return zhMap('systemKind', v, '外部系统'); }
function zhLogLevel(v) { return zhMap('logLevel', v, '信息'); }
function zhRoleLabel(v) { return I18N_ZH.roleName[v] || (v ? zhUnknownValue(v) : '-'); }
function zhExecutionStatus(v) {
  if (v == null || v === '') return '状态待确认';
  const key = String(v).toUpperCase();
  return I18N_ZH.executionStatus[key] || zhUnknownValue(v);
}
function zhIntegrationOperation(v) {
  if (v == null || v === '') return '外部系统调用';
  return I18N_ZH.integrationOperation[v] || zhUnknownValue(v);
}
function zhSourceSystem(v) {
  const key = String(v || '').trim();
  if (!key || key.toUpperCase() === 'UNKNOWN') return '来源系统待确认';
  const tables = [I18N_ZH.sourceSystem || {}, I18N_ZH.systemKind || {}];
  for (const table of tables) {
    const mapped = table[key] || table[key.toUpperCase()];
    if (mapped) return mapped;
  }
  return zhUnknownValue(key);
}
function zhLineageStatus(v) { return (I18N_ZH.lineageStatus || {})[v] || '状态待确认'; }
function zhLineageWriteMode(v) { return (I18N_ZH.lineageWriteMode || {})[v] || '受控接入'; }
function zhLineageChannel(v) { return (I18N_ZH.lineageChannel || {})[v] || '待确认通道'; }
function zhVisualStatus(v) { return (I18N_ZH.visualStatus || {})[v] || '暂无数据'; }
