"""上游标准与门禁治理目录（面向业务可读视图与两层门禁）。

本模块属于控制面/展示映射层，不修改 core/ 与 profiles/ 中的冻结契约，只负责将
机器可读 JSON Schema、规范关系白名单与站点策略参数翻译为业务人员可理解的中文视图。
"""

from __future__ import annotations

from typing import Any

from core.errors import E_CONFIG_INVALID
from core.report import ValidationReport

STANDARD_PACKAGE_META: dict[str, Any] = {
    "packageName": "复杂离散制造统一数据与空间标准包",
    "packageVersion": "CDM v0.3.0",
    "unsTopicVersion": "UNS Topic v0.3",
    "status": "标准基线已冻结（试点业务待签字确权）",
    "upstreamOwner": "数据架构师 + 工艺 / 质量 / 生产数据负责人",
    "downstreamConsumer": "各工厂 OT 运维与现场控制面（只消费不改单据栏目）",
    "releaseFlow": [
        {"step": 1, "title": "起草标准修订", "desc": "在上游标准库提案增删业务栏目或新专题包字段"},
        {"step": 2, "title": "多方影响评估", "desc": "通过关系图谱核查下游工位、看板与追溯包受影响范围"},
        {"step": 3, "title": "四方会签批准", "desc": "工艺、生产、质量、设备负责人确认后冻结版本号"},
        {"step": 4, "title": "下发工厂升级", "desc": "全量离线契约门禁通过后打包发布至各工厂控制面"},
    ],
}

DOMAIN_ORDER = ["工程定义", "生产工单", "现场执行", "质量追溯"]

DOMAIN_LABEL_MAP: dict[str, str] = {
    "工程定义域": "工程定义",
    "生产计划与工单域": "生产工单",
    "执行与采集域": "现场执行",
    "质量与追溯域": "质量追溯",
}

FIELD_ZH_DOCS: dict[str, tuple[str, str]] = {
    "kind": ("对象类型", "CDM 规范对象标识"),
    "id": ("对象唯一标识", "全生命周期不可变主键"),
    "revision": ("规范修订号", "采用 rev-xxx 递增，旧版本严禁覆盖新版本"),
    "externalVersion": ("外部系统版本号", "PLM/ERP 原系统版本，独立保存不混同 revision"),
    "dataOrigin": ("数据来源标记", "区分生产、仿真与模拟演示，严禁跨环境冒充"),
    "authorityStatus": ("确权状态", "标记候选待确权、现场已核验或生产已批准"),
    "temporalGroup": ("时态分组", "区分计划态、运行实时态与历史归档态"),
    "sourceSystem": ("来源权威系统", "写入该单据的权威业务或边缘系统"),
    "sourceRecordId": ("源端单据号", "用于幂等去重与跨系统追溯对账"),
    "occurredAt": ("业务/采集发生时间", "设备端或业务端真实发生时刻（RFC3339）"),
    "receivedAt": ("边缘网关接收时间", "采集节点收到时刻，用于计算时钟偏差"),
    "recordedAt": ("账本入账时间", "统一账本最终事务落盘时刻"),
    "standardMapping": ("标准对照映射", "关联 ISA-95 / ISA-88 标准实体"),
    "roleCode": ("制造角色编码", "稳定工位角色编号，不随物理设备更换改变"),
    "displayName": ("中文名称", "界面与报表展示用可读名称"),
    "hierarchyScope": ("工厂层级位置", "企业/厂区/车间/产线/工位五级位置"),
    "assetSerialNumber": ("设备出厂序列号", "物理设备资产台账编号"),
    "assetClass": ("设备类别", "限制测点兼容性，禁止跨类误连"),
    "calibrationStatus": ("计量校准状态", "超期或未校准设备可用于防错预警"),
    "pointName": ("测点中文名称", "标准测点业务名称"),
    "dataType": ("数据类型", "数值/布尔/枚举，决定边缘过滤方式"),
    "engineeringUnit": ("工程单位", "如 N·m、deg、Pa·m3/s，全链路强制一致"),
    "dataClass": ("运行数据分类", "区分数值 metric、状态 state、告警 alarm 等"),
    "allowedRoles": ("允许绑定的工位角色", "限制测点只能绑定到授权工位"),
    "pointId": ("标准测点标识", "对齐统一数据字典的标准测点 ID"),
    "assetId": ("物理资产标识", "指向实际采集数据的物理设备"),
    "roleId": ("工位角色标识", "指向稳定的制造角色"),
    "protocol": ("采集通信协议", "OPC_UA / MQTT / MODBUS_TCP / REST / SIMULATOR"),
    "protocolAddress": ("设备协议地址", "如 OPC UA NodeId，仅保存在现场映射层"),
    "bopCode": ("工艺路线编码", "BOP 标准工艺路线号"),
    "productCode": ("产品图号/型号", "适用的产品物料编码"),
    "effectiveFrom": ("生效日期", "工艺路线启用生效时间"),
    "operationSequence": ("工序序号", "工艺路线中的执行先后顺序"),
    "operationName": ("工序名称", "如总装拧紧与氦质谱检漏"),
    "roleRef": ("所属工位角色引用", "绑定执行该工序的标准制造角色"),
    "standardRef": ("引用工艺标准", "带版本号指向受控工艺参数规范"),
    "workPointCode": ("作业工步编码", "对应单颗螺栓或密封口作业点"),
    "targetValue": ("目标工艺值", "工艺规范名义目标值"),
    "lowerLimit": ("合格下限", "允许通过的最小工艺阈值"),
    "upperLimit": ("合格上限", "允许通过的最大工艺阈值"),
    "workOrderCode": ("生产工单号", "ERP/MES 下达的作业工单编号"),
    "orderStatus": ("工单状态", "下达、执行中、完工或关闭"),
    "adoptedBopRouteRef": ("冻结采用工艺路线", "工单下达时锁定的 BOP 版本，后续改路线不影响此单"),
    "frozenToleranceSpecs": ("冻结公差清单", "从工单固化到本工位的防错上下限列表"),
    "productSn": ("产品序列号（实物码）", "单台套产品的唯一实物追踪码"),
    "lotCode": ("物料批次号", "关键件或耗材的入厂批次号"),
    "materialCode": ("物料编码", "关键物料图号"),
    "workOrderRef": ("所属工单引用", "关联对应的生产工单"),
    "productSnRef": ("产品序列号引用", "关联对应的单件产品"),
    "executionStatus": ("工序执行状态", "记录执行开始、暂停与完工状态"),
    "executionRef": ("工序执行实例引用", "关联本条数据属于哪一次现场作业"),
    "physicalAssetRef": ("实采物理资产引用", "准确记录当时是主枪还是备枪打出的数据"),
    "measuredValue": ("实测数值", "从设备采集并经标准校验后的实测结果"),
    "resultCode": ("公差判定结论", "PASS 合格或 FAIL 超差"),
    "timeQualityStatus": ("时间质量标记", "正常 OK 或超偏 CLOCK_SKEW_EXCEEDED"),
    "ncrNumber": ("不合格品单号", "异常处置单唯一编号"),
    "ncrStatus": ("异常单状态", "CREATED 新建待办 / DISPOSED / CLOSED 闭环"),
    "defectSummary": ("异常摘要描述", "自动记录超差测点、实测值与超限幅度"),
    "disposition": ("质量处置结论", "返工复检、让步接收或报废隔离"),
    "triggeringRecordRef": ("触发源实测记录", "指出是哪条超差测量触发了该异常单"),
    "gateCode": ("质量门编号", "工序或出厂放行关卡标识"),
    "releaseDecision": ("放行结论", "RELEASED 允许放行 / BLOCKED 拦截"),
    "approverId": ("签核批准人", "具备质量放行权限的签字人"),
    "parentProductSnRef": ("主产品序列号", "单件实装总成产品"),
    "consumedLotRef": ("装入物料批次", "实际消耗并绑定到该单件的批次"),
    "qualityGateRef": ("放行质量门引用", "只有通过质量门才可固化实装谱系"),
    "consumedMaterialLots": ("实装物料批次清单", "实际装入该产品的关键件批次集合"),
    "parameterRecordRefs": ("关联实测记录清单", "构成单件质量证据的过程实测引用列表"),
    "qualityGateRefs": ("关联质量门签核清单", "放行该单件实装谱系的质量门签核列表"),
    "operations": ("包含工序清单", "工艺路线按顺序包含的标准工序引用列表"),
    "routeCode": ("工艺路线编号", "工艺路线唯一业务编号"),
    "deadband": ("边缘死区滤波阈值", "数值变化小于该阈值时在边缘侧过滤去重"),
    "rangeMax": ("测点量程上限", "传感器或设备允许采集的物理量程最大值"),
    "rangeMin": ("测点量程下限", "传感器或设备允许采集的物理量程最小值"),
    "inspectionResult": ("检验结论", "专检或复检判定（PASS / FAIL）"),
    "inspectionType": ("检验类型", "区分首检、巡检、终检或复检"),
    "inspectorId": ("检验员账号", "出具质量检验结论的质量人员标识"),
    "summaryNote": ("处置/检验说明", "现场检验或不合格品处置的文字记录"),
    "capabilityTags": ("工位能力标签", "描述该工位具备的拧紧、检漏等工艺能力"),
    "lotNumber": ("物料批次号", "来料或领料唯一批次追踪号"),
    "lotStatus": ("物料批次状态", "当前批次可用、待检隔离或已消耗状态"),
    "quantity": ("批次数量", "该批次物料当前计量数量"),
    "supplierCode": ("供应商编码", "关键物料供应厂商识别编码"),
    "unitOfMeasure": ("计量单位", "物料数量或长度重量的标准单位"),
    "severity": ("异常严重等级", "标识一般偏差或关键安全/质量项阻断"),
    "triggerRef": ("触发源对象引用", "触发本次不合格单的具体超差记录"),
    "operationCode": ("工序编码", "标准化作业工序编号"),
    "requiredRoleCapabilities": ("所需工位能力", "执行本工序要求工位具备的能力标签"),
    "standardRefs": ("关联工艺标准清单", "本工序引用的全部受控工艺标准"),
    "workPointTemplates": ("工步作业点模板", "该工序下需采集的螺栓或检漏作业点列表"),
    "executionCode": ("工序执行编号", "现场单次开工执行流水号"),
    "executionState": ("工序执行状态", "记录开始、挂起、异常中断或完工状态"),
    "operationDefRef": ("采用标准工序引用", "指向冻结采用的工艺标准工序版本"),
    "calibrationValidUntil": ("计量校准有效期至", "物理设备计量检定证书到期时间"),
    "manufacturer": ("设备制造厂商", "物理资产生产厂家名称"),
    "modelName": ("设备型号", "物理设备出厂规格型号"),
    "assetRef": ("关联物理资产引用", "带版本号指向物理设备台账"),
    "offset": ("零点偏移量", "工程换算时的线性零点补偿值"),
    "pointRef": ("关联标准测点引用", "带版本号指向标准测点定义"),
    "scaleFactor": ("比例换算系数", "原始采集值转为标准工程单位的倍率"),
    "validFrom": ("生效开始时间", "映射或挂接关系启用的起始时刻"),
    "validTo": ("生效结束时间", "映射或挂接关系失效的截止时刻"),
    "clockSkewMs": ("时钟偏差（毫秒）", "发生时间与网关接收时间差的绝对毫秒数"),
    "iotdbPointer": ("时序库历史指针", "指向 Apache IoTDB 对应设备与测点时间序列"),
    "materialLotRef": ("关联物料批次引用", "本次紧固或装配消耗的关键物料批次"),
    "applicableCapabilities": ("适用工艺能力", "该标准适用的制造工位能力分类"),
    "parameterName": ("工艺参数名称", "标准控制的物理工艺参数中文名称"),
    "carrierType": ("载具/托盘类型", "产品在产线流转所用的工装夹具类型"),
    "lifecycleState": ("单件生命周期状态", "跟踪产品在制、隔离、放行与交付状态"),
    "closedNcrRefs": ("已闭环异常单清单", "放行前核验已处置关闭的全部 NCR 引用"),
    "decision": ("质量门放行裁决", "RELEASED 批准放行或 HOLD_BLOCKED 拦截暂扣"),
    "evidenceRefs": ("质量证据引用清单", "支撑质量门签核的实测与检验记录集合"),
    "adoptedOperationRef": ("冻结采用工序引用", "工单下达时固化的对应工序定义版本"),
    "adoptedProcessStandards": ("冻结采用工艺标准", "工单下达时固化的受控工艺参数标准集合"),
    "assignedRoleId": ("指派制造工位角色", "本工单默认派工的逻辑制造工位"),
    "targetQuantity": ("工单计划产量", "本批生产工单要求完成的产品台套数"),
    "productSnId": ("关联单件标识", "该工单当前关联的单件产品唯一标识"),
    "productSn": ("关联单件实物码", "该工单当前关联的单件产品实物序列码"),
    "sourceVersion": ("来源版本号", "上游业务系统写入该单据时的来源版本标识，用于核对版本是否过期"),
    "receivedBy": ("接单确认人", "确认接收并接管该工单的现场责任人或岗位标识"),
    "formedByAction": ("形成动作来源", "记录该单据由哪一项受控业务动作自动形成，用于追溯动作链路"),
    "externalConfirmation": ("外部确认记录", "记录外部系统对该业务动作的确认单号、确认系统、确认结果与对应来源版本"),
    "isa88Level": ("设备层级标签", "设备在工艺单元、单元、设备模块、控制模块中的层级位置"),
    "parentAssetRef": ("上级设备引用", "指向所属上级物理设备的带版本号身份引用"),
    "phases": ("有序工步清单", "工序定义内按顺序执行的工步步骤列表"),
    "phaseExecutions": ("工步执行明细", "现场单次工序执行中各工步的开工、完工与结果记录"),
}

