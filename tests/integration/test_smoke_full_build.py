"""The smoke pack built in full, stages 0 to 6, with no human input (E3-S7-T2).

Stage 6 is the factory's own node (:func:`make_verify_merge_node`): code review, fix
rounds, then the story's progress file, pull request (dry run), merge gate, merge into
``app_default_branch`` in the app clone, and worktree cleanup (decision 0075). The
high-risk task's plan approval is pre-answered in its dry-run issue file, so the real
:class:`PlanApprovalGate` reads the owner's ``pass`` from it.

Two variants:

- ``test_smoke_pack_builds_and_merges_with_scripted_agents`` always runs: the smoke run's
  scripted :class:`FakeAgentRunner` and test-runner executor, no model, Docker, or
  network call.
- ``test_smoke_pack_builds_with_real_agents`` is opt-in (``FACTORY_TEST_REAL_AGENTS=1``,
  run with ``uv run --env-file .env``): every session is a real model session in the
  builder container through the LLM proxy, every test run a real builder container. It
  stops after :data:`SESSION_CAP` sessions, prints the cost per role and tier from
  ``costs``, and writes them to ``<workspace>/runs/<run>/reports/cost.json``.
"""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import BaseModel
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session, sessionmaker
from test_e2e_smoke import (  # noqa: F401  (pytest fixtures used by name)
    AUDIT,
    CONVERT,
    EXPECTED_SESSIONS,
    SCRIPTS,
    STORY,
    SmokeExecutor,
    SmokeFactory,
    StageGraph,
    done,
    engine,
    no_model_calls,
    no_network,
    smoke_config,
    stage_thread,
)

from factory.agents.runner import AgentRunner, ModelSpec, SessionResult
from factory.checks.limits import BudgetTracker, database_cost_sink
from factory.checks.test_lock import read_test_lock
from factory.config import FactoryConfig, load_config
from factory.db.models import Cost, Escalation, Event, PlanReview, Reviewer, Role
from factory.db.models import Story as StoryRow
from factory.db.models import Task as TaskRow
from factory.escalation.github_issues import plan_approval_issue_path
from factory.escalation.poll import PlanApprovalGate
from factory.graph.builder import build_graph
from factory.graph.nodes import Node, make_verify_merge_node
from factory.graph.state import RunState, Stage, new_run_state, validate_run_state
from factory.jira.plan_loader import Task
from factory.jira.tracker import STORY_MERGED_EVENT, STORY_PR_OPENED_EVENT
from factory.observability.events import EventContext
from factory.records.render import story_progress_path
from factory.release.pr import read_pr

LAST_STAGE: Stage = "verify_merge"
#: Plan rounds whose approval is pre-answered (the critic's revise cap is 3).
APPROVED_ROUNDS = (1, 2, 3)
#: The real-agent run stops after this many sessions (the owner's cap, decision 0075).
SESSION_CAP = 30
REAL = os.environ.get("FACTORY_TEST_REAL_AGENTS") == "1"

FULL_SCRIPTS: dict[tuple[str, Role, int], Any] = {
    **SCRIPTS,
    (STORY, Role.CODE_REVIEWER, 1): done({"findings": []}),
}


def pre_answer_plan_approvals(config: FactoryConfig, run_id: str, task_key: str) -> list[Path]:
    """The owner's ``pass`` on the task's plan-approval issues, written before the run."""
    paths = []
    for plan_round in APPROVED_ROUNDS:
        approval_id = f"{task_key}.plan-{plan_round}"
        path = plan_approval_issue_path(config, run_id, approval_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "format": 1,
            "kind": "plan_approval",
            "id": approval_id,
            "title": f"Plan approval: {task_key} round {plan_round} (pre-answered)",
            "body": "Pre-answered for the smoke build: no human input during the run.",
            "labels": ["factory-plan-approval"],
            "assignees": [config.escalation.owner],
            "state": "closed",
            "created_at": "2026-11-18T00:00:00+00:00",
            "spec": {},
            "comments": [],
            "answer": {"author": config.escalation.owner, "body": "pass"},
        }
        path.write_bytes((json.dumps(data, indent=2) + "\n").encode("utf-8"))
        paths.append(path)
    return paths


