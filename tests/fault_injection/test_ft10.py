"""FT-10 on the smoke pack: the run clock reaches ``run_hours`` (run limit).

Pack definition (``factory-tests/FT-10.md``): set ``run_hours: 0.001`` in
``factory.yaml`` (about 3.6 seconds of non-waiting time). Then:

- the run clock expires during the first or second task;
- the factory emits ``STUCK-LIMIT`` with the elapsed time and the limit;
- no further tasks start after the limit is reached;
- the run is left in a resumable state.

The autonomy policy (``07-autonomy-policy.md``) gets the same value, so the run is not
stopped by FT-06's conflict check. The limits run on a fake clock that moves one second
per agent session, so the test does not wait and the stop is always at the same step:
the run clock starts at SMOKE-3's first check, and SMOKE-3's fourth session (its second
plan) brings it to 4 seconds, past 3.6, so the check before the next step (the plan's
structure check) stops it.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml
from conftest import (
    FaultFactory,
    escalation_rows,
    factory_check,
    fault_config,
    issue_files,
    new_run_id,
)
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import BaseModel
from sqlalchemy import Engine
from sqlalchemy.orm import sessionmaker
from test_e2e_smoke import (
    AUDIT,
    CONVERT,
    ENV,
    SCRIPTS,
    STAGE4_SESSIONS,
    STORY,
    SmokeExecutor,
    done,
    run_to_end,
    sessions,
    task_config,
)

from factory.agents.fake_runner import FakeAgentRunner, FakeSession
from factory.agents.runner import ModelSpec, SessionResult
from factory.checks.limits import Limits
from factory.config import FactoryConfig, load_config
from factory.db.models import EscalationStatus, Role
from factory.escalation.diagnosis import LABEL
from factory.escalation.poll import check_issue
from factory.escalation.resume import resume_task
from factory.graph.worktree import snapshot_pack
from factory.jira.plan_loader import load_plan_from_recording
from factory.rpi.nodes import validate_rpi_state

POLICY = "build-input/07-autonomy-policy.md"
POLICY_ROW = "| `run_hours` | `{}` (paused while waiting for the owner) |"
TINY = 0.001  # hours: 3.6 seconds
RESTORED = 24
EXPLANATION = "The run used up its working time during SMOKE-3's plan review."
ANSWER = "Answer: run_hours is now 24 in factory.yaml and the autonomy policy."

SCRIPTED: dict[tuple[str, Role, int], SessionResult | FakeSession] = {
    **SCRIPTS,
    (CONVERT, Role.DIAGNOSIS, 1): done(
        {"explanation": EXPLANATION, "evidence": [], "unknowns": []}
    ),
}


@dataclass
class FakeClock:
    """The limits' clock: it moves only when :meth:`advance` is called."""

    at: datetime = field(default_factory=lambda: datetime(2026, 11, 17, 9, 0, tzinfo=UTC))

    def __call__(self) -> datetime:
        return self.at

    def advance(self, seconds: float) -> None:
        self.at += timedelta(seconds=seconds)


class TickingRunner(FakeAgentRunner):
    """A scripted runner on which every agent session takes one second of the clock."""

    def __init__(
        self,
        scripts: Mapping[tuple[str, Role, int], SessionResult | FakeSession],
        workdir: Path,
        clock: FakeClock,
    ) -> None:
        super().__init__(scripts, workdir=workdir)
        self.clock = clock

    def run_session(
        self,
        role: Role,
        context_bundle_path: Path,
        task_id: str,
        model: ModelSpec,
        output_schema: type[BaseModel] | None,
    ) -> SessionResult:
        result = super().run_session(role, context_bundle_path, task_id, model, output_schema)
        self.clock.advance(1)
        return result


@dataclass
class ClockedFactory(FaultFactory):
    """The fault factory with its limits and sessions on one fake clock."""

    clock: FakeClock = field(default_factory=FakeClock)

    def __post_init__(self) -> None:
        self.now = self.clock

    def make_runner(self, _key: str, worktree: Path) -> FakeAgentRunner:
        runner = TickingRunner(self.scripts, worktree, self.clock)
        self.runners.append(runner)
        return runner


def set_policy_hours(pack: Path, old: str, new: str) -> None:
    path = pack / POLICY
    text = path.read_text(encoding="utf-8")
    assert POLICY_ROW.format(old) in text
    path.write_text(text.replace(POLICY_ROW.format(old), POLICY_ROW.format(new)), encoding="utf-8")


def set_config_hours(config_path: Path, value: float) -> None:
    data = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    data["limits"]["run_hours"] = value
    config_path.write_text(yaml.safe_dump(data), encoding="utf-8")


def make(config: FactoryConfig, engine: Engine, clock: FakeClock, **extra: Any) -> ClockedFactory:
    return ClockedFactory(
        config=config,
        session_factory=sessionmaker(engine),
        executor=SmokeExecutor(),
        checkpointer=extra.pop("checkpointer", InMemorySaver()),
        scripts=SCRIPTED,
        clock=clock,
        **extra,
    )


@pytest.fixture
def faulted(pack: Path) -> Path:
    set_policy_hours(pack, "24", str(TINY))
    return pack


