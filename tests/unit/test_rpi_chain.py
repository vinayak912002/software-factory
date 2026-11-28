"""Unit tests for the RPI chain of one task (brief §7.15; decision 0034).

Agents are :class:`FakeAgentRunner` scripts and the test runner's containers are a
:class:`ScriptedExecutor`, so no model or Docker call is made. Each test runs the real
LangGraph graph from ``compile_rpi_graph``.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import Any

import pytest
import yaml
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import BaseModel, ValidationError
from sqlalchemy import Engine, create_engine, event, select
from sqlalchemy.orm import Session, sessionmaker

from factory.agents.fake_runner import FakeAgentRunner, FakeSession
from factory.agents.runner import ModelSpec, SessionResult
from factory.config import FactoryConfig, load_config
from factory.db import metadata
from factory.db.models import PlanReview, Risk, Role, SessionStatus, StopCode
from factory.db.models import Run as RunRow
from factory.db.models import Story as StoryRow
from factory.db.models import Task as TaskRow
from factory.escalation.questions import Question, questions_dir, write_question_file
from factory.escalation.stop_codes import StopSignal
from factory.graph.builder import RPI_ROUTES, compile_rpi_graph, next_rpi_step
from factory.jira.plan_loader import ChecklistItem, Task, TestId
from factory.rpi.nodes import (
    RPI_STEPS,
    OwnerApproval,
    RpiContext,
    RpiState,
    VerdictRecord,
    check_plan_structure,
    check_research_note,
    is_high_risk,
    make_rpi_nodes,
    new_rpi_state,
    signal_from_json,
    signal_to_json,
    validate_rpi_state,
)
from factory.rpi.reviews import database_verdict_sink
from factory.rpi.schemas import CritiqueVerdict, ImplementationPlan, ResearchNote
from factory.rpi.test_runner import ContainerCommand, ContainerOutput
from factory.spec import SpecIndex, build_spec_index

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = REPO_ROOT / "factory.yaml.example"
ENV = {
    "LLM_PROXY_URL": "http://localhost:4000",
    "LLM_PROXY_ADMIN_KEY": "admin-key",
    "DATABASE_URL": "postgresql+psycopg://factory:factory@localhost:5432/factory",
}
RUN = "run-1"
STORY = "PROJ-2"
KEY = "PROJ-3"

RULES = """# 02 Business Rules

**BR-01** Pages are cached for 7 days.

**BR-02** The cache lives under the user's cache directory.
"""

CRITERIA = """# 03 Acceptance Criteria

| ID | Criterion | Rules |
|---|---|---|
| AC-001 | A page cached 8 days ago is downloaded again. | BR-01 |
| AC-002 | The cache is created under the cache directory. | BR-02 |
"""

DESIGN = """# 06 Technical Design

## Expiry

Expiry follows BR-01 exactly. See `src/cache.rs`.

## Code structure

All code lives under `src/`.
"""

POLICY = """# 10 Autonomy Policy

## Rules

