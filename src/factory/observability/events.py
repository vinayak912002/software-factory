"""Write ``events`` rows: the run timeline (brief §7.2, §7.11).

``OpenHandsAgentRunner(on_event=...)`` takes an event sink, a callable
``(kind, message, data)``. :func:`database_event_sink` is the one that writes a row per
event, with the run, story, and task the caller binds it to. Guard blocks arrive this way
as ``guard_blocked`` events (decision 0032).

Every event row can also go to an :data:`EventObserver` once it is committed, as a
:class:`RecordedEvent` that carries the story's and task's Jira keys. The Jira status
writer (``factory.jira.tracker.JiraProgress``) is one: every state change of a story or
task is an event, so observing the rows tracks every change (E2-S7-T1, decision 0059).
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from factory.db.models import Event, Story, Task

#: ``(kind, message, data)``, the same shape as ``openhands_runner.EventSink``.
EventSink = Callable[[str, str, dict[str, Any]], None]


@dataclass(frozen=True)
class EventContext:
    """Which run, and which story and task when known, an event belongs to."""

    run_id: uuid.UUID
    story_id: uuid.UUID | None = None
    task_id: uuid.UUID | None = None


@dataclass(frozen=True)
class RecordedEvent:
    """One committed ``events`` row, with the Jira keys of its story and task."""

    event_id: uuid.UUID
    run_id: uuid.UUID
    story_key: str | None
    task_key: str | None
    kind: str
    message: str
    data: dict[str, Any] = field(default_factory=dict)


#: Called with each event after its row is committed; what it returns is ignored.
EventObserver = Callable[[RecordedEvent], object]


def record_event(
    session_factory: sessionmaker[Session],
    context: EventContext,
    kind: str,
    message: str,
    data: dict[str, Any],
    *,
    observer: EventObserver | None = None,
) -> uuid.UUID:
    """Write one ``events`` row and commit it. ``data`` must be plain JSON.

    With ``observer``, the committed event then goes to it. An observer's error is
    raised to the caller; the row stays written.
    """
    plain = json.loads(json.dumps(data, ensure_ascii=False, allow_nan=False))
    row = Event(
        run_id=context.run_id,
        story_id=context.story_id,
        task_id=context.task_id,
        kind=kind,
        message=message,
        data=plain,
    )
    story_key: str | None = None
    task_key: str | None = None
    with session_factory() as session, session.begin():
        session.add(row)
        session.flush()
        event_id = row.id
        if observer is not None:
            story_key = _jira_key(session, Story, context.story_id)
            task_key = _jira_key(session, Task, context.task_id)
    if observer is not None:
        observer(
            RecordedEvent(
                event_id=event_id,
                run_id=context.run_id,
                story_key=story_key,
                task_key=task_key,
                kind=kind,
                message=message,
                data=plain,
            )
        )
    return event_id


def _jira_key(
    session: Session, model: type[Story] | type[Task], row_id: uuid.UUID | None
) -> str | None:
    if row_id is None:
        return None
    found = session.get(Story, row_id) if model is Story else session.get(Task, row_id)
    if found is None:
        raise LookupError(f"event names a {model.__tablename__} row that does not exist: {row_id}")
    return found.jira_key


def database_event_sink(
    session_factory: sessionmaker[Session],
    context: EventContext,
    *,
    observer: EventObserver | None = None,
) -> EventSink:
    """An event sink that writes each event as an ``events`` row for ``context``.

    ``observer`` receives each committed event (see :func:`record_event`).
    """

    def sink(kind: str, message: str, data: dict[str, Any]) -> None:
        record_event(session_factory, context, kind, message, data, observer=observer)

    return sink


__all__ = [
    "EventContext",
    "EventObserver",
    "EventSink",
    "RecordedEvent",
    "database_event_sink",
    "record_event",
]
