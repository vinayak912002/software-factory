"""Stage 4 reopens a story's locked tests on the owner's ``reopen-tests:`` answer (decision 0105).

The real stage-3 import and the real stage-4 node with the real lock run on SQLite, a
temporary workspace, and a local app repository, with :class:`FakeAgentRunner` sessions.
A task escalation row stands for the task that found the locked test wrong.
"""

# ruff: noqa: F811  (test parameters name the fixtures imported from the writer's tests)

from __future__ import annotations

import json
import uuid

import pytest
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session, sessionmaker
from test_review_tests_node import Stage4, verdict
from test_write_tests_node import (  # noqa: F401  (pytest fixtures used by name)
    CONVERT,
    STORY,
    TEST_FILE,
    _git,
    config,
    engine,
    imported,
    index,
    pack,
    run_id,
    session_factory,
    source_with_tests,
    worktree_of,
    wrote,
)

from factory.agents.test_reviewer import OWNER_ANSWER_CITE
from factory.checks.test_lock import lock_check, lock_path, read_test_lock
from factory.config import FactoryConfig
from factory.db.models import (
    Escalation,
    EscalationKind,
    EscalationStatus,
    Role,
    StopCode,
    StoryStatus,
)
from factory.db.models import Story as StoryRow
from factory.db.models import Task as TaskRow
from factory.escalation.github_issues import IssueSpec, escalation_body
from factory.escalation.poll import FORMS, ParsedAnswer, parse_answer
from factory.escalation.reopen import ReopenError, reopen_story_tests
from factory.graph.nodes import make_review_tests_node
from factory.graph.state import RunState, validate_run_state
from factory.spec import SpecIndex

QUESTION = "The locked tests/test_tempconv.py does not compile: E0596 at line 3."
FIX = "Bind the server with `mut` in tests/test_tempconv.py; change nothing else."


def stage4_run(
    stage4: Stage4,
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    state: RunState,
) -> RunState:
    """The real stage-4 node with the real lock (``lock_story_tests``)."""
    node = make_review_tests_node(
        config, session_factory, stage4.runner_for, index=index, on_event=stage4.on_event
    )
    return validate_run_state({**state, **node(state)})


def task_escalation(engine: Engine, run_id: str, task_key: str = CONVERT) -> str:
    """An open escalation of ``task_key`` that raised :data:`QUESTION`."""
    with Session(engine) as db, db.begin():
        story = db.scalar(select(StoryRow).where(StoryRow.jira_key == STORY))
        task = db.scalar(select(TaskRow).where(TaskRow.jira_key == task_key))
        assert story is not None and task is not None
        row = Escalation(
            id=uuid.uuid4(),
            run_id=uuid.UUID(run_id),
            story_id=story.id,
            task_id=task.id,
            kind=EscalationKind.ESCALATION,
            stop_code=StopCode.CONFLICT,
            status=EscalationStatus.OPEN,
            question=QUESTION,
        )
        db.add(row)
        return str(row.id)


def locked_state(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
) -> RunState:
    state = imported(config, session_factory, index, run_id)
    first = Stage4(
        {
            (STORY, Role.TEST_WRITER, 1): wrote(),
            (STORY, Role.TEST_REVIEWER, 1): verdict("approve"),
        }
    )
    locked = stage4_run(first, config, session_factory, index, state)
    assert locked["stories"][STORY]["tests_status"] == "locked"
    return locked


