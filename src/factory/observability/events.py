"""Write ``events`` rows: the run timeline (brief §7.2, §7.11).

``OpenHandsAgentRunner(on_event=...)`` takes an event sink, a callable
``(kind, message, data)``. :func:`database_event_sink` is the one that writes a row per
event, with the run, story, and task the caller binds it to. Guard blocks arrive this way
as ``guard_blocked`` events (decision 0032).
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from factory.db.models import Event

#: ``(kind, message, data)``, the same shape as ``openhands_runner.EventSink``.
EventSink = Callable[[str, str, dict[str, Any]], None]


@dataclass(frozen=True)
class EventContext:
    """Which run, and which story and task when known, an event belongs to."""

    run_id: uuid.UUID
    story_id: uuid.UUID | None = None
    task_id: uuid.UUID | None = None


def record_event(
    session_factory: sessionmaker[Session],
    context: EventContext,
    kind: str,
    message: str,
    data: dict[str, Any],
) -> uuid.UUID:
    """Write one ``events`` row and commit it. ``data`` must be plain JSON."""
    plain = json.loads(json.dumps(data, ensure_ascii=False, allow_nan=False))
    row = Event(
        run_id=context.run_id,
        story_id=context.story_id,
        task_id=context.task_id,
        kind=kind,
        message=message,
        data=plain,
    )
    with session_factory() as session, session.begin():
        session.add(row)
        session.flush()
        return row.id


def database_event_sink(session_factory: sessionmaker[Session], context: EventContext) -> EventSink:
    """An event sink that writes each event as an ``events`` row for ``context``."""

    def sink(kind: str, message: str, data: dict[str, Any]) -> None:
        record_event(session_factory, context, kind, message, data)

    return sink


__all__ = ["EventContext", "EventSink", "database_event_sink", "record_event"]
