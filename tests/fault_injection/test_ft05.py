"""FT-05 on the smoke pack: a task references an AC that does not exist (drift).

Pack definition (``factory-tests/FT-05.md``): in the Jira recording, add ``AC-999`` to a
task's ``acIds``. ``factory check --jira`` reports a drift finding for that task with
``STUCK-MISSING-INFO``; the factory does not build the task until the Jira plan is
corrected; unrelated tasks continue building normally.

The fault goes on SMOKE-4, so SMOKE-3 (which SMOKE-4 waits for, and which waits for
nothing) is the unrelated task that must still build.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from conftest import FaultFactory, escalation_rows, factory_check, fault_config, new_run_id
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session, sessionmaker
from test_e2e_smoke import AUDIT, CONVERT, SMOKE, STORY, SmokeExecutor, run_to_end

from factory.checks import check_jira_plan
from factory.db.models import EscalationStatus, StopCode, TaskStatus
from factory.db.models import Task as TaskRow

PAGE = "search-jql-page-1.json"
AC_FIELD = "customfield_10103"
FINDING = f"{AUDIT}: cites AC-999, which the pack does not define"


@pytest.fixture
def faulted(pack: Path) -> Path:
    path = pack / "jira" / PAGE
    data = json.loads(path.read_text(encoding="utf-8"))
    [audit] = [i for i in data["issues"] if i["key"] == AUDIT]
    audit["fields"][AC_FIELD].append("AC-999")
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return pack


def test_ft05_check_reports_a_drift_finding_for_the_task(faulted: Path, tmp_path: Path) -> None:
    config, config_path = fault_config(tmp_path, faulted)
    result = check_jira_plan(faulted, config.jira, config.plan_checks)
    assert result.problems == ()
    [finding] = result.findings
    assert (finding.stop_code, finding.subject) == ("STUCK-MISSING-INFO", AUDIT)
    assert "AC-999" in finding.message

    out = factory_check(faulted, config_path)
    assert out.exit_code == 0
    assert out.verdict == "READY"
    drift = [line for line in out.lines if "AC-999" in line]
    assert len(drift) == 1 and "STUCK-MISSING-INFO" in drift[0] and AUDIT in drift[0]


def test_ft05_builds_the_unrelated_task_and_not_the_drifted_one(
    faulted: Path,
    tmp_path: Path,
    engine: Engine,
    no_network: None,
    no_model_calls: None,
) -> None:
    config, config_path = fault_config(tmp_path, faulted)
    factory = FaultFactory(
        config=config,
        session_factory=sessionmaker(engine),
        executor=SmokeExecutor(),
        checkpointer=InMemorySaver(),
    )
    run_id = new_run_id()
    state = run_to_end(factory, run_id)

    assert state["status"] != "failed"
    assert state["tasks"][CONVERT]["status"] == "done"
    assert state["tasks"][AUDIT]["status"] == "escalated"
    sessions = [c.task_id for r in factory.runners for c in r.calls]
    assert CONVERT in sessions
    assert AUDIT not in sessions
    logs = config.logs_dir(run_id) / STORY
    assert list(logs.glob(f"{CONVERT}.*.log"))
    assert not list(logs.glob(f"{AUDIT}.*.log"))  # no test run for the drifted task

    [row] = escalation_rows(engine)
    assert row.stop_code == StopCode.MISSING_INFO
    assert row.status == EscalationStatus.OPEN
    assert "AC-999" in row.question
    with Session(engine) as session:
        audit = session.scalar(select(TaskRow).where(TaskRow.jira_key == AUDIT))
        assert audit is not None and audit.status == TaskStatus.ESCALATED
        assert audit.commit_sha is None

    # Corrected: the recording loses AC-999, the check has no finding, a new run builds both.
    shutil.copy2(SMOKE / "jira" / PAGE, faulted / "jira" / PAGE)
    assert factory_check(faulted, config_path).lines == ["READY"]
    # A fresh workspace: the first run's worktree still holds the story branch.
    (tmp_path / "fixed").mkdir()
    fixed_config, _ = fault_config(tmp_path / "fixed", faulted)
    fixed = FaultFactory(
        config=fixed_config,
        session_factory=sessionmaker(engine),
        executor=SmokeExecutor(),
        checkpointer=InMemorySaver(),
    )
    state = run_to_end(fixed, new_run_id())
    assert {k: t["status"] for k, t in state["tasks"].items()} == {
        CONVERT: "done",
        AUDIT: "done",
    }
