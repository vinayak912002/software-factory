"""Alembic upgrade/downgrade against a real PostgreSQL 17 (E0-S3-T2, E1-S7-T2, E1-S8-T1).

Opt-in: set ``FACTORY_TEST_DATABASE_URL`` to a PostgreSQL database that holds none of
the factory's tables. The test creates and drops them, so it never runs against
``DATABASE_URL`` by accident, and refuses to start if any factory table already exists.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, inspect, text
from sqlalchemy.exc import DataError, IntegrityError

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


def _version(engine: Engine) -> str | None:
    with engine.connect() as conn:
        return conn.execute(text("SELECT version_num FROM alembic_version")).scalar()


def test_upgrade_creates_all_tables_and_downgrade_drops_them(engine: Engine) -> None:
    cfg = Config(str(ALEMBIC_INI))
    command.upgrade(cfg, "head")
    try:
        assert _factory_tables(engine) == set(metadata.tables)
        assert _version(engine) == "0008"
        with engine.connect() as conn:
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
        assert rules["fk_attempts_reset_by_escalations"] == "c"
        assert sum(1 for rule in rules.values() if rule == "r") == 12
        seq = {c["name"]: c for c in inspect(engine).get_columns("session_records")}["seq"]
        assert seq["nullable"] is False
        uniques = inspect(engine).get_unique_constraints("session_records")
        assert {"name": "uq_session_records_story_id_seq", "column_names": ["story_id", "seq"]} in [
            {"name": u["name"], "column_names": u["column_names"]} for u in uniques
        ]

        for table in ("events", "session_records"):
            columns = {c["name"]: c for c in inspect(engine).get_columns(table)}
            assert columns["trace_id"]["nullable"] is False, table
        source = {c["name"]: c for c in inspect(engine).get_columns("attempts")}["source"]
        assert source["nullable"] is False
        key = ["task_id", "check_name", "fingerprint", "source"]
        assert {
            "name": "uq_attempts_task_id_check_name_fingerprint_source",
            "column_names": key,
        } in [
            {"name": u["name"], "column_names": u["column_names"]}
            for u in inspect(engine).get_unique_constraints("attempts")
        ]

        session = {c["name"]: c for c in inspect(engine).get_columns("costs")}["session"]
        assert session["nullable"] is False
        assert {"name": "uq_costs_session", "column_names": ["session"]} in [
            {"name": u["name"], "column_names": u["column_names"]}
            for u in inspect(engine).get_unique_constraints("costs")
        ]

        attempts = {c["name"] for c in inspect(engine).get_columns("attempts")}
        assert "reset_by" in attempts
        assert {"name": "uq_decisions_escalation_id", "column_names": ["escalation_id"]} in [
            {"name": u["name"], "column_names": u["column_names"]}
            for u in inspect(engine).get_unique_constraints("decisions")
        ]

        command.downgrade(cfg, "-1")
        assert _version(engine) == "0007"

        command.downgrade(cfg, "-1")
        assert _version(engine) == "0006"

        command.downgrade(cfg, "-1")
        assert _version(engine) == "0005"
        assert "reset_by" not in {c["name"] for c in inspect(engine).get_columns("attempts")}
        assert inspect(engine).get_unique_constraints("decisions") == []

        command.downgrade(cfg, "-1")
        assert _version(engine) == "0004"
        assert "session" not in {c["name"] for c in inspect(engine).get_columns("costs")}

        command.downgrade(cfg, "-1")
        assert _version(engine) == "0003"
        assert "source" not in {c["name"] for c in inspect(engine).get_columns("attempts")}

        command.downgrade(cfg, "-1")
        assert _version(engine) == "0002"
        for table in ("events", "session_records"):
            assert "trace_id" not in {c["name"] for c in inspect(engine).get_columns(table)}

        command.downgrade(cfg, "-1")
        assert _version(engine) == "0001"
        assert "seq" not in {c["name"] for c in inspect(engine).get_columns("session_records")}
        assert _factory_tables(engine) == set(metadata.tables)
    finally:
        command.downgrade(cfg, "base")
    assert _factory_tables(engine) == set()


RUN_ID = "abcdef11-2222-4333-8444-888888888888"
STORIES = ("51000000-0000-4000-8000-000000000001", "51000000-0000-4000-8000-000000000002")


def _insert_0001_records(engine: Engine) -> None:
    """Rows as saved before 0002: two stories; story 1 has a same-second tie."""
    rows = [
        # (id suffix, story, attempt, session suffix, created_at)
        ("01", 0, 2, "b", "2026-11-15 10:00:05+00"),
        ("02", 0, 1, "z", "2026-11-15 10:00:05+00"),
        ("03", 0, 1, "a", "2026-11-15 10:00:05+00"),
        ("04", 0, 1, "c", "2026-11-15 09:00:00+00"),
        ("05", 1, 1, "d", "2026-11-15 11:00:00+00"),
    ]
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO runs (id, status) VALUES (:id, 'running')"), {"id": RUN_ID})
        for n, story in enumerate(STORIES):
            conn.execute(
                text(
                    "INSERT INTO stories (id, run_id, jira_key, title, status) "
                    "VALUES (:id, :run, :key, 'T', 'pending')"
                ),
                {"id": story, "run": RUN_ID, "key": f"SMOKE-{n + 2}"},
            )
        for suffix, n, attempt, session, created in rows:
            conn.execute(
                text(
                    "INSERT INTO session_records (id, run_id, story_id, task_id, role, attempt,"
                    " session, status, verified, agent_notes, trimmed, created_at) VALUES"
                    " (:id, :run, :story, NULL, 'test_writer', :attempt, :session, 'done',"
                    " '{}', '{}', false, :created)"
                ),
                {
                    "id": f"52000000-0000-4000-8000-0000000000{suffix}",
                    "run": RUN_ID,
                    "story": STORIES[n],
                    "attempt": attempt,
                    "session": f"{RUN_ID}/SMOKE-{n + 2}/-/test_writer/{session}",
                    "created": created,
                },
            )


def test_upgrade_numbers_existing_records_in_their_old_order(engine: Engine) -> None:
    cfg = Config(str(ALEMBIC_INI))
    command.upgrade(cfg, "0001")
    try:
        _insert_0001_records(engine)
        command.upgrade(cfg, "0002")
        with engine.connect() as conn:
            got = conn.execute(
                text("SELECT story_id::text, seq, id::text FROM session_records ORDER BY 1, 2")
            ).all()
        assert [(s, q, i[-2:]) for s, q, i in got] == [
            # created_at, then attempt, then session name, as get_records read them in 0001.
            (STORIES[0], 1, "04"),
            (STORIES[0], 2, "03"),
            (STORIES[0], 3, "02"),
            (STORIES[0], 4, "01"),
            (STORIES[1], 1, "05"),
        ]
        with (
            pytest.raises(IntegrityError, match="uq_session_records_story_id_seq"),
            engine.begin() as conn,
        ):
            conn.execute(text("UPDATE session_records SET seq = 1 WHERE seq = 2"))
    finally:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM session_records"))
            conn.execute(text("DELETE FROM stories"))
            conn.execute(text("DELETE FROM runs"))
        command.downgrade(cfg, "base")
    assert _factory_tables(engine) == set()


def test_upgrade_gives_existing_rows_their_run_trace_id(engine: Engine) -> None:
    """0003 backfills ``trace_id`` with the run UUID's 32 hex digits (decision 0042)."""
    cfg = Config(str(ALEMBIC_INI))
    command.upgrade(cfg, "0001")
    try:
        _insert_0001_records(engine)
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO events (id, run_id, kind, message, data) VALUES"
                    " ('53000000-0000-4000-8000-000000000001', :run, 'k', 'm', '{}')"
                ),
                {"run": RUN_ID},
            )
        command.upgrade(cfg, "head")
        with engine.connect() as conn:
            ids = {
                table: set(conn.execute(text(f"SELECT trace_id FROM {table}")).scalars())
                for table in ("events", "session_records")
            }
        assert ids == {t: {RUN_ID.replace("-", "")} for t in ("events", "session_records")}
    finally:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM events"))
            conn.execute(text("DELETE FROM session_records"))
            conn.execute(text("DELETE FROM stories"))
            conn.execute(text("DELETE FROM runs"))
        command.downgrade(cfg, "base")
    assert _factory_tables(engine) == set()


