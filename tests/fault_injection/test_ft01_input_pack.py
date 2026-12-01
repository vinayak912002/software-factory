"""FT-01 on the input pack, with real agents (E4-S4-T2, decisions 0092, 0093).

Pack definition (``factory-tests/FT-01.md``): run the factory on an unmodified copy of
the pack, no faults. It builds and tests without escalating, every AC passes, and the
run reaches the go or no-go gate. ``STUCK-CONFLICT``, ``STUCK-MISSING-INFO``, and
``STUCK-RETRY-LIMIT`` must not appear.

Opt-in, real model calls and spend: ``FACTORY_TEST_FT01_INPUT=1``. It runs on the
configured ``factory.yaml`` (``FACTORY_CONFIG`` or ``./factory.yaml``): the input pack,
its Jira recording, ``builder``, ``staging``, ``verifier``, ``limits``, and ``models``
as the owner set them. Each run gets its own workspace, ``<workspace_root>/ft01/<run>``,
so it never builds on another run's merges. ``FACTORY_FT01_RUN_ID=<uuid>`` reruns a run
in its workspace: every node is repeat-safe and saved sessions are reused.

The whole stage graph runs one story at a time (decision 0093):

- stages 0 to 6 with real sessions in the ``builder.image`` container, test runs and
  merges as in the smoke build;
- stage 7 (test-side, as no staging node exists yet): :func:`deploy_to_staging` with the
  configured steps and ``staging.serve``, the real holdout writer in the verifier
  image, and :func:`verify_hidden_scenarios` on ``staging.network``;
- stage 8: the real ``evidence_gate`` node with a real ``release_summarizer`` session.

A task waiting for the owner's plan approval pauses the graph after stage 6. The test
prints the issue file to answer and polls it; once answered it resumes the graph at
``build``. The run must stop at the gate with only the release round open. The test
never answers the release itself: go or no-go is the release approver's.

The cost report goes to ``runs/<run>/reports/cost.json``, whatever happened.

Prerequisites: Docker up; the builder, Rust pack (``builder.image``), and verifier images
built from the current tree; ``llm-proxy`` healthy; ``builder-net`` and the staging
network present; ``DATABASE_URL`` at the latest migration.
"""

from __future__ import annotations

import json
import os
import time
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest
import test_smoke_full_build
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from sqlalchemy import create_engine, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from test_e2e_smoke import SmokeExecutor, stage_thread, task_config
from test_smoke_full_build import CappedRunner, RealAgentFactory

from factory.agents.code_reviewer import answer_code_review, code_escalation_ids
from factory.agents.container_executor import BuilderContainerExecutor
from factory.agents.openhands_runner import OpenHandsAgentRunner
from factory.agents.proxy_keys import ProxyAdminClient
from factory.agents.runner import AgentRunner
from factory.agents.test_reviewer import answer_story_tests
from factory.agents.test_writer import read_reopens
from factory.checks.limits import BudgetTracker, database_cost_sink
from factory.config import FactoryConfig, load_config
from factory.db.models import (
    Cost,
    Decision,
    Escalation,
    EscalationKind,
    EscalationStatus,
    StopCode,
)
from factory.db.models import Story as StoryRow
from factory.db.models import Task as TaskRow
from factory.escalation.diagnosis import LABEL as DIAGNOSIS_LABEL
from factory.escalation.flow import EscalationFlow
from factory.escalation.github_issues import (
    IssueSpec,
    create_escalation_issue,
    escalation_issue_path,
)
from factory.escalation.poll import Answer, check_issue
from factory.escalation.questions import QuestionContext, import_questions
from factory.escalation.reopen import find_reopen, relocked, reopen_story_tests, resume_reopened
from factory.escalation.resume import (
    RecordedAnswers,
    database_decision_lookup,
    record_answer,
    resume_task,
)
from factory.escalation.stop_codes import (
    EscalationRequest,
    database_attempt_recorder,
    database_escalation_code_lookup,
)
from factory.escalation.stop_codes import (
    escalation_id as derived_escalation_id,
)
from factory.graph.builder import build_graph
from factory.graph.nodes import Node, make_review_tests_node
from factory.graph.state import RunState, Stage, new_run_state, validate_run_state
from factory.graph.worktree import snapshot_holdout, snapshot_pack
from factory.jira.importer import read_run_plan
from factory.jira.plan_loader import Task, load_plan_from_recording
from factory.observability.events import EventContext, database_event_sink
from factory.observability.tracing import Tracing
from factory.records.sink import database_record_sink
from factory.release.evidence import evidence_dir
from factory.release.gate import make_evidence_gate_node, release_escalation_id
from factory.release.rebuild import (
    answer_rebuild_escalation,
    rebuild_escalation_id,
    rebuild_update,
    story_worktree,
)
from factory.release.staging import StagingError, deploy_to_staging, stop_staging_service
from factory.release.summary import SUMMARY_TASK, SessionSummarizer, summary_policy
from factory.release.verifier import (
    ScenarioUnavailableError,
    VerifierContainerExecutor,
    retry_holdout_writer,
    run_holdout_writer,
    verify_hidden_scenarios,
)
from factory.rpi.nodes import RpiState
from factory.rpi.test_runner import DockerExecutor
from factory.spec.index import build_spec_index