1. Never commit secrets.
"""

RUNNER_CONFIG: dict[str, Any] = {
    "test_command": "test {name}",
    "checks": {"lint": "lint", "typecheck": "typecheck", "build": "build"},
}

NOTE: dict[str, Any] = {
    "ids": ["AC-001", "BR-01"],
    "sections": [{"file": "06-technical-design.md", "heading": "Expiry"}],
    "code_files": ["src/cache.rs"],
    "interfaces": ["Cache::get"],
    "risks": [],
    "questions": [],
}
PLAN: dict[str, Any] = {
    "steps": [
        {
            "description": "Expire pages older than 7 days",
            "files": ["src/cache.rs"],
            "test_ids": ["@AC-001"],
            "cited_ids": ["AC-001", "BR-01"],
        }
    ],
    "files": ["src/cache.rs"],
    "interfaces": ["Cache::get"],
    "test_ids": ["@AC-001"],
}
BAD_PLAN: dict[str, Any] = {**PLAN, "files": ["src/cache.rs", "src/other.rs"]}
PASS: dict[str, Any] = {"verdict": "pass", "findings": []}
REVISE: dict[str, Any] = {
    "verdict": "revise",
    "findings": [{"cites": "BR-01", "text": "Use 7 days, not 8."}],
}


def block(code: StopCode) -> dict[str, Any]:
    return {"verdict": "block", "findings": [], "reason": "a person must decide", "stop_code": code}


def done(output: dict[str, Any] | None = None) -> SessionResult:
    return SessionResult(status=SessionStatus.DONE, model="fake-model", structured_output=output)


FAILED = SessionResult(status=SessionStatus.FAILED, model="fake-model")
IMPLEMENTED = FakeSession(done(), edits={"src/cache.rs": "// expiry\n"})


def make_task(risk: str = "low") -> Task:
    return Task(
        key=KEY,
        id="10003",
        summary="Expire cached pages",
        story_key=STORY,
        layer="domain",
        risk=risk,
        files=("src/cache.rs",),
        ac_ids=("AC-001",),
        br_ids=("BR-01",),
        test_ids=(TestId("AC-001"),),
        depends_on=(),
        checklist=(ChecklistItem("Add an expiry check"),),
    )


# --- fixtures ------------------------------------------------------------------------


@pytest.fixture
def pack(tmp_path: Path) -> Path:
    build = tmp_path / "pack" / "build-input"
    build.mkdir(parents=True)
    for name, text in {
        "02-business-rules.md": RULES,
        "03-acceptance-criteria.md": CRITERIA,
        "06-technical-design.md": DESIGN,
        "10-autonomy-policy.md": POLICY,
    }.items():
        (build / name).write_text(text, encoding="utf-8")
    return tmp_path / "pack"


def make_config(tmp_path: Path, pack: Path, **extra: Any) -> FactoryConfig:
    data = yaml.safe_load(TEMPLATE.read_text(encoding="utf-8"))
    data["workspace_root"] = str(tmp_path / "ws")
    data["pack_path"] = str(pack)
    data["test_runner"] = RUNNER_CONFIG
    data["bundles"] = {
        "design_docs": ["06-technical-design.md"],
        "engineering_rules": ["10-autonomy-policy.md#Rules"],
    }
    data.update(extra)
    path = tmp_path / "factory.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return load_config(path, environ=ENV)


@pytest.fixture
def config(tmp_path: Path, pack: Path) -> FactoryConfig:
    return make_config(tmp_path, pack)


@pytest.fixture
def index(pack: Path) -> SpecIndex:
    return build_spec_index(pack)


@pytest.fixture
def dirs(config: FactoryConfig) -> tuple[Path, Path]:
    worktree = config.worktrees_dir(RUN) / STORY
    (worktree / "src").mkdir(parents=True)
    (worktree / "src" / "cache.rs").write_text("// cache\n", encoding="utf-8")
    snapshot = config.workspace_root / "pack" / ("a" * 64)
    (snapshot / "build-input").mkdir(parents=True)
    return worktree, snapshot


class ScriptedExecutor:
    """Answers test-runner containers. ``outcomes[i]`` decides test run ``i``.

    Run 0 is the baseline. ``"pass"`` passes every command; any other value fails the
    test command with that value as its output, so equal values give equal fingerprints.
    A value of ``"crash"`` raises once, as if the orchestrator died mid-run.
    """

    def __init__(self, outcomes: list[str]) -> None:
        self.outcomes = outcomes
        self.commands: list[ContainerCommand] = []
        self.run_index = -1
        self.crashed = False

    def run(self, command: ContainerCommand) -> ContainerOutput:
        self.commands.append(command)
        if command.script == "lint":
            self.run_index += 1
        outcome = self.outcomes[self.run_index]
        if outcome == "crash" and not self.crashed:
            self.crashed = True
            self.run_index -= 1
            raise RuntimeError("orchestrator killed")
        if not command.script.startswith("test ") or outcome in ("pass", "crash"):
            return ContainerOutput(0, "ok\n")
        return ContainerOutput(1, f"test failed: {outcome}\n")

    @property
    def runs(self) -> int:
        return self.run_index + 1


Scripts = Mapping[tuple[str, Role, int], SessionResult | FakeSession]


def scripts(
    research: list[SessionResult] | None = None,
    plans: list[SessionResult] | None = None,
    verdicts: list[SessionResult] | None = None,
    implements: int = 1,
) -> dict[tuple[str, Role, int], SessionResult | FakeSession]:
    out: dict[tuple[str, Role, int], SessionResult | FakeSession] = {}
    for role, results in (
        (Role.RESEARCHER, research or [done(NOTE)]),
        (Role.PLANNER, plans or [done(PLAN)]),
        (Role.CRITIC, verdicts or [done(PASS)]),
    ):
        for n, result in enumerate(results, 1):
            out[(KEY, role, n)] = result
    for n in range(1, implements + 1):
        out[(KEY, Role.IMPLEMENTER, n)] = IMPLEMENTED
    return out


class Harness:
    """One task's chain: the fake runner, the executor, and recorded verdicts."""

    def __init__(
        self,
        config: FactoryConfig,
        index: SpecIndex,
        dirs: tuple[Path, Path],
        script: Scripts,
        outcomes: list[str],
        *,
        task: Task | None = None,
        approval: Callable[[str, int], OwnerApproval | None] | None = None,
        before_session: Callable[[Role, int], None] | None = None,
    ) -> None:
        self.config = config
        self.worktree, self.snapshot = dirs
        self.fake = FakeAgentRunner(script, workdir=self.worktree)
        self.executor = ScriptedExecutor(outcomes)
        self.verdicts: list[VerdictRecord] = []
        self.events: list[tuple[str, str, dict[str, Any]]] = []
        self.before_session = before_session
        self.ctx = RpiContext(
            config=config,
            index=index,
            task=task or make_task(),
            runner=self,
            worktree=self.worktree,
            pack_snapshot=self.snapshot,
            executor=self.executor,
            plan_approval=approval,
            on_event=lambda kind, message, data: self.events.append((kind, message, data)),
            on_verdict=self.verdicts.append,
        )
        self.graph = compile_rpi_graph(make_rpi_nodes(self.ctx), checkpointer=InMemorySaver())
        self.thread: RunnableConfig = {
            "configurable": {"thread_id": str(uuid.uuid4())},
            "recursion_limit": 200,
        }

    def run_session(
        self,
        role: Role,
        context_bundle_path: Path,
        task_id: str,
        model: ModelSpec,
        output_schema: type[BaseModel] | None,
    ) -> SessionResult:
        if self.before_session is not None:
            attempt = sum(1 for c in self.fake.calls if c.role == role) + 1
            self.before_session(role, attempt)
        return self.fake.run_session(role, context_bundle_path, task_id, model, output_schema)

    def start(self) -> RpiState:
        result = self.graph.invoke(new_rpi_state(RUN, STORY, KEY), self.thread)
        return validate_rpi_state(result)

    def resume(self) -> RpiState:
        return validate_rpi_state(self.graph.invoke(None, self.thread))

    def roles(self) -> list[Role]:
        return [c.role for c in self.fake.calls]

    def tiers(self, role: Role) -> list[str]:
        return [c.model.tier for c in self.fake.calls if c.role == role]

    def rpi(self, name: str) -> Path:
        return self.config.rpi_dir(RUN, STORY, KEY) / name

    def bundle(self, step: str) -> dict[str, Any]:
        path = self.config.bundles_dir(RUN, STORY) / f"{KEY}.{step}.json"
        data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        return data


