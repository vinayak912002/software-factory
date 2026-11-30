"""Reopen a story's locked tests on the owner's answer to a task escalation (decision 0105).

Stage 4 locks a story's tests once they are approved (decision 0063), and nothing may
change them afterwards. A locked test can still be wrong: in FT-01 run 6 a locked Rust
test file did not compile, so no task of the story could ever pass it. The owner then
answers the task's escalation with ``reopen-tests: <what to fix>`` instead of
``Answer: ...``:

1. :func:`reopen_story_tests` records the answer as the escalation's decision (the
   decision file, the ``decisions`` row, the task back to ``in_progress``; the same
   :func:`~factory.escalation.resume.record_answer` as any answer), writes
   ``tests/<story>/reopen-<n>.json`` with the writer round's findings, and moves
   ``lock.json`` aside to ``lock-<n>.superseded.json``.
2. Stage 4 runs again on the story. Its walk consumes one reopen at each approval it
   replays, so the approval that made the old lock is followed by a new writer round
   with the reopen's findings, a fresh review, and, on approval, a new lock. The usual
   rewrite and retry limits apply.
3. :func:`resume_reopened` then resumes the task's chain at ``research``, once the tests
   are locked again.

The findings are fixed when the reopen is recorded (the owner's text, the escalation's
question, and the tail of the task's last failing test log), so every replay of the walk
gives the writer the same round.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Final

from langchain_core.runnables import RunnableConfig
from sqlalchemy.orm import Session, sessionmaker

from factory.agents.test_reviewer import OWNER_ANSWER_CITE
from factory.agents.test_writer import read_reopens, reopen_path
from factory.checks.test_lock import lock_path
from factory.config import FactoryConfig
from factory.db.models import Escalation, EscalationKind, Story
from factory.db.models import Task as TaskRow
from factory.escalation.poll import REOPEN_TESTS_PREFIX
from factory.escalation.resume import RpiGraph, record_answer, resume_task
from factory.observability.events import EventSink
from factory.rpi.nodes import RpiState, RpiStep

#: The event written once when a story's tests are reopened.
REOPEN_EVENT: Final = "tests_reopened"
#: Where a task whose story's tests were reopened starts again.
REOPEN_STEP: Final[RpiStep] = "research"
#: How much of the end of the task's last failing test log goes into the findings.
LOG_TAIL_CHARS: Final = 4000
#: How much of the escalation's question goes into the findings.
QUESTION_CHARS: Final = 4000
REOPEN_SCHEMA: Final = "factory-tests-reopen/1"
#: The author of a reopen the factory makes itself, for a rebuild round (decision 0137).
FACTORY_AUTHOR: Final = "factory"


class ReopenError(Exception):
    """The answer cannot reopen the story's tests (see the message)."""


@dataclass(frozen=True)
class Reopen:
    """One recorded reopen of a story's locked tests."""

    number: int
    path: Path
    #: ``None`` for a factory reopen from a rebuild round (decision 0137).
    escalation_id: str | None
    story_key: str
    task_key: str
    #: ``None`` for a factory reopen: no person answered anything.
    answer: str | None
    author: str | None
    findings: tuple[dict[str, str], ...]
    superseded_lock: Path
    rebuild_round: int | None = None

    @property
    def decision_text(self) -> str:
        """The answer as the decision records it, with its ``reopen-tests:`` form."""
        if self.answer is None:
            raise ReopenError(f"reopen {self.number} of {self.story_key} has no owner answer")
        return decision_text(self.answer)


def decision_text(answer: str) -> str:
    return f"{REOPEN_TESTS_PREFIX} {answer.strip()}"


def superseded_lock_path(config: FactoryConfig, run_id: str, story_key: str, number: int) -> Path:
    """Where reopen ``number`` keeps the lock it replaced."""
    return config.story_tests_dir(run_id, story_key) / f"lock-{number}.superseded.json"


def _rel(config: FactoryConfig, path: Path) -> str:
    return path.resolve().relative_to(config.workspace_root.resolve()).as_posix()


