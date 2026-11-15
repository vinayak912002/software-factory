"""Tests for the factory's SQLAlchemy models (brief §7.2)."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from decimal import Decimal

import pytest
from sqlalchemy import Engine, create_engine, event, inspect, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateTable

from factory.config import ROLES
from factory.db import metadata
from factory.db.models import (
    Attempt,
    Cost,
    CostMethod,
    Escalation,
    EscalationKind,
    Event,
    PlanReview,
    Reviewer,
    Risk,
    Role,
    Run,
    SessionRecord,
    SessionStatus,
    StopCode,
    Story,
    Task,
    Verdict,
)

TABLES = {
    "runs",
    "stories",
    "tasks",
    "attempts",
    "events",
    "session_records",
    "escalations",
    "decisions",
    "costs",
    "plan_reviews",
}


@pytest.fixture
def engine() -> Iterator[Engine]:
    eng = create_engine("sqlite://")

    @event.listens_for(eng, "connect")
    def _fk_on(dbapi_conn, _record):  # type: ignore[no-untyped-def]
        dbapi_conn.execute("PRAGMA foreign_keys=ON")

    metadata.create_all(eng)
    yield eng
    eng.dispose()


@pytest.fixture
def session(engine: Engine) -> Iterator[Session]:
    with Session(engine) as s:
        yield s


def _task(session: Session) -> Task:
    run = Run()
    story = Story(run=run, jira_key="APP-2", title="Story")
    task = Task(story=story, jira_key="APP-3", title="Task", risk=Risk.HIGH)
    session.add(run)
    session.flush()
    return task


def test_all_ten_tables_exist(engine: Engine) -> None:
    assert set(metadata.tables) == TABLES
    assert set(inspect(engine).get_table_names()) == TABLES


def test_role_enum_matches_config_roles() -> None:
    assert {r.value for r in Role} == ROLES


def test_stop_codes_match_brief() -> None:
    assert {c.value for c in StopCode} == {
        "STUCK-MISSING-INFO",
        "STUCK-CONFLICT",
        "STUCK-RETRY-LIMIT",
        "STUCK-LIMIT",
        "STUCK-PERMISSION",
        "STUCK-POLICY",
        "STUCK-SAFETY",
    }


def test_postgres_ddl_uses_uuid_timestamptz_and_jsonb() -> None:
    ddl = str(CreateTable(metadata.tables["tasks"]).compile(dialect=postgresql.dialect()))
    assert "id UUID NOT NULL" in ddl
    assert "created_at TIMESTAMP WITH TIME ZONE" in ddl
    assert "files JSONB" in ddl
    assert "CONSTRAINT ck_tasks_task_risk CHECK (risk IN ('low', 'medium', 'high'))" in ddl
    assert "CONSTRAINT pk_tasks PRIMARY KEY (id)" in ddl
    assert "CONSTRAINT uq_tasks_story_id_jira_key UNIQUE (story_id, jira_key)" in ddl


def test_round_trip_defaults_and_repr(session: Session) -> None:
    task = _task(session)
    session.commit()
    loaded = session.scalars(select(Task)).one()
    assert isinstance(loaded.id, uuid.UUID)
    assert loaded.risk is Risk.HIGH
    assert loaded.files == []
    assert loaded.created_at is not None
    assert loaded.story.jira_key == "APP-2"
    assert repr(task).startswith(f"Task(id={task.id!r}, jira_key='APP-3'")


def test_jira_key_unique_per_story(session: Session) -> None:
    task = _task(session)
    session.add(Task(story=task.story, jira_key="APP-3", title="dup", risk=Risk.LOW))
    with pytest.raises(IntegrityError):
        session.flush()


def test_enum_stores_value(engine: Engine, session: Session) -> None:
    task = _task(session)
    session.add(Attempt(task=task, check_name="lint", fingerprint="a" * 64, source="attempt-1"))
    session.commit()
    with engine.connect() as conn:
        assert conn.exec_driver_sql("SELECT risk FROM tasks").scalar() == "high"


def test_plan_review_critic_block_requires_allowed_stop_code(session: Session) -> None:
    task = _task(session)
    session.add(
        PlanReview(
            task=task,
            round=1,
            reviewer=Reviewer.CRITIC,
            verdict=Verdict.BLOCK,
            stop_code=StopCode.CONFLICT,
            findings=[{"id": "AC-001", "note": "conflict"}],
        )
    )
    session.flush()
    session.add(
        PlanReview(
            task=task,
            round=2,
            reviewer=Reviewer.CRITIC,
            verdict=Verdict.BLOCK,
            stop_code=StopCode.RETRY_LIMIT,
        )
    )
    with pytest.raises(IntegrityError):
        session.flush()


def test_plan_review_stop_code_only_on_block(session: Session) -> None:
    task = _task(session)
    session.add(
        PlanReview(
            task=task,
            round=1,
            reviewer=Reviewer.OWNER,
            verdict=Verdict.PASS,
            stop_code=StopCode.POLICY,
        )
    )
    with pytest.raises(IntegrityError):
        session.flush()


def test_escalation_kind_escalation_needs_stop_code(session: Session) -> None:
    task = _task(session)
    run_id = task.story.run_id
    session.add(Escalation(run_id=run_id, kind=EscalationKind.PLAN_APPROVAL))
    session.flush()
    session.add(Escalation(run_id=run_id, kind=EscalationKind.ESCALATION))
    with pytest.raises(IntegrityError):
        session.flush()


def test_session_record_and_cost(session: Session) -> None:
    task = _task(session)
    rec = SessionRecord(
        run_id=task.story.run_id,
        story_id=task.story_id,
        task_id=task.id,
        seq=1,
        role=Role.IMPLEMENTER,
        attempt=1,
        session="r/s/t/implementer/1",
        status=SessionStatus.DONE,
        verified={"commit": "abc", "filesChanged": []},
    )
    session.add(rec)
    session.flush()
    session.add(
        Cost(
            session="run/PROJ-2/PROJ-3/implementer/1",
            run_id=rec.run_id,
            task_id=task.id,
            session_record_id=rec.id,
            role=Role.IMPLEMENTER,
            tier="cheap",
            model="claude-haiku-5-5",
            cost_usd=Decimal("0.012345"),
            cost_method=CostMethod.SDK,
        )
    )
    session.commit()
    cost = session.scalars(select(Cost)).one()
    assert cost.cost_usd == Decimal("0.012345")
    assert session.scalars(select(SessionRecord)).one().verified["commit"] == "abc"


def test_deleting_run_without_audit_rows_cascades(session: Session) -> None:
    task = _task(session)
    session.add(Attempt(task=task, check_name="lint", fingerprint="b" * 64, source="attempt-1"))
    session.add(PlanReview(task=task, round=1, reviewer=Reviewer.CRITIC, verdict=Verdict.PASS))
    session.commit()
    session.delete(session.scalars(select(Run)).one())
    session.commit()
    assert session.scalars(select(Story)).all() == []
    assert session.scalars(select(Task)).all() == []
    assert session.scalars(select(Attempt)).all() == []
    assert session.scalars(select(PlanReview)).all() == []


AUDIT_TABLES = ("events", "costs", "escalations", "session_records")


def _audit_row(table: str, task: Task, level: str) -> object:
    """An audit row in ``table`` whose deepest parent link is ``level`` (run/story/task)."""
    ids: dict[str, uuid.UUID | None] = {
        "run_id": task.story.run_id,
        "story_id": task.story_id if level in {"story", "task"} else None,
        "task_id": task.id if level == "task" else None,
    }
    if table == "events":
        return Event(kind="state_change", **ids)
    if table == "costs":
        return Cost(
            **ids,
            session=f"cost-{uuid.uuid4()}",
            role=Role.RESEARCHER,
            tier="cheap",
            model="m",
            cost_usd=Decimal(0),
            cost_method=CostMethod.COMPUTED,
        )
    if table == "escalations":
        return Escalation(**ids, kind=EscalationKind.ESCALATION, stop_code=StopCode.CONFLICT)
    # session_records.story_id is required, so its shallowest level is the story.
    ids["story_id"] = task.story_id
    return SessionRecord(
        **ids,
        seq=1,
        role=Role.TEST_WRITER,
        attempt=1,
        session=f"s/{level}",
        status=SessionStatus.DONE,
    )


def _parent(session: Session, level: str) -> object:
    model = {"run": Run, "story": Story, "task": Task}[level]
    return session.scalars(select(model)).one()


@pytest.mark.parametrize("level", ["run", "story", "task"])
@pytest.mark.parametrize("table", AUDIT_TABLES)
def test_deleting_parent_with_audit_rows_is_restricted(
    engine: Engine, session: Session, table: str, level: str
) -> None:
    """Decision 0014: audit rows block deletion of the run, story, or task they point at."""
    task = _task(session)
    session.add(_audit_row(table, task, level))
    session.commit()
    session.delete(_parent(session, level))
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()
    with engine.connect() as conn:
        assert conn.exec_driver_sql(f"SELECT count(*) FROM {table}").scalar() == 1
        assert conn.exec_driver_sql("SELECT count(*) FROM tasks").scalar() == 1


def test_audit_fks_restrict_and_other_fks_cascade() -> None:
    parents = {"runs", "stories", "tasks"}
    for table in metadata.tables.values():
        for fk in table.foreign_keys:
            restricted = table.name in AUDIT_TABLES and fk.column.table.name in parents
            expected = "RESTRICT" if restricted else "CASCADE"
            assert fk.ondelete == expected, f"{table.name}.{fk.parent.name} -> {fk.target_fullname}"


def test_postgres_ddl_audit_fk_restrict() -> None:
    ddl = str(CreateTable(metadata.tables["events"]).compile(dialect=postgresql.dialect()))
    assert "REFERENCES runs (id) ON DELETE RESTRICT" in ddl
    assert "REFERENCES stories (id) ON DELETE RESTRICT" in ddl
    assert "REFERENCES tasks (id) ON DELETE RESTRICT" in ddl
