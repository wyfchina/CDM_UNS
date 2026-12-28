"""第 1 层共享规则核心（core/）与第 2/3 层离线契约单元测试。"""

from __future__ import annotations

import copy

from core.config_loader import build_config_dag, validate_site_config
from core.envelope import validate_cloudevent_envelope
from core.errors import (
    E_CONFIG_DELETE_BLOCKED,
    E_GOV_BASELINE_ORIGIN_FORBIDDEN,
    E_GOV_DEMO_APPROVED_FORBIDDEN,
    E_GOV_PROD_ENV_ORIGIN_MISMATCH,
    E_GOV_PUBLISHER_UNAUTHORIZED,
    E_ID_DYNAMIC_ALIAS,
    E_ID_MISSING_MAPPING_REF,
    E_ID_REVISION_TYPE,
    E_ID_VERSION_CONFUSION,
    E_POINT_UNREGISTERED,
    E_REL_BROAD_RELATION_FORBIDDEN,
    E_REL_CARDINALITY_CONFLICT,
    E_REL_DUPLICATE_EDGE,
    E_REL_ENDPOINT_MISMATCH,
    E_REL_LEGACY_ID_FORBIDDEN,
    E_REL_NOT_APPROVED_FOR_OFFICIAL_WRITE,
    E_SCHEMA_VERSION_MISMATCH,
    E_TIME_MISSING_TZ,
    E_TOPIC_EMPTY_SEGMENT,
    E_TOPIC_RESERVED_DOLLAR,
    E_TOPIC_SPARKPLUG_ENV_PREFIX,
    E_TOPIC_SPARKPLUG_VERSION_SUFFIX,
    E_TOPIC_WHITESPACE,
    E_TOPIC_WILDCARD_FORBIDDEN,
    W_TIME_CLOCK_SKEW,
)
from core.governance import validate_governance, validate_three_timestamps
from core.identity import compare_revisions, validate_identity
from core.relations import validate_canonical_relation, validate_canonical_relation_batch
from core.uns_rules import parse_and_validate_topic, validate_topic_contract


def test_identity_validation_and_revision_order() -> None:
    ok = validate_identity(
        {
            "kind": "ProcessStandard",
            "id": "std-torque-32nm",
            "revision": "rev-002",
            "externalVersion": "PLM-V2",
            "mappingRef": "map-plm-v1",
        }
    )
    assert ok.passed

    assert validate_identity({"kind": "ProcessStandard", "id": "std-1", "revision": "latest"}).has_code(E_ID_DYNAMIC_ALIAS)
    assert validate_identity({"kind": "ProcessStandard", "id": "std-1", "revision": 2}).has_code(E_ID_REVISION_TYPE)
    assert validate_identity({"kind": "ProcessStandard", "id": "std-1", "version": "1.0"}).has_code(E_ID_VERSION_CONFUSION)
    assert validate_identity(
        {"kind": "ProcessStandard", "id": "std-1", "revision": "rev-001", "externalVersion": "1.0"}
    ).has_code(E_ID_MISSING_MAPPING_REF)

    assert compare_revisions("rev-001", "rev-002") == -1
    assert compare_revisions("rev-010", "rev-002") == 1
    assert compare_revisions("1.2.0", "1.10.0") == -1


def test_t04_t08_uns_and_sparkplug_topic_rules() -> None:
    # 合法 3 类 UNS + 1 类原生 Sparkplug
    for topic, expected_ns in (
        ("test/engineering/cdm-uns-pilot/baseline-gate/EngineeringBaselineApproved/v1", "engineering"),
        ("test/uns/factory-a/site-x/business/production/WorkOrderReleased/v1", "business"),
        ("test/uns/factory-a/site-x/area-a/line-1/station-3/role-tightening-03/metric/v1", "telemetry"),
        ("spBv1.0/factory-a/DDATA/edge-03/nutrunner-07", "sparkplug"),
    ):
        parsed, rep = parse_and_validate_topic(topic, is_publish=True)
        assert rep.passed, f"{topic} 应校验通过: {rep.issues}"
        assert parsed is not None and parsed.namespace == expected_ns

    # T04 非法字符/结构
    assert parse_and_validate_topic("test/uns/factory-a//area/wc/wu/asset/metric/v1")[1].has_code(E_TOPIC_EMPTY_SEGMENT)
    assert parse_and_validate_topic("test/uns/factory-a/site x/business/production/WorkOrderReleased/v1")[1].has_code(E_TOPIC_WHITESPACE)
    assert parse_and_validate_topic("test/uns/factory-a/site-x/area-a/line-1/station-3/+/metric/v1", is_publish=True)[1].has_code(E_TOPIC_WILDCARD_FORBIDDEN)
    assert parse_and_validate_topic("$SYS/brokers/clients")[1].has_code(E_TOPIC_RESERVED_DOLLAR)

    # T08 Sparkplug 禁止前置环境与后缀版本
    assert parse_and_validate_topic("test/spBv1.0/factory-a/DDATA/edge-03/dev-1")[1].has_code(E_TOPIC_SPARKPLUG_ENV_PREFIX)
    assert parse_and_validate_topic("spBv1.0/factory-a/DDATA/edge-03/v1")[1].has_code(E_TOPIC_SPARKPLUG_VERSION_SUFFIX)