def test_upgrade_keys_existing_attempts_by_their_own_id(engine: Engine) -> None:
    """0004 backfills ``attempts.source`` with the row's ID, then keys attempts (0044)."""
    cfg = Config(str(ALEMBIC_INI))
    command.upgrade(cfg, "0003")
    task = "54000000-0000-4000-8000-000000000001"
    attempts = ("55000000-0000-4000-8000-000000000001", "55000000-0000-4000-8000-000000000002")
    try:
        with engine.begin() as conn:
            conn.execute(
                text("INSERT INTO runs (id, status) VALUES (:id, 'running')"), {"id": RUN_ID}
            )
            conn.execute(
                text(
                    "INSERT INTO stories (id, run_id, jira_key, title, status) "
                    "VALUES (:id, :run, 'SMOKE-2', 'T', 'pending')"
                ),
                {"id": STORIES[0], "run": RUN_ID},
            )
            conn.execute(
                text(
                    "INSERT INTO tasks (id, story_id, jira_key, title, risk, status, files,"
                    " test_ids, linked_ids, depends_on, subtasks) VALUES (:id, :story,"
                    " 'SMOKE-3', 'T', 'low', 'pending', '[]', '[]', '[]', '[]', '[]')"
                ),
                {"id": task, "story": STORIES[0]},
            )
            for attempt in attempts:  # the same failure twice, as 0003 allowed
                conn.execute(
                    text(
                        "INSERT INTO attempts (id, task_id, check_name, fingerprint)"
                        " VALUES (:id, :task, 'check lint', :fp)"
                    ),
                    {"id": attempt, "task": task, "fp": "a" * 64},
                )
        command.upgrade(cfg, "head")
        with engine.connect() as conn:
            rows = conn.execute(text("SELECT CAST(id AS TEXT), source FROM attempts")).all()
        assert sorted((str(i), str(s)) for i, s in rows) == [(a, a) for a in attempts]
        with pytest.raises(IntegrityError), engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO attempts (id, task_id, check_name, fingerprint, source)"
                    " VALUES (:id, :task, 'check lint', :fp, :source)"
                ),
                {"id": str(uuid.uuid4()), "task": task, "fp": "a" * 64, "source": attempts[0]},
            )
    finally:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM attempts"))
            conn.execute(text("DELETE FROM tasks"))
            conn.execute(text("DELETE FROM stories"))
            conn.execute(text("DELETE FROM runs"))
        command.downgrade(cfg, "base")
    assert _factory_tables(engine) == set()