R, P, C, IM = Role.RESEARCHER, Role.PLANNER, Role.CRITIC, Role.IMPLEMENTER


# --- verdict paths --------------------------------------------------------------------


def test_pass_runs_baseline_research_plan_critique_implement_tests(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path]
) -> None:
    h = Harness(config, index, dirs, scripts(), ["baseline", "pass"])
    final = h.start()

    assert final["status"] == "done"
    assert final["step"] == "test_run"
    assert h.roles() == [R, P, C, IM]
    assert h.executor.runs == 2  # baseline, then attempt 1
    assert h.fake.unused_scripts() == []
    # Each role on its factory.yaml tier (§7.16).
    assert [c.model.tier for c in h.fake.calls] == ["moderate", "moderate", "strong", "cheap"]
    # Every note, plan, verdict, and test result is saved under rpi_dir (§7.15).
    for name in (
        "research-1.json",
        "plan-1.json",
        "critique-1.json",
        "implement-1.json",
        "tests-baseline.json",
        "tests-attempt-1.json",
    ):
        assert h.rpi(name).is_file(), name
    saved = json.loads(h.rpi("critique-1.json").read_text(encoding="utf-8"))
    assert saved["result"]["structured_output"]["verdict"] == "pass"
    assert saved["bundle"] == f"runs/{RUN}/bundles/{STORY}/{KEY}.critique.json"
    assert (h.worktree / "src" / "cache.rs").read_text(encoding="utf-8") == "// expiry\n"
    # The baseline log reached the research bundle; the latest log is attempt 1.
    assert h.bundle("research")["test_log"]["path"] == f"runs/{RUN}/logs/{STORY}/{KEY}.baseline.log"
    assert final["latest_log"] == f"runs/{RUN}/logs/{STORY}/{KEY}.attempt-1.log"
    # First tries carry no revision material.
    assert "revision" not in h.bundle("plan")
    assert "previous_note_problems" not in h.bundle("research")
    assert h.verdicts == [VerdictRecord(KEY, 1, "pass", [], None, None)]
    # State holds only plain JSON: counters, statuses, and relative paths.
    assert final["approved_plan"] == f"runs/{RUN}/rpi/{STORY}/{KEY}/plan-1.json"
    json.dumps(final)


