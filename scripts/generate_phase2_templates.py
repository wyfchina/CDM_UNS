"""生成业务方 Pilot 工位真表字段确权 Excel 评审模板（data/templates/pilot_owner_review_template.xlsx）。"""

from __future__ import annotations

from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill


def build_pilot_review_template(output_path: Path) -> Path:
    """创建包含 4 个结构化工作表的业务方评审 Excel 模板。"""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    header_fill = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True)

    def style_header(ws) -> None:
        for cell in ws[1]:
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

    # Sheet 1: 01_业务决策DEC
    ws1 = wb.active
    ws1.title = "01_业务决策DEC"
    ws1.append(["决策编号", "待裁决主题", "技术建议基线（预填）", "当前状态", "业务裁决结论(同意/修改)", "决策Owner姓名", "签署日期"])
    ws1.append(["DEC-01", "工单版本冻结方式", "方案C：引用受控kind+id+revision并固化公差上下限快照到工单", "candidate_not_approved", "", "工艺/计划Owner", ""])
    ws1.append(["DEC-02", "主数据权威源与发布白名单", "PLM管工艺基线；MES释单与报执行；QMS独占质量门放行；时序库禁发", "candidate_not_approved", "", "PLM/ERP/MES/QMS管护人", ""])
    ws1.append(["DEC-03", "首期追溯最小颗粒度", "工单 + 产品SN + 工序 + 作业点编码(workPointCode) + 关键物料批次", "candidate_not_approved", "", "质量/制造Owner", ""])
    ws1.append(["DEC-04", "试点工位与换机映射", "路径绑ManufacturingRole(role-tightening-03)，换机改有效期映射", "candidate_not_approved", "", "设备/工艺Owner", ""])
    style_header(ws1)

    # Sheet 2: 02_权威源与发布白名单
    ws2 = wb.create_sheet("02_权威源与发布白名单")
    ws2.append(["业务域", "CDM核心对象", "建议创建方", "建议批准方", "UNS授权发布方", "严禁发布方", "业务确认(是/否)", "备注"])
    rows_sor = [
        ("域A 范围与资产", "ManufacturingRole / PhysicalAsset / PointBinding", "工程账本 / EAM", "工艺 / 设备", "ot_edge_gateway", "iotdb_writer, projection_readonly", "", ""),
        ("域B 工艺与工单", "BOPRoute / OperationDefinition / ProcessStandard", "PLM", "PLM / 工艺总师", "plm_governance_service", "edge_app, iotdb_writer", "", ""),
        ("域B 工艺与工单", "WorkOrder", "ERP / SC Plan", "MES / 计划", "mes_publisher, erp_publisher, excel_adapter", "iotdb_writer, projection_readonly", "", ""),
        ("域C 现场执行", "ProductSN / OperationExecution / MaterialLot / ProcessParameterRecord", "MES / WMS / EdgeApp", "MES", "edge_app_publisher, mes_publisher", "plm_publisher, qms_publisher, iotdb_writer", "", ""),
        ("域D 质量与实装", "InspectionRecord / Nonconformance / QualityGateRelease / AsBuiltRelation", "QMS / MES", "QMS 独占放行", "qms_publisher（NCR可含MES）", "mes_publisher禁止发QualityGateReleased", "", ""),
    ]
    for r in rows_sor:
        ws2.append(list(r))
    style_header(ws2)

    # Sheet 3: 03_Pilot工位真表字段映射
    ws3 = wb.create_sheet("03_Pilot工位真表字段映射")
    ws3.append(["所属单据", "CDM标准字段", "数据类型", "业务含义与示例", "现场源系统/Excel表名", "现场真表实际列名", "转换或单位备注", "确认状态"])
    rows_fields = [
        ("WorkOrder", "workOrderCode", "string", "车间工单号，如 WO-202612-001", "", "", "", "candidate_not_approved"),
        ("WorkOrder", "productCode", "string", "产品图号，如 SAT-THRUSTER-ASSY", "", "", "", "candidate_not_approved"),
        ("ProductSN", "productSn", "string", "单件序列号，如 SN-THRUSTER-0009", "", "", "", "candidate_not_approved"),
        ("BOPRoute", "adoptedBopRouteRef", "kind+id+revision", "受控工艺路线编号及修订号", "", "", "", "candidate_not_approved"),
        ("ProcessStandard", "lowerLimit / upperLimit", "number", "拧紧扭矩或检漏率公差上下限", "", "", "", "candidate_not_approved"),
        ("OperationExecution", "workPointCode", "string", "作业点编码，如 WP-FLANGE-BOLT-01", "", "", "", "candidate_not_approved"),
        ("DataPointDefinition", "pt-torque-nm / pt-helium-leak-rate", "float", "扭矩(N·m)与氦检漏率(Pa·m3/s)测点", "", "", "", "candidate_not_approved"),
        ("MaterialLot", "materialLotRef", "kind+id+revision", "装入关键子件物料批次及数量", "", "", "", "candidate_not_approved"),
    ]
    for r in rows_fields:
        ws3.append(list(r))
    style_header(ws3)

    # Sheet 4: 04_单件质量包证据清单
    ws4 = wb.create_sheet("04_单件质量包证据清单")
    ws4.append(["序号", "质量包内容项", "来源对象", "是否强制必含", "质量Owner确认", "备注"])
    rows_pkg = [
        (1, "工单与冻结工艺路线/公差标准版本号", "WorkOrder + BOPRoute + ProcessStandard", "是", "", ""),
        (2, "关键作业点过程参数实测值与PASS/FAIL结论", "ProcessParameterRecord", "是", "", ""),
        (3, "设备发生/网关接收双时间与过程曲线索引", "ProcessParameterRecord.iotdbPointer", "是", "", ""),
        (4, "实装关键物料批次与数量关联谱系", "AsBuiltRelation + MaterialLot", "是", "", ""),
        (5, "超差异常闭环(NCR)与QMS质量门放行签核", "Nonconformance + QualityGateRelease", "是", "", ""),
    ]
    for r in rows_pkg:
        ws4.append(list(r))
    style_header(ws4)

    for ws in wb.worksheets:
        for col in ws.columns:
            max_len = max(len(str(c.value or "")) for c in col)
            ws.column_dimensions[col[0].column_letter].width = min(max(max_len + 6, 16), 48)

    wb.save(output_path)
    return output_path


if __name__ == "__main__":
    target = Path(__file__).resolve().parents[1] / "data" / "templates" / "pilot_owner_review_template.xlsx"
    saved = build_pilot_review_template(target)
    print(f"Generated Pilot owner review template: {saved}")