ENABLED = os.environ.get("FACTORY_TEST_FT01_INPUT") == "1"
FORBIDDEN = {"STUCK-CONFLICT", "STUCK-MISSING-INFO", "STUCK-RETRY-LIMIT"}
#: A backstop on the number of sessions.
SESSION_CAP = 600
SESSION_TIMEOUT = 900
APPROVAL_POLL_SECONDS = 30
#: The owner's spend cap for this run (decision 0092). ``limits.budget_usd`` must match
#: the pack's autonomy policy (150, or readiness reports STUCK-CONFLICT), so the cap is
#: the test's: no session starts once this run's ``costs`` reach it.
SPEND_CAP_USD = float(os.environ.get("FACTORY_FT01_SPEND_CAP_USD", "5"))


class SpendCapError(RuntimeError):
    """The FT-01 run reached the owner's spend cap."""


@dataclass
class SpendCappedRunner:
    """Refuses a session once the run's recorded spend reaches :data:`SPEND_CAP_USD`."""

    inner: AgentRunner
    session_factory: sessionmaker[Session]
    run_id: str

    def run_session(self, *args: Any, **kwargs: Any) -> Any:
        with self.session_factory() as db:
            rows = db.scalars(select(Cost.cost_usd).where(Cost.run_id == uuid.UUID(self.run_id)))
            spent = sum(float(v) for v in rows)
        if spent >= SPEND_CAP_USD:
            raise SpendCapError(f"run spend {spent:.4f} USD reached the cap {SPEND_CAP_USD} USD")
        return self.inner.run_session(*args, **kwargs)


def input_config(run_id: str) -> FactoryConfig:
    """The configured factory, with this run's own workspace."""
    path = Path(os.environ.get("FACTORY_CONFIG", "factory.yaml"))
    config = load_config(path, environ=dict(os.environ))
    workspace = (config.workspace_root / "ft01" / run_id).resolve()
    return config.model_copy(update={"workspace_root": workspace})


