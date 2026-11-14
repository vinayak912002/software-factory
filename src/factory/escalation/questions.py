"""Blocking questions an agent raises through the spec tool's ``raise_question`` (brief §7.3).

An agent calls ``raise_question(code, ids, question, options)`` instead of guessing when
the spec is missing a detail (``STUCK-MISSING-INFO``) or two documents conflict
(``STUCK-CONFLICT``, citing both IDs), brief §7.10. The question becomes one open
``escalations`` row of kind ``escalation``. The graph's escalation handling (E2) reads
that row, pauses the task, and opens the GitHub issue; this module only records it.

:func:`validate_question` checks the arguments, and :func:`record_question` writes the row.
Neither knows the spec index: the MCP server checks that the IDs exist before calling them
(decision 0028).
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from sqlalchemy.orm import Session, sessionmaker

from factory.db.models import Escalation, EscalationKind, EscalationStatus, StopCode

#: Stop codes an agent may raise. The others are detected in code (brief §7.10): retry
#: limits by fingerprint and attempt counts, limits by timers and the cost tracker, and
#: permission problems by the infrastructure check. These four are the decisions a
#: person must make, the same set a critic ``block`` may name.
QUESTION_STOP_CODES: tuple[StopCode, ...] = (
    StopCode.MISSING_INFO,
    StopCode.CONFLICT,
    StopCode.POLICY,
    StopCode.SAFETY,
)


class QuestionError(ValueError):
    """The question's arguments are invalid. The message tells the agent what to fix."""


@dataclass(frozen=True)
class QuestionContext:
    """Where a question comes from: the run, and the story and task when known."""

    run_id: uuid.UUID
    story_id: uuid.UUID | None = None
    task_id: uuid.UUID | None = None


@dataclass(frozen=True)
class Question:
    """A validated question, ready to record."""

    code: StopCode
    ids: tuple[str, ...]
    question: str
    options: tuple[str, ...]


@dataclass(frozen=True)
class RaisedQuestion:
    """A recorded question: the ``escalations`` row's ID and what it holds."""

    escalation_id: uuid.UUID
    question: Question


#: Records a validated question and returns the stored row's details.
QuestionRecorder = Callable[[Question], RaisedQuestion]


def _clean_list(values: Sequence[str], what: str) -> tuple[str, ...]:
    if isinstance(values, str):
        raise QuestionError(f"{what} must be a list of strings, not one string")
    cleaned: list[str] = []
    for value in values:
        text = value.strip()
        if not text:
            raise QuestionError(f"{what} must not contain empty strings")
        if text not in cleaned:
            cleaned.append(text)
    return tuple(cleaned)


def validate_question(
    code: str, ids: Sequence[str], question: str, options: Sequence[str]
) -> Question:
    """Check the arguments and return them cleaned. Raises :class:`QuestionError`.

    - ``code`` must be one of :data:`QUESTION_STOP_CODES`;
    - ``question`` must not be blank;
    - ``ids`` and ``options`` are stripped, de-duplicated in order, and may not hold blanks;
    - a ``STUCK-CONFLICT`` must cite at least two IDs, the ones that conflict.
    """
    allowed = ", ".join(c.value for c in QUESTION_STOP_CODES)
    try:
        stop_code = StopCode(code.strip())
    except ValueError:
        raise QuestionError(f"Unknown stop code {code!r}; use one of {allowed}") from None
    if stop_code not in QUESTION_STOP_CODES:
        raise QuestionError(
            f"{stop_code.value} is detected by the factory, not raised by agents; "
            f"use one of {allowed}"
        )
    text = question.strip()
    if not text:
        raise QuestionError("question must not be empty")
    cleaned_ids = _clean_list(ids, "ids")
    cleaned_options = _clean_list(options, "options")
    if stop_code is StopCode.CONFLICT and len(cleaned_ids) < 2:
        raise QuestionError(
            f"{StopCode.CONFLICT.value} must cite both conflicting IDs (at least two)"
        )
    return Question(stop_code, cleaned_ids, text, cleaned_options)


def record_question(
    session_factory: sessionmaker[Session], context: QuestionContext, question: Question
) -> RaisedQuestion:
    """Write ``question`` as an open ``escalations`` row and commit it."""
    row = Escalation(
        run_id=context.run_id,
        story_id=context.story_id,
        task_id=context.task_id,
        kind=EscalationKind.ESCALATION,
        stop_code=question.code,
        status=EscalationStatus.OPEN,
        ids=list(question.ids),
        question=question.question,
        options=list(question.options),
    )
    with session_factory() as session, session.begin():
        session.add(row)
        session.flush()
        escalation_id = row.id
    return RaisedQuestion(escalation_id, question)


def database_recorder(
    session_factory: sessionmaker[Session], context: QuestionContext
) -> QuestionRecorder:
    """A :data:`QuestionRecorder` that writes to the database for ``context``."""

    def record(question: Question) -> RaisedQuestion:
        return record_question(session_factory, context, question)

    return record


__all__ = [
    "QUESTION_STOP_CODES",
    "Question",
    "QuestionContext",
    "QuestionError",
    "QuestionRecorder",
    "RaisedQuestion",
    "database_recorder",
    "record_question",
    "validate_question",
]
