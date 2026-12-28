"""离线全量契约与配置切换校验脚本。

执行内容：
1. 检查 core/ 零反向依赖（不导入 profiles/ledger/pipeline/adapters 与不硬编码测试站点名）；
2. 加载并元校验全部 JSON Schema Draft 2020-12；
3. 加载并校验 demo 与 test 两套完全隔离站点配置及内存依赖 DAG；
4. 验证 4 域 16 核心 CDM 对象与 8 类运行帧正例样本全部通过；
5. 验证全部反例样本（T02/T04/T05/T06/T07/T08/T09/身份/规范关系）按预期错误码拦截；
6. 验证受控 Excel 与 CSV 导入样本，结果输出至 output/contract_validation_report.json。
"""

from __future__ import annotations

import ast
import copy
import json
from pathlib import Path
import sys
from typing import Any

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from adapters.excel_importer import import_point_bindings_csv, import_work_orders_from_excel
from control_plane.integration import validate_authority_matrix
from core.config_loader import load_site_config
from core.governance import validate_governance
from core.identity import validate_identity
from core.relations import validate_canonical_relation, validate_canonical_relation_batch
from core.schema_loader import SchemaRegistryValidator
from core.uns_rules import parse_and_validate_topic, validate_topic_contract
from ledger.store import UnifiedLedgerStore, utc_now_rfc3339


