"""Jira status tracking on the smoke run (E2-S7-T1, brief §7.14, decision 0059).

The smoke factory (``test_e2e_smoke.SmokeFactory``) runs with ``track_jira`` on: its
stage-3 import marks every issue ``To Do``, and every chain's event sink has the run's
:class:`JiraProgress` as its observer. The checks read the files the factory writes:
``runs/<run-id>/jira/changes.jsonl`` and ``jira/status.json``.

The escalation case is FT-09's budget stop (``tests/fault_injection/test_ft09.py``): the
task budget is 0.001 USD, so SMOKE-3 stops ``STUCK-LIMIT`` before its plan step, the
escalation flow opens a dry-run issue, and the task resumes after the owner's answer.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session, sessionmaker
from test_e2e_smoke import (
    AUDIT,
    CONVERT,
    CONVERT_NOTE,
    SCRIPTS,
    SMOKE,
    STORY,
    SmokeExecutor,
    SmokeFactory,
    config,
    done,
    engine,
    make_factory,
    no_model_calls,
    no_network,
    run_to_end,
    smoke_config,
    task_config,
)

from factory.agents.fake_runner import FakeAgentRunner
from factory.agents.runner import SessionResult
from factory.config import FactoryConfig
from factory.db.models import Escalation, Role, SessionStatus
from factory.escalation.flow import EscalationFlow
from factory.escalation.questions import QuestionContext
from factory.escalation.resume import RecordedAnswers, database_decision_lookup, resume_task
from factory.escalation.stop_codes import database_attempt_recorder
from factory.graph.worktree import snapshot_pack
from factory.jira.plan_loader import Task, load_plan_from_recording
from factory.jira.tracker import jira_dir
from factory.observability.events import EventContext, database_event_sink
from factory.records.sink import database_record_sink

__all__ = ["config", "engine", "no_model_calls", "no_network"]  # fixtures

#: Every state change of the smoke run, in order: ``(issue, Jira status, change id)``.
IMPORTED = [
    (STORY, "To Do", "to-do"),
    (CONVERT, "To Do", "to-do"),
    (AUDIT, "To Do", "to-do"),
]


def chain(task: str, *steps: str) -> list[tuple[str, str, str]]:
    return [(task, "In Progress", step) for step in steps]


CONVERT_CHAIN = [
    "tests-baseline",
    "research-1",
    "plan-1",
    "critique-1",
    "plan-2",
    "critique-2",
    "implement-1",
    "tests-attempt-1",
]
AUDIT_CHAIN = ["tests-baseline", "research-1", "plan-1", "critique-1", "implement-1"]
EXPECTED = [
    *IMPORTED,
    (CONVERT, "In Progress", "tests-baseline"),
    (STORY, "In Progress", f"{CONVERT}:tests-baseline"),
    *chain(CONVERT, *CONVERT_CHAIN[1:]),
    (CONVERT, "Done", "done"),
    *chain(AUDIT, *AUDIT_CHAIN, "tests-attempt-1"),
    (AUDIT, "Done", "done"),
]


def changes(config: FactoryConfig, run_id: str) -> list[dict[str, Any]]:
    text = (jira_dir(config, run_id) / "changes.jsonl").read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines()]


def summary(config: FactoryConfig, run_id: str) -> list[tuple[str, str, str]]:
    return [(c["issue"], c["status"], c["id"]) for c in changes(config, run_id)]


def status(config: FactoryConfig, run_id: str) -> dict[str, dict[str, Any]]:
    data = json.loads((jira_dir(config, run_id) / "status.json").read_text(encoding="utf-8"))
    assert data["format"] == "factory-jira-status/1"
    issues: dict[str, dict[str, Any]] = data["issues"]
    return issues


def test_smoke_run_tracks_every_state_change(
    config: FactoryConfig, engine: Engine, no_network: None, no_model_calls: None
) -> None:
    factory = make_factory(config, engine, InMemorySaver())
    factory.track_jira = True
    run_id = "6f1d2c3b-0000-4000-8000-00000000a001"
    state = run_to_end(factory, run_id)
    assert {t["status"] for t in state["tasks"].values()} == {"done"}

    # One entry per state change, in order; each names its step and the previous status.
    assert summary(config, run_id) == EXPECTED
    entries = changes(config, run_id)
    assert entries[3]["from"] == "To Do" and entries[3]["comment"] == (
        "In Progress: RPI step baseline tests failed."
    )
    assert entries[5]["comment"] == "In Progress: RPI step research, session 1."
    assert {e["story"] for e in entries if e["type"] == "task"} == {STORY}

    # The latest status of every issue: both tasks Done, the story still in progress.
    latest = status(config, run_id)
    assert {k: v["status"] for k, v in latest.items()} == {
        STORY: "In Progress",
        CONVERT: "Done",
        AUDIT: "Done",
    }

    # Running the finished run again writes no change twice.
    before = (jira_dir(config, run_id) / "changes.jsonl").read_bytes()
    run_to_end(factory, run_id)
    assert (jira_dir(config, run_id) / "changes.jsonl").read_bytes() == before


def test_run_killed_mid_build_does_not_repeat_changes(
    config: FactoryConfig, engine: Engine, no_network: None, no_model_calls: None
) -> None:
    """The kill in SMOKE-4's test run reruns ``build``; each change is still written once."""
    factory = make_factory(config, engine, InMemorySaver(), crash_on=4)
    factory.track_jira = True
    run_id = "6f1d2c3b-0000-4000-8000-00000000a002"
    try:
        run_to_end(factory, run_id)
    except RuntimeError as error:
        assert "killed" in str(error)
    else:
        raise AssertionError("the scripted kill did not happen")
    run_to_end(factory, run_id)
    assert summary(config, run_id) == EXPECTED


