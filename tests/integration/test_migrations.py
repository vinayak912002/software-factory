"""Alembic upgrade/downgrade against a real PostgreSQL 17 (E0-S3-T2).

Opt-in: set ``FACTORY_TEST_DATABASE_URL`` to a PostgreSQL database that holds none of
the factory's tables. The test creates and drops them, so it never runs against
``DATABASE_URL`` by accident, and refuses to start if any factory table already exists.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, inspect, text

from factory.db import metadata

TEST_URL_ENV_VAR = "FACTORY_TEST_DATABASE_URL"
ALEMBIC_INI = Path(__file__).resolve().parents[2] / "src" / "factory" / "db" / "alembic.ini"

pytestmark = pytest.mark.skipif(
    not os.environ.get(TEST_URL_ENV_VAR), reason=f"{TEST_URL_ENV_VAR} not set"
)


@pytest.fixture
def engine(monkeypatch: pytest.MonkeyPatch) -> Iterator[Engine]:
    url = os.environ[TEST_URL_ENV_VAR]
    monkeypatch.setenv("DATABASE_URL", url)
    eng = create_engine(url)
    existing = set(inspect(eng).get_table_names()) & set(metadata.tables)
    if existing:
        pytest.fail(f"refusing to run: factory tables already exist: {sorted(existing)}")
    yield eng
    eng.dispose()


def _factory_tables(engine: Engine) -> set[str]:
    return set(inspect(engine).get_table_names()) & set(metadata.tables)


def test_upgrade_creates_all_tables_and_downgrade_drops_them(engine: Engine) -> None:
    cfg = Config(str(ALEMBIC_INI))
    command.upgrade(cfg, "head")
    try:
        assert _factory_tables(engine) == set(metadata.tables)
        with engine.connect() as conn:
            assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar() == "0001"
            rows = conn.execute(
                text(
                    "SELECT conname::text, confdeltype::text FROM pg_constraint "
                    "WHERE contype = 'f' AND connamespace = 'public'::regnamespace"
                )
            ).all()
        rules = {str(name): str(rule) for name, rule in rows}
        assert rules["fk_events_run_id_runs"] == "r"
        assert rules["fk_session_records_task_id_tasks"] == "r"
        assert rules["fk_tasks_story_id_stories"] == "c"
        assert sum(1 for rule in rules.values() if rule == "r") == 12
    finally:
        command.downgrade(cfg, "-1")
    assert _factory_tables(engine) == set()