def test_t05_t07_t09_topic_contract_gates(test_site_config: dict) -> None:
    metric_topic = "test/uns/factory-a/site-x/area-a/line-1/station-3/role-tightening-03/metric/v1"
    wo_topic = "test/uns/factory-a/site-x/business/production/WorkOrderReleased/v1"

    # T05: 错误 schemaVersion
    _, rep_t05 = validate_topic_contract(
        metric_topic, site_config=test_site_config, schema_version="9.0.0", publisher_id="simulator_edge"
    )
    assert rep_t05.has_code(E_SCHEMA_VERSION_MISMATCH)

    # T07: 禁发方 iotdb_writer 试图发布工单事件
    _, rep_t07 = validate_topic_contract(
        wo_topic, site_config=test_site_config, schema_version="0.3.0", publisher_id="iotdb_writer"
    )
    assert rep_t07.has_code(E_GOV_PUBLISHER_UNAUTHORIZED)

    # T09: 未登记 pointId
    _, rep_t09 = validate_topic_contract(
        metric_topic,
        site_config=test_site_config,
        schema_version="0.3.0",
        publisher_id="simulator_edge",
        point_ids=["pt-unregistered-xyz"],
    )
    assert rep_t09.has_code(E_POINT_UNREGISTERED)


def test_t06_governance_and_t10_timestamps(test_site_config: dict) -> None:
    # T06: synthetic_demo / simulation 禁止 approved 或发布 EngineeringBaselineApproved
    assert validate_governance("synthetic_demo", "approved", environment="test").has_code(E_GOV_DEMO_APPROVED_FORBIDDEN)
    assert validate_governance("simulation", "candidate_not_approved", environment="test", event_type="EngineeringBaselineApproved").has_code(E_GOV_BASELINE_ORIGIN_FORBIDDEN)
    assert validate_governance("synthetic_demo", "candidate_not_approved", environment="prod").has_code(E_GOV_PROD_ENV_ORIGIN_MISMATCH)

    # CloudEvent 信封级 T06 检查
    bad_ce = {
        "specversion": "1.0",
        "id": "evt-bad-01",
        "source": "plm_governance_service",
        "type": "cdm.uns.engineering.EngineeringBaselineApproved",
        "time": "2026-12-16T01:00:00Z",
        "subject": "Baseline/b-1/rev-001",
        "dataorigin": "synthetic_demo",
        "authoritystatus": "approved",
        "schemaversion": "0.3.0",
        "idempotencykey": "EngineeringBaselineApproved:b-1:rev-001",
        "environment": "test",
        "data": {},
    }
    ce_rep = validate_cloudevent_envelope(
        bad_ce,
        topic="test/engineering/cdm-uns-pilot/baseline-gate/EngineeringBaselineApproved/v1",
        publisher_id="plm_governance_service",
        site_config=test_site_config,
    )
    assert not ce_rep.passed
    assert ce_rep.has_code(E_GOV_DEMO_APPROVED_FORBIDDEN)
    assert ce_rep.has_code(E_GOV_BASELINE_ORIGIN_FORBIDDEN)

    # 缺时区时间戳拒收
    _, missing_tz_rep = validate_three_timestamps("2026-12-16T01:00:00", "2026-12-16T01:00:01Z")
    assert missing_tz_rep.has_code(E_TIME_MISSING_TZ)

    # T10 时钟偏差超阈值：保留两端时间戳并标 CLOCK_SKEW_EXCEEDED + 告警
    meta, skew_rep = validate_three_timestamps(
        "2026-12-16T01:00:00Z",
        "2026-12-16T01:00:25Z",
        "2026-12-16T01:00:25.100Z",
        max_clock_skew_ms=5000,
    )
    assert skew_rep.passed
    assert skew_rep.has_code(W_TIME_CLOCK_SKEW)
    assert meta["timeQualityStatus"] == "CLOCK_SKEW_EXCEEDED"
    assert meta["clockSkewMs"] == 25000
    assert meta["occurredAt"] == "2026-12-16T01:00:00Z"
    assert meta["receivedAt"] == "2026-12-16T01:00:25Z"