# --- an escalated task: FT-09's budget stop ------------------------------------------

POLICY = "build-input/07-autonomy-policy.md"
POLICY_ROW = "| `task_budget_usd` | `{}` |"
TINY = 0.001
ANSWER = "task_budget_usd is now 2.00 in factory.yaml and the autonomy policy."
BUDGET_SCRIPTS: dict[tuple[str, Role, int], Any] = {
    **SCRIPTS,
    (CONVERT, Role.RESEARCHER, 1): SessionResult(
        status=SessionStatus.DONE,
        model="fake-model",
        structured_output=CONVERT_NOTE,
        cost_usd=0.0125,
    ),
    (CONVERT, Role.DIAGNOSIS, 1): done(
        {"explanation": "The research session spent the budget.", "evidence": [], "unknowns": []}
    ),
}


class EscalatingFactory(SmokeFactory):
    """The smoke factory with the escalation flow wired, as ``FaultFactory`` has it."""

    def context_extras(
        self, task: Task, context: EventContext, runner: FakeAgentRunner
    ) -> dict[str, Any]:
        assert context.task_id is not None
        flow = EscalationFlow(
            self.config,
            self.session_factory,
            QuestionContext(context.run_id, context.story_id, context.task_id),
            load_plan_from_recording(self.config.jira),
            runner,
            record_sink=database_record_sink(self.session_factory),
            on_event=database_event_sink(self.session_factory, context),
        )
        return {
            "on_escalation": flow,
            "on_attempt": database_attempt_recorder(self.session_factory, context.task_id),
            "answers": RecordedAnswers(self.session_factory, context.run_id),
            "decision_lookup": database_decision_lookup(self.session_factory),
        }


def set_policy_budget(pack: Path, old: str, new: str) -> None:
    policy = pack / POLICY
    text = policy.read_text(encoding="utf-8")
    assert POLICY_ROW.format(old) in text
    policy.write_text(text.replace(POLICY_ROW.format(old), POLICY_ROW.format(new)), "utf-8")


def budget_pack(tmp_path: Path) -> Path:
    pack = tmp_path / "pack"
    for part in ("build-input", "holdout", "factory-tests", "jira"):
        shutil.copytree(SMOKE / part, pack / part)
    set_policy_budget(pack, "2.00", str(TINY))
    return pack