OBJECT_CATALOG: dict[str, dict[str, Any]] = {
    "ManufacturingRole": {
        "displayName": "制造工位角色",
        "domainLabel": "工程定义",
        "businessSummary": "定义稳定的逻辑工位（如“3号拧紧与检漏工位”），让上层看板与主题路径不随物理换枪而改名。",
        "authoritySource": "工厂工艺规划 / 主数据台账",
        "relatedTopics": [".../role-tightening-03/metadata/v1", ".../role-tightening-03/state/v1"],
        "sampleRecord": {"id": "role-tightening-03", "roleCode": "role-tightening-03", "displayName": "总装拧紧与氦检漏工位"},
        "businessSampleRows": [
            {"label": "工位角色名称", "value": "总装拧紧与氦检漏工位"},
            {"label": "所属层级范围", "value": "卫星总装一车间 · 推进面板装配线"},
            {"label": "当前主用设备", "value": "7号电动拧紧枪、2号氦质谱检漏仪"},
        ],
    },
    "PhysicalAsset": {
        "displayName": "物理设备资产",
        "domainLabel": "工程定义",
        "businessSummary": "登记真实拧紧枪、氦检漏仪台账及计量校准状态，作为现场主备切换与协议连接的载体。",
        "authoritySource": "设备台账（EAM）",
        "relatedTopics": [".../role-tightening-03/metadata/v1"],
        "sampleRecord": {"id": "asset-nutrunner-07", "assetSerialNumber": "SN-NUT-2026-07", "assetClass": "ElectricNutrunner", "calibrationStatus": "VALID"},
        "businessSampleRows": [
            {"label": "设备出厂编号", "value": "2026款电动拧紧枪-07号"},
            {"label": "设备类别", "value": "电动拧紧枪"},
            {"label": "计量校准状态", "value": "校准有效"},
            {"label": "当前挂接工位", "value": "总装拧紧与氦检漏工位（主用）"},
        ],
    },
    "DataPointDefinition": {
        "displayName": "标准测点定义",
        "domainLabel": "工程定义",
        "businessSummary": "统一规定全企业测点叫什么、用什么单位（如峰值扭矩固定为 N·m），屏蔽各品牌设备命名差异。",
        "authoritySource": "企业数据标准库",
        "relatedTopics": [".../role-tightening-03/metric/v1"],
        "sampleRecord": {"id": "pt-torque-nm", "pointName": "拧紧峰值扭矩", "engineeringUnit": "N·m", "dataClass": "metric"},
        "businessSampleRows": [
            {"label": "标准测点名称", "value": "拧紧峰值扭矩"},
            {"label": "计量单位", "value": "牛·米（N·m）"},
            {"label": "数据种类", "value": "过程测量指标"},
            {"label": "适用工位", "value": "总装拧紧与氦检漏工位"},
        ],
    },
    "PointBinding": {
        "displayName": "设备端口映射",
        "domainLabel": "工程定义",
        "businessSummary": "把物理设备上的采集端口绑定到标准测点与逻辑工位，隔离底层设备地址变化。",
        "authoritySource": "现场控制面受控配置",
        "relatedTopics": [".../role-tightening-03/metric/v1"],
        "sampleRecord": {"id": "pb-test-torque-07", "pointId": "pt-torque-nm", "assetId": "asset-nutrunner-07", "protocol": "OPC_UA"},
        "businessSampleRows": [
            {"label": "绑定标准测点", "value": "拧紧峰值扭矩"},
            {"label": "来源设备", "value": "7号电动拧紧枪"},
            {"label": "采集通道方式", "value": "工业标准总线协议"},
            {"label": "生效状态", "value": "已发布生效"},
        ],
    },
    "BOPRoute": {
        "displayName": "工艺路线",
        "domainLabel": "工程定义",
        "businessSummary": "描述产品从装配到检测的标准工序顺序，按修订版本冻结受控。",
        "authoritySource": "工艺管理系统",
        "relatedTopics": [".../EngineeringBaselineApproved/v1"],
        "sampleRecord": {"id": "bop-sat-panel-01", "revision": "rev-002", "bopCode": "BOP-SAT-01", "productCode": "PROD-THRUSTER-X"},
        "businessSampleRows": [
            {"label": "工艺路线名称", "value": "推进面板总装与检漏路线"},
            {"label": "适用产品型号", "value": "X型推力器面板"},
            {"label": "受控版本号", "value": "第2版（已冻结批准）"},
            {"label": "包含主要工序", "value": "法兰螺栓拧紧 → 氦质谱密封检漏"},
        ],
    },
    "OperationDefinition": {
        "displayName": "标准工序定义",
        "domainLabel": "工程定义",
        "businessSummary": "定义单道工序要在哪个工位执行、需要遵循哪几项工艺标准。",
        "authoritySource": "工艺管理系统",
        "relatedTopics": [".../EngineeringBaselineApproved/v1"],
        "sampleRecord": {"id": "op-def-tighten-03", "operationSequence": 30, "operationName": "法兰拧紧与氦检漏"},
        "businessSampleRows": [
            {"label": "工序号", "value": "第30道工序"},
            {"label": "工序名称", "value": "法兰拧紧与氦检漏"},
            {"label": "要求工位能力", "value": "具备精密扭矩拧紧与真空检漏能力"},
        ],
    },
    "ProcessStandard": {
        "displayName": "工艺参数标准",
        "domainLabel": "工程定义",
        "businessSummary": "规定标准作业点的目标值与合格上下限，是现场防错判定是否超差的唯一工艺尺子。",
        "authoritySource": "工艺部门受控规范",
        "relatedTopics": [".../EngineeringBaselineApproved/v1"],
        "sampleRecord": {"id": "std-torque-32nm", "pointId": "pt-torque-nm", "targetValue": 32.0, "lowerLimit": 30.5, "upperLimit": 33.5},
        "businessSampleRows": [
            {"label": "参数名称", "value": "法兰螺栓拧紧峰值扭矩"},
            {"label": "工艺目标值", "value": "32.0 牛·米"},
            {"label": "合格区间", "value": "30.5 ~ 33.5 牛·米"},
        ],
    },
    "WorkOrder": {
        "displayName": "生产工单",
        "domainLabel": "生产工单",
        "businessSummary": "在工单下达时刻把当时批准的工艺路线和公差冻结下来，确保产线按正确版本干活。",
        "authoritySource": "生产执行系统 / 受控工单导入",
        "relatedTopics": [".../business/production/WorkOrderReleased/v1"],
        "sampleRecord": {"id": "wo-202612-001", "workOrderCode": "WO-202612-001", "orderStatus": "RELEASED"},
        "businessSampleRows": [
            {"label": "生产工单号", "value": "WO-202612-001"},
            {"label": "产品型号", "value": "X型推力器面板"},
            {"label": "计划产量", "value": "1 台套"},
            {"label": "工单状态", "value": "已下达（已锁定第2版工艺路线与公差）"},
        ],
    },
    "ProductSN": {
        "displayName": "单件产品序列号",
        "domainLabel": "生产工单",
        "businessSummary": "为每台套高价值产品建独立身份证，贯穿所有实测、异常处置与出厂质量包。",
        "authoritySource": "生产执行系统主数据",
        "relatedTopics": [".../business/production/WorkOrderReleased/v1"],
        "sampleRecord": {"id": "sn-thruster-0009", "productSn": "SN-THRUSTER-0009", "productCode": "PROD-THRUSTER-X"},
        "businessSampleRows": [
            {"label": "产品序列号", "value": "SN-THRUSTER-0009"},
            {"label": "所属产品型号", "value": "X型推力器面板"},
            {"label": "当前在制状态", "value": "总装检测中"},
        ],
    },
    "MaterialLot": {
        "displayName": "物料批次",
        "domainLabel": "生产工单",
        "businessSummary": "记录装机紧固件与关键组件批次号，支撑后续单件实装谱系追溯。",
        "authoritySource": "仓储与物料台账",
        "relatedTopics": [".../business/quality/QualityGateReleased/v1"],
        "sampleRecord": {"id": "lot-bolt-202612", "lotCode": "LOT-M8-202612A", "materialCode": "MAT-FLANGE-BOLT"},
        "businessSampleRows": [
            {"label": "来料批次号", "value": "LOT-M8-202612A"},
            {"label": "物料名称", "value": "M8高强度法兰紧固螺栓"},
            {"label": "检验放行状态", "value": "来料检验合格，允许领用装机"},
        ],
    },
    "OperationExecution": {
        "displayName": "工序现场执行记录",
        "domainLabel": "现场执行",
        "businessSummary": "记录某台产品何时在哪个工位按哪张工单开工、完工，串起单次现场过程测量。",
        "authoritySource": "现场防错采集管道",
        "relatedTopics": [".../business/execution/ProcessParameterRecorded/v1"],
        "sampleRecord": {"id": "exec-001", "executionStatus": "IN_PROGRESS", "roleRef": "role-tightening-03"},
        "businessSampleRows": [
            {"label": "执行单件", "value": "SN-THRUSTER-0009"},
            {"label": "作业工位", "value": "总装拧紧与氦检漏工位"},
            {"label": "当前作业进度", "value": "现场作业进行中"},
        ],
    },
    "ProcessParameterRecord": {
        "displayName": "过程参数实测记录",
        "domainLabel": "现场执行",
        "businessSummary": "核心执行单据：绑定工单公差、实物序列号、实采设备（主或备枪）、实测值与合格判定。",
        "authoritySource": "现场防错采集管道",
        "relatedTopics": [".../business/execution/ProcessParameterRecorded/v1"],
        "sampleRecord": {"id": "rec-001", "pointId": "pt-torque-nm", "measuredValue": 32.15, "resultCode": "PASS"},
        "businessSampleRows": [
            {"label": "采集测点", "value": "拧紧峰值扭矩"},
            {"label": "实测数值", "value": "32.15 牛·米"},
            {"label": "公差判定", "value": "合格（处于 30.5 ~ 33.5 牛·米范围内）"},
            {"label": "采集设备", "value": "7号电动拧紧枪"},
        ],
    },
    "InspectionRecord": {
        "displayName": "质量检验记录",
        "domainLabel": "质量追溯",
        "businessSummary": "记录专检或人工复检判定结论，补齐自动化采集之外的人工质检证据。",
        "authoritySource": "质量管理系统",
        "relatedTopics": [".../business/quality/InspectionCompleted/v1"],
        "sampleRecord": {"id": "insp-001", "inspectionResult": "PASS", "inspectorId": "qa-wang"},
        "businessSampleRows": [
            {"label": "检验方式", "value": "质量专检复核"},
            {"label": "检验结论", "value": "合格"},
            {"label": "检验员", "value": "质量主管王工"},
        ],
    },
    "Nonconformance": {
        "displayName": "不合格品处置单",
        "domainLabel": "质量追溯",
        "businessSummary": "只要过程参数超差或检验不通过就自动生成；未处置闭环前，下游质量门强制禁止放行。",
        "authoritySource": "系统自动触发 + 质量评审闭环",
        "relatedTopics": [".../business/quality/NonconformanceCreated/v1"],
        "sampleRecord": {"id": "ncr-001", "ncrNumber": "NCR-202612-01", "ncrStatus": "CREATED", "defectSummary": "氦检漏实测超上限"},
        "businessSampleRows": [
            {"label": "异常单编号", "value": "NCR-202612-01"},
            {"label": "异常原因摘要", "value": "氦检漏实测值超出工艺合格上限"},
            {"label": "当前处置状态", "value": "待评审处置（当前阻断质量门放行）"},
        ],
    },
    "QualityGateRelease": {
        "displayName": "质量门放行签核",
        "domainLabel": "质量追溯",
        "businessSummary": "转序或出厂卡点：核验授权签核人身份、检查名下无未闭环异常单后才允许签发放行。",
        "authoritySource": "质量门授权签核",
        "relatedTopics": [".../business/quality/QualityGateReleased/v1"],
        "sampleRecord": {"id": "qgr-001", "gateCode": "GATE-AIT-STATION3", "releaseDecision": "RELEASED", "approverId": "qa-lead-wang"},
        "businessSampleRows": [
            {"label": "放行卡点名称", "value": "总装三号工位转序质量门"},
            {"label": "放行裁决结果", "value": "准予放行"},
            {"label": "授权签核人", "value": "质量主管王工"},
        ],
    },
    "AsBuiltRelation": {
        "displayName": "单件实装谱系",
        "domainLabel": "质量追溯",
        "businessSummary": "在质量门放行后锁定单台产品实际装入了哪些物料批次，是生成单件质量包的总目录。",
        "authoritySource": "质量门放行联动台账",
        "relatedTopics": [".../business/quality/QualityGateReleased/v1"],
        "sampleRecord": {"id": "asb-001", "parentProductSnRef": "sn-thruster-0009", "consumedLotRef": "lot-bolt-202612"},
        "businessSampleRows": [
            {"label": "交付单件产品", "value": "SN-THRUSTER-0009"},
            {"label": "实际装入物料", "value": "M8高强度法兰紧固螺栓（批次 LOT-M8-202612A）"},
            {"label": "依据放行单", "value": "总装三号工位转序质量门已签核"},
        ],
    },
}

