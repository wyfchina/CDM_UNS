"""只读静态码表映射（Lookup Maps）。

仅用于设备原始代码/状态码向标准枚举及中文业务的查表解释，
严禁用于工艺公差 PASS/FAIL 判定或质量门放行裁决（公差判定唯一归属 profiles/tolerance.py）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


DEFAULT_LOOKUP_MAPS: dict[str, dict[str, dict[str, Any]]] = {
    "nutrunner_cycle_code": {
        "OK": {"standardCode": "CYCLE_OK", "label": "拧紧循环正常完成"},
        "NOK_TORQUE_HIGH": {"standardCode": "TORQUE_OVER_LIMIT", "label": "扭矩超上限"},
        "NOK_TORQUE_LOW": {"standardCode": "TORQUE_UNDER_LIMIT", "label": "扭矩欠拧"},
        "NOK_ANGLE": {"standardCode": "ANGLE_OUT_OF_RANGE", "label": "终转角越限"},
        "ABORTED": {"standardCode": "CYCLE_ABORTED", "label": "人工/急停中止"},
    },
    "helium_leak_alarm_code": {
        "NONE": {"standardCode": "NO_ALARM", "label": "无检漏报警"},
        "LEAK_EXCEED": {"standardCode": "LEAK_RATE_EXCEEDED", "label": "氦检漏率超标"},
        "VACUUM_TIMEOUT": {"standardCode": "PUMP_DOWN_TIMEOUT", "label": "抽真空超时"},
    },
    "material_lot_status_code": {
        "A": {"standardCode": "AVAILABLE", "label": "合格可用"},
        "Q": {"standardCode": "QUARANTINED", "label": "待检/隔离冻结"},
        "C": {"standardCode": "CONSUMED", "label": "已消耗实装"},
    },
}


@dataclass
class LookupMapRegistry:
    """不可变只读静态码表查询器。"""

    tables: dict[str, dict[str, dict[str, Any]]] = field(
        default_factory=lambda: {
            table_name: {k: dict(v) for k, v in entries.items()}
            for table_name, entries in DEFAULT_LOOKUP_MAPS.items()
        }
    )

    def list_tables(self) -> dict[str, dict[str, dict[str, Any]]]:
        """返回全部静态码表的只读副本。"""
        return {
            table_name: {k: dict(v) for k, v in entries.items()}
            for table_name, entries in self.tables.items()
        }

    def resolve(self, table_name: str, raw_code: str, *, default_label: str = "未映射原始码") -> dict[str, Any]:
        """将设备或上游原始码翻译为受控标准码与说明，未命中时显式标记 mapped=False。"""
        table = self.tables.get(table_name)
        if table is None:
            return {"mapped": False, "table": table_name, "rawCode": raw_code, "standardCode": raw_code, "label": default_label}
        entry = table.get(str(raw_code))
        if entry is None:
            return {"mapped": False, "table": table_name, "rawCode": raw_code, "standardCode": raw_code, "label": default_label}
        return {"mapped": True, "table": table_name, "rawCode": raw_code, **entry}
