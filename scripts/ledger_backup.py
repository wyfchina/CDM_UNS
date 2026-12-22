"""账本备份/恢复/校验命令行入口。

用法：
  python scripts/ledger_backup.py backup  --db output/runtime/test_ledger.db
  python scripts/ledger_backup.py restore --backup <备份文件> --db output/runtime/test_ledger.db
  python scripts/ledger_backup.py verify  --db output/runtime/test_ledger.db
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from ledger.backup import backup_database, restore_database, verify_database


def main() -> int:
    parser = argparse.ArgumentParser(description="CDM/UNS 账本 SQLite 备份、恢复与校验")
    sub = parser.add_subparsers(dest="command", required=True)
    p_backup = sub.add_parser("backup", help="使用 SQLite backup API 生成备份")
    p_backup.add_argument("--db", required=True)
    p_backup.add_argument("--out", default=None)
    p_backup.add_argument("--label", default="backup")
    p_restore = sub.add_parser("restore", help="校验完整性后恢复备份")
    p_restore.add_argument("--backup", required=True)
    p_restore.add_argument("--db", required=True)
    p_verify = sub.add_parser("verify", help="执行 integrity_check 与冒烟统计")
    p_verify.add_argument("--db", required=True)
    args = parser.parse_args()

    if args.command == "backup":
        result = backup_database(args.db, args.out, label=args.label)
    elif args.command == "restore":
        result = restore_database(args.backup, args.db)
    else:
        result = verify_database(args.db)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())