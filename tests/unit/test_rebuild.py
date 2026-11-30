"""Rebuild rounds from failed hidden scenarios (E4-S2-T4, decision 0137).

:func:`plan_rebuild` on SQLite and a temporary workspace: the category, the round file,
the factory reopen of the locked tests (IDs and categories only), the guard of one round
per story and its escalation, the owner's answer, and the stage update the router reads.
"""

# ruff: noqa: F811  (test parameters name the fixtures imported from the verifier's tests)

from __future__ import annotations

import json
import subprocess
import uuid
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from test_rpi_chain import make_config
from test_verifier import (  # noqa: F401  (pytest fixtures used by name)
    HS_MAP,
    PLAN,
    RUN,
    SCENARIO_TEXT,
    Events,
    engine,
    pack,
    sf,
    statuses,
)

from factory.config import FactoryConfig
from factory.db.models import Decision, Escalation, EscalationStatus, StopCode, StoryStatus
from factory.db.models import Task as TaskRow
from factory.escalation.reopen import FACTORY_AUTHOR, ReopenError
from factory.graph.builder import next_stage
from factory.graph.state import RunState, new_run_state
from factory.graph.story_order import active_story
from factory.graph.worktree import commit_file, ensure_app_clone, head_branch
from factory.jira.importer import RunPlan, read_run_plan, write_run_plan
from factory.jira.plan_loader import JiraPlan, Task, TestId
from factory.release.pr import PrSpec, create_story_pr, pr_path
from factory.release.rebuild import (
    ESCALATED_EVENT,
    PLANNED_EVENT,
    REBUILD_LIMIT,
    RebuildAc,
    RebuildPlan,
    RebuildRound,
    answer_rebuild_escalation,
    current_round,
    failure_category,
    plan_rebuild,
    read_rounds,
    rebuild_escalation_id,
    rebuild_task,
    rebuild_update,
    round_of_task,
    round_path,
    story_worktree,
)
from factory.release.verifier import REOPENED_EVENT, ScenarioResult

#: HS-01 → AC-001 (S-2); HS-02 → AC-003 (S-5) and AC-004 (S-7, escalated); HS-03 → AC-099.
FIRST = [
    ScenarioResult("HS-01", "'-459.7'", "'-459.6'", False),
    ScenarioResult("HS-02", "passed", "not run", False),
    ScenarioResult("HS-03", "passed", "passed", True),
]


@pytest.fixture
def config(tmp_path: Path, pack: Path) -> FactoryConfig:
    source = tmp_path / "app-source"
    source.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main", str(source)], check=True)
    config = make_config(tmp_path, pack, app_repo=str(source))
    ensure_app_clone(config)
    for story in ("S-2", "S-5"):
        lock = config.story_tests_dir(RUN, story) / "lock.json"
        lock.parent.mkdir(parents=True)
        lock.write_text(f'{{"format": "factory-test-lock/1", "story": "{story}"}}\n', "utf-8")
    write_run_plan(RunPlan("S", "hash", PLAN), config, RUN)
    return config


def plan(
    config: FactoryConfig,
    sf: sessionmaker[Session],
    label: str = "first",
    results: list[ScenarioResult] = FIRST,
    events: Events | None = None,
) -> RebuildPlan:
    return plan_rebuild(label, results, HS_MAP, PLAN, config, RUN, sf, on_event=events)


def run_state() -> RunState:
    state = new_run_state(RUN)
    state["status"] = "running"
    for story in PLAN.stories:
        state["stories"][story.key] = {
            "jira_key": story.key,
            "status": "escalated" if story.key == "S-7" else "done",
            "task_keys": [t.key for t in PLAN.tasks_of(story.key)],
            "tests_status": "locked",
        }
    return state


def texts(config: FactoryConfig) -> str:
    """Everything a rebuild round writes where a builder's bundle could read it."""
    folders = [config.story_tests_dir(RUN, s) for s in ("S-2", "S-5")]
    return "\n".join(p.read_text("utf-8") for f in folders for p in f.glob("reopen-*.json"))


@pytest.mark.parametrize(
    ("expected", "actual", "category"),
    [
        ("passed", "not run", "not run"),
        ("passed", "failed: KeyError", "crashed"),
        ("passed", "error: json.decoder.JSONDecodeError", "crashed"),
        ("passed", "failed: AssertionError", "wrong output"),
        ("0", "2", "wrong exit status"),
        ("-1", "+3", "wrong exit status"),
        ("'-459.7'", "'-459.6'", "wrong output"),
        ("2", "'two'", "wrong output"),
        ("[withheld]", "[withheld]", "wrong output"),
    ],
)
def test_failure_category(expected: str, actual: str, category: str) -> None:
    assert failure_category(expected, actual) == category