LOOKUP_TABLE_META: dict[str, dict[str, Any]] = {
    "nutrunner_cycle_code": {
        "title": "拧紧控制器结果代码表",
        "sourceDevice": "电动拧紧枪",
        "scopeCategory": "device_profile",
        "boundProfileId": "dp-nutrunner-std",
        "meanings": {
            "OK": "拧紧循环正常结束（设备自检信号，最终合格以 CDM 公差为准）",
            "NOK_TORQUE_HIGH": "拧紧枪报扭矩超过控制器设定上限",
            "NOK_TORQUE_LOW": "拧紧枪报扭矩未达到目标下限（欠拧）",
            "NOK_ANGLE": "拧紧枪报终转角超出允许角度范围",
            "ABORTED": "拧紧过程因急停或人工松开扳机提前中止",
        },
    },
    "helium_leak_alarm_code": {
        "title": "氦质谱检漏仪告警代码表",
        "sourceDevice": "氦质谱检漏仪",
        "scopeCategory": "device_profile",
        "boundProfileId": "dp-helium-std",
        "meanings": {
            "NONE": "检漏仪采样正常，无设备级告警",
            "LEAK_EXCEED": "检漏仪触发超漏率报警",
            "VACUUM_NOT_READY": "真空室未抽到基准真空度，禁止采数",
            "VACUUM_TIMEOUT": "抽真空超时未达标，检漏仪自动中止",
        },
    },
    "material_lot_status_code": {
        "title": "物料批次状态代码表",
        "sourceDevice": "WMS / MES 物料台账",
        "scopeCategory": "enterprise_master",
        "boundProfileId": None,
        "meanings": {
            "A": "批次来料检验合格，允许正常领用与实装",
            "Q": "批次处于待检或异常隔离冻结中，严禁装机",
            "C": "批次数量已消耗完毕并绑定至单件实装谱系",
        },
    },
}

