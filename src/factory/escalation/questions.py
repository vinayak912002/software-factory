"""Blocking questions an agent raises through the spec tool's ``raise_question`` (brief §7.3).

An agent calls ``raise_question(code, ids, question, options)`` instead of guessing when
the spec is missing a detail (``STUCK-MISSING-INFO``) or two documents conflict
(``STUCK-CONFLICT``, citing both IDs), brief §7.10.

The spec server runs inside the builder container, which has no route to the database
(§8). So the question travels in two steps (decision 0029):

1. In the container, :func:`file_recorder` writes the question as one JSON file,
   ``<questions-dir>/<escalation-id>.json``. The questions directory is the task's
   ``runs/<run-id>/rpi/<story-id>/<task-id>/questions/``, next to its research notes, so
   later research and plan bundles can use the question and its answer.
2. After the session, the factory calls :func:`import_questions`, which re-checks every
   file and writes each as an open ``escalations`` row with the same ID. The run, story,
   and task come from the factory's :class:`QuestionContext`, never from the file,
   because the agent can write to that directory.

The graph's escalation handling (E2) then reads the row, pauses the task, and opens the
GitHub issue. :func:`record_question` and :func:`database_recorder` write a row directly,
for code that runs where the database is.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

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

#: Name of the questions directory inside a task's ``rpi`` directory.
QUESTIONS_DIRNAME = "questions"

_FILE_KEYS = frozenset({"escalation_id", "code", "ids", "question", "options"})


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
    """A recorded question: its escalation ID (the row's ID) and what it holds."""

    escalation_id: uuid.UUID
    question: Question


#: Records a validated question and returns the stored question's details.
QuestionRecorder = Callable[[Question], RaisedQuestion]


def _clean_list(values: Sequence[str], what: str) -> tuple[str, ...]:
    if isinstance(values, str) or not isinstance(values, Sequence):
        raise QuestionError(f"{what} must be a list of strings")
    cleaned: list[str] = []
    for value in values:
        if not isinstance(value, str):
            raise QuestionError(f"{what} must be a list of strings")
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
    if not isinstance(code, str):
        raise QuestionError(f"code must be a string; use one of {allowed}")
    try:
        stop_code = StopCode(code.strip())
    except ValueError:
        raise QuestionError(f"Unknown stop code {code!r}; use one of {allowed}") from None
    if stop_code not in QUESTION_STOP_CODES:
        raise QuestionError(
            f"{stop_code.value} is detected by the factory, not raised by agents; "
            f"use one of {allowed}"
        )
    if not isinstance(question, str) or not question.strip():
        raise QuestionError("question must not be empty")
    cleaned_ids = _clean_list(ids, "ids")
    cleaned_options = _clean_list(options, "options")
    if stop_code is StopCode.CONFLICT and len(cleaned_ids) < 2:
        raise QuestionError(
            f"{StopCode.CONFLICT.value} must cite both conflicting IDs (at least two)"
        )
    return Question(stop_code, cleaned_ids, question.strip(), cleaned_options)


# --------------------------------------------------------------------------- database


def record_question(
    session_factory: sessionmaker[Session],
    context: QuestionContext,
    question: Question,
    escalation_id: uuid.UUID | None = None,
) -> RaisedQuestion:
    """Write ``question`` as an open ``escalations`` row and commit it.

    ``escalation_id`` sets the row's ID (the ID a question file already carries);
    without it the database model picks one.
    """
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
    if escalation_id is not None:
        row.id = escalation_id
    with session_factory() as session, session.begin():
        session.add(row)
        session.flush()
        row_id = row.id
    return RaisedQuestion(row_id, question)


def database_recorder(
    session_factory: sessionmaker[Session], context: QuestionContext
) -> QuestionRecorder:
    """A :data:`QuestionRecorder` that writes to the database for ``context``."""

    def record(question: Question) -> RaisedQuestion:
        return record_question(session_factory, context, question)

    return record


# --------------------------------------------------------------------------- files


def questions_dir(rpi_dir: Path) -> Path:
    """The questions directory of a task, given its ``config.rpi_dir(...)``."""
    return rpi_dir / QUESTIONS_DIRNAME


def write_question_file(directory: Path, question: Question) -> RaisedQuestion:
    """Write ``question`` to ``directory/<new-id>.json`` and return its new ID.

    The file is written under a temporary name and then renamed, so a reader never sees
    a half-written question.
    """
    directory.mkdir(parents=True, exist_ok=True)
    escalation_id = uuid.uuid4()
    payload = {
        "escalation_id": str(escalation_id),
        "code": question.code.value,
        "ids": list(question.ids),
        "question": question.question,
        "options": list(question.options),
    }
    final = directory / f"{escalation_id}.json"
    temp = directory / f".{escalation_id}.json.tmp"
    temp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    temp.replace(final)
    return RaisedQuestion(escalation_id, question)


def file_recorder(directory: Path | str) -> QuestionRecorder:
    """A :data:`QuestionRecorder` that writes one JSON file per question to ``directory``."""
    target = Path(directory)

    def record(question: Question) -> RaisedQuestion:
        return write_question_file(target, question)

    return record


def read_question_file(path: Path) -> RaisedQuestion:
    """Read and re-check one question file. Raises :class:`QuestionError` if invalid.

    The file name must be ``<escalation-id>.json`` and match the ``escalation_id`` inside,
    the keys must be exactly those :func:`write_question_file` writes, and the question
    must pass :func:`validate_question` again.
    """
    try:
        name_id = uuid.UUID(path.stem)
    except ValueError:
        raise QuestionError(f"{path.name}: file name is not <escalation-id>.json") from None
    try:
        data: Any = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise QuestionError(f"{path.name}: unreadable question file ({exc})") from None
    if not isinstance(data, dict) or set(data) != _FILE_KEYS:
        raise QuestionError(f"{path.name}: keys must be exactly {sorted(_FILE_KEYS)}")
    if data["escalation_id"] != str(name_id):
        raise QuestionError(f"{path.name}: escalation_id does not match the file name")
    try:
        question = validate_question(data["code"], data["ids"], data["question"], data["options"])
    except QuestionError as exc:
        raise QuestionError(f"{path.name}: {exc}") from None
    return RaisedQuestion(name_id, question)


@dataclass
class ImportResult:
    """What :func:`import_questions` did, by escalation ID or file."""

    imported: list[uuid.UUID] = field(default_factory=list)
    #: Already in ``escalations`` (an earlier import), so left alone.
    already_imported: list[uuid.UUID] = field(default_factory=list)
    #: ``(file name, problem)`` for each file that was not imported.
    invalid: list[tuple[str, str]] = field(default_factory=list)


def import_questions(
    directory: Path,
    session_factory: sessionmaker[Session],
    context: QuestionContext,
    is_known_id: Callable[[str], bool] | None = None,
) -> ImportResult:
    """Write each question file in ``directory`` as an open ``escalations`` row.

    Files are read in name order. Each is re-checked with :func:`read_question_file`, and
    each cited ID with ``is_known_id`` when given, because the agent can write to this
    directory. A file whose ID is already a row is skipped, so importing twice is safe.
    Invalid files are reported in :attr:`ImportResult.invalid`, never imported, and left
    in place for the caller to deal with. A missing directory imports nothing.
    """
    result = ImportResult()
    if not directory.is_dir():
        return result
    for path in sorted(directory.glob("*.json")):
        try:
            raised = read_question_file(path)
        except QuestionError as exc:
            result.invalid.append((path.name, str(exc)))
            continue
        unknown = [i for i in raised.question.ids if is_known_id and not is_known_id(i)]
        if unknown:
            result.invalid.append((path.name, f"{path.name}: ID not found: {', '.join(unknown)}"))
            continue
        with session_factory() as session:
            exists = session.get(Escalation, raised.escalation_id) is not None
        if exists:
            result.already_imported.append(raised.escalation_id)
            continue
        record_question(session_factory, context, raised.question, raised.escalation_id)
        result.imported.append(raised.escalation_id)
    return result


__all__ = [
    "QUESTIONS_DIRNAME",
    "QUESTION_STOP_CODES",
    "ImportResult",
    "Question",
    "QuestionContext",
    "QuestionError",
    "QuestionRecorder",
    "RaisedQuestion",
    "database_recorder",
    "file_recorder",
    "import_questions",
    "questions_dir",
    "read_question_file",
    "record_question",
    "validate_question",
    "write_question_file",
]