def test_a_failed_report_plans_one_round_and_reopens_the_locked_tests(
    config: FactoryConfig, sf: sessionmaker[Session]
) -> None:
    events = Events()
    lock = config.story_tests_dir(RUN, "S-2") / "lock.json"
    before = lock.read_bytes()

    planned = plan(config, sf, events=events)

    assert planned.stories == ("S-2", "S-5")
    assert planned.skipped == ("S-7",)
    assert planned.unmapped_acs == ()
    assert planned.escalations == ()
    s2 = json.loads(round_path(config, RUN, "S-2", 1).read_text("utf-8"))
    assert s2 == {
        "format": "factory-rebuild/1",
        "story": "S-2",
        "round": 1,
        "task": "S-2-R1",
        "acs": [{"id": "AC-001", "category": "wrong output"}],
        "report": "first",
        "scenarios": ["HS-01"],
    }
    reopen = json.loads((config.story_tests_dir(RUN, "S-5") / "reopen-1.json").read_text("utf-8"))
    assert reopen["escalation_id"] is None and reopen["answer"] is None
    assert reopen["author"] == FACTORY_AUTHOR
    assert reopen["task_key"] == "S-5-R1" and reopen["rebuild_round"] == 1
    assert reopen["findings"] == [
        {
            "cites": "AC-003",
            "text": "An independent check of AC-003 failed (not run). Add or change a test "
            "for AC-003 that the current code fails, from the AC's text and its BRs.",
        }
    ]
    # The locked tests are unlocked for the writer; the old lock is kept.
    assert not lock.exists()
    assert (lock.parent / "lock-1.superseded.json").read_bytes() == before
    assert statuses(sf) == {
        "S-2": StoryStatus.NEEDS_REBUILD,
        "S-5": StoryStatus.NEEDS_REBUILD,
        "S-7": StoryStatus.ESCALATED,
        "S-9": StoryStatus.DONE,
    }
    # Builders never see an HS ID, the scenario text, or the expected and actual values.
    written = texts(config)
    assert "HS-0" not in written and "459" not in written
    for words in SCENARIO_TEXT.values():
        assert words not in written
    assert events.kinds().count(REOPENED_EVENT) == 2
    assert events.kinds().count(PLANNED_EVENT) == 2
    assert events.kinds().count("tests_reopened") == 2


def test_the_same_report_twice_changes_nothing(
    config: FactoryConfig, sf: sessionmaker[Session]
) -> None:
    first = plan(config, sf)
    folder = config.runs_dir(RUN)
    files = {p: p.read_bytes() for p in folder.rglob("*") if p.is_file()}
    again_events = Events()

    again = plan(config, sf, events=again_events)

    assert again == first
    assert again_events.seen == []
    assert {p: p.read_bytes() for p in folder.rglob("*") if p.is_file()} == files


def test_a_second_failing_report_escalates_once_and_plans_no_second_round(
    config: FactoryConfig, sf: sessionmaker[Session], engine: Any
) -> None:
    plan(config, sf)
    events = Events()
    later = [ScenarioResult("HS-01", "0", "1", False)]

    second = plan(config, sf, label="second", results=later, events=events)

    assert second.rounds == ()
    [request] = second.escalations
    assert request.escalation_id == rebuild_escalation_id(RUN, "S-2")
    assert request.code == StopCode.RETRY_LIMIT
    assert request.details["limit"] == REBUILD_LIMIT
    assert request.details["acs"] == [{"id": "AC-001", "category": "wrong exit status"}]
    assert "round 1: AC-001 (wrong output)" in request.reason
    assert "HS-" not in request.reason
    assert [r.number for r in read_rounds(config, RUN, "S-2")] == [1]
    assert statuses(sf)["S-2"] == StoryStatus.ESCALATED
    assert events.kinds() == [ESCALATED_EVENT]
    with Session(engine) as db:
        [row] = db.scalars(select(Escalation)).all()
        assert row.task_id is None and row.status == EscalationStatus.OPEN
        assert row.ids == ["AC-001"]

    # Repeat: the same waiting escalation, no second row or event.
    repeat_events = Events()
    repeat = plan(config, sf, label="second", results=later, events=repeat_events)
    assert [r.escalation_id for r in repeat.escalations] == [request.escalation_id]
    assert repeat_events.seen == []
    with Session(engine) as db:
        assert len(db.scalars(select(Escalation)).all()) == 1

    # The stage update stops the run until the owner answers.
    update = rebuild_update(run_state(), repeat)
    assert update["status"] == "stopped" and update["reopened"] == []
    assert update["stories"]["S-2"]["status"] == "escalated"
    assert update["escalations"][request.escalation_id]["status"] == "open"