@dataclass
class FullBuildFactory(SmokeFactory):
    """The smoke factory with stage 6 and the real plan-approval gate."""

    gates: dict[str, PlanApprovalGate] = field(default_factory=dict)

    def nodes(self) -> Mapping[Stage, Node]:
        out = dict(super().nodes())

        def verify_merge(state: RunState) -> Any:
            return {**self.verify_merge(state), "stage": "verify_merge"}

        verify_merge.__name__ = "verify_merge"
        out["verify_merge"] = cast(Node, verify_merge)
        return out

    def verify_merge(self, state: RunState) -> dict[str, Any]:
        node = make_verify_merge_node(
            self.config,
            self.session_factory,
            self.make_runner,
            index=self.index,
            on_cost=database_cost_sink(self.session_factory, uuid.UUID(state["run_id"])),
            executor=self.executor,
            tracing=self.tracing,
        )
        return dict(node(state))

    def context_extras(self, task: Task, context: EventContext, runner: Any) -> dict[str, Any]:
        run_id = str(context.run_id)
        gate = self.gates.get(run_id)
        if gate is None:
            # Every task of the run, not only this story's: the gate is kept per run, and
            # a later story's high-risk task needs its ID too (FT-01 run 8: KeyError on
            # TLDR-29, whose story came after TLDR-10's; decision 0129).
            with self.session_factory() as session:
                ids = {
                    row.jira_key: row.id
                    for row in session.scalars(
                        select(TaskRow)
                        .join(StoryRow, TaskRow.story_id == StoryRow.id)
                        .where(StoryRow.run_id == context.run_id)
                    )
                }
            gate = PlanApprovalGate(self.config, self.session_factory, run_id, ids)
            self.gates[run_id] = gate
        return {
            **super().context_extras(task, context, runner),
            "plan_approval": gate,
            "request_plan_approval": gate.request,
        }


def compile_full_graph(factory: SmokeFactory) -> StageGraph:
    return build_graph(factory.nodes()).compile(
        checkpointer=factory.checkpointer, interrupt_after=[LAST_STAGE]
    )


def build_all(factory: FullBuildFactory, run_id: str) -> RunState:
    graph = compile_full_graph(factory)
    with factory.run_span(run_id):
        graph.invoke(new_run_state(run_id), stage_thread(run_id))
    return validate_run_state(dict(graph.get_state(stage_thread(run_id)).values))


def git(cwd: Path, *args: str) -> str:
    import subprocess

    out = subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)
    return out.stdout.decode("utf-8").strip()


def cost_report(engine: Engine) -> dict[str, Any]:
    """USD and sessions per role and per tier, from ``costs``."""
    with Session(engine) as session:
        rows = list(session.scalars(select(Cost)))
    by_role: dict[str, dict[str, float]] = {}
    by_tier: dict[str, dict[str, float]] = {}
    for row in rows:
        for bucket, key in ((by_role, row.role.value), (by_tier, row.tier)):
            entry = bucket.setdefault(key, {"usd": 0.0, "sessions": 0})
            entry["usd"] += float(row.cost_usd)
            entry["sessions"] += 1
    return {
        "total_usd": sum(float(r.cost_usd) for r in rows),
        "sessions": len(rows),
        "by_role": by_role,
        "by_tier": by_tier,
        "methods": sorted({r.cost_method.value for r in rows}),
        "tokens": {
            "input": sum(r.input_tokens for r in rows),
            "output": sum(r.output_tokens for r in rows),
        },
    }


def assert_merged(factory: FullBuildFactory, engine: Engine, state: RunState, run_id: str) -> None:
    """The story is done, merged into ``main`` with its progress file, worktree removed."""
    config = factory.config
    story = state["stories"][STORY]
    assert story["status"] == "done", story
    assert story["review_status"] == "clean"
    assert {k: t["status"] for k, t in state["tasks"].items()} == {CONVERT: "done", AUDIT: "done"}
    pr = read_pr(config, run_id, STORY)
    assert pr is not None and pr["merged"] is True
    assert story["pr_url"] == f"runs/{run_id}/github/prs/{STORY}.json"
    assert pr["gate"]["ok"] is True and pr["gate"]["traceability"]["ok"] is True
    app = config.app_dir()
    tree = git(app, "ls-tree", "-r", "--name-only", "main").splitlines()
    # The locked test files, whatever the test writer named them (real agents pick names).
    lock = read_test_lock(config, run_id, STORY)
    assert lock is not None and lock.files
    for path in (*lock.files, story_progress_path(STORY), "plan/plan.md"):
        assert path in tree, path
    assert git(app, "rev-parse", "main") == pr["merge_commit"]
    assert not (config.worktrees_dir(run_id) / STORY).exists()
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(Escalation)) == 0
        kinds = list(session.scalars(select(Event.kind)))
        owner = list(
            session.scalars(select(PlanReview).where(PlanReview.reviewer == Reviewer.OWNER))
        )
    assert kinds.count(STORY_PR_OPENED_EVENT) == 1 and kinds.count(STORY_MERGED_EVENT) == 1
    # The high-risk task's approval came from its pre-answered issue file, not a script.
    assert factory.approvals == []
    assert [r.verdict.value for r in owner] == ["pass"]


# --- scripted agents ---------------------------------------------------------------------