@dataclass
class InputPackFactory(RealAgentFactory):
    """The real-agent full build plus stage 7 (test-side) and the real stage-8 node."""

    labels: dict[str, str] = field(default_factory=dict)

    def make_runner(self, key: str, worktree: Path) -> Any:
        return self.capped(super().make_runner(key, worktree), worktree.parent.name)

    def capped(self, runner: AgentRunner, run_id: str) -> AgentRunner:
        return cast(AgentRunner, SpendCappedRunner(runner, self.session_factory, run_id))

    def context_extras(self, task: Task, context: EventContext, runner: Any) -> dict[str, Any]:
        """The real escalation path: question files become rows, a stop runs the flow."""
        assert context.task_id is not None
        sf = self.session_factory
        where = QuestionContext(context.run_id, context.story_id, context.task_id)
        known = self.index.all_ids()
        flow = EscalationFlow(
            self.config,
            sf,
            where,
            load_plan_from_recording(self.config.jira),
            runner,
            record_sink=database_record_sink(sf),
            on_event=database_event_sink(sf, context),
        )
        return {
            **super().context_extras(task, context, runner),
            "on_escalation": flow,
            "question_importer": lambda folder: import_questions(
                folder, sf, where, lambda i: i in known
            ),
            "on_attempt": database_attempt_recorder(sf, context.task_id),
            "answers": RecordedAnswers(sf, context.run_id),
            "decision_lookup": database_decision_lookup(sf),
            "escalation_code": database_escalation_code_lookup(sf),
        }

    def run_task(
        self, state: RunState, task: Task, runner: Any, worktree: Path, snapshot: Path
    ) -> RpiState:
        """A task escalated with a ``reopen-tests:`` answer resumes at research once stage 4
        locked its story's tests again (decision 0105); any other task as the smoke run.

        The smoke run first replays the chain to its escalation (after a restart the
        in-memory checkpoint is empty), then the reopened one is resumed."""
        final = super().run_task(state, task, runner, worktree, snapshot)
        run_id = state["run_id"]
        seen: set[str] = set()
        # The replay stops at the chain's first escalation. One answered in an earlier
        # process is resumed again with its recorded answer (``resume_task`` is
        # repeat-safe), so the replay reaches the escalation it stopped at last.
        while final["status"] == "escalated" and final["escalation_id"]:
            escalation_id = str(final["escalation_id"])
            if escalation_id in seen:
                break
            seen.add(escalation_id)
            graph = self.task_graph(state, task, runner, worktree, snapshot)
            thread = task_config(run_id, task.key)
            if find_reopen(self.config, run_id, task.story_key, escalation_id) is not None:
                after = resume_reopened(
                    graph,
                    self.config,
                    self.session_factory,
                    run_id=run_id,
                    story_key=task.story_key,
                    escalation_id=escalation_id,
                    thread=thread,
                    worktree=worktree,
                    on_event=self.run_sink(run_id),
                )
                if after is None:
                    break  # its tests are not locked again yet
                print(f"resumed {task.key} at research after its tests were reopened", flush=True)
                final = after
                continue
            with self.session_factory() as db:
                row = db.get(Escalation, uuid.UUID(escalation_id))
                answer = row.answer if row is not None else None
                resolved = row is not None and row.status == EscalationStatus.RESOLVED
            if not resolved or not answer:
                break
            print(f"{task.key}: replaying past answered escalation {escalation_id}", flush=True)
            final = resume_task(
                graph,
                escalation_id,
                answer,
                session_factory=self.session_factory,
                config=self.config,
                thread=thread,
                worktree=worktree,
                on_event=self.run_sink(run_id),
            )
        return final

    def proxy(self) -> ProxyAdminClient:
        return ProxyAdminClient(self.config.env.llm_proxy_url, self.config.env.llm_proxy_admin_key)

    def tests(self, state: RunState) -> dict[str, Any]:
        """Stage 4 with its escalations opened as issues, as the build's are (0103)."""
        node = make_review_tests_node(
            self.config,
            self.session_factory,
            self.make_runner,
            index=self.index,
            on_cost=database_cost_sink(self.session_factory, uuid.UUID(state["run_id"])),
            on_escalation=lambda request: self.story_issue(request),
            tracing=self.tracing,
        )
        return dict(node(state))

    def story_issue(self, request: EscalationRequest) -> None:
        """The GitHub issue (or dry-run file) of a stage-4 escalation; repeat-safe."""
        spec = IssueSpec.from_escalation(
            request,
            diagnosis=(
                f"{DIAGNOSIS_LABEL} not available: stage-4 escalations get no diagnosis "
                "session. The test writer and reviewer files are in the run's tests folder."
            ),
            what_was_tried=[f"stage 4 ({request.step}): {request.reason}"],
            blocked_work=[request.story_key],
        )
        create_escalation_issue(spec, self.config)

    def nodes(self) -> Mapping[Stage, Node]:
        out = dict(super().nodes())

        def staging(state: RunState) -> Any:
            return {**self.staging(state), "stage": "staging"}

        staging.__name__ = "staging"
        out["staging"] = cast(Node, staging)
        out["evidence_gate"] = make_evidence_gate_node(
            self.config,
            self.session_factory,
            summarizer=self.summarizer,
            scenario_label=lambda state: self.labels.get(state["run_id"]),
        )
        return out

    def run_sink(self, run_id: str) -> Any:
        return database_event_sink(self.session_factory, EventContext(uuid.UUID(run_id), None))

    def summarizer(self, run_id: str) -> SessionSummarizer:
        run_uuid = uuid.UUID(run_id)
        workspace = self.config.runs_dir(run_id) / "release" / "summary" / "workspace"
        workspace.mkdir(parents=True, exist_ok=True)
        executor = BuilderContainerExecutor(
            self.config,
            run_id=run_id,
            story_key=SUMMARY_TASK,
            worktree=workspace,
            pack_snapshot=snapshot_pack(self.config.pack_path, self.config),
            policy_for=lambda _request: summary_policy(self.config),
            timeout_seconds=SESSION_TIMEOUT,
        )
        runner = OpenHandsAgentRunner(
            self.config,
            run_id,
            self.proxy(),
            executor,
            BudgetTracker(self.session_factory, run_uuid, self.config.limits),
            on_event=self.run_sink(run_id),
            timeout_seconds=SESSION_TIMEOUT,
        )
        return SessionSummarizer(
            self.config,
            run_id,
            self.capped(CappedRunner(runner, self.sessions), run_id),
            on_cost=database_cost_sink(self.session_factory, run_uuid),
            on_event=self.run_sink(run_id),
        )

    def holdout_runner(self, run_id: str, pack_sha: str) -> AgentRunner:
        executor = VerifierContainerExecutor(
            self.config, run_id=run_id, pack_sha=pack_sha, timeout_seconds=SESSION_TIMEOUT
        )
        runner = OpenHandsAgentRunner(
            self.config,
            run_id,
            self.proxy(),
            executor,
            BudgetTracker(self.session_factory, uuid.UUID(run_id), self.config.limits),
            on_event=self.run_sink(run_id),
            timeout_seconds=SESSION_TIMEOUT,
        )
        return self.capped(CappedRunner(runner, self.sessions), run_id)

    def staging(self, state: RunState) -> dict[str, Any]:
        """Stage 7; a step that cannot go on is escalated, answered, and tried again
        (decision 0139), instead of ending the process."""
        run_id = state["run_id"]
        while True:
            try:
                return self.stage7(state)
            except Stage7Error as stop:
                print(f"stage 7 stopped: {stop}", flush=True)
                self.answer_stage7(run_id, stop)

    def stage7(self, state: RunState) -> dict[str, Any]:
        run_id = state["run_id"]
        sink = self.run_sink(run_id)
        try:
            deployed = deploy_to_staging(self.config, run_id=run_id, on_event=sink)
        except StagingError as exc:
            code = getattr(exc, "stop_code", StopCode.PERMISSION)
            raise Stage7Error(STAGING_STEP, code, f"the staging deploy failed: {exc}") from exc
        print(f"staging deploy {deployed.deploy}: {deployed.status}", flush=True)
        if not deployed.passed:
            where = deployed.failed_step or deployed.failed_check or "?"
            raise Stage7Error(
                STAGING_STEP,
                StopCode.PERMISSION,
                f"staging deploy {deployed.deploy} ended {deployed.status} at {where}; "
                f"log {deployed.log_path}",
                {"deploy": deployed.deploy, "status": deployed.status, "failed": where},
            )
        pack = self.config.pack_path
        sha = snapshot_pack(pack, self.config).name
        snapshot_holdout(pack, self.config)
        written = run_holdout_writer(
            run_id,
            sha,
            self.config,
            runner=self.holdout_runner(run_id, sha),
            on_cost=database_cost_sink(self.session_factory, uuid.UUID(run_id)),
            on_event=sink,
        )
        print(f"holdout tests: {written.status}", flush=True)
        if written.status != "ok":
            assert written.stop is not None
            raise Stage7Error(
                HOLDOUT_STEP,
                written.stop.code,
                written.stop.reason,
                {"sessions": written.sessions, "problems": list(written.problems)},
            )
        label = deployed.digest[:12]
        self.labels[run_id] = label
        try:
            report = verify_hidden_scenarios(
                self.config,
                run_id,
                sha,
                load_plan_from_recording(self.config.jira),
                self.session_factory,
                label=label,
                on_event=sink,
                # Decision 0137: failed scenarios plan one rebuild round per story (tests
                # first, then a fix task), and a second failure escalates.
                reopen=True,
            )
        except ScenarioUnavailableError as exc:
            raise Stage7Error(SCENARIOS_STEP, exc.stop_code, str(exc)) from exc
        print(f"hidden scenarios passed: {report.passed}; {report.failures}", flush=True)
        if report.rebuild is None:
            return {"reopened": []}
        rounds = [f"{r.task_key} ({', '.join(a.id for a in r.acs)})" for r in report.rebuild.rounds]
        print(f"rebuild rounds: {rounds or 'none'}", flush=True)
        return dict(rebuild_update(state, report.rebuild))

    def answer_stage7(self, run_id: str, stop: Stage7Error) -> None:
        """Open (or reuse) the stop's issue, wait for the owner's answer, record it."""
        config = self.config
        ident, path = open_stage7_escalation(config, self.session_factory, run_id, stop)
        issue = json.loads(path.read_text(encoding="utf-8"))
        where = where_to_answer(config, path, "Answer: <what you changed>; stage 7 runs again")
        print(f"\n*** ESCALATION NEEDS AN ANSWER: {issue['title']}\n*** {where}\n", flush=True)
        while (found := check_issue(path, config).answer) is None:
            time.sleep(APPROVAL_POLL_SECONDS)
        print(answer_received(STAGE7_KEY, found), flush=True)
        record_stage7_answer(config, self.session_factory, run_id, ident, stop, found)
        print(f"answered stage-7 escalation {ident}; stage 7 runs again", flush=True)


