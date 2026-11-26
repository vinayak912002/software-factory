"""FT-11 on the smoke pack: the factory is killed mid-implementation, then resumed.

Pack definition (``factory-tests/FT-11.md``): send SIGKILL to the factory process while a
task is mid-implementation (after the plan is written, before the tests run). Then:

- when the factory is restarted, it resumes from the last checkpointed state;
- the killed task is retried from the beginning (plan step);
- no duplicate escalations or duplicate GitHub issues are created;
- the run completes normally after the resume.

Applied to the smoke pack (decision 0089; flag if wrong):

- The kill is SMOKE-4's implementation session (SMOKE-3, which it waits for, is already
  done). The session writes part of its work, makes a commit of its own, and leaves a
  stray file, then :class:`Killed` (a ``BaseException``, so no ``except Exception`` in the
  factory runs) ends the process's work there. Nothing after the raise runs: no session
  record, no cost, no commit by the orchestrator, no checkpoint of the ``build`` stage or
  of SMOKE-4's ``implement`` step. The run is resumed from the same checkpointer, as a
  restarted process would be; the in-memory checkpointer stands in for PostgreSQL (the
  kill of a real process is ``tests/integration/test_checkpointer.py``'s).
- "From the beginning (plan step)": the research note is kept; the half-done work is
  thrown away (worktree back to the session's base commit) and a new planning cycle
  runs plan, critique, the owner's approval of the new high-risk plan, and
  implementation.
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from conftest import FaultFactory, escalation_rows, fault_config, issue_files, new_run_id
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import BaseModel
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session, sessionmaker
from test_e2e_smoke import (
    AUDIT,
    CONVERT,
    EXPECTED_SESSIONS,
    STORY,
    SmokeExecutor,
    compile_smoke_graph,
    record_rows,
    run_to_end,
    sessions,
    stage_thread,
    task_config,
)

from factory.agents.fake_runner import FakeAgentRunner, FakeSession, ScriptKey
from factory.agents.runner import ModelSpec, SessionResult
from factory.db.models import Cost, Event, PlanReview, Role
from factory.db.models import Task as TaskRow
from factory.graph.state import new_run_state, validate_run_state
from factory.records.schema import session_name
from factory.rpi.nodes import INTERRUPTED_EVENT, validate_rpi_state

PARTIAL = {"src/tempconv/audit.py": "class AuditLog:\n    # half written\n"}
STRAY = "src/tempconv/scratch.py"
SESSION_COMMIT = "SMOKE-4 wip"
#: The resumed SMOKE-4 sessions' roles and tiers.
RESUMED = ((Role.PLANNER, "moderate"), (Role.CRITIC, "strong"), (Role.IMPLEMENTER, "cheap"))


class Killed(BaseException):
    """The factory process killed mid-session (SIGKILL): nothing after it runs."""


class KillingRunner(FakeAgentRunner):
    """Kills the factory in SMOKE-4's first implementation session, after half its work.

    ``kills`` is shared by every runner of the run, so the kill happens once."""

    def __init__(
        self,
        scripts: Mapping[ScriptKey, SessionResult | FakeSession],
        worktree: Path,
        kills: list[str],
    ) -> None:
        super().__init__(scripts, workdir=worktree)
        self.worktree = worktree
        self.kills = kills

    def run_session(
        self,
        role: Role,
        context_bundle_path: Path,
        task_id: str,
        model: ModelSpec,
        output_schema: type[BaseModel] | None,
    ) -> SessionResult:
        if (task_id, Role(role)) != (AUDIT, Role.IMPLEMENTER) or self.kills:
            return super().run_session(role, context_bundle_path, task_id, model, output_schema)
        for rel, text in PARTIAL.items():
            (self.worktree / rel).write_text(text, encoding="utf-8")
        git(self.worktree, "add", *PARTIAL)
        git(self.worktree, "commit", "-qm", SESSION_COMMIT)
        (self.worktree / STRAY).write_text("x = 1\n", encoding="utf-8")
        self.kills.append(task_id)
        raise Killed()


@dataclass
class KilledOnceFactory(FaultFactory):
    """The fault factory whose runners kill the factory once, in SMOKE-4's implementation."""

    kills: list[str] = field(default_factory=list)

    def make_runner(self, _key: str, worktree: Path) -> FakeAgentRunner:
        runner = KillingRunner(self.scripts, worktree, self.kills)
        self.runners.append(runner)
        return runner