def test_ft10_run_clock_stops_new_work_and_the_run_resumes(
    faulted: Path,
    tmp_path: Path,
    engine: Engine,
    no_network: None,
    no_model_calls: None,
) -> None:
    config, config_path = fault_config(tmp_path, faulted, limits={"run_hours": TINY})
    # Not FT-06: the pack and factory.yaml agree, so the run starts.
    assert factory_check(faulted, config_path).lines == ["READY"]
    clock = FakeClock()
    factory = make(config, engine, clock)
    run_id = new_run_id()
    state = run_to_end(factory, run_id)

    # The clock expired during the first task: four sessions, then the check stopped it.
    assert state["stage"] == "build"
    assert state["stories"][STORY]["tests_status"] == "locked"  # stage 4 finished first
    assert state["tasks"][CONVERT]["status"] == "escalated"
    assert state["tasks"][AUDIT]["status"] == "pending"
    assert state["stories"][STORY]["status"] == "escalated"
    assert sessions(factory) == [
        *STAGE4_SESSIONS,
        (CONVERT, Role.RESEARCHER, "moderate"),
        (CONVERT, Role.PLANNER, "moderate"),
        (CONVERT, Role.CRITIC, "strong"),
        (CONVERT, Role.PLANNER, "moderate"),
        (CONVERT, Role.DIAGNOSIS, "moderate"),
    ]
    chain = factory.checkpointer.get_tuple(task_config(run_id, CONVERT))  # type: ignore[union-attr]
    assert chain is not None
    final = validate_rpi_state(dict(chain.checkpoint["channel_values"]))
    assert final["stop_code"] == "STUCK-LIMIT"
    assert final["stop_step"] == "plan_structure_check"

    # One issue, with the stop code, the elapsed working time, and the limit.
    [row] = escalation_rows(engine)
    [path] = issue_files(config, run_id)
    assert row.status == EscalationStatus.OPEN and row.issue_ref == str(path)
    assert path.stem == final["escalation_id"] == str(row.id)
    issue = json.loads(path.read_text(encoding="utf-8"))
    spec = issue["spec"]
    assert spec["stop_code"] == "STUCK-LIMIT"
    assert spec["task_id"] == CONVERT
    assert spec["raw_error"] == (
        "run working time 4.0 s reached run_hours (3.6 s); no new work starts"
    )
    assert spec["details"]["limit"] == "run_hours"
    assert spec["details"]["elapsed_seconds"] == pytest.approx(4.0)
    assert spec["details"]["limit_seconds"] == pytest.approx(3.6)
    assert AUDIT in spec["blocked_work"]
    assert spec["diagnosis"] == f"{LABEL} {EXPLANATION}"

    # Waiting for the owner does not count: the clock paused once the issue was open, at
    # 5 seconds (the diagnosis session is the factory's work, so it counts).
    limits = Limits.for_run(config, run_id, now=clock)
    assert not limits.run_clock.running
    clock.advance(3600)
    assert limits.run_clock.elapsed() == timedelta(seconds=5)

    # No further task starts: a rerun of the run adds no session, row, or issue, and
    # any task's first check (here a fresh one, as SMOKE-4's would be) stops at once.
    state = run_to_end(factory, run_id)
    assert state["tasks"][AUDIT]["status"] == "pending"
    assert len(sessions(factory)) == 7
    assert len(escalation_rows(engine)) == 1 and issue_files(config, run_id) == [path]
    probe = Limits.for_run(config, run_id, now=clock)
    stop = probe.run_clock.check({"story_key": STORY, "task_key": AUDIT})
    assert stop is not None and stop.details["limit"] == "run_hours"
    probe.run_clock.pause()  # leave the clock as the escalation left it
    assert probe.run_clock.elapsed() == timedelta(seconds=5)

    # The owner raises run_hours in both places, answers, and closes the issue.
    set_policy_hours(faulted, str(TINY), str(RESTORED))
    set_config_hours(config_path, RESTORED)
    assert factory_check(faulted, config_path).lines == ["READY"]
    issue["answer"] = {"author": config.escalation.owner, "body": ANSWER}
    issue["state"] = "closed"
    path.write_text(json.dumps(issue, indent=2), encoding="utf-8")
    answer = check_issue(path, config, remind=False).answer
    assert answer is not None and answer.author == config.escalation.owner

    # The run resumes: SMOKE-3 continues at the step it stopped before.
    raised = load_config(config_path, environ=ENV)
    assert raised.limits.run_hours == RESTORED
    resumed = make(raised, engine, clock, checkpointer=factory.checkpointer)
    worktree = raised.worktrees_dir(run_id) / STORY
    runner = resumed.make_runner(STORY, worktree)
    task = next(t for t in load_plan_from_recording(raised.jira).tasks if t.key == CONVERT)
    graph = resumed.task_graph(
        state, task, runner, worktree, snapshot_pack(raised.pack_path, raised)
    )
    after = resume_task(
        graph,
        row.id,
        answer.text,
        session_factory=resumed.session_factory,
        config=raised,
        thread=task_config(run_id, CONVERT),
        author=answer.author,
    )
    assert after["status"] == "done"
    # Research and the plans are not redone: the chain goes on at the structure check,
    # so its first session is the critique.
    roles = [c.role for c in runner.calls]
    assert roles[0] == Role.CRITIC and Role.RESEARCHER not in roles
    assert roles[-1] == Role.IMPLEMENTER

    # The next pass of the build runs SMOKE-4, which had waited.
    state = run_to_end(resumed, run_id)
    assert {k: t["status"] for k, t in state["tasks"].items()} == {
        CONVERT: "done",
        AUDIT: "done",
    }
    assert {c.task_id for c in resumed.runners[-1].calls} == {AUDIT}
    [row] = escalation_rows(engine)
    assert row.status == EscalationStatus.RESOLVED
