"""Record the owner's answer and resume the task from its checkpoint (brief §7.10 step 5).

Decision 0057. Once :func:`factory.escalation.poll.poll_for_answer` returns the owner's
answer to an escalation, :func:`resume_task` does, in order:

1. **Check** that the task's chain is the one this escalation stopped. Its last
   checkpoint must be ``escalated`` with this escalation ID, or ``running`` with it
   when an earlier resume was interrupted. Anything else raises
   :class:`ResumeError` before anything is written or run.
2. **Record** the answer with :func:`record_answer`, in one transaction:

   - write ``docs/decisions/<escalation-id>.md`` in the story's worktree and commit
     only that file on the story branch (the app repository holds ``docs/decisions/``,
     brief §7.13);
   - add one ``decisions`` row (``doc_path`` relative to the app repository);
   - set ``escalations.answer``, ``status`` ``resolved``, and ``resolved_at``;
   - reset the task's attempt count to 0 (:func:`~factory.checks.fingerprints.reset_attempts`
     marks the rows ``reset_by`` the escalation; they stay as history);
   - move the task and its story from ``escalated`` to ``in_progress``.

3. **Resume** the chain from its checkpoint, only after that transaction commits: a
   LangGraph ``Command(update=..., goto=step)`` clears the stop, resets the chain's own
   counters (tries, context restarts, fingerprint counts, revise count), and runs
   :func:`resume_step` again. No work starts before the answer is recorded.

The answer reaches the sessions in two ways, both read from the database when a bundle
is built, so a chain compiled before the answer was recorded sees it:

- ``RpiContext(decision_lookup=database_decision_lookup(session_factory))`` adds the
  story's decisions to every bundle (``BundleSpec.append_decision``);
- ``RpiContext(answers=RecordedAnswers(session_factory, run_uuid))`` marks an agent's
  question answered, so it does not stop the task again, and fills its ``answer`` in
  the bundle's questions.

Every step is safe to repeat. A second :func:`record_answer` for the same escalation and
answer changes nothing; a different answer raises. A resume interrupted while its first
step ran continues from the checkpoint when :func:`resume_task` is called again.

An answer that changes an input document needs a pack pull request and a new readiness
check before resuming (§7.10 step 6). That flow is not built here.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from langchain_core.runnables import RunnableConfig
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command, Durability
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from factory.checks.fingerprints import reset_attempts
from factory.config import FactoryConfig
from factory.db.models import (
    Decision,
    Escalation,
    EscalationKind,
    EscalationStatus,
    Story,
    StoryStatus,
    TaskStatus,
)
from factory.db.models import Task as TaskRow
from factory.graph.worktree import commit_file
from factory.jira.plan_loader import Task
from factory.observability.events import EventSink
from factory.rpi.nodes import (
    RPI_STEPS,
    DecisionLookup,
    RpiState,
    RpiStep,
    validate_rpi_state,
)

#: Folder of the app repository holding decision records (brief §7.13).
DECISIONS_DIR: Final = "docs/decisions"
#: LangGraph's step limit for one resumed chain; the RPI chain runs many steps.
RECURSION_LIMIT: Final = 200
#: Commit each node's checkpoint before the next starts, as ``factory.graph.checkpointer``.
DURABILITY: Final[Durability] = "sync"

ANSWER_RECORDED_EVENT: Final = "escalation_answered"
TASK_RESUMED_EVENT: Final = "task_resumed"

_ANSWER_HEADING: Final = "## Answer"

RpiGraph = CompiledStateGraph[RpiState, None, RpiState, RpiState]


class ResumeError(RuntimeError):
    """The answer cannot be recorded, or the task cannot be resumed from it."""


@dataclass(frozen=True)
class RecordedDecision:
    """An owner's answer as recorded: its ``decisions`` row and decision file."""

    decision_id: uuid.UUID
    escalation_id: uuid.UUID
    run_id: uuid.UUID
    story_key: str
    task_key: str | None
    stop_code: str | None
    ids: tuple[str, ...]
    question: str
    options: tuple[str, ...]
    answer: str
    #: The decision file, relative to the app repository's root.
    doc_path: str
    resolved_at: datetime
    #: ``attempts`` rows this call reset (0 on a rerun).
    reset_attempts: int = 0
    #: The commit that added the decision file, or ``None`` if it was committed already.
    commit_sha: str | None = None

    def to_bundle(self) -> dict[str, Any]:
        """The decision as a bundle entry (``BundleSpec.append_decision``)."""
        return {
            "escalation_id": str(self.escalation_id),
            "stop_code": self.stop_code,
            "task_key": self.task_key,
            "ids": list(self.ids),
            "question": self.question,
            "options": list(self.options),
            "answer": self.answer,
            "doc": self.doc_path,
        }