def test_escalated_task_is_blocked_with_its_issue_then_resumes(
    tmp_path: Path, engine: Engine, no_network: None, no_model_calls: None
) -> None:
    pack = budget_pack(tmp_path)
    config = smoke_config(tmp_path, pack=pack, limits={"task_budget_usd": TINY})
    factory = EscalatingFactory(
        config=config,
        session_factory=sessionmaker(engine),
        executor=SmokeExecutor(),
        checkpointer=InMemorySaver(),
        scripts=BUDGET_SCRIPTS,
        track_jira=True,
    )
    run_id = "6f1d2c3b-0000-4000-8000-00000000a003"
    state = run_to_end(factory, run_id)
    assert state["tasks"][CONVERT]["status"] == "escalated"

    # SMOKE-3 and its story are Blocked, linking the dry-run issue's path.
    with Session(engine) as session:
        [row] = session.scalars(select(Escalation)).all()
    assert row.issue_ref is not None
    issue = Path(row.issue_ref).resolve().relative_to(config.workspace_root.resolve()).as_posix()
    assert issue == f"runs/{run_id}/github/issues/{row.id}.json"
    latest = status(config, run_id)
    assert {k: v["status"] for k, v in latest.items()} == {
        STORY: "Blocked",
        CONVERT: "Blocked",
        AUDIT: "To Do",
    }
    for key in (STORY, CONVERT):
        assert latest[key]["link"] == issue
        assert latest[key]["comment"].endswith(f"GitHub issue: {issue}.")
    assert latest[CONVERT]["comment"].startswith("Blocked: STUCK-LIMIT at the plan step.")
    blocked_at = summary(config, run_id)
    assert blocked_at[-2:] == [
        (CONVERT, "Blocked", f"escalated-{row.id}"),
        (STORY, "Blocked", f"{CONVERT}:escalated-{row.id}"),
    ]

    # A rerun while the issue is open writes nothing.
    run_to_end(factory, run_id)
    assert summary(config, run_id) == blocked_at

    # The owner raises the budget in both places and answers; SMOKE-3 resumes at its plan.
    set_policy_budget(pack, str(TINY), "2.00")
    raised = config.model_copy(
        update={"limits": config.limits.model_copy(update={"task_budget_usd": 2.00})}
    )
    resumed = EscalatingFactory(
        config=raised,
        session_factory=sessionmaker(engine),
        executor=SmokeExecutor(),
        checkpointer=factory.checkpointer,
        scripts=BUDGET_SCRIPTS,
        track_jira=True,
    )
    worktree = raised.worktrees_dir(run_id) / STORY
    runner = FakeAgentRunner(BUDGET_SCRIPTS, workdir=worktree)
    task = next(t for t in load_plan_from_recording(raised.jira).tasks if t.key == CONVERT)
    graph = resumed.task_graph(
        state, task, runner, worktree, snapshot_pack(raised.pack_path, raised)
    )
    after = resume_task(
        graph,
        row.id,
        ANSWER,
        session_factory=resumed.session_factory,
        config=raised,
        thread=task_config(run_id, CONVERT),
        author=raised.escalation.owner,
    )
    assert after["status"] == "done"
    final = run_to_end(resumed, run_id)
    assert {t["status"] for t in final["tasks"].values()} == {"done"}

    resumed_changes = summary(config, run_id)[len(blocked_at) :]
    assert resumed_changes[:2] == [
        (CONVERT, "In Progress", "plan-1"),
        (STORY, "In Progress", f"{CONVERT}:plan-1"),
    ]
    assert changes(config, run_id)[len(blocked_at) + 1]["comment"] == (
        f"In Progress: task {CONVERT} is no longer blocked."
    )
    assert resumed_changes[2:] == [
        *chain(CONVERT, "critique-1", "plan-2", "critique-2", "implement-1", "tests-attempt-1"),
        (CONVERT, "Done", "done"),
        *chain(AUDIT, *AUDIT_CHAIN, "tests-attempt-1"),
        (AUDIT, "Done", "done"),
    ]
    assert {k: v["status"] for k, v in status(config, run_id).items()} == {
        STORY: "In Progress",
        CONVERT: "Done",
        AUDIT: "Done",
    }