def test_smoke_pack_builds_and_merges_with_scripted_agents(
    tmp_path: Path, engine: Engine, no_network: None, no_model_calls: None
) -> None:
    config = smoke_config(tmp_path)
    factory = FullBuildFactory(
        config=config,
        session_factory=sessionmaker(engine),
        executor=SmokeExecutor(),
        checkpointer=InMemorySaver(),
        scripts=FULL_SCRIPTS,
    )
    run_id = str(uuid.uuid4())
    pre_answer_plan_approvals(config, run_id, AUDIT)
    state = build_all(factory, run_id)

    assert state["stage"] == LAST_STAGE
    assert_merged(factory, engine, state, run_id)
    calls = [(c.task_id, c.role, c.model.tier) for r in factory.runners for c in r.calls]
    assert calls == [*EXPECTED_SESSIONS, (STORY, Role.CODE_REVIEWER, "moderate")]
    progress = git(config.app_dir(), "show", f"main:{story_progress_path(STORY)}")
    assert "## Task SMOKE-3" in progress and "### implementer attempt 1: done" in progress
    # The merge gate ran each task's tests on the merged head.
    logs = sorted(p.name for p in (config.logs_dir(run_id) / STORY).glob("*.merge-*.log"))
    assert [name.split(".")[0] for name in logs] == [CONVERT, AUDIT]


# --- real agents (opt-in) ----------------------------------------------------------------


class SessionCapError(RuntimeError):
    """The real-agent run reached its session cap."""


@dataclass
class CappedRunner:
    """Counts sessions across every runner of the run and stops at :data:`SESSION_CAP`."""

    inner: AgentRunner
    count: list[int]

    def run_session(
        self,
        role: Role,
        context_bundle_path: Path,
        task_id: str,
        model: ModelSpec,
        output_schema: type[BaseModel] | None,
    ) -> SessionResult:
        if self.count[0] >= SESSION_CAP:
            raise SessionCapError(
                f"session cap {SESSION_CAP} reached before {task_id} {role.value}"
            )
        self.count[0] += 1
        print(f"session {self.count[0]}: {task_id} {role.value} ({model.tier})", flush=True)
        result = self.inner.run_session(role, context_bundle_path, task_id, model, output_schema)
        print(
            f"  -> {result.status.value} {result.stop_reason or ''} cost={result.cost_usd}",
            flush=True,
        )
        return result


@dataclass
class RealAgentFactory(FullBuildFactory):
    sessions: list[int] = field(default_factory=lambda: [0])

    def make_runner(self, key: str, worktree: Path) -> Any:
        from factory.agents.container_executor import BuilderContainerExecutor, story_policy_for
        from factory.agents.openhands_runner import OpenHandsAgentRunner
        from factory.agents.proxy_keys import ProxyAdminClient
        from factory.graph.worktree import snapshot_pack
        from factory.observability.events import database_event_sink

        run_id = worktree.parent.name
        run_uuid = uuid.UUID(run_id)
        executor = BuilderContainerExecutor(
            self.config,
            run_id=run_id,
            story_key=key,
            worktree=worktree,
            pack_snapshot=snapshot_pack(self.config.pack_path, self.config),
            policy_for=story_policy_for(self.config, run_id=run_id, story_key=key),
            timeout_seconds=900,
        )
        proxy = ProxyAdminClient(self.config.env.llm_proxy_url, self.config.env.llm_proxy_admin_key)
        runner = OpenHandsAgentRunner(
            self.config,
            run_id,
            proxy,
            executor,
            BudgetTracker(self.session_factory, run_uuid, self.config.limits),
            on_event=database_event_sink(self.session_factory, EventContext(run_uuid, None)),
            timeout_seconds=900,
        )
        return CappedRunner(runner, self.sessions)


@pytest.mark.skipif(not REAL, reason="set FACTORY_TEST_REAL_AGENTS=1 (real model calls, spend)")
def test_smoke_pack_builds_with_real_agents(tmp_path: Path, engine: Engine) -> None:
    from factory.rpi.test_runner import DockerExecutor

    smoke_config(tmp_path)  # writes factory.yaml and the local app repo
    config = load_config(tmp_path / "factory.yaml", environ=dict(os.environ))
    factory = RealAgentFactory(
        config=config,
        session_factory=sessionmaker(engine),
        executor=cast(SmokeExecutor, DockerExecutor()),
        checkpointer=InMemorySaver(),
    )
    run_id = str(uuid.uuid4())
    pre_answer_plan_approvals(config, run_id, AUDIT)
    print(f"run {run_id}; workspace {config.workspace_root}", flush=True)
    error: BaseException | None = None
    state: RunState | None = None
    try:
        state = build_all(factory, run_id)
    except BaseException as exc:  # report the spend whatever happened
        error = exc
    report = {"run_id": run_id, "error": repr(error) if error else None, **cost_report(engine)}
    if state is not None:
        report["stories"] = {k: s["status"] for k, s in state["stories"].items()}
        report["tasks"] = {k: t["status"] for k, t in state["tasks"].items()}
    out = config.runs_dir(run_id) / "reports" / "cost.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes((json.dumps(report, indent=2) + "\n").encode("utf-8"))
    print(json.dumps(report, indent=2), flush=True)
    if error is not None:
        raise error
    assert state is not None
    assert_merged(factory, engine, state, run_id)
