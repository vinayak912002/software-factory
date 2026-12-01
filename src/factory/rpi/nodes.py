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
- **Read-only research (decision 0064).** A researcher session that changed any file
  (git's diff when the worktree is snapshotted, and the runner's ``files_changed``)
  stops the task with ``STUCK-POLICY``; the note checks are ``factory.rpi.research``'s.
- **Read-only planning (decision 0065).** The planner is read-only the same way; the
  plan checks (schema, then structure) are ``factory.rpi.plan``'s.
- **Read-only critique (decision 0066).** The critic is read-only the same way. Its
  verdict is checked by ``factory.rpi.critique.check_critique`` (schema, then every
  finding cites a spec ID or an engineering rule); an invalid verdict writes no
  ``plan_reviews`` row and runs the critique again in a fresh session with the same
  bundle, up to ``limits.attempts_per_check`` tries.
- **Implementation (decision 0067).** An implementation session that changed a file
  outside the approved plan's files stops the task with ``STUCK-POLICY``
  (``factory.rpi.implement.out_of_plan``). With :attr:`RpiContext.commit_tasks` the
  orchestrator then commits the plan's changed files as one commit, whose message starts
  with the Jira key; a session that changed none of them is retried.
- **Killed mid-implementation (decision 0089).** An implementation session leaves
  ``implement-<n>.started.json`` when it starts. A resumed chain that finds the marker
  but no ``implement-<n>.json`` resets the worktree to the session's base commit and
  starts a new planning cycle at ``plan`` (:meth:`_Chain.interrupted`).
- **Questions.** A session that leaves an unanswered question in the task's questions
  folder pauses the task with the question's stop code.
- **Stop codes (decision 0044).** Every stop goes through the ``escalate`` node: a node
  that detects one sets ``status`` to ``escalating`` and the router sends the task to
  ``escalate``, which hands an :class:`~factory.escalation.stop_codes.EscalationRequest`
  to :attr:`RpiContext.on_escalation` and ends the task ``escalated``. Before every step
  the chain runs the drift check and :attr:`RpiContext.stop_checks` (limits, infra);
  an error that carries ``STUCK-PERMISSION`` or ``STUCK-LIMIT`` (proxy down, budget
  gone) stops the task the same way. After every session it imports the task's question
  files (:attr:`RpiContext.question_importer`) and checks them and the session's guard
  blocks. A ``STUCK-SAFETY`` signal wins over the others. A session that timed out
  stops the task with ``STUCK-LIMIT`` (decision 0045).
- **Limits (decision 0045).** ``factory.checks.limits.Limits`` gives the run budget, run
  clock, story timer, and task budget as ``stop_checks``, and pauses its clocks from
  :attr:`RpiContext.on_task_end` while the task waits for the owner. With
  :attr:`RpiContext.on_cost` set, every session's cost is written once, also when a
  rerun reuses the saved session.
- **Context limit (decision 0039).** A session the runner ended because its prompt
  reached ``limits.context_fraction`` of the context window (``stop_reason``
  ``context_limit``) keeps its handoff record and its worktree edits, and a fresh
  session runs the same step with the same bundle plus that record as
  ``previous_session``. These restarts are counted per step apart from tries; the
  ``limits.context_restarts + 1``-th escalates with ``STUCK-LIMIT``.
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
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, NotRequired, Protocol, TypedDict

from pydantic import BaseModel, TypeAdapter

from factory.agents.runner import (
    LOOP_RETRIES,
    STOP_CONTEXT_LIMIT,
    AgentRunner,
    ModelSpec,
    SessionResult,
    context_limit_tokens,
    continues,
    looped,
)
from factory.checks.fingerprints import CHECK_NAME_MAX, error_fingerprint
from factory.checks.limits import DETECTOR, CostEntry, CostSink, session_limit
from factory.checks.plan_checks import DriftFinding, glob_match
from factory.checks.watchdog import SESSION_STARTED_EVENT
from factory.config import FactoryConfig
from factory.db.models import Role, SessionStatus, StopCode
from factory.escalation.questions import ImportResult, questions_dir
from factory.escalation.stop_codes import (
    AttemptRecorder,
    EscalationCodeLookup,
    EscalationRequest,
    EscalationSink,
    StopCheck,
    StopSignal,
    escalation_id,
    from_drift,
    from_error,
    from_guard_blocks,
    from_questions,
    from_verdict,
    retry_limit,
)
from factory.graph.worktree import HistoryRewrittenError, changes_since, head_commit, reset_to
from factory.jira.plan_loader import Task
from factory.observability.events import EventSink
from factory.observability.tracing import Tracing
from factory.records.schema import session_name
from factory.records.sink import (
    BuiltRecord,
    HandoffLookup,
    RecordSink,
    WorktreeSnapshot,
    build_record,
    git_changes,
    snapshot_worktree,
)
from factory.rpi.critique import check_critique
from factory.rpi.implement import (
    COMMIT_EVENT,
    CommitSink,
    TaskCommit,
    commit_message,
    commit_task,
    history_violation,
    out_of_plan,
    saved_commit,
)
from factory.rpi.plan import check_plan, check_plan_structure
from factory.rpi.research import check_research, check_research_note, write_violation
from factory.rpi.schemas import CritiqueVerdict, ImplementationPlan, ResearchNote
from factory.rpi.test_runner import (
    ContainerExecutor,
    Fingerprinter,
    run_task_tests,
)
from factory.spec.bundles import BundleBuilder, BundleSpec
from factory.spec.index import SpecIndex, SpecLookupError

if TYPE_CHECKING:
    from factory.release.rebuild import RebuildRound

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
    "escalate",
]
#: The work steps, in order. ``escalate`` is not one: any step may hand over to it.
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
#: Every node of the RPI graph: the work steps, then ``escalate``.
RPI_NODES: tuple[RpiStep, ...] = (*RPI_STEPS, "escalate")
NextStep = RpiStep | Literal["end"]
RpiStatus = Literal["running", "awaiting_approval", "escalating", "escalated", "stopped", "done"]


