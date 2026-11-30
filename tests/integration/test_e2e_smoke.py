"""End to end on the smoke pack: stages 0 to 5 through the RPI chain (E1-S6-T3).

Every session saves its §7.8 handoff record to ``session_records`` through
``database_record_sink``, and each bundle carries the records ``database_handoff_lookup``
finds (E1-S7-T3), so SMOKE-4's bundles hold SMOKE-3's records. With ``tracing`` set,
the run, each stage, the story, each session, and each tool call get a span (E1-S8-T1;
``tests/integration/test_tracing.py``).

The smoke pack (``tests/fixtures/smoke-pack/``) has the format of a full pack: 3 BRs,
4 ACs, 2 hidden scenarios, and a Jira Cloud v3 recording with 1 epic, 1 story, and 2
sub-task tasks. ``SMOKE-4`` is ``risk: high`` and is blocked by ``SMOKE-3``.

The run uses :class:`FakeAgentRunner` for every session and a scripted container
executor for the test runner, so it makes no model call, no Docker call, and no network
call (sockets are refused while it runs). The database is SQLite with foreign keys on;
the opt-in variant uses the PostgreSQL checkpointer (``FACTORY_TEST_DATABASE_URL``).

Stages 0 to 5 are wired here from the factory's parts, because the real stage-3 import
(E3-S1-T1) and stage-4 test writer (E3-S2) come later. Stage 4 passes through. The
graph is the real one from :func:`factory.graph.builder.build_graph`, compiled to stop
after ``build``; each task's chain is the real RPI graph, on thread ``<run-id>:<task>``.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import uuid
from collections.abc import Callable, Iterator, Mapping
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

import pytest
import yaml
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Checkpointer, Command
from sqlalchemy import Engine, create_engine, event, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool
from typer.testing import CliRunner

from factory.agents.fake_runner import FakeAgentRunner, FakeSession
from factory.agents.openhands_runner import OpenHandsAgentRunner
from factory.agents.runner import SessionResult
from factory.checks import ReadinessError, check_jira_plan, check_pack
from factory.checks.limits import (
    BudgetTracker,
    Limits,
    Now,
    database_cost_sink,
    timers_path,
    utc_now,
)
from factory.checks.test_lock import TESTS_LOCKED_EVENT, lock_changes, lock_check, read_test_lock
from factory.cli import app
from factory.config import FactoryConfig, load_config
from factory.db import metadata
from factory.db.models import (
    Cost,
    Event,
    PlanReview,
    Risk,
    Role,
    RunStatus,
    SessionStatus,
    TaskStatus,
)
from factory.db.models import Run as RunRow
from factory.db.models import SessionRecord as SessionRecordRow
from factory.db.models import Story as StoryRow
from factory.db.models import Task as TaskRow
from factory.graph.builder import build_graph, compile_rpi_graph
from factory.graph.nodes import NODES, Node, make_import_plan_node, make_review_tests_node
from factory.graph.state import (
    STAGES,
    RunState,
    Stage,
    StoryState,
    TaskState,
    new_run_state,
    validate_run_state,
)
from factory.graph.story_order import active_story
from factory.graph.worktree import ensure_app_clone, snapshot_pack
from factory.jira.importer import read_run_plan
from factory.jira.plan_loader import Task, load_plan_from_recording
from factory.jira.tracker import JiraProgress
from factory.observability.events import EventContext, EventObserver, database_event_sink
from factory.observability.tracing import Tracing, traced_stage_nodes
from factory.records.schema import session_name
from factory.records.sink import database_handoff_lookup, database_record_sink
from factory.release.rebuild import story_worktree
from factory.rpi.implement import database_commit_sink
from factory.rpi.nodes import (
    OwnerApproval,
    RpiContext,
    RpiState,
    make_rpi_nodes,
    new_rpi_state,
    validate_rpi_state,
)
from factory.rpi.reviews import database_task_status_sink, database_verdict_sink
from factory.rpi.test_runner import ContainerCommand, ContainerOutput
from factory.spec import SpecIndex, build_spec_index

REPO_ROOT = Path(__file__).resolve().parents[2]
SMOKE = REPO_ROOT / "tests" / "fixtures" / "smoke-pack"
SMOKE_CONFIG = SMOKE / "smoke-factory.yaml"
ENV = {
    "LLM_PROXY_URL": "http://localhost:4000",
    "LLM_PROXY_ADMIN_KEY": "admin-key",
    "DATABASE_URL": "postgresql+psycopg://factory:factory@localhost:5432/factory",
}
STORY = "SMOKE-2"
CONVERT = "SMOKE-3"
AUDIT = "SMOKE-4"
LAST_STAGE: Stage = "build"
RECURSION_LIMIT = 200

# --- scripted sessions ---------------------------------------------------------------


def done(
    output: dict[str, Any] | None = None, notes: dict[str, Any] | None = None
) -> SessionResult:
    return SessionResult(
        status=SessionStatus.DONE,
        model="fake-model",
        structured_output=output,
        agent_notes=notes or {},
    )


CONVERT_NOTE: dict[str, Any] = {
    "ids": ["AC-001", "AC-002", "AC-003", "BR-01", "BR-02"],
    "sections": [{"file": "04-technical-design.md", "heading": "Conversion"}],
    "code_files": ["src/tempconv/convert.py"],
    "interfaces": ["to_fahrenheit(celsius: float) -> float"],
    "risks": [],
    "questions": [],
}
CONVERT_PLAN: dict[str, Any] = {
    "steps": [
        {
            "description": "Add to_fahrenheit applying BR-01, rejecting inputs per BR-02",
            "files": ["src/tempconv/__init__.py", "src/tempconv/convert.py"],
            "test_ids": ["@AC-001", "@AC-002", "@AC-003"],
            "cited_ids": ["AC-001", "AC-002", "AC-003", "BR-01", "BR-02"],
        }
    ],
    "files": ["src/tempconv/__init__.py", "src/tempconv/convert.py"],
    "interfaces": ["to_fahrenheit(celsius: float) -> float"],
    "test_ids": ["@AC-001", "@AC-002", "@AC-003"],
}
CONVERT_REVISE: dict[str, Any] = {
    "verdict": "revise",
    "findings": [{"cites": "BR-01", "text": "Round half away from zero, not to even."}],
}
AUDIT_NOTE: dict[str, Any] = {
    "ids": ["AC-004", "BR-03"],
    "sections": [{"file": "04-technical-design.md", "heading": "Audit log"}],
    "code_files": ["src/tempconv/audit.py", "src/tempconv/convert.py"],
    "interfaces": ["AuditLog.record(celsius: float, fahrenheit: float) -> None"],
    "risks": ["Writes to a file"],
    "questions": [],
}
AUDIT_PLAN: dict[str, Any] = {
    "steps": [
        {
            "description": "Add AuditLog and record each successful conversion (BR-03)",
            "files": ["src/tempconv/audit.py", "src/tempconv/convert.py"],
            "test_ids": ["@AC-004"],
            "cited_ids": ["AC-004", "BR-03"],
        }
    ],
    "files": ["src/tempconv/audit.py", "src/tempconv/convert.py"],
    "interfaces": ["AuditLog.record(celsius: float, fahrenheit: float) -> None"],
    "test_ids": ["@AC-004"],
}
PASS: dict[str, Any] = {"verdict": "pass", "findings": []}

#: SMOKE-3's implementer notes: they name only what it changed and the tests that ran.
CONVERT_NOTES: dict[str, Any] = {
    "summary": "Added to_fahrenheit in src/tempconv/convert.py; @AC-001 to @AC-003 pass.",
    "interfaces": ["to_fahrenheit(celsius: float) -> float"],
    "followUps": ["AuditLog should call to_fahrenheit, not repeat BR-01."],
}

CONVERT_CODE = "def to_fahrenheit(celsius: float) -> float:\n    ...\n"
AUDIT_CODE = "class AuditLog:\n    ...\n"

#: Stage 4's test file: one tagged test per AC, named as the test runner selects them.
TEST_FILE = "tests/test_tempconv.py"
SMOKE_TESTS = "".join(
    f'\n\ndef test_ac_00{n}__{name}() -> None:\n    """@AC-00{n}"""\n'
    for n, name in enumerate(
        ("boiling_point", "body_temperature", "below_absolute_zero", "audit_line"), start=1
    )
)
TEST_WRITER_NOTES: dict[str, Any] = {"summary": f"Wrote {TEST_FILE}, one test per AC."}
APPROVE: dict[str, Any] = {"verdict": "approve", "findings": []}

#: One ``revise`` round for SMOKE-3 (2 plans, 2 verdicts); SMOKE-4 passes and is high risk.
SCRIPTS: dict[tuple[str, Role, int], SessionResult | FakeSession] = {
    (STORY, Role.TEST_WRITER, 1): FakeSession(
        done(notes=TEST_WRITER_NOTES), edits={TEST_FILE: SMOKE_TESTS}
    ),
    (STORY, Role.TEST_REVIEWER, 1): done(APPROVE),
    (CONVERT, Role.RESEARCHER, 1): done(CONVERT_NOTE),
    (CONVERT, Role.PLANNER, 1): done(CONVERT_PLAN),
    (CONVERT, Role.CRITIC, 1): done(CONVERT_REVISE),
    (CONVERT, Role.PLANNER, 2): done(CONVERT_PLAN),
    (CONVERT, Role.CRITIC, 2): done(PASS),
    (CONVERT, Role.IMPLEMENTER, 1): FakeSession(
        done(notes=CONVERT_NOTES),
        edits={"src/tempconv/__init__.py": "", "src/tempconv/convert.py": CONVERT_CODE},
    ),
    (AUDIT, Role.RESEARCHER, 1): done(AUDIT_NOTE),
    (AUDIT, Role.PLANNER, 1): done(AUDIT_PLAN),
    (AUDIT, Role.CRITIC, 1): done(PASS),
    (AUDIT, Role.IMPLEMENTER, 1): FakeSession(
        done(), edits={"src/tempconv/audit.py": AUDIT_CODE, "src/tempconv/convert.py": CONVERT_CODE}
    ),
}
#: Stage 4's two story-level sessions, then each task's chain.
STAGE4_SESSIONS: list[tuple[str, Role, str]] = [
    (STORY, Role.TEST_WRITER, "moderate"),
    (STORY, Role.TEST_REVIEWER, "strong"),
]
EXPECTED_SESSIONS: list[tuple[str, Role, str]] = [
    *STAGE4_SESSIONS,
    (CONVERT, Role.RESEARCHER, "moderate"),
    (CONVERT, Role.PLANNER, "moderate"),
    (CONVERT, Role.CRITIC, "strong"),
    (CONVERT, Role.PLANNER, "moderate"),
    (CONVERT, Role.CRITIC, "strong"),
    (CONVERT, Role.IMPLEMENTER, "cheap"),
    (AUDIT, Role.RESEARCHER, "moderate"),
    (AUDIT, Role.PLANNER, "moderate"),
    (AUDIT, Role.CRITIC, "strong"),
    (AUDIT, Role.IMPLEMENTER, "cheap"),
]

#: The file whose presence in the worktree makes each AC's test pass.
AC_CODE = {
    "ac_001__": "src/tempconv/convert.py",
    "ac_002__": "src/tempconv/convert.py",
    "ac_003__": "src/tempconv/convert.py",
    "ac_004__": "src/tempconv/audit.py",
}


class SmokeExecutor:
    """Answers test-runner containers from the worktree mounted at ``/workspace``.

    Lint, typecheck, and build pass. A test passes once the file its AC needs exists, so
    each task's baseline fails and its run after implementation passes. ``crash_on``
    raises once at that test-run number (counted by lint commands), as if killed.
    """

    def __init__(self, crash_on: int | None = None) -> None:
        self.commands: list[ContainerCommand] = []
        self.runs = 0
        self.crash_on = crash_on

    def run(self, command: ContainerCommand) -> ContainerOutput:
        if command.script.startswith("python -m ruff"):
            self.runs += 1
            if self.runs == self.crash_on:
                self.crash_on = None
                self.runs -= 1
                raise RuntimeError("orchestrator killed mid test run")
        self.commands.append(command)
        # ``PYTHONPATH=src python -m pytest <tagged files> -k <name>`` (decision 0084)
        test_prefix = "PYTHONPATH=src python -m pytest "
        if not command.script.startswith(test_prefix) or " -k " not in command.script:
            return ContainerOutput(0, "ok\n")
        name = command.script.rsplit(" -k ", 1)[1]
        worktree = next(m.source for m in command.mounts if m.target == "/workspace")
        if (worktree / AC_CODE[name]).is_file():
            return ContainerOutput(0, "1 passed in 0.01s\n")
        return ContainerOutput(1, f"FAILED tests/test_tempconv.py::test_{name} - ImportError\n")


# --- the smoke factory: stages 0 to 5 --------------------------------------------------


@dataclass
class SmokeFactory:
    """Stage nodes 0 to 5 for the smoke run, built from the factory's parts.

    Every node is safe to repeat: database rows are found before they are written, the
    workspace steps are repeat-safe, and each task's chain resumes from its own thread.
    """

    config: FactoryConfig
    session_factory: sessionmaker[Session]
    executor: SmokeExecutor
    checkpointer: Checkpointer
    scripts: Mapping[tuple[str, Role, int], SessionResult | FakeSession] = field(
        default_factory=lambda: dict(SCRIPTS)
    )
    approvals: list[tuple[str, int]] = field(default_factory=list)
    runners: list[FakeAgentRunner] = field(default_factory=list)
    tracing: Tracing | None = None
    track_jira: bool = False
    """Write Jira status changes (E2-S7-T1): ``To Do`` at import, then every event."""
    now: Now = utc_now
    """The limits' clock (FT-10 runs on a fake one)."""
    _index: SpecIndex | None = None

    @property
    def index(self) -> SpecIndex:
        if self._index is None:
            self._index = build_spec_index(self.config.pack_path)
        return self._index

    def nodes(self) -> Mapping[Stage, Node]:
        real: dict[Stage, Callable[[RunState], dict[str, Any]]] = {
            "trigger": self.trigger,
            "readiness": self.readiness,
            "spec_index": self.spec_index,
            "jira_import": self.jira_import,
            "tests": self.tests,
            "build": self.build,
        }
        out: dict[Stage, Node] = dict(NODES)
        for stage, body in real.items():
            out[stage] = cast(Node, _stage_node(stage, body))
        return traced_stage_nodes(out, self.tracing)

    def run_span(self, run_id: str) -> AbstractContextManager[object]:
        return self.tracing.run(run_id) if self.tracing else nullcontext()

    def story_span(self, run_id: str, story: str) -> AbstractContextManager[object]:
        return self.tracing.story(run_id, story) if self.tracing else nullcontext()

    def jira_observer(self, run_id: str) -> EventObserver | None:
        """The run's Jira status writer, when :attr:`track_jira` is on."""
        return JiraProgress.for_run(self.config, run_id) if self.track_jira else None

    def run_row(self, session: Session, state: RunState) -> RunRow:
        row = session.get(RunRow, uuid.UUID(state["run_id"]))
        assert row is not None
        return row

    # stage 0
    def trigger(self, state: RunState) -> dict[str, Any]:
        with self.session_factory() as session, session.begin():
            run_id = uuid.UUID(state["run_id"])
            if session.get(RunRow, run_id) is None:
                session.add(RunRow(id=run_id, status=RunStatus.RUNNING))
        return {"status": "running"}

    # stage 1
    def readiness(self, state: RunState) -> dict[str, Any]:
        problems: list[str] = []
        try:
            check_pack(self.config.pack_path, self.config)
        except ReadinessError as error:
            problems.extend(error.problems)
        problems.extend(
            check_jira_plan(
                self.config.pack_path, self.config.jira, self.config.plan_checks
            ).problems
        )
        if problems:
            return {"status": "failed"}
        return {}

    # stage 2
    def spec_index(self, state: RunState) -> dict[str, Any]:
        snapshot = snapshot_pack(self.config.pack_path, self.config)
        with self.session_factory() as session, session.begin():
            self.run_row(session, state).pack_sha = snapshot.name
        assert self.index.all_ids()
        return {}

    # stage 3: the factory's own import node (E3-S1-T1)
    def jira_import(self, state: RunState) -> dict[str, Any]:
        node = make_import_plan_node(
            self.config, self.session_factory, index=self.index, track_jira=self.track_jira
        )
        return dict(node(state))

    # stage 4: the factory's own node: write, review, lock (E3-S2, E3-S3-T1)
    def tests(self, state: RunState) -> dict[str, Any]:
        node = make_review_tests_node(
            self.config,
            self.session_factory,
            self.make_runner,
            index=self.index,
            on_cost=database_cost_sink(self.session_factory, uuid.UUID(state["run_id"])),
            tracing=self.tracing,
        )
        return dict(node(state))

    def make_runner(self, _key: str, worktree: Path) -> FakeAgentRunner:
        """A scripted runner on ``worktree``, kept in :attr:`runners` (one per story pass)."""
        runner = FakeAgentRunner(self.scripts, workdir=worktree)
        self.runners.append(runner)
        return runner

    # stage 5
    def build(self, state: RunState) -> dict[str, Any]:
        plan = {t.key: t for t in load_plan_from_recording(self.config.jira).tasks}
        run_plan = read_run_plan(self.config, state["run_id"])
        drifted = set(run_plan.drifted_tasks()) if run_plan is not None else set()
        if run_plan is not None:  # rebuild rounds' fix tasks (decision 0137)
            plan.update({t.key: t for t in run_plan.rebuild})
        stories: dict[str, StoryState] = {}
        tasks: dict[str, TaskState] = {}
        ensure_app_clone(self.config)
        snapshot = snapshot_pack(self.config.pack_path, self.config)
        active = active_story(state)  # one story at a time (decision 0093)
        for story_key, story in state["stories"].items():
            if story_key != active:
                continue
            if story.get("tests_status", "locked") not in _BUILDABLE_TESTS:
                # Stage 4 has not approved the active story's tests (it escalated): its
                # tasks wait for the answer. It stays active (decision 0125), so stage 5
                # must not start them without tests (FT-01 run 8, d427f319).
                continue
            summary = next(s.summary for s in _plan_stories(self.config) if s.key == story_key)
            # On a rebuild round's -r<n> branch while the round is open (decision 0137).
            worktree = story_worktree(self.config, state["run_id"], story_key, summary=summary)
            runner = self.make_runner(story_key, worktree)
            current = {k: state["tasks"][k] for k in story["task_keys"]}
            with self.story_span(state["run_id"], story_key):
                for key in _dependency_order(current):
                    task_state = current[key]
                    if key in drifted:
                        continue  # a drifted task waits for a corrected plan (FT-05)
                    if task_state["status"] == "done" and task_state["attempts"] > 0:
                        continue  # already known in this run state
                    # A task done in the database but new to this state (a rerun, whose
                    # stage 3 reads the rows, decision 0102) is replayed from its saved
                    # sessions: no session runs, and its test-run count comes back.
                    if any(
                        current.get(d, state["tasks"].get(d, task_state))["status"] != "done"
                        for d in task_state["depends_on"]
                    ):
                        continue  # a blocker in another story is done once it merged
                    final = self.run_task(state, plan[key], runner, worktree, snapshot)
                    status = _TASK_STATUS[final["status"]]
                    current[key] = {
                        **task_state,
                        "status": status,
                        "attempts": final["test_runs"],
                    }
                    tasks[key] = current[key]
            blocked = any(t["status"] == "escalated" for t in current.values())
            stories[story_key] = {
                **story,
                "status": "escalated" if blocked else "in_progress",
                "branch": f"story/{worktree.name}",
            }
        return {"stories": stories, "tasks": tasks}

    def run_task(
        self, state: RunState, task: Task, runner: FakeAgentRunner, worktree: Path, snapshot: Path
    ) -> RpiState:
        graph = self.task_graph(state, task, runner, worktree, snapshot)
        thread = task_config(state["run_id"], task.key)
        snap = graph.get_state(thread)
        if not snap.values:
            graph.invoke(new_rpi_state(state["run_id"], task.story_key, task.key), thread)
        elif snap.next:
            graph.invoke(None, thread)
        elif snap.values.get("status") == "awaiting_approval":
            # The chain ended waiting for the owner's plan approval: ask the gate again
            # in this process (decision 0125). Without an answer it ends the same way.
            graph.invoke(Command(goto="await_plan_approval"), thread)
        return validate_rpi_state(dict(graph.get_state(thread).values))

    def context_extras(
        self, task: Task, context: EventContext, runner: FakeAgentRunner
    ) -> dict[str, Any]:
        """More :class:`RpiContext` fields for ``task``'s chain (the fault tests add some).

        A ``plan_approval`` entry replaces the scripted owner who passes every plan."""
        return {}

    def task_graph(
        self, state: RunState, task: Task, runner: FakeAgentRunner, worktree: Path, snapshot: Path
    ) -> RpiGraph:
        """``task``'s RPI chain on the factory's checkpointer, with its limits and sinks."""
        with self.session_factory() as session:
            ids = {
                row.jira_key: row.id
                for row in session.scalars(
                    select(TaskRow)
                    .join(StoryRow)
                    .where(StoryRow.run_id == uuid.UUID(state["run_id"]))
                )
            }
            story_id = session.scalar(
                select(StoryRow.id).where(
                    StoryRow.run_id == uuid.UUID(state["run_id"]),
                    StoryRow.jira_key == task.story_key,
                )
            )
        context = EventContext(uuid.UUID(state["run_id"]), story_id, ids[task.key])
        run_uuid = uuid.UUID(state["run_id"])
        observer = self.jira_observer(state["run_id"])
        limits = Limits.for_run(
            self.config,
            state["run_id"],
            budget=BudgetTracker(self.session_factory, run_uuid, self.config.limits),
            on_event=database_event_sink(self.session_factory, context, observer=observer),
            now=self.now,
        )

        def approve(key: str, plan_round: int) -> OwnerApproval:
            self.approvals.append((key, plan_round))
            return OwnerApproval("pass")

        extras = self.context_extras(task, context, runner)
        ctx = RpiContext(
            config=self.config,
            index=self.index,
            task=task,
            runner=runner,
            worktree=worktree,
            pack_snapshot=snapshot,
            executor=self.executor,
            plan_approval=extras.pop("plan_approval", approve),
            on_event=database_event_sink(self.session_factory, context, observer=observer),
            on_verdict=database_verdict_sink(self.session_factory, ids),
            on_record=database_record_sink(self.session_factory),
            handoff_lookup=database_handoff_lookup(self.session_factory),
            tracing=self.tracing,
            stop_checks=(
                *limits.stop_checks(),
                lock_check(self.config, state["run_id"], task.story_key, worktree),
            ),
            on_cost=database_cost_sink(self.session_factory, run_uuid),
            on_task_end=_both(
                limits.task_ended, database_task_status_sink(self.session_factory, ids)
            ),
            commit_tasks=True,
            on_commit=database_commit_sink(self.session_factory),
            **extras,
        )
        return compile_rpi_graph(make_rpi_nodes(ctx), checkpointer=self.checkpointer)


