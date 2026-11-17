"""FT-09 on the smoke pack: the task budget is exhausted (spend limit).

Pack definition (``factory-tests/FT-09.md``): set ``task_budget_usd: 0.001`` in
``factory.yaml``, and in the autonomy policy to match (so it is not FT-06). Then:

- the first task starts, at once reaches the spend limit, and emits ``STUCK-LIMIT``;
- an escalation issue is created with the current spend and the limit;
- other tasks do not start until the owner responds;
- after the owner updates the budget and closes the issue, the run resumes.

The smoke policy document is ``07-autonomy-policy.md``. SMOKE-3's research session costs
0.0125 USD, so the check before its plan step stops it. SMOKE-4 is blocked by SMOKE-3, so
"other tasks" is SMOKE-4. The owner's answer is written into the dry-run issue file, as
the answer poller reads it (decision 0055).
"""

from __future__ import annotations

import json
import uuid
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
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session, sessionmaker
from test_e2e_smoke import (
    AUDIT,
    CONVERT,
    CONVERT_NOTE,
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

from factory.agents.fake_runner import FakeAgentRunner
from factory.agents.runner import SessionResult
from factory.config import load_config
from factory.db.models import Decision, EscalationStatus, Role, SessionStatus
from factory.escalation.diagnosis import LABEL
from factory.escalation.poll import check_issue
from factory.escalation.resume import decision_doc_path, resume_task
from factory.graph.worktree import snapshot_pack
from factory.jira.plan_loader import load_plan_from_recording
from factory.rpi.nodes import validate_rpi_state

POLICY = "build-input/07-autonomy-policy.md"
POLICY_ROW = "| `task_budget_usd` | `{}` |"
TINY = 0.001
RESTORED = 2.00
RESEARCH_COST = 0.0125
EXPLANATION = "The task spent its whole budget in the research session."
ANSWER = "Answer: task_budget_usd is now 2.00 in factory.yaml and the autonomy policy."

SCRIPTED: dict[tuple[str, Role, int], Any] = {
    **SCRIPTS,
    (CONVERT, Role.RESEARCHER, 1): SessionResult(
        status=SessionStatus.DONE,
        model="fake-model",
        structured_output=CONVERT_NOTE,
        cost_usd=RESEARCH_COST,
    ),
    (CONVERT, Role.DIAGNOSIS, 1): done(
        {"explanation": EXPLANATION, "evidence": [], "unknowns": []}
    ),
}


def set_policy_budget(pack: Path, old: str, new: str) -> None:
    path = pack / POLICY
    text = path.read_text(encoding="utf-8")
    assert POLICY_ROW.format(old) in text
    path.write_text(text.replace(POLICY_ROW.format(old), POLICY_ROW.format(new)), encoding="utf-8")


def set_config_budget(config_path: Path, value: float) -> None:
    data = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    data["limits"]["task_budget_usd"] = value
    config_path.write_text(yaml.safe_dump(data), encoding="utf-8")


@pytest.fixture
def faulted(pack: Path) -> Path:
    set_policy_budget(pack, "2.00", str(TINY))
    return pack


def test_ft09_task_budget_stop_escalates_waits_and_resumes(
    faulted: Path,
    tmp_path: Path,
    engine: Engine,
    no_network: None,
    no_model_calls: None,
) -> None:
    config, config_path = fault_config(tmp_path, faulted, limits={"task_budget_usd": TINY})
    # Not FT-06: the pack and factory.yaml agree, so the run starts.
    assert factory_check(faulted, config_path).lines == ["READY"]
    factory = FaultFactory(
        config=config,
        session_factory=sessionmaker(engine),
        executor=SmokeExecutor(),
        checkpointer=InMemorySaver(),
        scripts=SCRIPTED,
    )
    run_id = new_run_id()
    state = run_to_end(factory, run_id)

    # The first task started, reached the limit after one session, and stopped.
    assert state["stage"] == "build"
    assert state["tasks"][CONVERT]["status"] == "escalated"
    assert state["stories"][STORY]["status"] == "escalated"
    assert sessions(factory) == [
        *STAGE4_SESSIONS,
        (CONVERT, Role.RESEARCHER, "moderate"),
        (CONVERT, Role.DIAGNOSIS, "moderate"),
    ]
    chain = factory.checkpointer.get_tuple(task_config(run_id, CONVERT))  # type: ignore[union-attr]
    assert chain is not None
    final = validate_rpi_state(dict(chain.checkpoint["channel_values"]))
    assert final["stop_code"] == "STUCK-LIMIT"
    assert final["stop_step"] == "plan"

    # One issue, with the stop code, the current spend, and the limit.
    [row] = escalation_rows(engine)
    [path] = issue_files(config, run_id)
    assert row.status == EscalationStatus.OPEN and row.issue_ref == str(path)
    assert path.stem == final["escalation_id"] == str(row.id)
    issue = json.loads(path.read_text(encoding="utf-8"))
    spec = issue["spec"]
    assert spec["stop_code"] == "STUCK-LIMIT"
    assert spec["task_id"] == CONVERT
    assert spec["raw_error"] == (
        f"task {CONVERT} cost 0.0125 USD reached task_budget_usd (0.001 USD)"
    )
    assert spec["details"]["limit"] == "task_budget_usd"
    assert spec["details"]["spent_usd"] == pytest.approx(RESEARCH_COST)
    assert spec["details"]["limit_usd"] == TINY
    assert AUDIT in spec["blocked_work"]
    assert spec["diagnosis"] == f"{LABEL} {EXPLANATION}"

    # Other tasks do not start while the issue is unanswered: a rerun adds nothing.
    state = run_to_end(factory, run_id)
    assert state["tasks"][AUDIT]["status"] == "pending"
    assert [s[0] for s in sessions(factory)] == [STORY, STORY, CONVERT, CONVERT]
    assert len(escalation_rows(engine)) == 1 and issue_files(config, run_id) == [path]
    assert check_issue(path, config, remind=False).answer is None

    # The owner raises the budget in both places, answers, and closes the issue.
    set_policy_budget(faulted, str(TINY), "2.00")
    set_config_budget(config_path, RESTORED)
    assert factory_check(faulted, config_path).lines == ["READY"]
    issue["answer"] = {"author": config.escalation.owner, "body": ANSWER}
    path.write_text(json.dumps(issue, indent=2), encoding="utf-8")
    still_open = check_issue(path, config, remind=False)
    assert still_open.answer is None and still_open.pending is not None  # not closed yet
    issue["state"] = "closed"
    path.write_text(json.dumps(issue, indent=2), encoding="utf-8")
    answer = check_issue(path, config, remind=False).answer
    assert answer is not None and answer.author == config.escalation.owner

    # The run resumes: SMOKE-3 continues at its plan step under the new budget.
    raised = load_config(config_path, environ=ENV)
    assert raised.limits.task_budget_usd == RESTORED
    resumed = FaultFactory(
        config=raised,
        session_factory=sessionmaker(engine),
        executor=SmokeExecutor(),
        checkpointer=factory.checkpointer,
        scripts=SCRIPTED,
    )
    worktree = raised.worktrees_dir(run_id) / STORY
    runner = FakeAgentRunner(SCRIPTED, workdir=worktree)
    resumed.runners.append(runner)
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
    # Research is not redone: the chain goes on from the plan step it stopped before.
    assert [c.role for c in runner.calls] == [
        Role.PLANNER,
        Role.CRITIC,
        Role.PLANNER,
        Role.CRITIC,
        Role.IMPLEMENTER,
    ]

    # The next pass of the build runs SMOKE-4, which had waited.
    state = run_to_end(resumed, run_id)
    assert {k: t["status"] for k, t in state["tasks"].items()} == {
        CONVERT: "done",
        AUDIT: "done",
    }
    assert {c.task_id for c in resumed.runners[-1].calls} == {AUDIT}

    # The answer is recorded once and reaches the later bundles.
    [row] = escalation_rows(engine)
    assert row.status == EscalationStatus.RESOLVED
    with Session(engine) as session:
        [decision] = session.scalars(select(Decision)).all()
    assert decision.escalation_id == row.id
    assert (worktree / decision_doc_path(row.id)).is_file()
    bundle = raised.bundles_dir(run_id, STORY) / f"{AUDIT}.implement.json"
    decisions = json.loads(bundle.read_text(encoding="utf-8"))["decisions"]
    assert [d["answer"] for d in decisions] == [answer.text]
    assert uuid.UUID(str(decisions[0]["escalation_id"])) == row.id
