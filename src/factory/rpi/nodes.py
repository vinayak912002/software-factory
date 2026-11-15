"""The RPI chain for one Jira task: research, plan, critique, implement (brief §7.15).

Code runs every step and decides every transition (§7.1). Each node returns the step
that comes next in ``next_step``; ``factory.graph.builder`` only follows it, and only
along the edges it allows. A model never chooses the path.

Steps, in order: ``baseline_tests`` → ``research`` → ``plan`` → ``plan_structure_check``
→ ``critique`` → (``await_plan_approval`` when high risk) → ``implement`` → ``test_run``.

Rules the nodes apply (decision 0034):

- **Sessions.** A session that ends ``failed``/``stopped`` without a question, or with
  no valid output, is run again in a fresh session. A research note that fails the code
  checks is run again with the problems in its bundle. Either way, after
  ``limits.attempts_per_check`` tries of one step the task escalates with
  ``STUCK-RETRY-LIMIT``.
- **Questions.** A session that leaves an unanswered question in the task's questions
  folder pauses the task with the question's stop code.
- **Critique gate.** ``pass`` continues (to the owner's approval if high risk);
  ``revise`` and a structurally invalid plan return to ``plan`` with the findings, and
  the ``attempts_per_check``-th revise of a planning cycle escalates with
  ``STUCK-RETRY-LIMIT``; ``block`` escalates with the critic's stop code.
- **Retry ladder.** Each failure's fingerprint is counted over the task's test runs; the
  run's level is its highest count. Level 1: implement again with the log. Level 2:
  plan again (a new planning cycle) and critique, then implement on
  ``implementer_replan_tier`` from then on. Level ``attempts_per_check``: escalate with
  ``STUCK-RETRY-LIMIT``.

Handoff records (§7.8; decision 0041). With :attr:`RpiContext.on_record` set, every
session ends with one record, including a failed one: research, plan, and critique
sessions right after the session; an implementation session after its test run, whose
``tests`` and ``checks`` it carries (or right away when the session is not usable). The
worktree is snapshotted with git around each session, and the diff and any new commit
are saved in the session file, so a rerun rebuilds the same record. With
:attr:`RpiContext.handoff_lookup` set, each bundle carries the records it returns,
looked up just before the bundle is built.

Every node is safe to repeat (§7.1). A session's result is saved to
``rpi_dir/<step>-<n>.json`` before the node returns, where ``n`` comes from the state the
node started from; a rerun finds the file and reuses it instead of starting a new
session. Test runs are saved the same way as ``tests-<label>.json``. The state holds
only counters, statuses, and paths relative to ``workspace_root``.
"""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol, TypedDict

from pydantic import BaseModel, TypeAdapter

from factory.agents.runner import AgentRunner, ModelSpec, SessionResult
from factory.checks.fingerprints import error_fingerprint
from factory.checks.plan_checks import glob_match
from factory.config import FactoryConfig
from factory.db.models import Role, SessionStatus, StopCode
from factory.escalation.questions import QuestionError, questions_dir, read_question_file
from factory.jira.plan_loader import Task
from factory.observability.events import EventSink
from factory.observability.tracing import Tracing
from factory.records.schema import session_name
from factory.records.sink import (
    HandoffLookup,
    RecordSink,
    WorktreeSnapshot,
    build_record,
    git_changes,
    snapshot_worktree,
)
from factory.rpi.schemas import CritiqueVerdict, ImplementationPlan, ResearchNote
from factory.rpi.test_runner import (
    ContainerExecutor,
    Fingerprinter,
    run_task_tests,
)
from factory.spec.bundles import BundleBuilder, BundleSpec
from factory.spec.index import SpecIndex, SpecLookupError

logger = logging.getLogger(__name__)