RpiGraph = CompiledStateGraph[RpiState, None, RpiState, RpiState]


def task_config(run_id: str, task_key: str) -> RunnableConfig:
    """The task chain's thread: ``<run-id>:<task-key>``."""
    return {
        "configurable": {"thread_id": f"{run_id}:{task_key}"},
        "recursion_limit": RECURSION_LIMIT,
    }


#: Final RPI status → task status. ``stopped`` (the owner's ``block``) is E2-S4's to map.
#: Stage-4 outcomes after which stage 5 may build the story's tasks (decision 0125).
_BUILDABLE_TESTS = frozenset({"approved", "locked"})

_TASK_STATUS: dict[str, Any] = {
    "done": "done",
    "awaiting_approval": "awaiting_approval",
    "escalated": "escalated",
}


def _both(*hooks: Callable[[Any], None]) -> Callable[[Any], None]:
    """One ``on_task_end`` that calls each hook in turn."""

    def call(state: Any) -> None:
        for hook in hooks:
            hook(state)

    return call


def _stage_node(stage: Stage, body: Callable[[RunState], dict[str, Any]]) -> Any:
    def node(state: RunState) -> dict[str, Any]:
        return {**body(state), "stage": stage}

    node.__name__ = stage
    node.__qualname__ = stage
    return node


