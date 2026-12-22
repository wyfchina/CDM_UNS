"""生成受控 Excel 样例工作簿 data/golden/excel/work_order_import.xlsx。"""

from __future__ import annotations

from pathlib import Path

from openpyxl import Workbook


def build_work_order_workbook(output_path: Path) -> Path:
    """创建包含工单与冻结公差标准的受控 Excel 过渡输入样本。"""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()

    ws_orders = wb.active
    ws_orders.title = "WorkOrders"
    ws_orders.append(
        [
            "work_order_id",
            "revision",
            "work_order_code",
            "product_code",
            "product_sn_id",
            "product_sn",
            "target_quantity",
            "assigned_role_id",
            "bop_route_id",
            "bop_route_revision",
            "operation_def_id",
            "operation_def_revision",
            "standard_id",
            "standard_revision",
            "point_id",
            "work_point_code",
            "target_value",
            "lower_limit",
            "upper_limit",
            "engineering_unit",
            "material_lot_id",
            "material_lot_revision",
            "data_origin",
            "authority_status",
            "occurred_at",
        ]
    )
    ws_orders.append(
        [
            "wo-202612-001",
            "rev-001",
            "WO-202612-001",
            "SAT-THRUSTER-ASSY",
            "sn-thruster-0009",
            "SN-THRUSTER-0009",
            1,
            "role-tightening-03",
            "bop-sat-panel-01",
            "rev-002",
            "op-torque-seal-10",
            "rev-001",
            "std-torque-32nm",
            "rev-001",
            "pt-torque-nm",
            "WP-FLANGE-BOLT-01",
            32.0,
            30.5,
            33.5,
            "N·m",
            "lot-bolt-ti-8801",
            "rev-001",
            "synthetic_demo",
            "candidate_not_approved",
            "2026-12-16T01:10:00Z",
        ]
    )
    ws_orders.append(
        [
            "wo-202612-001",
            "rev-001",
            "WO-202612-001",
            "SAT-THRUSTER-ASSY",
            "sn-thruster-0009",
            "SN-THRUSTER-0009",
            1,
            "role-tightening-03",
            "bop-sat-panel-01",
            "rev-002",
            "op-torque-seal-10",
            "rev-001",
            "std-helium-leak-1e9",
            "rev-001",
            "pt-helium-leak-rate",
            "WP-SEAL-PORT-01",
            1.0e-9,
            0.0,
            5.0e-9,
            "Pa·m3/s",
            "lot-seal-o-2204",
            "rev-001",
            "synthetic_demo",
            "candidate_not_approved",
            "2026-12-16T01:10:00Z",
        ]
    )

    wb.save(output_path)
    return output_path


if __name__ == "__main__":
    target = Path(__file__).resolve().parents[1] / "data" / "golden" / "excel" / "work_order_import.xlsx"
    saved = build_work_order_workbook(target)
    print(f"Generated controlled Excel workbook: {saved}")