def test_a_reopen_rewrites_reviews_and_locks_the_tests_again(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
    engine: Engine,
) -> None:
    state = locked_state(config, session_factory, index, run_id)
    old = read_test_lock(config, run_id, STORY)
    assert old is not None
    ident = task_escalation(engine, run_id)

    reopen = reopen_story_tests(config, session_factory, ident, FIX, author="owner")

    assert read_test_lock(config, run_id, STORY) is None  # unlocked for the writer
    assert reopen.superseded_lock.is_file()
    assert [f["text"] for f in reopen.findings] == [FIX, f"{CONVERT} escalated with: {QUESTION}"]
    assert {f["cites"] for f in reopen.findings} == {OWNER_ANSWER_CITE}

    # Stage 4 again: the old round is reused, then one writer round with the reopen's
    # findings and one fresh review. A fresh runner numbers its own calls from 1.
    fixed = source_with_tests() + "\n# mut added\n"
    again = Stage4(
        {
            (STORY, Role.TEST_WRITER, 1): wrote({TEST_FILE: fixed}),
            (STORY, Role.TEST_REVIEWER, 1): verdict("approve"),
        }
    )
    final = stage4_run(again, config, session_factory, index, state)

    assert again.calls() == [(STORY, Role.TEST_WRITER, 1), (STORY, Role.TEST_REVIEWER, 1)]
    [writer] = again.writer_bundles()
    assert writer["revision"]["findings"] == [dict(f) for f in reopen.findings]
    assert writer["owner_answers"] == [{"escalation": ident, "answer": FIX}]
    [reviewer] = again.reviewer_bundles()
    assert reviewer["owner_answers"] == [{"escalation": ident, "answer": FIX}]
    story = final["stories"][STORY]
    assert story["tests_status"] == "locked"
    assert story["tests_result"] == f"runs/{run_id}/tests/{STORY}/result-2.json"
    new = read_test_lock(config, run_id, STORY)
    assert new is not None and new.commit != old.commit and new.files != old.files
    worktree = worktree_of(config, run_id)
    assert (worktree / TEST_FILE).read_text(encoding="utf-8") == fixed
    assert lock_check(config, run_id, STORY, worktree)({}) is None
    assert json.loads(reopen.superseded_lock.read_text(encoding="utf-8"))["commit"] == old.commit

    # A rerun replays the same path from the files: no session, the same lock.
    replay = Stage4({})
    stage4_run(replay, config, session_factory, index, final)
    assert replay.calls() == []
    assert read_test_lock(config, run_id, STORY) == new


def test_a_reopen_round_the_reviewer_rejects_twice_escalates_the_story(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
    engine: Engine,
) -> None:
    """The usual rewrite limit applies to the reopened round."""
    state = locked_state(config, session_factory, index, run_id)
    reopen_story_tests(config, session_factory, task_escalation(engine, run_id), FIX)
    reject = {"cites": TEST_FILE, "text": "The binding is still not mutable."}
    again = Stage4(
        {
            (STORY, Role.TEST_WRITER, 1): wrote({TEST_FILE: source_with_tests() + "\n# a\n"}),
            (STORY, Role.TEST_REVIEWER, 1): verdict("reject", [reject]),
            (STORY, Role.TEST_WRITER, 2): wrote({TEST_FILE: source_with_tests() + "\n# b\n"}),
            (STORY, Role.TEST_REVIEWER, 2): verdict("reject", [reject]),
        }
    )
    final = stage4_run(again, config, session_factory, index, state)
    assert final["stories"][STORY]["status"] == "escalated"
    assert not lock_path(config, run_id, STORY).exists()


def test_a_reopen_refuses_a_story_level_escalation(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
    engine: Engine,
) -> None:
    locked_state(config, session_factory, index, run_id)
    ident = task_escalation(engine, run_id)
    with Session(engine) as db, db.begin():
        row = db.get(Escalation, uuid.UUID(ident))
        assert row is not None
        row.task_id = None
    with pytest.raises(ReopenError, match="not a task's escalation"):
        reopen_story_tests(config, session_factory, ident, FIX)
    assert lock_path(config, run_id, STORY).is_file()


# --- a factory reopen for a rebuild round (decision 0137) ------------------------------------


def merge_and_clean_up(config: FactoryConfig, run_id: str, engine: Engine) -> str:
    """What stage 6 leaves: the story branch merged into main, its worktree removed, the
    story ``done``. Returns the old branch's name."""
    worktree = worktree_of(config, run_id)
    branch = _git(worktree, "rev-parse", "--abbrev-ref", "HEAD")
    app = config.app_dir()
    _git(app, "merge", "--no-ff", "-q", "-m", f"merge {branch}", branch)
    _git(app, "worktree", "remove", str(worktree))
    with Session(engine) as db, db.begin():
        story = db.scalar(select(StoryRow).where(StoryRow.jira_key == STORY))
        assert story is not None
        story.status = StoryStatus.DONE
    return branch