def test_test_containers_mount_worktree_and_pack_snapshot(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path]
) -> None:
    h = Harness(config, index, dirs, scripts(), ["baseline", "pass"])
    h.start()
    assert len(h.executor.commands) == 8  # 3 checks + 1 test ID, twice
    for command in h.executor.commands:
        mounts = {(m.source, m.target, m.read_only) for m in command.mounts}
        assert mounts == {(h.worktree, "/workspace", False), (h.snapshot, "/pack", True)}
    assert [c.script for c in h.executor.commands[:4]] == [
        "lint",
        "typecheck",
        "build",
        "test ac_001__",
    ]


def test_revise_returns_to_plan_with_the_findings(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path]
) -> None:
    script = scripts(plans=[done(PLAN), done(PLAN)], verdicts=[done(REVISE), done(PASS)])
    h = Harness(config, index, dirs, script, ["baseline", "pass"])
    final = h.start()

    assert final["status"] == "done"
    assert h.roles() == [R, P, C, P, C, IM]
    revision = h.bundle("plan")["revision"]
    assert revision["findings"] == REVISE["findings"]
    assert revision["previous_plan"] == PLAN
    assert [(v.round, v.verdict) for v in h.verdicts] == [(1, "revise"), (2, "pass")]
    assert final["revise_count"] == 1
    # The implementer follows the plan that passed: the second one.
    assert final["approved_plan"] == f"runs/{RUN}/rpi/{STORY}/{KEY}/plan-2.json"


def test_third_revise_escalates_with_retry_limit(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path]
) -> None:
    script = scripts(plans=[done(PLAN)] * 3, verdicts=[done(REVISE)] * 3, implements=0)
    h = Harness(config, index, dirs, script, ["baseline"])
    final = h.start()

    assert final["status"] == "escalated"
    assert final["stop_code"] == "STUCK-RETRY-LIMIT"
    assert final["revise_count"] == 3
    assert h.roles() == [R, P, C, P, C, P, C]
    assert IM not in h.roles()


@pytest.mark.parametrize(
    "code",
    [StopCode.MISSING_INFO, StopCode.CONFLICT, StopCode.POLICY, StopCode.SAFETY],
)
def test_block_escalates_with_the_critics_stop_code(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path], code: StopCode
) -> None:
    script = scripts(verdicts=[done(block(code))], implements=0)
    h = Harness(config, index, dirs, script, ["baseline"])
    final = h.start()

    assert final["status"] == "escalated"
    assert final["stop_code"] == code.value
    assert final["stop_reason"] == "a person must decide"
    assert h.roles() == [R, P, C]
    assert h.verdicts[0].stop_code == code


def test_structurally_invalid_plan_is_a_revise_without_the_critic(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path]
) -> None:
    script = scripts(plans=[done(BAD_PLAN), done(PLAN)])
    h = Harness(config, index, dirs, script, ["baseline", "pass"])
    final = h.start()

    assert final["status"] == "done"
    assert h.roles() == [R, P, P, C, IM]
    findings = h.bundle("plan")["revision"]["findings"]
    assert findings == [
        {"cites": "plan-structure", "text": "plan file src/other.rs is not one of the task's files"}
    ]
    assert final["revise_count"] == 1
    assert [v.round for v in h.verdicts] == [2]  # the bad plan never got a verdict


def test_three_invalid_plans_escalate_without_calling_the_critic(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path]
) -> None:
    script = scripts(plans=[done(BAD_PLAN)] * 3, verdicts=[], implements=0)
    script.pop((KEY, C, 1))
    h = Harness(config, index, dirs, script, ["baseline"])
    final = h.start()

    assert final["stop_code"] == "STUCK-RETRY-LIMIT"
    assert h.roles() == [R, P, P, P]


def test_plan_structure_rules(index: SpecIndex) -> None:
    task = make_task()
    assert check_plan_structure(ImplementationPlan.model_validate(PLAN), task, index) == []
    step = {
        "description": "x",
        "files": ["src/fetch.rs"],
        "test_ids": ["@AC-002"],
        "cited_ids": ["AC-002", "BR-99"],
    }
    bad = ImplementationPlan.model_validate(
        {"steps": [step], "files": ["src/cache.rs"], "test_ids": ["@AC-001", "@AC-001:api"]}
    )
    assert check_plan_structure(bad, task, index) == [
        "plan test ID @AC-001:api is not one of the task's test IDs",
        "step 1: file src/fetch.rs is not in the plan's files",
        "step 1: test ID @AC-002 is not in the plan's test IDs",
        "step 1: cited ID BR-99 is not in the spec index",
    ]  # AC-002 is outside the task but resolves, so it may be cited