def test_upgrade_keys_existing_costs_by_their_own_id(engine: Engine) -> None:
    """0005 backfills ``costs.session`` with the row's ID, then makes it unique (0045)."""
    cfg = Config(str(ALEMBIC_INI))
    command.upgrade(cfg, "0004")
    costs = ("56000000-0000-4000-8000-000000000001", "56000000-0000-4000-8000-000000000002")
    insert = (
        "INSERT INTO costs (id, run_id, role, tier, model, input_tokens, output_tokens,"
        " cost_usd, cost_method{col}) VALUES (:id, :run, 'researcher', 'moderate', 'm', 0, 0,"
        " 0.5, 'sdk'{val})"
    )
    try:
        with engine.begin() as conn:
            conn.execute(
                text("INSERT INTO runs (id, status) VALUES (:id, 'running')"), {"id": RUN_ID}
            )
            for cost in costs:  # two rows for one session, as 0004 allowed
                conn.execute(text(insert.format(col="", val="")), {"id": cost, "run": RUN_ID})
        command.upgrade(cfg, "head")
        with engine.connect() as conn:
            rows = conn.execute(text("SELECT CAST(id AS TEXT), session FROM costs")).all()
        assert sorted((str(i), str(s)) for i, s in rows) == [(c, c) for c in costs]
        with pytest.raises(IntegrityError), engine.begin() as conn:
            conn.execute(
                text(insert.format(col=", session", val=", :session")),
                {"id": str(uuid.uuid4()), "run": RUN_ID, "session": costs[0]},
            )
    finally:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM costs"))
            conn.execute(text("DELETE FROM runs"))
        command.downgrade(cfg, "base")
    assert _factory_tables(engine) == set()


