"""Pytest 共享测试夹具。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from core.config_loader import load_site_config
from core.schema_loader import SchemaRegistryValidator
from ledger.store import UnifiedLedgerStore

ROOT_DIR = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="session")
def schema_validator() -> SchemaRegistryValidator:
    return SchemaRegistryValidator(ROOT_DIR / "profiles" / "schemas")


@pytest.fixture(scope="session")
def relation_registry() -> dict:
    return json.loads((ROOT_DIR / "profiles" / "canonical_relations.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="session")
def test_site_config() -> dict:
    cfg, _, rep = load_site_config(ROOT_DIR / "data" / "sites" / "test" / "config.json")
    assert rep.passed
    return cfg


@pytest.fixture(scope="session")
def demo_site_config() -> dict:
    cfg, _, rep = load_site_config(ROOT_DIR / "data" / "sites" / "demo" / "config.json")
    assert rep.passed
    return cfg


@pytest.fixture()
def ledger(tmp_path: Path) -> UnifiedLedgerStore:
    store = UnifiedLedgerStore(tmp_path / "test_ledger.db")
    yield store
    store.close()