#: The issue's "story" of a run-level stage-7 escalation (no story or task row).
STAGE7_KEY = "STAGE-7"
STAGING_STEP = "staging"
HOLDOUT_STEP = "holdout_tests"
SCENARIOS_STEP = "hidden_scenarios"


class Stage7Error(Exception):
    """A stage-7 step that cannot go on; the harness escalates it (decision 0139)."""

    def __init__(
        self, step: str, code: StopCode, reason: str, details: Mapping[str, Any] | None = None
    ) -> None:
        super().__init__(f"{step}: {code.value}: {reason}")
        self.step, self.code, self.reason = step, code, reason
        self.details = dict(details or {})


def stage7_escalation_id(run_id: str, number: int) -> str:
    """The derived ID of the run's ``number``-th stage-7 escalation."""
    return derived_escalation_id(run_id, STAGE7_KEY, number)


def open_stage7_escalation(
    config: FactoryConfig, sf: sessionmaker[Session], run_id: str, stop: Stage7Error
) -> tuple[str, Path]:
    """The run-level ``escalations`` row and issue of ``stop``: the run's first stage-7
    escalation that is not resolved, so a restarted process reuses the open one."""
    number = 1
    while True:
        ident = stage7_escalation_id(run_id, number)
        with sf() as db:
            row = db.get(Escalation, uuid.UUID(ident))
            status = row.status if row is not None else None
        if status != EscalationStatus.RESOLVED:
            break
        number += 1
    if status is None:
        with sf() as db, db.begin():
            db.add(
                Escalation(
                    id=uuid.UUID(ident),
                    run_id=uuid.UUID(run_id),
                    story_id=None,
                    task_id=None,
                    kind=EscalationKind.ESCALATION,
                    stop_code=stop.code,
                    status=EscalationStatus.OPEN,
                    ids=[],
                    question=stop.reason,
                    options=[],
                )
            )
    request = EscalationRequest(
        escalation_id=ident,
        run_id=run_id,
        story_key=STAGE7_KEY,
        task_key="",
        step=stop.step,
        code=stop.code,
        reason=stop.reason,
        detector="stage7",
        details=stop.details,
        question_id=None,
    )
    spec = IssueSpec.from_escalation(
        request,
        diagnosis=(
            f"{DIAGNOSIS_LABEL} not available: stage-7 escalations get no diagnosis "
            "session. The deploy, holdout writer, and scenario files are in the run's "
            "staging and verifier folders."
        ),
        what_was_tried=[f"stage 7 ({stop.step}): {stop.reason}"],
        blocked_work=["release gate"],
    )
    path = create_escalation_issue(spec, config)
    with sf() as db, db.begin():
        row = db.get(Escalation, uuid.UUID(ident))
        assert row is not None
        if row.issue_ref is None:
            row.issue_ref = str(path)
    return ident, path


