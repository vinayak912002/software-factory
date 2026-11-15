"""Store handoff records in ``session_records`` (brief §7.2, §7.8; decision 0036).

- :func:`save_record` writes one row per session. The run, story, and task come from the
  session name: the ``runs`` row by UUID, the ``stories`` row by the run and the story's
  Jira key, the ``tasks`` row by the story and the task's Jira key. Saving the same
  record again writes nothing (§7.1); saving a different record for a saved session
  raises :class:`RecordConflictError`.
- :func:`get_records` returns a story's or task's records by **exact** ``stories.id`` and
  ``tasks.id`` (``None`` for story-level sessions). It never searches by similarity.

The functions take an open SQLAlchemy ``Session`` and only flush; the caller commits.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from factory.db.models import Run, Story, Task
from factory.db.models import SessionRecord as SessionRecordRow
from factory.records.schema import SessionRecord


class RecordStoreError(LookupError):
    """The record's run, story, or task has no row."""


class RecordConflictError(ValueError):
    """A different record is already saved for this session."""


def _row_record(row: SessionRecordRow) -> SessionRecord:
    return SessionRecord.model_validate(
        {
            "session": row.session,
            "status": row.status,
            "verified": row.verified,
            "agentNotes": row.agent_notes,
        }
    )


def _resolve(
    record: SessionRecord, db_session: Session
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID | None]:
    name = record.name
    if db_session.get(Run, name.run_id) is None:
        raise RecordStoreError(f"{record.session}: no run {name.run_id}")
    story_id = db_session.scalar(
        select(Story.id).where(Story.run_id == name.run_id, Story.jira_key == name.story_key)
    )
    if story_id is None:
        raise RecordStoreError(f"{record.session}: run has no story {name.story_key}")
    if name.task_key is None:
        return name.run_id, story_id, None
    task_id = db_session.scalar(
        select(Task.id).where(Task.story_id == story_id, Task.jira_key == name.task_key)
    )
    if task_id is None:
        raise RecordStoreError(f"{record.session}: story has no task {name.task_key}")
    return name.run_id, story_id, task_id


def save_record(record: SessionRecord, db_session: Session) -> uuid.UUID:
    """Write ``record`` to ``session_records`` and return the row's ID.

    Raises :class:`RecordStoreError` when the run, story, or task has no row, and
    :class:`RecordConflictError` when a different record is saved for the session.
    """
    data = record.to_json()
    existing = db_session.scalar(
        select(SessionRecordRow).where(SessionRecordRow.session == record.session)
    )
    if existing is not None:
        if _row_record(existing) != record:
            raise RecordConflictError(f"{record.session}: a different record is already saved")
        return existing.id
    run_id, story_id, task_id = _resolve(record, db_session)
    name = record.name
    row = SessionRecordRow(
        run_id=run_id,
        story_id=story_id,
        task_id=task_id,
        role=name.role,
        attempt=name.attempt,
        session=record.session,
        status=record.status,
        verified=data["verified"],
        agent_notes=data["agentNotes"],
    )
    db_session.add(row)
    db_session.flush()
    return row.id


def get_records(
    story_id: uuid.UUID, task_id: uuid.UUID | None, db_session: Session
) -> list[SessionRecord]:
    """The records saved for exactly this story and task, oldest first.

    ``task_id=None`` returns the story-level sessions only, not every task's. Rows with
    the same ``created_at`` are ordered by attempt, then session name, so the order of two
    sessions saved in the same second (SQLite) or transaction (PostgreSQL) is not the
    order they were saved in.
    """
    task_match = (
        SessionRecordRow.task_id.is_(None)
        if task_id is None
        else SessionRecordRow.task_id == task_id
    )
    rows = db_session.scalars(
        select(SessionRecordRow)
        .where(SessionRecordRow.story_id == story_id, task_match)
        .order_by(SessionRecordRow.created_at, SessionRecordRow.attempt, SessionRecordRow.session)
    ).all()
    return [_row_record(row) for row in rows]


__all__ = ["RecordConflictError", "RecordStoreError", "get_records", "save_record"]