# --- the decision file --------------------------------------------------------------------


def decision_doc_path(escalation_id: uuid.UUID | str) -> str:
    """``docs/decisions/<escalation-id>.md``, relative to the app repository."""
    return f"{DECISIONS_DIR}/{uuid.UUID(str(escalation_id))}.md"


def decision_commit_subject(key: str, escalation_id: uuid.UUID | str) -> str:
    """The decision record's commit subject, led by the task's (or story's) Jira key.

    The merge gate's traceability check needs every story-branch commit to start with a
    plan key (decision 0118).
    """
    return f"{key}: record the owner's answer to escalation {uuid.UUID(str(escalation_id))}"


def story_worktree(config: FactoryConfig, run_id: uuid.UUID | str, story_key: str) -> Path:
    """The story's worktree, ``<workspace_root>/worktrees/<run-id>/<story-key>/``."""
    return config.worktrees_dir(str(run_id)) / story_key


def _issue_url(issue_ref: str | None) -> str | None:
    """The live GitHub issue's URL from its local file; ``None`` in dry-run mode."""
    if not issue_ref:
        return None
    path = Path(issue_ref)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    github = data.get("github") if isinstance(data, dict) else None
    url = github.get("url") if isinstance(github, dict) else None
    return url if isinstance(url, str) else None


def render_decision(
    *,
    escalation: Escalation,
    story_key: str,
    task_key: str | None,
    answer: str,
    resolved_at: datetime,
    author: str | None = None,
) -> str:
    """The decision file's Markdown. Agent and owner text is copied as it is."""
    ident = uuid.UUID(str(escalation.id))
    code = escalation.stop_code.value if escalation.stop_code is not None else "none"
    lines = [
        f"# Owner's answer to escalation {ident}",
        "",
        f"- Stop code: {code}",
        f"- Run: {escalation.run_id}",
        f"- Story: {story_key}",
        f"- Task: {task_key or 'none'}",
        f"- Answered: {resolved_at.astimezone(UTC).isoformat()}",
    ]
    if author:
        lines.append(f"- Answered by: {author}")
    url = _issue_url(escalation.issue_ref)
    if url:
        lines.append(f"- Issue: {url}")
    if escalation.ids:
        lines.append(f"- Cited IDs: {', '.join(escalation.ids)}")
    lines += ["", "## Question", "", escalation.question.strip() or "(none recorded)"]
    if escalation.options:
        lines += ["", "## Options", "", *(f"- {option}" for option in escalation.options)]
    lines += ["", _ANSWER_HEADING, "", answer, ""]
    return "\n".join(lines)


def _file_answer(path: Path) -> str | None:
    """The answer a decision file already holds, or ``None``."""
    if not path.is_file():
        return None
    text = path.read_text(encoding="utf-8")
    _head, sep, answer = text.partition(f"\n{_ANSWER_HEADING}\n\n")
    return answer.removesuffix("\n") if sep else None


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.tmp")
    temp.write_text(text, encoding="utf-8", newline="\n")
    temp.replace(path)


# --- recording the answer -----------------------------------------------------------------


