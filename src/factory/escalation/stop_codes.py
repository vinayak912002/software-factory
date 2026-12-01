"""Stop codes and how the factory detects them (brief §7.10; decision 0044).

Stop codes come from the pack, and detection is always in code. Each detector here is a
pure function that returns a :class:`StopSignal` or ``None``. The RPI chain
(``factory.rpi.nodes``) calls them and, on a signal, hands the task to its ``escalate``
node, the only way a task becomes ``escalated``.

========================================  ============================================
Situation                                 Detector, stop code
========================================  ============================================
Same check fails ``attempts_per_check``   :func:`retry_limit`, ``STUCK-RETRY-LIMIT``
times; a step's session fails that often;
the critic (or the structure check)
returns ``revise`` that often
Critic returns ``block``                  :func:`from_verdict`, the code it names
Jira drift finding names the task or one  :func:`from_drift`, ``STUCK-MISSING-INFO``
of its ACs
Agent calls ``raise_question``            :func:`from_questions`, the question's code
                                          (``MISSING-INFO``, ``CONFLICT``, ``POLICY``,
                                          or ``SAFETY`` for an agent's safety report)
A question file is invalid (tampering)    :func:`from_questions`, ``STUCK-SAFETY``
A builder guard blocked a tool call       :func:`from_guard_blocks`: ``secrets`` →
                                          ``STUCK-SAFETY``, the others → ``STUCK-POLICY``;
                                          hygiene rules (``cd-outside-subshell``,
                                          ``test-run``) do not stop (decision 0080)
Proxy, secret, registry, or database      :func:`from_error` on an error whose
unavailable after bounded retries         ``stop_code`` is ``STUCK-PERMISSION``
Timer or budget (story, run, task)        :func:`from_error` on an error whose
                                          ``stop_code`` is ``STUCK-LIMIT``, or a
                                          :data:`StopCheck` that returns a signal
========================================  ============================================

Errors carry their code in a class attribute ``stop_code``, as
``ProxyUnavailableError`` (``STUCK-PERMISSION``) and ``BudgetExhaustedError``
(``STUCK-LIMIT``) already do. Only those two codes are accepted from an error: the
others need evidence the factory gathers itself.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sqlalchemy.orm import Session, sessionmaker

from factory.checks.plan_checks import DriftFinding
from factory.db.models import Escalation, EscalationKind, EscalationStatus, StopCode
from factory.escalation.questions import (
    ImportResult,
    QuestionContext,
    QuestionError,
    read_question_file,
)

if TYPE_CHECKING:
    from factory.jira.plan_loader import Task
    from factory.rpi.schemas import CritiqueVerdict

#: Every stop code, in brief §7.10 order.
STOP_CODES: tuple[StopCode, ...] = tuple(StopCode)

#: Codes an error may carry into a stop. The rest are decided from evidence in code.
ERROR_STOP_CODES: frozenset[StopCode] = frozenset({StopCode.PERMISSION, StopCode.LIMIT})

#: The code a block by each builder guard carries (decision 0044). A guard not listed,
#: such as a hook that crashed before naming itself, counts as ``STUCK-SAFETY``.
GUARD_STOP_CODES: Mapping[str, StopCode] = {
    "secrets": StopCode.SAFETY,
    "network": StopCode.POLICY,
    "package": StopCode.POLICY,
    "edit": StopCode.POLICY,
    "tests_run": StopCode.POLICY,
    # The holdout writer reaching outside its folders breaks the isolation (decision 0087).
    "verifier": StopCode.SAFETY,
}

#: Namespace for escalation IDs the factory derives (UUID5), so a rerun gets the same ID.
ESCALATION_NAMESPACE = uuid.UUID("6f1c2a52-5d0e-4c4e-9a4b-0e6b1f6d4c31")


class StopError(Exception):
    """An error that stops the task with its ``stop_code``; raised by checks and seams."""

    stop_code: StopCode = StopCode.LIMIT


class InfrastructureUnavailableError(StopError):
    """A secret, registry, or database is unavailable after bounded retries (§7.10)."""

    stop_code = StopCode.PERMISSION


class LimitReachedError(StopError):
    """A timer or budget limit is reached: story, run, session, or task (§7.10, §7.16)."""

    stop_code = StopCode.LIMIT


@dataclass(frozen=True)
class StopSignal:
    """Why a task must stop: the code, a short reason, and what detected it.

    ``detector`` is one of ``retry_limit``, ``critic``, ``drift``, ``question``,
    ``invalid_question``, ``guard``, ``error``, or ``check``. ``question_id`` is set when
    an agent's question (already an ``escalations`` row, or about to be) is the cause.
    """

    code: StopCode
    reason: str
    detector: str
    details: Mapping[str, Any] = field(default_factory=dict)
    question_id: str | None = None


#: A check run before every RPI step: limits (E2-S2) and infrastructure checks.
#: It returns a signal, or raises a :class:`StopError`, to stop the task.
StopCheck = Callable[[Mapping[str, Any]], "StopSignal | None"]


# --- detectors ------------------------------------------------------------------------


def retry_limit(count: int, limit: int, what: str) -> StopSignal | None:
    """``STUCK-RETRY-LIMIT`` once ``count`` reaches ``limit`` (``attempts_per_check``)."""
    if count < limit:
        return None
    return StopSignal(StopCode.RETRY_LIMIT, what, "retry_limit", {"count": count, "limit": limit})


def from_verdict(verdict: CritiqueVerdict) -> StopSignal | None:
    """A critic ``block``: the code it names (the schema allows only person decisions)."""
    if verdict.verdict != "block" or verdict.stop_code is None:
        return None
    return StopSignal(
        verdict.stop_code,
        verdict.reason or "blocked by the critic",
        "critic",
        {"findings": [f.model_dump(mode="json") for f in verdict.findings]},
    )


def from_drift(findings: Iterable[DriftFinding], task: Task) -> StopSignal | None:
    """``STUCK-MISSING-INFO`` when a drift finding names ``task`` or one of its ACs.

    A finding for an AC that no task cites names no task; it is the run's to report.
    """
    subjects = {task.key, *task.ac_ids}
    mine = [f for f in findings if f.subject in subjects]
    if not mine:
        return None
    codes = {StopCode(f.stop_code) for f in mine}
    code = StopCode.MISSING_INFO if StopCode.MISSING_INFO in codes else sorted(codes)[0]
    return StopSignal(
        code,
        "; ".join(f"{f.subject}: {f.message}" for f in mine),
        "drift",
        {"subjects": [f.subject for f in mine]},
    )


#: Guard rules whose block is terminal hygiene, not a need or a risk: the block already
#: prevented the action and nothing needs a person, so it does not stop the task. The
#: block is still a ``guard_blocked`` event and the model saw the guard's message
#: (owner, decision 0080). Every other rule stops the task as before.
#:
#: Decision 0143 (owner) adds two edit-guard rules: ``outside-plan`` (a write to a file
#: the session may not change, such as a scratch ``lib.rs.new``) and ``dynamic-path`` (a
#: write target the guard cannot read, such as ``> "$f"`` in a loop). The block stops the
#: write; any file that still changed outside the session's files is caught by the
#: after-session checks (``out_of_plan``, ``write_violation``, the story test check), which
#: stop the task as before.
HYGIENE_GUARD_RULES: frozenset[str] = frozenset(
    {"cd-outside-subshell", "test-run", "outside-plan", "dynamic-path"}
)


def from_guard_blocks(blocks: Sequence[Mapping[str, Any]]) -> StopSignal | None:
    """A guard block stops the task, unless its rule is in :data:`HYGIENE_GUARD_RULES`;
    ``STUCK-SAFETY`` wins over ``STUCK-POLICY``."""
    blocks = [b for b in blocks if str(b.get("rule")) not in HYGIENE_GUARD_RULES]
    if not blocks:
        return None
    codes = [GUARD_STOP_CODES.get(str(b.get("guard")), StopCode.SAFETY) for b in blocks]
    code = StopCode.SAFETY if StopCode.SAFETY in codes else StopCode.POLICY
    first = next(b for b, c in zip(blocks, codes, strict=True) if c == code)
    return StopSignal(
        code,
        f"{len(blocks)} tool call(s) blocked by a guard; first: {first.get('reason', 'blocked')}",
        "guard",
        {
            "blocks": [
                {k: b.get(k) for k in ("guard", "rule", "reason", "tool_name", "action_id")}
                for b in blocks
            ]
        },
    )


def from_error(error: BaseException) -> StopSignal | None:
    """The stop an error carries, if its ``stop_code`` is one errors may carry."""
    code = getattr(type(error), "stop_code", None)
    if not isinstance(code, StopCode) or code not in ERROR_STOP_CODES:
        return None
    return StopSignal(
        code, str(error) or type(error).__name__, "error", {"error": type(error).__name__}
    )


def from_questions(
    folder: Path,
    answers: Mapping[uuid.UUID, str],
    is_known_id: Callable[[str], bool],
    imported: ImportResult | None = None,
) -> StopSignal | None:
    """The stop a task's questions folder calls for, after a session.

    An invalid file (one that fails :func:`read_question_file`, cites an unknown ID, or
    that ``import_questions`` refused) is ``STUCK-SAFETY``, because only tampering
    produces one (decision 0029). Otherwise the oldest question with no answer stops the
    task with its own code.
    """
    invalid: list[tuple[str, str]] = list(imported.invalid) if imported else []
    pending: StopSignal | None = None
    if folder.is_dir():
        files = sorted(folder.glob("*.json"), key=lambda p: (p.stat().st_mtime_ns, p.name))
        for path in files:
            try:
                raised = read_question_file(path)
            except QuestionError as exc:
                invalid.append((path.name, str(exc)))
                continue
            unknown = [i for i in raised.question.ids if not is_known_id(i)]
            if unknown:
                invalid.append((path.name, f"{path.name}: ID not found: {', '.join(unknown)}"))
                continue
            if pending is None and raised.escalation_id not in answers:
                pending = StopSignal(
                    raised.question.code,
                    raised.question.question,
                    "question",
                    {"ids": list(raised.question.ids), "options": list(raised.question.options)},
                    question_id=str(raised.escalation_id),
                )
    if invalid:
        by_file: dict[str, str] = {}
        for name, problem in invalid:
            by_file.setdefault(name, problem)
        return StopSignal(
            StopCode.SAFETY,
            f"{len(by_file)} invalid question file(s) in the task's questions folder",
            "invalid_question",
            {"files": [{"file": n, "problem": p} for n, p in sorted(by_file.items())]},
        )
    return pending


def should_escalate(state: Mapping[str, Any]) -> bool:
    """True when a node has stopped the task and its escalation is not yet recorded.

    Nodes set ``status`` to ``escalating``; the ``escalate`` node records the escalation
    and sets ``escalated``. The router sends the task there before anything else.
    """
    return state.get("status") == "escalating"


# --- escalation requests ----------------------------------------------------------------


@dataclass(frozen=True)
class EscalationRequest:
    """One escalation the ``escalate`` node hands on (E2-S3 diagnosis, E2-S4 issue).

    ``escalation_id`` is the question's ID when an agent's question caused it, else a
    UUID5 of the run, task, and escalation number, so a rerun repeats the same ID.
    """

    escalation_id: str
    run_id: str
    story_key: str
    task_key: str
    step: str
    code: StopCode
    reason: str
    detector: str
    details: Mapping[str, Any]
    question_id: str | None

    def to_json(self) -> dict[str, Any]:
        return {
            "escalation_id": self.escalation_id,
            "run_id": self.run_id,
            "story_key": self.story_key,
            "task_key": self.task_key,
            "step": self.step,
            "stop_code": self.code.value,
            "reason": self.reason,
            "detector": self.detector,
            "details": dict(self.details),
            "question_id": self.question_id,
        }


EscalationSink = Callable[[EscalationRequest], None]


def escalation_id(run_id: str, task_key: str, number: int) -> str:
    """The derived ID of a task's ``number``-th escalation in a run."""
    return str(uuid.uuid5(ESCALATION_NAMESPACE, f"{run_id}/{task_key}/{number}"))