def test_the_answer_lets_the_run_go_on_to_the_gate(
    config: FactoryConfig, sf: sessionmaker[Session], engine: Any
) -> None:
    plan(config, sf)
    later = [ScenarioResult("HS-01", "0", "1", False)]
    plan(config, sf, label="second", results=later)

    recorded = answer_rebuild_escalation(
        config, sf, RUN, "S-2", "Leave it for the gate.", author="owner"
    )
    again = answer_rebuild_escalation(
        config, sf, RUN, "S-2", "Leave it for the gate.", author="owner"
    )

    assert again.decision_id == recorded.decision_id
    assert statuses(sf)["S-2"] == StoryStatus.DONE
    doc = config.app_dir() / recorded.doc_path
    assert doc.is_file()
    log = subprocess.run(
        ["git", "log", "--format=%s", "-1"], cwd=config.app_dir(), capture_output=True, text=True
    ).stdout
    assert str(recorded.escalation_id) in log
    with Session(engine) as db:
        assert len(db.scalars(select(Decision)).all()) == 1

    after = plan(config, sf, label="second", results=later)
    assert after.answered == ("S-2",) and after.escalations == () and after.rounds == ()
    update = rebuild_update(run_state(), after)
    assert "status" not in update and update["reopened"] == []
    assert update["stories"]["S-2"]["status"] == "done"
    state = {**run_state(), **update}
    assert next_stage("staging", state) == "evidence_gate"  # type: ignore[arg-type]


def test_rebuilt_stories_send_the_run_back_to_stage_4(
    config: FactoryConfig, sf: sessionmaker[Session]
) -> None:
    planned = plan(config, sf)
    update = rebuild_update(run_state(), planned)
    assert update["reopened"] == ["S-2", "S-5"]
    assert {k: s["status"] for k, s in update["stories"].items()} == {
        "S-2": "needs_rebuild",
        "S-5": "needs_rebuild",
    }
    state: RunState = {**run_state(), **update}
    assert next_stage("staging", state) == "tests"
    # Stage 4 works on the first rebuilt story in plan order.
    assert active_story(state) == "S-2"
    # A no-go's reopen still goes to build (decision 0091).
    assert next_stage("evidence_gate", state) == "build"


def test_a_story_whose_tests_are_not_locked_cannot_be_rebuilt(
    config: FactoryConfig, sf: sessionmaker[Session]
) -> None:
    (config.story_tests_dir(RUN, "S-2") / "lock.json").unlink()
    with pytest.raises(ReopenError, match="not locked"):
        plan(config, sf, results=[FIRST[0]])
    assert not round_path(config, RUN, "S-2", 1).exists()


def test_an_answer_needs_a_rebuild_escalation(
    config: FactoryConfig, sf: sessionmaker[Session]
) -> None:
    from factory.release.rebuild import RebuildError

    with pytest.raises(RebuildError, match="no rebuild escalation"):
        answer_rebuild_escalation(config, sf, RUN, "S-2", "go on")
    assert uuid.UUID(rebuild_escalation_id(RUN, "S-2"))


# --- the fix task, its branch, and its pull request (E4-S2-T5) ----------------------------


def test_a_new_round_adds_its_fix_task_to_the_run_plan(
    config: FactoryConfig, sf: sessionmaker[Session], engine: Any
) -> None:
    planned = plan(config, sf)
    again = plan(config, sf)

    run_plan = read_run_plan(config, RUN)
    assert run_plan is not None
    assert [t.key for t in run_plan.rebuild] == ["S-2-R1", "S-5-R1"]
    assert run_plan.plan == PLAN  # the Jira plan itself is untouched
    fix = run_plan.rebuild[0]
    assert fix.story_key == "S-2" and fix.ac_ids == ("AC-001",)
    assert fix.test_ids == (TestId("AC-001"),)
    assert fix.summary == "Fix after an independent check: AC-001"
    assert fix.depends_on == () and fix.checklist == ()
    assert [t.key for t in run_plan.story_tasks("S-2")] == ["S-3", "S-4", "S-2-R1"]
    assert [t.key for t in run_plan.full_plan().tasks_of("S-5")] == ["S-6", "S-5-R1"]
    assert [t.key for t in planned.tasks] == ["S-2-R1", "S-5-R1"] == [t.key for t in again.tasks]
    with Session(engine) as db:
        rows = {r.jira_key: r for r in db.scalars(select(TaskRow))}
    assert set(rows) == {"S-2-R1", "S-5-R1"}  # once each, after two plans
    assert rows["S-2-R1"].status.value == "pending"
    assert rows["S-2-R1"].linked_ids == ["AC-001"]