def _to_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def record_answer(
    escalation_id: uuid.UUID | str,
    answer_text: str,
    db_session: Session,
    *,
    config: FactoryConfig,
    worktree: Path | None = None,
    author: str | None = None,
    now: Callable[[], datetime] | None = None,
) -> RecordedDecision:
    """Record the owner's ``answer_text`` to an escalation (brief §7.10 step 5).

    Writes and commits the decision file in the story's worktree (``worktree``, default
    :func:`story_worktree`), adds the ``decisions`` row, resolves the escalation, resets
    the task's attempts, and moves an ``escalated`` task and story to ``in_progress``.
    Only flushes: the caller commits.

    Safe to repeat with the same answer. Raises :class:`ResumeError` for an unknown
    escalation, one that is not a ``factory-escalation`` for a story, an empty answer,
    a second answer that differs from the recorded one, or a missing worktree.
    """
    ident = uuid.UUID(str(escalation_id))
    answer = answer_text.strip()
    if not answer:
        raise ResumeError(f"escalation {ident}: the answer is empty")
    row = db_session.get(Escalation, ident)
    if row is None:
        raise ResumeError(f"no escalation {ident}")
    if row.kind != EscalationKind.ESCALATION:
        raise ResumeError(f"escalation {ident} is a {row.kind.value} issue, not an escalation")
    story = db_session.get(Story, row.story_id) if row.story_id is not None else None
    if story is None:
        raise ResumeError(f"escalation {ident} names no story to resume")
    task = db_session.get(TaskRow, row.task_id) if row.task_id is not None else None
    existing = db_session.scalar(select(Decision).where(Decision.escalation_id == ident))
    recorded = existing.answer if existing is not None else row.answer
    if recorded is not None and recorded != answer:
        raise ResumeError(f"escalation {ident} already has a different answer recorded")

    folder = (
        worktree if worktree is not None else story_worktree(config, row.run_id, story.jira_key)
    )
    if not folder.is_dir():
        raise ResumeError(f"escalation {ident}: no story worktree at {folder}")
    resolved_at = _to_utc(row.resolved_at) if row.resolved_at is not None else None
    if resolved_at is None:
        resolved_at = _to_utc((now or (lambda: datetime.now(UTC)))())
    rel = decision_doc_path(ident)
    target = folder / rel
    if _file_answer(target) != answer:
        text = render_decision(
            escalation=row,
            story_key=story.jira_key,
            task_key=task.jira_key if task is not None else None,
            answer=answer,
            resolved_at=resolved_at,
            author=author,
        )
        _write_text(target, text)
    key = task.jira_key if task is not None else story.jira_key
    sha = commit_file(folder, rel, decision_commit_subject(key, ident))

    code = row.stop_code.value if row.stop_code is not None else None
    title = f"{key}: owner's answer ({code})"
    if existing is None:
        existing = Decision(
            run_id=row.run_id, escalation_id=ident, title=title, answer=answer, doc_path=rel
        )
        db_session.add(existing)
    row.answer = answer
    row.status = EscalationStatus.RESOLVED
    row.resolved_at = resolved_at
    reset = reset_attempts(task.id, ident, db_session) if task is not None else 0
    if task is not None and task.status == TaskStatus.ESCALATED:
        task.status = TaskStatus.IN_PROGRESS
    if story.status == StoryStatus.ESCALATED:
        story.status = StoryStatus.IN_PROGRESS
    db_session.flush()
    return RecordedDecision(
        decision_id=existing.id,
        escalation_id=ident,
        run_id=row.run_id,
        story_key=story.jira_key,
        task_key=task.jira_key if task is not None else None,
        stop_code=code,
        ids=tuple(row.ids),
        question=row.question,
        options=tuple(row.options),
        answer=answer,
        doc_path=rel,
        resolved_at=resolved_at,
        reset_attempts=reset,
        commit_sha=sha,
    )


# --- reading recorded answers -----------------------------------------------------------


def _bundle_entry(
    decision: Decision, escalation: Escalation, task_key: str | None
) -> dict[str, Any]:
    return {
        "escalation_id": str(escalation.id),
        "stop_code": escalation.stop_code.value if escalation.stop_code is not None else None,
        "task_key": task_key,
        "ids": list(escalation.ids),
        "question": escalation.question,
        "options": list(escalation.options),
        "answer": decision.answer,
        "doc": decision.doc_path,
    }