# --- risk and the owner's approval -----------------------------------------------------


def test_high_risk_task_waits_for_the_owner_after_pass(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path]
) -> None:
    h = Harness(config, index, dirs, scripts(implements=0), ["baseline"], task=make_task("high"))
    final = h.start()

    assert final["status"] == "awaiting_approval"
    assert final["step"] == "await_plan_approval"
    assert final["approved_plan"] is None
    assert h.roles() == [R, P, C]
    # The end event names the plan round, so Jira's Blocked comment can link its issue.
    [end] = [d for kind, _m, d in h.events if kind == "rpi_task_awaiting_approval"]
    assert end["plan_round"] == final["plan_round"] == 1


def test_high_risk_path_needs_approval_and_owner_pass_continues(
    tmp_path: Path, pack: Path, index: SpecIndex, dirs: tuple[Path, Path]
) -> None:
    config = make_config(tmp_path, pack, critique={"high_risk_paths": ["src/*.rs"]})
    asked: list[tuple[str, int]] = []

    def approval(task_key: str, plan_round: int) -> OwnerApproval:
        asked.append((task_key, plan_round))
        return OwnerApproval("pass")

    h = Harness(config, index, dirs, scripts(), ["baseline", "pass"], approval=approval)
    final = h.start()

    assert final["status"] == "done"
    assert final["high_risk"] is True
    assert asked == [(KEY, 1)]
    assert h.roles() == [R, P, C, IM]


def test_owner_revise_returns_to_plan_with_feedback(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path]
) -> None:
    answers = {1: OwnerApproval("revise", "Keep the old cache format."), 2: OwnerApproval("pass")}
    script = scripts(plans=[done(PLAN)] * 2, verdicts=[done(PASS)] * 2)
    h = Harness(
        config,
        index,
        dirs,
        script,
        ["baseline", "pass"],
        task=make_task("high"),
        approval=lambda _key, plan_round: answers[plan_round],
    )
    final = h.start()

    assert final["status"] == "done"
    assert h.roles() == [R, P, C, P, C, IM]
    assert h.bundle("plan")["revision"]["findings"] == [
        {"cites": "owner", "text": "Keep the old cache format."}
    ]
    assert final["revise_count"] == 0  # the owner's revise is not a critic revise


def test_risk_rules(config: FactoryConfig, tmp_path: Path, pack: Path) -> None:
    plan = ImplementationPlan.model_validate(PLAN)
    assert not is_high_risk(make_task("medium"), plan, config)
    assert is_high_risk(make_task("high"), plan, config)
    risky = make_config(tmp_path, pack, critique={"high_risk_paths": ["src/*/x.rs", "src/c*.rs"]})
    assert is_high_risk(make_task("low"), plan, risky)


# --- the retry ladder -------------------------------------------------------------------


def test_first_failure_implements_again_with_the_log(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path]
) -> None:
    h = Harness(config, index, dirs, scripts(implements=2), ["baseline", "A", "pass"])
    final = h.start()

    assert final["status"] == "done"
    assert h.roles() == [R, P, C, IM, IM]
    assert h.tiers(IM) == ["cheap", "cheap"]
    log = h.bundle("implement")["test_log"]
    assert log["path"] == f"runs/{RUN}/logs/{STORY}/{KEY}.attempt-1.log"
    assert "test failed: A" in log["text"]


def test_same_fingerprint_again_replans_then_implements_on_the_replan_tier(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path]
) -> None:
    script = scripts(plans=[done(PLAN)] * 2, verdicts=[done(PASS)] * 2, implements=3)
    h = Harness(config, index, dirs, script, ["baseline", "A", "A", "pass"])
    final = h.start()

    assert final["status"] == "done"
    assert h.roles() == [R, P, C, IM, IM, P, C, IM]
    assert h.tiers(IM) == ["cheap", "cheap", "moderate"]  # implementer_replan_tier
    assert final["plan_cycle"] == 2
    assert final["replan"] is True
    revision = h.bundle("plan")["revision"]
    assert revision["previous_plan"] == PLAN
    assert revision["findings"][0]["cites"] == "test-run"
    assert h.bundle("plan")["test_log"]["path"].endswith(f"{KEY}.attempt-2.log")