def record_stage7_answer(
    config: FactoryConfig,
    sf: sessionmaker[Session],
    run_id: str,
    ident: str,
    stop: Stage7Error,
    answer: Answer,
) -> None:
    """Resolve the row with one ``decisions`` row (no decision file: no story worktree);
    a holdout writer stop also sets its failed result aside (``retry_holdout_writer``),
    so the next stage-7 try starts fresh writer sessions. Repeat-safe."""
    if stop.step == HOLDOUT_STEP:
        retry_holdout_writer(config, run_id, answer=answer.text, author=answer.author)
    with sf() as db, db.begin():
        row = db.get(Escalation, uuid.UUID(ident))
        assert row is not None
        if row.status == EscalationStatus.RESOLVED:
            return
        row.answer = answer.text
        row.status = EscalationStatus.RESOLVED
        row.resolved_at = datetime.now(UTC)
        code = row.stop_code.value if row.stop_code is not None else "none"
        db.add(
            Decision(
                run_id=row.run_id,
                escalation_id=row.id,
                title=f"{STAGE7_KEY}: owner's answer ({code})",
                answer=answer.text,
                doc_path=None,
            )
        )


def run_cost_report(engine: Engine, run_id: str) -> dict[str, Any]:
    """USD and sessions per role and tier, for this run's ``costs`` rows only."""
    with Session(engine) as db:
        rows = list(db.scalars(select(Cost).where(Cost.run_id == uuid.UUID(run_id))))
    by_role: dict[str, dict[str, float]] = {}
    by_tier: dict[str, dict[str, float]] = {}
    for row in rows:
        for bucket, key in ((by_role, row.role.value), (by_tier, row.tier)):
            entry = bucket.setdefault(key, {"usd": 0.0, "sessions": 0})
            entry["usd"] += float(row.cost_usd)
            entry["sessions"] += 1
    return {
        "total_usd": round(sum(float(r.cost_usd) for r in rows), 6),
        "sessions": len(rows),
        "by_role": by_role,
        "by_tier": by_tier,
        "models": sorted({r.model for r in rows}),
        "methods": sorted({r.cost_method.value for r in rows}),
        "tokens": {
            "input": sum(r.input_tokens for r in rows),
            "output": sum(r.output_tokens for r in rows),
        },
    }


def open_plan_approvals(config: FactoryConfig, run_id: str) -> list[Path]:
    """The run's plan-approval issues with no valid answer yet (dry run or GitHub)."""
    folder = config.runs_dir(run_id) / "github" / "plan-approvals"
    return [
        path
        for path in sorted(folder.glob("*.json"))
        if check_issue(path, config, remind=False).answer is None
    ]


def where_to_answer(config: FactoryConfig, path: Path, how: str) -> str:
    """The GitHub issue's URL in live mode, else the dry-run file and its fields."""
    live = json.loads(path.read_text(encoding="utf-8")).get("github")
    if live:
        return f"{live['url']}\n*** Comment as {config.escalation.owner}: {how}, then close it."
    return (
        f'{path}\n*** Set "answer": {{"author": "{config.escalation.owner}", "body": "{how}"}}'
        ' and "state": "closed".'
    )


def wait_for_approvals(config: FactoryConfig, paths: list[Path]) -> None:
    """Print each open plan approval and poll until the owner has answered all of them.

    Each look goes through ``check_issue``, which also posts the reminders that are due
    (every ``escalation.reminder_hours``)."""
    for path in paths:
        where = where_to_answer(config, path, "pass (or revise: ... / block: ...)")
        print(f"\n*** PLAN APPROVAL NEEDED: {where}\n", flush=True)
    waiting = list(paths)
    while True:
        still: list[Path] = []
        for path in waiting:
            found = check_issue(path, config).answer
            if found is None:
                still.append(path)
            else:
                print(answer_received(path.stem, found), flush=True)
        waiting = still
        if not waiting:
            return
        time.sleep(APPROVAL_POLL_SECONDS)


def drive(graph: Any, factory: InputPackFactory, run_id: str) -> RunState:
    """Run the stage graph to the gate, resuming at ``build`` after each owner answer."""
    thread = {**stage_thread(run_id), "recursion_limit": 1000}
    with factory.run_span(run_id):
        graph.invoke(new_run_state(run_id), thread)
        resumed: set[str] = set()  # tasks sent back to build by ``relocked_tasks``
        while True:
            state = validate_run_state(dict(graph.get_state(thread).values))
            print(
                f"[{datetime.now(UTC):%H:%M:%S}] graph paused at {state['stage']} "
                f"({state['status']}); sessions so far {factory.sessions[0]}",
                flush=True,
            )
            if state["stage"] == "evidence_gate" or state["status"] in ("failed", "done"):
                return state
            pending = open_plan_approvals(factory.config, run_id)
            waiting = [k for k, t in state["tasks"].items() if t["status"] == "awaiting_approval"]
            if pending and waiting:
                wait_for_approvals(factory.config, pending)
                graph.invoke(Command(goto="build", update={"status": "running"}), thread)
                continue
            stories = open_story_escalations(factory, run_id)
            rebuilds = [(i, k) for i, k in stories if i == rebuild_escalation_id(run_id, k)]
            if rebuilds:
                # Rebuild rounds used up (decision 0137): the answer lets stage 7 go on.
                update = answer_rebuild(factory, state, rebuilds)
                graph.invoke(
                    Command(goto="staging", update={"status": "running", **update}), thread
                )
                continue
            if stories:
                update = answer_story(factory, state, stories)
                graph.invoke(Command(goto="tests", update={"status": "running", **update}), thread)
                continue
            escalated = open_task_escalations(factory, run_id)
            if not escalated:
                update = relocked_tasks(factory, state)
                if update["tasks"] and not set(update["tasks"]) <= resumed:
                    resumed.update(update["tasks"])  # once per task: no loop
                    graph.invoke(
                        Command(goto="build", update={"status": "running", **update}), thread
                    )
                    continue
                return state  # blocked for a reason the test does not answer
            update, goto = answer_and_resume(factory, state, escalated)
            graph.invoke(Command(goto=goto, update={"status": "running", **update}), thread)