def failing_test_log(
    config: FactoryConfig, run_id: str, story_key: str, task_key: str
) -> tuple[str, str] | None:
    """``(log path, tail)`` of the task's newest failing test run, or ``None``.

    Test runs are the task's ``tests-<label>.json`` files (decision 0033); the newest by
    modification time that did not pass, and whose log still exists, is used.
    """
    folder = config.rpi_dir(run_id, story_key, task_key)
    if not folder.is_dir():
        return None
    runs = sorted(folder.glob("tests-*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    for path in runs:
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("passed") is not False or not data.get("log"):
            continue
        log = config.workspace_root / str(data["log"])
        if log.is_file():
            text = log.read_text(encoding="utf-8", errors="replace")
            return str(data["log"]), text[-LOG_TAIL_CHARS:]
    return None


def reopen_findings(
    task_key: str, answer: str, question: str, log: tuple[str, str] | None
) -> list[dict[str, str]]:
    """The reopen writer round's findings: the owner's text first, then the evidence."""
    findings = [{"cites": OWNER_ANSWER_CITE, "text": answer}]
    if question.strip():
        findings.append(
            {
                "cites": OWNER_ANSWER_CITE,
                "text": f"{task_key} escalated with: {question.strip()[:QUESTION_CHARS]}",
            }
        )
    if log is not None:
        path, tail = log
        findings.append(
            {
                "cites": OWNER_ANSWER_CITE,
                "text": f"The end of {task_key}'s last failing test run ({path}):\n{tail}",
            }
        )
    return findings


def _from_json(config: FactoryConfig, run_id: str, number: int, data: dict[str, Any]) -> Reopen:
    story_key = str(data["story_key"])
    ident, answer, rebuild = data["escalation_id"], data.get("answer"), data.get("rebuild_round")
    return Reopen(
        number=number,
        path=reopen_path(config, run_id, story_key, number),
        escalation_id=str(ident) if ident is not None else None,
        story_key=story_key,
        task_key=str(data["task_key"]),
        answer=str(answer) if answer is not None else None,
        author=data.get("author"),
        findings=tuple(dict(f) for f in data["findings"]),
        superseded_lock=superseded_lock_path(config, run_id, story_key, number),
        rebuild_round=int(rebuild) if rebuild is not None else None,
    )


def find_reopen(
    config: FactoryConfig, run_id: str, story_key: str, escalation_id: str
) -> Reopen | None:
    """The story's reopen recorded for ``escalation_id``, or ``None``."""
    for number, data in enumerate(read_reopens(config, run_id, story_key), start=1):
        if data["escalation_id"] is not None and str(data["escalation_id"]) == escalation_id:
            return _from_json(config, run_id, number, data)
    return None


def find_rebuild_reopen(
    config: FactoryConfig, run_id: str, story_key: str, rebuild_round: int
) -> Reopen | None:
    """The story's factory reopen for rebuild round ``rebuild_round``, or ``None``."""
    for number, data in enumerate(read_reopens(config, run_id, story_key), start=1):
        if data["escalation_id"] is None and data.get("rebuild_round") == rebuild_round:
            return _from_json(config, run_id, number, data)
    return None


def relocked(config: FactoryConfig, run_id: str, reopen: Reopen) -> bool:
    """Whether stage 4 locked the story's tests again after ``reopen``."""
    return (
        reopen.superseded_lock.is_file() and lock_path(config, run_id, reopen.story_key).is_file()
    )


def _supersede_lock(config: FactoryConfig, run_id: str, reopen: Reopen) -> None:
    """Move ``lock.json`` aside, once: a lock written after the move is the new one."""
    current = lock_path(config, run_id, reopen.story_key)
    if not reopen.superseded_lock.exists() and current.is_file():
        current.replace(reopen.superseded_lock)


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.tmp")
    temp.write_bytes((json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
    temp.replace(path)


def reopen_story_tests(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    escalation_id: uuid.UUID | str,
    answer_text: str,
    *,
    author: str | None = None,
    worktree: Path | None = None,
    on_event: EventSink | None = None,
    now: Callable[[], datetime] | None = None,
) -> Reopen:
    """Record a ``reopen-tests:`` answer to a task escalation and unlock the story's tests.

    ``answer_text`` is the text after the prefix. Repeat-safe: the same answer to the
    same escalation returns its reopen (and finishes moving the lock if a crash stopped
    it); a different answer raises :class:`ReopenError`, as does an escalation that is not
    a task's, or a story whose tests are not locked.
    """
    ident = str(uuid.UUID(str(escalation_id)))
    answer = answer_text.strip()
    if not answer:
        raise ReopenError("the reopen-tests answer is empty")
    with session_factory() as session:
        row = session.get(Escalation, uuid.UUID(ident))
        if row is None:
            raise ReopenError(f"no escalation {ident}")
        if row.kind != EscalationKind.ESCALATION or row.task_id is None:
            raise ReopenError(f"escalation {ident} is not a task's escalation")
        task = session.get(TaskRow, row.task_id)
        story = session.get(Story, row.story_id) if row.story_id is not None else None
        if task is None or story is None:
            raise ReopenError(f"escalation {ident} names no task and story")
        run_id, story_key, task_key = str(row.run_id), story.jira_key, task.jira_key
        question = row.question or ""

    existing = find_reopen(config, run_id, story_key, ident)
    if existing is not None:
        if existing.answer != answer:
            raise ReopenError(f"escalation {ident} already reopened the tests with another text")
        _supersede_lock(config, run_id, existing)
        return existing
    if not lock_path(config, run_id, story_key).is_file():
        raise ReopenError(
            f"{story_key}: the story's tests are not locked, so there is nothing to reopen"
        )

    with session_factory() as session, session.begin():
        record_answer(
            ident,
            decision_text(answer),
            session,
            config=config,
            worktree=worktree,
            author=author,
            now=now,
        )
    number = len(read_reopens(config, run_id, story_key)) + 1
    log = failing_test_log(config, run_id, story_key, task_key)
    data = {
        "schema": REOPEN_SCHEMA,
        "escalation_id": ident,
        "story_key": story_key,
        "task_key": task_key,
        "answer": answer,
        "author": author,
        "findings": reopen_findings(task_key, answer, question, log),
        "test_log": log[0] if log is not None else None,
        "superseded_lock": _rel(config, superseded_lock_path(config, run_id, story_key, number)),
    }
    _write_json(reopen_path(config, run_id, story_key, number), data)
    reopen = _from_json(config, run_id, number, data)
    _supersede_lock(config, run_id, reopen)
    if on_event is not None:
        on_event(
            REOPEN_EVENT,
            f"{story_key}: the owner reopened the locked tests from {task_key}'s escalation",
            {"escalation_id": ident, "story": story_key, "task": task_key, "reopen": number},
        )
    return reopen


def factory_reopen(
    config: FactoryConfig,
    run_id: str,
    story_key: str,
    *,
    task_key: str,
    rebuild_round: int,
    findings: list[dict[str, str]],
    on_event: EventSink | None = None,
) -> Reopen:
    """Reopen the story's locked tests for rebuild round ``rebuild_round`` (decision 0137).

    The factory's own reopen: no escalation and no answer (``escalation_id: null``,
    ``answer: null``, author :data:`FACTORY_AUTHOR`), with ``findings`` (one per failed
    AC, written by the caller) as the writer round's findings. ``task_key`` is the
    round's fix task. Stage 4 consumes it like an owner's reopen. Repeat-safe: a reopen
    already recorded for the round is returned (and the lock move finished); a story
    whose tests are not locked raises :class:`ReopenError`.
    """
    existing = find_rebuild_reopen(config, run_id, story_key, rebuild_round)
    if existing is not None:
        _supersede_lock(config, run_id, existing)
        return existing
    if not lock_path(config, run_id, story_key).is_file():
        raise ReopenError(
            f"{story_key}: the story's tests are not locked, so there is nothing to reopen"
        )
    number = len(read_reopens(config, run_id, story_key)) + 1
    data = {
        "schema": REOPEN_SCHEMA,
        "escalation_id": None,
        "story_key": story_key,
        "task_key": task_key,
        "answer": None,
        "author": FACTORY_AUTHOR,
        "rebuild_round": rebuild_round,
        "findings": [dict(f) for f in findings],
        "test_log": None,
        "superseded_lock": _rel(config, superseded_lock_path(config, run_id, story_key, number)),
    }
    _write_json(reopen_path(config, run_id, story_key, number), data)
    reopen = _from_json(config, run_id, number, data)
    _supersede_lock(config, run_id, reopen)
    if on_event is not None:
        on_event(
            REOPEN_EVENT,
            f"{story_key}: the factory reopened the locked tests for rebuild round {rebuild_round}",
            {"story": story_key, "task": task_key, "reopen": number, "round": rebuild_round},
        )
    return reopen


def resume_reopened(
    graph: RpiGraph,
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    *,
    run_id: str,
    story_key: str,
    escalation_id: str,
    thread: RunnableConfig | None = None,
    worktree: Path | None = None,
    on_event: EventSink | None = None,
) -> RpiState | None:
    """Resume the task at ``research`` once its reopened tests are locked again.

    ``None`` when ``escalation_id`` reopened no tests, or stage 4 has not locked them
    again yet; else the chain's state when it stops again.
    """
    reopen = find_reopen(config, run_id, story_key, escalation_id)
    if reopen is None or not relocked(config, run_id, reopen):
        return None
    return resume_task(
        graph,
        escalation_id,
        reopen.decision_text,
        session_factory=session_factory,
        config=config,
        thread=thread,
        worktree=worktree,
        author=reopen.author,
        on_event=on_event,
        at=REOPEN_STEP,
    )


__all__ = [
    "FACTORY_AUTHOR",
    "LOG_TAIL_CHARS",
    "REOPEN_EVENT",
    "REOPEN_SCHEMA",
    "REOPEN_STEP",
    "Reopen",
    "ReopenError",
    "decision_text",
    "factory_reopen",
    "failing_test_log",
    "find_rebuild_reopen",
    "find_reopen",
    "relocked",
    "reopen_findings",
    "reopen_story_tests",
    "resume_reopened",
    "superseded_lock_path",
]