def test_third_match_escalates_with_retry_limit(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path]
) -> None:
    script = scripts(plans=[done(PLAN)] * 2, verdicts=[done(PASS)] * 2, implements=3)
    h = Harness(config, index, dirs, script, ["baseline", "A", "A", "A"])
    final = h.start()

    assert final["status"] == "escalated"
    assert final["stop_code"] == "STUCK-RETRY-LIMIT"
    assert final["test_runs"] == 3
    assert h.roles() == [R, P, C, IM, IM, P, C, IM]
    assert list(final["fingerprint_counts"].values()) == [3]


def test_different_fingerprints_each_start_at_the_first_rung(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path]
) -> None:
    h = Harness(config, index, dirs, scripts(implements=3), ["baseline", "A", "B", "pass"])
    final = h.start()

    assert final["status"] == "done"
    assert h.roles() == [R, P, C, IM, IM, IM]
    assert sorted(final["fingerprint_counts"].values()) == [1, 1]


def test_baseline_failures_do_not_count_toward_the_ladder(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path]
) -> None:
    h = Harness(config, index, dirs, scripts(implements=2), ["A", "A", "pass"])
    final = h.start()
    assert final["status"] == "done"
    assert h.roles() == [R, P, C, IM, IM]  # attempt 1 is the first match, not the second


# --- research checks, failed sessions, questions --------------------------------------


def test_invalid_research_note_runs_research_again_with_the_problems(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path]
) -> None:
    bad = {**NOTE, "ids": ["AC-001", "AC-404"]}
    h = Harness(
        config, index, dirs, scripts(research=[done(bad), done(NOTE)]), ["baseline", "pass"]
    )
    final = h.start()

    assert final["status"] == "done"
    assert h.roles() == [R, R, P, C, IM]
    assert final["research_note"] == f"runs/{RUN}/rpi/{STORY}/{KEY}/research-2.json"
    # The second researcher's bundle listed what the first note got wrong.
    first_try = json.loads(h.rpi("research-2.json").read_text(encoding="utf-8"))
    assert first_try["bundle"] == f"runs/{RUN}/bundles/{STORY}/{KEY}.research.json"
    assert h.bundle("research")["previous_note_problems"] == ["ID AC-404 is not in the spec index"]


def test_research_note_rules(index: SpecIndex, dirs: tuple[Path, Path]) -> None:
    worktree = dirs[0]
    (worktree / "README.md").write_text("x", encoding="utf-8")
    task = make_task()
    good = ResearchNote.model_validate({**NOTE, "code_files": ["src/cache.rs", "README.md"]})
    assert check_research_note(good, index, task, worktree) == []
    bad = ResearchNote.model_validate(
        {
            "ids": ["BR-77"],
            "sections": [{"file": "06-technical-design.md", "heading": "Nope"}],
            "code_files": ["src/missing.rs", "../outside.rs", "C:/x.rs"],
        }
    )
    assert check_research_note(bad, index, task, worktree) == [
        "ID BR-77 is not in the spec index",
        "section 06-technical-design.md#Nope is not in the spec index",
        "code file src/missing.rs does not exist and is not one of the task's files",
        "code file '../outside.rs' is not a relative path inside the worktree",
        "code file 'C:/x.rs' is not a relative path inside the worktree",
    ]


def test_three_invalid_research_notes_escalate(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path]
) -> None:
    bad = done({**NOTE, "code_files": ["src/missing.rs"]})
    h = Harness(config, index, dirs, scripts(research=[bad] * 3), ["baseline"])
    final = h.start()
    assert final["stop_code"] == "STUCK-RETRY-LIMIT"
    assert h.roles() == [R, R, R]


@pytest.mark.parametrize("role", [R, P, C, IM])
def test_failed_session_is_retried_in_a_fresh_session(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path], role: Role
) -> None:
    script = scripts()
    first = script[(KEY, role, 1)]
    script[(KEY, role, 1)] = FAILED
    script[(KEY, role, 2)] = first
    h = Harness(config, index, dirs, script, ["baseline", "pass"])
    final = h.start()

    assert final["status"] == "done"
    assert h.roles().count(role) == 2
    assert final["step_tries"] == 0


def test_failed_sessions_escalate_at_the_limit(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path]
) -> None:
    script = scripts(plans=[FAILED] * 3)
    h = Harness(config, index, dirs, script, ["baseline"])
    final = h.start()
    assert final["stop_code"] == "STUCK-RETRY-LIMIT"
    assert final["stop_reason"] == "plan failed 3 times; last: session ended failed"
    assert h.roles() == [R, P, P, P]