def test_canonical_relations_five_rules_and_config_dag(
    relation_registry: dict,
    test_site_config: dict,
    demo_site_config: dict,
) -> None:
    # 5 条关系规则反例
    assert validate_canonical_relation(
        {
            "relationId": "ER-012",
            "relationFamily": "ROLE_BOUND_TO_ASSET",
            "source": {"kind": "ManufacturingRole", "id": "role-tightening-03", "revision": "rev-001"},
            "target": {"kind": "PhysicalAsset", "id": "asset-nutrunner-07", "revision": "rev-001"},
        },
        relation_registry,
    ).has_code(E_REL_LEGACY_ID_FORBIDDEN)

    assert validate_canonical_relation(
        {
            "relationFamily": "includesMember",
            "source": {"kind": "BOPRoute", "id": "bop-1", "revision": "rev-001"},
            "target": {"kind": "OperationDefinition", "id": "op-1", "revision": "rev-001"},
        },
        relation_registry,
    ).has_code(E_REL_BROAD_RELATION_FORBIDDEN)

    pending_registry = copy.deepcopy(relation_registry)
    pending_registry["relationFamilies"]["PENDING_REVIEW_TEST_RELATION"] = {
        "description": "仅用于验证未审批候选关系阻断写入的测试关系",
        "writeStatus": "pendingReview",
        "cardinality": "many_to_one",
        "approvedEndpointPairs": [
            {"sourceKind": "OperationExecution", "targetKind": "OperationDefinition"}
        ],
    }
    assert validate_canonical_relation(
        {
            "relationFamily": "PENDING_REVIEW_TEST_RELATION",
            "source": {"kind": "OperationExecution", "id": "exec-1", "revision": "rev-001"},
            "target": {"kind": "OperationDefinition", "id": "op-1", "revision": "rev-001"},
        },
        pending_registry,
        write_zone="official",
    ).has_code(E_REL_NOT_APPROVED_FOR_OFFICIAL_WRITE)

    assert validate_canonical_relation(
        {
            "relationFamily": "WORK_ORDER_ADOPTS_BOP",
            "source": {"kind": "WorkOrder", "id": "wo-1", "revision": "rev-001"},
            "target": {"kind": "PhysicalAsset", "id": "asset-1", "revision": "rev-001"},
        },
        relation_registry,
    ).has_code(E_REL_ENDPOINT_MISMATCH)

    # 规则 5：重复边与 many_to_one 基数冲突拦截
    dup_rep = validate_canonical_relation_batch(
        [
            {
                "relationFamily": "WORK_ORDER_ADOPTS_BOP",
                "source": {"kind": "WorkOrder", "id": "wo-1", "revision": "rev-001"},
                "target": {"kind": "BOPRoute", "id": "bop-1", "revision": "rev-001"},
            },
            {
                "relationFamily": "WORK_ORDER_ADOPTS_BOP",
                "source": {"kind": "WorkOrder", "id": "wo-1", "revision": "rev-001"},
                "target": {"kind": "BOPRoute", "id": "bop-1", "revision": "rev-001"},
            },
        ],
        relation_registry,
    )
    assert dup_rep.has_code(E_REL_DUPLICATE_EDGE)

    card_rep = validate_canonical_relation_batch(
        [
            {
                "relationFamily": "WORK_ORDER_ADOPTS_BOP",
                "source": {"kind": "WorkOrder", "id": "wo-1", "revision": "rev-001"},
                "target": {"kind": "BOPRoute", "id": "bop-1", "revision": "rev-001"},
            },
            {
                "relationFamily": "WORK_ORDER_ADOPTS_BOP",
                "source": {"kind": "WorkOrder", "id": "wo-1", "revision": "rev-001"},
                "target": {"kind": "BOPRoute", "id": "bop-2", "revision": "rev-001"},
            },
        ],
        relation_registry,
    )
    assert card_rep.has_code(E_REL_CARDINALITY_CONFLICT)

    # 两套隔离配置与 DAG 删除保护
    assert test_site_config["enterprise"] != demo_site_config["enterprise"]
    assert validate_site_config(test_site_config).passed
    assert validate_site_config(demo_site_config).passed
    dag = build_config_dag(test_site_config)
    del_rep = dag.check_delete_allowed("asset:asset-nutrunner-07")
    assert not del_rep.passed and del_rep.has_code(E_CONFIG_DELETE_BLOCKED)