RpiStep = Literal[
    "baseline_tests",
    "research",
    "plan",
    "plan_structure_check",
    "critique",
    "await_plan_approval",
    "implement",
    "test_run",
]
RPI_STEPS: tuple[RpiStep, ...] = (
    "baseline_tests",
    "research",
    "plan",
    "plan_structure_check",
    "critique",
    "await_plan_approval",
    "implement",
    "test_run",
)
NextStep = RpiStep | Literal["end"]
RpiStatus = Literal["running", "awaiting_approval", "escalated", "stopped", "done"]


class RpiState(TypedDict):
    """The state of one task's RPI chain. Plain JSON values only (decision 0023)."""

    run_id: str
    story_key: str
    task_key: str
    status: RpiStatus
    """``running`` until the task is ``done``, ``escalated``, ``awaiting_approval``, or
    ``stopped`` by the owner's ``block``."""
    step: RpiStep | None
    """The step that last ran."""
    next_step: NextStep
    sessions: dict[str, int]
    """Sessions started per step (``research``, ``plan``, ``critique``, ``implement``)."""
    step_tries: int
    """Failed tries of the step being retried; reset when a step succeeds."""
    note_problems: list[str]
    """What the last research note failed, for the retry bundle."""
    research_note: str | None
    """Session record holding the accepted research note."""
    plan: str | None
    """Session record holding the latest plan."""
    plan_round: int
    """Session number of the latest plan; the ``plan_reviews`` round."""
    plan_cycle: int
    """Planning cycles: 1, plus one per retry-ladder re-plan."""
    revise_count: int
    """Revise verdicts (critic or structure check) in the current planning cycle."""
    revision: str | None
    """File with the previous plan and the findings the next plan must answer."""
    critique: str | None
    """Session record of the critic verdict that passed the current plan."""
    high_risk: bool
    approved_plan: str | None
    """Session record of the plan implementation follows."""
    test_runs: int
    """Test runs after an implementation (the baseline is not counted)."""
    latest_log: str | None
    fingerprint_counts: dict[str, int]
    replan: bool
    """True once the ladder re-planned: implementation runs on the re-plan tier."""
    stop_code: str | None
    stop_reason: str | None
    question_id: str | None


_RPI_STATE_ADAPTER: TypeAdapter[RpiState] = TypeAdapter(RpiState)


def validate_rpi_state(data: object) -> RpiState:
    """Check ``data`` against :class:`RpiState` in strict mode."""
    return _RPI_STATE_ADAPTER.validate_python(data, strict=True)


def new_rpi_state(run_id: str, story_key: str, task_key: str) -> RpiState:
    """The state a task's RPI chain starts with."""
    return {
        "run_id": run_id,
        "story_key": story_key,
        "task_key": task_key,
        "status": "running",
        "step": None,
        "next_step": "baseline_tests",
        "sessions": {},
        "step_tries": 0,
        "note_problems": [],
        "research_note": None,
        "plan": None,
        "plan_round": 0,
        "plan_cycle": 1,
        "revise_count": 0,
        "revision": None,
        "critique": None,
        "high_risk": False,
        "approved_plan": None,
        "test_runs": 0,
        "latest_log": None,
        "fingerprint_counts": {},
        "replan": False,
        "stop_code": None,
        "stop_reason": None,
        "question_id": None,
    }


# --- seams --------------------------------------------------------------------------


@dataclass(frozen=True)
class OwnerApproval:
    """The owner's answer on a ``factory-plan-approval`` issue (§7.10).

    E2-S4 parses ``pass``, ``revise: <feedback>``, or ``block: <reason>`` from the issue;
    ``text`` is the feedback or reason.
    """

    verdict: Literal["pass", "revise", "block"]
    text: str = ""


#: ``(task_key, plan_round) -> OwnerApproval | None``; ``None`` means no answer yet.
PlanApprovalLookup = Callable[[str, int], OwnerApproval | None]