def test_the_stage_update_joins_the_fix_task_and_drops_the_old_review(
    config: FactoryConfig, sf: sessionmaker[Session]
) -> None:
    state = run_state()
    state["stories"]["S-2"].update(
        {"review_status": "clean", "review_round": 1, "pr_url": "runs/x/github/prs/S-2.json"}
    )
    update = rebuild_update(state, plan(config, sf))

    story = update["stories"]["S-2"]
    assert story["task_keys"] == ["S-3", "S-4", "S-2-R1"]
    assert "review_status" not in story and "pr_url" not in story
    assert story["review_round"] == 1  # numbering goes on from the first review
    assert update["tasks"]["S-2-R1"] == {
        "jira_key": "S-2-R1",
        "story_key": "S-2",
        "status": "pending",
        "risk": "high",  # no task of the story carries a risk
        "depends_on": [],
        "attempts": 0,
    }


def test_the_fix_task_takes_the_highest_risk_of_the_tasks_carrying_its_acs() -> None:
    def task(key: str, risk: str, acs: tuple[str, ...], files: tuple[str, ...]) -> Task:
        return Task(key, key, key, "S-2", "core", risk, files, acs, ("BR-1",), (), (), ())

    jira = JiraPlan(
        epics=PLAN.epics,
        stories=PLAN.stories[:1],
        tasks=(
            task("S-3", "low", ("AC-001",), ("src/a.py",)),
            task("S-4", "medium", ("AC-002",), ("src/b.py", "src/a.py")),
            task("S-5", "high", ("AC-009",), ("src/c.py",)),
        ),
    )
    found = RebuildRound("S-2", 1, (RebuildAc("AC-001", "crashed"),), "r", ("HS-01",))
    fix = rebuild_task(jira, found)
    assert fix.risk == "low"  # S-5 is high, but carries none of the round's ACs
    assert fix.files == ("src/a.py", "src/b.py", "src/c.py")
    assert fix.br_ids == ("BR-1",) and fix.layer == "core"
    assert fix.id == "rebuild-1" and fix.key == "S-2-R1"


def test_round_of_task_reads_only_rebuild_tasks(
    config: FactoryConfig, sf: sessionmaker[Session]
) -> None:
    plan(config, sf)
    found = round_of_task(config, RUN, "S-5-R1")
    assert found is not None and found.for_builders() == {
        "round": 1,
        "acs": [{"id": "AC-003", "category": "not run"}],
    }
    assert round_of_task(config, RUN, "S-6") is None


def test_the_round_is_current_until_its_pull_request_is_merged(
    config: FactoryConfig, sf: sessionmaker[Session]
) -> None:
    assert current_round(config, RUN, "S-2") is None
    plan(config, sf)
    found = current_round(config, RUN, "S-2")
    assert found is not None and found.number == 1

    worktree = story_worktree(config, RUN, "S-2", summary="conversion")
    assert head_branch(worktree) == "story/S-2-conversion-r1"
    (worktree / "fix.txt").write_text("fix\n", encoding="utf-8")
    commit_file(worktree, "fix.txt", "S-2-R1 rebuild-1: fix")
    run_plan = read_run_plan(config, RUN)
    assert run_plan is not None
    spec = PrSpec.from_plan(
        run_plan.full_plan(),
        "S-2",
        run_id=RUN,
        branch=head_branch(worktree),
        base="main",
        rebuild_round=1,
    )
    assert [t.key for t in spec.tasks] == ["S-2-R1"]
    path, opened = create_story_pr(spec, config, worktree=worktree)
    assert opened and path == pr_path(config, RUN, "S-2-r1")
    data = json.loads(path.read_text("utf-8"))
    assert data["id"] == "S-2-r1" and data["spec"]["rebuild_round"] == 1
    assert current_round(config, RUN, "S-2") is not None  # open, not merged

    path.write_text(json.dumps({**data, "merged": True}), encoding="utf-8")
    assert current_round(config, RUN, "S-2") is None