def story_decisions(db_session: Session, run_id: uuid.UUID, story_key: str) -> list[dict[str, Any]]:
    """The story's recorded decisions as bundle entries, in the order they were answered."""
    query = (
        select(Decision, Escalation, TaskRow.jira_key)
        .join(Escalation, Decision.escalation_id == Escalation.id)
        .join(Story, Escalation.story_id == Story.id)
        .outerjoin(TaskRow, Escalation.task_id == TaskRow.id)
        .where(Escalation.run_id == run_id, Story.jira_key == story_key)
        .order_by(Escalation.resolved_at, Escalation.id)
    )
    return [_bundle_entry(d, e, key) for d, e, key in db_session.execute(query).all()]


def database_decision_lookup(session_factory: sessionmaker[Session]) -> DecisionLookup:
    """A :data:`~factory.rpi.nodes.DecisionLookup` reading ``decisions`` for the story."""

    def lookup(run_id: str, task: Task) -> Sequence[Mapping[str, Any]]:
        with session_factory() as session:
            return story_decisions(session, uuid.UUID(run_id), task.story_key)

    return lookup


class RecordedAnswers(Mapping[uuid.UUID, str]):
    """The run's answered escalations, ``{escalation ID: answer}``, read on each access.

    Pass it as ``RpiContext(answers=...)``: an answer recorded after the chain was
    compiled is seen by the next question check and the next bundle.
    """

    def __init__(self, session_factory: sessionmaker[Session], run_id: uuid.UUID) -> None:
        self._session_factory = session_factory
        self._run_id = run_id

    def _all(self) -> dict[uuid.UUID, str]:
        with self._session_factory() as session:
            rows = session.execute(
                select(Escalation.id, Escalation.answer).where(
                    Escalation.run_id == self._run_id,
                    Escalation.status == EscalationStatus.RESOLVED,
                    Escalation.answer.is_not(None),
                )
            ).all()
        return {ident: str(answer) for ident, answer in rows}

    def __getitem__(self, key: uuid.UUID) -> str:
        return self._all()[key]

    def __contains__(self, key: object) -> bool:
        return key in self._all()

    def __iter__(self) -> Iterator[uuid.UUID]:
        return iter(self._all())

    def __len__(self) -> int:
        return len(self._all())


# --- resuming the chain -----------------------------------------------------------------


def task_thread(
    run_id: str, task_key: str, recursion_limit: int = RECURSION_LIMIT
) -> RunnableConfig:
    """The checkpoint thread of one task's chain: ``<run-id>:<task-key>``."""
    return {
        "configurable": {"thread_id": f"{run_id}:{task_key}"},
        "recursion_limit": recursion_limit,
    }


def resume_step(state: RpiState, attempts_per_check: int) -> RpiStep:
    """The step a resumed chain runs first: the one that stopped, with two exceptions.

    - A test run that hit the retry limit resumes at ``implement``: a fresh
      implementation with the answer, then its own test run. Running the same tests on
      the same code again would only repeat the failure.
    - A critique that blocked, or whose ``revise`` verdicts hit the limit, resumes at
      ``plan``: a new plan with the answer, which the critic reviews as a new round.
      The old round's verdict is already in ``plan_reviews``. So does a structure check
      whose revisions hit the limit (decision 0086): checking the same plan again would
      only fail again.
    """
    step = state["stop_step"]
    if step not in RPI_STEPS:
        raise ResumeError(f"{state['task_key']}: the stopped step {step!r} cannot be resumed")
    detector = state["stop_detector"]
    if step == "test_run" and detector == "retry_limit":
        return "implement"
    revise_cap = detector == "retry_limit" and state["revise_count"] >= attempts_per_check
    if step == "critique" and (detector == "critic" or revise_cap):
        return "plan"
    if step == "plan_structure_check" and revise_cap:
        return "plan"
    return step