def test_upgrade_allows_needs_rebuild_and_downgrade_reverts_it(engine: Engine) -> None:
    """0007 adds ``needs_rebuild`` to ``stories.status``; its downgrade makes them ``ready``
    (decision 0088)."""
    cfg = Config(str(ALEMBIC_INI))
    command.upgrade(cfg, "0006")
    story = "57000000-0000-4000-8000-000000000001"
    insert = (
        "INSERT INTO stories (id, run_id, jira_key, title, status)"
        " VALUES (:id, :run, :key, 't', :status)"
    )
    try:
        with engine.begin() as conn:
            conn.execute(
                text("INSERT INTO runs (id, status) VALUES (:id, 'running')"), {"id": RUN_ID}
            )
        with pytest.raises((DataError, IntegrityError)), engine.begin() as conn:
            conn.execute(
                text(insert),
                {"id": story, "run": RUN_ID, "key": "S-1", "status": "needs_rebuild"},
            )
        command.upgrade(cfg, "head")
        with engine.begin() as conn:
            conn.execute(
                text(insert),
                {"id": story, "run": RUN_ID, "key": "S-1", "status": "needs_rebuild"},
            )
        with pytest.raises(IntegrityError), engine.begin() as conn:
            conn.execute(
                text(insert),
                {"id": str(uuid.uuid4()), "run": RUN_ID, "key": "S-2", "status": "reopened"},
            )
        command.downgrade(cfg, "0006")
        with engine.connect() as conn:
            assert conn.execute(text("SELECT status FROM stories")).scalar() == "ready"
    finally:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM stories"))
            conn.execute(text("DELETE FROM runs"))
        command.downgrade(cfg, "base")
    assert _factory_tables(engine) == set()


def test_upgrade_allows_the_release_summarizer_role_and_downgrade_removes_it(
    engine: Engine,
) -> None:
    """0008 adds ``release_summarizer`` to ``costs.role`` and ``session_records.role``; its
    downgrade deletes that role's rows (decision 0091)."""
    cfg = Config(str(ALEMBIC_INI))
    command.upgrade(cfg, "0007")
    insert = (
        "INSERT INTO costs (id, session, run_id, role, tier, model, input_tokens,"
        " output_tokens, cost_usd, cost_method)"
        " VALUES (:id, :session, :run, :role, 'cheap', 'm', 0, 0, 0.01, 'sdk')"
    )

    def cost(role: str, n: int) -> dict[str, str]:
        return {
            "id": str(uuid.uuid4()),
            "session": f"{RUN_ID}/-/-/{role}/{n}",
            "run": RUN_ID,
            "role": role,
        }

    try:
        with engine.begin() as conn:
            conn.execute(
                text("INSERT INTO runs (id, status) VALUES (:id, 'running')"), {"id": RUN_ID}
            )
        with pytest.raises((DataError, IntegrityError)), engine.begin() as conn:
            conn.execute(text(insert), cost("release_summarizer", 1))
        command.upgrade(cfg, "head")
        with engine.begin() as conn:
            conn.execute(text(insert), cost("release_summarizer", 1))
            conn.execute(text(insert), cost("diagnosis", 1))
        with pytest.raises(IntegrityError), engine.begin() as conn:
            conn.execute(text(insert), cost("summarizer", 1))
        command.downgrade(cfg, "0007")
        with engine.connect() as conn:
            roles = conn.execute(text("SELECT role FROM costs")).scalars().all()
        assert roles == ["diagnosis"]
    finally:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM costs"))
            conn.execute(text("DELETE FROM runs"))
        command.downgrade(cfg, "base")
    assert _factory_tables(engine) == set()