def test_question_pauses_the_task_with_its_code(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path]
) -> None:
    raised: list[uuid.UUID] = []

    def ask(role: Role, attempt: int) -> None:
        if role == P:
            folder = questions_dir(config.rpi_dir(RUN, STORY, KEY))
            question = Question(StopCode.CONFLICT, ("BR-01", "AC-001"), "7 or 8 days?", ("7", "8"))
            raised.append(write_question_file(folder, question).escalation_id)

    stopped = SessionResult(status=SessionStatus.STOPPED, model="fake-model")
    h = Harness(config, index, dirs, scripts(plans=[stopped]), ["baseline"], before_session=ask)
    final = h.start()

    assert final["status"] == "escalated"
    assert final["stop_code"] == "STUCK-CONFLICT"
    assert final["question_id"] == str(raised[0])
    assert h.roles() == [R, P]


def test_replayed_session_stops_at_its_question_after_the_answer(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path]
) -> None:
    """Decision 0112: a replay from the saved sessions stops where the first run did."""
    raised: list[uuid.UUID] = []

    def ask(role: Role, attempt: int) -> None:
        if role == P and not raised:
            folder = questions_dir(config.rpi_dir(RUN, STORY, KEY))
            question = Question(StopCode.CONFLICT, ("BR-01", "AC-001"), "7 or 8 days?", ("7", "8"))
            raised.append(write_question_file(folder, question).escalation_id)

    h = Harness(config, index, dirs, scripts(), ["baseline", "pass"], before_session=ask)
    first = h.start()
    assert first["question_id"] == str(raised[0])
    assert h.rpi("plan-1.checks.json").is_file()
    calls = len(h.fake.calls)

    # The owner answers; the chain is replayed from its saved sessions on a new thread.
    h.ctx = RpiContext(**{**h.ctx.__dict__, "answers": {raised[0]: "7"}})
    h.graph = compile_rpi_graph(make_rpi_nodes(h.ctx), checkpointer=InMemorySaver())
    replayed = h.start()

    assert replayed["status"] == "escalated"
    assert replayed["question_id"] == str(raised[0])
    assert replayed["stop_code"] == "STUCK-CONFLICT"
    assert len(h.fake.calls) == calls  # the saved sessions were reused


def test_session_checks_round_trip() -> None:
    signal = StopSignal(StopCode.CONFLICT, "why", "question", {"ids": ["BR-01"]}, question_id="abc")
    assert signal_from_json(signal_to_json(signal) or {}) == signal
    assert signal_to_json(None) is None


# --- repeat-safe nodes and resume ------------------------------------------------------


def _state_before(h: Harness, step: str) -> RpiState:
    """The checkpointed state just before ``step`` last ran."""
    for snapshot in h.graph.get_state_history(h.thread):  # newest first
        if snapshot.next == (step,):
            return validate_rpi_state(snapshot.values)
    raise AssertionError(f"no checkpoint before {step}")


@pytest.mark.parametrize("step", RPI_STEPS)
def test_every_node_is_safe_to_repeat(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path], step: str
) -> None:
    h = Harness(
        config,
        index,
        dirs,
        scripts(),
        ["baseline", "pass"],
        approval=lambda _key, _round: OwnerApproval("pass"),
        task=make_task("high"),
    )
    h.start()
    calls, commands = len(h.fake.calls), len(h.executor.commands)
    before = _state_before(h, step)
    nodes = make_rpi_nodes(h.ctx)

    first = nodes[step](before)  # type: ignore[index]
    second = nodes[step](before)  # type: ignore[index]

    assert first == second
    assert len(h.fake.calls) == calls  # no new session: the saved record is reused
    assert len(h.executor.commands) == commands  # no new test run


def test_run_killed_mid_test_run_resumes_without_repeating_sessions(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path]
) -> None:
    h = Harness(config, index, dirs, scripts(), ["baseline", "crash", "pass"])
    with pytest.raises(RuntimeError, match="orchestrator killed"):
        h.start()
    assert h.graph.get_state(h.thread).next == ("test_run",)

    final = h.resume()

    assert final["status"] == "done"
    assert h.roles() == [R, P, C, IM]  # nothing before the test run ran again
    assert final["test_runs"] == 1