def test_a_rebuild_round_rewrites_reviews_and_relocks_on_a_new_branch(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
    engine: Engine,
) -> None:
    from factory.jira.importer import read_run_plan
    from factory.release.rebuild import plan_rebuild, rebuild_update
    from factory.release.verifier import HsMapEntry, ScenarioResult

    state = locked_state(config, session_factory, index, run_id)
    old = read_test_lock(config, run_id, STORY)
    assert old is not None
    old_branch = merge_and_clean_up(config, run_id, engine)
    state["stories"][STORY]["status"] = "done"
    run_plan = read_run_plan(config, run_id)
    assert run_plan is not None
    hs_map = {"HS-02": HsMapEntry(("AC-002",), (("test_x.py", "test_hs_02_x"),))}
    failed = [ScenarioResult("HS-02", "'rejected'", "'-508.0'", False)]

    rebuild = plan_rebuild(
        "label-1", failed, hs_map, run_plan.plan, config, run_id, session_factory
    )
    [found] = rebuild.rounds
    assert found.task_key == f"{STORY}-R1"
    state = validate_run_state({**state, **rebuild_update(state, rebuild)})
    assert state["stories"][STORY]["status"] == "needs_rebuild"
    assert read_test_lock(config, run_id, STORY) is None

    fixed = source_with_tests() + "\n# AC-002 checked against the rule\n"
    again = Stage4(
        {
            (STORY, Role.TEST_WRITER, 1): wrote({TEST_FILE: fixed}),
            (STORY, Role.TEST_REVIEWER, 1): verdict("approve"),
        }
    )
    final = stage4_run(again, config, session_factory, index, state)

    assert again.calls() == [(STORY, Role.TEST_WRITER, 1), (STORY, Role.TEST_REVIEWER, 1)]
    [writer] = again.writer_bundles()
    assert writer["revision"]["findings"] == found.findings()
    assert "owner_answers" not in writer  # the factory answered nothing
    [reviewer] = again.reviewer_bundles()
    assert "owner_answers" not in reviewer
    for bundle in (writer, reviewer):
        text = json.dumps(bundle)
        assert "HS-02" not in text and "-508.0" not in text and "rejected'" not in text
    story = final["stories"][STORY]
    assert story["tests_status"] == "locked"
    new = read_test_lock(config, run_id, STORY)
    assert new is not None and new.commit != old.commit
    # The rewritten tests are on a new branch from main, not on the merged one.
    worktree = worktree_of(config, run_id)
    branch = _git(worktree, "rev-parse", "--abbrev-ref", "HEAD")
    assert branch == f"{old_branch}-r1"
    assert _git(worktree, "merge-base", "HEAD", "main") == _git(
        config.app_dir(), "rev-parse", "main"
    )
    assert (worktree / TEST_FILE).read_text(encoding="utf-8") == fixed

    # A rerun replays the same path: no session, the same lock.
    replay = Stage4({})
    stage4_run(replay, config, session_factory, index, final)
    assert replay.calls() == []
    assert read_test_lock(config, run_id, STORY) == new


# --- the answer form ------------------------------------------------------------------------


def test_reopen_tests_is_an_escalation_answer_form() -> None:
    assert parse_answer("escalation", f"reopen-tests: {FIX}") == ParsedAnswer("reopen-tests", FIX)
    assert parse_answer("escalation", "Answer: go on") == ParsedAnswer(None, "go on")
    assert parse_answer("escalation", "reopen-tests:   ") is None
    assert parse_answer("plan_approval", f"reopen-tests: {FIX}") is None
    assert "reopen-tests: <what to fix>" in FORMS["escalation"]


def issue(task_id: str | None) -> IssueSpec:
    return IssueSpec(
        escalation_id=str(uuid.uuid4()),
        stop_code=StopCode.CONFLICT,
        run_id=str(uuid.uuid4()),
        story_id=str(uuid.uuid4()),
        task_id=task_id,
        raw_error="e",
        question="q",
        diagnosis="AI-written diagnosis: d",
    )


def test_only_a_task_escalation_issue_offers_reopen_tests() -> None:
    assert "`reopen-tests: <what to fix>`" in escalation_body(issue(str(uuid.uuid4())), "o")
    assert "reopen-tests" not in escalation_body(issue(None), "o")