@dataclass(frozen=True)
class VerdictRecord:
    """One critic verdict, for the ``plan_reviews`` table (§7.2, §7.15)."""

    task_key: str
    round: int
    verdict: Literal["pass", "revise", "block"]
    findings: list[dict[str, Any]]
    reason: str | None
    stop_code: StopCode | None


VerdictSink = Callable[[VerdictRecord], None]


@dataclass(frozen=True)
class RpiContext:
    """What the nodes need that is not run state: config, index, task, and seams.

    ``worktree`` and ``pack_snapshot`` come from ``factory.graph.worktree``. ``answers``
    maps an escalation ID to the owner's answer. ``plan_approval`` is the stub for
    E2-S4's plan-approval issue; without it a high-risk task waits.

    ``on_record`` receives each session's handoff record, and ``handoff_lookup`` gives the
    records each bundle carries (in place of the fixed ``handoff_records``). ``snapshot``
    reads the worktree for ``verified``; it is used only when ``on_record`` is set.

    ``tracing`` puts each session that runs (not one reused on a rerun) in a session
    span, with a child span per tool call (decision 0042).
    """

    config: FactoryConfig
    index: SpecIndex
    task: Task
    runner: AgentRunner
    worktree: Path
    pack_snapshot: Path
    executor: ContainerExecutor | None = None
    fingerprinter: Fingerprinter = error_fingerprint
    handoff_records: Sequence[Mapping[str, Any]] = ()
    answers: Mapping[uuid.UUID, str] = field(default_factory=dict)
    plan_approval: PlanApprovalLookup | None = None
    on_event: EventSink | None = None
    on_verdict: VerdictSink | None = None
    on_record: RecordSink | None = None
    handoff_lookup: HandoffLookup | None = None
    snapshot: Callable[[Path], WorktreeSnapshot] = snapshot_worktree
    tracing: Tracing | None = None


#: The role that runs each session step.
STEP_ROLES: dict[str, Role] = {
    "research": Role.RESEARCHER,
    "plan": Role.PLANNER,
    "critique": Role.CRITIC,
    "implement": Role.IMPLEMENTER,
}


RpiUpdate = dict[str, Any]


class RpiNode(Protocol):
    """An RPI node. The parameter is named ``state`` to match LangGraph's node protocol."""

    __name__: str

    def __call__(self, state: RpiState) -> RpiUpdate: ...


# --- code checks ---------------------------------------------------------------------


def _safe_relative(path: str) -> bool:
    parts = path.split("/")
    return (
        bool(path)
        and "\\" not in path
        and not path.startswith("/")
        and ":" not in parts[0]
        and all(p not in ("", ".", "..") for p in parts)
    )


def check_research_note(
    note: ResearchNote, index: SpecIndex, task: Task, worktree: Path
) -> list[str]:
    """§7.15 step 2: every ID and section resolves; every path exists or is a task file."""
    problems: list[str] = []
    for ident in note.ids:
        try:
            index.get_by_id(ident)
        except SpecLookupError:
            problems.append(f"ID {ident} is not in the spec index")
    for section in note.sections:
        try:
            index.get_section(section.file, section.heading)
        except SpecLookupError:
            problems.append(f"section {section.file}#{section.heading} is not in the spec index")
    root = worktree.resolve()
    for path in note.code_files:
        if path in task.files:
            continue
        if not _safe_relative(path):
            problems.append(f"code file {path!r} is not a relative path inside the worktree")
            continue
        target = (root / path).resolve()
        if not target.is_relative_to(root) or not target.exists():
            problems.append(f"code file {path} does not exist and is not one of the task's files")
    return problems


