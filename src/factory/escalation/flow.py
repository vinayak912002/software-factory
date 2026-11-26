"""From a stop to its issue: the ``escalate`` node's sink (brief §7.10; decisions 0051, 0054).

:class:`EscalationFlow` is the :data:`~factory.escalation.stop_codes.EscalationSink` the
RPI chain's ``escalate`` node calls (``RpiContext(on_escalation=...)``). For each
:class:`~factory.escalation.stop_codes.EscalationRequest` it does, in order:

1. write the ``escalations`` row (:func:`database_escalation_sink`; a question's row was
   written by ``import_questions`` already);
2. run the diagnosis session (:func:`run_diagnosis`);
3. build the :class:`IssueSpec`, with ``what_was_tried`` from the task's ``attempts`` rows
   and RPI session files and ``blocked_work`` from the Jira plan;
4. write the issue (:func:`create_escalation_issue`, dry-run file or live GitHub issue);
5. save the issue file's path in ``escalations.issue_ref``;
6. notify the owner (:func:`notify_owner`) with :func:`issue_message`.

Failures:

- A diagnosis that fails or raises gives the labeled "not available" text; the issue is
  still written.
- A notification that fails is an event (``notification_failed``); the issue stands and a
  rerun tries the notification again.
- An issue that cannot be written (live GitHub unavailable, ``STUCK-PERMISSION``) raises,
  after a ``escalation_issue_failed`` event: the ``escalate`` node fails, and the rerun
  reuses the row and the diagnosis and tries the issue again.

Repeat-safe: the row is written once, the diagnosis outcome and the issue file are reused,
and a sent notification leaves a marker at ``runs/<run>/github/notifications/<id>.json``
so a rerun sends none.
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from factory.agents.runner import AgentRunner
from factory.checks.fingerprints import error_fingerprint
from factory.checks.limits import CostSink
from factory.config import FactoryConfig
from factory.db.models import Attempt, Escalation
from factory.escalation.diagnosis import (
    DIAGNOSIS_FAILED_EVENT,
    EventSink,
    run_diagnosis,
    unavailable_text,
)
from factory.escalation.github_issues import (
    IssueSpec,
    create_escalation_issue,
    github_dir,
)
from factory.escalation.notify import issue_message, notify_owner
from factory.escalation.questions import QuestionContext
from factory.escalation.stop_codes import EscalationRequest, database_escalation_sink
from factory.jira.plan_loader import JiraPlan
from factory.records.sink import RecordSink

#: Folder under ``runs/<run-id>/github/`` holding one marker per notification sent.
NOTIFICATIONS_DIR = "notifications"

ISSUE_EVENT = "escalation_issue"
ISSUE_FAILED_EVENT = "escalation_issue_failed"
NOTIFIED_EVENT = "escalation_notified"
NOTIFICATION_FAILED_EVENT = "notification_failed"
NOTIFICATION_SKIPPED_EVENT = "notification_skipped"

#: The RPI work steps, in chain order, for listing session files.
_STEP_ORDER = ("research", "plan", "critique", "implement")
_SESSION_FILE = re.compile(r"(?P<step>research|plan|critique|implement)-(?P<n>[0-9]+)\.json")
_TEST_FILE = re.compile(r"tests-(?P<source>attempt-[0-9]+)\.json")
_REVISION_FILE = re.compile(r"revision-(?P<round>[0-9]+)-(?P<source>[a-z]+)\.json")
#: Who asked for each revision, by the ``source`` in its file name.
_REVISION_SOURCES = {
    "structure": "the plan structure check",
    "critic": "the critic",
    "owner": "the owner",
}
_ATTEMPT = re.compile(r"attempt-(?P<n>[0-9]+)")

Diagnose = Callable[[EscalationRequest], str]
CreateIssue = Callable[[IssueSpec, FactoryConfig], Path]
Notify = Callable[[FactoryConfig, str], bool]


class EscalationFlowError(RuntimeError):
    """The flow cannot finish: the escalation's row is missing."""