def _plan_stories(config: FactoryConfig) -> tuple[Any, ...]:
    return load_plan_from_recording(config.jira).stories


def _dependency_order(tasks: Mapping[str, TaskState]) -> list[str]:
    """Task keys with every blocker before the task (the plan checks refuse cycles)."""
    order: list[str] = []
    seen: set[str] = set()

    def visit(key: str) -> None:
        if key in seen:
            return
        seen.add(key)
        for blocker in tasks[key]["depends_on"]:
            if blocker in tasks:
                visit(blocker)
        order.append(key)

    for key in sorted(tasks):
        visit(key)
    return order


StageGraph = CompiledStateGraph[RunState, None, RunState, RunState]


def compile_smoke_graph(factory: SmokeFactory) -> StageGraph:
    """The real stage graph, stopping after stage 5 (the run can resume from there)."""
    return build_graph(factory.nodes()).compile(
        checkpointer=factory.checkpointer, interrupt_after=[LAST_STAGE]
    )


def stage_thread(run_id: str) -> RunnableConfig:
    return {"configurable": {"thread_id": run_id}}


# --- fixtures ------------------------------------------------------------------------------


def smoke_config(
    tmp_path: Path, pack: Path = SMOKE, limits: Mapping[str, Any] | None = None
) -> FactoryConfig:
    """The committed smoke config with a temporary workspace and a local app repo.

    ``pack`` is the pack folder (a fault test's changed copy); its ``jira/`` folder is the
    recording. ``limits`` replaces entries of ``limits``.
    """
    source = tmp_path / "app-source"
    source.mkdir()
    (source / "pyproject.toml").write_text('[project]\nname = "tempconv"\n', encoding="utf-8")
    for args in (
        ["init", "--quiet", "--initial-branch=main"],
        ["add", "pyproject.toml"],
        [
            "-c",
            "user.name=smoke",
            "-c",
            "user.email=smoke@example.invalid",
            "commit",
            "-qm",
            "init",
        ],
    ):
        subprocess.run(["git", *args], cwd=source, check=True, capture_output=True)
    data = yaml.safe_load(SMOKE_CONFIG.read_text(encoding="utf-8"))
    data["pack_path"] = str(pack)
    data["jira"]["recording_dir"] = str(pack / "jira")
    data["limits"].update(limits or {})
    data["workspace_root"] = str(tmp_path / "ws")
    data["app_repo"] = str(source)
    path = tmp_path / "factory.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return load_config(path, environ=ENV)