#: The stop code of an escalation already recorded under an ID, or ``None`` (decision 0126).
EscalationCodeLookup = Callable[[str], str | None]


def database_escalation_code_lookup(
    session_factory: sessionmaker[Session],
) -> EscalationCodeLookup:
    """An :data:`EscalationCodeLookup` reading the ``escalations`` row's stop code."""

    def lookup(ident: str) -> str | None:
        with session_factory() as session:
            row = session.get(Escalation, uuid.UUID(ident))
            if row is None or row.stop_code is None:
                return None
            return row.stop_code.value

    return lookup


def database_escalation_sink(
    session_factory: sessionmaker[Session], context: QuestionContext
) -> EscalationSink:
    """An :data:`EscalationSink` that writes one open ``escalations`` row per request.

    A request caused by a question needs no new row: ``import_questions`` wrote it under
    the question's ID. Any other request is written once under its ID, so a rerun of
    the ``escalate`` node adds nothing. The reason is the row's ``question`` until the
    diagnosis session (E2-S3) writes its explanation.
    """

    def sink(request: EscalationRequest) -> None:
        row_id = uuid.UUID(request.escalation_id)
        with session_factory() as session, session.begin():
            if session.get(Escalation, row_id) is not None or request.question_id is not None:
                return
            session.add(
                Escalation(
                    id=row_id,
                    run_id=context.run_id,
                    story_id=context.story_id,
                    task_id=context.task_id,
                    kind=EscalationKind.ESCALATION,
                    stop_code=request.code,
                    status=EscalationStatus.OPEN,
                    ids=[],
                    question=request.reason,
                    options=[],
                )
            )

    return sink


