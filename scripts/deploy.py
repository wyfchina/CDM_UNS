"""独立部署安装、升级、站点切换、备份与恢复命令行入口（PC-5）。

用法：
  python scripts/deploy.py install --profile profiles/deployment/customer-a-deployment.example.json \
      --deployment-root output/deployments/customer-a-local-01 --package-version 0.2.0
  python scripts/deploy.py upgrade --profile ... --deployment-root ... --package-version 0.3.0
  python scripts/deploy.py status --deployment-root ...
  python scripts/deploy.py activate-site --deployment-root ... --factory-id factory-a --site-id site-x
  python scripts/deploy.py backup --deployment-root ... --label manual
  python scripts/deploy.py restore --backup <backup-dir> --deployment-root <dir> [--master-key-file <key>]
  python scripts/deploy.py verify --deployment-root ...
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from control_plane.deployment import (
    DeploymentError,
    activate_deployment_site,
    backup_deployment,
    deployment_overview,
    install_deployment,
    restore_deployment,
    upgrade_deployment,
    verify_deployment,
)
from control_plane.version import APP_VERSION


def main() -> int:
    # Windows 中文路径/默认 GBK 控制台下显式切换 stdout/stderr 为 UTF-8，避免 JSON 输出乱码。
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="CDM/UNS 独立部署安装、升级、备份恢复命令行")
    sub = parser.add_subparsers(dest="command", required=True)

    p_install = sub.add_parser("install", help="在干净部署根安装候选版")
    p_install.add_argument("--profile", required=True)
    p_install.add_argument("--deployment-root", required=True)
    p_install.add_argument("--package-version", default=APP_VERSION)
    p_install.add_argument("--actor", default="platform-admin")

    p_upgrade = sub.add_parser("upgrade", help="升级部署包并执行迁移（拒绝降级）")
    p_upgrade.add_argument("--profile", required=True)
    p_upgrade.add_argument("--deployment-root", required=True)
    p_upgrade.add_argument("--package-version", required=True)
    p_upgrade.add_argument("--actor", default="platform-admin")

    p_status = sub.add_parser("status", help="查看部署清单与校验状态")
    p_status.add_argument("--deployment-root", required=True)

    p_site = sub.add_parser("activate-site", help="切换部署内活动工厂/站点")
    p_site.add_argument("--deployment-root", required=True)
    p_site.add_argument("--factory-id", required=True)
    p_site.add_argument("--site-id", required=True)
    p_site.add_argument("--actor", default="platform-admin")

    p_backup = sub.add_parser("backup", help="部署级备份（SQLite 在线备份 + 清单/站点配置）")
    p_backup.add_argument("--deployment-root", required=True)
    p_backup.add_argument("--label", default="manual")
    p_backup.add_argument("--actor", default="platform-admin")

    p_restore = sub.add_parser("restore", help="校验并恢复部署备份后验证健康")
    p_restore.add_argument("--backup", required=True)
    p_restore.add_argument("--deployment-root", required=True)
    p_restore.add_argument("--master-key-file", default=None)
    p_restore.add_argument("--actor", default="platform-admin")

    p_verify = sub.add_parser("verify", help="校验部署完整性/审计链/主密钥/单 SQLite 实例")
    p_verify.add_argument("--deployment-root", required=True)

    args = parser.parse_args()
    try:
        if args.command == "install":
            result = install_deployment(args.profile, args.deployment_root,
                                        package_version=args.package_version, actor=args.actor)
        elif args.command == "upgrade":
            result = upgrade_deployment(args.profile, args.deployment_root,
                                        package_version=args.package_version, actor=args.actor)
        elif args.command == "status":
            result = deployment_overview(args.deployment_root)
        elif args.command == "activate-site":
            result = activate_deployment_site(args.deployment_root, args.factory_id, args.site_id, actor=args.actor)
        elif args.command == "backup":
            result = backup_deployment(args.deployment_root, label=args.label, actor=args.actor)
        elif args.command == "restore":
            result = restore_deployment(args.backup, args.deployment_root,
                                        master_key_file=args.master_key_file, actor=args.actor)
        else:
            result = verify_deployment(args.deployment_root)
    except DeploymentError as exc:
        print(json.dumps({"ok": False, "errorCode": exc.code, "detail": exc.message}, ensure_ascii=True, indent=2))
        return 2
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"ok": False, "errorCode": "E_DEPLOYMENT_UNEXPECTED", "detail": str(exc)},
                         ensure_ascii=True, indent=2))
        return 3
    print(json.dumps(result, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())