def check_plan_structure(plan: ImplementationPlan, task: Task, index: SpecIndex) -> list[str]:
    """§7.15 step 3: files, test IDs, and cited IDs stay inside the task."""
    problems: list[str] = []
    task_files = set(task.files)
    task_tests = {str(t) for t in task.test_ids}
    task_ids = set(task.ac_ids) | set(task.br_ids)
    for path in plan.files:
        if path not in task_files:
            problems.append(f"plan file {path} is not one of the task's files")
    for test_id in plan.test_ids:
        if test_id not in task_tests:
            problems.append(f"plan test ID {test_id} is not one of the task's test IDs")
    for number, step in enumerate(plan.steps, 1):
        for path in step.files:
            if path not in plan.files:
                problems.append(f"step {number}: file {path} is not in the plan's files")
        for test_id in step.test_ids:
            if test_id not in plan.test_ids:
                problems.append(f"step {number}: test ID {test_id} is not in the plan's test IDs")
        for ident in step.cited_ids:
            if ident in task_ids:
                continue
            try:
                index.get_by_id(ident)
            except SpecLookupError:
                problems.append(f"step {number}: cited ID {ident} is not in the spec index")
    return problems


def is_high_risk(task: Task, plan: ImplementationPlan, config: FactoryConfig) -> bool:
    """§7.15 step 5: Jira ``risk`` is ``high``, or a plan file matches a high-risk glob."""
    if task.risk == "high":
        return True
    return any(
        glob_match(path, pattern)
        for path in plan.files
        for pattern in config.critique.high_risk_paths
    )


# --- files ---------------------------------------------------------------------------


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.tmp")
    text = json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    temp.write_text(text, encoding="utf-8", newline="\n")
    temp.replace(path)


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