def git(cwd: Path, *args: str) -> str:
    out = subprocess.run(
        ["git", "-c", "user.name=agent", "-c", "user.email=agent@example.invalid", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
    )
    return out.stdout.decode("utf-8").strip()


def test_ft11_killed_mid_implementation_resumes_at_plan_and_completes(
    pack: Path, tmp_path: Path, engine: Engine, no_network: None, no_model_calls: None
) -> None:
    config, _ = fault_config(tmp_path, pack)
    factory = KilledOnceFactory(
        config=config,
        session_factory=sessionmaker(engine),
        executor=SmokeExecutor(),
        checkpointer=InMemorySaver(),
    )
    run_id = new_run_id()
    graph = compile_smoke_graph(factory)
    with pytest.raises(Killed):
        graph.invoke(new_run_state(run_id), stage_thread(run_id))

    # The last checkpoints: the run is in ``build``, SMOKE-4's chain before ``implement``.
    assert graph.get_state(stage_thread(run_id)).next == ("build",)
    chain = factory.checkpointer.get_tuple(task_config(run_id, AUDIT))  # type: ignore[union-attr]
    assert chain is not None
    at_kill = validate_rpi_state(dict(chain.checkpoint["channel_values"]))
    assert at_kill["next_step"] == "implement" and at_kill["approved_plan"] is not None
    worktree = config.worktrees_dir(run_id) / STORY
    base = git(worktree, "rev-parse", "HEAD~1")
    assert git(worktree, "log", "-1", "--format=%s") == SESSION_COMMIT
    rpi = config.rpi_dir(run_id, STORY, AUDIT)
    assert (rpi / "implement-1.started.json").is_file()
    assert not (rpi / "implement-1.json").exists()

    # Restart: resume the same run from its checkpoints.
    graph = compile_smoke_graph(factory)
    graph.invoke(None, stage_thread(run_id))
    state = validate_run_state(dict(graph.get_state(stage_thread(run_id)).values))

    # The run completed normally.
    assert state["stage"] == "build"
    assert {k: t["status"] for k, t in state["tasks"].items()} == {CONVERT: "done", AUDIT: "done"}

    # SMOKE-4 was retried from plan: research kept, a new plan, critique, and approval.
    _stage4, killed, resumed = factory.runners
    assert [(c.task_id, c.role) for c in killed.calls][-1] == (AUDIT, Role.CRITIC)
    assert [(c.task_id, c.role) for c in resumed.calls] == [
        (AUDIT, Role.PLANNER),
        (AUDIT, Role.CRITIC),
        (AUDIT, Role.IMPLEMENTER),
    ]
    # The killed session never returned, so the fake recorded no call for it.
    assert sessions(factory) == [*EXPECTED_SESSIONS[:-1], *[(AUDIT, r, t) for r, t in RESUMED]]
    assert factory.approvals == [(AUDIT, 1), (AUDIT, 2)]
    final = validate_rpi_state(dict(graph_chain_values(factory, run_id)))
    assert final["plan_cycle"] == 2 and final["plan_round"] == 2
    assert final["sessions"] == {"research": 1, "plan": 2, "critique": 2, "implement": 2}

    # The half-done work is gone: the session's commit, its partial file, the stray file.
    interrupted = json.loads((rpi / "implement-1.interrupted.json").read_text(encoding="utf-8"))
    assert interrupted == {
        "session": 1,
        "base_commit": base,
        "discarded": sorted([*PARTIAL, STRAY]),
    }
    subjects = git(worktree, "log", "--format=%s", f"{base}~1..HEAD").splitlines()
    assert SESSION_COMMIT not in subjects
    assert git(worktree, "rev-parse", "HEAD~1") == base  # SMOKE-4's one commit on SMOKE-3's
    assert subjects[0].startswith(f"{AUDIT} ")
    assert not (worktree / STRAY).exists()
    assert git(worktree, "status", "--porcelain") == ""

    # Nothing duplicated: no escalation or issue, one row per session, one event.
    assert escalation_rows(engine) == []
    assert issue_files(config, run_id) == []
    assert not (config.runs_dir(run_id) / "github").exists()
    names = [r.session for r in record_rows(engine)]
    assert len(names) == len(set(names))
    assert session_name(run_id, STORY, AUDIT, Role.IMPLEMENTER, 1) not in names
    assert session_name(run_id, STORY, AUDIT, Role.IMPLEMENTER, 2) in names
    with Session(engine) as session:
        costs = list(session.scalars(select(Cost.session)))
        assert len(costs) == len(set(costs)) == len(EXPECTED_SESSIONS) - 1 + 3
        assert session.scalar(select(func.count()).select_from(PlanReview)) == 4
        kinds = list(session.scalars(select(Event.kind)))
        commit_sha = session.scalar(select(TaskRow.commit_sha).where(TaskRow.jira_key == AUDIT))
    assert kinds.count(INTERRUPTED_EVENT) == 1
    assert commit_sha == git(worktree, "rev-parse", "HEAD")

    # Restarting the finished run changes nothing.
    count = len(sessions(factory))
    again = run_to_end(factory, run_id)
    assert again["tasks"] == state["tasks"]
    assert len(sessions(factory)) == count
    assert escalation_rows(engine) == []


def graph_chain_values(factory: FaultFactory, run_id: str) -> dict[str, object]:
    chain = factory.checkpointer.get_tuple(task_config(run_id, AUDIT))  # type: ignore[union-attr]
    assert chain is not None
    return dict(chain.checkpoint["channel_values"])
