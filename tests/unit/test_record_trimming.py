"""Trimming a long story's handoff records (brief §7.8; E1-S7-T2, decision 0037)."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy import Engine, create_engine, event, select
from sqlalchemy.orm import Session

from factory.db import metadata
from factory.db.models import Risk, Run, Story, Task
from factory.db.models import SessionRecord as SessionRecordRow
from factory.records.schema import SessionRecord, session_name, trimmed_record
from factory.records.store import (
    TRIM_AFTER,
    RecordConflictError,
    get_records,
    save_record,
    trim_story_records,
)

RUN = uuid.UUID("abcdef11-2222-4333-8444-777777777777")
SHA = "0123456789abcdef0123456789abcdef01234567"


def _record(
    attempt: int, *, task: str | None = "SMOKE-3", role: str = "implementer"
) -> SessionRecord:
    return SessionRecord.model_validate(
        {
            "session": session_name(RUN, "SMOKE-2", task, role, attempt),
            "status": "failed" if attempt % 2 else "done",
            "verified": {
                "commit": SHA if task else None,
                "filesChanged": [f"src/app/part{attempt}.py"],
                "tests": [{"id": f"@AC-{attempt:03d}", "result": "pass"}],
                "checks": {"lint": "pass"},
                "costUsd": 0.25,
            },
            "agentNotes": {
                "summary": f"Changed part{attempt}.py.",
                "decisions": ["Keys are case-sensitive."],
                "interfaces": [f"part{attempt}.py exposes run()."],
                "followUps": [f"@AC-{attempt:03d} passes; check it again in part{attempt}.py."],
                "openQuestions": ["Is BR-03 final?"],
            },
        }
    )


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
        story = Story(run=Run(id=RUN), jira_key="SMOKE-2", title="Store")
        story.tasks = [
            Task(jira_key="SMOKE-3", title="Put", risk=Risk.LOW),
            Task(jira_key="SMOKE-4", title="Get", risk=Risk.HIGH),
        ]
        session.add(story)
        session.commit()
        yield session


def _ids(db: Session, task_key: str = "SMOKE-3") -> tuple[uuid.UUID, uuid.UUID]:
    story = db.scalars(select(Story).where(Story.jira_key == "SMOKE-2")).one()
    task = db.scalars(select(Task).where(Task.jira_key == task_key)).one()
    return story.id, task.id


def _save(db: Session, records: list[SessionRecord]) -> None:
    for record in records:
        save_record(record, db)
    db.commit()


# --------------------------------------------------------------------------- schema


def test_trimmed_keeps_only_verified_and_follow_ups() -> None:
    trimmed = _record(1).trimmed().to_json()
    assert trimmed == {
        "session": _record(1).session,
        "status": "failed",
        "verified": {
            "commit": SHA,
            "filesChanged": ["src/app/part1.py"],
            "tests": [],
            "checks": {},
            "costUsd": 0.0,
        },
        "agentNotes": {
            "summary": "",
            "decisions": [],
            "interfaces": [],
            "followUps": ["@AC-001 passes; check it again in part1.py."],
            "openQuestions": [],
        },
    }


def test_kept_follow_up_naming_a_test_is_not_checked_once_trimmed() -> None:
    # The follow-up names @AC-001, whose test entry the trim dropped.
    data = _record(1).trimmed().to_json()
    with pytest.raises(ValidationError, match="names test '@AC-001', not in tests"):
        SessionRecord.model_validate(data)
    assert trimmed_record(data) == _record(1).trimmed()


def test_trimmed_record_still_runs_the_other_checks() -> None:
    data = _record(1).trimmed().to_json()
    data["verified"] = {"commit": "not-a-sha", "filesChanged": []}
    with pytest.raises(ValidationError, match="40-character"):
        trimmed_record(data)
    bad_name = {**_record(1).trimmed().to_json(), "session": "run/SMOKE-2"}
    with pytest.raises(ValidationError, match="must be <run>"):
        trimmed_record(bad_name)


@pytest.mark.parametrize(
    ("part", "extra"),
    [
        ("verified", {"tests": [{"id": "@AC-001", "result": "pass"}]}),
        ("verified", {"costUsd": 0.1}),
        ("agentNotes", {"summary": "Changed other.py."}),
    ],
)
def test_full_record_cannot_skip_the_check_as_trimmed(part: str, extra: dict[str, Any]) -> None:
    data = _record(1).trimmed().to_json()
    data["verified"] = {"commit": SHA, "filesChanged": ["src/app/part1.py"]}
    data["agentNotes"] = {"followUps": []}
    data[part] = {**data[part], **extra}
    with pytest.raises(ValueError, match=f"trimmed record {part} has fields it does not keep"):
        trimmed_record(data)


# --------------------------------------------------------------------------- store


def test_eleven_records_trim_nine_and_keep_two_in_full(db: Session) -> None:
    records = [_record(n) for n in range(1, 12)]
    _save(db, records)
    story_id, task_id = _ids(db)

    assert trim_story_records(story_id, db) == 9
    db.commit()
    db.expire_all()

    got = get_records(story_id, task_id, db)
    assert got == [r.trimmed() for r in records[:9]] + records[9:]
    rows = db.scalars(select(SessionRecordRow).order_by(SessionRecordRow.seq)).all()
    assert [r.trimmed for r in rows] == [True] * 9 + [False] * 2
    # Stored rows hold only the kept keys.
    assert rows[0].verified == {"commit": SHA, "filesChanged": ["src/app/part1.py"]}
    assert rows[0].agent_notes == {"followUps": ["@AC-001 passes; check it again in part1.py."]}
    assert rows[0].status.value == "failed"


def test_ten_records_are_not_trimmed(db: Session) -> None:
    assert TRIM_AFTER == 10
    records = [_record(n) for n in range(1, 11)]
    _save(db, records)
    story_id, task_id = _ids(db)
    assert trim_story_records(story_id, db) == 0
    assert get_records(story_id, task_id, db) == records


def test_trimming_again_trims_only_new_older_records(db: Session) -> None:
    _save(db, [_record(n) for n in range(1, 12)])
    story_id, task_id = _ids(db)
    assert trim_story_records(story_id, db) == 9
    assert trim_story_records(story_id, db) == 0
    _save(db, [_record(12)])
    assert trim_story_records(story_id, db) == 1
    got = get_records(story_id, task_id, db)
    assert [r.verified.tests != () for r in got] == [False] * 10 + [True] * 2


def test_newest_are_chosen_by_save_order_across_the_story(db: Session) -> None:
    # Two most recent: one story-level and one SMOKE-4 record, saved last.
    records = [_record(n) for n in range(1, 10)]
    story_level = _record(1, task=None, role="test_writer")
    other_task = _record(1, task="SMOKE-4")
    _save(db, [*records, story_level, other_task])  # 11 in the story
    story_id, task_id = _ids(db)
    _, other_task_id = _ids(db, "SMOKE-4")

    # Same created_at for every row, so only seq can pick the newest.
    db.query(SessionRecordRow).update(
        {SessionRecordRow.created_at: db.scalar(select(Run.created_at))}
    )
    db.commit()
    assert trim_story_records(story_id, db) == 9

    assert get_records(story_id, task_id, db) == [r.trimmed() for r in records]
    assert get_records(story_id, None, db) == [story_level]
    assert get_records(story_id, other_task_id, db) == [other_task]


def test_keep_full_is_a_parameter(db: Session) -> None:
    records = [_record(n) for n in range(1, 12)]
    _save(db, records)
    story_id, task_id = _ids(db)
    assert trim_story_records(story_id, db, keep_full=5) == 6
    assert get_records(story_id, task_id, db) == [r.trimmed() for r in records[:6]] + records[6:]
    with pytest.raises(ValueError, match="keep_full"):
        trim_story_records(story_id, db, keep_full=-1)


def test_saving_a_trimmed_record_again_writes_nothing(db: Session) -> None:
    records = [_record(n) for n in range(1, 12)]
    _save(db, records)
    story_id, _ = _ids(db)
    trim_story_records(story_id, db)
    db.commit()
    first_row = db.scalars(select(SessionRecordRow).where(SessionRecordRow.seq == 1)).one()

    assert save_record(records[0], db) == first_row.id
    assert db.query(SessionRecordRow).count() == 11

    changed = SessionRecord.model_validate(
        {**records[0].to_json(), "status": "done", "agentNotes": {}, "verified": {}}
    )
    with pytest.raises(RecordConflictError, match="already saved"):
        save_record(changed, db)


def test_other_story_is_not_trimmed(db: Session) -> None:
    _save(db, [_record(n) for n in range(1, 12)])
    story_id, _ = _ids(db)
    assert trim_story_records(uuid.uuid4(), db) == 0
    assert db.query(SessionRecordRow).filter(SessionRecordRow.trimmed).count() == 0
    assert trim_story_records(story_id, db) == 9