@pytest.fixture
def config(tmp_path: Path) -> FactoryConfig:
    return smoke_config(tmp_path)


@pytest.fixture
def engine() -> Iterator[Engine]:
    # One shared connection: under ``ainvoke`` the nodes run in worker threads.
    eng = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )

    @event.listens_for(eng, "connect")
    def _fk_on(dbapi_conn, _record):  # type: ignore[no-untyped-def]
        dbapi_conn.execute("PRAGMA foreign_keys=ON")

    metadata.create_all(eng)
    yield eng
    eng.dispose()


@pytest.fixture
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Refuse every socket connection, so a real model call cannot happen unseen."""

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("the smoke run tried to open a network connection")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


@pytest.fixture
def no_model_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the real agent runner raise, so only the fake can run a session."""

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("the smoke run started a real agent session")

    monkeypatch.setattr(OpenHandsAgentRunner, "run_session", refuse)


def make_factory(
    config: FactoryConfig,
    engine: Engine,
    checkpointer: Checkpointer,
    crash_on: int | None = None,
    scripts: Mapping[tuple[str, Role, int], SessionResult | FakeSession] | None = None,
    tracing: Tracing | None = None,
) -> SmokeFactory:
    factory = SmokeFactory(
        config=config,
        session_factory=sessionmaker(engine),
        executor=SmokeExecutor(crash_on),
        checkpointer=checkpointer,
        tracing=tracing,
    )
    if scripts is not None:
        factory.scripts = scripts
    return factory