class RpiState(TypedDict):
    """The state of one task's RPI chain. Plain JSON values only (decision 0023)."""

    run_id: str
    story_key: str
    task_key: str
    status: RpiStatus
    """``running`` until the task is ``done``, ``escalated``, ``awaiting_approval``, or
    ``stopped`` by the owner's ``block``. ``escalating`` lasts from the step that found
    a stop code to the ``escalate`` node."""
    step: RpiStep | None
    """The step that last ran."""
    next_step: NextStep
    sessions: dict[str, int]
    """Sessions started per step (``research``, ``plan``, ``critique``, ``implement``)."""
    step_tries: int
    """Failed tries of the step being retried; reset when a step succeeds."""
    context_restarts: int
    """Context-limit and turn-limit restarts of the step being run (decisions 0039,
    0121); reset when a step succeeds. Not counted in ``step_tries``."""
    loop_retries: NotRequired[int]
    """Fresh retries the step got after a ``loop`` stop (decision 0121); reset when a step
    succeeds. Left out of a state saved before 0121 (= 0)."""
    previous_session: str | None
    """Session file of the session the context limit just ended; its handoff record goes
    into the next bundle as ``previous_session``. Cleared by any other outcome."""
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
    """Failures per check and fingerprint, keyed ``"<fingerprint> <check>"``, over the
    task's test runs (the baseline is not counted)."""
    replan: bool
    """True once the ladder re-planned: implementation runs on the re-plan tier."""
    stop_code: str | None
    stop_reason: str | None
    question_id: str | None
    stop_step: str | None
    """The step that found the stop code."""
    stop_detector: str | None
    stop_details: dict[str, Any]
    escalation_id: str | None
    escalations: int
    """Escalations recorded for this task; numbers the derived escalation IDs."""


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
        "context_restarts": 0,
        "loop_retries": 0,
        "previous_session": None,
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
        "stop_step": None,
        "stop_detector": None,
        "stop_details": {},
        "escalation_id": None,
        "escalations": 0,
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
class PlanApprovalRequest:
    """A high-risk plan the critic passed, for its ``factory-plan-approval`` issue."""

    run_id: str
    story_key: str
    task_key: str
    plan_round: int
    plan: ImplementationPlan
    verdict: CritiqueVerdict


#: Opens (or finds) the approval issue for a request; must be safe to call again.
PlanApprovalRequester = Callable[[PlanApprovalRequest], object]

#: ``(run_id, task) -> decisions``: the owner's recorded answers for the task's story,
#: oldest first, as plain JSON objects (decision 0057).
DecisionLookup = Callable[[str, Task], Sequence[Mapping[str, Any]]]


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
    maps an escalation ID to the owner's answer. ``request_plan_approval`` opens the
    plan-approval issue of a high-risk plan and ``plan_approval`` reads the owner's answer
    on it (``factory.escalation.poll.PlanApprovalGate``, decision 0055); without an answer
    a high-risk task waits.

    ``on_record`` receives each session's handoff record, and ``handoff_lookup`` gives the
    records each bundle carries (in place of the fixed ``handoff_records``). ``snapshot``
    reads the worktree for ``verified``; it is used only when ``on_record`` is set.
    ``decision_lookup`` gives the owner's recorded answers for the story, added to each
    bundle with ``BundleSpec.append_decision`` just before it is built (decision 0057;
    ``factory.escalation.resume.database_decision_lookup``).

    ``tracing`` puts each session that runs (not one reused on a rerun) in a session
    span, with a child span per tool call (decision 0042).

    Stop codes (decision 0044): ``stop_checks`` run before every step, after the check
    of ``drift_findings`` (the Jira import's, E0-S7-T2). ``question_importer`` writes the
    task's question files as ``escalations`` rows after every session (``import_questions``
    bound to the database). ``on_escalation`` receives each escalation the ``escalate``
    node records. ``on_attempt`` mirrors each failed check of a test run into
    ``attempts``; when set, its counts drive the retry ladder.

    Limits (decision 0045): ``on_cost`` receives each session's cost (one ``costs`` row
    per session name, so it may be called again on a rerun). ``on_task_end`` receives
    the task's state whenever the chain ends (``done``, ``escalated``,
    ``awaiting_approval``, ``stopped``); ``Limits.task_ended`` pauses the clocks there.

    Commits (decision 0067): with ``commit_tasks`` the orchestrator commits each usable
    implementation session's changes to the plan's files on the story branch
    (``factory.rpi.implement.commit_task``; ``worktree`` must be a git worktree), and
    ``on_commit`` receives each commit (``database_commit_sink`` sets
    ``tasks.commit_sha``). Without it nothing is committed.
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
    request_plan_approval: PlanApprovalRequester | None = None
    on_event: EventSink | None = None
    on_verdict: VerdictSink | None = None
    on_record: RecordSink | None = None
    handoff_lookup: HandoffLookup | None = None
    decision_lookup: DecisionLookup | None = None
    snapshot: Callable[[Path], WorktreeSnapshot] = snapshot_worktree
    tracing: Tracing | None = None
    stop_checks: Sequence[StopCheck] = ()
    drift_findings: Sequence[DriftFinding] = ()
    question_importer: Callable[[Path], ImportResult] | None = None
    on_escalation: EscalationSink | None = None
    #: The stop code already recorded under a derived escalation ID (decision 0126).
    escalation_code: EscalationCodeLookup | None = None
    on_attempt: AttemptRecorder | None = None
    on_cost: CostSink | None = None
    on_task_end: Callable[[RpiState], None] | None = None
    commit_tasks: bool = False
    on_commit: CommitSink | None = None


#: The role that runs each session step.
STEP_ROLES: dict[str, Role] = {
    "research": Role.RESEARCHER,
    "plan": Role.PLANNER,
    "critique": Role.CRITIC,
    "implement": Role.IMPLEMENTER,
}


