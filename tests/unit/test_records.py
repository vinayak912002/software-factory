"""Tests for session handoff records (brief §7.8; decision 0036)."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy import Engine, create_engine, event, select
from sqlalchemy.orm import Session

from factory.db import metadata
from factory.db.models import Risk, Role, Run, SessionStatus, Story, Task
from factory.db.models import SessionRecord as SessionRecordRow
from factory.records.schema import (
    AgentNotes,
    SessionNameError,
    SessionRecord,
    Verified,
    parse_session,
    session_name,
    unverified_references,
)
from factory.records.store import (
    RecordConflictError,
    RecordStoreError,
    get_records,
    save_record,
)

RUN = uuid.UUID("abcdef11-2222-4333-8444-555555555555")
SHA = "0123456789abcdef0123456789abcdef01234567"


def _record(
    *,
    task: str | None = "SMOKE-3",
    role: str = "implementer",
    attempt: int = 1,
    status: str = "done",
    verified: dict[str, Any] | None = None,
    notes: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "session": session_name(RUN, "SMOKE-2", task, role, attempt),
        "status": status,
        "verified": verified
        if verified is not None
        else {
            "commit": SHA,
            "filesChanged": ["src/app/store.py", "tests/unit/test_store.py"],
            "tests": [
                {"id": "@AC-001:unit", "result": "pass"},
                {"id": "@AC-002", "result": "fail"},
            ],
            "checks": {"lint": "pass", "typecheck": "pass", "build": "pass"},
            "costUsd": 0.42,
        },
        "agentNotes": notes
        if notes is not None
        else {
            "summary": "Added the store in src/app/store.py; @AC-001 passes.",
            "decisions": ["Keys are case-sensitive (BR-03)."],
            "interfaces": ["store.py exposes put(key, value)."],
            "followUps": ["@AC-002 still fails."],
            "openQuestions": [],
        },
    }


# --------------------------------------------------------------------------- schema


def test_valid_record_uses_brief_field_names() -> None:
    record = SessionRecord.model_validate(_record())
    assert record.to_json() == _record()
    assert record.verified.files_changed == ("src/app/store.py", "tests/unit/test_store.py")
    assert record.agent_notes.follow_ups == ("@AC-002 still fails.",)
    assert record.name.task_key == "SMOKE-3"
    assert record.name.role is Role.IMPLEMENTER


def test_note_naming_unchanged_file_raises() -> None:
    data = _record(notes={"summary": "Also fixed src/app/cache.py."})
    with pytest.raises(
        ValidationError, match=r"names file 'src/app/cache.py', not in filesChanged"
    ):
        SessionRecord.model_validate(data)


@pytest.mark.parametrize(
    "field", ["summary", "decisions", "interfaces", "followUps", "openQuestions"]
)
def test_every_note_field_is_checked(field: str) -> None:
    text = "Edited config.toml."
    notes: dict[str, Any] = {field: text if field == "summary" else [text]}
    with pytest.raises(ValidationError, match=rf"agentNotes.{field} names file 'config.toml'"):
        SessionRecord.model_validate(_record(notes=notes))


def test_note_naming_test_that_did_not_run_raises() -> None:
    data = _record(notes={"summary": "@AC-003 passes now."})
    with pytest.raises(ValidationError, match=r"names test '@AC-003', not in tests"):
        SessionRecord.model_validate(data)


def test_note_naming_other_slice_raises() -> None:
    data = _record(notes={"summary": "@AC-001:api passes."})
    with pytest.raises(ValidationError, match=r"'@AC-001:api'"):
        SessionRecord.model_validate(data)


@pytest.mark.parametrize(
    "text",
    [
        "Changed store.py and app/store.py.",  # a trailing part of a changed path
        "See `src/app/store.py`, line 4.",
        "Windows path src\\app\\store.py works.",
        "./src/app/store.py",
        "@AC-001 passes and @AC-001:unit passes.",  # @AC-xxx covers a ran slice
        "Requirement AC-009 and BR-04 are cited, not run.",  # IDs are not test tags
        "Values, e.g. v1.2 or 3.14, are not files.",
        "Docs at https://example.com/guide.md are a URL.",
        "Mail me at dev@example.org.",
    ],
)
def test_references_that_are_fine(text: str) -> None:
    SessionRecord.model_validate(_record(notes={"summary": text}))


def test_unverified_references_lists_each_once() -> None:
    notes = AgentNotes.model_validate(
        {"summary": "a.py and @AC-9", "followUps": ["a.py again", "lib/b.rs"]}
    )
    problems = unverified_references(notes, Verified())
    assert [(p.kind, p.reference, p.field) for p in problems] == [
        ("file", "a.py", "summary"),
        ("test", "@AC-9", "summary"),
        ("file", "lib/b.rs", "followUps"),
    ]


def test_suffix_match_is_at_a_path_boundary() -> None:
    verified = Verified.model_validate({"filesChanged": ["src/mystore.py"]})
    notes = AgentNotes(summary="store.py")
    assert [p.reference for p in unverified_references(notes, verified)] == ["store.py"]


def test_failed_session_without_commit_is_valid() -> None:
    data = _record(
        role="researcher",
        status="failed",
        verified={"costUsd": 0.01},
        notes={"summary": "Session timed out."},
    )
    record = SessionRecord.model_validate(data)
    assert record.status is SessionStatus.FAILED
    assert record.verified.commit is None
    assert record.verified.files_changed == ()


@pytest.mark.parametrize(
    ("verified", "message"),
    [
        ({"commit": "abc123"}, "40-character"),
        ({"filesChanged": ["/etc/passwd"]}, "relative"),
        ({"filesChanged": ["C:/x.py"]}, "relative"),
        ({"filesChanged": ["src/../x.py"]}, r"'\.\.'"),
        ({"filesChanged": ["a.py", "./a.py"]}, "twice"),
        ({"tests": [{"id": "AC-001", "result": "pass"}]}, "@AC-xxx"),
        ({"tests": [{"id": "@AC-001", "result": "skipped"}]}, "result"),
        ({"tests": [{"id": "@AC-1", "result": "pass"}] * 2}, "twice"),
        ({"checks": {"lint": "ok"}}, "checks"),
        ({"checks": {"Lint!": "pass"}}, "check name"),
        ({"costUsd": -1}, "costUsd"),
        ({"costUsd": float("nan")}, "costUsd"),
        ({"extra": 1}, "extra"),
    ],
)
def test_bad_verified_raises(verified: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        SessionRecord.model_validate(_record(verified=verified, notes={}))


def test_extra_keys_and_bad_status_raise() -> None:
    with pytest.raises(ValidationError, match="extra"):
        SessionRecord.model_validate({**_record(), "score": 1})
    with pytest.raises(ValidationError, match="extra"):
        SessionRecord.model_validate(_record(notes={"mood": "good"}))
    with pytest.raises(ValidationError, match="status"):
        SessionRecord.model_validate(_record(status="ok"))


@pytest.mark.parametrize(
    "text",
    [
        f"{RUN}/SMOKE-2/SMOKE-3/implementer",
        f"{RUN}/SMOKE-2/SMOKE-3/implementer/1/x",
        "run-1/SMOKE-2/SMOKE-3/implementer/1",
        f"{str(RUN).upper()}/SMOKE-2/SMOKE-3/implementer/1",
        f"{RUN}/smoke-2/SMOKE-3/implementer/1",
        f"{RUN}/SMOKE-2/SMOKE-3/builder/1",
        f"{RUN}/SMOKE-2/SMOKE-3/implementer/0",
        f"{RUN}/SMOKE-2/SMOKE-3/implementer/01",
        f"{RUN}/SMOKE-2//implementer/1",
    ],
)
def test_bad_session_names(text: str) -> None:
    with pytest.raises(SessionNameError):
        parse_session(text)
    with pytest.raises(ValidationError):
        SessionRecord.model_validate({**_record(), "session": text})


def test_story_level_session_name() -> None:
    text = session_name(RUN, "SMOKE-2", None, Role.TEST_WRITER, 2)
    assert text == f"{RUN}/SMOKE-2/-/test_writer/2"
    name = parse_session(text)
    assert (name.task_key, name.role, name.attempt) == (None, Role.TEST_WRITER, 2)
    assert str(name) == text


# --------------------------------------------------------------------------- store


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
def db(engine: Engine) -> Iterator[Session]:
    with Session(engine) as session:
        run = Run(id=RUN)
        story = Story(run=run, jira_key="SMOKE-2", title="Store")
        story.tasks = [
            Task(jira_key="SMOKE-3", title="Put", risk=Risk.LOW),
            Task(jira_key="SMOKE-4", title="Get", risk=Risk.HIGH),
        ]
        # The same Jira keys in another run must never be returned.
        other = Run(id=uuid.uuid4())
        other_story = Story(run=other, jira_key="SMOKE-2", title="Store")
        other_story.tasks = [Task(jira_key="SMOKE-3", title="Put", risk=Risk.LOW)]
        session.add_all([run, other])
        session.commit()
        yield session


def _ids(
    db: Session, task_key: str | None, run_id: uuid.UUID = RUN
) -> tuple[uuid.UUID, uuid.UUID | None]:
    story = db.scalars(
        select(Story).where(Story.run_id == run_id, Story.jira_key == "SMOKE-2")
    ).one()
    if task_key is None:
        return story.id, None
    task = db.scalars(
        select(Task).where(Task.story_id == story.id, Task.jira_key == task_key)
    ).one()
    return story.id, task.id


def test_valid_record_round_trips(db: Session) -> None:
    record = SessionRecord.model_validate(_record())
    row_id = save_record(record, db)
    db.commit()
    db.expire_all()

    row = db.get(SessionRecordRow, row_id)
    assert row is not None
    story_id, task_id = _ids(db, "SMOKE-3")
    assert (row.run_id, row.story_id, row.task_id) == (RUN, story_id, task_id)
    assert (row.role, row.attempt, row.status) == (Role.IMPLEMENTER, 1, SessionStatus.DONE)
    assert row.verified["filesChanged"] == ["src/app/store.py", "tests/unit/test_store.py"]
    assert row.agent_notes["followUps"] == ["@AC-002 still fails."]
    assert row.trimmed is False

    assert get_records(story_id, task_id, db) == [record]


def test_exact_lookup_by_story_and_task(db: Session) -> None:
    story_level = SessionRecord.model_validate(
        _record(task=None, role="test_writer", notes={"summary": "Wrote the tests."})
    )
    first = SessionRecord.model_validate(_record(role="researcher", notes={}, verified={}))
    second = SessionRecord.model_validate(_record())
    other_task = SessionRecord.model_validate(_record(task="SMOKE-4", notes={}, verified={}))
    for record in (second, story_level, other_task, first):
        save_record(record, db)
    db.commit()
    other_run = db.scalars(select(Run.id).where(Run.id != RUN)).one()
    other_story_id, other_task_id = _ids(db, "SMOKE-3", run_id=other_run)

    story_id, smoke3 = _ids(db, "SMOKE-3")
    _, smoke4 = _ids(db, "SMOKE-4")
    # Same created_at second on SQLite, so the order is attempt, then session name.
    assert {r.session for r in get_records(story_id, smoke3, db)} == {
        first.session,
        second.session,
    }
    assert get_records(story_id, smoke4, db) == [other_task]
    assert get_records(story_id, None, db) == [story_level]
    # Same Jira keys, other run: nothing.
    assert get_records(other_story_id, other_task_id, db) == []
    assert get_records(uuid.uuid4(), None, db) == []


def test_same_created_at_orders_by_attempt(db: Session) -> None:
    for attempt in (3, 1, 2):
        save_record(SessionRecord.model_validate(_record(attempt=attempt)), db)
    db.commit()
    story_id, task_id = _ids(db, "SMOKE-3")
    db.query(SessionRecordRow).update(
        {SessionRecordRow.created_at: db.scalar(select(Run.created_at))}
    )
    db.commit()
    assert [r.name.attempt for r in get_records(story_id, task_id, db)] == [1, 2, 3]


def test_saving_again_writes_nothing(db: Session) -> None:
    record = SessionRecord.model_validate(_record())
    first = save_record(record, db)
    again = save_record(SessionRecord.model_validate(_record()), db)
    db.commit()
    assert again == first
    assert db.query(SessionRecordRow).count() == 1


def test_different_record_for_saved_session_raises(db: Session) -> None:
    save_record(SessionRecord.model_validate(_record()), db)
    changed = SessionRecord.model_validate(_record(status="failed"))
    with pytest.raises(RecordConflictError, match="already saved"):
        save_record(changed, db)


@pytest.mark.parametrize(
    ("session", "message"),
    [
        (f"{uuid.uuid4()}/SMOKE-2/SMOKE-3/implementer/1", "no run"),
        (f"{RUN}/SMOKE-9/SMOKE-3/implementer/1", "no story SMOKE-9"),
        (f"{RUN}/SMOKE-2/SMOKE-9/implementer/1", "no task SMOKE-9"),
    ],
)
def test_unknown_run_story_or_task_raises(db: Session, session: str, message: str) -> None:
    record = SessionRecord.model_validate({**_record(), "session": session})
    with pytest.raises(RecordStoreError, match=message):
        save_record(record, db)
    assert db.query(SessionRecordRow).count() == 0


def test_same_jira_keys_in_two_runs_go_to_their_own_rows(db: Session) -> None:
    other_run = db.scalars(select(Run.id).where(Run.id != RUN)).one()
    for run_id in (RUN, other_run):
        data = _record()
        data["session"] = session_name(run_id, "SMOKE-2", "SMOKE-3", "implementer", 1)
        row_id = save_record(SessionRecord.model_validate(data), db)
        row = db.get(SessionRecordRow, row_id)
        assert row is not None
        assert (row.run_id, row.story_id, row.task_id) == (run_id, *_ids(db, "SMOKE-3", run_id))