HARD_GUARDRAILS: list[dict[str, Any]] = [
    {
        "ruleId": "T02",
        "title": "禁止旧修订覆盖新版本",
        "scope": "工程主数据与工单账本",
        "mechanism": "统一账本写入门禁校验 revision 严格单调递增，历史修订数据回流时直接拒绝覆盖。",
        "cannotDisableReason": "防止过时工艺版本回滚污染当前工单标准与追溯快照。",
        "businessScopeZh": "工艺主数据与工单台账",
        "businessMechanismZh": "核对版本号只进不退，旧版本消息晚到时自动拦截，不覆盖当前新版标准。",
        "businessReasonZh": "防止过时工艺版本倒流污染正在执行的工单与追溯档案。",
        "matchPrefixes": ["T02", "E_STALE_REVISION"],
    },
    {
        "ruleId": "T06",
        "title": "严禁仿真/演示数据冒充生产已确权",
        "scope": "Schema 校验 + SQLite 表级 CHECK",
        "mechanism": "Python 核心校验与数据库表级 CHECK 双重阻断 simulation / synthetic_demo 标记 approved 或 field_verified。",
        "cannotDisableReason": "保证任何测试、虚拟调试数据绝对无法混入正式生产实绩账本。",
        "businessScopeZh": "数据准入与底层台账双层守卫",
        "businessMechanismZh": "凡来源为仿真或演示的数据，系统与数据库底层双重拦阻，绝不允许标为「生产已确认」。",
        "businessReasonZh": "确保测试、虚拟调试记录不会混进正式交付给客户的产品质量档案。",
        "matchPrefixes": ["T06", "E_GOV_"],
    },
    {
        "ruleId": "T07",
        "title": "未授权发布方禁止发布业务与质量门事件",
        "scope": "UNS Topic 契约 + EMQX ACL 白名单",
        "mechanism": "如 QualityGateReleased 仅允许 qms_publisher 发布，MES/采集边缘直接越权发布会被拦截。",
        "cannotDisableReason": "确保质量放行权归属质量角色，避免现场越权放行。",
        "businessScopeZh": "业务单据通道与放行权限白名单",
        "businessMechanismZh": "质量门放行等关键指令仅限授权质量角色签发，生产工站或采集端无权越权放行。",
        "businessReasonZh": "守住“制造归制造、质量放行归质量”的权责边界。",
        "matchPrefixes": ["T07", "E_TOPIC_FORBIDDEN_PUBLISHER"],
    },
    {
        "ruleId": "T09",
        "title": "未登记测点禁止静默入账",
        "scope": "4 段确定性管道 Stage 3",
        "mechanism": "未在站点标准字典登记的测点全部拒收并记录至问题队列，绝不静默丢弃或建野字段。",
        "cannotDisableReason": "守住“先登记、后接入”的源头数据契约边界。",
        "businessScopeZh": "现场数据采集接入校验环节",
        "businessMechanismZh": "未提前在标准字典登记的设备测点信号一律拒收并记入问题清单，绝不悄悄丢弃或乱建字段。",
        "businessReasonZh": "守住“先定标准、再采数据”的源头数据纪律。",
        "matchPrefixes": ["T09", "E_POINT_UNREGISTERED"],
    },
    {
        "ruleId": "AUDIT",
        "title": "防篡改操作审计存证",
        "scope": "配置发布 / 异常处置 / 质量放行",
        "mechanism": "每条高敏操作携带前序哈希计算链式摘要，任何事后改库均可在审计页即时检出。",
        "cannotDisableReason": "满足航天/高端装备质量包合规追溯要求。",
        "businessScopeZh": "配置变更、异常处置与质量放行全流程",
        "businessMechanismZh": "每次敏感操作都带前序防伪指纹依次锁链存证，事后若有人改库会立即告警。",
        "businessReasonZh": "满足航空航天与高端装备质量追溯包的审计合规要求。",
        "matchPrefixes": ["AUDIT"],
    },
    {
        "ruleId": "COND",
        "title": "禁止边缘随意编写黑盒脚本",
        "scope": "边缘预处理规则引擎",
        "mechanism": "仅开放死区滤波、标量时间窗聚合、断流时间告警三类白名单，显式拦截自定义脚本。",
        "cannotDisableReason": "杜绝现场手写黑盒脚本绕过核心公差判定与确定性管道。",
        "businessScopeZh": "采集预处理规则配置",
        "businessMechanismZh": "现场只允许选用小幅波动过滤、时间窗统计和断流超时提醒三类标准积木，禁止自定义黑盒脚本。",
        "businessReasonZh": "防止现场私自改动计算口径，绕开统一的工艺公差判定。",
        "matchPrefixes": ["E_COND_CUSTOM_SCRIPT_FORBIDDEN"],
    },
]

POLICY_DEFAULTS: dict[str, Any] = {
    "maxClockSkewMs": 5000,
    "defaultStaleThresholdMs": 15000,
    "autoNcrOnToleranceFail": True,
}


def extract_effective_policies(site_config: dict[str, Any]) -> dict[str, Any]:
    """从站点配置提取当前生效的第二层业务策略门禁参数。"""
    pol = site_config.get("governancePolicies") or {}
    return {
        "maxClockSkewMs": int(site_config.get("maxClockSkewMs", POLICY_DEFAULTS["maxClockSkewMs"])),
        "defaultStaleThresholdMs": int(
            pol.get("defaultStaleThresholdMs", POLICY_DEFAULTS["defaultStaleThresholdMs"])
        ),
        "autoNcrOnToleranceFail": bool(
            pol.get("autoNcrOnToleranceFail", POLICY_DEFAULTS["autoNcrOnToleranceFail"])
        ),
    }


def build_policy_descriptors(effective: dict[str, Any], draft_val: dict[str, Any] | None) -> list[dict[str, Any]]:
    """生成前端表单展示用的第二层业务策略清单。"""
    return [
        {
            "key": "maxClockSkewMs",
            "title": "时钟偏差容忍上限",
            "unit": "毫秒",
            "type": "integer",
            "min": 500,
            "max": 60000,
            "defaultValue": POLICY_DEFAULTS["maxClockSkewMs"],
            "currentValue": effective["maxClockSkewMs"],
            "draftValue": draft_val["maxClockSkewMs"] if draft_val else effective["maxClockSkewMs"],
            "impactDesc": "当设备上报时间与系统接收时间相差超过此阈值时，记入问题清单并标注时钟超偏，同时保留原始时间戳。",
        },
        {
            "key": "defaultStaleThresholdMs",
            "title": "设备连接断流默认判定阈值",
            "unit": "毫秒",
            "type": "integer",
            "min": 3000,
            "max": 300000,
            "defaultValue": POLICY_DEFAULTS["defaultStaleThresholdMs"],
            "currentValue": effective["defaultStaleThresholdMs"],
            "draftValue": draft_val["defaultStaleThresholdMs"] if draft_val else effective["defaultStaleThresholdMs"],
            "impactDesc": "若设备未单独设置超时提醒，超过该时长无新实测数据，连接状态将从「接收中」转为「断流」。",
        },
        {
            "key": "autoNcrOnToleranceFail",
            "title": "参数超差自动开具不合格品单",
            "unit": "开关",
            "type": "boolean",
            "defaultValue": POLICY_DEFAULTS["autoNcrOnToleranceFail"],
            "currentValue": effective["autoNcrOnToleranceFail"],
            "draftValue": draft_val["autoNcrOnToleranceFail"] if draft_val else effective["autoNcrOnToleranceFail"],
            "impactDesc": "开启后，任何关键参数超出公差都会自动开出不合格品单并锁住质量门放行；仅在试运行或特殊评审时允许显式调整。",
        },
    ]


def validate_and_normalize_policies(payload: dict[str, Any], base_policies: dict[str, Any]) -> tuple[dict[str, Any], ValidationReport]:
    """校验第二层业务策略范围，禁止越界参数进入草稿。"""
    rep = ValidationReport()
    merged = dict(base_policies)

    if "maxClockSkewMs" in payload and payload["maxClockSkewMs"] is not None:
        raw_skew = payload["maxClockSkewMs"]
        if isinstance(raw_skew, bool) or not isinstance(raw_skew, int):
            rep.add_error(E_CONFIG_INVALID, "时钟偏差容忍上限必须为整数毫秒", path="$.maxClockSkewMs")
        elif not (500 <= raw_skew <= 60000):
            rep.add_error(E_CONFIG_INVALID, "时钟偏差容忍上限必须在 500–60000 ms 之间", path="$.maxClockSkewMs")
        else:
            merged["maxClockSkewMs"] = raw_skew

    if "defaultStaleThresholdMs" in payload and payload["defaultStaleThresholdMs"] is not None:
        raw_stale = payload["defaultStaleThresholdMs"]
        if isinstance(raw_stale, bool) or not isinstance(raw_stale, int):
            rep.add_error(E_CONFIG_INVALID, "断流判定默认阈值必须为整数毫秒", path="$.governancePolicies.defaultStaleThresholdMs")
        elif not (3000 <= raw_stale <= 300000):
            rep.add_error(E_CONFIG_INVALID, "断流判定默认阈值必须在 3000–300000 ms 之间", path="$.governancePolicies.defaultStaleThresholdMs")
        else:
            merged["defaultStaleThresholdMs"] = raw_stale

    if "autoNcrOnToleranceFail" in payload and payload["autoNcrOnToleranceFail"] is not None:
        raw_ncr = payload["autoNcrOnToleranceFail"]
        if not isinstance(raw_ncr, bool):
            rep.add_error(E_CONFIG_INVALID, "超差自动建 NCR 必须为布尔值", path="$.governancePolicies.autoNcrOnToleranceFail")
        else:
            merged["autoNcrOnToleranceFail"] = raw_ncr

    return merged, rep


