"""Store handoff records in ``session_records`` (brief §7.2, §7.8; decision 0036).

- :func:`save_record` writes one row per session. The run, story, and task come from the
  session name: the ``runs`` row by UUID, the ``stories`` row by the run and the story's
  Jira key, the ``tasks`` row by the story and the task's Jira key. Saving the same
  record again writes nothing (§7.1); saving a different record for a saved session
  raises :class:`RecordConflictError`. Each row gets ``seq``, the story's highest plus 1,
  so records come back in the order they were saved (decision 0037).
- :func:`get_records` returns a story's or task's records by **exact** ``stories.id`` and
  ``tasks.id`` (``None`` for story-level sessions), in ``seq`` order. It never searches by
  similarity.
- :func:`trim_story_records` cuts a story's older records to ``verified.commit``,
  ``verified.filesChanged``, and ``agentNotes.followUps`` once the story has more than
  :data:`TRIM_AFTER` records, keeping the newest ``keep_full`` in full (§7.8).

The functions take an open SQLAlchemy ``Session`` and only flush; the caller commits.
"""

from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from factory.db.models import Run, Story, Task
from factory.db.models import SessionRecord as SessionRecordRow
from factory.records.schema import TRIMMED_KEYS, SessionRecord, trimmed_record

#: A story with more records than this has its older ones trimmed (§7.8).
TRIM_AFTER = 10
#: How many of a story's newest records stay in full.
KEEP_FULL = 2


class RecordStoreError(LookupError):
    """The record's run, story, or task has no row."""


class RecordConflictError(ValueError):
    """A different record is already saved for this session."""


def _row_record(row: SessionRecordRow) -> SessionRecord:
    data = {
        "session": row.session,
        "status": row.status,
        "verified": row.verified,
        "agentNotes": row.agent_notes,
    }
    # A trimmed row has no tests, so its kept follow-ups skip the reference check.
    return trimmed_record(data) if row.trimmed else SessionRecord.model_validate(data)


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
    :class:`RecordConflictError` when a different record is saved for the session. A
    record already saved and since trimmed counts as the same when it trims to the same.
    Two transactions saving to one story at once cannot take the same ``seq``: the second
    fails on the unique constraint (``IntegrityError``).
    """
    data = record.to_json()
    existing = db_session.scalar(
        select(SessionRecordRow).where(SessionRecordRow.session == record.session)
    )
    if existing is not None:
        saved_as = record.trimmed() if existing.trimmed else record
        if _row_record(existing) != saved_as:
            raise RecordConflictError(f"{record.session}: a different record is already saved")
        return existing.id
    run_id, story_id, task_id = _resolve(record, db_session)
    name = record.name
    last = db_session.scalar(
        select(func.max(SessionRecordRow.seq)).where(SessionRecordRow.story_id == story_id)
    )
    row = SessionRecordRow(
        run_id=run_id,
        story_id=story_id,
        seq=(last or 0) + 1,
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
    """The records saved for exactly this story and task, in the order they were saved.

    ``task_id=None`` returns the story-level sessions only, not every task's. Trimmed
    records come back trimmed (:meth:`SessionRecord.trimmed`).
    """
    task_match = (
        SessionRecordRow.task_id.is_(None)
        if task_id is None
        else SessionRecordRow.task_id == task_id
    )
    rows = db_session.scalars(
        select(SessionRecordRow)
        .where(SessionRecordRow.story_id == story_id, task_match)
        .order_by(SessionRecordRow.seq)
    ).all()
    return [_row_record(row) for row in rows]


def trim_story_records(story_id: uuid.UUID, db_session: Session, keep_full: int = KEEP_FULL) -> int:
    """Trim the story's older records once it has more than :data:`TRIM_AFTER`.

    Counts every record of the story (each task's and the story-level ones). Every record
    except the newest ``keep_full`` by ``seq`` keeps only ``verified.commit``,
    ``verified.filesChanged``, and ``agentNotes.followUps``, and is marked ``trimmed``.
    Returns how many rows were trimmed now; running it again trims nothing new.
    """
    if keep_full < 0:
        raise ValueError(f"keep_full must be 0 or more, not {keep_full}")
    rows = db_session.scalars(
        select(SessionRecordRow)
        .where(SessionRecordRow.story_id == story_id)
        .order_by(SessionRecordRow.seq)
    ).all()
    if len(rows) <= TRIM_AFTER:
        return 0
    older = rows[: len(rows) - keep_full]
    count = 0
    for row in older:
        if row.trimmed:
            continue
        data = _row_record(row).trimmed().to_json()
        row.verified = {key: data["verified"][key] for key in sorted(TRIMMED_KEYS["verified"])}
        row.agent_notes = {
            key: data["agentNotes"][key] for key in sorted(TRIMMED_KEYS["agentNotes"])
        }
        row.trimmed = True
        count += 1
    db_session.flush()
    return count


__all__ = [
    "KEEP_FULL",
    "TRIM_AFTER",
    "RecordConflictError",
    "RecordStoreError",
    "get_records",
    "save_record",
    "trim_story_records",
]
