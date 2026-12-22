"""运行连接器契约测试集并导出 JSON 报告。

示例（本地模拟器，含 MQTT）：
  .venv\\Scripts\\python.exe scripts\\run_contract_tests.py \\
      --env-file profiles/contract/environment.example.json \\
      --with-mqtt --output docs/evidence/PC-2/contract-report.json

示例（客户环境，凭据从环境变量读取）：
  set CDM_UNS_CONTRACT_API_KEY=*** && .venv\\Scripts\\python.exe scripts\\run_contract_tests.py \\
      --env-file profiles/contract/environment.customer.example.json \\
      --output contract-report-customer.json
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from contract_tests.suite import ContractEnvironment, ContractTestSuite, load_environment_config  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="CDM/UNS 连接器契约测试集（REST/MQTT/控制面）")
    parser.add_argument("--env-file", help="环境配置文件路径（JSON），例如 profiles/contract/environment.example.json")
    parser.add_argument("--base-url", help="覆盖环境配置中的被测 Base URL")
    parser.add_argument("--api-key", help="覆盖 API 凭据")
    parser.add_argument("--api-key-header", help="覆盖 API 凭据请求头名称（默认 Authorization）")
    parser.add_argument("--auth-scheme", help="覆盖 Authorization 方案（默认 Bearer）")
    parser.add_argument("--expired-api-key", help="覆盖失效凭据（用于 CT-REST-07）")
    parser.add_argument("--environment-id", help="覆盖报告中的环境标识")
    parser.add_argument("--no-admin", action="store_true", help="目标环境未启用模拟器管理面（跳过故障注入/reset 用例）")
    parser.add_argument("--with-mqtt", action="store_true", help="启用 MQTT 契约用例（CT-MQTT-01..04）")
    parser.add_argument("--mqtt-host", help="覆盖 MQTT Broker 主机")
    parser.add_argument("--mqtt-port", type=int, help="覆盖 MQTT Broker 端口")
    parser.add_argument("--mqtt-username", help="覆盖 MQTT 订阅用户名")
    parser.add_argument("--mqtt-password", help="覆盖 MQTT 订阅密码")
    parser.add_argument("--mqtt-topic-prefix", help="覆盖 MQTT 站点 Topic 前缀")
    parser.add_argument("--site-config", help="客户站点配置文件路径（用于信封 Topic 契约校验）")
    parser.add_argument("--output", help="JSON 报告输出路径；不提供则打印到标准输出")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    env = load_environment_config(args.env_file) if args.env_file else ContractEnvironment()
    if args.base_url:
        env.base_url = args.base_url.rstrip("/")
    if args.api_key is not None:
        env.api_key = args.api_key
    if args.api_key_header:
        env.api_key_header = args.api_key_header
    if args.auth_scheme:
        env.auth_scheme = args.auth_scheme
    if args.expired_api_key is not None:
        env.expired_api_key = args.expired_api_key
    if args.environment_id:
        env.environment_id = args.environment_id
    if args.no_admin:
        env.admin_enabled = False
    if args.with_mqtt:
        env.mqtt_enabled = True
    if args.mqtt_host:
        env.mqtt_host = args.mqtt_host
    if args.mqtt_port is not None:
        env.mqtt_port = args.mqtt_port
    if args.mqtt_username:
        env.mqtt_username = args.mqtt_username
    if args.mqtt_password:
        env.mqtt_password = args.mqtt_password
    if args.mqtt_topic_prefix:
        env.mqtt_topic_prefix = args.mqtt_topic_prefix.rstrip("/")
    if args.site_config:
        env.customer_site_config = args.site_config

    report = ContractTestSuite(env).run()
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        output_path = Path(args.output)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(rendered + "\n", encoding="utf-8")
        summary = report["summary"]
        print(f"contract report written: {output_path} "
              f"(total={summary['total']} passed={summary['passed']} failed={summary['failed']} skipped={summary['skipped']})")
    else:
        print(rendered)
    return 0 if report["summary"]["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())