class _Chain:
    """The nodes of one task's chain, sharing one :class:`RpiContext`."""

    def __init__(self, ctx: RpiContext) -> None:
        self.ctx = ctx
        self.limit = ctx.config.limits.attempts_per_check

    # --- paths ----------------------------------------------------------------------

    def rpi_dir(self, state: RpiState) -> Path:
        return self.ctx.config.rpi_dir(state["run_id"], state["story_key"], state["task_key"])

    def rel(self, path: Path) -> str:
        return path.resolve().relative_to(self.ctx.config.workspace_root.resolve()).as_posix()

    def abs(self, rel: str) -> Path:
        return self.ctx.config.workspace_root / rel

    def output(self, rel: str | None) -> dict[str, Any]:
        """The structured output in a saved session record."""
        if rel is None:
            raise RuntimeError("RPI state points at no session record")
        result = SessionResult.model_validate(_read_json(self.abs(rel))["result"])
        if result.structured_output is None:
            raise RuntimeError(f"session record {rel} has no structured output")
        return result.structured_output

    # --- shared pieces --------------------------------------------------------------

    def spec(self, state: RpiState) -> BundleSpec:
        """The task's bundle spec; called only when a bundle is about to be built."""
        log = state["latest_log"]
        lookup = self.ctx.handoff_lookup
        records = lookup(state["run_id"], self.ctx.task) if lookup else self.ctx.handoff_records
        return BundleSpec.from_task(
            self.ctx.task,
            test_log_path=self.abs(log) if log else None,
            handoff_records=records,
        )

    def bundles(self, state: RpiState) -> BundleBuilder:
        return BundleBuilder(
            self.ctx.config, self.ctx.index, state["run_id"], answers=self.ctx.answers
        )

    def emit(self, kind: str, message: str, data: dict[str, Any]) -> None:
        if self.ctx.on_event is not None:
            self.ctx.on_event(kind, message, data)

    def halt(
        self, status: RpiStatus, *, stop_code: str | None = None, reason: str, **extra: Any
    ) -> RpiUpdate:
        return {
            "status": status,
            "stop_code": stop_code,
            "stop_reason": reason,
            "next_step": "end",
            **extra,
        }

    def session(
        self,
        state: RpiState,
        step: str,
        role: Role,
        schema: type[BaseModel] | None,
        make_bundle: Callable[[], Path],
    ) -> tuple[int, SessionResult, Path]:
        """Run session ``n`` of ``step``, or reuse its saved record on a rerun."""
        n = state["sessions"].get(step, 0) + 1
        record = self.rpi_dir(state) / f"{step}-{n}.json"
        if record.is_file():
            result = SessionResult.model_validate(_read_json(record)["result"])
            return n, result, record
        bundle = make_bundle()
        model = ModelSpec.for_role(
            self.ctx.config, role, replan=state["replan"] and role == Role.IMPLEMENTER
        )
        before = self.ctx.snapshot(self.ctx.worktree) if self.ctx.on_record else None
        result = self.run_traced(state, step, n, role, bundle, model, schema)
        changes = None
        if before is not None:
            after = self.ctx.snapshot(self.ctx.worktree)
            changes = git_changes(self.ctx.worktree, before, after)
        _write_json(
            record,
            {
                "step": step,
                "session": n,
                "role": role.value,
                "bundle": self.rel(bundle),
                "model": model.model_dump(mode="json"),
                "result": result.model_dump(mode="json"),
                "worktree": changes,
            },
        )
        self.emit(
            "rpi_session",
            f"{state['task_key']}: {step} session {n} ended {result.status}",
            {
                "step": step,
                "session": n,
                "role": role.value,
                "model": model.model,
                "record": self.rel(record),
            },
        )
        return n, result, record

    def run_traced(
        self,
        state: RpiState,
        step: str,
        n: int,
        role: Role,
        bundle: Path,
        model: ModelSpec,
        schema: type[BaseModel] | None,
    ) -> SessionResult:
        """Run the session, inside a session span when tracing is on."""
        tracing = self.ctx.tracing
        task = state["task_key"]
        if tracing is None:
            return self.ctx.runner.run_session(role, bundle, task, model, schema)
        name = session_name(state["run_id"], state["story_key"], task, role, n)
        with tracing.session(
            state["run_id"],
            name,
            role=role.value,
            task=task,
            story=state["story_key"],
            attempt=n,
            model=model.model,
            tier=model.tier,
            step=step,
        ) as span:
            result = self.ctx.runner.run_session(role, bundle, task, model, schema)
            tracing.end_session(span, result)
        return result

    def record(
        self, state: RpiState, step: str, n: int, tests: dict[str, Any] | None = None
    ) -> None:
        """Send session ``n`` of ``step``'s handoff record to ``on_record`` (§7.8).

        Built from the saved session file, so a rerun sends the same record again.
        """
        if self.ctx.on_record is None:
            return
        saved = _read_json(self.rpi_dir(state) / f"{step}-{n}.json")
        name = session_name(
            state["run_id"], state["story_key"], state["task_key"], STEP_ROLES[step], n
        )
        built = build_record(
            name,
            SessionResult.model_validate(saved["result"]),
            worktree_changes=saved.get("worktree"),
            tests=tests,
        )
        if built.problems:
            self.emit(
                "record_notes_dropped",
                f"{name}: agent notes failed the record check; saved as failed",
                {"session": name, "problems": built.problems},
            )
        self.ctx.on_record(built.record)

    def open_question(self, state: RpiState) -> tuple[uuid.UUID, StopCode] | None:
        """The oldest question in the task's questions folder with no answer yet."""
        folder = questions_dir(self.rpi_dir(state))
        if not folder.is_dir():
            return None
        files = sorted(folder.glob("*.json"), key=lambda p: (p.stat().st_mtime_ns, p.name))
        for path in files:
            try:
                raised = read_question_file(path)
            except QuestionError:
                continue  # import_questions reports invalid files
            if raised.escalation_id not in self.ctx.answers:
                return raised.escalation_id, raised.question.code
        return None

    def retry(self, state: RpiState, step: RpiStep, n: int, reason: str, **extra: Any) -> RpiUpdate:
        """Count one failed try of ``step``; run it again, or escalate at the limit."""
        tries = state["step_tries"] + 1
        sessions = {**state["sessions"], step: n}
        if tries >= self.limit:
            return self.halt(
                "escalated",
                stop_code=StopCode.RETRY_LIMIT.value,
                reason=f"{step} failed {tries} times; last: {reason}",
                sessions=sessions,
                step_tries=tries,
                **extra,
            )
        return {"sessions": sessions, "step_tries": tries, "next_step": step, **extra}

    def checked(
        self, state: RpiState, step: RpiStep, n: int, result: SessionResult, needs_output: bool
    ) -> RpiUpdate | None:
        """An update that pauses or retries after a session, or ``None`` if it is usable."""
        question = self.open_question(state)
        if question is not None:
            escalation_id, code = question
            return self.halt(
                "escalated",
                stop_code=code.value,
                reason=f"{step} session {n} raised a question",
                question_id=str(escalation_id),
                sessions={**state["sessions"], step: n},
            )
        if result.status != SessionStatus.DONE:
            return self.retry(state, step, n, f"session ended {result.status}")
        if needs_output and result.structured_output is None:
            return self.retry(state, step, n, "session returned no structured output")
        return None

    def revise(
        self,
        state: RpiState,
        source: str,
        findings: list[dict[str, Any]],
        *,
        counts: bool = True,
        **extra: Any,
    ) -> RpiUpdate:
        """Send the plan back to the planner with ``findings``, or escalate at the cap."""
        count = state["revise_count"] + (1 if counts else 0)
        if counts and count >= self.limit:
            return self.halt(
                "escalated",
                stop_code=StopCode.RETRY_LIMIT.value,
                reason=f"{count} revise verdicts in planning cycle {state['plan_cycle']}",
                revise_count=count,
                **extra,
            )
        previous = self.output(state["plan"]) if state["plan"] else None
        path = self.rpi_dir(state) / f"revision-{state['plan_round']}-{source}.json"
        _write_json(
            path,
            {
                "source": source,
                "plan": state["plan"],
                "previous_plan": previous,
                "findings": findings,
            },
        )
        return {"revise_count": count, "revision": self.rel(path), "next_step": "plan", **extra}

    def tests(self, state: RpiState, label: str) -> dict[str, Any]:
        """Run the task's tests and checks as ``label``, or reuse the saved result."""
        record = self.rpi_dir(state) / f"tests-{label}.json"
        if record.is_file():
            saved: dict[str, Any] = _read_json(record)
            return saved
        result = run_task_tests(
            self.ctx.task,
            self.ctx.config,
            run_id=state["run_id"],
            worktree=self.ctx.worktree,
            pack_snapshot=self.ctx.pack_snapshot,
            label=label,
            executor=self.ctx.executor,
            fingerprinter=self.ctx.fingerprinter,
        )
        data = result.to_json()
        _write_json(record, data)
        self.emit(
            "rpi_tests",
            f"{state['task_key']}: test run {label} {'passed' if result.passed else 'failed'}",
            {"label": label, "passed": result.passed, "log": result.log_relpath},
        )
        return data

    # --- nodes ----------------------------------------------------------------------

    def baseline_tests(self, state: RpiState) -> RpiUpdate:
        """§7.15 step 1: failures are expected; only the log is kept."""
        data = self.tests(state, "baseline")
        return {"latest_log": data["log"], "next_step": "research"}

    def research(self, state: RpiState) -> RpiUpdate:
        n, result, record = self.session(
            state,
            "research",
            Role.RESEARCHER,
            ResearchNote,
            lambda: self.bundles(state).research(self.spec(state), state["note_problems"]),
        )
        self.record(state, "research", n)
        stop = self.checked(state, "research", n, result, needs_output=True)
        if stop is not None:
            return stop
        note = ResearchNote.model_validate(result.structured_output)
        problems = check_research_note(note, self.ctx.index, self.ctx.task, self.ctx.worktree)
        if problems:
            return self.retry(state, "research", n, "; ".join(problems), note_problems=problems)
        return {
            "sessions": {**state["sessions"], "research": n},
            "step_tries": 0,
            "note_problems": [],
            "research_note": self.rel(record),
            "next_step": "plan",
        }

    def plan(self, state: RpiState) -> RpiUpdate:
        note = self.output(state["research_note"])
        revision = _read_json(self.abs(state["revision"])) if state["revision"] else None

        def bundle() -> Path:
            spec = self.spec(state)
            if revision is None:
                return self.bundles(state).plan(spec, note)
            return self.bundles(state).plan(
                spec, note, previous_plan=revision["previous_plan"], findings=revision["findings"]
            )

        n, result, record = self.session(state, "plan", Role.PLANNER, ImplementationPlan, bundle)
        self.record(state, "plan", n)
        stop = self.checked(state, "plan", n, result, needs_output=True)
        if stop is not None:
            return stop
        return {
            "sessions": {**state["sessions"], "plan": n},
            "step_tries": 0,
            "plan": self.rel(record),
            "plan_round": n,
            "next_step": "plan_structure_check",
        }

    def plan_structure_check(self, state: RpiState) -> RpiUpdate:
        """A structural failure counts as ``revise`` and never reaches the critic."""
        plan = ImplementationPlan.model_validate(self.output(state["plan"]))
        problems = check_plan_structure(plan, self.ctx.task, self.ctx.index)
        if problems:
            findings = [{"cites": "plan-structure", "text": p} for p in problems]
            return self.revise(state, "structure", findings)
        return {
            "high_risk": is_high_risk(self.ctx.task, plan, self.ctx.config),
            "next_step": "critique",
        }

    def critique(self, state: RpiState) -> RpiUpdate:
        plan = self.output(state["plan"])
        n, result, record = self.session(
            state,
            "critique",
            Role.CRITIC,
            CritiqueVerdict,
            lambda: self.bundles(state).critique(self.spec(state), plan),
        )
        self.record(state, "critique", n)
        stop = self.checked(state, "critique", n, result, needs_output=True)
        if stop is not None:
            return stop
        verdict = CritiqueVerdict.model_validate(result.structured_output)
        findings = [f.model_dump(mode="json") for f in verdict.findings]
        if self.ctx.on_verdict is not None:
            self.ctx.on_verdict(
                VerdictRecord(
                    task_key=state["task_key"],
                    round=state["plan_round"],
                    verdict=verdict.verdict,
                    findings=findings,
                    reason=verdict.reason,
                    stop_code=verdict.stop_code,
                )
            )
        done: RpiUpdate = {"sessions": {**state["sessions"], "critique": n}, "step_tries": 0}
        if verdict.verdict == "block":
            assert verdict.stop_code is not None  # the schema requires it
            return self.halt(
                "escalated",
                stop_code=verdict.stop_code.value,
                reason=verdict.reason or "blocked by the critic",
                **done,
            )
        if verdict.verdict == "revise":
            return self.revise(state, "critic", findings, **done)
        if state["high_risk"]:
            return {**done, "critique": self.rel(record), "next_step": "await_plan_approval"}
        return {
            **done,
            "critique": self.rel(record),
            "approved_plan": state["plan"],
            "next_step": "implement",
        }

    def await_plan_approval(self, state: RpiState) -> RpiUpdate:
        """Stub until E2-S4: asks :attr:`RpiContext.plan_approval`; no answer means wait."""
        lookup = self.ctx.plan_approval
        answer = lookup(state["task_key"], state["plan_round"]) if lookup else None
        if answer is None:
            return {"status": "awaiting_approval", "next_step": "end"}
        if answer.verdict == "pass":
            return {"status": "running", "approved_plan": state["plan"], "next_step": "implement"}
        if answer.verdict == "revise":
            findings = [{"cites": "owner", "text": answer.text}]
            return self.revise(state, "owner", findings, counts=False, status="running")
        return self.halt("stopped", reason=f"the owner blocked the plan: {answer.text}")

    def implement(self, state: RpiState) -> RpiUpdate:
        plan = self.output(state["approved_plan"])
        findings: list[dict[str, Any]] = []
        if state["critique"]:
            findings = list(self.output(state["critique"]).get("findings", []))
        n, result, _record = self.session(
            state,
            "implement",
            Role.IMPLEMENTER,
            None,
            lambda: self.bundles(state).implement(self.spec(state), plan, findings),
        )
        stop = self.checked(state, "implement", n, result, needs_output=False)
        if stop is not None:
            self.record(state, "implement", n)  # no test run follows this session
            return stop
        return {
            "sessions": {**state["sessions"], "implement": n},
            "step_tries": 0,
            "next_step": "test_run",
        }

    def test_run(self, state: RpiState) -> RpiUpdate:
        """§7.15 step 7 and the retry ladder."""
        number = state["test_runs"] + 1
        data = self.tests(state, f"attempt-{number}")
        self.record(state, "implement", state["sessions"]["implement"], tests=data)
        done: RpiUpdate = {"test_runs": number, "latest_log": data["log"]}
        if data["passed"]:
            return {**done, "status": "done", "next_step": "end"}
        counts = dict(state["fingerprint_counts"])
        seen = {f["fingerprint"] for f in data["failures"]}
        for fingerprint in seen:
            counts[fingerprint] = counts.get(fingerprint, 0) + 1
        level = max(counts[f] for f in seen)
        done["fingerprint_counts"] = counts
        if level >= self.limit:
            return self.halt(
                "escalated",
                stop_code=StopCode.RETRY_LIMIT.value,
                reason=f"the same test failure was seen {level} times",
                **done,
            )
        if level == 2:
            names = sorted({f"{f['kind']} {f['name']}" for f in data["failures"]})
            text = "The same failure repeated after implementing this plan: " + ", ".join(names)
            state_for_revision: RpiState = {**state, "plan": state["approved_plan"]}
            return self.revise(
                state_for_revision,
                "tests",
                [{"cites": "test-run", "text": text}],
                counts=False,
                **done,
                plan_cycle=state["plan_cycle"] + 1,
                revise_count=0,
                replan=True,
                approved_plan=None,
                critique=None,
            )
        return {**done, "next_step": "implement"}