def run_to_end(factory: SmokeFactory, run_id: str) -> RunState:
    graph = compile_smoke_graph(factory)
    with factory.run_span(run_id):
        graph.invoke(new_run_state(run_id), stage_thread(run_id))
    return validate_run_state(dict(graph.get_state(stage_thread(run_id)).values))


def sessions(factory: SmokeFactory) -> list[tuple[str, Role, str]]:
    return [(c.task_id, c.role, c.model.tier) for r in factory.runners for c in r.calls]


def record_rows(engine: Engine) -> list[SessionRecordRow]:
    with Session(engine) as session:
        return list(session.scalars(select(SessionRecordRow).order_by(SessionRecordRow.seq)).all())


def expected_record_names(run_id: str) -> list[str]:
    """One record per session, in session order, attempts counted per task and role."""
    seen: dict[tuple[str, Role], int] = {}
    names: list[str] = []
    for key, role, _tier in EXPECTED_SESSIONS:
        seen[(key, role)] = seen.get((key, role), 0) + 1
        task = None if key == STORY else key
        names.append(session_name(run_id, STORY, task, role, seen[(key, role)]))
    return names


# --- the pack and its recording ------------------------------------------------------------


def test_validate_pack_prints_ready() -> None:
    script = SMOKE / "factory-tests" / "validate_pack.py"
    result = subprocess.run(
        [sys.executable, "-I", str(script), str(SMOKE)], capture_output=True, text=True
    )
    assert result.returncode == 0, result.stdout
    assert result.stdout.strip() == "READY"


def test_factory_check_prints_ready() -> None:
    result = CliRunner().invoke(
        app,
        ["check", str(SMOKE), "--config", str(SMOKE_CONFIG), "--jira", str(SMOKE / "jira")],
        env=ENV,
    )
    assert result.exit_code == 0, result.stdout
    assert result.stdout.strip() == "READY"


def test_smoke_pack_has_the_planned_size(config: FactoryConfig) -> None:
    index = build_spec_index(SMOKE)
    ids = index.all_ids()
    assert sorted(i for i in ids if i.startswith("BR-")) == ["BR-01", "BR-02", "BR-03"]
    assert sorted(i for i in ids if i.startswith("AC-")) == [f"AC-00{n}" for n in range(1, 5)]
    holdout = (SMOKE / "holdout" / "hidden-scenarios.md").read_text(encoding="utf-8")
    assert "| HS-01 |" in holdout and "| HS-02 |" in holdout and "HS-03" not in holdout

    plan = load_plan_from_recording(config.jira)
    assert [e.key for e in plan.epics] == ["SMOKE-1"]
    assert [s.key for s in plan.stories] == [STORY]
    by_key = {t.key: t for t in plan.tasks}
    assert sorted(by_key) == [CONVERT, AUDIT]
    assert by_key[AUDIT].risk == "high" and by_key[CONVERT].risk == "low"
    assert by_key[AUDIT].depends_on == (CONVERT,)
    assert all(t.checklist for t in plan.tasks)


def test_recording_is_what_the_generator_writes(tmp_path: Path) -> None:
    """The committed recording matches ``make_recording.py`` byte for byte."""
    before = {p.name: p.read_bytes() for p in (SMOKE / "jira").iterdir()}
    subprocess.run(
        [sys.executable, "-I", str(SMOKE / "make_recording.py")], check=True, capture_output=True
    )
    after = {p.name: p.read_bytes() for p in (SMOKE / "jira").iterdir()}
    assert after == before


# --- the run ------------------------------------------------------------------------------