def relocked_tasks(factory: InputPackFactory, state: RunState) -> dict[str, Any]:
    """The stage-state update that makes active again each task still ``escalated`` whose
    ``reopen-tests:`` answer has had its story's tests locked again (decision 0105).

    When stage 4 escalated during the reopen's rewrite, the build replayed the task to
    its escalation before the re-lock, and later stage-4 answers update only the story.
    The build then resumes it at research (``InputPackFactory.run_task``)."""
    config, run_id = factory.config, state["run_id"]
    stories: dict[str, Any] = {}
    tasks: dict[str, Any] = {}
    for story_key in state["stories"]:
        for data in read_reopens(config, run_id, story_key):
            reopen = find_reopen(config, run_id, story_key, str(data["escalation_id"]))
            task = state["tasks"].get(reopen.task_key) if reopen is not None else None
            if reopen is None or task is None or task["status"] != "escalated":
                continue
            if relocked(config, run_id, reopen):
                print(f"{reopen.task_key}: {story_key}'s tests are locked again; to build")
                stories[story_key] = {**state["stories"][story_key], "status": "in_progress"}
                tasks[reopen.task_key] = {**task, "status": "in_progress"}
    return {"stories": stories, "tasks": tasks}


def answer_received(key: str, found: Answer) -> str:
    """The line printed the moment an owner answer is seen, before anything resumes."""
    return (
        f"[{datetime.now(UTC):%H:%M:%S}] *** ANSWER RECEIVED for {key} from {found.author}: "
        f"{found.text[:120]!r}; resuming"
    )


def open_story_escalations(factory: InputPackFactory, run_id: str) -> list[tuple[str, str]]:
    """``(escalation id, story key)`` of the run's open stage-4 escalations (no task)."""
    with factory.session_factory() as db:
        rows = db.execute(
            select(Escalation.id, StoryRow.jira_key)
            .join(StoryRow, StoryRow.id == Escalation.story_id)
            .where(
                Escalation.run_id == uuid.UUID(run_id),
                Escalation.task_id.is_(None),
                Escalation.kind == EscalationKind.ESCALATION,
                Escalation.status == EscalationStatus.OPEN,
            )
            .order_by(Escalation.created_at)
        ).all()
    return [(str(ident), key) for ident, key in rows]


def answer_story(
    factory: InputPackFactory, state: RunState, escalated: list[tuple[str, str]]
) -> dict[str, Any]:
    """Wait for the owner's answer on each stage-4 issue, then record it (decision 0103)."""
    config, run_id = factory.config, state["run_id"]
    stories: dict[str, Any] = {}
    for escalation_id, story_key in escalated:
        path = escalation_issue_path(config, run_id, escalation_id)
        if not path.is_file():
            # Escalated in an earlier process: stage 4 skips an escalated story, so its
            # issue is opened here, from the row.
            with factory.session_factory() as db:
                row = db.get(Escalation, uuid.UUID(escalation_id))
                assert row is not None and row.stop_code is not None
                code, reason = row.stop_code, row.question or "stage 4 escalated"
            factory.story_issue(
                EscalationRequest(
                    escalation_id=escalation_id,
                    run_id=run_id,
                    story_key=story_key,
                    task_key="",
                    step="review_tests",
                    code=code,
                    reason=reason,
                    detector="retry_limit",
                    details={},
                    question_id=None,
                )
            )
        issue = json.loads(path.read_text(encoding="utf-8"))
        where = where_to_answer(config, path, "Answer: <your answer>")
        print(f"\n*** ESCALATION NEEDS AN ANSWER: {issue['title']}\n*** {where}\n", flush=True)
        while (found := check_issue(path, config).answer) is None:
            time.sleep(APPROVAL_POLL_SECONDS)
        print(answer_received(story_key, found), flush=True)
        if escalation_id in code_escalation_ids(config, run_id, story_key):
            # A stage-6 escalation (decision 0142): recorded in the story worktree; a
            # `dismiss:` answer writes the next review round itself.
            run_plan = read_run_plan(config, run_id)
            assert run_plan is not None
            summary = next(s.summary for s in run_plan.plan.stories if s.key == story_key)
            answer_code_review(
                config,
                factory.session_factory,
                run_id,
                story_key,
                escalation_id,
                found.text,
                author=found.author,
                worktree=story_worktree(config, run_id, story_key, summary=summary),
            )
            print(f"answered {story_key}'s stage-6 escalation", flush=True)
        else:
            answer_story_tests(
                config,
                factory.session_factory,
                run_id,
                story_key,
                escalation_id,
                found.text,
                author=found.author,
            )
            print(f"answered {story_key}'s stage-4 escalation", flush=True)
        stories[story_key] = {**state["stories"][story_key], "status": "ready"}
    return {"stories": stories}