def make_rpi_nodes(ctx: RpiContext) -> dict[RpiStep, RpiNode]:
    """One node per RPI step, bound to ``ctx``. Each records the step it ran."""
    chain = _Chain(ctx)

    def wrap(step: RpiStep) -> RpiNode:
        body: Callable[[RpiState], RpiUpdate] = getattr(chain, step)

        def node(state: RpiState) -> RpiUpdate:
            logger.info("task %s: RPI step %s", state["task_key"], step)
            update = {"step": step, **body(state)}
            if update.get("status") in ("escalated", "stopped", "awaiting_approval", "done"):
                chain.emit(
                    "rpi_task_" + str(update["status"]),
                    f"{state['task_key']}: {update['status']} after {step}",
                    {
                        "step": step,
                        "stop_code": update.get("stop_code"),
                        "reason": update.get("stop_reason"),
                    },
                )
            return update

        node.__name__ = step
        node.__qualname__ = step
        return node

    return {step: wrap(step) for step in RPI_STEPS}


__all__ = [
    "RPI_STEPS",
    "STEP_ROLES",
    "NextStep",
    "OwnerApproval",
    "PlanApprovalLookup",
    "RpiContext",
    "RpiNode",
    "RpiState",
    "RpiStatus",
    "RpiStep",
    "RpiUpdate",
    "VerdictRecord",
    "VerdictSink",
    "check_plan_structure",
    "check_research_note",
    "is_high_risk",
    "make_rpi_nodes",
    "new_rpi_state",
    "validate_rpi_state",
]