def test_smoke_run_completes_stages_0_to_5(
    config: FactoryConfig, engine: Engine, no_network: None, no_model_calls: None
) -> None:
    factory = make_factory(config, engine, InMemorySaver())
    run_id = str(uuid.uuid4())
    graph = compile_smoke_graph(factory)
    graph.invoke(new_run_state(run_id), stage_thread(run_id))
    snapshot = graph.get_state(stage_thread(run_id))
    state = validate_run_state(dict(snapshot.values))

    # The run stopped after stage 5, and stage 6 is next.
    assert state["stage"] == LAST_STAGE
    assert state["status"] == "running"
    assert snapshot.next == (STAGES[STAGES.index(LAST_STAGE) + 1],)

    # Both tasks went through the whole chain, in dependency order.
    assert {k: t["status"] for k, t in state["tasks"].items()} == {CONVERT: "done", AUDIT: "done"}
    assert state["tasks"][AUDIT]["risk"] == "high"
    assert state["stories"][STORY]["status"] == "in_progress"
    assert sessions(factory) == EXPECTED_SESSIONS
    assert factory.approvals == [(AUDIT, 1)]
    for key in (CONVERT, AUDIT):
        thread = factory.checkpointer.get_tuple(stage_thread(f"{run_id}:{key}"))  # type: ignore[union-attr]
        assert thread is not None and thread.checkpoint["channel_values"]["status"] == "done"

    # Each task: a failing baseline, then a passing run, in the builder image's mounts.
    assert factory.executor.runs == 4
    for command in factory.executor.commands:
        mounts = {m.target: m for m in command.mounts}
        assert not mounts["/workspace"].read_only and mounts["/pack"].read_only
        assert command.network == "none"
    worktree = config.worktrees_dir(run_id) / STORY
    assert (worktree / "src" / "tempconv" / "audit.py").read_text(encoding="utf-8") == AUDIT_CODE

    # Every note, plan, verdict, and test result is saved.
    for key, records in {
        CONVERT: ["research-1", "plan-1", "critique-1", "plan-2", "critique-2", "implement-1"],
        AUDIT: ["research-1", "plan-1", "critique-1", "implement-1"],
    }.items():
        rpi = config.rpi_dir(run_id, STORY, key)
        for name in [*records, "tests-baseline", "tests-attempt-1"]:
            assert (rpi / f"{name}.json").is_file(), (key, name)

    # The database holds the run, its plan, the verdicts, and the events.
    with Session(engine) as session:
        run = session.get(RunRow, uuid.UUID(run_id))
        assert run is not None and run.pack_sha is not None and len(run.pack_sha) == 64
        rows = {t.jira_key: t for t in session.scalars(select(TaskRow))}
        assert sorted(rows) == [CONVERT, AUDIT]
        assert rows[AUDIT].risk == Risk.HIGH and rows[AUDIT].depends_on == [CONVERT]
        verdicts = [
            (r.task.jira_key, r.round, r.verdict.value)
            for r in session.scalars(select(PlanReview).order_by(PlanReview.round))
        ]
        assert sorted(verdicts) == [
            (CONVERT, 1, "revise"),
            (CONVERT, 2, "pass"),
            (AUDIT, 1, "pass"),
        ]
        kinds = list(session.scalars(select(Event.kind)))
        assert kinds.count("rpi_task_done") == 2
        assert kinds.count("rpi_tests") == 4
        assert "record_notes_dropped" not in kinds

    # One cost row per session (12), with its role and tier; the limits stopped nothing.
    with Session(engine) as session:
        costs = {c.session: (c.role, c.tier) for c in session.scalars(select(Cost))}
    assert sorted(costs) == sorted(expected_record_names(run_id))
    assert costs[session_name(run_id, STORY, AUDIT, Role.CRITIC, 1)] == (Role.CRITIC, "strong")
    assert costs[session_name(run_id, STORY, None, Role.TEST_REVIEWER, 1)] == (
        Role.TEST_REVIEWER,
        "strong",
    )
    assert timers_path(config, run_id).is_file()

    # Stage 4 wrote, reviewed, and locked the story's tests before any task started.
    story = state["stories"][STORY]
    assert story["tests_status"] == "locked"
    assert story["test_files"] == [TEST_FILE]
    lock = read_test_lock(config, run_id, STORY)
    assert lock is not None and sorted(lock.files) == [TEST_FILE]
    assert lock_changes(lock, worktree) == []  # the implementers left the tests alone
    assert (worktree / TEST_FILE).read_text(encoding="utf-8") == SMOKE_TESTS
    with Session(engine) as session:
        kinds = list(session.scalars(select(Event.kind)))
    assert kinds.count(TESTS_LOCKED_EVENT) == 1
    assert kinds.index(TESTS_LOCKED_EVENT) < kinds.index("rpi_task_done")

    # Exactly one handoff record per session (12), in session order (§7.8). With more
    # than TRIM_AFTER (10) records, all but the newest 2 are trimmed.
    saved = record_rows(engine)
    names = expected_record_names(run_id)
    assert [r.session for r in saved] == names
    assert {r.status for r in saved} == {SessionStatus.DONE}
    assert [r.trimmed for r in saved] == [True] * 10 + [False] * 2
    by_name = {r.session: r for r in saved}
    smoke3 = by_name[session_name(run_id, STORY, CONVERT, Role.IMPLEMENTER, 1)]
    smoke4 = by_name[session_name(run_id, STORY, AUDIT, Role.IMPLEMENTER, 1)]
    # ``verified`` is tool output: the git diff, the test run, and the session's cost.
    # SMOKE-3's row is trimmed now; its full record is in SMOKE-4's first bundle.
    research_bundle = config.bundles_dir(run_id, STORY) / f"{AUDIT}.research.json"
    full = {
        r["session"]: r
        for r in json.loads(research_bundle.read_text(encoding="utf-8"))["handoff_records"]
    }
    # The story branch: the test writer's commit, then one factory commit per task, each
    # starting with the task's Jira key and issue ID (decision 0067); tasks.commit_sha and
    # each implementer record's verified.commit name the task's commit.
    branch = subprocess.run(
        ["git", "log", "--format=%H %s", f"{lock.commit}..HEAD"],
        cwd=worktree,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.splitlines()
    task_commits = {line.split()[1]: line.split()[0] for line in reversed(branch)}
    assert list(task_commits) == [CONVERT, AUDIT]
    with Session(engine) as session:
        shas = {t.jira_key: t.commit_sha for t in session.scalars(select(TaskRow))}
    assert shas == task_commits
    assert smoke4.verified["commit"] == task_commits[AUDIT]
    assert full[smoke3.session]["verified"] == {
        "commit": task_commits[CONVERT],
        "filesChanged": ["src/tempconv/__init__.py", "src/tempconv/convert.py"],
        "tests": [{"id": f"@AC-00{n}", "result": "pass"} for n in (1, 2, 3)],
        "checks": {"lint": "pass", "typecheck": "pass", "build": "pass"},
        "costUsd": 0.0,
    }
    assert smoke3.verified["filesChanged"] == [
        "src/tempconv/__init__.py",
        "src/tempconv/convert.py",
    ]
    assert smoke3.agent_notes["followUps"] == CONVERT_NOTES["followUps"]
    # SMOKE-4's fake rewrote convert.py unchanged; only the diff counts, not the claim.
    assert smoke4.verified["filesChanged"] == ["src/tempconv/audit.py"]
    assert [t["id"] for t in smoke4.verified["tests"]] == ["@AC-004"]
    research = full[session_name(run_id, STORY, CONVERT, Role.RESEARCHER, 1)]
    assert research["verified"]["filesChanged"] == [] and research["verified"]["tests"] == []
    # The test writer's record holds its commit of the test file.
    writer = full[names[0]]
    assert writer["verified"]["filesChanged"] == [TEST_FILE]
    assert writer["verified"]["commit"] == lock.commit

    # Each bundle carries the story-level records (stage 4's two sessions), then, for
    # SMOKE-4, which SMOKE-3 blocks, SMOKE-3's records.
    for step in ("research", "plan", "critique", "implement"):
        bundle = config.bundles_dir(run_id, STORY) / f"{AUDIT}.{step}.json"
        records = json.loads(bundle.read_text(encoding="utf-8"))["handoff_records"]
        assert [r["session"] for r in records] == names[:8], step
        assert records[-1]["agentNotes"]["followUps"] == CONVERT_NOTES["followUps"]
    # SMOKE-3 has no blockers: only the story-level records.
    bundle = config.bundles_dir(run_id, STORY) / f"{CONVERT}.implement.json"
    records = json.loads(bundle.read_text(encoding="utf-8"))["handoff_records"]
    assert [r["session"] for r in records] == names[:2]


def test_run_killed_during_build_resumes_without_repeating_sessions(
    config: FactoryConfig, engine: Engine, no_network: None, no_model_calls: None
) -> None:
    """A kill in SMOKE-4's test run reruns ``build``: SMOKE-3 is not run again."""
    factory = make_factory(config, engine, InMemorySaver(), crash_on=4)
    run_id = str(uuid.uuid4())
    graph = compile_smoke_graph(factory)
    with pytest.raises(RuntimeError, match="killed"):
        graph.invoke(new_run_state(run_id), stage_thread(run_id))
    assert graph.get_state(stage_thread(run_id)).next == ("build",)

    graph.invoke(None, stage_thread(run_id))
    state = validate_run_state(dict(graph.get_state(stage_thread(run_id)).values))
    assert state["stage"] == LAST_STAGE
    assert {t["status"] for t in state["tasks"].values()} == {"done"}
    assert sessions(factory) == EXPECTED_SESSIONS
    assert factory.executor.runs == 4
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(PlanReview)) == 3
        assert session.scalar(select(func.count()).select_from(Cost)) == 12  # none twice
        assert session.scalar(select(func.count()).select_from(TaskRow)) == 2
    assert [r.session for r in record_rows(engine)] == expected_record_names(run_id)