RpiUpdate = dict[str, Any]

#: What a step that succeeded resets: its tries and its context restarts.
STEP_SUCCEEDED: dict[str, Any] = {
    "step_tries": 0,
    "context_restarts": 0,
    "loop_retries": 0,
    "previous_session": None,
}
#: Event written when the context limit ends a session and the step runs again.
CONTEXT_RESTART_EVENT = "context_restart"
#: ``StopSignal.details["limit"]`` when the context restarts run out.
CONTEXT_RESTARTS_LIMIT = "context_restarts"
#: Event written when a loop ends a session and the step gets a fresh retry (0121).
LOOP_RETRY_EVENT = "loop_retry"
#: ``StopSignal.details["limit"]`` when a step loops again after its retry (0121).
LOOP_LIMIT = "loop"
#: The key of the stopped session's own summary in ``previous_session`` (decision 0110).
CONTEXT_SUMMARY_KEY = "contextSummary"
#: Event written when a resumed chain finds an implementation session that never ended.
INTERRUPTED_EVENT = "implement_interrupted"
#: Event written when an implementation session changes none of the plan's files (0115).
NO_CHANGE_EVENT = "implement_no_change"
#: Event written when such a task's tests pass: done with no commit (decision 0115).
ALREADY_SATISFIED_EVENT = "task_already_satisfied"
#: ``StopSignal.details["limit"]`` when a rebuild task's tests pass before its fix (0137).
REBUILD_TEST_PASSES_LIMIT = "rebuild_test_passes"


class RpiNode(Protocol):
    """An RPI node. The parameter is named ``state`` to match LangGraph's node protocol."""

    __name__: str

    def __call__(self, state: RpiState) -> RpiUpdate: ...


