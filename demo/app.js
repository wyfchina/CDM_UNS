(() => {
  "use strict";

  const BASE_TIME = "2026-12-16T08:00:00+08:00";

  // 4 个演示剧本配置
  const SCENARIOS = {
    normal: {
      id: "normal",
      name: "剧本 1：正常冻结过站与出包",
      env: "demo",
      bannerType: "ok",
      bannerTitle: "当前处于正常闭环状态：工单与工艺已冻结，当站实测参数合格，质量门允许放行",
      bannerDesc: "伺服作动器组件 SN-ACT-20261216-0042 已完成主法兰螺栓拧紧与氦检漏采集，全部通过单一契约校验并写入本地台账，可一键预览并导出单件质量包。",
      workOrder: {
        workOrderId: "WO-202612-0088",
        revision: "rev-3",
        productSn: "SN-ACT-20261216-0042",
        productName: "伺服作动器部装组件",
        bopRouteRef: "BOPRoute:bop-actuator-assy:rev-4",
        processStdRef: "ProcessStandard:std-tighten-18nm:rev-2",
        freezeStatus: "已冻结锁定",
        dataOrigin: "synthetic_demo",
        authorityStatus: "demo_approved_flow"
      },
      torque: { value: 18.4, target: 18.0, min: 16.5, max: 19.5, unit: "N·m", pass: true },
      leak: { value: 0.018, target: 0.05, max: 0.05, unit: "Pa·m³/s", pass: true },
      temp: { value: 22.6, min: 18.0, max: 26.0, unit: "°C", pass: true },
      curve: [2.1, 4.8, 8.9, 12.6, 15.8, 17.6, 18.4, 18.4, 18.3],
      networkOnline: true,
      gateStatus: "PASS",
      gateLabel: "允许放行（已齐备全部证据）",
      blockReason: null,
      loopSteps: [
        { num: "STEP 1 · 建标冻结", name: "工艺与点表锁定", status: "ok", detail: "BOPRoute rev-4 与 4 组标准点位已冻结" },
        { num: "STEP 2 · 工单采用", name: "工单锁定工艺基线", status: "ok", detail: "WO-202612-0088 已绑定冻结版本与序列号" },
        { num: "STEP 3 · 采集防错", name: "当站实测与规则校验", status: "ok", detail: "扭矩 18.4 N·m / 气密 0.018 均在公差内" },
        { num: "STEP 4 · 放行出包", name: "质量门签核与单件包", status: "ok", detail: "AsBuiltRelation 已关联，可导出质量包" }
      ],
      pipelineStates: [
        { status: "ok", summary: "已读取 OPC UA + 拼装 WO-202612-0088" },
        { status: "ok", summary: "OnChange 去重通过，保留循环结束峰值" },
        { status: "ok", summary: "T04/T05/T09/T10 校验全部通过" },
        { status: "ok", summary: "已入账 SYNC_OUTBOX 与 AUDIT" },
        { status: "ok", summary: "队列清空，已直通投递 EMQX" }
      ]
    },
    unfrozen: {
      id: "unfrozen",
      name: "剧本 2：未冻结工艺与扭矩越界拦截",
      env: "demo",
      bannerType: "err",
      bannerTitle: "入口防错已触发阻断：引用了未冻结工艺草稿（pendingReview）且拧紧峰值 21.9 N·m 超出公差上限 19.5 N·m",
      bannerDesc: "系统在进入上游账本前已当场截停，未允许该件进入质量放行；已自动生成异常记录 NCR-20261216-019，可在第 6 模块查看阻断证据并模拟处置闭环。",
      workOrder: {
        workOrderId: "WO-202612-0091",
        revision: "rev-1",
        productSn: "SN-ACT-20261216-0043",
        productName: "伺服作动器部装组件",
        bopRouteRef: "BOPRoute:bop-actuator-assy:rev-5-draft",
        processStdRef: "ProcessStandard:std-tighten-18nm:rev-3-draft",
        freezeStatus: "未冻结（pendingReview）",
        dataOrigin: "synthetic_demo",
        authorityStatus: "candidate_not_approved"
      },
      torque: { value: 21.9, target: 18.0, min: 16.5, max: 19.5, unit: "N·m", pass: false },
      leak: { value: 0.021, target: 0.05, max: 0.05, unit: "Pa·m³/s", pass: true },
      temp: { value: 23.1, min: 18.0, max: 26.0, unit: "°C", pass: true },
      curve: [2.4, 5.5, 10.2, 14.9, 18.5, 20.6, 21.9, 21.8, 21.7],
      networkOnline: true,
      gateStatus: "BLOCKED",
      gateLabel: "已阻断放行（待异常处置闭环）",
      blockReason: "命中两项拦截规则：① 工单引用的工艺修订为 pendingReview 未冻结状态；② 拧紧扭矩实测 21.9 N·m > 上限 19.5 N·m（FAIL）。",
      loopSteps: [
        { num: "STEP 1 · 建标冻结", name: "发现未冻结修订", status: "err", detail: "rev-5-draft 仍处于 pendingReview，未冻结" },
        { num: "STEP 2 · 工单采用", name: "工单引用合规告警", status: "warn", detail: "WO-202612-0091 企图引用未批准工艺版" },
        { num: "STEP 3 · 采集防错", name: "校验门当场截停", status: "err", detail: "扭矩 21.9 N·m 超差 + 触发 NCR-019" },
        { num: "STEP 4 · 放行出包", name: "质量门锁死禁止出包", status: "err", detail: "必须先完成异常处置与复检合格" }
      ],
      pipelineStates: [
        { status: "ok", summary: "已采集 21.9 N·m 并拼装工单上下文" },
        { status: "ok", summary: "TimedBuffer 已截取超差前后 5s 曲线" },
        { status: "err", summary: "ModelValidation 截停：版本未冻结且扭矩越界" },
        { status: "warn", summary: "已写入异常队列，禁止写入正式放行区" },
        { status: "ok", summary: "异常告警已推送质量待办通道" }
      ]
    },
    sim_leak: {
      id: "sim_leak",
      name: "剧本 3：仿真数据混入生产阻断（T06）",
      env: "prod（越权投递测试）",
      bannerType: "err",
      bannerTitle: "核心治理红线 T06 已拦截：标记为 simulation 的仿真载荷试图发布到 prod 生产基线与质量放行门",
      bannerDesc: "依据来源与仿真隔离红线，任何 dataOrigin = simulation 或 synthetic_demo 的消息在 Outbox 约束与发布网关前被强制阻断，绝不允许伪装为生产批准事实。",
      workOrder: {
        workOrderId: "WO-202612-SIM99",
        revision: "rev-1",
        productSn: "SN-SIM-VIRTUAL-099",
        productName: "伺服作动器数字孪生仿真件",
        bopRouteRef: "BOPRoute:bop-actuator-assy:rev-4",
        processStdRef: "ProcessStandard:std-tighten-18nm:rev-2",
        freezeStatus: "仿真上下文（禁止进生产）",
        dataOrigin: "simulation",
        authorityStatus: "candidate_not_approved"
      },
      torque: { value: 18.0, target: 18.0, min: 16.5, max: 19.5, unit: "N·m", pass: true },
      leak: { value: 0.015, target: 0.05, max: 0.05, unit: "Pa·m³/s", pass: true },
      temp: { value: 22.0, min: 18.0, max: 26.0, unit: "°C", pass: true },
      curve: [2.0, 4.5, 8.6, 12.2, 15.4, 17.2, 18.0, 18.0, 18.0],
      networkOnline: true,
      gateStatus: "BLOCKED",
      gateLabel: "已阻断越权投递（T06 来源隔离）",
      blockReason: "目标 Topic 为 prod/engineering/.../EngineeringBaselineApproved/v1，但载荷 dataOrigin=simulation，违反来源隔离规则（T06）。",
      loopSteps: [
        { num: "STEP 1 · 建标冻结", name: "目标环境为 prod", status: "ok", detail: "生产基线仅接收 production 且已批准载荷" },
        { num: "STEP 2 · 工单采用", name: "识别到仿真标签", status: "warn", detail: "来源为 simulation，仅允许进入 sim/ 命名空间" },
        { num: "STEP 3 · 采集防错", name: "Outbox 发布门硬阻断", status: "err", detail: "命中 T06 约束，在本地事务门前直接拒绝" },
        { num: "STEP 4 · 放行出包", name: "禁止生成正式质量档案", status: "err", detail: "已写入防篡改审计黑名单记录" }
      ],
      pipelineStates: [
        { status: "ok", summary: "收到来自虚拟仿真节点的测试报文" },
        { status: "ok", summary: "数据格式与数值看似完全正常" },
        { status: "err", summary: "T06 阻断：simulation 禁止发往 prod 基线" },
        { status: "err", summary: "数据库 CHECK + 发布门拒绝写入 Outbox" },
        { status: "ok", summary: "已记录审计签名（未污染生产 Broker）" }
      ]
    },
    offline_sync: {
      id: "offline_sync",
      name: "剧本 4：断网本地缓存与恢复补传",
      env: "demo",
      bannerType: "warn",
      bannerTitle: "车间内网临时断开：Store-and-Forward 已接管本地保底，工位继续作业不丢数",
      bannerDesc: "当前已拦截离线期间完成的 2 笔工序实测事件在本地 SYNC_OUTBOX 队列排队。点击右上角或下方“恢复网络并按幂等键补传”，可观察按序补传与重复投递去重（T01/T03）。",
      workOrder: {
        workOrderId: "WO-202612-0089",
        revision: "rev-2",
        productSn: "SN-ACT-20261216-0044",
        productName: "伺服作动器部装组件",
        bopRouteRef: "BOPRoute:bop-actuator-assy:rev-4",
        processStdRef: "ProcessStandard:std-tighten-18nm:rev-2",
        freezeStatus: "已冻结锁定",
        dataOrigin: "synthetic_demo",
        authorityStatus: "demo_approved_flow"
      },
      torque: { value: 18.2, target: 18.0, min: 16.5, max: 19.5, unit: "N·m", pass: true },
      leak: { value: 0.019, target: 0.05, max: 0.05, unit: "Pa·m³/s", pass: true },
      temp: { value: 22.8, min: 18.0, max: 26.0, unit: "°C", pass: true },
      curve: [2.0, 4.9, 9.1, 12.8, 15.9, 17.5, 18.2, 18.2, 18.1],
      networkOnline: false,
      gateStatus: "PENDING_SYNC",
      gateLabel: "本地已验证通过，等待网络恢复补传",
      blockReason: null,
      loopSteps: [
        { num: "STEP 1 · 建标冻结", name: "离线规则本地可用", status: "ok", detail: "站点冻结配置已缓存在本地 SQLite" },
        { num: "STEP 2 · 工单采用", name: "工单离线继续作业", status: "ok", detail: "WO-202612-0089 本地上下文完整" },
        { num: "STEP 3 · 采集防错", name: "本地检验合格入队", status: "warn", detail: "2 笔事件已安全落盘 SYNC_OUTBOX 等待补传" },
        { num: "STEP 4 · 放行出包", name: "补传完成后自动闭环", status: "warn", detail: "恢复网络后将按幂等键无重复同步" }
      ],
      pipelineStates: [
        { status: "ok", summary: "本地持续采集 18.2 N·m 与 0.019 气密值" },
        { status: "ok", summary: "OnChange 与曲线打包正常执行" },
        { status: "ok", summary: "本地契约校验通过" },
        { status: "ok", summary: "状态与待发消息同事务写入 SYNC_OUTBOX" },
        { status: "warn", summary: "EMQX 断连中：队列深度 2，按 5s 退避等待" }
      ]
    }
  };

  // 5 类核心接入连接器示例数据（收敛自 HighByte 1,122 个连接器类）
  const CONNECTIONS = [
    {
      id: "conn-tightening",
      name: "1 号伺服拧紧控制器",
      protocol: "OPC UA",
      endpoint: "opc.tcp://10.20.3.15:4840",
      status: "online",
      interval: "100 ms / 事件触发",
      clockOffsetMs: 4,
      readsPerMin: 312,
      note: "主法兰 6 颗螺栓终拧扭矩与转角实时采集",
      points: [
        { rawAddr: "ns=2;s=Ch1.FinalTorque", pointId: "pt.tighten.torque_peak", rev: "v1.2", unit: "N·m", range: "0–35", registered: true, latest: "18.4", targetModel: "ProcessParameterRecord", targetField: "torquePeakNm" },
        { rawAddr: "ns=2;s=Ch1.FinalAngle", pointId: "pt.tighten.angle_deg", rev: "v1.1", unit: "deg", range: "0–720", registered: true, latest: "142.5", targetModel: "ProcessParameterRecord", targetField: "tightenAngleDeg" },
        { rawAddr: "ns=2;s=Ch1.CycleStatus", pointId: "pt.tighten.cycle_ok", rev: "v1.0", unit: "bool", range: "0/1", registered: true, latest: "OK", targetModel: "OperationExecution", targetField: "cycleStatus" }
      ]
    },
    {
      id: "conn-leak",
      name: "氦质谱气密检漏仪（前置边缘网关转接）",
      protocol: "MQTT",
      endpoint: "spBv1.0/factory-a/DDATA/edge-gw-01/leak-tester-02",
      status: "online",
      interval: "单次检漏完成触发",
      clockOffsetMs: 11,
      readsPerMin: 18,
      note: "老旧串口设备经现场边缘网关转成 Sparkplug 3.0 原生路径接入（禁止前置环境段）",
      points: [
        { rawAddr: "metrics/leak_rate_pa_m3_s", pointId: "pt.leak.he_rate", rev: "v1.0", unit: "Pa·m³/s", range: "0–1.0", registered: true, latest: "0.018", targetModel: "ProcessParameterRecord", targetField: "leakRatePaM3s" },
        { rawAddr: "metrics/chamber_pressure_kpa", pointId: "pt.leak.chamber_kpa", rev: "v1.0", unit: "kPa", range: "0–500", registered: true, latest: "248.2", targetModel: "OperationExecution", targetField: "chamberPressureKpa" }
      ]
    },
    {
      id: "conn-env",
      name: "洁净间温湿度采集仪",
      protocol: "OPC UA",
      endpoint: "opc.tcp://10.20.3.22:4840",
      status: "online",
      interval: "5 s 周期",
      clockOffsetMs: 6,
      readsPerMin: 24,
      note: "监控装配工位环境条件是否符合精密装配大纲",
      points: [
        { rawAddr: "ns=3;s=Env.TempC", pointId: "pt.env.temperature_c", rev: "v1.0", unit: "°C", range: "10–40", registered: true, latest: "22.6", targetModel: "ProcessParameterRecord", targetField: "envTempC" },
        { rawAddr: "ns=3;s=Env.HumidityPct", pointId: "pt.env.humidity_rh", rev: "v1.0", unit: "%RH", range: "20–80", registered: true, latest: "43.5", targetModel: "OperationExecution", targetField: "envHumidityPct" }
      ]
    },
    {
      id: "conn-mes-excel",
      name: "起步期受控工单导入表（Excel / CSV）",
      protocol: "Excel",
      endpoint: "受控工单与BOM导入表_v1.xlsx",
      status: "online",
      interval: "工单下达批量导入",
      clockOffsetMs: 2,
      readsPerMin: 2,
      note: "企业未直连 ERP/MES 前使用受控表格导入工单号与冻结工艺路线引用，保留单元格溯源坐标",
      points: [
        { rawAddr: "Sheet1!B2 (WorkOrderNo)", pointId: "ctx.wo.work_order_id", rev: "v1.0", unit: "string", range: "-", registered: true, latest: "WO-202612-0088", targetModel: "WorkOrder", targetField: "workOrderId + revision" },
        { rawAddr: "Sheet1!D2 (FrozenBOPRev)", pointId: "ctx.wo.bop_route_ref", rev: "v1.0", unit: "string", range: "-", registered: true, latest: "rev-4", targetModel: "WorkOrder", targetField: "bopRouteRef" }
      ]
    },
    {
      id: "conn-plm-rest",
      name: "MES / PLM 工艺与序列号接口（REST）",
      protocol: "REST",
      endpoint: "https://mes.local/api/v1/workorders/adopt",
      status: "online",
      interval: "扫码开工 / 冻结发布触发",
      clockOffsetMs: 3,
      readsPerMin: 8,
      note: "直连 MES/PLM 接收产品 SN、冻结工艺参数标准与扫码投料批次",
      points: [
        { rawAddr: "body.productSn", pointId: "ctx.wo.product_sn", rev: "v1.0", unit: "string", range: "-", registered: true, latest: "SN-ACT-20261216-0042", targetModel: "ProcessParameterRecord", targetField: "productSnRef" },
        { rawAddr: "body.processStandardRef", pointId: "ctx.wo.process_std_ref", rev: "v1.0", unit: "string", range: "-", registered: true, latest: "std-tighten-18nm:rev-2", targetModel: "WorkOrder", targetField: "processStandardRef" },
        { rawAddr: "body.materialLots[0].lotId", pointId: "ctx.mat.seal_lot_id", rev: "v1.0", unit: "string", range: "-", registered: true, latest: "LOT-SEAL-202611", targetModel: "OperationExecution", targetField: "materialLots[]" }
      ]
    },
    {
      id: "conn-qms-sql",
      name: "QMS 历史检验与异常台账库",
      protocol: "SQL",
      endpoint: "jdbc:postgresql://10.20.8.10:5432/qms_ledger (只读校验+受控回写)",
      status: "standby",
      interval: "事件驱动写入",
      clockOffsetMs: 3,
      readsPerMin: 6,
      note: "查询来料检验结论及回写单件质量放行索引",
      points: [
        { rawAddr: "t_material_lot_cert.status", pointId: "ctx.mat.lot_cert_status", rev: "v1.0", unit: "enum", range: "PASS/HOLD", registered: true, latest: "PASS", targetModel: "QualityGateRelease", targetField: "requiredEvidenceRefs[]" }
      ]
    }
  ];

  // 4 个核心模型模板（只读锁定，不可运行期随意改字段）
  const MODELS = [
    {
      id: "ProcessParameterRecord",
      domain: "域 C · 现场执行与参数观测",
      cnName: "过程参数记录",
      standardMapping: "ISA-95 JobResponse + OPC UA DataValue (profile_subset)",
      kind: "ProcessParameterRecord",
      revision: "1.2.0",
      externalVersion: "MES-SPEC-2026.09",
      owner: "工艺与质量数据管护人",
      fields: [
        { name: "recordId + revision", type: "string", pointId: null, source: "规则核心自动签发", desc: "规范身份唯一主键" },
        { name: "workOrderRef", type: "kind+id+rev", pointId: "ctx.wo.work_order_id", source: "工单上下文映射", desc: "关联冻结生产工单" },
        { name: "productSnRef", type: "kind+id+rev", pointId: "ctx.wo.product_sn", source: "扫码工位实例绑定", desc: "单件产品序列号主线" },
        { name: "processStandardRef", type: "kind+id+rev", pointId: "ctx.wo.process_std_ref", source: "冻结工艺标准引用", desc: "决定目标值与公差上下限" },
        { name: "torquePeakNm", type: "real64", pointId: "pt.tighten.torque_peak", source: "直采数值映射", desc: "主法兰终拧扭矩峰值 (N·m)" },
        { name: "tightenAngleDeg", type: "real64", pointId: "pt.tighten.angle_deg", source: "直采数值映射", desc: "终拧旋转角度 (deg)" },
        { name: "leakRatePaM3s", type: "real64", pointId: "pt.leak.he_rate", source: "Sparkplug 桥接映射", desc: "氦质谱气密漏率 (Pa·m³/s)" },
        { name: "envTempC", type: "real64", pointId: "pt.env.temperature_c", source: "环境传感器映射", desc: "洁净间实时环境温度 (°C)" },
        { name: "resultCode", type: "enum(PASS/FAIL)", pointId: null, source: "单一规则引擎计算", desc: "依据 ProcessStandard 自动判定，禁止脚本私改" }
      ]
    },
    {
      id: "WorkOrder",
      domain: "域 B · 工艺定义与工单采用",
      cnName: "生产工单（含冻结采用）",
      standardMapping: "ISA-95 OperationsRequest / JobOrder (profile_subset)",
      kind: "WorkOrder",
      revision: "1.1.0",
      externalVersion: "ERP-WO-v4",
      owner: "生产计划与工艺部",
      fields: [
        { name: "workOrderId + revision", type: "string", pointId: "ctx.wo.work_order_id", source: "受控表格 / MES 导入", desc: "工单唯一身份" },
        { name: "bopRouteRef", type: "kind+id+rev", pointId: "ctx.wo.bop_route_ref", source: "PLM 冻结工艺路线", desc: "禁止使用 latest 动态别名" },
        { name: "processStandardRef", type: "kind+id+rev", pointId: "ctx.wo.process_std_ref", source: "PLM/QMS 参数标准", desc: "工单下达即锁定的判定基线" },
        { name: "authorityStatus", type: "enum", pointId: null, source: "工程发布门禁检查", desc: "须为冻结批准状态方可上线" }
      ]
    },
    {
      id: "OperationExecution",
      domain: "域 C · 现场执行与参数观测",
      cnName: "工序执行实例",
      standardMapping: "ISA-95 SegmentResponse (profile_subset)",
      kind: "OperationExecution",
      revision: "1.0.0",
      externalVersion: "MES-OP-v2",
      owner: "车间制造执行团队",
      fields: [
        { name: "executionId + revision", type: "string", pointId: null, source: "开工作业自动创建", desc: "单次工位作业实例" },
        { name: "cycleStatus", type: "enum(OK/NOK)", pointId: "pt.tighten.cycle_ok", source: "lookup-maps 枚举映射", desc: "由设备循环完成信号映射为标准状态" },
        { name: "carrierInPos", type: "enum(OK/NOK)", pointId: "pt.agv.in_pos", source: "AGV 到位信号映射", desc: "在制载体进入工位锁定区确认信号（悬空或接入后实时生效）" },
        { name: "chamberPressureKpa", type: "real64", pointId: "pt.leak.chamber_kpa", source: "Sparkplug 桥接映射", desc: "检漏腔体测试压力 (kPa)" },
        { name: "envHumidityPct", type: "real64", pointId: "pt.env.humidity_rh", source: "环境传感器映射", desc: "洁净间相对湿度 (%RH)" },
        { name: "materialLots[]", type: "MaterialLot[]", pointId: "ctx.mat.seal_lot_id", source: "投料扫码上下文绑定", desc: "实装密封圈/紧固件批次谱系" }
      ]
    },
    {
      id: "QualityGateRelease",
      domain: "域 D · 质量检验与实装证据",
      cnName: "质量门放行裁决",
      standardMapping: "企业质量放行规范 (enterprise_extension)",
      kind: "QualityGateRelease",
      revision: "1.0.0",
      externalVersion: "QMS-QG-2026",
      owner: "质量保证部（QMS 权威源）",
      fields: [
        { name: "qualityGateReleaseId + revision", type: "string", pointId: null, source: "质量门签核服务", desc: "放行凭证主键" },
        { name: "requiredEvidenceRefs[]", type: "kind+id+rev[]", pointId: "ctx.mat.lot_cert_status", source: "来料资质校验 + 实测证据汇总", desc: "证据不全时强制 BLOCKED" },
        { name: "openNonconformanceCount", type: "int32", pointId: null, source: "异常闭环检查", desc: "必须为 0 方可放行" },
        { name: "asBuiltPackageDigest", type: "sha256", pointId: null, source: "单件质量包签名摘要", desc: "交付归档不可篡改指纹" }
      ]
    }
  ];

  // 受控流水线 5 个阶段（无自由脚本节点）
  const PIPE_STAGES = [
    {
      code: "Stage 01 · Read / MergeRead",
      title: "触发读取与上下文拼装",
      purpose: "把设备实测数据与当前冻结工单、产品 SN、物料批次自动拼装，替代手工二次录单。",
      config: "Trigger: 拧紧循环完成事件 + 5s 定时兜底 | Merge: 绑定 WO 当前冻结快照"
    },
    {
      code: "Stage 02 · OnChange / TimedBuffer",
      title: "降噪过滤与曲线窗口截取",
      purpose: "空转/稳态不乱发；状态变化或超差时自动保留前后 5 秒拧紧曲线窗口。",
      config: "Deadband: ±0.05 N·m | Window: pre 2.5s / post 2.5s"
    },
    {
      code: "Stage 03 · ModelValidation",
      title: "单一规则与契约校验门禁",
      purpose: "调用核心规则库一次性校核版本冻结(T02/T05)、来源隔离(T06)、点位注册(T09)与时钟偏差(T10)。",
      config: "RuleSource: core/uns_rules + cdm_gates (禁用现场自定义 JS 修改口径)"
    },
    {
      code: "Stage 04 · Outbox & Audit",
      title: "本地事务留痕与防篡改审计",
      purpose: "状态更新与待发消息同事务写入本地 SYNC_OUTBOX；记录 TRIGGER_EVENTS / STAGE_EVENTS 供断网保底与排障。",
      config: "DB: SQLite 分库隔离 (state.db / cache.db / pipeline-activity.db / audit.db)"
    },
    {
      code: "Stage 05 · Store-and-Forward",
      title: "可靠投递与断网自动补传",
      purpose: "在线时直推 EMQX 与时序库；断网时按上限本地排队，恢复后按幂等键顺序退避补传。",
      config: "StoreForwardSettings: enabled=true, maxEntries=50000, waitOnFailureInterval=5s"
    }
  ];

  // UNS 树定义
  const UNS_TOPICS = [
    {
      id: "eng-baseline",
      group: "1. 工程治理空间（Engineering）",
      path: "{env}/engineering/aerospace-demo/bop-freeze/EngineeringBaselineApproved/v1",
      dataClass: "governance",
      publisher: "PLM / 工程发布门禁",
      steward: "总工艺师办公室",
      sla: "事件驱动 / 强一致",
      qos: "QoS 1 · 不 retained",
      retention: "永久审计留痕",
      desc: "专门用于发布并校验工程基线批准事件，受 T06 硬拦截保护，禁止仿真/演练数据写入 prod。"
    },
    {
      id: "biz-wo",
      group: "2. 业务事件空间（Business Events）",
      path: "{env}/uns/factory-a/site-x/business/production/WorkOrderReleased/v1",
      dataClass: "business",
      publisher: "ERP / MES（或受控工单导入）",
      steward: "生产计划负责人",
      sla: "事件驱动 < 5s",
      qos: "QoS 1 · Outbox 保障",
      retention: "主账本长期保存",
      desc: "工单下达事件，内含冻结的 MBOM / BOPRoute / ProcessStandard 修订引用。"
    },
    {
      id: "biz-param",
      group: "2. 业务事件空间（Business Events）",
      path: "{env}/uns/factory-a/site-x/business/execution/ProcessParameterRecorded/v1",
      dataClass: "business",
      publisher: "EdgeApp / MES",
      steward: "车间质量工程师",
      sla: "单次工序结束 < 2s",
      qos: "QoS 1 · 幂等键去重",
      retention: "账本索引永久 + 曲线冷归档",
      desc: "带工单、产品 SN、标准版本与 PASS/FAIL 判定结果的过程参数事实事件。"
    },
    {
      id: "biz-ncr",
      group: "2. 业务事件空间（Business Events）",
      path: "{env}/uns/factory-a/site-x/business/quality/NonconformanceCreated/v1",
      dataClass: "business",
      publisher: "QMS / MES",
      steward: "质量保证部",
      sla: "触发即发 < 2s",
      qos: "QoS 1 · 必达",
      retention: "永久质量档案",
      desc: "当站参数超差或引用未冻结版本被拦截时自动生成的异常记录事件。"
    },
    {
      id: "biz-gate",
      group: "2. 业务事件空间（Business Events）",
      path: "{env}/uns/factory-a/site-x/business/quality/QualityGateReleased/v1",
      dataClass: "business",
      publisher: "QMS",
      steward: "质量授权放行官",
      sla: "签核即发",
      qos: "QoS 1 · 必达",
      retention: "永久质量档案",
      desc: "汇总全部实测与异常清零证据后的质量门放行裁决事件。"
    },
    {
      id: "ot-meta",
      group: "3. 运行数据空间（Telemetry / State）",
      path: "{env}/uns/factory-a/site-x/area-a/line-1/station-3/role-tightening-03/metadata/v1",
      dataClass: "metadata",
      publisher: "OT 边缘接入层",
      steward: "OT 点位管理员",
      sla: "配置变更时发布",
      qos: "QoS 1 · 允许 retained",
      retention: "最新配置快照 + 版本留痕",
      desc: "发布工位点位清单、工程单位、量程与物理设备绑定版本；换设备不改 Topic 路径。"
    },
    {
      id: "ot-metric",
      group: "3. 运行数据空间（Telemetry / State）",
      path: "{env}/uns/factory-a/site-x/area-a/line-1/station-3/role-tightening-03/metric/v1",
      dataClass: "metric",
      publisher: "OT 边缘接入层",
      steward: "设备工程组",
      sla: "100 ms 采样 / 窗口聚合",
      qos: "QoS 0/1 · 不默认 retained",
      retention: "边缘缓冲 + 关键工序曲线归档",
      desc: "高频测量数值帧（仅携带 pointId、数值、顺序号、双时间戳与质量码，保持轻量）。"
    },
    {
      id: "spb-leak",
      group: "4. Sparkplug 原生隔离通道",
      path: "spBv1.0/factory-a/DDATA/edge-gw-01/leak-tester-02",
      dataClass: "sparkplug",
      publisher: "前置边缘网关 edge-gw-01",
      steward: "OT 网络管理员",
      sla: "检漏完成即发",
      qos: "Sparkplug 3.0 原生",
      retention: "经桥接规范化后入库",
      desc: "遵守 T08 规范：保持 Sparkplug 3.0 原生路径，严禁前置 {env} 或追加 /v1。"
    }
  ];

  // 4 条端到端 Data Thread（把 2.点表 → 3.模型 → 4.流水门禁 → 5.UNS落位 → 6.质量包 串成一条血缘）
  const DATA_THREADS = [
    {
      id: "thread-torque",
      label: "Thread 1 · 拧紧扭矩采控主线",
      connId: "conn-tightening",
      pointId: "pt.tighten.torque_peak",
      modelId: "ProcessParameterRecord",
      fieldName: "torquePeakNm",
      pipeStageIdx: 0,
      unsTopicId: "biz-param",
      secondaryUnsTopicId: "ot-metric",
      qualityItemIdx: 2,
      ruleFocus: "公差上限 19.5 N·m · 曲线窗口 TimedBuffer · T09 点位白名单"
    },
    {
      id: "thread-leak",
      label: "Thread 2 · 氦检漏 Sparkplug 闭环",
      connId: "conn-leak",
      pointId: "pt.leak.he_rate",
      modelId: "ProcessParameterRecord",
      fieldName: "leakRatePaM3s",
      pipeStageIdx: 0,
      unsTopicId: "spb-leak",
      secondaryUnsTopicId: "biz-param",
      qualityItemIdx: 3,
      ruleFocus: "T08 Sparkplug 原生路径隔离 · 漏率 <= 0.05 Pa·m³/s"
    },
    {
      id: "thread-wo",
      label: "Thread 3 · 冻结工单与基线门禁",
      connId: "conn-mes-excel",
      pointId: "ctx.wo.bop_route_ref",
      modelId: "WorkOrder",
      fieldName: "bopRouteRef",
      pipeStageIdx: 2,
      unsTopicId: "biz-wo",
      secondaryUnsTopicId: "eng-baseline",
      qualityItemIdx: 0,
      ruleFocus: "拒绝 latest 别名 · 未冻结草稿拦截 · T06 来源隔离"
    },
    {
      id: "thread-mat",
      label: "Thread 4 · 来料资质与质量放行",
      connId: "conn-qms-sql",
      pointId: "ctx.mat.lot_cert_status",
      modelId: "QualityGateRelease",
      fieldName: "requiredEvidenceRefs[]",
      pipeStageIdx: 3,
      unsTopicId: "biz-gate",
      secondaryUnsTopicId: "biz-ncr",
      qualityItemIdx: 1,
      ruleFocus: "SQL 来料 PASS 校验 · NCR=0 清零 · Audit 前后快照签名"
    }
  ];

  // 逻辑空间目标端口定义（挂在 ManufacturingRole:role-tightening-03 下，换物理设备不改此处路径与语义）
  const LOGICAL_PORTS = [
    { pointId: "pt.tighten.torque_peak", rev: "v1.2", dataType: "real64", unit: "N·m", range: "0–35", targetModel: "ProcessParameterRecord", targetField: "torquePeakNm", threadId: "thread-torque", group: "station" },
    { pointId: "pt.tighten.angle_deg", rev: "v1.1", dataType: "real64", unit: "deg", range: "0–720", targetModel: "ProcessParameterRecord", targetField: "tightenAngleDeg", threadId: "thread-torque", group: "station" },
    { pointId: "pt.tighten.cycle_ok", rev: "v1.0", dataType: "enum", unit: "OK/NOK", range: "OK/NOK", targetModel: "OperationExecution", targetField: "cycleStatus", threadId: "thread-torque", group: "station" },
    { pointId: "pt.leak.he_rate", rev: "v1.0", dataType: "real64", unit: "Pa·m³/s", range: "0–1.0", targetModel: "ProcessParameterRecord", targetField: "leakRatePaM3s", threadId: "thread-leak", group: "station" },
    { pointId: "pt.agv.in_pos", rev: "v1.0", dataType: "enum", unit: "OK/NOK", range: "OK/NOK", targetModel: "OperationExecution", targetField: "carrierInPos", threadId: "thread-torque", group: "station" },
    { pointId: "pt.env.temperature_c", rev: "v1.0", dataType: "real64", unit: "°C", range: "10–40", targetModel: "ProcessParameterRecord", targetField: "envTempC", threadId: "thread-torque", group: "station" },
    { pointId: "ctx.wo.work_order_id", rev: "v1.0", dataType: "string", unit: "-", range: "-", targetModel: "WorkOrder", targetField: "workOrderId + revision", threadId: "thread-wo", group: "context" },
    { pointId: "ctx.wo.bop_route_ref", rev: "v1.0", dataType: "string", unit: "-", range: "-", targetModel: "WorkOrder", targetField: "bopRouteRef", threadId: "thread-wo", group: "context" },
    { pointId: "ctx.wo.process_std_ref", rev: "v1.0", dataType: "string", unit: "-", range: "-", targetModel: "WorkOrder", targetField: "processStandardRef", threadId: "thread-wo", group: "context" },
    { pointId: "ctx.mat.lot_cert_status", rev: "v1.0", dataType: "enum", unit: "PASS/HOLD", range: "PASS/HOLD", targetModel: "QualityGateRelease", targetField: "requiredEvidenceRefs[]", threadId: "thread-mat", group: "context" }
  ];

  // 应用状态
  const state = {
    currentView: "overview",
    scenarioId: "normal",
    activeThreadId: "thread-torque",
    networkOnline: true,
    selectedConnectionId: "conn-tightening",
    connectionFilter: "ALL",
    connectionMode: "wiring",
    wiringAssetGroup: "station",
    nutrunnerSwapped: false,
    pickingPort: null,
    wiringFeedback: null,
    portBindings: {
      "pt.tighten.torque_peak": { assetId: "asset-nutrunner", portId: "p-tq" },
      "pt.tighten.angle_deg": { assetId: "asset-nutrunner", portId: "p-ang" },
      "pt.tighten.cycle_ok": { assetId: "asset-nutrunner", portId: "p-cyc" },
      "pt.leak.he_rate": { assetId: "asset-leak", portId: "p-leak" },
      "pt.env.temperature_c": { assetId: "asset-env", portId: "p-temp" },
      "ctx.wo.work_order_id": { assetId: "asset-wo-excel", portId: "p-wo-id" },
      "ctx.wo.bop_route_ref": { assetId: "asset-wo-excel", portId: "p-wo-bop" },
      "ctx.wo.process_std_ref": { assetId: "asset-plm-rest", portId: "p-plm-std" },
      "ctx.mat.lot_cert_status": { assetId: "asset-qms-sql", portId: "p-qms-cert" }
    },
    unregisteredPointInjected: false,
    selectedModelId: "ProcessParameterRecord",
    modelingShowValues: true,
    selectedPipeStage: 0,
    selectedUnsTopicId: "biz-param",
    unsPayloadView: "summary",
    ncrResolved: false,
    cycleCount: 1,
    outboxQueue: [],
    auditLogs: [
      {
        id: "AUD-2026-0912",
        time: "2026-12-16T07:55:10+08:00",
        user: "工艺管理员（李工）",
        action: "冻结工艺基线 BOPRoute:bop-actuator-assy:rev-4",
        before: { authorityStatus: "candidate_not_approved", revision: "rev-4" },
        after: { authorityStatus: "demo_approved_flow", revision: "rev-4", frozenAt: "07:55:10" },
        sig: "sha256:8f41c09d...e71b2a04"
      },
      {
        id: "AUD-2026-0913",
        time: "2026-12-16T07:58:42+08:00",
        user: "计划调度（张工）",
        action: "下达工单 WO-202612-0088 并锁定冻结工艺",
        before: { status: "PLANNED" },
        after: { status: "RELEASED", bopRouteRef: "rev-4", processStdRef: "rev-2" },
        sig: "sha256:3c92b710...91a5d328"
      }
    ],
    pipelineTraces: [
      {
        txId: "TX-884201",
        eventId: "EVT-0042-01",
        time: "08:00:12",
        sn: "SN-ACT-20261216-0042",
        stage: "Stage 05 · 已投递",
        latencyMs: 38,
        stopInfo: "NONE（全链路通过）"
      }
    ]
  };

  function sc() {
    return SCENARIOS[state.scenarioId];
  }

  function effectiveGateStatus() {
    const s = sc();
    if (state.scenarioId === "unfrozen" && state.ncrResolved) {
      return { status: "PASS", label: "已完成异常处置与复检，允许放行", reason: null };
    }
    if (state.scenarioId === "offline_sync" && state.networkOnline && state.outboxQueue.length === 0) {
      return { status: "PASS", label: "离线队列已按幂等键补传清零，允许放行", reason: null };
    }
    return { status: s.gateStatus, label: s.gateLabel, reason: s.blockReason };
  }

  function applyScenario(scenarioId) {
    const prev = state.scenarioId;
    state.scenarioId = scenarioId;
    state.ncrResolved = false;
    state.unregisteredPointInjected = false;
    const s = sc();
    state.networkOnline = s.networkOnline;

    if (scenarioId === "offline_sync") {
      state.outboxQueue = [
        {
          seq: 1,
          idempotencyKey: "ProcessParameterRecorded:REC-0044-01",
          topic: "demo/uns/factory-a/site-x/business/execution/ProcessParameterRecorded/v1",
          summary: "SN-ACT-20261216-0044 拧紧扭矩 18.2 N·m (PASS)",
          queuedAt: "08:02:11"
        },
        {
          seq: 2,
          idempotencyKey: "ProcessParameterRecorded:REC-0044-02",
          topic: "demo/uns/factory-a/site-x/business/execution/ProcessParameterRecorded/v1",
          summary: "SN-ACT-20261216-0044 气密检漏 0.019 Pa·m³/s (PASS)",
          queuedAt: "08:02:26"
        }
      ];
    } else {
      state.outboxQueue = [];
    }

    if (prev !== scenarioId) {
      const nowStr = new Date().toTimeString().slice(0, 8);
      if (scenarioId === "unfrozen") {
        state.pipelineTraces.unshift({
          txId: "TX-884209",
          eventId: "EVT-0043-ERR",
          time: nowStr,
          sn: s.workOrder.productSn,
          stage: "Stage 03 · ModelValidation 截停",
          latencyMs: 14,
          stopInfo: "BLOCKED: 未冻结工艺 rev-5-draft & 扭矩 21.9 > 19.5 N·m"
        });
        state.auditLogs.unshift({
          id: "AUD-2026-0918",
          time: "2026-12-16T" + nowStr + "+08:00",
          user: "规则门禁（自动）",
          action: "拦截未冻结工艺与超差扭矩写入并生成 NCR-20261216-019",
          before: { qualityGate: "PENDING", torque: "21.9 N·m" },
          after: { qualityGate: "BLOCKED", nonconformanceId: "NCR-20261216-019" },
          sig: "sha256:91e04fa2...44c9812b"
        });
      } else if (scenarioId === "sim_leak") {
        state.pipelineTraces.unshift({
          txId: "TX-884215",
          eventId: "EVT-SIM-T06",
          time: nowStr,
          sn: s.workOrder.productSn,
          stage: "Stage 03 · Outbox 来源门禁阻断",
          latencyMs: 7,
          stopInfo: "REJECT_T06: simulation 不得写入 prod 批准基线"
        });
        state.auditLogs.unshift({
          id: "AUD-2026-0920",
          time: "2026-12-16T" + nowStr + "+08:00",
          user: "发布门禁（T06）",
          action: "阻断 simulation 载荷越权投递至 prod 工程基线",
          before: { targetEnv: "prod", dataOrigin: "simulation" },
          after: { decision: "REJECTED_AT_OUTBOX", brokerPublished: false },
          sig: "sha256:d4b120e8...77a1903c"
        });
      } else if (scenarioId === "offline_sync") {
        state.pipelineTraces.unshift({
          txId: "TX-884221",
          eventId: "EVT-0044-BUF",
          time: nowStr,
          sn: s.workOrder.productSn,
          stage: "Stage 05 · Store-and-Forward 排队中",
          latencyMs: 19,
          stopInfo: "QUEUED_OFFLINE: 网络不可达，已落盘 SYNC_OUTBOX (2)"
        });
      }
    }

    updateChrome();
    render();
  }

  function updateChrome() {
    const s = sc();
    const gate = effectiveGateStatus();

    // 剧本按钮高亮
    document.querySelectorAll(".scenario-btn").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.scenario === state.scenarioId);
    });

    // 导航按钮高亮与徽章
    document.querySelectorAll(".nav-btn").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.view === state.currentView);
    });

    const bOverview = document.getElementById("badge-overview");
    const bConn = document.getElementById("badge-connections");
    const bModel = document.getElementById("badge-modeling");
    if (bConn) bConn.textContent = `${CONNECTIONS.length} 路`;
    const bPipe = document.getElementById("badge-pipeline");
    const bQuality = document.getElementById("badge-quality");

    if (gate.status === "PASS") {
      bOverview.textContent = "正常";
      bOverview.className = "nav-badge";
      bQuality.textContent = "可放行";
      bQuality.className = "nav-badge";
    } else if (gate.status === "PENDING_SYNC") {
      bOverview.textContent = "待补传";
      bOverview.className = "nav-badge warn";
      bQuality.textContent = "待同步";
      bQuality.className = "nav-badge warn";
    } else {
      bOverview.textContent = "拦截";
      bOverview.className = "nav-badge danger";
      bQuality.textContent = "已阻断";
      bQuality.className = "nav-badge danger";
    }

    bModel.textContent = state.scenarioId === "unfrozen" && !state.ncrResolved ? "未冻结" : "已锁";
    bModel.className = state.scenarioId === "unfrozen" && !state.ncrResolved ? "nav-badge danger" : "nav-badge";

    if (!state.networkOnline) {
      bPipe.textContent = `缓存(${state.outboxQueue.length})`;
      bPipe.className = "nav-badge warn";
    } else if (gate.status === "BLOCKED") {
      bPipe.textContent = "截停";
      bPipe.className = "nav-badge danger";
    } else {
      bPipe.textContent = "直通";
      bPipe.className = "nav-badge";
    }

    const envPill = document.getElementById("env-pill");
    envPill.textContent = `环境隔离：${s.env}`;
    envPill.className = state.scenarioId === "sim_leak" ? "badge badge-err" : "badge badge-info";

    const netBtn = document.getElementById("btn-toggle-network");
    netBtn.textContent = state.networkOnline ? "模拟车间断网" : `恢复网络并补传 (${state.outboxQueue.length})`;
    netBtn.className = state.networkOnline ? "btn btn-sm" : "btn btn-sm btn-primary";

    renderThreadBar();
  }

  function currentThread() {
    return DATA_THREADS.find((t) => t.id === state.activeThreadId) || DATA_THREADS[0];
  }

  function selectThread(threadId, jumpView) {
    const t = DATA_THREADS.find((x) => x.id === threadId);
    if (!t) return;
    state.activeThreadId = t.id;
    state.selectedConnectionId = t.connId;
    state.connectionFilter = "ALL";
    state.selectedModelId = t.modelId;
    state.selectedPipeStage = t.pipeStageIdx;
    state.selectedUnsTopicId = t.unsTopicId;
    if (jumpView) {
      state.currentView = jumpView;
    }
    updateChrome();
    render();
  }

  function getThreadSnapshot(t) {
    const b = findPointBinding(t.pointId);
    const model = MODELS.find((m) => m.id === t.modelId) || MODELS[0];
    const s = sc();
    const envPrefix = state.scenarioId === "sim_leak" ? "sim" : "demo";
    const isUnfrozen = state.scenarioId === "unfrozen" && !state.ncrResolved;
    const gate = effectiveGateStatus();

    let pipeStatus = "ok";
    let pipeVerdict = "校验通过 · 已入 Outbox";
    if (state.scenarioId === "sim_leak" && (t.id === "thread-wo" || t.id === "thread-torque")) {
      pipeStatus = "err";
      pipeVerdict = "T06 硬阻断：simulation 禁止进 prod";
    } else if (isUnfrozen && (t.id === "thread-torque" || t.id === "thread-wo" || t.id === "thread-mat")) {
      pipeStatus = "err";
      pipeVerdict = t.id === "thread-torque" ? "超差截停 (21.9 > 19.5 N·m)" : "版本未冻结拦截 (rev-5-draft)";
    } else if (!state.networkOnline) {
      pipeStatus = "warn";
      pipeVerdict = `离线入队 SYNC_OUTBOX (${state.outboxQueue.length})`;
    }

    const effectiveTopicId =
      state.scenarioId === "unfrozen" && !state.ncrResolved && t.id === "thread-mat"
        ? "biz-ncr"
        : state.scenarioId === "sim_leak" && t.id === "thread-wo"
        ? "eng-baseline"
        : t.unsTopicId;
    const topicObj = UNS_TOPICS.find((u) => u.id === effectiveTopicId) || UNS_TOPICS[0];
    const topicPath = topicObj.path.replace("{env}", envPrefix);

    const qStatus =
      pipeStatus === "err" ? "BLOCKED" : pipeStatus === "warn" ? "待补传" : gate.status === "PASS" ? "PASS" : gate.status;

    return {
      thread: t,
      binding: b,
      model,
      envPrefix,
      pipeStatus,
      pipeVerdict,
      topicObj,
      topicPath,
      qStatus,
      wo: s.workOrder
    };
  }

  function renderThreadBar() {
    const bar = document.getElementById("thread-bar");
    if (!bar) return;
    const t = currentThread();
    const snap = getThreadSnapshot(t);
    const b = snap.binding;
    const rawAddr = b ? `${b.conn.protocol} · ${b.point.rawAddr}` : "-";
    const ptText = b ? `${b.point.pointId} (${b.point.rev})` : t.pointId;
    const liveVal = b ? b.liveVal : "-";

    const hopSteps = [
      {
        view: "connections",
        step: "② 设备接入与点位",
        val: ptText,
        sub: rawAddr,
        cls: ""
      },
      {
        view: "modeling",
        step: "③ 模型字段与实时值",
        val: `${t.modelId}.${t.fieldName}`,
        sub: `输入=${liveVal} · ${snap.model.revision}`,
        cls: state.scenarioId === "unfrozen" && !state.ncrResolved && t.id === "thread-wo" ? "hop-err" : ""
      },
      {
        view: "pipeline",
        step: "④ 流水拼装与门禁",
        val: snap.pipeVerdict,
        sub: t.ruleFocus,
        cls: snap.pipeStatus === "err" ? "hop-err" : snap.pipeStatus === "warn" ? "hop-warn" : ""
      },
      {
        view: "uns",
        step: "⑤ UNS 语义落位",
        val: `${snap.topicObj.dataClass} · ${snap.topicObj.path.split("/").slice(-2).join("/")}`,
        sub: snap.topicPath,
        cls: ""
      },
      {
        view: "quality",
        step: "⑥ 质量门与单件包",
        val: `质量核查：${snap.qStatus}`,
        sub: `${snap.wo.productSn} · 单件证据链`,
        cls: snap.qStatus === "BLOCKED" ? "hop-err" : snap.qStatus === "待补传" ? "hop-warn" : ""
      }
    ];

    bar.innerHTML = `
      <div class="thread-head">
        <div class="thread-title">端到端数据血缘追踪（Data Thread，点击任意主线或下方节点贯穿 2 → 3 → 4 → 5 → 6）：</div>
        <div class="thread-pills">
          ${DATA_THREADS.map(
            (item) => `
            <button class="thread-pill ${item.id === t.id ? "active" : ""}" data-thread="${item.id}">
              ${item.label}
            </button>
          `
          ).join("")}
        </div>
      </div>
      <div class="thread-hops">
        ${hopSteps
          .map(
            (h) => `
          <button class="thread-hop ${state.currentView === h.view ? "current-view" : ""} ${h.cls}" data-hop-view="${h.view}">
            <div class="hop-step">
              <span>${h.step}</span>
              <span>${state.currentView === h.view ? "当前页" : "跳转 →"}</span>
            </div>
            <div class="hop-val">${h.val}</div>
            <div class="hop-sub">${h.sub}</div>
          </button>
        `
          )
          .join("")}
      </div>
    `;

    bar.querySelectorAll("[data-thread]").forEach((btn) => {
      btn.addEventListener("click", () => {
        selectThread(btn.dataset.thread, state.currentView === "overview" ? "connections" : null);
      });
    });

    bar.querySelectorAll("[data-hop-view]").forEach((btn) => {
      btn.addEventListener("click", () => {
        selectThread(state.activeThreadId, btn.dataset.hopView);
      });
    });
  }

  // 绘制 SVG 拧紧扭矩曲线（含公差带）
  function renderTorqueChartSvg(points, torqueCfg) {
    const w = 520;
    const h = 165;
    const padL = 40;
    const padR = 16;
    const padT = 18;
    const padB = 24;
    const maxY = 24;
    const minY = 0;

    const toX = (i) => padL + (i / (points.length - 1)) * (w - padL - padR);
    const toY = (v) => padT + ((maxY - v) / (maxY - minY)) * (h - padT - padB);

    const yMaxTol = toY(torqueCfg.max);
    const yMinTol = toY(torqueCfg.min);
    const pathD = points
      .map((v, i) => `${i === 0 ? "M" : "L"} ${toX(i).toFixed(1)} ${toY(v).toFixed(1)}`)
      .join(" ");

    const strokeColor = torqueCfg.pass || (state.scenarioId === "unfrozen" && state.ncrResolved) ? "#0b5d73" : "#dc2626";

    return `
      <svg viewBox="0 0 ${w} ${h}" width="100%" height="165" role="img" aria-label="拧紧扭矩曲线">
        <!-- 合格公差带 -->
        <rect x="${padL}" y="${yMaxTol.toFixed(1)}" width="${w - padL - padR}" height="${(yMinTol - yMaxTol).toFixed(1)}" fill="#e7f6ef" />
        <line x1="${padL}" y1="${yMaxTol.toFixed(1)}" x2="${w - padR}" y2="${yMaxTol.toFixed(1)}" stroke="#16a34a" stroke-dasharray="4 3" stroke-width="1.2" />
        <line x1="${padL}" y1="${yMinTol.toFixed(1)}" x2="${w - padR}" y2="${yMinTol.toFixed(1)}" stroke="#16a34a" stroke-dasharray="4 3" stroke-width="1.2" />
        <text x="${w - padR - 2}" y="${(yMaxTol - 4).toFixed(1)}" font-size="10" text-anchor="end" fill="#0f6e45">公差上限 ${torqueCfg.max} N·m</text>
        <text x="${w - padR - 2}" y="${(yMinTol + 11).toFixed(1)}" font-size="10" text-anchor="end" fill="#0f6e45">公差下限 ${torqueCfg.min} N·m</text>
        <!-- 坐标轴 -->
        <line x1="${padL}" y1="${padT}" x2="${padL}" y2="${h - padB}" stroke="#cbd5e1" stroke-width="1" />
        <line x1="${padL}" y1="${h - padB}" x2="${w - padR}" y2="${h - padB}" stroke="#cbd5e1" stroke-width="1" />
        <text x="6" y="${toY(20).toFixed(1)}" font-size="10" fill="#64748b">20</text>
        <text x="6" y="${toY(10).toFixed(1)}" font-size="10" fill="#64748b">10</text>
        <text x="12" y="${toY(0).toFixed(1)}" font-size="10" fill="#64748b">0</text>
        <!-- 曲线 -->
        <path d="${pathD}" fill="none" stroke="${strokeColor}" stroke-width="2.6" stroke-linejoin="round" stroke-linecap="round" />
        ${points
          .map((v, i) => {
            const cx = toX(i).toFixed(1);
            const cy = toY(v).toFixed(1);
            const isPeak = i === points.length - 3;
            return `<circle cx="${cx}" cy="${cy}" r="${isPeak ? 4.5 : 3}" fill="${isPeak ? strokeColor : "#fff"}" stroke="${strokeColor}" stroke-width="2" />`;
          })
          .join("")}
      </svg>
    `;
  }

  function renderBanner() {
    const s = sc();
    const gate = effectiveGateStatus();
    let type = s.bannerType;
    let title = s.bannerTitle;
    let desc = s.bannerDesc;

    if (state.scenarioId === "unfrozen" && state.ncrResolved) {
      type = "ok";
      title = "异常 NCR-20261216-019 已处置闭环：工艺修订已正式冻结为 rev-5，复检扭矩 18.3 N·m 合格";
      desc = "质量门已解除阻断并保留完整审计前后对比记录，当前单件可导出包含异常复检记录的完整质量包。";
    } else if (state.scenarioId === "offline_sync" && state.networkOnline && state.outboxQueue.length === 0) {
      type = "ok";
      title = "网络已恢复：本地 SYNC_OUTBOX 中 2 笔缓存事件已按幂等键顺序补传完成";
      desc = "经 Consumer Inbox 幂等核对，未发生重复记账或丢包，当前状态与工位闭环一致。";
    }

    let actionHtml = "";
    if (gate.status === "BLOCKED") {
      actionHtml = `<button class="btn btn-sm btn-danger" data-jump="quality">前往质量门查看阻断详情 →</button>`;
    } else if (!state.networkOnline) {
      actionHtml = `<button class="btn btn-sm btn-primary" id="banner-sync-btn">恢复网络并自动补传 (${state.outboxQueue.length})</button>`;
    } else {
      actionHtml = `<button class="btn btn-sm btn-primary" data-jump="quality">预览单件质量包 →</button>`;
    }

    return `
      <div class="alert-banner ${type}">
        <div>
          <h4>${title}</h4>
          <p>${desc}</p>
        </div>
        <div class="no-print">${actionHtml}</div>
      </div>
    `;
  }

  // 视图 1：运行总览与防错看板
  function renderOverview() {
    const s = sc();
    const gate = effectiveGateStatus();
    const wo = s.workOrder;
    const resolvedTorque = state.scenarioId === "unfrozen" && state.ncrResolved ? 18.3 : s.torque.value;
    const torquePass = s.torque.pass || (state.scenarioId === "unfrozen" && state.ncrResolved);
    const freezeText = state.scenarioId === "unfrozen" && state.ncrResolved ? "已冻结锁定 (rev-5)" : wo.freezeStatus;

    return `
      <div class="page-header">
        <div>
          <h1 class="page-title">1. 运行总览与当站防错看板</h1>
          <p class="page-desc">示范场景：商业航天/精密机电部装工位（先锁定冻结工单与工艺，再做当站实测防错，最终生成单件质量包）</p>
        </div>
        <div class="topbar-actions">
          <button class="btn btn-sm" id="btn-inspect-wo">查看工单标准 JSON</button>
          <button class="btn btn-sm btn-primary" data-jump="quality">进入放行与质量包</button>
        </div>
      </div>

      ${renderBanner()}

      <!-- 四步闭环进度 -->
      <div class="loop-stepper">
        ${s.loopSteps
          .map((st, idx) => {
            const status = state.scenarioId === "unfrozen" && state.ncrResolved ? "ok" : (state.scenarioId === "offline_sync" && state.networkOnline && state.outboxQueue.length === 0 ? "ok" : st.status);
            return `
              <div class="step-box ${status}">
                <div class="step-num">${st.num}</div>
                <div class="step-name">${st.name}</div>
                <div class="step-detail">${idx === 3 && state.ncrResolved ? "异常复检合格，已解除阻断" : st.detail}</div>
              </div>
            `;
          })
          .join("")}
      </div>

      <!-- 4 个关键指标卡 -->
      <div class="grid-4">
        <div class="kpi-card">
          <div class="kpi-label">当前激活工单与序列号</div>
          <div class="kpi-value" style="font-size:17px;">${wo.workOrderId}</div>
          <div class="kpi-foot">产品 SN：<span class="code-chip">${wo.productSn}</span></div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">主法兰终拧扭矩实测</div>
          <div class="kpi-value" style="color:${torquePass ? "var(--ok-text)" : "var(--err-text)"}">
            ${resolvedTorque} ${s.torque.unit}
          </div>
          <div class="kpi-foot">标准 ${s.torque.min}–${s.torque.max} ${s.torque.unit} · ${torquePass ? "合格 PASS" : "超差 FAIL"}</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">氦质谱气密 / 洁净间温度</div>
          <div class="kpi-value" style="font-size:18px;">${s.leak.value} ${s.leak.unit}</div>
          <div class="kpi-foot">环境温度 ${s.temp.value} ${s.temp.unit}（标准 18–26 °C）</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">质量门与 Outbox 投递</div>
          <div class="kpi-value" style="font-size:17px; color:${gate.status === "PASS" ? "var(--ok-text)" : gate.status === "PENDING_SYNC" ? "var(--warn-text)" : "var(--err-text)"}">
            ${gate.status === "PASS" ? "PASS · 可放行" : gate.status === "PENDING_SYNC" ? "本地已缓冲" : "BLOCKED · 阻断"}
          </div>
          <div class="kpi-foot">本地待补传队列：${state.outboxQueue.length} 笔 · 累计采集 ${state.cycleCount} 次</div>
        </div>
      </div>

      <!-- 主内容双列 -->
      <div class="grid-2">
        <div class="card">
          <div class="card-header">
            <h2 class="card-title">工单冻结采用与来源隔离状态</h2>
            <span class="badge ${freezeText.includes("未冻结") || freezeText.includes("仿真") ? "badge-err" : "badge-ok"}">${freezeText}</span>
          </div>
          <div class="card-body">
            <div class="kv-grid">
              <div class="kv-item">
                <div class="kv-key">产品名称</div>
                <div class="kv-val">${wo.productName}</div>
              </div>
              <div class="kv-item">
                <div class="kv-key">工单身份（id + revision）</div>
                <div class="kv-val">${wo.workOrderId} · ${wo.revision}</div>
              </div>
              <div class="kv-item">
                <div class="kv-key">锁定工艺路线（BOPRoute）</div>
                <div class="kv-val"><span class="code-chip">${wo.bopRouteRef}</span></div>
              </div>
              <div class="kv-item">
                <div class="kv-key">锁定参数标准（ProcessStandard）</div>
                <div class="kv-val"><span class="code-chip">${wo.processStdRef}</span></div>
              </div>
              <div class="kv-item">
                <div class="kv-key">数据来源（dataOrigin）</div>
                <div class="kv-val"><span class="badge ${wo.dataOrigin === "simulation" ? "badge-err" : "badge-warn"}">${wo.dataOrigin}</span></div>
              </div>
              <div class="kv-item">
                <div class="kv-key">权威状态（authorityStatus）</div>
                <div class="kv-val"><span class="code-chip">${wo.authorityStatus}</span></div>
              </div>
            </div>
            <div class="governance-note" style="margin-top:12px;">
              <strong>防错口径说明：</strong>本台强制要求工单采用时锁定工艺版本，拒绝 <span class="code-chip">latest</span> 动态别名；并严格阻断 <span class="code-chip">simulation</span> / <span class="code-chip">synthetic_demo</span> 进入正式 <span class="code-chip">prod</span> 质量台账。
            </div>
          </div>
        </div>

        <div class="card">
          <div class="card-header">
            <h2 class="card-title">最近一次拧紧扭矩曲线与公差门限</h2>
            <span class="badge ${torquePass ? "badge-ok" : "badge-err"}">${torquePass ? "公差内 PASS" : "超差截停 FAIL"}</span>
          </div>
          <div class="card-body">
            <div class="chart-wrap">
              ${renderTorqueChartSvg(
                state.scenarioId === "unfrozen" && state.ncrResolved ? SCENARIOS.normal.curve : s.curve,
                { ...s.torque, pass: torquePass }
              )}
            </div>
            <div style="margin-top:10px; font-size:12.5px; color:var(--text-secondary); display:flex; justify-content:space-between;">
              <span>采样源：1 号伺服拧紧控制器（OPC UA）</span>
              <span>窗口模式：TimedBuffer（异常前后各 2.5s 自动打包）</span>
            </div>
          </div>
        </div>
      </div>

      <!-- 最新执行流水留痕 -->
      <div class="card">
        <div class="card-header">
          <h2 class="card-title">最近工位执行与门禁追踪（对应 TRIGGER_EVENTS / STAGE_EVENTS）</h2>
          <button class="btn btn-sm" data-jump="pipeline">查看受控流水线详情</button>
        </div>
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th>事务号 (TX_ID)</th>
                <th>事件 ID</th>
                <th>时间</th>
                <th>产品序列号</th>
                <th>停留/完成阶段</th>
                <th>耗时</th>
                <th>截停或放行结论 (STOP_INFO)</th>
              </tr>
            </thead>
            <tbody>
              ${state.pipelineTraces
                .slice(0, 5)
                .map((tr) => {
                  const isErr = tr.stopInfo.startsWith("BLOCKED") || tr.stopInfo.startsWith("REJECT");
                  const isWarn = tr.stopInfo.startsWith("QUEUED");
                  return `
                    <tr>
                      <td><span class="code-chip">${tr.txId}</span></td>
                      <td><span class="code-chip">${tr.eventId}</span></td>
                      <td>${tr.time}</td>
                      <td>${tr.sn}</td>
                      <td>${tr.stage}</td>
                      <td>${tr.latencyMs} ms</td>
                      <td>
                        <span class="badge ${isErr ? "badge-err" : isWarn ? "badge-warn" : "badge-ok"}">${tr.stopInfo}</span>
                      </td>
                    </tr>
                  `;
                })
                .join("")}
            </tbody>
          </table>
        </div>
      </div>
    `;
  }

  // 获取物理资产表（含支持热更换备机的拧紧控制器及 AGV 控制器）
  function getPhysicalAssets() {
    const s = sc();
    const isUnfrozen = state.scenarioId === "unfrozen" && !state.ncrResolved;
    const tqVal = isUnfrozen ? "21.9" : String(s.torque.value);
    const nutName = state.nutrunnerSwapped ? "2 号备机拧紧控制器（已替换上线）" : "1 号伺服拧紧控制器";
    const nutAddrPrefix = state.nutrunnerSwapped ? "ns=4;s=BackupUnit" : "ns=2;s=Ch1";
    const nutTag = state.nutrunnerSwapped ? "asset-nutrunner-02-backup" : "asset-nutrunner-01";

    return [
      {
        id: "asset-nutrunner",
        connId: "conn-tightening",
        name: nutName,
        assetRef: nutTag,
        protocol: "OPC UA",
        group: "station",
        ports: [
          { portId: "p-tq", dir: "OUT", rawAddr: `${nutAddrPrefix}.FinalTorque`, dataType: "real64", unit: "N·m", latest: tqVal, locked: false },
          { portId: "p-ang", dir: "OUT", rawAddr: `${nutAddrPrefix}.FinalAngle`, dataType: "real64", unit: "deg", latest: "142.5", locked: false },
          { portId: "p-cyc", dir: "OUT", rawAddr: `${nutAddrPrefix}.CycleStatus`, dataType: "enum", unit: "OK/NOK", latest: "OK", locked: false },
          { portId: "p-temp-raw", dir: "OUT", rawAddr: `${nutAddrPrefix}.MotorTempRaw`, dataType: "real64", unit: "°C", latest: "38.4", locked: false },
          { portId: "p-cmd-start", dir: "IN", rawAddr: `${nutAddrPrefix}.Cmd_StartTighten`, dataType: "bool", unit: "-", latest: "LOCKED", locked: true }
        ]
      },
      {
        id: "asset-leak",
        connId: "conn-leak",
        name: "氦质谱气密检漏仪（网关转接）",
        assetRef: "asset-leak-02",
        protocol: "MQTT",
        group: "station",
        ports: [
          { portId: "p-leak", dir: "OUT", rawAddr: "metrics/leak_rate_pa_m3_s", dataType: "real64", unit: "Pa·m³/s", latest: String(s.leak.value), locked: false },
          { portId: "p-press", dir: "OUT", rawAddr: "metrics/chamber_pressure_kpa", dataType: "real64", unit: "kPa", latest: "248.2", locked: false }
        ]
      },
      {
        id: "asset-agv",
        connId: "conn-tightening",
        name: "XA_AGV-01 输送控制器（示范）",
        assetRef: "asset-agv-01",
        protocol: "OPC UA",
        group: "station",
        ports: [
          { portId: "p-agv-inpos", dir: "OUT", rawAddr: "OUT_AutoAGV_LoadRec_InPos", dataType: "enum", unit: "OK/NOK", latest: "OK", locked: false },
          { portId: "p-agv-depart", dir: "IN", rawAddr: "IN_AutoAGV_LoadSend_DepartEn", dataType: "bool", unit: "-", latest: "LOCKED", locked: true }
        ]
      },
      {
        id: "asset-env",
        connId: "conn-env",
        name: "洁净间温湿度采集仪",
        assetRef: "asset-env-03",
        protocol: "OPC UA",
        group: "station",
        ports: [
          { portId: "p-temp", dir: "OUT", rawAddr: "ns=3;s=Env.TempC", dataType: "real64", unit: "°C", latest: String(s.temp.value), locked: false }
        ]
      },
      {
        id: "asset-wo-excel",
        connId: "conn-mes-excel",
        name: "受控工单导入表（Excel）",
        assetRef: "source-excel-wo",
        protocol: "Excel",
        group: "context",
        ports: [
          { portId: "p-wo-id", dir: "OUT", rawAddr: "Sheet1!B2 (WorkOrderNo)", dataType: "string", unit: "-", latest: s.workOrder.workOrderId, locked: false },
          { portId: "p-wo-bop", dir: "OUT", rawAddr: "Sheet1!D2 (FrozenBOPRev)", dataType: "string", unit: "-", latest: s.workOrder.bopRouteRef, locked: false }
        ]
      },
      {
        id: "asset-plm-rest",
        connId: "conn-plm-rest",
        name: "MES / PLM 工艺接口（REST）",
        assetRef: "source-rest-mes",
        protocol: "REST",
        group: "context",
        ports: [
          { portId: "p-plm-std", dir: "OUT", rawAddr: "body.processStandardRef", dataType: "string", unit: "-", latest: s.workOrder.processStdRef, locked: false }
        ]
      },
      {
        id: "asset-qms-sql",
        connId: "conn-qms-sql",
        name: "QMS 来料资质台账库（SQL）",
        assetRef: "source-sql-qms",
        protocol: "SQL",
        group: "context",
        ports: [
          { portId: "p-qms-cert", dir: "OUT", rawAddr: "t_material_lot_cert.status", dataType: "enum", unit: "PASS/HOLD", latest: "PASS", locked: false }
        ]
      }
    ];
  }

  function attemptPortBinding(assetId, portId, logicalPointId) {
    const assets = getPhysicalAssets();
    const asset = assets.find((a) => a.id === assetId);
    const port = asset ? asset.ports.find((p) => p.portId === portId) : null;
    const target = LOGICAL_PORTS.find((l) => l.pointId === logicalPointId);
    if (!asset || !port || !target) return;

    if (port.locked || port.dir === "IN") {
      state.wiringFeedback = {
        type: "err",
        msg: `首期只读边界拦截：端口 ${port.rawAddr} 为控制输入（IN）方向，Phase 1 锁死只读，禁止反向驱动设备。`
      };
      state.pickingPort = null;
      render();
      return;
    }

    if (port.dataType !== target.dataType || port.unit !== target.unit) {
      state.wiringFeedback = {
        type: "err",
        msg: `类型与单位门禁拦截：${asset.name} 端口 ${port.rawAddr}（${port.dataType} / ${port.unit}）与逻辑点位 ${target.pointId} 要求（${target.dataType} / ${target.unit}）不兼容，已拒绝吸附。`
      };
      state.pickingPort = null;
      render();
      return;
    }

    state.portBindings[logicalPointId] = { assetId, portId };
    state.pickingPort = null;
    state.wiringFeedback = {
      type: "ok",
      msg: `端口绑定已更新：${asset.name} [${port.rawAddr}] ──▶ ${target.pointId} (${target.rev})，已同步刷新模型字段与血缘追踪。`
    };
    const matchedThread = DATA_THREADS.find((t) => t.pointId === logicalPointId);
    if (matchedThread) state.activeThreadId = matchedThread.id;
    updateChrome();
    render();
  }

  // 视图 2：设备接入与点表（双模式：2D 资产端口连线 + 批量点表列表）
  function renderConnections() {
    const protocols = ["ALL", "OPC UA", "MQTT", "SQL", "REST", "Excel"];
    const filtered = state.connectionFilter === "ALL"
      ? CONNECTIONS
      : CONNECTIONS.filter((c) => c.protocol === state.connectionFilter);
    const activeConn = CONNECTIONS.find((c) => c.id === state.selectedConnectionId) || CONNECTIONS[0];
    const activeThread = currentThread();
    const assets = getPhysicalAssets();

    // 同步底层表点位显示（让端口连线视图改线/换备机直接反映到表视图）
    const points = activeConn.points.map((pt) => {
      const bound = state.portBindings[pt.pointId];
      if (!bound) {
        return { ...pt, rawAddr: "未绑定物理端口（悬空）", latest: "-" };
      }
      const bAsset = assets.find((a) => a.id === bound.assetId);
      const bPort = bAsset ? bAsset.ports.find((p) => p.portId === bound.portId) : null;
      if (!bPort) return pt;
      return { ...pt, rawAddr: bPort.rawAddr, latest: bPort.latest };
    });

    if (state.unregisteredPointInjected && activeConn.id === "conn-tightening") {
      points.push({
        rawAddr: "ns=2;s=Ch1.TempUnmappedTest",
        pointId: "未登记点位 (UNKNOWN)",
        rev: "-",
        unit: "?",
        range: "-",
        registered: false,
        latest: "99.9"
      });
    }

    const visibleAssets = state.wiringAssetGroup === "all" ? assets : assets.filter((a) => a.group === state.wiringAssetGroup);
    const visibleLogical = state.wiringAssetGroup === "all" ? LOGICAL_PORTS : LOGICAL_PORTS.filter((l) => l.group === state.wiringAssetGroup);
    const pickingSourceObj = state.pickingPort
      ? (() => {
          const a = assets.find((x) => x.id === state.pickingPort.assetId);
          const p = a ? a.ports.find((x) => x.portId === state.pickingPort.portId) : null;
          return a && p ? { asset: a, port: p } : null;
        })()
      : null;

    return `
      <div class="page-header">
        <div>
          <h1 class="page-title">2. 资产表、端口连线与点表管理</h1>
          <p class="page-desc">同一份底层点位绑定（PointBinding）支持两种交互：左侧直观拖拉资产端口接入逻辑空间，右侧切换点表批量导入与核对。</p>
        </div>
        <div class="topbar-actions">
          <button class="btn btn-sm ${state.connectionMode === "wiring" ? "btn-primary" : ""}" data-conn-mode="wiring">端口连线视图（资产 ↔ 逻辑空间）</button>
          <button class="btn btn-sm ${state.connectionMode === "table" ? "btn-primary" : ""}" data-conn-mode="table">点表批量列表视图</button>
          <button class="btn btn-sm" id="btn-swap-nutrunner">
            ${state.nutrunnerSwapped ? "切回 1 号拧紧控制器" : "模拟热更换拧紧备机（逻辑不动）"}
          </button>
          <button class="btn btn-sm btn-primary" data-hop-next="modeling">沿 ${activeThread.label.split("·")[0].trim()} 去第 3 模块 →</button>
        </div>
      </div>

      ${
        state.wiringFeedback
          ? `<div class="alert-banner ${state.wiringFeedback.type}">
              <div>
                <h4>${state.wiringFeedback.type === "err" ? "端口连线门禁已拦截" : "绑定配置已同步更新"}</h4>
                <p>${state.wiringFeedback.msg}</p>
              </div>
              <button class="btn btn-sm" id="btn-clear-wiring-msg">知道了</button>
            </div>`
          : ""
      }

      ${
        state.unregisteredPointInjected
          ? `<div class="alert-banner err">
              <div>
                <h4>已命中 T09 治理拦截：检测到未登记点位 ns=2;s=Ch1.TempUnmappedTest</h4>
                <p>系统拒绝静默接收野点位，已标记质量异常并隔离至待确认点位清单，不会写入规范模型与质量包。</p>
              </div>
            </div>`
          : ""
      }

      ${
        state.connectionMode === "wiring"
          ? `
            <div style="display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:10px; margin-bottom:12px;">
              <div class="tab-strip" style="margin-bottom:0;">
                <button class="tab-pill ${state.wiringAssetGroup === "station" ? "active" : ""}" data-wgroup="station">工位采集与 AGV 资产</button>
                <button class="tab-pill ${state.wiringAssetGroup === "context" ? "active" : ""}" data-wgroup="context">工单与质量上下文源</button>
                <button class="tab-pill ${state.wiringAssetGroup === "all" ? "active" : ""}" data-wgroup="all">全部资产与端口</button>
              </div>
              <div style="font-size:12px; color:var(--text-secondary);">
                操作说明：<strong>按住左侧端口圆点拖拽</strong>（或先点左侧圆点再点右侧圆点）连线；<strong>点击中间连线</strong>可断开解绑；试试把 <span class="code-chip">MotorTempRaw (°C)</span> 拖到 <span class="code-chip">N·m</span> 端口或点 🔒 控制端口观察拦截。
              </div>
            </div>

            <div class="wiring-shell" id="wiring-shell">
              <svg class="wiring-svg" id="wiring-svg"></svg>
              <div class="wiring-grid">
                <!-- 左列：物理资产对象 -->
                <div class="wiring-col">
                  <div class="wiring-col-head">
                    <span>左侧：物理资产表（PhysicalAsset · 明确端口）</span>
                    <span class="badge badge-neutral">${visibleAssets.length} 台/源</span>
                  </div>
                  ${visibleAssets
                    .map(
                      (a) => `
                    <div class="asset-card">
                      <div class="asset-card-head">
                        <div>
                          <div class="asset-card-title">${a.name}</div>
                          <div class="asset-card-sub">${a.protocol} · ${a.assetRef}</div>
                        </div>
                        <span class="badge badge-info">${a.protocol}</span>
                      </div>
                      <div class="port-list">
                        ${a.ports
                          .map((p) => {
                            const boundEntries = Object.entries(state.portBindings).filter(
                              ([, v]) => v && v.assetId === a.id && v.portId === p.portId
                            );
                            const isBound = boundEntries.length > 0;
                            const isActiveThread = boundEntries.some(([pid]) => pid === activeThread.pointId);
                            const isPicking = state.pickingPort && state.pickingPort.assetId === a.id && state.pickingPort.portId === p.portId;
                            return `
                              <div class="port-row ${p.locked ? "port-locked" : ""} ${isActiveThread ? "port-active-thread" : ""} ${isPicking ? "port-picking" : ""}">
                                <div class="port-main">
                                  <div class="port-name" title="${p.rawAddr}">
                                    <span class="badge ${p.dir === "IN" ? "badge-neutral" : "badge-ok"}" style="padding:0 5px; font-size:10px; margin-right:4px;">${p.dir}</span>
                                    ${p.rawAddr}
                                  </div>
                                  <div class="port-meta">
                                    <span>${p.dataType} · ${p.unit}</span>
                                    <span>值: <strong>${p.latest}</strong></span>
                                    ${p.locked ? `<span class="badge badge-warn" style="padding:0 5px; font-size:10px;">🔒 首期只读锁</span>` : ""}
                                  </div>
                                </div>
                                <span
                                  class="port-dot ${p.locked ? "locked" : isPicking ? "picking" : isActiveThread ? "active-thread" : isBound ? "connected" : ""}"
                                  data-src-asset="${a.id}"
                                  data-src-port="${p.portId}"
                                  title="${p.locked ? "首期禁止驱动 IN 控制端口" : "拖拽或点击此端口以连接到右侧逻辑点位"}"
                                ></span>
                              </div>
                            `;
                          })
                          .join("")}
                      </div>
                    </div>
                  `
                    )
                    .join("")}
                </div>

                <!-- 中间连线通道留白 -->
                <div></div>

                <!-- 右列：逻辑空间 -->
                <div class="wiring-col">
                  <div class="wiring-col-head">
                    <span>右侧：逻辑空间（role-tightening-03 · 标准语义端口）</span>
                    <span class="badge badge-ok">位置锁定</span>
                  </div>
                  <div class="asset-card logical-card">
                    <div class="asset-card-head">
                      <div>
                        <div class="asset-card-title">工位逻辑空间：role-tightening-03</div>
                        <div class="asset-card-sub">物理设备更换时，此处标准点位、模型引用与 UNS 路径保持不变</div>
                      </div>
                      <span class="badge badge-ok">已冻结字典</span>
                    </div>
                    <div class="port-list">
                      ${visibleLogical
                        .map((lp) => {
                          const bound = state.portBindings[lp.pointId];
                          const isActiveThread = lp.pointId === activeThread.pointId;
                          const isCompatible =
                            pickingSourceObj &&
                            !pickingSourceObj.port.locked &&
                            pickingSourceObj.port.dataType === lp.dataType &&
                            pickingSourceObj.port.unit === lp.unit;
                          return `
                            <div class="port-row ${isActiveThread ? "port-active-thread" : ""}" data-dst-row="${lp.pointId}">
                              <span
                                class="port-dot ${isActiveThread ? "active-thread" : bound ? "connected" : ""} ${isCompatible ? "target-compatible" : ""}"
                                data-dst-port="${lp.pointId}"
                                title="${bound ? "已绑定，拖入新端口可覆盖或点击连线解绑" : "拖入兼容的左侧资产端口完成绑定"}"
                              ></span>
                              <div class="port-main" style="margin-left:4px;">
                                <div class="port-name">
                                  ${lp.pointId} <span class="badge badge-neutral" style="padding:0 5px; font-size:10px;">${lp.rev}</span>
                                  ${isActiveThread ? `<span class="badge badge-info" style="padding:0 5px; font-size:10px;">当前追踪</span>` : ""}
                                </div>
                                <div class="port-meta">
                                  <span>要求: ${lp.dataType} · ${lp.unit}</span>
                                  <button class="btn btn-sm" style="padding:1px 6px; font-size:11px;" data-goto-model="${lp.targetModel}" data-point-id="${lp.pointId}">
                                    → ${lp.targetModel}.${lp.targetField}
                                  </button>
                                  ${
                                    bound
                                      ? `<button class="btn btn-sm" style="padding:1px 6px; font-size:11px; color:var(--err-text);" data-unbind-point="${lp.pointId}">解绑</button>`
                                      : `<span class="badge badge-warn" style="padding:0 5px; font-size:10px;">待接入</span>`
                                  }
                                </div>
                              </div>
                            </div>
                          `;
                        })
                        .join("")}
                    </div>
                  </div>
                  <div class="governance-note">
                    <strong>为什么限制为“1对1端口插线”？</strong>连线只生成受控的 <span class="code-chip">PointBinding</span> 绑定关系，不允许在画布中间塞脚本或条件分支节点，因此既直观又不会破坏单一规则源。
                  </div>
                </div>
              </div>
            </div>
          `
          : `
            <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:8px; margin-bottom:12px;">
              <div class="tab-strip" style="margin-bottom:0;">
                ${protocols
                  .map(
                    (p) => `
                  <button class="tab-pill ${state.connectionFilter === p ? "active" : ""}" data-proto="${p}">
                    ${p === "ALL" ? "全部 5 类核心接入" : p}
                  </button>
                `
                  )
                  .join("")}
              </div>
              <div style="display:flex; gap:8px;">
                <button class="btn btn-sm ${state.unregisteredPointInjected ? "btn-danger" : ""}" id="btn-toggle-t09">
                  ${state.unregisteredPointInjected ? "清除未登记点位模拟" : "模拟未登记点位进入 (T09)"}
                </button>
                <button class="btn btn-sm btn-primary" id="btn-import-csv-demo">导入受控点表样例</button>
              </div>
            </div>

            <div class="grid-sidebar-split">
              <div class="card">
                <div class="card-header">
                  <h2 class="card-title">已配置接入通道（${filtered.length}）</h2>
                </div>
                <div class="card-body" style="padding:8px;">
                  ${filtered
                    .map(
                      (c) => `
                    <button class="uns-item ${c.id === activeConn.id ? "active" : ""}" data-conn="${c.id}" style="margin-bottom:4px;">
                      <div class="uns-meta">
                        <strong style="color:var(--text-primary); font-size:13px;">${c.name}</strong>
                        <span class="badge ${c.status === "online" ? "badge-ok" : "badge-neutral"}">${c.status === "online" ? "在线" : "待机"}</span>
                      </div>
                      <div class="uns-path">${c.protocol} · ${c.endpoint}</div>
                      <div class="uns-meta" style="margin-top:2px;">
                        <span>周期：${c.interval}</span>
                        <span>时钟偏差 ${c.clockOffsetMs} ms</span>
                      </div>
                    </button>
                  `
                    )
                    .join("")}
                  <div class="governance-note" style="margin-top:8px;">
                    <strong>与连线视图同步：</strong>这里展示的物理地址与端口连线视图读取同一份绑定关系，适合批量导入和核查。
                  </div>
                </div>
              </div>

              <div class="card">
                <div class="card-header">
                  <div>
                    <h2 class="card-title">${activeConn.name} · 点位浏览与语义对照（browse-input）</h2>
                    <div class="page-desc">${activeConn.note}</div>
                  </div>
                  <span class="badge badge-info">${activeConn.protocol}</span>
                </div>
                <div class="card-body">
                  <div class="kv-grid" style="margin-bottom:14px;">
                    <div class="kv-item">
                      <div class="kv-key">连接地址</div>
                      <div class="kv-val"><span class="code-chip">${activeConn.endpoint}</span></div>
                    </div>
                    <div class="kv-item">
                      <div class="kv-key">采集频次与时钟校验（T10）</div>
                      <div class="kv-val">${activeConn.interval} · 网关时钟偏差 ${activeConn.clockOffsetMs} ms（正常）</div>
                    </div>
                  </div>

                  <div class="table-wrap">
                    <table>
                      <thead>
                        <tr>
                          <th>设备原始地址（NodeId / Topic / 表列）</th>
                          <th>统一标准点位（pointId + 版本）</th>
                          <th>单位与量程</th>
                          <th>注册状态</th>
                          <th>实时值</th>
                          <th>绑定至模型字段（点此去第 3 模块查看）</th>
                        </tr>
                      </thead>
                      <tbody>
                        ${points
                          .map((pt) => {
                            const isTracked = pt.pointId === activeThread.pointId;
                            return `
                          <tr class="${isTracked ? "selected-row" : ""}">
                            <td><span class="code-chip">${pt.rawAddr}</span></td>
                            <td>
                              <strong>${pt.pointId}</strong> <span class="badge badge-neutral">${pt.rev}</span>
                              ${isTracked ? `<span class="badge badge-info" style="margin-left:4px;">当前追踪</span>` : ""}
                            </td>
                            <td>${pt.unit}（${pt.range}）</td>
                            <td>
                              <span class="badge ${pt.registered ? "badge-ok" : "badge-err"}">
                                ${pt.registered ? "已注册白名单" : "未登记（T09 拦截）"}
                              </span>
                            </td>
                            <td><strong>${pt.latest}</strong></td>
                            <td>
                              ${
                                pt.targetModel
                                  ? `<button class="btn btn-sm" data-goto-model="${pt.targetModel}" data-point-id="${pt.pointId}">${pt.targetModel}.${pt.targetField} →</button>`
                                  : `<span style="color:var(--err-text); font-size:12px;">禁止入模</span>`
                              }
                            </td>
                          </tr>
                        `;
                          })
                          .join("")}
                      </tbody>
                    </table>
                  </div>
                </div>
              </div>
            </div>
          `
      }
    `;
  }

  // 根据 pointId 反查当前真实绑定（优先读取 state.portBindings，实时响应连线和备机替换）
  function findPointBinding(pointId) {
    if (!pointId) return null;
    const lp = LOGICAL_PORTS.find((x) => x.pointId === pointId);
    const bound = state.portBindings[pointId];
    if (lp && !bound) {
      return {
        conn: { id: "unbound", protocol: "未绑定", name: "物理端口悬空" },
        point: { pointId: lp.pointId, rev: lp.rev, rawAddr: "待连线绑定", unit: lp.unit },
        liveVal: "未接入（请先在第 2 模块连线）"
      };
    }
    if (lp && bound) {
      const assets = getPhysicalAssets();
      const asset = assets.find((a) => a.id === bound.assetId);
      const port = asset ? asset.ports.find((p) => p.portId === bound.portId) : null;
      if (asset && port) {
        const valText = lp.unit === "-" || lp.unit === "PASS/HOLD" || lp.unit === "OK/NOK" ? port.latest : `${port.latest} ${lp.unit}`;
        return {
          conn: { id: asset.connId, protocol: asset.protocol, name: asset.name },
          point: { pointId: lp.pointId, rev: lp.rev, rawAddr: port.rawAddr, unit: lp.unit },
          liveVal: valText
        };
      }
    }
    const s = sc();
    const isUnfrozen = state.scenarioId === "unfrozen" && !state.ncrResolved;
    for (const c of CONNECTIONS) {
      for (const pt of c.points) {
        if (pt.pointId === pointId) {
          let liveVal = pt.latest;
          if (pointId === "pt.tighten.torque_peak") liveVal = `${isUnfrozen ? 21.9 : s.torque.value} ${pt.unit}`;
          else if (pointId === "pt.leak.he_rate") liveVal = `${s.leak.value} ${pt.unit}`;
          else if (pointId === "pt.env.temperature_c") liveVal = `${s.temp.value} ${pt.unit}`;
          else if (pointId === "ctx.wo.work_order_id") liveVal = s.workOrder.workOrderId;
          else if (pointId === "ctx.wo.product_sn") liveVal = s.workOrder.productSn;
          else if (pointId === "ctx.wo.bop_route_ref") liveVal = s.workOrder.bopRouteRef;
          else if (pointId === "ctx.wo.process_std_ref") liveVal = s.workOrder.processStdRef;
          return { conn: c, point: pt, liveVal };
        }
      }
    }
    return null;
  }

  // 视图 3：冻结模型与工位实例
  function renderModeling() {
    const model = MODELS.find((m) => m.id === state.selectedModelId) || MODELS[0];
    const s = sc();
    const isUnfrozen = state.scenarioId === "unfrozen" && !state.ncrResolved;

    const pointBindingsUsed = {};
    for (const f of model.fields) {
      const b = findPointBinding(f.pointId);
      if (b) {
        pointBindingsUsed[f.name] = `${b.point.pointId}@${b.point.rev} <- ${b.conn.protocol}(${b.point.rawAddr}) = ${b.liveVal}`;
      }
    }

    const liveInstanceJson = {
      kind: model.kind,
      id: model.id === "WorkOrder" ? s.workOrder.workOrderId : model.id === "QualityGateRelease" ? "QGR-20261216-0042" : "REC-20261216-0042",
      revision: isUnfrozen ? "rev-5-draft" : model.revision,
      externalVersion: model.externalVersion,
      dataOrigin: s.workOrder.dataOrigin,
      authorityStatus: isUnfrozen ? "candidate_not_approved" : s.workOrder.authorityStatus,
      occurredAt: "2026-12-16T08:00:11.240+08:00",
      receivedAt: "2026-12-16T08:00:11.251+08:00",
      recordedAt: "2026-12-16T08:00:11.278+08:00",
      stationRole: "ManufacturingRole:role-tightening-03:rev-1",
      pointBindingsUsed,
      payload:
        model.id === "ProcessParameterRecord"
          ? {
              workOrderRef: `WorkOrder:${s.workOrder.workOrderId}:${s.workOrder.revision}`,
              productSnRef: `ProductSN:${s.workOrder.productSn}:rev-1`,
              processStandardRef: s.workOrder.processStdRef,
              torquePeakNm: isUnfrozen ? 21.9 : s.torque.value,
              tightenAngleDeg: 142.5,
              leakRatePaM3s: s.leak.value,
              envTempC: s.temp.value,
              resultCode: isUnfrozen ? "FAIL" : "PASS"
            }
          : model.id === "WorkOrder"
          ? {
              workOrderId: s.workOrder.workOrderId,
              bopRouteRef: s.workOrder.bopRouteRef,
              processStandardRef: s.workOrder.processStdRef,
              authorityStatus: isUnfrozen ? "candidate_not_approved" : s.workOrder.authorityStatus
            }
          : model.id === "OperationExecution"
          ? {
              executionId: "EXEC-20261216-0042",
              cycleStatus: "OK",
              chamberPressureKpa: 248.2,
              envHumidityPct: 43.5,
              materialLots: ["MaterialLot:LOT-SEAL-202611:rev-1"]
            }
          : {
              qualityGateReleaseId: "QGR-20261216-0042",
              requiredEvidenceRefs: ["ProcessParameterRecord:REC-20261216-0042:1.2.0", "MaterialLot:LOT-SEAL-202611:PASS"],
              openNonconformanceCount: isUnfrozen ? 1 : 0,
              gateDecision: effectiveGateStatus().status
            }
    };

    const activeThread = currentThread();
    return `
      <div class="page-header">
        <div>
          <h1 class="page-title">3. 冻结模型模板与工位实例化（标准点位 → 模型字段映射）</h1>
          <p class="page-desc">每个模型字段显式引用第 2 模块已注册的「标准点位 + 点位版本」，禁止绕过点表直接写通道原始地址，确保换设备不改模型。</p>
        </div>
        <div class="topbar-actions">
          <button class="btn btn-sm" id="btn-view-git-export">导出声明式工程配置 / Git Diff</button>
          <button class="btn btn-sm btn-primary" data-hop-next="pipeline">沿 ${activeThread.label.split("·")[0].trim()} 去第 4 模块校验 →</button>
        </div>
      </div>

      <div class="grid-sidebar-split">
        <div class="card">
          <div class="card-header">
            <h2 class="card-title">核心规范模型（只读冻结引入）</h2>
          </div>
          <div class="card-body" style="padding:8px;">
            ${MODELS.map(
              (m) => `
              <button class="uns-item ${m.id === model.id ? "active" : ""}" data-model="${m.id}" style="margin-bottom:4px;">
                <div class="uns-meta">
                  <strong style="color:var(--text-primary); font-size:13px;">${m.cnName}（${m.id}）</strong>
                  <span class="badge badge-ok">${m.revision}</span>
                </div>
                <div style="font-size:11.5px; color:var(--text-secondary);">${m.domain}</div>
                <div style="font-size:11px; color:var(--text-muted);">${m.standardMapping}</div>
              </button>
            `
            ).join("")}
            <div class="governance-note" style="margin-top:8px;">
              <strong>与 HighByte 的关键差异：</strong>这里不能在界面里随意新增未登记字段；如需厂区特色字段，必须登记进受控的 <span class="code-chip">localExtensions</span> 并指定管护人。
            </div>
          </div>
        </div>

        <div class="card">
          <div class="card-header">
            <div>
              <h2 class="card-title">${model.cnName} · 标准点位映射与实时 JSON 预览</h2>
              <div class="page-desc">绑定工位角色：<span class="code-chip">role-tightening-03</span> · 标准来源：${model.standardMapping}</div>
            </div>
            <button class="btn btn-sm ${state.modelingShowValues ? "btn-primary" : ""}" id="btn-toggle-values">
              ${state.modelingShowValues ? "隐藏实时 JSON 预览" : "打开实时 JSON 预览 (values)"}
            </button>
          </div>
          <div class="card-body">
            <div class="kv-grid" style="margin-bottom:14px;">
              <div class="kv-item">
                <div class="kv-key">规范身份（kind + revision）</div>
                <div class="kv-val">${model.kind} · ${isUnfrozen ? "<span style='color:var(--err-text)'>rev-5-draft（未冻结）</span>" : model.revision}</div>
              </div>
              <div class="kv-item">
                <div class="kv-key">外部来源版本（externalVersion）</div>
                <div class="kv-val">${model.externalVersion}（独立保留，不与 revision 混用）</div>
              </div>
            </div>

            <div class="table-wrap" style="margin-bottom:16px;">
              <table>
                <thead>
                  <tr>
                    <th>模型规范字段</th>
                    <th>强类型</th>
                    <th>绑定的标准点位 + 点位版本（点击跳回通道）</th>
                    <th>上游通道原始地址与实时输入</th>
                    <th>映射方式与业务约束</th>
                  </tr>
                </thead>
                <tbody>
                  ${model.fields
                    .map((f) => {
                      const b = findPointBinding(f.pointId);
                      const isTrackedField = model.id === activeThread.modelId && f.name === activeThread.fieldName;
                      return `
                        <tr class="${isTrackedField ? "selected-row" : ""}">
                          <td>
                            <span class="code-chip">${f.name}</span>
                            ${isTrackedField ? `<span class="badge badge-info" style="margin-left:4px;">当前追踪</span>` : ""}
                          </td>
                          <td>${f.type}</td>
                          <td>
                            ${
                              b
                                ? `<button class="btn btn-sm" data-goto-conn="${b.conn.id}" data-point-id="${b.point.pointId}">${b.point.pointId} · ${b.point.rev} →</button>`
                                : `<span class="badge badge-neutral">系统规则派生（非直接点位）</span>`
                            }
                          </td>
                          <td>
                            ${
                              b
                                ? `<div><span class="badge badge-info">${b.conn.protocol}</span> <span class="code-chip">${b.point.rawAddr}</span></div>
                                   <div style="font-size:12px; color:var(--ok-text); margin-top:3px;">当前输入：<strong>${b.liveVal}</strong></div>`
                                : `<span style="font-size:12px; color:var(--text-secondary);">${f.source}</span>`
                            }
                          </td>
                          <td>${f.desc}</td>
                        </tr>
                      `;
                    })
                    .join("")}
                </tbody>
              </table>
            </div>

            ${
              state.modelingShowValues
                ? `<div>
                    <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:6px;">
                      <strong style="font-size:13px;">工位实例实时输出预览（JSON 中含 <span class="code-chip">pointBindingsUsed</span> 逐字段点位溯源）</strong>
                      <span class="badge ${s.workOrder.dataOrigin === "simulation" ? "badge-err" : "badge-warn"}">dataOrigin: ${s.workOrder.dataOrigin}</span>
                    </div>
                    <pre class="json-box">${JSON.stringify(liveInstanceJson, null, 2)}</pre>
                  </div>`
                : ""
            }
          </div>
        </div>
      </div>
    `;
  }

  // 视图 4：受控流转与门禁流水线
  function renderPipeline() {
    const s = sc();
    const getStageState = (idx) => {
      if (state.scenarioId === "unfrozen" && state.ncrResolved) {
        return {
          status: "ok",
          summary: idx === 2 ? "复检与冻结校验通过" : idx === 3 ? "已记入放行审计快照" : s.pipelineStates[idx].summary
        };
      }
      if (state.scenarioId === "offline_sync" && state.networkOnline && state.outboxQueue.length === 0) {
        return {
          status: "ok",
          summary: idx === 4 ? "网络已恢复，队列已同步清零" : s.pipelineStates[idx].summary
        };
      }
      return s.pipelineStates[idx];
    };

    const sel = PIPE_STAGES[state.selectedPipeStage] || PIPE_STAGES[0];
    const stInfo = getStageState(state.selectedPipeStage);
    const activeThread = currentThread();
    const snap = getThreadSnapshot(activeThread);
    const b = snap.binding;

    return `
      <div class="page-header">
        <div>
          <h1 class="page-title">4. 受控流转与门禁流水线（确定性 5 步执行器）</h1>
          <p class="page-desc">保留高价值流水原语与本地 Outbox/活动追踪；禁用自由拖拽编程画布与自定义 JS 代码转换，确保所有产线走唯一规则口径。</p>
        </div>
        <div class="topbar-actions">
          ${
            !state.networkOnline
              ? `<button class="btn btn-sm btn-primary" id="btn-sync-from-pipe">立即恢复网络并补传 (${state.outboxQueue.length})</button>`
              : ""
          }
          <button class="btn btn-sm" data-hop-next="modeling">← 回第 3 模块看模型</button>
          <button class="btn btn-sm btn-primary" data-hop-next="uns">沿 ${activeThread.label.split("·")[0].trim()} 去第 5 模块看落位 →</button>
        </div>
      </div>

      ${renderBanner()}

      <!-- 当前 Thread 在流水线中的输入→拼装→输出全景 -->
      <div class="card" style="margin-bottom:16px; border-color:#b7dce6;">
        <div class="card-header" style="background:#f0f9fc;">
          <h2 class="card-title">当前主线穿行轨迹：${activeThread.label}</h2>
          <span class="badge ${snap.pipeStatus === "err" ? "badge-err" : snap.pipeStatus === "warn" ? "badge-warn" : "badge-ok"}">${snap.pipeVerdict}</span>
        </div>
        <div class="card-body">
          <div class="grid-3" style="margin-bottom:0;">
            <div class="kv-item" style="border-bottom:none;">
              <div class="kv-key">上游输入（来自第 2、3 模块）</div>
              <div class="kv-val">${b ? `${b.point.pointId} · ${b.point.rev} = ${b.liveVal}` : activeThread.pointId}</div>
              <div style="font-size:12px; color:var(--text-secondary); margin-top:2px;">
                填入 <span class="code-chip">${activeThread.modelId}.${activeThread.fieldName}</span> 并拼装工单 <span class="code-chip">${snap.wo.workOrderId}</span>
              </div>
            </div>
            <div class="kv-item" style="border-bottom:none;">
              <div class="kv-key">本模块执行规则门禁</div>
              <div class="kv-val">${activeThread.ruleFocus}</div>
              <div style="font-size:12px; color:var(--text-secondary); margin-top:2px;">
                单一规则裁决：<strong>${snap.pipeVerdict}</strong>
              </div>
            </div>
            <div class="kv-item" style="border-bottom:none;">
              <div class="kv-key">下游落位目标（通往第 5 模块）</div>
              <div class="kv-val"><span class="code-chip">${snap.topicPath}</span></div>
              <div style="font-size:12px; margin-top:4px;">
                <button class="btn btn-sm" data-hop-next="uns">在 UNS 树中查看该报文 →</button>
              </div>
            </div>
          </div>
        </div>
      </div>

      <div class="pipeline-track">
        ${PIPE_STAGES.map((st, i) => {
          const pState = getStageState(i);
          return `
            <div class="pipe-node ${pState.status} ${state.selectedPipeStage === i ? "selected" : ""}" data-pipe="${i}">
              <div class="pipe-stage-tag">${st.code}</div>
              <div class="pipe-title">${st.title}</div>
              <div class="pipe-summary">${pState.summary}</div>
            </div>
          `;
        }).join("")}
      </div>

      <div class="grid-2">
        <div class="card">
          <div class="card-header">
            <h2 class="card-title">当前选中节点：${sel.title}</h2>
            <span class="badge ${stInfo.status === "ok" ? "badge-ok" : stInfo.status === "warn" ? "badge-warn" : "badge-err"}">${sel.code}</span>
          </div>
          <div class="card-body">
            <p style="margin-top:0; color:var(--text-secondary);">${sel.purpose}</p>
            <div class="kv-item" style="margin-bottom:12px;">
              <div class="kv-key">受控参数配置（仅允许白名单参数，不允许写 JS）</div>
              <div class="kv-val"><span class="code-chip">${sel.config}</span></div>
            </div>
            ${
              state.selectedPipeStage === 0
                ? (() => {
                    const isUnfrozen = state.scenarioId === "unfrozen" && !state.ncrResolved;
                    const tqVal = isUnfrozen ? 21.9 : s.torque.value;
                    const rawEvent =
                      activeThread.id === "thread-leak"
                        ? { trigger: "DDATA (edge-gw-01)", pointId: "pt.leak.he_rate@v1.0", rawValue: s.leak.value, unit: "Pa·m³/s", occurredAt: "08:00:10.910+08:00", note: "设备端不含工单与SN" }
                        : activeThread.id === "thread-wo"
                        ? { trigger: "受控工单导入/REST到达", pointId: "ctx.wo.bop_route_ref@v1.0", rawValue: snap.wo.bopRouteRef, occurredAt: "07:58:42.000+08:00" }
                        : { trigger: "pt.tighten.cycle_ok = OK (边沿触发)", pointId: "pt.tighten.torque_peak@v1.2", rawValue: tqVal, angleDeg: 142.5, unit: "N·m", occurredAt: "08:00:11.240+08:00", note: "控制器报文里没有工单、SN和公差" };
                    const contextStore = {
                      joinKey: "ManufacturingRole:role-tightening-03",
                      workOrderId: `${snap.wo.workOrderId}:${snap.wo.revision}`,
                      productSn: snap.wo.productSn,
                      bopRouteRef: snap.wo.bopRouteRef,
                      processStandardRef: snap.wo.processStdRef,
                      materialLot: "LOT-SEAL-202611 (PASS)"
                    };
                    return `
                      <div style="border:1px solid var(--border-light); border-radius:8px; padding:12px; background:#fafcfe; margin-bottom:12px;">
                        <div style="font-size:12.5px; font-weight:700; margin-bottom:8px; color:var(--brand-primary);">
                          Stage 01 实况拆解：触发源裸数据 + 工位上下文缓存 ──▶ MergeRead 拼装结果
                        </div>
                        <div class="grid-2" style="margin-bottom:8px; gap:10px;">
                          <div>
                            <div style="font-size:11.5px; font-weight:700; color:var(--text-secondary); margin-bottom:4px;">① 触发读取（设备端只有裸数）</div>
                            <pre class="json-box" style="font-size:11px; padding:10px;">${JSON.stringify(rawEvent, null, 2)}</pre>
                          </div>
                          <div>
                            <div style="font-size:11.5px; font-weight:700; color:var(--text-secondary); margin-bottom:4px;">② 内存上下文（按工位角色关联）</div>
                            <pre class="json-box" style="font-size:11px; padding:10px;">${JSON.stringify(contextStore, null, 2)}</pre>
                          </div>
                        </div>
                        <div style="font-size:12px; color:var(--ok-text); font-weight:600;">
                          ③ 拼装完成：输出带工单、产品 SN、冻结工艺与设备时间的完整待检对象，送入 Stage 02/03。
                        </div>
                      </div>
                    `;
                  })()
                : state.selectedPipeStage === 2
                ? (() => {
                    const checks = [
                      { rule: "T04 / T05 · Topic 语法与版本对齐", ok: true, detail: "路径合法，schemaVersion 与 v1 对齐" },
                      { rule: "T06 · 来源与仿真隔离门禁", ok: state.scenarioId !== "sim_leak", detail: state.scenarioId === "sim_leak" ? "命中阻断：simulation 禁止写入 prod 基线" : "dataOrigin 与环境隔离匹配" },
                      { rule: "版本冻结与公差判定", ok: !(state.scenarioId === "unfrozen" && !state.ncrResolved), detail: state.scenarioId === "unfrozen" && !state.ncrResolved ? "拦截：工艺为 pendingReview 且扭矩 21.9 > 19.5" : "已锁定冻结基线且实测合格" },
                      { rule: "T09 / T10 · 点位白名单与时钟偏差", ok: !state.unregisteredPointInjected, detail: state.unregisteredPointInjected ? "发现未登记点位 (T09)" : "点位均在白名单，时钟偏差 <= 11 ms" }
                    ];
                    return `
                      <div class="table-wrap" style="margin-bottom:12px;">
                        <table>
                          <thead><tr><th>门禁规则项</th><th>当前结果</th><th>判定依据</th></tr></thead>
                          <tbody>
                            ${checks
                              .map(
                                (ck) => `
                              <tr>
                                <td><strong>${ck.rule}</strong></td>
                                <td><span class="badge ${ck.ok ? "badge-ok" : "badge-err"}">${ck.ok ? "PASS" : "BLOCKED"}</span></td>
                                <td>${ck.detail}</td>
                              </tr>
                            `
                              )
                              .join("")}
                          </tbody>
                        </table>
                      </div>
                    `;
                  })()
                : ""
            }
            <div class="governance-note">
              <strong>设计取舍：</strong>现场实施人员不再像在重型编排器里那样自己写 <span class="code-chip">JavaScriptTransform</span>，触发读取与拼装均通过受控规则声明完成；点击上方其他 Stage 卡片可切换查看每一步实时明细。
            </div>
          </div>
        </div>

        <div class="card">
          <div class="card-header">
            <h2 class="card-title">本地 Outbox 与断网缓存队列（SYNC_OUTBOX）</h2>
            <span class="badge ${state.networkOnline ? "badge-ok" : "badge-warn"}">
              ${state.networkOnline ? "EMQX 在线直通" : `离线缓存中（${state.outboxQueue.length} 笔）`}
            </span>
          </div>
          <div class="card-body">
            ${
              state.outboxQueue.length === 0
                ? `<div style="padding:18px; text-align:center; color:var(--text-muted); background:var(--bg-subtle); border-radius:8px;">
                    当前 SYNC_OUTBOX 无积压待传消息；所有已过门禁的事件均已按幂等键成功投递。
                  </div>`
                : `<div class="table-wrap">
                    <table>
                      <thead>
                        <tr>
                          <th>序号</th>
                          <th>幂等键</th>
                          <th>业务摘要</th>
                          <th>入队时间</th>
                        </tr>
                      </thead>
                      <tbody>
                        ${state.outboxQueue
                          .map(
                            (q) => `
                          <tr>
                            <td>#${q.seq}</td>
                            <td><span class="code-chip">${q.idempotencyKey}</span></td>
                            <td>${q.summary}</td>
                            <td>${q.queuedAt}</td>
                          </tr>
                        `
                          )
                          .join("")}
                      </tbody>
                    </table>
                  </div>`
            }
          </div>
        </div>
      </div>

      <div class="card">
        <div class="card-header">
          <h2 class="card-title">流水执行追踪（TRIGGER_EVENTS / STAGE_EVENTS）</h2>
        </div>
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th>事务 ID</th>
                <th>事件 ID</th>
                <th>时间</th>
                <th>产品 SN</th>
                <th>结果阶段</th>
                <th>延迟</th>
                <th>截停原因 (STOP_INFO)</th>
              </tr>
            </thead>
            <tbody>
              ${state.pipelineTraces
                .map((tr) => {
                  const isErr = tr.stopInfo.startsWith("BLOCKED") || tr.stopInfo.startsWith("REJECT");
                  const isWarn = tr.stopInfo.startsWith("QUEUED");
                  return `
                    <tr>
                      <td><span class="code-chip">${tr.txId}</span></td>
                      <td><span class="code-chip">${tr.eventId}</span></td>
                      <td>${tr.time}</td>
                      <td>${tr.sn}</td>
                      <td>${tr.stage}</td>
                      <td>${tr.latencyMs} ms</td>
                      <td><span class="badge ${isErr ? "badge-err" : isWarn ? "badge-warn" : "badge-ok"}">${tr.stopInfo}</span></td>
                    </tr>
                  `;
                })
                .join("")}
            </tbody>
          </table>
        </div>
      </div>
    `;
  }

  // 视图 5：UNS 实时命名空间树
  function renderUns() {
    const s = sc();
    const envPrefix = state.scenarioId === "sim_leak" ? "sim" : "demo";
    const topic = UNS_TOPICS.find((t) => t.id === state.selectedUnsTopicId) || UNS_TOPICS[2];
    const resolvedPath = topic.path.replace("{env}", envPrefix);
    const activeThread = currentThread();
    const relatedThreads = DATA_THREADS.filter((t) => t.unsTopicId === topic.id || t.secondaryUnsTopicId === topic.id);
    const primaryTraceThread = relatedThreads.find((t) => t.id === activeThread.id) || relatedThreads[0] || activeThread;
    const snap = getThreadSnapshot(primaryTraceThread);
    const b = snap.binding;

    const groups = [...new Set(UNS_TOPICS.map((t) => t.group))];

    const samplePayload =
      topic.id === "spb-leak"
        ? {
            sparkplugNamespace: "spBv1.0",
            groupId: "factory-a",
            messageType: "DDATA",
            edgeNodeId: "edge-gw-01",
            deviceId: "leak-tester-02",
            note: "遵守 T08：保持 Sparkplug 原生路径，不前置 {environment}",
            dataThreadProvenance: {
              thread: primaryTraceThread.label,
              pointBinding: b ? `${b.point.pointId}@${b.point.rev}` : "pt.leak.he_rate@v1.0",
              targetModelField: `${primaryTraceThread.modelId}.${primaryTraceThread.fieldName}`
            },
            metrics: [{ name: "leak_rate_pa_m3_s", value: s.leak.value, unit: "Pa·m³/s" }]
          }
        : {
            specversion: "1.0",
            id: `EVT-${state.cycleCount}-${topic.id}`,
            source: topic.publisher,
            type: resolvedPath,
            time: BASE_TIME,
            environment: envPrefix,
            dataOrigin: s.workOrder.dataOrigin,
            authorityStatus: state.scenarioId === "unfrozen" && !state.ncrResolved ? "candidate_not_approved" : s.workOrder.authorityStatus,
            dataThreadProvenance: {
              threadId: primaryTraceThread.id,
              upstreamConnection: b ? `${b.conn.protocol} (${b.point.rawAddr})` : "规则生成",
              standardPoint: b ? `${b.point.pointId}@${b.point.rev}` : primaryTraceThread.pointId,
              boundModel: `${primaryTraceThread.modelId}.${primaryTraceThread.fieldName}`,
              pipelineTxId: state.pipelineTraces[0]?.txId || "TX-884201",
              gateVerdict: snap.pipeVerdict
            },
            data: {
              workOrderId: s.workOrder.workOrderId,
              productSn: s.workOrder.productSn,
              roleId: "role-tightening-03",
              trackedField: `${primaryTraceThread.fieldName} = ${b ? b.liveVal : "-"}`,
              torquePeakNm: state.scenarioId === "unfrozen" && state.ncrResolved ? 18.3 : s.torque.value,
              leakRatePaM3s: s.leak.value,
              gateStatus: effectiveGateStatus().status
            }
          };

    return `
      <div class="page-header">
        <div>
          <h1 class="page-title">5. UNS 实时命名空间树（只读浏览，锁定规范路径）</h1>
          <p class="page-desc">保留内置实时 Topic 浏览与载荷查看（对应 UNS Client）；禁止手动拖拽修改层级，强制 {environment} 前置隔离与 Sparkplug 原生分流。</p>
        </div>
        <div class="topbar-actions">
          <button class="btn btn-sm ${state.unsPayloadView === "summary" ? "btn-primary" : ""}" data-uns-view="summary">业务契约视图</button>
          <button class="btn btn-sm ${state.unsPayloadView === "json" ? "btn-primary" : ""}" data-uns-view="json">标准报文 JSON 视图</button>
          <button class="btn btn-sm btn-primary" data-hop-next="quality">沿 ${primaryTraceThread.label.split("·")[0].trim()} 去第 6 模块看质量包 →</button>
        </div>
      </div>

      <div class="grid-sidebar-split">
        <div class="card">
          <div class="card-header">
            <h2 class="card-title">命名空间目录树</h2>
            <span class="badge badge-info">env: ${envPrefix}</span>
          </div>
          <div class="card-body uns-tree" style="padding:10px;">
            ${groups
              .map(
                (g) => `
              <div class="uns-group-title">${g}</div>
              ${UNS_TOPICS.filter((t) => t.group === g)
                .map((t) => {
                  const p = t.path.replace("{env}", envPrefix);
                  const isThreadHit = t.id === activeThread.unsTopicId || t.id === activeThread.secondaryUnsTopicId;
                  return `
                    <button class="uns-item ${t.id === topic.id ? "active" : ""}" data-uns="${t.id}">
                      <div class="uns-meta">
                        <span>
                          <span class="badge badge-neutral">${t.dataClass}</span>
                          ${isThreadHit ? `<span class="badge badge-info">当前追踪落位</span>` : ""}
                        </span>
                        <span>${t.qos.split("·")[0]}</span>
                      </div>
                      <div class="uns-path">${p}</div>
                    </button>
                  `;
                })
                .join("")}
            `
              )
              .join("")}
          </div>
        </div>

        <div class="card">
          <div class="card-header">
            <div>
              <h2 class="card-title">源头数据契约（Data Contract）与最新消息</h2>
              <div class="uns-path" style="margin-top:4px; color:var(--brand-primary); font-weight:600;">${resolvedPath}</div>
            </div>
          </div>
          <div class="card-body">
            <!-- 上游数据血缘追溯条 -->
            <div class="governance-note" style="margin-bottom:14px;">
              <strong>上游数据血缘（从第 2→3→4 模块流入本 Topic）：</strong>
              <div style="margin-top:4px;">
                通道 <span class="code-chip">${b ? `${b.conn.protocol}: ${b.point.rawAddr}` : "规则生成"}</span>
                ➔ 点位 <span class="code-chip">${b ? `${b.point.pointId} · ${b.point.rev}` : primaryTraceThread.pointId}</span>
                ➔ 模型 <span class="code-chip">${primaryTraceThread.modelId}.${primaryTraceThread.fieldName}</span>
                ➔ 流水校验 <span class="badge ${snap.pipeStatus === "err" ? "badge-err" : snap.pipeStatus === "warn" ? "badge-warn" : "badge-ok"}">${snap.pipeVerdict}</span>
              </div>
              <div style="margin-top:8px; display:flex; gap:6px; flex-wrap:wrap;">
                <button class="btn btn-sm" data-hop-next="connections">← 回第 2 模块看点表</button>
                <button class="btn btn-sm" data-hop-next="modeling">← 回第 3 模块看模型</button>
                <button class="btn btn-sm" data-hop-next="pipeline">← 回第 4 模块看门禁</button>
              </div>
            </div>

            <p style="margin-top:0; color:var(--text-secondary);">${topic.desc}</p>
            <div class="kv-grid" style="margin-bottom:16px;">
              <div class="kv-item">
                <div class="kv-key">授权发布者白名单（T07）</div>
                <div class="kv-val">${topic.publisher}</div>
              </div>
              <div class="kv-item">
                <div class="kv-key">领域数据管护人（dataSteward）</div>
                <div class="kv-val">${topic.steward}</div>
              </div>
              <div class="kv-item">
                <div class="kv-key">QoS 与留存策略</div>
                <div class="kv-val">${topic.qos} · ${topic.retention}</div>
              </div>
              <div class="kv-item">
                <div class="kv-key">SLA 要求</div>
                <div class="kv-val">${topic.sla}</div>
              </div>
            </div>

            ${
              state.unsPayloadView === "summary"
                ? `<div class="governance-note">
                    <strong>当前载荷摘要（${s.workOrder.productSn}）：</strong>
                    由 <strong>${topic.publisher}</strong> 发布至 <span class="code-chip">${envPrefix}</span> 环境隔离空间，当前关联工单 <strong>${s.workOrder.workOrderId}</strong>，追踪字段 <strong>${primaryTraceThread.fieldName} = ${b ? b.liveVal : "-"}</strong>，来源标记为 <span class="code-chip">${s.workOrder.dataOrigin}</span>。
                    <div style="margin-top:8px;">
                      <button class="btn btn-sm" data-uns-view="json">切换查看含 Thread 血缘的完整 JSON 报文 →</button>
                    </div>
                  </div>`
                : `<div>
                    <div style="margin-bottom:6px; font-size:12.5px; font-weight:700;">最新消息载荷（含 dataThreadProvenance 端到端血缘）</div>
                    <pre class="json-box">${JSON.stringify(samplePayload, null, 2)}</pre>
                  </div>`
            }
          </div>
        </div>
      </div>
    `;
  }

  // 视图 6：质量放行、审计与单件质量包
  function renderQuality() {
    const s = sc();
    const gate = effectiveGateStatus();
    const wo = s.workOrder;
    const isBlocked = gate.status === "BLOCKED";
    const isUnfrozenBlocked = state.scenarioId === "unfrozen" && !state.ncrResolved;
    const torqueDisplay = state.scenarioId === "unfrozen" && state.ncrResolved ? 18.3 : s.torque.value;
    const freezeDisplay = state.scenarioId === "unfrozen" && state.ncrResolved ? "rev-5 (已冻结)" : wo.freezeStatus;

    const evidenceItems = [
      {
        item: "1. 工艺基线与工单版本冻结校验",
        ref: `${wo.bopRouteRef} + ${wo.processStdRef}`,
        status: isUnfrozenBlocked ? "FAIL" : state.scenarioId === "sim_leak" ? "FAIL" : "PASS",
        note: isUnfrozenBlocked ? "引用了未冻结草稿 rev-5-draft" : state.scenarioId === "sim_leak" ? "来源为 simulation 禁止用于生产" : "已锁定且版本在有效期内"
      },
      {
        item: "2. 关键物料批次与实装谱系核对",
        ref: "MaterialLot:LOT-SEAL-202611 + LOT-BOLT-091",
        status: "PASS",
        note: "来料合格证 PASS，扫码防错已匹配 BOM"
      },
      {
        item: "3. 主法兰螺栓终拧扭矩实测",
        ref: "ProcessParameterRecord:REC-0042-TQ",
        status: isUnfrozenBlocked ? "FAIL" : "PASS",
        note: `实测 ${torqueDisplay} N·m（公差 16.5–19.5 N·m）`
      },
      {
        item: "4. 氦质谱气密与环境温湿度",
        ref: "InspectionRecord:INSP-0042-LK",
        status: "PASS",
        note: `漏率 ${s.leak.value} Pa·m³/s（<= 0.05），室温 ${s.temp.value} °C`
      },
      {
        item: "5. 未关闭异常记录检查（NCR 清零）",
        ref: isUnfrozenBlocked ? "NCR-20261216-019 (OPEN)" : state.ncrResolved ? "NCR-20261216-019 (CLOSED)" : "0 个未决异常",
        status: isUnfrozenBlocked ? "FAIL" : "PASS",
        note: isUnfrozenBlocked ? "存在未关闭超差异常" : "满足放行条件"
      }
    ];

    const packageJson = {
      packageType: "SingleUnitQualityPackage",
      generatedAt: "2026-12-16T08:03:00+08:00",
      dataOrigin: wo.dataOrigin,
      authorityStatus: gate.status === "PASS" ? "demo_released_package" : "blocked_cannot_release",
      productIdentity: {
        kind: "ProductSN",
        id: wo.productSn,
        revision: "rev-1",
        productName: wo.productName
      },
      frozenEngineeringBaseline: {
        workOrder: `${wo.workOrderId}:${wo.revision}`,
        bopRoute: isUnfrozenBlocked ? wo.bopRouteRef : "BOPRoute:bop-actuator-assy:rev-4",
        processStandard: isUnfrozenBlocked ? wo.processStdRef : "ProcessStandard:std-tighten-18nm:rev-2"
      },
      asBuiltMaterials: [
        { part: "氟橡胶密封圈组件", lotRef: "MaterialLot:LOT-SEAL-202611:rev-1", cert: "PASS" },
        { part: "钛合金主法兰紧固螺栓组", lotRef: "MaterialLot:LOT-BOLT-091:rev-1", cert: "PASS" }
      ],
      executionMeasurements: [
        { check: "主法兰终拧扭矩", value: `${torqueDisplay} N·m`, tolerance: "16.5-19.5 N·m", result: isUnfrozenBlocked ? "FAIL" : "PASS" },
        { check: "氦质谱气密漏率", value: `${s.leak.value} Pa·m³/s`, tolerance: "<= 0.05", result: "PASS" },
        { check: "洁净间环境温度", value: `${s.temp.value} °C`, tolerance: "18-26 °C", result: "PASS" }
      ],
      qualityGateVerdict: {
        status: gate.status,
        label: gate.label,
        auditDigest: state.auditLogs[0]?.sig || "sha256:pending"
      }
    };

    return `
      <div class="page-header">
        <div>
          <h1 class="page-title">6. 质量门放行、防篡改审计与单件质量包</h1>
          <p class="page-desc">核对全链路证据链；证据未齐或异常未清零时强制阻断；通过后一键汇总导出包含实装谱系与实测记录的单件档案。</p>
        </div>
        <div class="topbar-actions">
          ${
            isUnfrozenBlocked
              ? `<button class="btn btn-sm btn-primary" id="btn-resolve-ncr">模拟异常处置：冻结工艺并复检合格</button>`
              : ""
          }
          <button class="btn btn-sm" id="btn-print-pkg">打印归档视图</button>
          <button class="btn btn-sm btn-primary" id="btn-download-pkg" ${isBlocked ? "disabled style='opacity:0.5; cursor:not-allowed;'" : ""}>
            导出单件质量包 (.json)
          </button>
        </div>
      </div>

      ${renderBanner()}

      <div class="grid-2">
        <!-- 证据核查清单 -->
        <div class="card">
          <div class="card-header">
            <h2 class="card-title">质量门放行前证据清单（${wo.productSn}）</h2>
            <span class="badge ${gate.status === "PASS" ? "badge-ok" : gate.status === "PENDING_SYNC" ? "badge-warn" : "badge-err"}">
              ${gate.label}
            </span>
          </div>
          <div class="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>门禁核查项</th>
                  <th>关联对象引用</th>
                  <th>结论</th>
                  <th>说明</th>
                </tr>
              </thead>
              <tbody>
                ${evidenceItems
                  .map((ev, idx) => {
                    const isTracked = idx === currentThread().qualityItemIdx;
                    return `
                  <tr class="${isTracked ? "selected-row" : ""}">
                    <td>
                      <strong>${ev.item}</strong>
                      ${isTracked ? `<span class="badge badge-info" style="margin-left:4px;">当前追踪证据</span>` : ""}
                    </td>
                    <td><span class="code-chip">${ev.ref}</span></td>
                    <td><span class="badge ${ev.status === "PASS" ? "badge-ok" : "badge-err"}">${ev.status}</span></td>
                    <td>${ev.note}</td>
                  </tr>
                `;
                  })
                  .join("")}
              </tbody>
            </table>
          </div>
        </div>

        <!-- 单件质量包实时预览卡 -->
        <div class="card">
          <div class="card-header">
            <h2 class="card-title">单件质量包预览（As-Built + Quality Dossier）</h2>
            <span class="badge ${isBlocked ? "badge-err" : "badge-ok"}">
              ${isBlocked ? "阻断中（禁止签发）" : "可签发归档"}
            </span>
          </div>
          <div class="card-body">
            <div class="kv-grid" style="margin-bottom:12px;">
              <div class="kv-item">
                <div class="kv-key">产品序列号</div>
                <div class="kv-val">${wo.productSn}</div>
              </div>
              <div class="kv-item">
                <div class="kv-key">锁定工艺与工单</div>
                <div class="kv-val">${wo.workOrderId} · ${freezeDisplay}</div>
              </div>
              <div class="kv-item">
                <div class="kv-key">实装子件谱系</div>
                <div class="kv-val">密封圈 LOT-SEAL-202611 / 螺栓 LOT-BOLT-091</div>
              </div>
              <div class="kv-item">
                <div class="kv-key">审计指纹摘要</div>
                <div class="kv-val"><span class="code-chip">${packageJson.qualityGateVerdict.auditDigest}</span></div>
              </div>
            </div>
            <pre class="json-box" style="max-height:240px;">${JSON.stringify(packageJson, null, 2)}</pre>
          </div>
        </div>
      </div>

      <!-- 防篡改审计记录 -->
      <div class="card">
        <div class="card-header">
          <h2 class="card-title">高敏操作与门禁审计记录（对应 audit.db 前后快照 + 防篡改签名）</h2>
        </div>
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th>审计编号</th>
                <th>时间</th>
                <th>操作主体</th>
                <th>变更动作</th>
                <th>变更前 (BEFORESTATE)</th>
                <th>变更后 (AFTERSTATE)</th>
                <th>签名摘要 (SIGNATURE)</th>
              </tr>
            </thead>
            <tbody>
              ${state.auditLogs
                .map(
                  (log) => `
                <tr>
                  <td><span class="code-chip">${log.id}</span></td>
                  <td>${log.time.slice(11, 19)}</td>
                  <td>${log.user}</td>
                  <td>${log.action}</td>
                  <td><span class="code-chip">${JSON.stringify(log.before)}</span></td>
                  <td><span class="code-chip">${JSON.stringify(log.after)}</span></td>
                  <td><span class="code-chip">${log.sig}</span></td>
                </tr>
              `
                )
                .join("")}
            </tbody>
          </table>
        </div>
      </div>
    `;
  }

  function render() {
    const ws = document.getElementById("workspace");
    if (state.currentView === "overview") ws.innerHTML = renderOverview();
    else if (state.currentView === "connections") ws.innerHTML = renderConnections();
    else if (state.currentView === "modeling") ws.innerHTML = renderModeling();
    else if (state.currentView === "pipeline") ws.innerHTML = renderPipeline();
    else if (state.currentView === "uns") ws.innerHTML = renderUns();
    else if (state.currentView === "quality") ws.innerHTML = renderQuality();

    bindWorkspaceEvents();
    if (state.currentView === "connections" && state.connectionMode === "wiring") {
      if (typeof requestAnimationFrame === "function") {
        requestAnimationFrame(drawWiringLines);
      } else {
        drawWiringLines();
      }
    }
  }

  function drawWiringLines() {
    const shell = document.getElementById("wiring-shell");
    const svg = document.getElementById("wiring-svg");
    if (!shell || !svg || typeof svg.getBoundingClientRect !== "function") return;
    const sRect = svg.getBoundingClientRect();
    const activeThread = currentThread();
    const parts = [];

    Object.entries(state.portBindings).forEach(([pointId, ref]) => {
      if (!ref) return;
      const srcEl = shell.querySelector(`[data-src-asset="${ref.assetId}"][data-src-port="${ref.portId}"]`);
      const dstEl = shell.querySelector(`[data-dst-port="${pointId}"]`);
      if (!srcEl || !dstEl) return;

      const r1 = srcEl.getBoundingClientRect();
      const r2 = dstEl.getBoundingClientRect();
      const x1 = r1.left + r1.width / 2 - sRect.left;
      const y1 = r1.top + r1.height / 2 - sRect.top;
      const x2 = r2.left + r2.width / 2 - sRect.left;
      const y2 = r2.top + r2.height / 2 - sRect.top;
      const dx = Math.max(48, Math.abs(x2 - x1) * 0.48);
      const d = `M ${x1.toFixed(1)} ${y1.toFixed(1)} C ${(x1 + dx).toFixed(1)} ${y1.toFixed(1)}, ${(x2 - dx).toFixed(1)} ${y2.toFixed(1)}, ${x2.toFixed(1)} ${y2.toFixed(1)}`;
      const isActive = pointId === activeThread.pointId;
      const stroke = isActive ? "#0b5d73" : "#4a8fa3";
      const sw = isActive ? "3.2" : "2";
      parts.push(`<path d="${d}" fill="none" stroke="${stroke}" stroke-width="${sw}" stroke-linecap="round" />`);
      parts.push(`<path class="wire-hit" data-wire-point="${pointId}" d="${d}" fill="none" stroke="transparent" stroke-width="14"><title>点击断开 ${pointId} 连线</title></path>`);
    });

    parts.push(`<path id="wiring-preview-path" d="" fill="none" stroke="#2563eb" stroke-width="2.6" stroke-dasharray="6 4" />`);
    svg.innerHTML = parts.join("");

    svg.querySelectorAll("[data-wire-point]").forEach((p) => {
      p.addEventListener("click", () => {
        const pid = p.dataset.wirePoint;
        delete state.portBindings[pid];
        state.wiringFeedback = {
          type: "warn",
          msg: `已断开 ${pid} 的物理端口连线；当前逻辑点位处于悬空待接状态，可从左侧重新拖线或点选端口接入。`
        };
        updateChrome();
        render();
      });
    });
  }

  function openDrawer(title, subtitle, htmlContent) {
    document.getElementById("drawer-title").textContent = title;
    document.getElementById("drawer-subtitle").textContent = subtitle;
    document.getElementById("drawer-body").innerHTML = htmlContent;
    document.getElementById("detail-drawer").classList.add("open");
    document.getElementById("detail-drawer").setAttribute("aria-hidden", "false");
  }

  function closeDrawer() {
    document.getElementById("detail-drawer").classList.remove("open");
    document.getElementById("detail-drawer").setAttribute("aria-hidden", "true");
  }

  function triggerNetworkToggle() {
    state.networkOnline = !state.networkOnline;
    const nowStr = new Date().toTimeString().slice(0, 8);
    if (!state.networkOnline) {
      state.pipelineTraces.unshift({
        txId: `TX-8842${20 + state.cycleCount}`,
        eventId: `EVT-NET-OFF`,
        time: nowStr,
        sn: sc().workOrder.productSn,
        stage: "Stage 05 · 网络断开切换本地队列",
        latencyMs: 6,
        stopInfo: "QUEUED_OFFLINE: Store-and-Forward 接管中"
      });
    } else if (state.outboxQueue.length > 0) {
      const drained = state.outboxQueue.length;
      state.outboxQueue = [];
      state.pipelineTraces.unshift({
        txId: `TX-8842${30 + state.cycleCount}`,
        eventId: `EVT-SYNC-OK`,
        time: nowStr,
        sn: sc().workOrder.productSn,
        stage: "Stage 05 · 断网恢复补传完成",
        latencyMs: 64,
        stopInfo: `SYNCED_${drained}_RECORDS: 按幂等键顺序清零`
      });
      state.auditLogs.unshift({
        id: `AUD-2026-09${30 + state.cycleCount}`,
        time: `2026-12-16T${nowStr}+08:00`,
        user: "Outbox 恢复器（自动）",
        action: `网络恢复，补传本地缓存 ${drained} 笔记录（T01 幂等去重通过）`,
        before: { outboxPending: drained },
        after: { outboxPending: 0, duplicateWrites: 0 },
        sig: "sha256:6b21ef09...11d8a45e"
      });
    }
    updateChrome();
    render();
  }

  function simulateOneCycle() {
    state.cycleCount += 1;
    const s = sc();
    const nowStr = new Date().toTimeString().slice(0, 8);

    if (!state.networkOnline) {
      const seq = state.outboxQueue.length + 1;
      state.outboxQueue.push({
        seq,
        idempotencyKey: `ProcessParameterRecorded:REC-${state.cycleCount}`,
        topic: "demo/uns/factory-a/site-x/business/execution/ProcessParameterRecorded/v1",
        summary: `${s.workOrder.productSn} 新增离线采集 #${seq} (${s.torque.value} N·m)`,
        queuedAt: nowStr
      });
      state.pipelineTraces.unshift({
        txId: `TX-8843${state.cycleCount}`,
        eventId: `EVT-BUF-${state.cycleCount}`,
        time: nowStr,
        sn: s.workOrder.productSn,
        stage: "Stage 05 · 离线入队",
        latencyMs: 12,
        stopInfo: `QUEUED_OFFLINE: 本地缓存队列已增至 ${state.outboxQueue.length} 笔`
      });
    } else if (state.scenarioId === "unfrozen" && !state.ncrResolved) {
      state.pipelineTraces.unshift({
        txId: `TX-8843${state.cycleCount}`,
        eventId: `EVT-ERR-${state.cycleCount}`,
        time: nowStr,
        sn: s.workOrder.productSn,
        stage: "Stage 03 · 规则拦截",
        latencyMs: 11,
        stopInfo: "BLOCKED: 仍存在未冻结工艺 rev-5-draft 与超差扭矩"
      });
    } else if (state.scenarioId === "sim_leak") {
      state.pipelineTraces.unshift({
        txId: `TX-8843${state.cycleCount}`,
        eventId: `EVT-T06-${state.cycleCount}`,
        time: nowStr,
        sn: s.workOrder.productSn,
        stage: "Stage 03 · T06 阻断",
        latencyMs: 8,
        stopInfo: "REJECT_T06: 禁止 simulation 载荷发往 prod"
      });
    } else {
      state.pipelineTraces.unshift({
        txId: `TX-8843${state.cycleCount}`,
        eventId: `EVT-OK-${state.cycleCount}`,
        time: nowStr,
        sn: s.workOrder.productSn,
        stage: "Stage 05 · 已投递",
        latencyMs: 31,
        stopInfo: `NONE（采集 #${state.cycleCount} 已过门禁并同步 EMQX）`
      });
    }
    updateChrome();
    render();
  }

  function bindWorkspaceEvents() {
    document.querySelectorAll("[data-jump]").forEach((el) => {
      el.addEventListener("click", () => {
        state.currentView = el.dataset.jump;
        updateChrome();
        render();
      });
    });

    const bannerSyncBtn = document.getElementById("banner-sync-btn");
    if (bannerSyncBtn) bannerSyncBtn.addEventListener("click", triggerNetworkToggle);

    const pipeSyncBtn = document.getElementById("btn-sync-from-pipe");
    if (pipeSyncBtn) pipeSyncBtn.addEventListener("click", triggerNetworkToggle);

    const inspectWoBtn = document.getElementById("btn-inspect-wo");
    if (inspectWoBtn) {
      inspectWoBtn.addEventListener("click", () => {
        const s = sc();
        openDrawer(
          "当前工单冻结上下文（WorkOrder）",
          "所有引用必须采用 kind + id + revision，严禁使用 latest",
          `<pre class="json-box">${JSON.stringify(s.workOrder, null, 2)}</pre>`
        );
      });
    }

    document.querySelectorAll("[data-proto]").forEach((el) => {
      el.addEventListener("click", () => {
        state.connectionFilter = el.dataset.proto;
        render();
      });
    });

    document.querySelectorAll("[data-conn]").forEach((el) => {
      el.addEventListener("click", () => {
        state.selectedConnectionId = el.dataset.conn;
        const matched = DATA_THREADS.find((t) => t.connId === el.dataset.conn);
        if (matched) state.activeThreadId = matched.id;
        updateChrome();
        render();
      });
    });

    document.querySelectorAll("[data-goto-model]").forEach((el) => {
      el.addEventListener("click", () => {
        const ptId = el.dataset.pointId;
        const matched = DATA_THREADS.find((t) => t.pointId === ptId);
        if (matched) state.activeThreadId = matched.id;
        state.selectedModelId = el.dataset.gotoModel;
        state.currentView = "modeling";
        updateChrome();
        render();
      });
    });

    document.querySelectorAll("[data-goto-conn]").forEach((el) => {
      el.addEventListener("click", () => {
        const ptId = el.dataset.pointId;
        const matched = DATA_THREADS.find((t) => t.pointId === ptId);
        if (matched) state.activeThreadId = matched.id;
        state.selectedConnectionId = el.dataset.gotoConn;
        state.connectionFilter = "ALL";
        state.currentView = "connections";
        updateChrome();
        render();
      });
    });

    document.querySelectorAll("[data-hop-next]").forEach((el) => {
      el.addEventListener("click", () => {
        selectThread(state.activeThreadId, el.dataset.hopNext);
      });
    });

    document.querySelectorAll("[data-conn-mode]").forEach((el) => {
      el.addEventListener("click", () => {
        state.connectionMode = el.dataset.connMode;
        state.pickingPort = null;
        render();
      });
    });

    document.querySelectorAll("[data-wgroup]").forEach((el) => {
      el.addEventListener("click", () => {
        state.wiringAssetGroup = el.dataset.wgroup;
        state.pickingPort = null;
        render();
      });
    });

    const swapNutBtn = document.getElementById("btn-swap-nutrunner");
    if (swapNutBtn) {
      swapNutBtn.addEventListener("click", () => {
        state.nutrunnerSwapped = !state.nutrunnerSwapped;
        const devLabel = state.nutrunnerSwapped ? "2 号备机拧紧控制器 (ns=4;s=BackupUnit)" : "1 号伺服拧紧控制器 (ns=2;s=Ch1)";
        state.wiringFeedback = {
          type: "ok",
          msg: `已模拟热更换拧紧资产为「${devLabel}」，逻辑空间 role-tightening-03 标准点位与下游 UNS 路径保持不变。`
        };
        updateChrome();
        render();
      });
    }

    const clearWMsgBtn = document.getElementById("btn-clear-wiring-msg");
    if (clearWMsgBtn) {
      clearWMsgBtn.addEventListener("click", () => {
        state.wiringFeedback = null;
        render();
      });
    }

    document.querySelectorAll("[data-unbind-point]").forEach((el) => {
      el.addEventListener("click", (e) => {
        e.stopPropagation();
        const pid = el.dataset.unbindPoint;
        delete state.portBindings[pid];
        state.wiringFeedback = {
          type: "warn",
          msg: `已解除 ${pid} 的端口绑定；当前处于悬空待接状态，可从左侧重新拖拉端口连线接入。`
        };
        updateChrome();
        render();
      });
    });

    // 端口拖拽与点击连线交互
    document.querySelectorAll("[data-src-port]").forEach((dot) => {
      dot.addEventListener("mousedown", (e) => {
        e.preventDefault();
        const assetId = dot.dataset.srcAsset;
        const portId = dot.dataset.srcPort;
        const assets = getPhysicalAssets();
        const asset = assets.find((a) => a.id === assetId);
        const port = asset ? asset.ports.find((p) => p.portId === portId) : null;
        if (!port) return;
        if (port.locked) {
          attemptPortBinding(assetId, portId, LOGICAL_PORTS[0].pointId);
          return;
        }
        const shell = document.getElementById("wiring-shell");
        const svg = document.getElementById("wiring-svg");
        if (!shell || !svg || typeof svg.getBoundingClientRect !== "function") return;
        const sRect = svg.getBoundingClientRect();
        const dRect = dot.getBoundingClientRect();
        const x1 = dRect.left + dRect.width / 2 - sRect.left;
        const y1 = dRect.top + dRect.height / 2 - sRect.top;
        const startX = e.clientX;
        const startY = e.clientY;
        let moved = false;

        const onMove = (mv) => {
          if (Math.hypot(mv.clientX - startX, mv.clientY - startY) > 5) moved = true;
          if (!moved) return;
          const prev = document.getElementById("wiring-preview-path");
          if (!prev) return;
          const curSvg = document.getElementById("wiring-svg");
          if (!curSvg) return;
          const sr = curSvg.getBoundingClientRect();
          const x2 = mv.clientX - sr.left;
          const y2 = mv.clientY - sr.top;
          const dx = Math.max(40, Math.abs(x2 - x1) * 0.45);
          prev.setAttribute("d", `M ${x1.toFixed(1)} ${y1.toFixed(1)} C ${(x1 + dx).toFixed(1)} ${y1.toFixed(1)}, ${(x2 - dx).toFixed(1)} ${y2.toFixed(1)}, ${x2.toFixed(1)} ${y2.toFixed(1)}`);
        };

        const onUp = (up) => {
          document.removeEventListener("mousemove", onMove);
          document.removeEventListener("mouseup", onUp);
          const prev = document.getElementById("wiring-preview-path");
          if (prev) prev.setAttribute("d", "");

          if (moved && typeof document.elementFromPoint === "function") {
            const hit = document.elementFromPoint(up.clientX, up.clientY);
            const targetEl = hit ? hit.closest("[data-dst-port], [data-dst-row]") : null;
            if (targetEl) {
              const targetPointId = targetEl.dataset.dstPort || targetEl.dataset.dstRow;
              attemptPortBinding(assetId, portId, targetPointId);
              return;
            }
          } else {
            const same = state.pickingPort && state.pickingPort.assetId === assetId && state.pickingPort.portId === portId;
            state.pickingPort = same ? null : { assetId, portId };
            render();
          }
        };

        document.addEventListener("mousemove", onMove);
        document.addEventListener("mouseup", onUp);
      });
    });

    document.querySelectorAll("[data-dst-port]").forEach((dstDot) => {
      dstDot.addEventListener("click", (e) => {
        e.stopPropagation();
        if (!state.pickingPort) return;
        attemptPortBinding(state.pickingPort.assetId, state.pickingPort.portId, dstDot.dataset.dstPort);
      });
    });

    document.querySelectorAll("[data-dst-row]").forEach((dstRow) => {
      dstRow.addEventListener("click", (e) => {
        if (e.target.closest("button")) return;
        if (!state.pickingPort) return;
        attemptPortBinding(state.pickingPort.assetId, state.pickingPort.portId, dstRow.dataset.dstRow);
      });
    });

    const toggleT09Btn = document.getElementById("btn-toggle-t09");
    if (toggleT09Btn) {
      toggleT09Btn.addEventListener("click", () => {
        state.unregisteredPointInjected = !state.unregisteredPointInjected;
        state.selectedConnectionId = "conn-tightening";
        render();
      });
    }

    const importCsvBtn = document.getElementById("btn-import-csv-demo");
    if (importCsvBtn) {
      importCsvBtn.addEventListener("click", () => {
        openDrawer(
          "受控点表与工单导入样例（CSV / Excel 模板）",
          "允许企业在没有直连 PLM/MES 的起步期，用受控导入表跑通当站防错",
          `<p style="font-size:13px; color:var(--text-secondary);">以下展示标准点位绑定 CSV 模板字段（所有导入记录必须显式带 <span class="code-chip">pointId + revision</span> 与 <span class="code-chip">dataOrigin</span>）：</p>
           <pre class="json-box">connectionId,rawAddress,pointId,revision,unit,assetId,dataOrigin
conn-tightening,ns=2;s=Ch1.FinalTorque,pt.tighten.torque_peak,v1.2,N·m,asset-nutrunner-01,synthetic_demo
conn-tightening,ns=2;s=Ch1.FinalAngle,pt.tighten.angle_deg,v1.1,deg,asset-nutrunner-01,synthetic_demo
conn-env,ns=3;s=Env.TempC,pt.env.temperature_c,v1.0,°C,asset-env-03,synthetic_demo</pre>`
        );
      });
    }

    document.querySelectorAll("[data-model]").forEach((el) => {
      el.addEventListener("click", () => {
        state.selectedModelId = el.dataset.model;
        const matched = DATA_THREADS.find((t) => t.modelId === el.dataset.model);
        if (matched && matched.modelId !== currentThread().modelId) {
          state.activeThreadId = matched.id;
          updateChrome();
        }
        render();
      });
    });

    const toggleValuesBtn = document.getElementById("btn-toggle-values");
    if (toggleValuesBtn) {
      toggleValuesBtn.addEventListener("click", () => {
        state.modelingShowValues = !state.modelingShowValues;
        render();
      });
    }

    const gitExportBtn = document.getElementById("btn-view-git-export");
    if (gitExportBtn) {
      gitExportBtn.addEventListener("click", () => {
        const cfg = {
          siteId: "site-x",
          environment: "demo",
          configVersion: "0.1.0",
          connections: CONNECTIONS.map((c) => ({ id: c.id, protocol: c.protocol, endpoint: c.endpoint })),
          boundRoles: [{ roleId: "role-tightening-03", physicalAsset: "asset-nutrunner-01", validFrom: "2026-12-01" }],
          ruleEngine: "core/uns_rules + cdm_gates (single source of truth)"
        };
        openDrawer(
          "单一声明式现场配置（config.json · Git 管控）",
          "换站点/换产线只改配置包并提交 Git 审计，不修改核心规则代码",
          `<pre class="json-box">${JSON.stringify(cfg, null, 2)}</pre>`
        );
      });
    }

    document.querySelectorAll("[data-pipe]").forEach((el) => {
      el.addEventListener("click", () => {
        state.selectedPipeStage = Number(el.dataset.pipe);
        render();
      });
    });

    document.querySelectorAll("[data-uns]").forEach((el) => {
      el.addEventListener("click", () => {
        state.selectedUnsTopicId = el.dataset.uns;
        const matched = DATA_THREADS.find((t) => t.unsTopicId === el.dataset.uns || t.secondaryUnsTopicId === el.dataset.uns);
        if (matched && currentThread().unsTopicId !== el.dataset.uns && currentThread().secondaryUnsTopicId !== el.dataset.uns) {
          state.activeThreadId = matched.id;
          updateChrome();
        }
        render();
      });
    });

    document.querySelectorAll("[data-uns-view]").forEach((el) => {
      el.addEventListener("click", () => {
        state.unsPayloadView = el.dataset.unsView;
        render();
      });
    });

    const resolveNcrBtn = document.getElementById("btn-resolve-ncr");
    if (resolveNcrBtn) {
      resolveNcrBtn.addEventListener("click", () => {
        state.ncrResolved = true;
        const nowStr = new Date().toTimeString().slice(0, 8);
        state.auditLogs.unshift({
          id: "AUD-2026-0925",
          time: `2026-12-16T${nowStr}+08:00`,
          user: "质量授权官（王工）",
          action: "批准工艺 rev-5 冻结并完成返工复检（18.3 N·m PASS），关闭 NCR-20261216-019",
          before: { qualityGate: "BLOCKED", bopRevision: "rev-5-draft", torque: "21.9 N·m" },
          after: { qualityGate: "PASS", bopRevision: "rev-5", torque: "18.3 N·m" },
          sig: "sha256:a7c45901...8e21bc90"
        });
        state.pipelineTraces.unshift({
          txId: "TX-884299",
          eventId: "EVT-0043-RECHECK",
          time: nowStr,
          sn: sc().workOrder.productSn,
          stage: "Stage 05 · 复检放行完成",
          latencyMs: 29,
          stopInfo: "NONE（异常已闭环并冻结 rev-5）"
        });
        updateChrome();
        render();
      });
    }

    const printBtn = document.getElementById("btn-print-pkg");
    if (printBtn) {
      printBtn.addEventListener("click", () => window.print());
    }

    const dlBtn = document.getElementById("btn-download-pkg");
    if (dlBtn) {
      dlBtn.addEventListener("click", () => {
        const s = sc();
        const data = {
          packageType: "SingleUnitQualityPackage",
          dataOrigin: s.workOrder.dataOrigin,
          productSn: s.workOrder.productSn,
          workOrder: s.workOrder,
          torqueNm: state.scenarioId === "unfrozen" && state.ncrResolved ? 18.3 : s.torque.value,
          leakPaM3s: s.leak.value,
          temperatureC: s.temp.value,
          auditLogs: state.auditLogs.slice(0, 3)
        };
        const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json;charset=utf-8" });
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        a.download = `${s.workOrder.productSn}-quality-package.json`;
        a.click();
        URL.revokeObjectURL(url);
      });
    }
  }

  // 全局事件绑定
  document.querySelectorAll(".nav-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.currentView = btn.dataset.view;
      updateChrome();
      render();
    });
  });

  document.querySelectorAll(".scenario-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      applyScenario(btn.dataset.scenario);
    });
  });

  document.getElementById("btn-toggle-network").addEventListener("click", triggerNetworkToggle);
  document.getElementById("btn-simulate-cycle").addEventListener("click", simulateOneCycle);
  document.getElementById("btn-close-drawer").addEventListener("click", closeDrawer);
  document.getElementById("detail-drawer").addEventListener("click", (e) => {
    if (e.target.id === "detail-drawer") closeDrawer();
  });

  document.getElementById("btn-open-config").addEventListener("click", () => {
    openDrawer(
      "本工作台的功能取舍与 CDM_UNS 治理红线",
      "演示原型刻意保留与砍掉的能力对照说明",
      `<div class="governance-note" style="margin-bottom:12px;">
        <strong>一、保留并产品化的 4 类核心操作：</strong>
        <ul style="margin:6px 0 0 18px; padding:0;">
          <li>连接与点位浏览（收敛为 OPC UA / MQTT / SQL / REST / 受控 Excel）</li>
          <li>模型模板实例化与实时 JSON 预览（锁定 kind+id+revision）</li>
          <li>确定性 5 步流水与 Outbox / 断网 Store-and-Forward 监控</li>
          <li>UNS 实时树查看 + 质量门阻断处置与单件质量包一键导出</li>
        </ul>
      </div>
      <div class="governance-note" style="border-left-color:#b42318;">
        <strong>二、刻意砍掉、不交给现场随意操作的部分：</strong>
        <ul style="margin:6px 0 0 18px; padding:0;">
          <li>禁止在线写自定义 JS/JSONata 转换脚本篡改口径</li>
          <li>禁止在运行台自由增删标准模型字段或使用 latest 动态别名</li>
          <li>禁止自由拖拽改动 UNS Topic 规范路径（强制 {environment} 前置隔离）</li>
          <li>禁止仿真(simulation)或演练(synthetic_demo)数据写入生产基线(T06)</li>
        </ul>
      </div>`
    );
  });

  if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
    window.addEventListener("resize", () => {
      if (state.currentView === "connections" && state.connectionMode === "wiring") {
        drawWiringLines();
      }
    });
  }

  // 初始渲染
  applyScenario("normal");
})();