def test_rerun_of_a_finished_run_changes_nothing(
    config: FactoryConfig, engine: Engine, no_network: None, no_model_calls: None
) -> None:
    """Every stage node run again on the same run writes nothing new (§7.1)."""
    factory = make_factory(config, engine, InMemorySaver())
    run_id = str(uuid.uuid4())
    first = run_to_end(factory, run_id)
    again = run_to_end(factory, run_id)  # a fresh start on the same run and threads
    assert again["tasks"] == first["tasks"]
    assert sessions(factory) == EXPECTED_SESSIONS
    assert factory.executor.runs == 4
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(RunRow)) == 1
        assert session.scalar(select(func.count()).select_from(StoryRow)) == 1
        assert session.scalar(select(func.count()).select_from(TaskRow)) == 2
        assert session.scalar(select(func.count()).select_from(PlanReview)) == 3
        assert session.scalar(select(func.count()).select_from(Cost)) == 12  # none twice
    assert [r.session for r in record_rows(engine)] == expected_record_names(run_id)


def test_build_again_on_a_built_state_starts_nothing(
    config: FactoryConfig, engine: Engine, no_network: None, no_model_calls: None
) -> None:
    """A story sent back to stage 5 skips its done tasks (brief §3 reopen path)."""
    factory = make_factory(config, engine, InMemorySaver())
    state = run_to_end(factory, str(uuid.uuid4()))
    update = factory.build(state)
    assert update["tasks"] == {}
    assert sessions(factory) == EXPECTED_SESSIONS
    assert factory.executor.runs == 4


def test_blocked_plan_keeps_its_dependent_task_from_starting(
    config: FactoryConfig, engine: Engine, no_network: None, no_model_calls: None
) -> None:
    """SMOKE-3's critic blocks: it escalates, and SMOKE-4 (blocked by it) never starts."""
    block = done(
        {
            "verdict": "block",
            "findings": [{"cites": "BR-01", "text": "The rounding rule contradicts AC-002."}],
            "reason": "a person must decide the rounding",
            "stop_code": "STUCK-CONFLICT",
        }
    )
    factory = make_factory(
        config, engine, InMemorySaver(), scripts={**SCRIPTS, (CONVERT, Role.CRITIC, 1): block}
    )
    state = run_to_end(factory, str(uuid.uuid4()))
    assert state["stage"] == LAST_STAGE
    assert state["tasks"][CONVERT]["status"] == "escalated"
    assert state["tasks"][AUDIT]["status"] == "pending"
    assert state["stories"][STORY]["status"] == "escalated"
    assert sessions(factory) == [
        *STAGE4_SESSIONS,
        (CONVERT, Role.RESEARCHER, "moderate"),
        (CONVERT, Role.PLANNER, "moderate"),
        (CONVERT, Role.CRITIC, "strong"),
    ]
    assert factory.executor.runs == 1  # SMOKE-3's baseline only


#: A tests-locked block as the builder's ``edit`` guard reports it (decision 0032).
LOCKED_BLOCK: dict[str, Any] = {
    "guard": "edit",
    "rule": "tests-locked",
    "reason": f"[guard_edit] edit blocked: {TEST_FILE} is a locked test path",
    "paths": [f"/workspace/{TEST_FILE}"],
    "tool_name": "file_editor",
    "tool_input": {"command": "str_replace", "path": f"/workspace/{TEST_FILE}"},
    "action_id": "a1",
}


@pytest.mark.parametrize("how", ["edited", "guard-blocked"])
def test_an_implementer_touching_locked_tests_stops_its_task(
    config: FactoryConfig, engine: Engine, no_network: None, no_model_calls: None, how: str
) -> None:
    """After the lock, a tests edit stops SMOKE-3 with ``STUCK-POLICY``; SMOKE-4 waits.

    ``edited``: the fake changes the test file (as if a guard missed it); the test file
    is not one of the plan's files, so the implement step stops the task right after the
    session (decision 0067), before the tests run; the lock check would find it too.
    ``guard-blocked``: the session reports the guard's block, as the builder runner does.
    """
    edits = {"src/tempconv/__init__.py": "", "src/tempconv/convert.py": CONVERT_CODE}
    result = done(notes=CONVERT_NOTES)
    if how == "edited":
        edits[TEST_FILE] = SMOKE_TESTS + "\n# loosened\n"
    else:
        result = result.model_copy(update={"guard_blocks": [LOCKED_BLOCK]})
    factory = make_factory(
        config,
        engine,
        InMemorySaver(),
        scripts={**SCRIPTS, (CONVERT, Role.IMPLEMENTER, 1): FakeSession(result, edits=edits)},
    )
    run_id = str(uuid.uuid4())
    state = run_to_end(factory, run_id)

    assert state["tasks"][CONVERT]["status"] == "escalated"
    assert state["tasks"][AUDIT]["status"] == "pending"
    chain = factory.checkpointer.get_tuple(task_config(run_id, CONVERT))  # type: ignore[union-attr]
    assert chain is not None
    final = validate_rpi_state(dict(chain.checkpoint["channel_values"]))
    assert final["stop_code"] == "STUCK-POLICY"
    assert {c[0] for c in sessions(factory)} == {STORY, CONVERT}  # SMOKE-4 never started
    lock = read_test_lock(config, run_id, STORY)
    assert lock is not None
    worktree = config.worktrees_dir(run_id) / STORY
    if how == "edited":
        assert lock_changes(lock, worktree) == [f"{TEST_FILE} was changed"]
        assert factory.executor.runs == 1  # stopped before the tests ran on the change
    else:
        assert lock_changes(lock, worktree) == []
    if how == "edited":  # outside the plan's files, right after the session
        assert final["stop_step"] == "implement"
        assert final["stop_details"]["files"] == [TEST_FILE]
        assert f"outside the approved plan: {TEST_FILE}" in str(final["stop_reason"])
        assert lock_check(config, run_id, STORY, worktree)(final) is not None
    else:  # the guard block, right after the session
        assert final["stop_step"] == "implement"
        assert final["stop_details"]["blocks"][0]["rule"] == "tests-locked"
        assert "is a locked test path" in str(final["stop_reason"])