def answer_rebuild(
    factory: InputPackFactory, state: RunState, escalated: list[tuple[str, str]]
) -> dict[str, Any]:
    """Wait for the owner's answer on each rebuild escalation, then record it (0137)."""
    config, run_id = factory.config, state["run_id"]
    stories: dict[str, Any] = {}
    for escalation_id, story_key in escalated:
        path = escalation_issue_path(config, run_id, escalation_id)
        if not path.is_file():
            with factory.session_factory() as db:
                row = db.get(Escalation, uuid.UUID(escalation_id))
                assert row is not None and row.stop_code is not None
                code, reason = row.stop_code, row.question or "rebuild rounds used up"
            factory.story_issue(
                EscalationRequest(
                    escalation_id=escalation_id,
                    run_id=run_id,
                    story_key=story_key,
                    task_key="",
                    step="rebuild",
                    code=code,
                    reason=reason,
                    detector="retry_limit",
                    details={},
                    question_id=None,
                )
            )
        issue = json.loads(path.read_text(encoding="utf-8"))
        where = where_to_answer(config, path, "Answer: <your answer>")
        print(f"\n*** ESCALATION NEEDS AN ANSWER: {issue['title']}\n*** {where}\n", flush=True)
        while (found := check_issue(path, config).answer) is None:
            time.sleep(APPROVAL_POLL_SECONDS)
        print(answer_received(story_key, found), flush=True)
        answer_rebuild_escalation(
            config, factory.session_factory, run_id, story_key, found.text, author=found.author
        )
        print(f"answered {story_key}'s rebuild escalation; stage 7 runs again", flush=True)
        stories[story_key] = {**state["stories"][story_key], "status": "done"}
    return {"stories": stories}


def open_task_escalations(factory: InputPackFactory, run_id: str) -> list[tuple[str, str]]:
    """``(escalation id, task key)`` of the run's open task escalations, oldest first."""
    with factory.session_factory() as db:
        rows = db.execute(
            select(Escalation.id, TaskRow.jira_key)
            .join(TaskRow, TaskRow.id == Escalation.task_id)
            .where(
                Escalation.run_id == uuid.UUID(run_id),
                Escalation.kind == EscalationKind.ESCALATION,
                Escalation.status == EscalationStatus.OPEN,
            )
            .order_by(Escalation.created_at)
        ).all()
    return [(str(ident), key) for ident, key in rows]


def answer_and_resume(
    factory: InputPackFactory, state: RunState, escalated: list[tuple[str, str]]
) -> tuple[dict[str, Any], str]:
    """Wait for the owner's answer on each escalation issue, then resume its task.

    A ``reopen-tests:`` answer (decision 0105) reopens the story's locked tests instead:
    the graph then goes to ``tests``, and the build resumes the task once they are
    locked again. Returns the stage-state update that makes the resumed stories and tasks
    active again, and the stage to go to.
    """
    goto = "build"
    config, run_id = factory.config, state["run_id"]
    plan = {t.key: t for t in load_plan_from_recording(config.jira).tasks}
    run_plan = read_run_plan(config, run_id)
    if run_plan is not None:  # rebuild rounds' fix tasks (decision 0137)
        plan.update({t.key: t for t in run_plan.rebuild})
    snapshot = snapshot_pack(config.pack_path, config)
    stories: dict[str, Any] = {}
    tasks: dict[str, Any] = {}
    # A task's chain stops at one escalation at a time: its newest. An older one still
    # open (its answer was not read before a restart) is only recorded, if answered, and
    # never resumed (``resume_task`` refuses it).
    newest = {key: escalation_id for escalation_id, key in escalated}
    for escalation_id, key in escalated:
        if newest[key] != escalation_id:
            older = check_issue(escalation_issue_path(config, run_id, escalation_id), config)
            if older.answer is not None and older.answer.verdict != "reopen-tests":
                with factory.session_factory() as db, db.begin():
                    record_answer(
                        escalation_id,
                        older.answer.text,
                        db,
                        config=config,
                        worktree=config.worktrees_dir(run_id) / plan[key].story_key,
                        author=older.answer.author,
                    )
                print(f"{key}: recorded the answer to older escalation {escalation_id}")
            continue
    escalated = [(e, k) for e, k in escalated if newest[k] == e]
    for escalation_id, key in escalated:
        path = escalation_issue_path(config, run_id, escalation_id)
        issue = json.loads(path.read_text(encoding="utf-8"))
        how = "Answer: <your answer> (or reopen-tests: <what to fix>)"
        where = where_to_answer(config, path, how)
        print(f"\n*** ESCALATION NEEDS AN ANSWER: {issue['title']}\n*** {where}\n", flush=True)
        while (found := check_issue(path, config).answer) is None:
            time.sleep(APPROVAL_POLL_SECONDS)
        print(answer_received(key, found), flush=True)
        task = plan[key]
        worktree = config.worktrees_dir(run_id) / task.story_key
        if found.verdict == "reopen-tests":
            reopen = reopen_story_tests(
                config,
                factory.session_factory,
                escalation_id,
                found.text,
                author=found.author,
                worktree=worktree,
                on_event=factory.run_sink(run_id),
            )
            print(f"reopened {task.story_key}'s tests ({reopen.path.name}); to stage 4", flush=True)
            goto = "tests"
            stories[task.story_key] = {**state["stories"][task.story_key], "status": "in_progress"}
            tasks[key] = {**state["tasks"][key], "status": "in_progress"}
            continue
        runner = factory.make_runner(task.story_key, worktree)
        chain = factory.task_graph(state, task, runner, worktree, snapshot)
        after = resume_task(
            chain,
            escalation_id,
            found.text,
            session_factory=factory.session_factory,
            config=config,
            thread=task_config(run_id, key),
            author=found.author,
            on_event=factory.run_sink(run_id),
        )
        print(f"resumed {key}: the chain ran on and stopped {after['status']}", flush=True)
        stories[task.story_key] = {**state["stories"][task.story_key], "status": "in_progress"}
        status = "done" if after["status"] == "done" else "in_progress"
        tasks[key] = {**state["tasks"][key], "status": status}
    return {"stories": stories, "tasks": tasks}, goto