@dataclass(frozen=True)
class EscalationOutcome:
    """What one run of the flow produced (or reused)."""

    escalation_id: str
    diagnosis: str
    issue_path: Path
    notified: bool


# --- what was tried -----------------------------------------------------------------------


def _attempt_key(source: str) -> tuple[int, str]:
    match = _ATTEMPT.fullmatch(source)
    return (int(match.group("n")), source) if match else (1 << 30, source)


def _read_json(path: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def failed_checks(
    session_factory: sessionmaker[Session], task_id: uuid.UUID | None
) -> dict[str, list[str]]:
    """The task's ``attempts`` rows as ``{source: [check name, ...]}``, names sorted."""
    if task_id is None:
        return {}
    out: dict[str, set[str]] = {}
    with session_factory() as session:
        for row in session.scalars(select(Attempt).where(Attempt.task_id == task_id)):
            out.setdefault(row.source, set()).add(row.check_name)
    return {source: sorted(names) for source, names in out.items()}


def _test_runs(rpi: Path) -> dict[str, dict[str, Any]]:
    """The failed test runs saved in the task's folder, by source (``attempt-<n>``)."""
    runs: dict[str, dict[str, Any]] = {}
    if rpi.is_dir():
        for path in rpi.glob("tests-attempt-*.json"):
            match = _TEST_FILE.fullmatch(path.name)
            if match:
                data = _read_json(path)
                if not data.get("passed"):
                    runs[match.group("source")] = data
    return runs


def _sessions(rpi: Path) -> list[str]:
    """One line per saved RPI session file, in chain order then session number."""
    found: list[tuple[int, int, str]] = []
    if rpi.is_dir():
        for path in rpi.glob("*.json"):
            match = _SESSION_FILE.fullmatch(path.name)
            if not match:
                continue
            step, n = match.group("step"), int(match.group("n"))
            data = _read_json(path)
            result = data.get("result") or {}
            tier = (data.get("model") or {}).get("tier", "?")
            line = f"{step} session {n} ({data.get('role', '?')}, {tier} tier): "
            line += f"ended {result.get('status', '?')}"
            if result.get("stop_reason"):
                line += f" ({result['stop_reason']})"
            found.append((_STEP_ORDER.index(step), n, line))
    return [line for _, _, line in sorted(found)]


def revision_fingerprint(findings: Sequence[Mapping[str, Any]]) -> str:
    """The fingerprint of one revision's findings: the same failure gives the same value.

    The findings' ``cites: text`` lines, sorted, through :func:`error_fingerprint`.
    """
    lines = sorted(f"{f.get('cites', '')}: {f.get('text', '')}" for f in findings)
    return error_fingerprint("\n".join(lines))


def _revisions(rpi: Path) -> list[str]:
    """One line per planning round sent back for revision, in round order (decision 0086).

    Each names who asked, the findings' fingerprint (12 hex digits), and the findings.
    """
    found: list[tuple[int, str]] = []
    if rpi.is_dir():
        for path in rpi.glob("revision-*.json"):
            match = _REVISION_FILE.fullmatch(path.name)
            if not match:
                continue
            findings = [f for f in _read_json(path).get("findings") or [] if isinstance(f, dict)]
            source = match.group("source")
            who = _REVISION_SOURCES.get(source, source)
            texts = "; ".join(f"{f.get('cites', '?')}: {f.get('text', '')}" for f in findings)
            line = (
                f"plan round {match.group('round')}: {who} asked for a revision "
                f"(fingerprint {revision_fingerprint(findings)[:12]}): {texts or 'no findings'}"
            )
            found.append((int(match.group("round")), line))
    return [line for _, line in sorted(found)]


def what_was_tried(
    config: FactoryConfig,
    request: EscalationRequest,
    attempts: Mapping[str, Sequence[str]],
) -> list[str]:
    """One entry per failed attempt, or the planning rounds and sessions when no test ran.

    An attempt is a failed test run (``attempt-<n>``): its failed checks come from the
    ``attempts`` rows (``attempts``), or from the saved test run when no row names it, and
    its log from the saved test run. A stop before any test run failed (a critic block, a
    question, a limit, a revise cap) lists each planning round sent back for revision,
    with its findings and their fingerprint, then the task's sessions (decision 0086).
    """
    rpi = config.rpi_dir(request.run_id, request.story_key, request.task_key)
    runs = _test_runs(rpi)
    sources = sorted(set(attempts) | set(runs), key=_attempt_key)
    entries: list[str] = []
    for source in sources:
        checks = list(attempts.get(source, ()))
        run = runs.get(source, {})
        if not checks:
            checks = sorted({f"{f['kind']} {f['name']}" for f in run.get("failures", [])})
        entry = f"{source}: implemented the plan; the test run failed"
        if checks:
            entry += f" {len(checks)} check(s): {', '.join(checks)}"
        if run.get("log"):
            entry += f" (log: {run['log']})"
        entries.append(entry)
    return entries or [*_revisions(rpi), *_sessions(rpi)]


# --- blocked work -----------------------------------------------------------------------


def blocked_work(plan: JiraPlan, task_key: str, story_key: str) -> list[str]:
    """Jira keys the stopped task blocks: tasks (directly or through others), then stories.

    The stories are the stopped task's own, which cannot finish, and each blocked task's,
    in plan order.
    """
    blocked: set[str] = set()
    changed = True
    while changed:
        changed = False
        for task in plan.tasks:
            if task.key in blocked or task.key == task_key:
                continue
            if any(d == task_key or d in blocked for d in task.depends_on):
                blocked.add(task.key)
                changed = True
    tasks = [t for t in plan.tasks if t.key in blocked]
    story_keys = {story_key, *(t.story_key for t in tasks)}
    stories = [s.key for s in plan.stories if s.key in story_keys]
    if story_key and story_key not in stories:
        stories.insert(0, story_key)
    return [t.key for t in tasks] + stories


# --- notifications ----------------------------------------------------------------------


def notification_path(config: FactoryConfig, run_id: str, escalation_id: str) -> Path:
    """The marker a sent notification leaves, so a rerun sends none."""
    name = str(uuid.UUID(escalation_id))
    return github_dir(config, run_id) / NOTIFICATIONS_DIR / f"{name}.json"


def _write_marker(path: Path, data: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.tmp")
    temp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8", newline="\n")
    temp.replace(path)


# --- the flow ---------------------------------------------------------------------------


def _no_event(_kind: str, _message: str, _data: dict[str, Any]) -> None:
    return None


@dataclass(frozen=True)
class EscalationFlow:
    """The ``escalate`` node's sink: row, diagnosis, issue, ``issue_ref``, notification.

    ``context`` names the run, story, and task rows. ``plan`` is the run's Jira plan.
    ``runner`` runs the diagnosis session; ``record_sink`` and ``on_cost`` receive its
    record and cost. ``diagnose``, ``create_issue``, and ``notify`` replace the real steps
    (tests); ``now`` fixes the clock.
    """

    config: FactoryConfig
    session_factory: sessionmaker[Session]
    context: QuestionContext
    plan: JiraPlan
    runner: AgentRunner
    record_sink: RecordSink | None = None
    on_cost: CostSink | None = None
    on_event: EventSink | None = None
    diagnose: Diagnose | None = None
    create_issue: CreateIssue = create_escalation_issue
    notify: Notify = notify_owner
    now: Callable[[], datetime] = field(default=lambda: datetime.now(UTC))

    def __call__(self, request: EscalationRequest) -> None:
        self.run(request)

    def emit(self, kind: str, message: str, data: dict[str, Any]) -> None:
        (self.on_event or _no_event)(kind, message, data)

    def run(self, request: EscalationRequest) -> EscalationOutcome:
        """Run every step for ``request``; a rerun reuses what the first run wrote."""
        base = {"escalation_id": request.escalation_id, "stop_code": request.code.value}
        database_escalation_sink(self.session_factory, self.context)(request)
        text = self.diagnosis(request, base)
        spec = IssueSpec.from_escalation(
            request,
            diagnosis=text,
            what_was_tried=what_was_tried(
                self.config,
                request,
                failed_checks(self.session_factory, self.context.task_id),
            ),
            blocked_work=blocked_work(self.plan, request.task_key, request.story_key),
        )
        try:
            path = self.create_issue(spec, self.config)
        except Exception as error:
            self.emit(
                ISSUE_FAILED_EVENT,
                f"{request.task_key}: the escalation issue could not be written "
                f"({type(error).__name__}: {error})",
                {**base, "error": type(error).__name__},
            )
            raise
        self.save_issue_ref(request, path)
        self.emit(
            ISSUE_EVENT,
            f"{request.task_key}: escalation issue {path.name} written",
            {**base, "issue_ref": str(path)},
        )
        notified = self.notify_once(request, path, base)
        return EscalationOutcome(request.escalation_id, text, path, notified)

    def diagnosis(self, request: EscalationRequest, base: dict[str, Any]) -> str:
        """The labeled diagnosis text; never raises."""
        try:
            if self.diagnose is not None:
                return self.diagnose(request)
            return run_diagnosis(
                request,
                self.runner,
                config=self.config,
                record_sink=self.record_sink,
                on_cost=self.on_cost,
                on_event=self.on_event,
            )
        except Exception as error:  # the issue must be written without a diagnosis
            reason = f"the diagnosis failed ({type(error).__name__}: {error})"
            self.emit(DIAGNOSIS_FAILED_EVENT, reason, {**base, "error": type(error).__name__})
            return unavailable_text(reason)

    def save_issue_ref(self, request: EscalationRequest, path: Path) -> None:
        with self.session_factory() as session, session.begin():
            row = session.get(Escalation, uuid.UUID(request.escalation_id))
            if row is None:
                raise EscalationFlowError(
                    f"escalation {request.escalation_id} has no escalations row"
                )
            if row.issue_ref != str(path):
                row.issue_ref = str(path)

    def notify_once(self, request: EscalationRequest, path: Path, base: dict[str, Any]) -> bool:
        """Send the notification unless a marker says it was sent; ``True`` once sent."""
        marker = notification_path(self.config, request.run_id, request.escalation_id)
        if marker.is_file():
            return True
        message = issue_message(path)
        try:
            sent = self.notify(self.config, message)
        except Exception as error:  # the issue stands; a rerun tries again
            self.emit(
                NOTIFICATION_FAILED_EVENT,
                f"{request.task_key}: the owner was not notified ({error})",
                {**base, "error": type(error).__name__},
            )
            return False
        if not sent:
            self.emit(
                NOTIFICATION_SKIPPED_EVENT,
                f"{request.task_key}: NOTIFY_WEBHOOK_URL is not set; no notification sent",
                base,
            )
            return False
        _write_marker(
            marker,
            {
                "escalation_id": request.escalation_id,
                "issue_ref": str(path),
                "sent_at": self.now().astimezone(UTC).isoformat(),
                "message": message,
            },
        )
        self.emit(NOTIFIED_EVENT, f"{request.task_key}: owner notified", base)
        return True


__all__ = [
    "ISSUE_EVENT",
    "ISSUE_FAILED_EVENT",
    "NOTIFICATIONS_DIR",
    "NOTIFICATION_FAILED_EVENT",
    "NOTIFICATION_SKIPPED_EVENT",
    "NOTIFIED_EVENT",
    "CreateIssue",
    "Diagnose",
    "EscalationFlow",
    "EscalationFlowError",
    "EscalationOutcome",
    "Notify",
    "blocked_work",
    "failed_checks",
    "notification_path",
    "what_was_tried",
]
