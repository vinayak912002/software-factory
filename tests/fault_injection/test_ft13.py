"""FT-13 on the smoke pack: a task hits the retry limit (retry ladder).

Pack definition (``factory-tests/FT-13.md``): the fake runner returns a plan with an
empty file list for one task on every attempt, so the plan is always rejected and the
same fingerprint recurs. Then:

- after three attempts with the same failure fingerprint the task stops with
  ``STUCK-RETRY-LIMIT``;
- the escalation holds the retry history (each attempt, its fingerprint and reason);
- other tasks in the same story continue building normally;
- after the owner responds, the task is retried.

Applied to the smoke pack (decision 0086; flag if wrong):

- An empty ``files`` list never reaches the factory. ``ImplementationPlan.files`` has
  ``min_length=1``, so the ``finish`` tool (and :class:`FakeAgentRunner`) refuse it. The
  closest valid fault is a plan that lists none of the task's own files, only SMOKE-3's
  ``src/tempconv/__init__.py``. The plan structure check rejects it the same way every
  round, before the critic.
- The fault goes on SMOKE-4. SMOKE-3 waits for nothing, so it is the task that continues
  (SMOKE-4 is blocked by it).
- Resuming starts a fresh planning cycle at ``plan``, with the answer in the bundle. The
  research note is kept.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from conftest import FaultFactory, escalation_rows, fault_config, issue_files, new_run_id
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session, sessionmaker
from test_e2e_smoke import (
    AUDIT,
    AUDIT_PLAN,
    CONVERT,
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
from factory.db.models import Decision, EscalationStatus, Role
from factory.escalation.diagnosis import LABEL
from factory.escalation.flow import revision_fingerprint
from factory.escalation.resume import resume_task
from factory.graph.worktree import snapshot_pack
from factory.jira.plan_loader import load_plan_from_recording
from factory.rpi.nodes import validate_rpi_state

WRONG_FILE = "src/tempconv/__init__.py"
#: A plan that changes none of SMOKE-4's files: rejected by the structure check each time.
BAD_PLAN: dict[str, Any] = {
    **AUDIT_PLAN,
    "steps": [{**AUDIT_PLAN["steps"][0], "files": [WRONG_FILE]}],
    "files": [WRONG_FILE],
}
FINDING = f"plan file {WRONG_FILE} is not one of the task's files"
EXPLANATION = "The planner listed SMOKE-3's file in every round, never SMOKE-4's."
ANSWER = "Answer: plan only src/tempconv/audit.py and src/tempconv/convert.py."

SCRIPTED: dict[tuple[str, Role, int], Any] = {
    **SCRIPTS,
    **{(AUDIT, Role.PLANNER, n): done(BAD_PLAN) for n in (1, 2, 3)},
    (AUDIT, Role.DIAGNOSIS, 1): done({"explanation": EXPLANATION, "evidence": [], "unknowns": []}),
}
#: The resumed chain's runner counts its own sessions: its first plan is the good one.
RESUMED: dict[tuple[str, Role, int], Any] = {**SCRIPTS, (AUDIT, Role.PLANNER, 1): done(AUDIT_PLAN)}


def test_ft13_retry_limit_escalates_with_history_and_resumes(
    pack: Path,
    tmp_path: Path,
    engine: Engine,
    no_network: None,
    no_model_calls: None,
) -> None:
    config, _ = fault_config(tmp_path, pack)
    assert config.limits.attempts_per_check == 3
    factory = FaultFactory(
        config=config,
        session_factory=sessionmaker(engine),
        executor=SmokeExecutor(),
        checkpointer=InMemorySaver(),
        scripts=SCRIPTED,
    )
    run_id = new_run_id()
    state = run_to_end(factory, run_id)

    # The other task in the story built normally; SMOKE-4 stopped after 3 plans.
    assert state["tasks"][CONVERT]["status"] == "done"
    assert state["tasks"][AUDIT]["status"] == "escalated"
    assert state["stories"][STORY]["status"] == "escalated"
    audit_sessions = [s for s in sessions(factory) if s[0] == AUDIT]
    assert audit_sessions == [
        (AUDIT, Role.RESEARCHER, "moderate"),
        (AUDIT, Role.PLANNER, "moderate"),
        (AUDIT, Role.PLANNER, "moderate"),
        (AUDIT, Role.PLANNER, "moderate"),
        (AUDIT, Role.DIAGNOSIS, "moderate"),
    ]
    assert sessions(factory)[: len(STAGE4_SESSIONS)] == STAGE4_SESSIONS
    assert (CONVERT, Role.IMPLEMENTER, "cheap") in sessions(factory)
    chain = factory.checkpointer.get_tuple(task_config(run_id, AUDIT))  # type: ignore[union-attr]
    assert chain is not None
    final = validate_rpi_state(dict(chain.checkpoint["channel_values"]))
    assert final["stop_code"] == "STUCK-RETRY-LIMIT"
    assert final["stop_step"] == "plan_structure_check"
    assert final["stop_details"] == {"count": 3, "limit": 3}

    # One issue, with the retry history: 3 rounds, one fingerprint, the same reason.
    [row] = escalation_rows(engine)
    [path] = issue_files(config, run_id)
    assert row.status == EscalationStatus.OPEN and row.issue_ref == str(path)
    spec = json.loads(path.read_text(encoding="utf-8"))["spec"]
    assert spec["stop_code"] == "STUCK-RETRY-LIMIT"
    assert spec["task_id"] == AUDIT
    assert spec["raw_error"] == "3 revise verdicts in planning cycle 1"
    assert spec["details"] == {"count": 3, "limit": 3}
    assert spec["diagnosis"] == f"{LABEL} {EXPLANATION}"
    fingerprint = revision_fingerprint([{"cites": "plan-structure", "text": FINDING}])[:12]
    rounds = [entry for entry in spec["what_was_tried"] if entry.startswith("plan round")]
    assert rounds == [
        f"plan round {n}: the plan structure check asked for a revision "
        f"(fingerprint {fingerprint}): plan-structure: {FINDING}"
        for n in (1, 2, 3)
    ]
    assert spec["what_was_tried"][3:] == [
        "research session 1 (researcher, moderate tier): ended done",
        *[f"plan session {n} (planner, moderate tier): ended done" for n in (1, 2, 3)],
    ]

    # The owner answers; SMOKE-4 is retried with a fresh planning cycle and builds.
    worktree = config.worktrees_dir(run_id) / STORY
    runner = FakeAgentRunner(RESUMED, workdir=worktree)
    factory.runners.append(runner)
    task = next(t for t in load_plan_from_recording(config.jira).tasks if t.key == AUDIT)
    graph = factory.task_graph(
        state, task, runner, worktree, snapshot_pack(config.pack_path, config)
    )
    after = resume_task(
        graph,
        row.id,
        ANSWER,
        session_factory=factory.session_factory,
        config=config,
        thread=task_config(run_id, AUDIT),
        author=config.escalation.owner,
    )
    assert after["status"] == "done"
    assert after["revise_count"] == 0
    assert [c.role for c in runner.calls] == [Role.PLANNER, Role.CRITIC, Role.IMPLEMENTER]
    plan_bundle = runner.calls[0].bundle
    assert plan_bundle is not None
    assert [d["answer"] for d in plan_bundle["decisions"]] == [ANSWER]

    # The next pass of the build finishes the story; the answer is recorded once.
    state = run_to_end(factory, run_id)
    assert {k: t["status"] for k, t in state["tasks"].items()} == {CONVERT: "done", AUDIT: "done"}
    [row] = escalation_rows(engine)
    assert row.status == EscalationStatus.RESOLVED
    with Session(engine) as session:
        [decision] = session.scalars(select(Decision)).all()
    assert decision.escalation_id == row.id