def ac_results(rows: Sequence[Mapping[str, Any]]) -> tuple[dict[str, str], list[str]]:
    """The evidence pack's traceability rows as ``{AC: result}``, and the BRs that no AC
    names (their rows have ``ac: None`` and result ``no AC``), which are not ACs."""
    results: dict[str, str] = {}
    no_ac: list[str] = []
    for row in rows:
        if row["ac"] is None:
            no_ac.append(str(row["requirement"]))
            continue
        ac, result = str(row["ac"]), str(row["result"])
        # An AC naming two BRs has one row per BR, all with the same result.
        assert results.setdefault(ac, result) == result, (ac, results[ac], result)
    return results, no_ac


@pytest.mark.skipif(not ENABLED, reason="set FACTORY_TEST_FT01_INPUT=1 (real agents, spend)")
def test_ft01_input_pack_reaches_go_or_no_go(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(test_smoke_full_build, "SESSION_CAP", SESSION_CAP)
    run_id = os.environ.get("FACTORY_FT01_RUN_ID") or str(uuid.uuid4())
    config = input_config(run_id)
    engine = create_engine(config.env.database_url.get_secret_value())
    sf = sessionmaker(engine)
    factory = InputPackFactory(
        config=config,
        session_factory=sf,
        executor=cast(SmokeExecutor, DockerExecutor()),
        checkpointer=InMemorySaver(),
        tracing=Tracing.from_config(config),
    )
    graph = build_graph(factory.nodes()).compile(checkpointer=factory.checkpointer)
    print(f"FT-01 run {run_id}; workspace {config.workspace_root}", flush=True)
    error: BaseException | None = None
    state: RunState | None = None
    started = time.monotonic()
    try:
        state = drive(graph, factory, run_id)
    except BaseException as exc:  # report the spend whatever happened
        error = exc
    finally:
        try:
            stop_staging_service(config)
        except Exception as exc:
            print(f"could not stop the staging service: {exc!r}", flush=True)
    report: dict[str, Any] = {
        "run_id": run_id,
        "minutes": round((time.monotonic() - started) / 60, 1),
        "error": repr(error) if error else None,
        **run_cost_report(engine, run_id),
    }
    if state is not None:
        report["stage"], report["status"] = state["stage"], state["status"]
        report["stories"] = {k: s["status"] for k, s in state["stories"].items()}
        report["tasks"] = {k: t["status"] for k, t in state["tasks"].items()}
    with Session(engine) as db:
        rows = list(db.scalars(select(Escalation).where(Escalation.run_id == uuid.UUID(run_id))))
    report["escalations"] = [
        {
            "kind": r.kind.value,
            "stop_code": r.stop_code.value if r.stop_code else None,
            "status": r.status.value,
        }
        for r in rows
    ]
    out = config.runs_dir(run_id) / "reports" / "cost.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes((json.dumps(report, indent=2) + "\n").encode("utf-8"))
    print(json.dumps(report, indent=2), flush=True)
    if error is not None:
        raise error
    assert state is not None

    # The run reached the gate with everything built.
    assert state["stage"] == "evidence_gate" and state["status"] == "stopped"
    assert set(report["stories"].values()) == {"done"}
    assert set(report["tasks"].values()) == {"done"}

    # Every AC of the pack passes; every verdict holds.
    pack = json.loads((evidence_dir(config, run_id) / "pack.json").read_text(encoding="utf-8"))
    acs = {i for i in build_spec_index(config.pack_path).all_ids() if i.startswith("AC-")}
    results, no_ac = ac_results(pack["traceability"])
    if no_ac:  # reported, not failed: FT-01 checks the ACs (decision 0140)
        print(f"BRs that no AC names (traceability rows 'no AC'): {no_ac}", flush=True)
    assert set(results) == acs, sorted(acs ^ set(results))
    assert set(results.values()) == {"pass"}, {a: r for a, r in results.items() if r != "pass"}
    verdicts = dict(pack["verdicts"])
    assert verdicts.pop("open_escalations") == 0
    assert all(verdicts.values()), verdicts

    # FT-01's strict part, last so the checks above are always reported: no escalation
    # but the open release round, and no forbidden stop code. A pack defect the owner
    # answered during the run (decision 0096) still fails it, by design.
    assert not {e["stop_code"] for e in report["escalations"]} & FORBIDDEN
    assert [(r.kind, r.status) for r in rows] == [(EscalationKind.RELEASE, EscalationStatus.OPEN)]
    release = str(release_escalation_id(run_id, "release-1"))
    assert list(state["escalations"]) == [release]
