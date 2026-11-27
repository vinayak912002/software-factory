"""Write critic verdicts to ``plan_reviews`` (brief §7.2, §7.15).

:func:`database_verdict_sink` is the :data:`~factory.rpi.nodes.VerdictSink` that writes
one row per verdict. A row is keyed by task, round, and reviewer, so a rerun critique
node that reports the same verdict again writes nothing new (§7.1).
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Mapping
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from factory.db.models import PlanReview, Reviewer, TaskStatus, Verdict
from factory.db.models import Task as TaskRow
from factory.rpi.nodes import VerdictRecord, VerdictSink


def record_verdict(
    session_factory: sessionmaker[Session],
    task_id: uuid.UUID,
    record: VerdictRecord,
    *,
    reviewer: Reviewer = Reviewer.CRITIC,
) -> uuid.UUID:
    """Write ``record`` for ``tasks.id`` ``task_id``, or return the row already there.

    ``reviewer`` is ``critic`` for a critique verdict and ``owner`` for the owner's answer
    on a plan-approval issue (E2-S4-T3).
    """
    findings = json.loads(json.dumps(record.findings, ensure_ascii=False, allow_nan=False))
    with session_factory() as session, session.begin():
        existing = session.scalar(
            select(PlanReview).where(
                PlanReview.task_id == task_id,
                PlanReview.round == record.round,
                PlanReview.reviewer == reviewer,
            )
        )
        if existing is not None:
            return existing.id
        row = PlanReview(
            task_id=task_id,
            round=record.round,
            reviewer=reviewer,
            verdict=Verdict(record.verdict),
            findings=findings,
            reason=record.reason,
            stop_code=record.stop_code,
        )
        session.add(row)
        session.flush()
        return row.id


def database_verdict_sink(
    session_factory: sessionmaker[Session], task_ids: Mapping[str, uuid.UUID]
) -> VerdictSink:
    """A sink writing each verdict for the ``tasks`` row its Jira key maps to."""

    def sink(record: VerdictRecord) -> None:
        record_verdict(session_factory, task_ids[record.task_key], record)

    return sink


#: The task row status each final chain status leaves (decision 0102).
_ROW_STATUS: dict[str, TaskStatus] = {
    "done": TaskStatus.DONE,
    "escalated": TaskStatus.ESCALATED,
    "awaiting_approval": TaskStatus.AWAITING_APPROVAL,
}


def database_task_status_sink(
    session_factory: sessionmaker[Session], task_ids: Mapping[str, uuid.UUID]
) -> Callable[[Mapping[str, Any]], None]:
    """An ``RpiContext.on_task_end`` that writes the chain's end status to the task row.

    Decision 0102: the run state stage 3 rebuilds on a rerun reads the task rows, so a
    finished task must say so there, or a story waiting on it never starts. ``task_ids``
    maps Jira task keys to row IDs. ``done`` is never changed back (a rerun of a done
    chain ends ``done`` again); ``stopped`` writes nothing.
    """

    def sink(state: Mapping[str, Any]) -> None:
        status = _ROW_STATUS.get(str(state.get("status")))
        ident = task_ids.get(str(state.get("task_key")))
        if status is None or ident is None:
            return
        with session_factory() as session, session.begin():
            row = session.get(TaskRow, ident)
            if row is not None and row.status != TaskStatus.DONE:
                row.status = status

    return sink


__all__ = ["database_task_status_sink", "database_verdict_sink", "record_verdict"]