def resume_update(step: RpiStep) -> dict[str, Any]:
    """What a resume writes to the chain's state: the stop cleared, counts back to 0.

    ``escalation_id`` and ``escalations`` are kept: they say which escalation the chain
    resumed from, and number the next one.
    """
    return {
        "status": "running",
        "next_step": step,
        "step_tries": 0,
        "context_restarts": 0,
        "previous_session": None,
        "fingerprint_counts": {},
        "revise_count": 0,
        "stop_code": None,
        "stop_reason": None,
        "question_id": None,
        "stop_step": None,
        "stop_detector": None,
        "stop_details": {},
    }


def _emit(on_event: EventSink | None, kind: str, message: str, data: dict[str, Any]) -> None:
    if on_event is not None:
        on_event(kind, message, data)


def resume_task(
    graph: RpiGraph,
    escalation_id: uuid.UUID | str,
    answer_text: str,
    *,
    session_factory: sessionmaker[Session],
    config: FactoryConfig,
    thread: RunnableConfig | None = None,
    worktree: Path | None = None,
    author: str | None = None,
    on_event: EventSink | None = None,
    now: Callable[[], datetime] | None = None,
    at: RpiStep | None = None,
) -> RpiState:
    """Record the answer, then resume the escalated task's chain from its checkpoint.

    The chain resumes at :func:`resume_step`, or at ``at`` when given: a task whose
    story's tests were reopened starts again at ``research`` (decision 0105).

    ``graph`` is the task's compiled RPI chain on its checkpointer; ``thread`` defaults
    to :func:`task_thread`. Returns the chain's state when it stops again (done,
    escalated, waiting for approval, or stopped). A chain that already ended after an
    earlier resume from this escalation is not run again.
    """
    ident = uuid.UUID(str(escalation_id))
    with session_factory() as session:
        row = session.get(Escalation, ident)
        if row is None:
            raise ResumeError(f"no escalation {ident}")
        task = session.get(TaskRow, row.task_id) if row.task_id is not None else None
        if task is None:
            raise ResumeError(f"escalation {ident} names no task to resume")
        run_id, task_key = str(row.run_id), task.jira_key
    thread = thread if thread is not None else task_thread(run_id, task_key)

    snapshot = graph.get_state(thread)
    if not snapshot.values:
        raise ResumeError(f"{task_key}: the chain has no checkpoint to resume from")
    state = validate_rpi_state(dict(snapshot.values))
    if state["escalation_id"] != str(ident):
        raise ResumeError(
            f"{task_key}: the chain's last escalation is {state['escalation_id']}, not {ident}"
        )
    if state["status"] not in ("escalated", "running"):
        return state  # resumed before, and stopped again since

    with session_factory() as session, session.begin():
        decision = record_answer(
            ident, answer_text, session, config=config, worktree=worktree, author=author, now=now
        )
    base = {"escalation_id": str(ident), "decision_id": str(decision.decision_id)}
    _emit(
        on_event,
        ANSWER_RECORDED_EVENT,
        f"{task_key}: the owner's answer is recorded in {decision.doc_path}",
        {**base, "doc": decision.doc_path, "reset_attempts": decision.reset_attempts},
    )

    if state["status"] == "escalated":
        step = at if at is not None else resume_step(state, config.limits.attempts_per_check)
        _emit(
            on_event,
            TASK_RESUMED_EVENT,
            f"{task_key}: resumed at {step} after escalation {ident}",
            {**base, "step": step, "stopped_at": state["stop_step"]},
        )
        graph.invoke(
            Command[str](update=resume_update(step), goto=step), thread, durability=DURABILITY
        )
    else:  # an earlier resume was interrupted: carry on from the checkpoint
        graph.invoke(None, thread, durability=DURABILITY)
    return validate_rpi_state(dict(graph.get_state(thread).values))


__all__ = [
    "ANSWER_RECORDED_EVENT",
    "DECISIONS_DIR",
    "RECURSION_LIMIT",
    "TASK_RESUMED_EVENT",
    "RecordedAnswers",
    "RecordedDecision",
    "ResumeError",
    "database_decision_lookup",
    "decision_commit_subject",
    "decision_doc_path",
    "record_answer",
    "render_decision",
    "resume_step",
    "resume_task",
    "resume_update",
    "story_decisions",
    "story_worktree",
    "task_thread",
]