def check_core_isolation() -> tuple[bool, list[str]]:
    """静态检查 core/ 目录零反向依赖与零现场/仿真工具硬编码。"""
    forbidden_modules = {"profiles", "ledger", "pipeline", "adapters", "control_plane", "scripts", "tests"}
    forbidden_literals = {"factory-a", "site-x", "factory-demo", "site-alpha", "role-tightening-03", "Facility", "vc_replay"}
    violations: list[str] = []

    for py_file in sorted((ROOT_DIR / "core").glob("*.py")):
        src = py_file.read_text(encoding="utf-8")
        tree = ast.parse(src, filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    if top in forbidden_modules:
                        violations.append(f"{py_file.name}: 禁止导入 {alias.name}")
            elif isinstance(node, ast.ImportFrom) and node.module:
                top = node.module.split(".")[0]
                if top in forbidden_modules:
                    violations.append(f"{py_file.name}: 禁止从 {node.module} 导入")
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                for lit in forbidden_literals:
                    if lit in node.value:
                        violations.append(f"{py_file.name}: 禁止硬编码现场标识 {lit!r}")
    return len(violations) == 0, violations


def check_object_schema_top_level_seal() -> tuple[bool, int, list[str]]:
    """静态检查全部对象 Schema 顶层封口与 allOf 分支防误写。"""
    schema_files = sorted((ROOT_DIR / "profiles" / "schemas" / "objects").glob("*.schema.json"))
    violations: list[str] = []
    for schema_file in schema_files:
        doc = json.loads(schema_file.read_text(encoding="utf-8"))
        if doc.get("unevaluatedProperties") is not False:
            violations.append(f"{schema_file.name}: 顶层缺少 unevaluatedProperties: false")
        if doc.get("additionalProperties") is False:
            violations.append(
                f"{schema_file.name}: 顶层禁止误写 additionalProperties: false（与 BaseEntity 组合会冲突）"
            )
        for index, branch in enumerate(doc.get("allOf") or []):
            if isinstance(branch, dict) and branch.get("additionalProperties") is False:
                violations.append(
                    f"{schema_file.name}: allOf[{index}] 分支禁止误写 additionalProperties: false（与 BaseEntity 组合会冲突）"
                )
    return len(schema_files) > 0 and len(violations) == 0, len(schema_files), violations


def run_validation() -> dict[str, Any]:
    """执行完整离线契约校验并生成报告字典。"""
    results: dict[str, Any] = {
        "generatedAt": utc_now_rfc3339(),
        "validationType": "offline_schema_config_and_golden_validation",
        "overall_passed": True,
        "checks": {},
    }

    def record(name: str, passed: bool, details: Any) -> None:
        results["checks"][name] = {"passed": passed, "details": details}
        if not passed:
            results["overall_passed"] = False

    # 1. Core 依赖隔离
    iso_ok, iso_violations = check_core_isolation()
    record("core_dependency_isolation", iso_ok, {"violations": iso_violations})

    # 2. Schema 加载与元校验
    schema_validator = SchemaRegistryValidator(ROOT_DIR / "profiles" / "schemas")
    record(
        "json_schema_registry",
        len(schema_validator.schema_keys) >= 30,
        {"loadedSchemaCount": len(schema_validator.schema_keys), "schemas": schema_validator.schema_keys},
    )

    # 2.2 全部对象 Schema 顶层防渗漏封口静态检查
    seal_ok, seal_count, seal_violations = check_object_schema_top_level_seal()
    record(
        "object_schema_top_level_seal",
        seal_ok,
        {"checkedObjectSchemas": seal_count, "violations": seal_violations},
    )

    # 2.1 v0.6 权威归属矩阵 12 条加载期静态强校验
    authority_matrix = json.loads(
        (ROOT_DIR / "profiles" / "authority" / "authority-matrix.example.json").read_text(encoding="utf-8")
    )
    matrix_rep = validate_authority_matrix(authority_matrix, schemas_root=ROOT_DIR / "profiles" / "schemas")
    record(
        "authority_matrix_static_gate",
        matrix_rep.passed,
        {"issues": [issue.to_dict() for issue in matrix_rep.issues]},
    )

    # 3. 规范关系注册表
    rel_registry = json.loads((ROOT_DIR / "profiles" / "canonical_relations.json").read_text(encoding="utf-8"))

    # 4. 多环境隔离现场配置（demo / test / vc）校验 + DAG 删除影响检查
    site_configs: dict[str, dict[str, Any]] = {}
    config_details: dict[str, Any] = {}
    config_ok = True
    for env_name in ("demo", "test", "vc"):
        cfg_path = ROOT_DIR / "data" / "sites" / env_name / "config.json"
        cfg, dag, rep = load_site_config(cfg_path)
        site_configs[env_name] = cfg
        del_rep = dag.check_delete_allowed("point:pt-torque-nm")
        dag_blocked_ok = not del_rep.passed and del_rep.has_code("E_CONFIG_DELETE_BLOCKED")
        env_ok = rep.passed and dag_blocked_ok
        if not env_ok:
            config_ok = False
        config_details[env_name] = {
            "configPassed": rep.passed,
            "dagDeleteGuardBlocked": dag_blocked_ok,
            "dependentsCount": len(dag.get_transitive_dependents("point:pt-torque-nm")),
            "issues": [i.to_dict() for i in rep.issues],
        }
    record("isolated_site_configs", config_ok, config_details)

    # 5. 正例 16 核心对象校验
    pos_objs_doc = json.loads((ROOT_DIR / "data" / "golden" / "positive" / "cdm_16_objects.json").read_text(encoding="utf-8"))
    obj_errors: list[Any] = []
    obj_kinds: list[str] = []
    for item in pos_objs_doc["objects"]:
        kind = item["kind"]
        obj_kinds.append(kind)
        id_rep = validate_identity(item)
        gov_rep = validate_governance(item["dataOrigin"], item["authorityStatus"], environment="test")
        sch_rep = schema_validator.validate(f"objects/{kind}.schema.json", item)
        for rep in (id_rep, gov_rep, sch_rep):
            if not rep.passed:
                obj_errors.append({"kind": kind, "id": item["id"], "issues": [i.to_dict() for i in rep.issues]})
    record(
        "positive_16_cdm_objects",
        len(obj_errors) == 0 and len(set(obj_kinds)) == 16,
        {"validatedCount": len(obj_kinds), "distinctKinds": len(set(obj_kinds)), "errors": obj_errors},
    )

    # 6. 正例 8 类运行帧与规范关系批次校验
    pos_rt_doc = json.loads((ROOT_DIR / "data" / "golden" / "positive" / "runtime_and_relations.json").read_text(encoding="utf-8"))
    rt_errors: list[Any] = []
    for frame in pos_rt_doc["runtimeFrames"]:
        sch_rep = schema_validator.validate(frame["schema"], frame["payload"])
        if not sch_rep.passed:
            rt_errors.append({"schema": frame["schema"], "issues": [i.to_dict() for i in sch_rep.issues]})
        if frame.get("topic"):
            _, top_rep = validate_topic_contract(
                frame["topic"],
                site_config=site_configs["test"],
                schema_version=frame["payload"].get("schemaVersion"),
                publisher_id=frame.get("publisherId"),
                point_ids=[frame["payload"]["pointId"]] if "pointId" in frame["payload"] else None,
            )
            if not top_rep.passed:
                rt_errors.append({"topic": frame["topic"], "issues": [i.to_dict() for i in top_rep.issues]})
    rel_rep = validate_canonical_relation_batch(pos_rt_doc["canonicalRelationBatch"], rel_registry)
    record(
        "positive_runtime_and_relations",
        len(rt_errors) == 0 and rel_rep.passed,
        {
            "runtimeFramesCount": len(pos_rt_doc["runtimeFrames"]),
            "runtimeErrors": rt_errors,
            "relationErrors": [i.to_dict() for i in rel_rep.issues],
        },
    )

    # 7. 反例 Golden Data 精准拦截校验
    neg_doc = json.loads((ROOT_DIR / "data" / "golden" / "negative" / "negative_cases.json").read_text(encoding="utf-8"))
    neg_failures: list[Any] = []
    total_neg = 0

    for case in neg_doc["topicNegativeCases"]:
        total_neg += 1
        _, rep = parse_and_validate_topic(case["topic"], is_publish=True)
        if rep.passed or not rep.has_code(case["expectedErrorCode"]):
            neg_failures.append({"caseId": case["caseId"], "expected": case["expectedErrorCode"], "got": [i.code for i in rep.issues]})

    for case in neg_doc["contractNegativeCases"]:
        total_neg += 1
        _, rep = validate_topic_contract(
            case["topic"],
            site_config=site_configs[case["site"]],
            schema_version=case.get("schemaVersion"),
            publisher_id=case.get("publisherId"),
            point_ids=case.get("pointIds"),
        )
        if rep.passed or not rep.has_code(case["expectedErrorCode"]):
            neg_failures.append({"caseId": case["caseId"], "expected": case["expectedErrorCode"], "got": [i.code for i in rep.issues]})

    for case in neg_doc["governanceNegativeCases"]:
        total_neg += 1
        rep = validate_governance(
            case["dataOrigin"],
            case["authorityStatus"],
            environment=case.get("environment"),
            event_type=case.get("eventType"),
            namespace=case.get("namespace"),
        )
        if rep.passed or not rep.has_code(case["expectedErrorCode"]):
            neg_failures.append({"caseId": case["caseId"], "expected": case["expectedErrorCode"], "got": [i.code for i in rep.issues]})

    for case in neg_doc["identityNegativeCases"]:
        total_neg += 1
        rep = validate_identity(case["identity"])
        if rep.passed or not rep.has_code(case["expectedErrorCode"]):
            neg_failures.append({"caseId": case["caseId"], "expected": case["expectedErrorCode"], "got": [i.code for i in rep.issues]})

    for case in neg_doc["relationNegativeCases"]:
        total_neg += 1
        case_registry = rel_registry
        if case["expectedErrorCode"] == "E_REL_NOT_APPROVED_FOR_OFFICIAL_WRITE":
            family = case["edge"].get("relationFamily")
            family_spec = rel_registry.get("relationFamilies", {}).get(family)
            if isinstance(family_spec, dict) and family_spec.get("writeStatus") == "approved":
                # 原始反例绑定的候选关系已转正；按单测同一口径在拷贝注册表中注入 pendingReview 以继续验证门禁。
                case_registry = copy.deepcopy(rel_registry)
                case_registry["relationFamilies"][family]["writeStatus"] = "pendingReview"
        rep = validate_canonical_relation(case["edge"], case_registry, write_zone="official")
        if rep.passed or not rep.has_code(case["expectedErrorCode"]):
            neg_failures.append({"caseId": case["caseId"], "expected": case["expectedErrorCode"], "got": [i.code for i in rep.issues]})

    record(
        "negative_golden_interceptions",
        len(neg_failures) == 0,
        {"totalNegativeCases": total_neg, "failures": neg_failures},
    )

    # 8. 受控 Excel 与 CSV 导入校验
    csv_records, csv_rep = import_point_bindings_csv(ROOT_DIR / "data" / "golden" / "excel" / "point_bindings.csv")
    ledger = UnifiedLedgerStore(":memory:")
    try:
        orders, xl_rep = import_work_orders_from_excel(
            ROOT_DIR / "data" / "golden" / "excel" / "work_order_import.xlsx",
            site_config=site_configs["test"],
            ledger=ledger,
            schema_validator=schema_validator,
            relation_registry=rel_registry,
        )
        record(
            "controlled_excel_csv_import",
            csv_rep.passed and xl_rep.passed and len(csv_records) == 4 and len(orders) == 1,
            {
                "csvRows": len(csv_records),
                "importedWorkOrders": len(orders),
                "csvIssues": [i.to_dict() for i in csv_rep.issues],
                "excelIssues": [i.to_dict() for i in xl_rep.issues],
            },
        )
    finally:
        ledger.close()

    return results


if __name__ == "__main__":
    report = run_validation()
    out_path = ROOT_DIR / "output" / "contract_validation_report.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"Contract validation overall_passed={report['overall_passed']}")
    for name, block in report["checks"].items():
        status = "PASS" if block["passed"] else "FAIL"
        print(f"  [{status}] {name}")
    print(f"Report written to: {out_path}")
    sys.exit(0 if report["overall_passed"] else 1)