def test_dependency_order_puts_blockers_first() -> None:
    def task(key: str, *blockers: str) -> TaskState:
        return {
            "jira_key": key,
            "story_key": STORY,
            "status": "pending",
            "risk": "low",
            "depends_on": list(blockers),
            "attempts": 0,
        }

    tasks = {"P-1": task("P-1", "P-9"), "P-5": task("P-5"), "P-9": task("P-9", "P-5")}
    assert _dependency_order(tasks) == ["P-5", "P-9", "P-1"]


def test_broken_recording_stops_the_run_at_readiness(
    config: FactoryConfig, engine: Engine, tmp_path: Path
) -> None:
    broken = tmp_path / "broken-jira"
    broken.mkdir()
    for path in (SMOKE / "jira").iterdir():
        text = path.read_text(encoding="utf-8")
        (broken / path.name).write_text(text.replace('"AC-004"', '"AC-009"'), encoding="utf-8")
    config = config.model_copy(
        update={"jira": config.jira.model_copy(update={"recording_dir": broken})}
    )
    factory = make_factory(config, engine, InMemorySaver())
    state = run_to_end(factory, str(uuid.uuid4()))
    assert state["stage"] == "readiness"
    assert state["status"] == "failed"
    assert state["tasks"] == {}
    assert factory.runners == []


# --- opt-in: the same run on the PostgreSQL checkpointer -------------------------------


@pytest.mark.skipif(
    not os.environ.get("FACTORY_TEST_DATABASE_URL"),
    reason="set FACTORY_TEST_DATABASE_URL to run against PostgreSQL",
)
def test_smoke_run_on_the_postgres_checkpointer(
    config: FactoryConfig, engine: Engine, no_model_calls: None
) -> None:
    """Both graphs checkpoint to PostgreSQL; the threads are deleted afterwards.

    No socket guard here: the event loop's own self-pipe is a loopback socket on Windows.
    """
    from factory.graph.checkpointer import open_checkpointer, run_async

    url = os.environ["FACTORY_TEST_DATABASE_URL"]
    run_id = str(uuid.uuid4())
    threads = [run_id, f"{run_id}:{CONVERT}", f"{run_id}:{AUDIT}"]

    async def scenario() -> tuple[RunState, list[tuple[str, Role, str]]]:
        async with open_checkpointer(url) as saver:
            try:
                factory = make_factory(config, engine, saver)
                graph = compile_smoke_graph(factory)
                await graph.ainvoke(new_run_state(run_id), stage_thread(run_id))
                values = (await graph.aget_state(stage_thread(run_id))).values
                return validate_run_state(dict(values)), sessions(factory)
            finally:
                for thread in threads:
                    await saver.adelete_thread(thread)

    state, ran = run_async(scenario())
    assert state["stage"] == LAST_STAGE
    assert {t["status"] for t in state["tasks"].values()} == {"done"}
    assert ran == EXPECTED_SESSIONS


def test_finished_tasks_are_done_in_the_database(
    config: FactoryConfig, engine: Engine, no_network: None, no_model_calls: None
) -> None:
    """Decision 0102: stage 3 rebuilds the run state from the task rows on a rerun."""
    factory = make_factory(config, engine, InMemorySaver())
    run_id = str(uuid.uuid4())
    state = run_to_end(factory, run_id)
    assert {k: t["status"] for k, t in state["tasks"].items()} == {
        CONVERT: "done",
        AUDIT: "done",
    }
    with Session(engine) as session:
        rows = {t.jira_key: t.status for t in session.scalars(select(TaskRow))}
    assert rows == {CONVERT: TaskStatus.DONE, AUDIT: TaskStatus.DONE}


def test_a_plan_approval_answered_later_resumes_in_the_same_process(
    config: FactoryConfig, engine: Engine, no_network: None, no_model_calls: None
) -> None:
    """FT-01 run 8 (#36): the chain ended ``awaiting_approval``; once the owner passed,
    stage 5 in the same process must ask the gate again, not leave the task waiting
    (decision 0125)."""
    answers: dict[str, OwnerApproval | None] = {"now": None}

    def gate(key: str, plan_round: int) -> OwnerApproval | None:
        return answers["now"] if key == AUDIT else OwnerApproval("pass")

    factory = make_factory(config, engine, InMemorySaver())
    factory.context_extras = lambda task, context, runner: {"plan_approval": gate}  # type: ignore[method-assign]
    state = run_to_end(factory, str(uuid.uuid4()))
    assert state["tasks"][AUDIT]["status"] == "awaiting_approval"
    before = len(sessions(factory))

    answers["now"] = OwnerApproval("pass")
    update = factory.build(state)
    assert update["tasks"][AUDIT]["status"] == "done"
    assert (AUDIT, Role.IMPLEMENTER, "cheap") in sessions(factory)[before:]


def test_stage_5_waits_while_the_active_storys_tests_are_escalated(
    config: FactoryConfig, engine: Engine, no_network: None, no_model_calls: None
) -> None:
    """FT-01 run 8 (d427f319): the active story's stage 4 escalated; stage 5 must not
    start its tasks, which would only stop at the test-lock check (decision 0125)."""
    factory = make_factory(config, engine, InMemorySaver())
    state = run_to_end(factory, str(uuid.uuid4()))
    before = len(sessions(factory))
    waiting = {**state["stories"][STORY], "status": "escalated", "tests_status": "escalated"}
    again: RunState = {
        **state,
        "stories": {**state["stories"], STORY: waiting},
        "tasks": {k: {**t, "status": "pending", "attempts": 0} for k, t in state["tasks"].items()},
    }
    assert factory.build(again) == {"stories": {}, "tasks": {}}
    assert len(sessions(factory)) == before