# --- code checks ---------------------------------------------------------------------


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
        previous = state["previous_session"]
        spec = BundleSpec.from_task(
            self.ctx.task,
            test_log_path=self.abs(log) if log else None,
            handoff_records=records,
            previous_session=self.previous_session(state, previous) if previous else None,
        )
        if self.ctx.decision_lookup is not None:
            for decision in self.ctx.decision_lookup(state["run_id"], self.ctx.task):
                spec = spec.append_decision(decision)
        found = self.rebuild_round(state)
        if found is not None:
            spec = replace(spec, rebuild=found.for_builders())
        return spec

    def rebuild_round(self, state: RpiState) -> RebuildRound | None:
        """The rebuild round whose fix task this chain runs (decision 0137), else ``None``."""
        from factory.release.rebuild import round_of_task

        return round_of_task(self.ctx.config, state["run_id"], self.ctx.task.key)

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
            saved = _read_json(record)
            result = SessionResult.model_validate(saved["result"])
            self.cost(state, n, role, str(saved["model"]["tier"]), result)
            return n, result, record
        bundle = make_bundle()
        model = ModelSpec.for_role(
            self.ctx.config, role, replan=state["replan"] and role == Role.IMPLEMENTER
        )
        commits = self.commits(role)
        before = self.ctx.snapshot(self.ctx.worktree) if self.ctx.on_record or commits else None
        base = head_commit(self.ctx.worktree) if commits else None
        if step == "implement":
            # Left behind if the factory is killed mid-session (decision 0089).
            _write_json(
                started_path(record),
                {"step": step, "session": n, "bundle": self.rel(bundle), "base_commit": base},
            )
        self.emit(
            SESSION_STARTED_EVENT,
            f"{state['task_key']}: {step} session {n} started",
            {"step": step, "session": n, "role": role.value, "model": model.model},
        )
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
                **({"base_commit": base} if base is not None else {}),
            },
        )
        self.cost(state, n, role, model.tier, result)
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

    def commits(self, role: Role) -> bool:
        """True when the orchestrator commits this role's sessions (decision 0067)."""
        return self.ctx.commit_tasks and role == Role.IMPLEMENTER

    def cost(self, state: RpiState, n: int, role: Role, tier: str, result: SessionResult) -> None:
        """Send session ``n``'s cost to ``on_cost``; the sink writes it once per name."""
        if self.ctx.on_cost is None:
            return
        name = session_name(state["run_id"], state["story_key"], state["task_key"], role, n)
        self.ctx.on_cost(
            CostEntry.from_result(name, state["story_key"], state["task_key"], role, tier, result)
        )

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
        built = self.built(state, self.rel(self.rpi_dir(state) / f"{step}-{n}.json"), tests)
        name = built.record.session
        if built.problems:
            self.emit(
                "record_notes_dropped",
                f"{name}: agent notes failed the record check; saved as failed",
                {"session": name, "problems": built.problems},
            )
        self.ctx.on_record(built.record)

    def built(
        self, state: RpiState, session_file: str, tests: dict[str, Any] | None = None
    ) -> BuiltRecord:
        """The handoff record of the saved session file ``session_file``."""
        saved = _read_json(self.abs(session_file))
        step, n = str(saved["step"]), int(saved["session"])
        name = session_name(
            state["run_id"], state["story_key"], state["task_key"], STEP_ROLES[step], n
        )
        changes = saved.get("worktree")
        commit_file = self.rpi_dir(state) / f"commit-{n}.json"
        if step == "implement" and commit_file.is_file():
            # The orchestrator's commit holds the session's changes (decision 0067).
            changes = {**(changes or {}), "commit": saved_commit(_read_json(commit_file))}
        return build_record(
            name,
            SessionResult.model_validate(saved["result"]),
            worktree_changes=changes,
            tests=tests,
        )

    def previous_session(self, state: RpiState, session_file: str) -> dict[str, Any]:
        """The bundle's ``previous_session``: the context-stopped session's handoff record,
        plus its own compressed summary as ``contextSummary`` when it wrote one
        (decision 0110)."""
        record = self.built(state, session_file).record.to_json()
        summary = (_read_json(self.abs(session_file)).get("result") or {}).get("context_summary")
        return {**record, CONTEXT_SUMMARY_KEY: summary} if summary else record

    def stop(self, state: RpiState, signal: StopSignal, **extra: Any) -> RpiUpdate:
        """Stop the task with ``signal``: the router sends it to ``escalate`` next."""
        return {
            **extra,
            "status": "escalating",
            "stop_code": signal.code.value,
            "stop_reason": signal.reason,
            "stop_detector": signal.detector,
            "stop_details": dict(signal.details),
            "question_id": signal.question_id,
            "next_step": "escalate",
        }

    def before_step(self, state: RpiState) -> StopSignal | None:
        """The drift check, then each of :attr:`RpiContext.stop_checks`, before a step."""
        signal = from_drift(self.ctx.drift_findings, self.ctx.task)
        if signal is not None:
            return signal
        for check in self.ctx.stop_checks:
            signal = check(state)
            if signal is not None:
                return signal
        return None

    def is_known_id(self, ident: str) -> bool:
        try:
            self.ctx.index.get_by_id(ident)
        except SpecLookupError:
            return False
        return True

    def after_session(
        self, state: RpiState, result: SessionResult, written: StopSignal | None = None
    ) -> StopSignal | None:
        """Questions (imported first, decision 0029) and guard blocks; SAFETY wins.

        ``written`` is a read-only session's changed files (decision 0064); it comes
        before a question or a non-SAFETY guard block.
        """
        folder = questions_dir(self.rpi_dir(state))
        importer = self.ctx.question_importer
        imported = importer(folder) if importer is not None else None
        found = (
            written,
            from_questions(folder, self.ctx.answers, self.is_known_id, imported),
            from_guard_blocks(result.guard_blocks),
        )
        signals = [signal for signal in found if signal is not None]
        safety = [signal for signal in signals if signal.code == StopCode.SAFETY]
        chosen = safety or signals
        return chosen[0] if chosen else None

    def session_checks(
        self, state: RpiState, step: str, n: int, run: Callable[[], StopSignal | None]
    ) -> StopSignal | None:
        """Session ``n``'s after-session outcome, saved the first time (decision 0112).

        Saved to ``<step>-<n>.checks.json``, so a replayed session stops as it did: a
        question answered since would otherwise let the replay pass the stop it made, and
        the chain would run on from a session the owner's answer was meant to replace.
        A session saved before this file existed is checked again.
        """
        path = self.rpi_dir(state) / f"{step}-{n}.checks.json"
        if path.is_file():
            saved = _read_json(path).get("signal")
            return None if saved is None else signal_from_json(saved)
        signal = run()
        _write_json(path, {"step": step, "session": n, "signal": signal_to_json(signal)})
        return signal

    def retry(self, state: RpiState, step: RpiStep, n: int, reason: str, **extra: Any) -> RpiUpdate:
        """Count one failed try of ``step``; run it again, or escalate at the limit."""
        tries = state["step_tries"] + 1
        sessions = {**state["sessions"], step: n}
        signal = retry_limit(tries, self.limit, f"{step} failed {tries} times; last: {reason}")
        if signal is not None:
            return self.stop(state, signal, sessions=sessions, step_tries=tries, **extra)
        return {
            "sessions": sessions,
            "step_tries": tries,
            "previous_session": None,
            "next_step": step,
            **extra,
        }

    def context_restart(
        self, state: RpiState, step: RpiStep, n: int, result: SessionResult
    ) -> RpiUpdate:
        """Run ``step`` again after the context limit (decision 0039) or the turn limit
        (decision 0121) ended session ``n``.

        The session's record goes into the next bundle and its edits stay in the
        worktree. Tries are not used up; past ``limits.context_restarts`` the task
        escalates with ``STUCK-LIMIT``.
        """
        limit = "context limit" if result.stop_reason == STOP_CONTEXT_LIMIT else "turn limit"
        restart = state["context_restarts"] + 1
        cap = self.ctx.config.limits.context_restarts
        fraction = self.ctx.config.limits.context_fraction
        window = result.context_window or 0
        tokens: dict[str, Any] = {
            "prompt_tokens": result.context_tokens,
            "context_window": result.context_window,
            "context_fraction": fraction,
            "limit_tokens": context_limit_tokens(window, fraction) if window else None,
        }
        sessions = {**state["sessions"], step: n}
        # ``None`` = no cap (decision 0110): the step restarts until it is done; the task
        # budget, the story clock, and the stall watchdog still bound it.
        if cap is not None and restart > cap:
            signal = StopSignal(
                StopCode.LIMIT,
                f"{step} session {n} reached the {limit} "
                f"({result.context_tokens} prompt tokens) after {cap} context restarts",
                DETECTOR,
                {"limit": CONTEXT_RESTARTS_LIMIT, "context_restarts": cap, **tokens},
            )
            return self.stop(state, signal, sessions=sessions, context_restarts=restart)
        self.emit(
            CONTEXT_RESTART_EVENT,
            f"{state['task_key']}: {step} session {n} reached the {limit}; "
            f"context restart {restart}" + (f" of {cap}" if cap is not None else ""),
            {
                "step": step,
                "session": n,
                "restart": restart,
                "context_restarts": cap,
                "stop_reason": result.stop_reason,
                **tokens,
            },
        )
        record = self.rpi_dir(state) / f"{step}-{n}.json"
        return {
            "sessions": sessions,
            "context_restarts": restart,
            "previous_session": self.rel(record),
            "next_step": step,
        }

    def loop_retry(self, state: RpiState, step: RpiStep, n: int) -> RpiUpdate:
        """A fresh session of ``step`` after the stuck detector ended session ``n``, or
        ``STUCK-LIMIT`` once the step has used its :data:`LOOP_RETRIES` (owner, decision
        0121). The looping session's record is not handed on: the retry starts clean.
        Tries are not used up."""
        retries = state.get("loop_retries", 0)
        sessions = {**state["sessions"], step: n}
        if retries >= LOOP_RETRIES:
            signal = StopSignal(
                StopCode.LIMIT,
                f"{step} session {n} was stuck in a loop again after "
                f"{retries} fresh retr{'y' if retries == 1 else 'ies'}",
                DETECTOR,
                {"limit": LOOP_LIMIT, "loop_retries": retries, "session": n},
            )
            return self.stop(state, signal, sessions=sessions)
        self.emit(
            LOOP_RETRY_EVENT,
            f"{state['task_key']}: {step} session {n} was stuck in a loop; fresh retry "
            f"{retries + 1} of {LOOP_RETRIES}",
            {"step": step, "session": n, "retry": retries + 1, "loop_retries": LOOP_RETRIES},
        )
        return {
            "sessions": sessions,
            "loop_retries": retries + 1,
            "previous_session": None,
            "next_step": step,
        }

    def format_code(self, state: RpiState, n: int, files: Sequence[str]) -> None:
        """Run ``test_runner.format_code`` on implement session ``n``'s files (decision
        0100), before the commit and the test run. A formatter failure (code it cannot
        parse) is only an event: the test run's build check reports such code anyway."""
        from factory.checks.formatting import FORMATTED_EVENT, format_files

        runner = self.ctx.config.test_runner
        command = runner.format_code if runner is not None else None
        done = format_files(
            self.ctx.config, self.ctx.worktree, files, command, executor=self.ctx.executor
        )
        if not done.ran:
            return
        message = (
            f"{state['task_key']}: implement session {n}: formatter failed"
            if done.problems
            else f"{state['task_key']}: implement session {n}: {len(done.files)} file(s) formatted"
        )
        self.emit(
            FORMATTED_EVENT,
            message,
            {
                "session": n,
                "files": list(done.files),
                "restored": list(done.restored),
                "problems": list(done.problems),
            },
        )

    def changed_files(self, record: Path, result: SessionResult) -> list[str]:
        """The files session ``record`` changed: git's diff when the worktree was
        snapshotted, and whatever the runner reported."""
        changes = _read_json(record).get("worktree") or {}
        return sorted({*changes.get("filesChanged", []), *result.files_changed})

    def checked(
        self,
        state: RpiState,
        step: RpiStep,
        n: int,
        result: SessionResult,
        needs_output: bool,
        written: StopSignal | None = None,
    ) -> RpiUpdate | None:
        """An update that stops or retries after a session, or ``None`` if it is usable."""
        signal = self.session_checks(
            state, step, n, lambda: self.after_session(state, result, written)
        )
        if signal is not None:
            if signal.detector == "question":
                signal = replace(
                    signal, reason=f"{step} session {n} raised a question: {signal.reason}"
                )
            return self.stop(state, signal, sessions={**state["sessions"], step: n})
        timeout = session_limit(result)
        if timeout is not None:
            reason = f"{step} session {n}: {timeout.reason}"
            signal = replace(timeout, reason=reason)
            return self.stop(state, signal, sessions={**state["sessions"], step: n})
        if continues(result):
            return self.context_restart(state, step, n, result)
        if looped(result):
            return self.loop_retry(state, step, n)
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
        """Send the plan back to the planner with ``findings``, or escalate at the cap.

        The ``revision-<round>-<source>.json`` file is written either way: at the cap it is
        the last round of the retry history the escalation lists, and the plan a resumed
        chain revises (decision 0086).
        """
        count = state["revise_count"] + (1 if counts else 0)
        signal = retry_limit(
            count, self.limit, f"{count} revise verdicts in planning cycle {state['plan_cycle']}"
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
        if counts and signal is not None:
            return self.stop(state, signal, revise_count=count, revision=self.rel(path), **extra)
        return {"revise_count": count, "revision": self.rel(path), "next_step": "plan", **extra}

    def committed(
        self, state: RpiState, n: int, record: Path, plan: Mapping[str, Any]
    ) -> RpiUpdate | None:
        """Commit session ``n``; an update that stops, or ``None`` to run the tests.

        A rewritten branch stops the task with ``STUCK-POLICY``. A session that changed
        none of the plan's files is not a failed try by itself (decision 0115, owner): the
        task's tests run as usual. Passing, the task is done with no commit (the code an
        earlier task wrote already satisfies it); failing, the test-run ladder retries.
        """
        try:
            sha = self.commit(state, n, record, plan)
        except HistoryRewrittenError as error:
            sessions = {**state["sessions"], "implement": n}
            return self.stop(state, history_violation(error), sessions=sessions)
        if sha is None:
            if self.rebuild_round(state) is not None:
                # A rebuild task must change code (decision 0137): its tests passed while
                # an independent check failed, so "already satisfied" means nothing here.
                self.emit(
                    NO_CHANGE_EVENT,
                    f"{state['task_key']}: implement session {n} changed none of the plan's "
                    "files; a rebuild task must change code, so the try failed",
                    {"session": n, "rebuild": True},
                )
                return self.retry(
                    state, "implement", n, "a rebuild task's session changed no plan file"
                )
            self.emit(
                NO_CHANGE_EVENT,
                f"{state['task_key']}: implement session {n} changed none of the plan's "
                "files; running the task's tests",
                {"session": n},
            )
        return None

    def commit(self, state: RpiState, n: int, record: Path, plan: Mapping[str, Any]) -> str | None:
        """Commit implementation session ``n``'s changes to the plan's files (decision 0067).

        The outcome is saved to ``commit-<n>.json``; a rerun reuses it. Returns the SHA,
        or ``None`` when no plan file changed (nothing is committed then).
        """
        path = self.rpi_dir(state) / f"commit-{n}.json"
        if path.is_file():
            data: dict[str, Any] = _read_json(path)
        else:
            base = _read_json(record).get("base_commit")
            if not base:
                raise RuntimeError(f"session record {self.rel(record)} has no base commit")
            name = session_name(
                state["run_id"], state["story_key"], state["task_key"], Role.IMPLEMENTER, n
            )
            parsed = ImplementationPlan.model_validate(plan)
            message = commit_message(self.ctx.task, parsed, name)
            done = commit_task(
                self.ctx.worktree, base=str(base), plan_files=parsed.files, message=message
            )
            data = {"base": base, "message": message, **done.to_json()}
            _write_json(path, data)
        sha = saved_commit(data)
        if sha is None:
            return None
        self.emit(
            COMMIT_EVENT,
            f"{state['task_key']}: implement session {n} committed as {sha[:12]}",
            {"session": n, "commit": sha, "files": data["files"], "folded": data["folded"]},
        )
        if self.ctx.on_commit is not None:
            self.ctx.on_commit(
                TaskCommit(
                    run_id=state["run_id"],
                    story_key=state["story_key"],
                    task_key=state["task_key"],
                    session=n,
                    commit=sha,
                )
            )
        return sha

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
        """§7.15 step 1: failures are expected; only the log is kept.

        A rebuild task's tests must fail here, before its fix (decision 0137): the reopened
        tests are meant to show the failure an independent check found. When every test
        passes, the task stops with ``STUCK-POLICY`` (``limit: rebuild_test_passes``).
        """
        data = self.tests(state, "baseline")
        update: RpiUpdate = {"latest_log": data["log"], "next_step": "research"}
        found = self.rebuild_round(state)
        if found is not None and not any(t.get("result") != "pass" for t in data["tests"]):
            acs = [a.id for a in found.acs]
            signal = StopSignal(
                StopCode.POLICY,
                f"rebuild round {found.number}: the task's tests pass before any fix, so they "
                f"do not show the failure the independent check of {', '.join(acs)} found",
                "check",
                {"limit": REBUILD_TEST_PASSES_LIMIT, "round": found.number, "ac_ids": acs},
            )
            return self.stop(state, signal, latest_log=data["log"])
        return update

    def research(self, state: RpiState) -> RpiUpdate:
        n, result, record = self.session(
            state,
            "research",
            Role.RESEARCHER,
            ResearchNote,
            lambda: self.bundles(state).research(self.spec(state), state["note_problems"]),
        )
        self.record(state, "research", n)
        written = write_violation(Role.RESEARCHER, self.changed_files(record, result))
        stop = self.checked(state, "research", n, result, needs_output=True, written=written)
        if stop is not None:
            return stop
        check = check_research(
            result, index=self.ctx.index, task=self.ctx.task, worktree=self.ctx.worktree
        )
        if not check.accepted:
            problems = list(check.problems)
            return self.retry(state, "research", n, "; ".join(problems), note_problems=problems)
        return {
            "sessions": {**state["sessions"], "research": n},
            **STEP_SUCCEEDED,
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
        written = write_violation(Role.PLANNER, self.changed_files(record, result))
        stop = self.checked(state, "plan", n, result, needs_output=True, written=written)
        if stop is not None:
            return stop
        return {
            "sessions": {**state["sessions"], "plan": n},
            **STEP_SUCCEEDED,
            "plan": self.rel(record),
            "plan_round": n,
            "next_step": "plan_structure_check",
        }

    def plan_structure_check(self, state: RpiState) -> RpiUpdate:
        """A structural failure counts as ``revise`` and never reaches the critic."""
        baseline = self.rpi_dir(state) / "tests-baseline.json"
        baseline_passed = bool(_read_json(baseline).get("passed")) if baseline.is_file() else None
        check = check_plan(
            self.output(state["plan"]),
            task=self.ctx.task,
            index=self.ctx.index,
            baseline_passed=baseline_passed,
            rebuild=self.rebuild_round(state) is not None,
        )
        if check.plan is None:
            findings = [{"cites": "plan-structure", "text": p} for p in check.problems]
            return self.revise(state, "structure", findings)
        return {
            "high_risk": is_high_risk(self.ctx.task, check.plan, self.ctx.config),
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
        written = write_violation(Role.CRITIC, self.changed_files(record, result))
        stop = self.checked(state, "critique", n, result, needs_output=True, written=written)
        if stop is not None:
            return stop
        check = check_critique(
            result.structured_output, index=self.ctx.index, config=self.ctx.config
        )
        if check.verdict is None:
            return self.retry(state, "critique", n, "; ".join(check.problems))
        verdict = check.verdict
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
        done: RpiUpdate = {"sessions": {**state["sessions"], "critique": n}, **STEP_SUCCEEDED}
        blocked = from_verdict(verdict)
        if blocked is not None:
            return self.stop(state, blocked, **done)
        if verdict.verdict == "revise":
            return self.revise(state, "critic", findings, **done)
        if state["high_risk"]:
            return {**done, "critique": self.rel(record), "next_step": "await_plan_approval"}
        return {
            **done,
            "critique": self.rel(record),
            "approved_plan": state["plan"],
            "next_step": self.after_approval(state["plan"]),
        }

    def after_approval(self, plan_file: str | None) -> NextStep:
        """``implement``, or ``test_run`` for an approved ``already_satisfied`` plan
        (decision 0143): no implementation session runs."""
        plan = self.output(plan_file) if plan_file else {}
        return "test_run" if plan.get("already_satisfied") else "implement"

    def await_plan_approval(self, state: RpiState) -> RpiUpdate:
        """Open the plan's approval issue, then ask for the owner's answer; none means wait.

        :attr:`RpiContext.request_plan_approval` is called on every run of the node, so it
        must be repeat-safe (the issue is opened once).
        """
        if self.ctx.request_plan_approval is not None and state["critique"]:
            self.ctx.request_plan_approval(
                PlanApprovalRequest(
                    run_id=state["run_id"],
                    story_key=state["story_key"],
                    task_key=state["task_key"],
                    plan_round=state["plan_round"],
                    plan=ImplementationPlan.model_validate(self.output(state["plan"])),
                    verdict=CritiqueVerdict.model_validate(self.output(state["critique"])),
                )
            )
        lookup = self.ctx.plan_approval
        answer = lookup(state["task_key"], state["plan_round"]) if lookup else None
        if answer is None:
            return {"status": "awaiting_approval", "next_step": "end"}
        if answer.verdict == "pass":
            return {
                "status": "running",
                "approved_plan": state["plan"],
                "next_step": self.after_approval(state["plan"]),
            }
        if answer.verdict == "revise":
            findings = [{"cites": "owner", "text": answer.text}]
            return self.revise(state, "owner", findings, counts=False, status="running")
        return self.halt("stopped", reason=f"the owner blocked the plan: {answer.text}")

    def implement(self, state: RpiState) -> RpiUpdate:
        n = state["sessions"].get("implement", 0) + 1
        record = self.rpi_dir(state) / f"implement-{n}.json"
        if started_path(record).is_file() and not record.is_file():
            return self.interrupted(state, n, record)
        plan = self.output(state["approved_plan"])
        findings: list[dict[str, Any]] = []
        if state["critique"]:
            findings = list(self.output(state["critique"]).get("findings", []))
        n, result, record = self.session(
            state,
            "implement",
            Role.IMPLEMENTER,
            None,
            lambda: self.bundles(state).implement(self.spec(state), plan, findings),
        )
        changed = self.changed_files(record, result)
        outside = out_of_plan(plan["files"], changed)
        stop = self.checked(state, "implement", n, result, needs_output=False, written=outside)
        if stop is None:
            self.format_code(state, n, [f for f in changed if f in set(plan["files"])])
        if stop is None and self.commits(Role.IMPLEMENTER):
            stop = self.committed(state, n, record, plan)
        if stop is not None:
            self.record(state, "implement", n)  # no test run follows this session
            return stop
        return {
            "sessions": {**state["sessions"], "implement": n},
            **STEP_SUCCEEDED,
            "next_step": "test_run",
        }

    def interrupted(self, state: RpiState, n: int, record: Path) -> RpiUpdate:
        """Implementation session ``n`` started and never ended: the factory was killed
        in it (decision 0089). Throw its work away and plan the task again.

        The worktree goes back to the session's base commit (its commits and every
        uncommitted change dropped, ``factory.graph.worktree.reset_to``); session number
        ``n`` is used up, so it is never reused; a new planning cycle starts at ``plan``
        from the accepted research note, and a high-risk plan goes to the owner again.
        The outcome is saved to ``implement-<n>.interrupted.json`` before the reset, so a
        rerun reports the same discarded files. The killed session has no result, so it
        gets no handoff record and no cost row.
        """
        sessions = {**state["sessions"], "implement": n}
        path = record.with_name(f"implement-{n}.interrupted.json")
        if path.is_file():
            data: dict[str, Any] = _read_json(path)
        else:
            base = _read_json(started_path(record)).get("base_commit")
            discarded: list[str] | None = None
            if base:
                try:
                    discarded = changes_since(self.ctx.worktree, str(base))
                except HistoryRewrittenError as error:
                    return self.stop(state, history_violation(error), sessions=sessions)
            data = {"session": n, "base_commit": base, "discarded": discarded}
            _write_json(path, data)
        if data["base_commit"]:
            try:
                reset_to(self.ctx.worktree, str(data["base_commit"]))
            except HistoryRewrittenError as error:
                return self.stop(state, history_violation(error), sessions=sessions)
        self.emit(
            INTERRUPTED_EVENT,
            f"{state['task_key']}: implement session {n} was interrupted; planning again",
            {**data, "record": self.rel(path)},
        )
        return {
            "sessions": sessions,
            **STEP_SUCCEEDED,
            "plan_cycle": state["plan_cycle"] + 1,
            "revise_count": 0,
            "revision": None,
            "critique": None,
            "high_risk": False,
            "approved_plan": None,
            "next_step": "plan",
        }

    def test_run(self, state: RpiState) -> RpiUpdate:
        """§7.15 step 7 and the retry ladder."""
        number = state["test_runs"] + 1
        data = self.tests(state, f"attempt-{number}")
        done: RpiUpdate = {"test_runs": number, "latest_log": data["log"]}
        if "implement" not in state["sessions"]:
            return self.satisfied_run(state, data, done)
        self.record(state, "implement", state["sessions"]["implement"], tests=data)
        if data["passed"]:
            n = state["sessions"]["implement"]
            commit_file = self.rpi_dir(state) / f"commit-{n}.json"
            if commit_file.is_file() and saved_commit(_read_json(commit_file)) is None:
                self.emit(
                    ALREADY_SATISFIED_EVENT,
                    f"{state['task_key']}: its tests pass with no change; done with no commit",
                    {"session": n, "tests": data.get("log")},
                )
            return {**done, "status": "done", "next_step": "end"}
        counts = dict(state["fingerprint_counts"])
        seen = sorted({(_check_name(f), f["fingerprint"]) for f in data["failures"]})
        for check_name, fingerprint in seen:
            key = f"{fingerprint} {check_name}"
            if self.ctx.on_attempt is not None:
                counts[key] = self.ctx.on_attempt(check_name, fingerprint, f"attempt-{number}")
            else:
                counts[key] = counts.get(key, 0) + 1
        level = max(counts[f"{fp} {name}"] for name, fp in seen)
        done["fingerprint_counts"] = counts
        signal = retry_limit(level, self.limit, f"the same test failure was seen {level} times")
        if signal is not None:
            return self.stop(state, signal, **done)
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

    def satisfied_run(self, state: RpiState, data: Mapping[str, Any], done: RpiUpdate) -> RpiUpdate:
        """The test run of an approved ``already_satisfied`` plan (decision 0143).

        Passing, the task is done with no implementation session and no commit, as
        decision 0115's "no change, tests pass". Failing, the plan was wrong: it goes back
        to the planner with the failure, in a new planning cycle.
        """
        if data["passed"]:
            self.emit(
                ALREADY_SATISFIED_EVENT,
                f"{state['task_key']}: the plan found the task already met and its tests "
                "pass; done with no implementation session and no commit",
                {"plan": state["approved_plan"], "tests": data.get("log"), "planned": True},
            )
            return {**done, "status": "done", "next_step": "end"}
        names = sorted({f"{f['kind']} {f['name']}" for f in data["failures"]})
        text = (
            "The plan said the task is already satisfied, but its tests failed: "
            + ", ".join(names)
            + ". Plan the change that makes them pass."
        )
        state_for_revision: RpiState = {**state, "plan": state["approved_plan"]}
        return self.revise(
            state_for_revision,
            "tests",
            [{"cites": "test-run", "text": text}],
            counts=False,
            **done,
            plan_cycle=state["plan_cycle"] + 1,
            revise_count=0,
            approved_plan=None,
            critique=None,
        )

    def escalate(self, state: RpiState) -> RpiUpdate:
        """Record the stop the previous step found and end the task ``escalated``.

        The escalation ID is the question's, or derived from the run, task, and the
        task's escalation number, so a rerun hands on the same request. A derived ID whose
        recorded escalation has another stop code belongs to a stop on a path the chain no
        longer takes, so the next number is used (decision 0126): an answer is never
        handed to a stop it was not given for.
        """
        number = state["escalations"] + 1
        code = state["stop_code"]
        if code is None:
            raise RuntimeError(f"{state['task_key']}: escalate reached with no stop code")
        ident = state["question_id"]
        if ident is None:
            ident = escalation_id(state["run_id"], state["task_key"], number)
            lookup = self.ctx.escalation_code
            while lookup is not None and lookup(ident) not in (None, code):
                number += 1
                ident = escalation_id(state["run_id"], state["task_key"], number)
        request = EscalationRequest(
            escalation_id=ident,
            run_id=state["run_id"],
            story_key=state["story_key"],
            task_key=state["task_key"],
            step=state["stop_step"] or "",
            code=StopCode(code),
            reason=state["stop_reason"] or "",
            detector=state["stop_detector"] or "",
            details=state["stop_details"],
            question_id=state["question_id"],
        )
        if self.ctx.on_escalation is not None:
            self.ctx.on_escalation(request)
        return {
            "status": "escalated",
            "escalation_id": ident,
            "escalations": number,
            "next_step": "end",
        }


def signal_to_json(signal: StopSignal | None) -> dict[str, Any] | None:
    """``signal`` as plain JSON, for a session's ``.checks.json`` file."""
    if signal is None:
        return None
    return {
        "code": signal.code.value,
        "reason": signal.reason,
        "detector": signal.detector,
        "details": dict(signal.details),
        "question_id": signal.question_id,
    }


def signal_from_json(data: Mapping[str, Any]) -> StopSignal:
    """The :class:`StopSignal` :func:`signal_to_json` wrote."""
    return StopSignal(
        StopCode(data["code"]),
        str(data["reason"]),
        str(data["detector"]),
        dict(data.get("details") or {}),
        question_id=data.get("question_id"),
    )


def started_path(record: Path) -> Path:
    """The marker an implementation session leaves next to its record when it starts."""
    return record.with_name(record.name.removesuffix(".json") + ".started.json")


def _check_name(failure: Mapping[str, Any]) -> str:
    """The ``attempts.check_name`` of one failure, such as ``test @AC-007:unit``."""
    return f"{failure['kind']} {failure['name']}"[:CHECK_NAME_MAX]


def make_rpi_nodes(ctx: RpiContext) -> dict[RpiStep, RpiNode]:
    """One node per RPI step, bound to ``ctx``. Each records the step it ran."""
    chain = _Chain(ctx)

    def run_step(step: RpiStep, state: RpiState) -> RpiUpdate:
        body: Callable[[RpiState], RpiUpdate] = getattr(chain, step)
        if step == "escalate":
            return body(state)
        try:
            signal = chain.before_step(state)
            if signal is not None:
                return chain.stop(state, signal, stop_step=step)
            update = body(state)
        except Exception as error:
            signal = from_error(error)
            if signal is None:
                raise
            logger.warning("task %s: %s stopped by %r", state["task_key"], step, error)
            return chain.stop(state, signal, stop_step=step)
        if update.get("status") == "escalating":
            update["stop_step"] = step
        return update

    def wrap(step: RpiStep) -> RpiNode:
        def node(state: RpiState) -> RpiUpdate:
            logger.info("task %s: RPI step %s", state["task_key"], step)
            update = {"step": step, **run_step(step, state)}
            if update.get("status") in ("escalated", "stopped", "awaiting_approval", "done"):
                origin = state["stop_step"] if step == "escalate" else step
                after = {**state, **update}
                chain.emit(
                    "rpi_task_" + str(update["status"]),
                    f"{state['task_key']}: {update['status']} after {origin}",
                    {
                        "step": origin,
                        "stop_code": after.get("stop_code"),
                        "reason": after.get("stop_reason"),
                        "escalation_id": update.get("escalation_id"),
                        "plan_round": after.get("plan_round"),
                    },
                )
                if ctx.on_task_end is not None:
                    ctx.on_task_end(validate_rpi_state(after))
            return update

        node.__name__ = step
        node.__qualname__ = step
        return node

    return {step: wrap(step) for step in RPI_NODES}


__all__ = [
    "CONTEXT_RESTARTS_LIMIT",
    "CONTEXT_RESTART_EVENT",
    "INTERRUPTED_EVENT",
    "RPI_NODES",
    "RPI_STEPS",
    "STEP_ROLES",
    "STEP_SUCCEEDED",
    "DecisionLookup",
    "NextStep",
    "OwnerApproval",
    "PlanApprovalLookup",
    "PlanApprovalRequest",
    "PlanApprovalRequester",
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
    "started_path",
    "validate_rpi_state",
]