def build_lookup_map_tables(tables: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """将扁平或结构化字典码表转为业务可读表格数据。"""
    out: list[dict[str, Any]] = []
    for table_key, entries in tables.items():
        meta = LOOKUP_TABLE_META.get(table_key, {})
        meanings = meta.get("meanings", {})
        rows = []
        for raw_code, entry in entries.items():
            if isinstance(entry, dict):
                std_code = str(entry.get("standardCode") or raw_code)
                short_label = str(entry.get("label") or std_code)
                meaning = meanings.get(raw_code) or f"{short_label}（标准码：{std_code}）"
                mapped_display = f"{short_label}（{std_code}）"
            else:
                mapped_display = str(entry)
                meaning = meanings.get(raw_code, str(entry))
            rows.append(
                {
                    "rawCode": str(raw_code),
                    "mappedLabel": mapped_display,
                    "meaning": str(meaning),
                }
            )
        out.append(
            {
                "tableKey": table_key,
                "tableTitle": meta.get("title", table_key),
                "sourceDevice": meta.get("sourceDevice", "采集边缘"),
                "scopeCategory": meta.get("scopeCategory", "enterprise_master"),
                "boundProfileId": meta.get("boundProfileId"),
                "usageStatement": "仅做设备原始状态/报警码语义翻译，绝不用于工艺公差判定。",
                "rows": rows,
            }
        )
    return out


RELATION_VERB_ZH: dict[str, str] = {
    "ROLE_BOUND_TO_ASSET": "按有效期绑定",
    "POINT_BOUND_BY_BINDING": "绑定到地址",
    "BINDING_ON_ASSET": "挂接于设备",
    "BOP_CONTAINS_OPERATION": "包含工序",
    "OPERATION_SPECIFIED_BY_STANDARD": "遵循工艺标准",
    "WORK_ORDER_ADOPTS_BOP": "冻结采用路线",
    "WORK_ORDER_USES_STANDARD": "冻结采用标准",
    "EXECUTION_FOR_WORK_ORDER": "归属工单",
    "EXECUTION_OF_PRODUCT_SN": "作用于单件",
    "EXECUTION_AT_ROLE": "发生于工位",
    "PARAMETER_FOR_EXECUTION": "归属作业",
    "PARAMETER_CHECKED_BY_STANDARD": "按标准判公差",
    "INSPECTION_FOR_EXECUTION": "检验工序",
    "NCR_TRIGGERED_BY_PARAMETER": "超差触发",
    "QUALITY_GATE_FOR_PRODUCT_SN": "放行单件",
    "AS_BUILT_CONSUMES_LOT": "消耗装入批次",
    "AS_BUILT_BACKED_BY_GATE": "凭质量门固化",
    "AS_BUILT_FOR_PRODUCT_SN": "归属交付单件",
    "ROLE_LOCATED_IN_SITE": "位于厂区",
    "ROLE_USES_CALENDAR": "采用班次日历",
    "BOM_CONSUMES_MATERIAL": "消耗物料",
    "WORK_ORDER_FULFILLS_DEMAND": "满足需求订单",
    "EXECUTION_USES_PROGRAM_PACKAGE": "引用受控程序包",
    "ASSET_CONTAINS_SUBASSET": "包含下级设备",
    "EXECUTION_USES_CONTROL_RECIPE": "采用参数配方",
    "BATCH_CONTAINS_PRODUCT_SN": "包含单件产品",
    "BATCH_USES_CONTROL_RECIPE": "采用工艺配方",
}

CARDINALITY_SHORT: dict[str, str] = {
    "one_to_one": "1:1",
    "one_to_many": "1:N",
    "many_to_one": "N:1",
    "many_to_many": "M:N",
}

RULE_GATE_EDGES: list[dict[str, Any]] = [
    {
        "ruleId": "RG-POINT-ADMISSION",
        "sourceKind": "DataPointDefinition",
        "targetKind": "ProcessParameterRecord",
        "labelZh": "测点登记与时间校验",
        "businessTitle": "未登记测点拦在门外，超时打标提醒",
        "statusLabelZh": "已生效",
        "briefSummary": "没在标准库登记的测点信号会被直接挡在门外；采集时间延迟过大时会打上时钟偏差提醒，但保留原始记录。",
        "triggerWhenZh": "现场设备传回一条新的过程测量数据时。",
        "systemActionZh": "先核对测点是否已在标准字典登记：未登记直接拒收并记入问题清单；若设备时间与接收时间相差过大，自动打上「时钟偏差过大」提醒但如实存证。",
        "siteHandlingZh": "如果出现未登记测点拒收，请由配置人员在「设备端口映射」核对标准测点绑定关系，或通知标准管理员增补测点。",
        "exampleScenarioZh": "拧紧枪突然传回未知测点会被系统挡下；设备网络延迟 15 秒补传的合格扭矩仍正常入账，同时保留时间超偏标记。",
        "ruleName": "T09 未登记测点拦截与 T10 时钟偏斜标定",
        "implementationStatus": "enforced",
        "ruleLayer": "第一层底线红线（核心校验）",
        "linkedPolicyTab": "hard",
        "conditionSummary": "测点 ID 必须命中现场注册表与白名单工位，且设备发生时间与网关接收时间差受 maxClockSkewMs（默认 5000 ms）约束。",
        "actionSummary": "未登记测点在 Stage 3 直接拒收并入问题队列（不进账本）；时钟超偏标为 CLOCK_SKEW_EXCEEDED 并记入 T10 告警，仍保留原始三类时间戳。",
        "codeRef": "core/uns_rules.py + core/governance.py + pipeline/runner.py",
        "exampleScenario": "拧紧枪上报未知测点 pt-unknown 时被 T09 拦截拒收；网关延迟 15 秒上报合格扭矩时入账但打标时钟超偏。",
        "curveSide": "bottom",
        "curveOffset": 40,
    },
    {
        "ruleId": "RG-TOLERANCE-NCR",
        "sourceKind": "ProcessParameterRecord",
        "targetKind": "Nonconformance",
        "labelZh": "超差自动建单",
        "businessTitle": "实测超差自动开出不合格品单",
        "statusLabelZh": "已生效",
        "briefSummary": "实测扭矩偏低/偏高或氦检漏超标判为不合格时，系统自动开出一张不合格品单。",
        "triggerWhenZh": "拧紧枪实测扭矩超出公差上下限，或氦检漏仪实测漏率超出合格上限，且开启「超差自动开单」策略时。",
        "systemActionZh": "立即将该条实测记为「不合格」，并自动生成一张待处理的不合格品单绑定到这台产品上。",
        "siteHandlingZh": "质量人员前往「试点防错工作台 → 异常处置队列」核对超差原因，完成复检或评审处置并关闭异常单。",
        "exampleScenarioZh": "法兰螺栓扭矩欠拧或氦检漏率超标时，工作台立刻变红判不合格并多出一条待处置异常单。",
        "ruleName": "工艺公差判定与超差自动触发不合格品单",
        "implementationStatus": "enforced",
        "ruleLayer": "第一层确定性公差函数 + 第二层自动建单策略",
        "linkedPolicyTab": "policy",
        "conditionSummary": "实测值对照工单冻结的 ProcessStandard（lowerLimit / upperLimit）判定为 FAIL，且开启 autoNcrOnToleranceFail。",
        "actionSummary": "严禁动态脚本判定；固定管道在 Stage 4 同事务自动创建 Nonconformance（CREATED）并写入 NCR_TRIGGERED_BY_PARAMETER。",
        "codeRef": "profiles/tolerance.py::evaluate_parameter + pipeline/runner.py::AUTO_TRIGGER_NCR",
        "exampleScenario": "电动拧紧枪实测欠拧（< 30.5 N·m）或氦质谱检漏仪实测 8.8e-9 Pa·m3/s（高于上限 5e-9），立即判 FAIL 并自动建 NCR。",
        "curveSide": "bottom",
        "curveOffset": 94,
    },
    {
        "ruleId": "RG-NCR-BLOCK-GATE",
        "sourceKind": "Nonconformance",
        "targetKind": "QualityGateRelease",
        "labelZh": "未闭环禁放行",
        "businessTitle": "有未关闭异常单时禁止质量门放行",
        "statusLabelZh": "已生效",
        "briefSummary": "这台产品名下只要还有没处理完的不合格品单，质量门就绝不允许放行。",
        "triggerWhenZh": "质量人员在质量门点击放行，但该台产品名下仍存在任意一张「待处置」状态的不合格品单。",
        "systemActionZh": "直接拦截这次放行操作，不签发放行单也不生成出厂实装质量包，防止不合格隐患流出。",
        "siteHandlingZh": "先在「试点防错工作台 → 异常处置队列」把名下全部异常单处置关闭，再重新点击质量门放行。",
        "exampleScenarioZh": "9号产品还有一条氦检漏异常单没处理完，此时点「质量门放行」会被系统直接拦住并提醒先闭环。",
        "ruleName": "未闭环 NCR 硬阻断质量门放行（E_QUALITY_OPEN_NCR_BLOCKED）",
        "implementationStatus": "enforced",
        "ruleLayer": "第一层底线红线（账本事务门禁）",
        "linkedPolicyTab": "hard",
        "conditionSummary": "同一 ProductSN 名下存在任意未处置关闭（ncrStatus != CLOSED）的 Nonconformance 记录。",
        "actionSummary": "账本层直接拒绝签发 QualityGateRelease（返回错误码 E_QUALITY_OPEN_NCR_BLOCKED），强制先行处置复检并关闭异常单。",
        "codeRef": "ledger/store.py::release_quality_gate_and_as_built",
        "exampleScenario": "单件 SN-THRUSTER-0009 存在氦检漏超标创建的 NCR-843A34 时，质量门点击放行被硬拦截，关闭 NCR 后才可放行。",
        "curveSide": "right",
        "curveOffset": 112,
    },
    {
        "ruleId": "RG-GATE-BACK-ASBUILT",
        "sourceKind": "QualityGateRelease",
        "targetKind": "AsBuiltRelation",
        "labelZh": "授权签核才可出包",
        "businessTitle": "经授权质量角色签核后才生成实装质量包",
        "statusLabelZh": "已生效",
        "briefSummary": "只有经授权的质量人员签字放行后，系统才锁定装机物料批次并生成单件实装质量包。",
        "triggerWhenZh": "操作人发起质量门放行，试图把这台产品的实装物料和检测记录打包放行时。",
        "systemActionZh": "核对签核人是否属于授权的质量放行角色（生产执行角色无权代签）；核验通过并放行后，自动锁定产品与物料批次的实装谱系。",
        "siteHandlingZh": "如果出现越权拦截，请更换授权的质量主管账号在「试点防错工作台 → 质量门放行」完成签核并导出质量包。",
        "exampleScenarioZh": "用生产执行身份尝试点击放行会被驳回；切换为授权质量门身份签核后，一键生成单件质量包。",
        "ruleName": "QMS 授权发布方校验与实装质量包固化",
        "implementationStatus": "enforced",
        "ruleLayer": "第一层底线红线（T05 发布权限 + 质量门闭环）",
        "linkedPolicyTab": "hard",
        "conditionSummary": "QualityGateReleased 必须由受控发布方 qms_publisher 签发，且绑定已批准 QualityGateRelease 修订版本。",
        "actionSummary": "非授权角色越权发布返回 E_UNAUTHORIZED_PUBLISHER；放行成功后锁定 ProductSN 与消耗物料批次、实测记录生成 AsBuiltRelation。",
        "codeRef": "core/uns_rules.py + ledger/store.py::release_quality_gate_and_as_built",
        "exampleScenario": "非 QMS 发布方尝试放行质量门被 T05 拦截；由 qms_publisher 签核通过后一键锁定单件实装质量包。",
        "curveSide": "left",
        "curveOffset": 108,
    },
    {
        "ruleId": "RG-ASSET-HEALTH-INTERLOCK",
        "sourceKind": "PhysicalAsset",
        "targetKind": "OperationExecution",
        "labelZh": "设备健康准入(规划)",
        "businessTitle": "设备严重告警或校准过期时拦停开工派工",
        "statusLabelZh": "后续规划",
        "briefSummary": "后续规划：设备报严重故障（如抽真空超时）或计量校准过期时，拦住新工序派工并提示切换备用设备。",
        "triggerWhenZh": "物理设备报出严重健康告警（如检漏仪抽真空超时）或设备计量校准已过期时。",
        "systemActionZh": "设备毫秒级安全急停仍由设备控制器自己负责；管理平台在开工准入环节拦住当前工位接收新工序，并提示切到备用设备。",
        "siteHandlingZh": "设备或产线管理员在「试点防错工作台」或「连接」页把当前工位切换到已校准正常的备用设备，工位路径保持不变。",
        "exampleScenarioZh": "氦质谱检漏仪抽真空超时未达标时，阻止这台设备继续做下一件产品检漏，提醒切换至备用检漏仪。",
        "ruleName": "设备健康与严重告警准入互锁（Wave 3B 候选扩展）",
        "implementationStatus": "planned_wave3b",
        "ruleLayer": "Wave 3B 候选策略（工位级准入，不替代 PLC 急停）",
        "linkedPolicyTab": "policy",
        "conditionSummary": "物理设备上报严重告警/健康降级（如氦检漏仪 VACUUM_NOT_READY 抽真空超时、夹紧超时）或计量校准超期（calibrationStatus != VALID）。",
        "actionSummary": "毫秒级急停仍归 PLC；CDM/UNS 拟在 Stage 1/3 阻断接收新工序或提示按 DEC-04 切换备用设备，待 Wave 3B 确认后上线。",
        "codeRef": "待 Wave 3B 扩展：EquipmentConditionEvent + pipeline/runner.py 准入校验",
        "exampleScenario": "氦质谱检漏仪报抽真空超时时，阻止工位继续开启下一道检漏作业并提示切换至已校准设备。",
        "curveSide": "top",
        "curveOffset": 128,
    },
]


def build_relation_graph(relation_registry: dict[str, Any]) -> dict[str, Any]:
    """生成 4 域 16 对象业务主线关系图谱坐标与关系边。"""
    positions: dict[str, tuple[int, int]] = {
        # 第1列：工程定义 (x=105)
        "ManufacturingRole": (105, 58),
        "PhysicalAsset": (105, 134),
        "PointBinding": (105, 210),
        "DataPointDefinition": (105, 286),
        "BOPRoute": (105, 362),
        "OperationDefinition": (105, 438),
        "ProcessStandard": (105, 514),
        # 第2列：生产工单 (x=370)
        "WorkOrder": (370, 148),
        "ProductSN": (370, 290),
        "MaterialLot": (370, 432),
        # 第3列：现场执行 (x=635)
        "OperationExecution": (635, 190),
        "ProcessParameterRecord": (635, 365),
        # 第4列：质量追溯 (x=900)
        "InspectionRecord": (900, 110),
        "Nonconformance": (900, 238),
        "QualityGateRelease": (900, 366),
        "AsBuiltRelation": (900, 494),
    }

    nodes = []
    for kind, (x, y) in positions.items():
        meta = OBJECT_CATALOG.get(kind, {})
        nodes.append(
            {
                "id": kind,
                "displayName": meta.get("displayName", kind),
                "domainLabel": meta.get("domainLabel", "未分类"),
                "x": x,
                "y": y,
            }
        )

    edges = []
    for fam, spec in (relation_registry.get("relationFamilies") or {}).items():
        raw_card = str(spec.get("cardinality") or "many_to_one")
        card_short = CARDINALITY_SHORT.get(raw_card, raw_card)
        verb_zh = RELATION_VERB_ZH.get(fam, fam)
        edge_label = f"{verb_zh} · {card_short}"
        for pair in spec.get("approvedEndpointPairs") or []:
            src = pair.get("sourceKind")
            tgt = pair.get("targetKind")
            if src in positions and tgt in positions:
                edges.append(
                    {
                        "relationFamily": fam,
                        "sourceKind": src,
                        "targetKind": tgt,
                        "writeStatus": spec.get("writeStatus", "approved"),
                        "cardinality": raw_card,
                        "cardinalityShort": card_short,
                        "verbZh": verb_zh,
                        "edgeLabel": edge_label,
                        "description": spec.get("description", ""),
                    }
                )

    return {"domains": DOMAIN_ORDER, "nodes": nodes, "edges": edges, "ruleEdges": RULE_GATE_EDGES}


OBJECT_CONTROLLED_ACTIONS: dict[str, dict[str, Any]] = {
    "ManufacturingRole": {
        "mode": "controlled_local",
        "summary": "逻辑工位主标识由上游工艺规划冻结，现场控制面仅允许按 DEC-04 切换其当前激活的物理资产（保持 UNS 路径稳定）。",
        "businessSummaryZh": "逻辑工位名称由工艺规划统一管，现场只允许在工位故障或检定时把主用设备切到备用设备。",
        "actions": [
            {
                "actionId": "ACT-DEC04-SWITCH-ASSET",
                "actionName": "DEC-04 切换工位主备物理资产",
                "businessActionName": "切换工位当前使用的主备设备",
                "triggerType": "人工触发（草稿 → Diff → 发布）",
                "businessTriggerZh": "人工在界面操作切换",
                "allowedActors": ["现场配置工程师", "运维管理员"],
                "businessEntryZh": "试点防错工作台（切换物理拧紧枪）或「连接 → 概览」",
                "endpointOrTopic": "POST /api/v1/config/draft/role-mappings/active",
                "submissionGates": ["目标物理资产必须已登记且支持工位所需测点", "切换发布后同步刷新元数据版本"],
                "businessGatesZh": ["目标备用设备必须在台账中已登记并支持该工位要采集的测点"],
                "stateTransition": "切换工位 active=true 物理资产，UNS 路径 role-xxx 保持不变",
                "businessOutcomeZh": "该工位立即改为采新设备的数据，上层看板、工单和消息通道名都不用跟着改。",
            }
        ],
    },
    "PhysicalAsset": {
        "mode": "controlled_local",
        "summary": "支持从声明式设备模板一键实例化生成物理资产与连接，并受引用删除门禁保护；设备健康准入规则拟于 Wave 3B 接入。",
        "businessSummaryZh": "支持按标准设备模板一键批量建档、建立采集连接；只要还有测点或工位在用这台设备，就不允许误删。",
        "actions": [
            {
                "actionId": "ACT-INSTANTIATE-ASSET",
                "actionName": "从设备模板一键实例化物理资产",
                "businessActionName": "按设备模板一键新建设备台账与连接",
                "triggerType": "人工触发（草稿 → Diff → 发布）",
                "businessTriggerZh": "新设备进场时人工在控制面填表生成",
                "allowedActors": ["现场配置工程师"],
                "businessEntryZh": "工厂控制面 → 配置 → 设备模板 → 从此模板实例化设备",
                "endpointOrTopic": "POST /api/v1/config/draft/connections/instantiate",
                "submissionGates": ["模板必填字段与 {device} 占位符校验", "validate_site_config() 协议端口唯一性校验"],
                "businessGatesZh": ["设备名称、出厂编号与通信端口不可与现有设备重复", "端口与地址模板填写完整"],
                "stateTransition": "生成 PhysicalAsset + ports + AssetConnection + 可选备用挂接",
                "businessOutcomeZh": "自动展开设备台账、全部采集端口与设备连接草稿，核对发布后即可启用。",
            },
            {
                "actionId": "ACT-GUARD-DELETE-CONN",
                "actionName": "受保护删除物理设备连接",
                "businessActionName": "删除不再使用的物理设备连接",
                "triggerType": "人工触发",
                "businessTriggerZh": "设备退役或拆线时人工点击删除",
                "allowedActors": ["现场配置工程师"],
                "businessEntryZh": "工厂控制面 → 配置 → 连接 → 删除连接",
                "endpointOrTopic": "DELETE /api/v1/config/draft/connections/{id}",
                "submissionGates": ["被 PointBinding 或 assetRoleMappings 引用时返回 HTTP 409 阻断删除"],
                "businessGatesZh": ["必须先解绑下游全部测点与工位挂接关系，否则直接拦截删除"],
                "stateTransition": "仅当无下游引用时允许移除草稿连接",
                "businessOutcomeZh": "无下游引用时安全移除草稿中的设备连接，并留存删除前后对比。",
            },
        ],
    },
    "DataPointDefinition": {
        "mode": "upstream_readonly",
        "summary": "企业标准测点定义（单位、类型、量程）由上游标准库受控发版；现场控制面只读引用并执行 T09 未登记测点硬拦截。",
        "businessSummaryZh": "企业标准测点名称与单位由上游标准管理部门统一发版；现场只读选用，不允许私自改名或绕过未登记检查。",
        "actions": [],
    },
    "PointBinding": {
        "mode": "controlled_local",
        "summary": "在工程配置草稿态完成物理端口与标准测点的绑定连线，发布前强制通过四项端口兼容性校验。",
        "businessSummaryZh": "现场工程师在端口连线图上把物理端口连到标准测点，系统自动帮您把关设备类型和地址冲突。",
        "actions": [
            {
                "actionId": "ACT-STAGE-POINT-BINDING",
                "actionName": "编排设备端口与标准测点绑定",
                "businessActionName": "把设备采集端口连线绑定到标准测点",
                "triggerType": "人工连线（草稿 → Diff → 发布）",
                "businessTriggerZh": "配置人员在端口连线画布点击连线或表格绑定",
                "allowedActors": ["现场配置工程师"],
                "businessEntryZh": "工厂控制面 → 配置 → 连接 → 输入端口",
                "endpointOrTopic": "POST /api/v1/config/draft/bindings",
                "submissionGates": [
                    "工位角色必须命中 DataPointDefinition.allowedRoles",
                    "物理资产必须通过 assetRoleMappings 挂接到目标工位",
                    "物理端口兼容性与协议地址全局冲突校验",
                ],
                "businessGatesZh": [
                    "设备必须已经挂接到对应工位角色",
                    "设备类别与端口能力必须和目标标准测点匹配",
                    "同一个设备地址不能被重复绑定两次",
                ],
                "stateTransition": "写入站点配置 PointBinding（带 revision 与生效区间）",
                "businessOutcomeZh": "保存新的端口测点绑定草稿，发布生效后采集系统按新映射自动翻译设备信号。",
            }
        ],
    },
    "BOPRoute": {
        "mode": "upstream_readonly",
        "summary": "上游 PLM / 工艺系统同步只读；工单下达时按 revision 冻结引用，本控制面无本地修改或删除动作。",
        "businessSummaryZh": "工艺路线由上游工艺系统发布后同步只读；工单下达时直接锁定对应版本，现场不修改工艺路线。",
        "actions": [],
    },
    "OperationDefinition": {
        "mode": "upstream_readonly",
        "summary": "上游 PLM / 工艺系统同步只读；规定工序能力要求与关联工艺标准，本控制面无本地写动作。",
        "businessSummaryZh": "标准工序由上游工艺系统同步只读，本系统只负责按工序要求核对现场执行。",
        "actions": [],
    },
    "ProcessStandard": {
        "mode": "upstream_readonly",
        "summary": "上游工艺/质量标准受控下发（含目标值与上下公差）；固定管道通过 evaluate_parameter() 只读引用其公差尺子。",
        "businessSummaryZh": "工艺目标值和公差上下限由上游工艺质量部门受控下发，现场只读拿来判合格/不合格，严禁在现场擅自改尺子。",
        "actions": [],
    },
    "WorkOrder": {
        "mode": "controlled_local",
        "summary": "Pilot 阶段允许通过受控 Excel/工单导入表下达工单，并冻结工单所引用的 BOP 路线、标准与公差快照。",
        "businessSummaryZh": "试点期支持导入受控表格下达工单，并在下达瞬间锁定当时批准的工艺路线和公差标准。",
        "actions": [
            {
                "actionId": "ACT-IMPORT-CONTROLLED-WO",
                "actionName": "导入受控工单并冻结公差上下文",
                "triggerType": "受控文件导入 / 上游 MES 同步",
                "businessActionName": "导入受控工单并锁定当前工艺公差",
                "businessTriggerZh": "生产管理员点击导入样例工单或上传工单表格",
                "allowedActors": ["试点运行管理员", "生产计划员"],
                "businessEntryZh": "试点防错与质量包工作台 → 导入样例工单 / 上传表格工单",
                "endpointOrTopic": "POST /api/v1/workbench/import-excel",
                "submissionGates": [
                    "校验工单修订号不可使用 latest 等动态别名（T02）",
                    "核验非生产来源不可伪标 approved（T06）",
                ],
                "businessGatesZh": [
                    "必须写明确定版本号，不允许用“最新版”等模糊字样",
                    "演示或测试来源数据不允许冒充生产已确权单据",
                ],
                "stateTransition": "写入 WorkOrder + ProductSN + ProcessStandard 并入账出站事件",
                "businessOutcomeZh": "在工作台激活工单与单件产品序列号，后续现场采集直接按这份锁定的公差自动防错。",
            }
        ],
    },
    "ProductSN": {
        "mode": "controlled_local",
        "summary": "随工单导入或 MES 下达建档单件身份，作为现场实测、异常处置与最终实装质量包的唯一追踪主线。",
        "businessSummaryZh": "随工单建立单件产品身份证；质量门放行后可一键汇集这台产品的全部实测、异常与装机物料清单。",
        "actions": [
            {
                "actionId": "ACT-BUILD-QUALITY-PACKAGE",
                "actionName": "按单件 SN 归集并导出质量证据包",
                "businessActionName": "一键生成并下载单件实装质量包",
                "triggerType": "放行后导出 / 只读追溯查询",
                "businessTriggerZh": "质量或交付人员输入产品序列号请求导出或追溯",
                "allowedActors": ["质量工程师", "审计人员"],
                "businessEntryZh": "试点防错与质量包工作台 → 生成并下载单件质量包",
                "endpointOrTopic": "GET /api/v1/workbench/station/{role_id} & MCP cdm_query_product_traceability",
                "submissionGates": ["严格过滤并标注 dataOrigin 与 authorityStatus"],
                "businessGatesZh": ["清楚标注数据是正式生产还是模拟演示，严禁混淆"],
                "stateTransition": "只读汇聚参数实测、NCR、质量门签核与实装批次清单",
                "businessOutcomeZh": "导出带完整防伪摘要的单件交付质量文件，串起该产品的装配、实测与放行证据。",
            }
        ],
    },
    "MaterialLot": {
        "mode": "upstream_readonly",
        "summary": "来料批次与关键子件主数据归口 ERP/WMS/MES 只读同步；仅在质量门放行后与单件实装谱系锁定关联。",
        "businessSummaryZh": "来料批次和检验状态归仓储与采购台账同步只读；只有放行后才锁定记入产品的实装清册。",
        "actions": [],
    },
    "OperationExecution": {
        "mode": "controlled_local",
        "summary": "由 4 段固定管道在工序采数或作业上下文拼装时自动登记，串起工单、产品 SN、工位与实采物理资产。",
        "businessSummaryZh": "无需人工手工补单，每次工位采数时系统自动匹配当前工单、单件产品与正在干活的设备。",
        "actions": [
            {
                "actionId": "ACT-STAGE1-MERGEREAD",
                "actionName": "Stage 1 上下文拼装与作业实例绑定",
                "businessActionName": "自动匹配工单、单件与当前工位设备",
                "triggerType": "固定管道自动执行",
                "businessTriggerZh": "工位设备上报测量信号或触发作业采集时自动执行",
                "allowedActors": ["自动防错采集管道"],
                "businessEntryZh": "现场设备触发或「试点防错工作台 → 工位采集模拟」",
                "endpointOrTopic": "POST /api/v1/workbench/simulate & pipeline/runner.py",
                "submissionGates": [
                    "工单必须处于已下达激活态且工位存在有效角色映射",
                    "规划中（Wave 3B）：物理资产健康降级或校准超期时阻断开工",
                ],
                "businessGatesZh": [
                    "该工位必须已有激活的生产工单和有效设备挂接",
                    "后续规划：设备报严重故障或校准过期时拦截开工",
                ],
                "stateTransition": "关联 WorkOrder / ProductSN / ManufacturingRole / PhysicalAsset",
                "businessOutcomeZh": "把孤立的设备数值和具体哪张工单、哪台产品、哪把拧紧枪绑定成一条完整执行记录。",
            }
        ],
    },
    "ProcessParameterRecord": {
        "mode": "controlled_local",
        "summary": "高价值过程实测事实只能通过 4 段确定性固定管道校验入账，禁止界面手工伪造或直接篡改实测数值。",
        "businessSummaryZh": "过程实测记录只能由自动采集校验并对照公差后生成，不允许在界面上随意手改实测数值。",
        "actions": [
            {
                "actionId": "ACT-INGEST-PARAM-RECORD",
                "actionName": "设备采样经 4 段管道公差判定并入账",
                "businessActionName": "接收设备采样、判公差并存档实测记录",
                "triggerType": "设备事件 / 试点采样触发",
                "businessTriggerZh": "拧紧枪、氦检漏仪完成一次作业采样上报时自动触发",
                "allowedActors": ["自动防错采集管道"],
                "businessEntryZh": "试点防错工作台 → 工位采集模拟（上报扭矩 / 注入超差）",
                "endpointOrTopic": "POST /api/v1/workbench/simulate & UNS .../metric/v1",
                "submissionGates": [
                    "T09 未登记测点直接拒收；T10 时钟偏斜超上限打标告警",
                    "T06 SQLite 触发检查阻断非生产来源标记 field_verified/approved",
                    "公差判定强制走 profiles/tolerance.py::evaluate_parameter()",
                ],
                "businessGatesZh": [
                    "测点必须在标准字典注册；时钟偏差过大将记入告警",
                    "演示或仿真记录严禁冒充正式生产已确认记录",
                    "统一按工单冻结的工艺公差自动判定合格或不合格",
                ],
                "stateTransition": "写入账本 ProcessParameterRecord + IoTDB 指针 + Outbox；判 FAIL 且开启策略则联动建 NCR",
                "businessOutcomeZh": "存档实测值和合格判定结果，若判定不合格且开启策略，同时自动开出不合格品单。",
            }
        ],
    },
    "InspectionRecord": {
        "mode": "upstream_readonly",
        "summary": "人工专检或复检结果由 QMS 质检系统发布接入，补齐自动化采集以外的质量证据；当前控制面不直接编辑专检结论。",
        "businessSummaryZh": "人工专检与复检结论归口质量管理系统接入，当前控制台只读引用作质量包证据。",
        "actions": [],
    },
    "Nonconformance": {
        "mode": "controlled_local",
        "summary": "过程参数超差或不良检验自动建单，未关闭前硬阻断下游质量门放行；需经工作台受控处置接口升级修订并关闭。",
        "businessSummaryZh": "遇到超差自动生成，未处置关闭前锁住放行开关；必须由质量人员评审填写结论后才能解除放行锁。",
        "actions": [
            {
                "actionId": "ACT-AUTO-CREATE-NCR",
                "actionName": "过程参数超差自动创建异常单",
                "businessActionName": "实测超差时自动开出不合格品单",
                "triggerType": "固定管道规则自动联动（AUTO_TRIGGER_NCR）",
                "businessTriggerZh": "设备实测超出工单公差并判不合格时自动触发",
                "allowedActors": ["自动防错采集管道"],
                "businessEntryZh": "试点防错工作台 → 注入氦检漏超差（自动产生）",
                "endpointOrTopic": "pipeline/runner.py & UNS .../NonconformanceCreated/v1",
                "submissionGates": ["实测值判定 FAIL 且策略 autoNcrOnToleranceFail = true"],
                "businessGatesZh": ["实测判定为不合格，且系统策略允许超差自动建单"],
                "stateTransition": "CREATED（同步写入 NCR_TRIGGERED_BY_PARAMETER 关系边）",
                "businessOutcomeZh": "生成待处置状态的不合格品单并关联到该产品和具体超差实测。",
            },
            {
                "actionId": "ACT-DISPOSE-CLOSE-NCR",
                "actionName": "人工评审处置并关闭异常单",
                "businessActionName": "质量评审处置并关闭不合格品单",
                "triggerType": "人工触发（质量处置）",
                "businessTriggerZh": "质量人员线下复检完后在工作台提交处置结论",
                "allowedActors": ["质量工程师", "质量评审委员会"],
                "businessEntryZh": "试点防错工作台 → 异常处置闭环队列 → 确认处置并关闭",
                "endpointOrTopic": "POST /api/v1/workbench/ncr/{ncr_id}/dispose",
                "submissionGates": ["必须推进新修订版本号，留存处置结论、责任人与审计哈希链"],
                "businessGatesZh": ["必须选定明确的处置意见（返工复检 / 让步接收 / 报废隔离）并留存审计记录"],
                "stateTransition": "CREATED → CLOSED（解除对应 ProductSN 的放行锁）",
                "businessOutcomeZh": "异常单变为已关闭状态，解除对该台产品后续质量门放行的硬锁死。",
            },
        ],
    },
    "QualityGateRelease": {
        "mode": "controlled_local",
        "summary": "产品转序或出厂核心卡点：强制检查同 SN 名下零未闭环 NCR 且签发者命中 QMS 授权白名单。",
        "businessSummaryZh": "转序与出厂总闸口：自动核查没有未关闭的不合格品单且确为质量授权人签字，才允许放行出包。",
        "actions": [
            {
                "actionId": "ACT-RELEASE-QUALITY-GATE",
                "actionName": "签发质量门放行并联动生成实装谱系",
                "businessActionName": "质量主管签核放行并锁定单件实装清册",
                "triggerType": "人工签核触发",
                "businessTriggerZh": "产品全部工序完成后，质量主管在质量门点击签发放行",
                "allowedActors": ["授权质量放行角色"],
                "businessEntryZh": "试点防错工作台 → 质量门放行与质量包导出 → 签发质量门放行",
                "endpointOrTopic": "POST /api/v1/workbench/quality-gate/release & UNS .../QualityGateReleased/v1",
                "submissionGates": [
                    "E_QUALITY_OPEN_NCR_BLOCKED：同 ProductSN 不得存在未关闭 Nonconformance",
                    "T05：发布方必须命中 topicContracts.publishers 白名单（仅 qms_publisher）",
                ],
                "businessGatesZh": [
                    "这台产品名下不得有任何未关闭的不合格品单",
                    "操作身份必须是经过授权的质量放行角色（生产人员无权越权代签）",
                ],
                "stateTransition": "签发 QualityGateRelease（RELEASED）并在同事务锁定生成 AsBuiltRelation",
                "businessOutcomeZh": "签出正式质量门放行记录，并在同一步锁定单件产品的实装物料谱系。",
            }
        ],
    },
    "AsBuiltRelation": {
        "mode": "controlled_local",
        "summary": "由质量门放行动作在同事务内自动锁定固化，将交付产品 SN、消耗物料批次、过程实测与放行证据绑定成单件谱系。",
        "businessSummaryZh": "在质量门签核放行的那一刻自动锁定生成，防止人工在放行前私自拼凑修改装机清册。",
        "actions": [
            {
                "actionId": "ACT-LOCK-ASBUILT",
                "actionName": "质量门放行后同事务锁定单件实装谱系",
                "businessActionName": "质量门放行后自动锁定单件实装物料谱系",
                "triggerType": "质量门放行自动联动（禁止单独手工拼装）",
                "businessTriggerZh": "质量门放行核验全部通过后自动执行",
                "allowedActors": ["统一账本放行联动逻辑"],
                "businessEntryZh": "试点防错工作台 → 签发质量门放行（自动联动锁定）",
                "endpointOrTopic": "POST /api/v1/workbench/quality-gate/release",
                "submissionGates": ["前置 QualityGateRelease 必须先通过全部放行门禁并落库"],
                "businessGatesZh": ["前置质量门放行必须已全部核验通过"],
                "stateTransition": "锁定 AS_BUILT_FOR_PRODUCT_SN / AS_BUILT_CONSUMES_LOT / AS_BUILT_BACKED_BY_GATE",
                "businessOutcomeZh": "永久锁定交付产品、实际装入物料批次与质量放行单据的关联档案。",
            }
        ],
    },
}


def get_object_action_spec(kind: str) -> dict[str, Any]:
    """返回指定核心对象的受控动作与门禁说明（无动作对象明确标注上游只读）。"""
    spec = OBJECT_CONTROLLED_ACTIONS.get(kind)
    if spec is None:
        return {
            "mode": "upstream_readonly",
            "summary": "上游标准受控只读对象，无本地变更动作。",
            "businessSummaryZh": "上游系统同步只读对象，现场控制面不作修改。",
            "actions": [],
        }
    return spec