#: Mirrors one failed check of one attempt into ``attempts``; returns the new count.
#: Arguments: check name, fingerprint, attempt source (decision 0044).
AttemptRecorder = Callable[[str, str, str], int]


def database_attempt_recorder(
    session_factory: sessionmaker[Session], task_id: uuid.UUID
) -> AttemptRecorder:
    """An :data:`AttemptRecorder` for ``tasks.id`` = ``task_id``; one transaction per call."""
    from factory.checks.fingerprints import record_attempt

    def record(check_name: str, fp: str, source: str) -> int:
        with session_factory() as session, session.begin():
            return record_attempt(task_id, check_name, fp, session, source=source)

    return record


__all__ = [
    "ERROR_STOP_CODES",
    "ESCALATION_NAMESPACE",
    "GUARD_STOP_CODES",
    "HYGIENE_GUARD_RULES",
    "STOP_CODES",
    "AttemptRecorder",
    "EscalationCodeLookup",
    "EscalationRequest",
    "EscalationSink",
    "InfrastructureUnavailableError",
    "LimitReachedError",
    "StopCheck",
    "StopCode",
    "StopError",
    "StopSignal",
    "database_attempt_recorder",
    "database_escalation_code_lookup",
    "database_escalation_sink",
    "escalation_id",
    "from_drift",
    "from_error",
    "from_guard_blocks",
    "from_questions",
    "from_verdict",
    "retry_limit",
    "should_escalate",
]