def test_session_record_saved_before_a_crash_is_reused(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path]
) -> None:
    crashes = {"left": 1}

    def crash_after_critic(kind: str, _message: str, data: dict[str, Any]) -> None:
        if kind == "rpi_session" and data["step"] == "critique" and crashes["left"]:
            crashes["left"] -= 1
            raise RuntimeError("orchestrator killed")

    h = Harness(config, index, dirs, scripts(), ["baseline", "pass"])
    h.ctx = RpiContext(**{**h.ctx.__dict__, "on_event": crash_after_critic})
    h.graph = compile_rpi_graph(make_rpi_nodes(h.ctx), checkpointer=InMemorySaver())
    with pytest.raises(RuntimeError):
        h.start()
    assert h.rpi("critique-1.json").is_file()

    final = h.resume()
    assert final["status"] == "done"
    assert h.roles() == [R, P, C, IM]  # the saved critique was reused, not run again


# --- routing, state, schemas -----------------------------------------------------------


def test_router_follows_next_step_only_along_allowed_edges() -> None:
    state = new_rpi_state(RUN, STORY, KEY)
    state["next_step"] = "implement"
    assert next_rpi_step("critique", state) == "implement"
    with pytest.raises(ValueError, match="cannot hand over"):
        next_rpi_step("research", state)  # research may never skip to implement
    for status in ("done", "escalated", "awaiting_approval", "stopped"):
        assert next_rpi_step("critique", {**state, "status": status}) == "__end__"
    assert next_rpi_step("critique", {**state, "next_step": "end"}) == "__end__"
    assert set(RPI_ROUTES) == set(RPI_STEPS)


def test_new_state_is_strict_plain_json() -> None:
    state = new_rpi_state(RUN, STORY, KEY)
    assert validate_rpi_state(json.loads(json.dumps(state))) == state
    with pytest.raises(ValidationError):
        validate_rpi_state({**state, "test_runs": "1"})


@pytest.mark.parametrize(
    "data",
    [
        {"verdict": "block", "reason": "r", "stop_code": "STUCK-RETRY-LIMIT"},
        {"verdict": "block", "reason": "r", "stop_code": "STUCK-LIMIT"},
        {"verdict": "block", "reason": "r"},
        {"verdict": "block", "reason": " ", "stop_code": "STUCK-CONFLICT"},
        {"verdict": "pass", "stop_code": "STUCK-CONFLICT"},
        {"verdict": "revise", "findings": []},
        {"verdict": "revise", "findings": [{"cites": "", "text": "x"}]},
        {"verdict": "maybe"},
        {"verdict": "pass", "next_step": "implement"},
    ],
)
def test_invalid_verdicts_rejected(data: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        CritiqueVerdict.model_validate(data)


def test_plan_and_note_schemas() -> None:
    assert CritiqueVerdict.model_validate(block(StopCode.SAFETY)).stop_code == StopCode.SAFETY
    no_citation = {**PLAN, "steps": [{**PLAN["steps"][0], "cited_ids": []}]}
    for bad in (no_citation, {**PLAN, "steps": []}, {**PLAN, "files": []}, {**PLAN, "x": 1}):
        with pytest.raises(ValidationError):
            ImplementationPlan.model_validate(bad)
    with pytest.raises(ValidationError):
        ResearchNote.model_validate({**NOTE, "sections": [{"file": "a.md"}]})


# --- plan_reviews ------------------------------------------------------------------------


@pytest.fixture
def engine() -> Iterator[Engine]:
    eng = create_engine("sqlite://")

    @event.listens_for(eng, "connect")
    def _fk_on(dbapi_conn, _record):  # type: ignore[no-untyped-def]
        dbapi_conn.execute("PRAGMA foreign_keys=ON")

    metadata.create_all(eng)
    yield eng
    eng.dispose()


def test_verdicts_written_to_plan_reviews_once(engine: Engine) -> None:
    factory = sessionmaker(engine)
    with factory() as session, session.begin():
        task = TaskRow(
            story=StoryRow(run=RunRow(), jira_key=STORY, title="s"),
            jira_key=KEY,
            title="t",
            risk=Risk.LOW,
        )
        session.add(task)
        session.flush()
        task_id = task.id
    sink = database_verdict_sink(factory, {KEY: task_id})
    blocked = VerdictRecord(KEY, 2, "block", [], "needs a person", StopCode.CONFLICT)
    sink(VerdictRecord(KEY, 1, "revise", [{"cites": "BR-01", "text": "x"}], None, None))
    sink(blocked)
    sink(blocked)  # a rerun critique node reports the same verdict again

    with Session(engine) as session:
        rows = session.scalars(select(PlanReview).order_by(PlanReview.round)).all()
        assert [(r.round, r.reviewer, r.verdict, r.stop_code) for r in rows] == [
            (1, "critic", "revise", None),
            (2, "critic", "block", StopCode.CONFLICT),
        ]
        assert rows[0].findings == [{"cites": "BR-01", "text": "x"}]
