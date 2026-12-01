"""Stage 4's test reviewer and the story's test chain (E3-S2-T2, decision 0062).

Each test imports a copy of the smoke pack's Jira plan with the real stage-3 node, then
runs the real stage-4 node (:func:`make_review_tests_node`) with :class:`FakeAgentRunner`,
an in-memory SQLite database, a temporary workspace, and a local app repository. The
fixtures come from the test writer's tests.
"""

# ruff: noqa: F811  (test parameters name the fixtures imported from the writer's tests)

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session, sessionmaker
from test_write_tests_node import (  # noqa: F401  (pytest fixtures used by name)
    AUDIT,
    CONVERT,
    STORY,
    TEST_FILE,
    TESTS,
    _git,
    config,
    engine,
    imported,
    index,
    pack,
    records,
    run_id,
    session_factory,
    source_with_tests,
    worktree_of,
    wrote,
)

from factory.agents.fake_runner import FakeAgentRunner, FakeSession
from factory.agents.runner import SessionResult
from factory.agents.test_reviewer import (
    CODE_CHECK_CITE,
    MAX_REWRITES,
    NEXT_ESCALATE,
    NEXT_LOCK,
    NEXT_WRITE,
    TESTS_APPROVED_EVENT,
    TESTS_ESCALATED_EVENT,
    TESTS_REJECTED_EVENT,
    TestReview,
    TestReviewResult,
    bundle_path,
    next_test_step,
    read_review,
    tests_escalation_id,
)
from factory.agents.test_writer import read_story_tests
from factory.checks.limits import database_cost_sink
from factory.checks.watchdog import NOT_PROGRESS_EVENTS
from factory.config import FactoryConfig
from factory.db.models import (
    Cost,
    Escalation,
    EscalationStatus,
    Role,
    SessionStatus,
    StopCode,
    StoryStatus,
)
from factory.db.models import Story as StoryRow
from factory.escalation.questions import Question, write_question_file
from factory.escalation.stop_codes import EscalationRequest
from factory.graph.builder import compile_graph
from factory.graph.nodes import NODES, Node, make_import_plan_node, make_review_tests_node
from factory.graph.state import RunState, new_run_state, validate_run_state
from factory.observability.events import EventSink
from factory.records.schema import session_name
from factory.spec import SpecIndex

Events = list[tuple[str, str, str, dict[str, Any]]]
REVIEWER_NOTES = {"summary": "Reviewed the story's tests against the spec."}


def verdict(
    kind: str = "approve",
    findings: Sequence[Mapping[str, str]] = (),
    *,
    status: SessionStatus = SessionStatus.DONE,
    output: dict[str, Any] | None = None,
    guard_blocks: Sequence[dict[str, Any]] = (),
) -> SessionResult:
    structured = (
        output if output is not None else {"verdict": kind, "findings": [dict(f) for f in findings]}
    )
    return SessionResult(
        status=status,
        model="fake-strong",
        structured_output=structured if status == SessionStatus.DONE else None,
        agent_notes=dict(REVIEWER_NOTES),
        guard_blocks=list(guard_blocks),
        cost_usd=0.5,
    )


REVISED = "\n# Revised after the review.\n"


def rewrote() -> FakeSession:
    """A second writer round that changes the test file (an unchanged file fails the check)."""
    return wrote({TEST_FILE: source_with_tests() + REVISED})


REJECT_003 = {"cites": "AC-003", "text": "The test must expect the error BR-03 names."}
REJECT_FILE = {"cites": TEST_FILE, "text": "The audit test asserts nothing."}


class Stage4:
    """The node's seams: one scripted fake runner per story, events, escalations, locks."""

    def __init__(self, scripts: Mapping[tuple[str, Role, int], SessionResult | FakeSession]):
        self.scripts = dict(scripts)
        self.runners: list[FakeAgentRunner] = []
        self.events: Events = []
        self.escalations: list[EscalationRequest] = []
        self.locked: list[tuple[str, Path]] = []

    def runner_for(self, story_key: str, worktree: Path) -> FakeAgentRunner:
        runner = FakeAgentRunner(self.scripts, workdir=worktree)
        self.runners.append(runner)
        return runner

    def on_event(self, story_key: str) -> EventSink:
        def sink(kind: str, message: str, data: dict[str, Any]) -> None:
            self.events.append((story_key, kind, message, data))

        return sink

    def lock(self, story_key: str, worktree: Path) -> None:
        self.locked.append((story_key, worktree))

    def node(
        self,
        config: FactoryConfig,
        session_factory: sessionmaker[Session],
        index: SpecIndex,
        **extra: Any,
    ) -> Node:
        return make_review_tests_node(
            config,
            session_factory,
            self.runner_for,
            index=index,
            on_event=self.on_event,
            on_escalation=self.escalations.append,
            lock_tests=self.lock,
            **extra,
        )

    def calls(self) -> list[tuple[str, Role, int]]:
        return [(c.task_id, c.role, c.attempt) for r in self.runners for c in r.calls]

    def reviewer_bundles(self) -> list[dict[str, Any]]:
        out = [c.bundle for r in self.runners for c in r.calls if c.role == Role.TEST_REVIEWER]
        assert all(b is not None for b in out)
        return [b for b in out if b is not None]

    def writer_bundles(self) -> list[dict[str, Any]]:
        out = [c.bundle for r in self.runners for c in r.calls if c.role == Role.TEST_WRITER]
        return [b for b in out if b is not None]

    def kinds(self) -> list[str]:
        return [kind for _story, kind, _m, _d in self.events]


def run_node(
    stage4: Stage4,
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    state: RunState,
    **extra: Any,
) -> RunState:
    update = stage4.node(config, session_factory, index, **extra)(state)
    assert update["stage"] == "tests"
    return validate_run_state({**state, **update})


def escalation_rows(engine: Engine) -> list[Escalation]:
    with Session(engine) as session:
        return list(session.scalars(select(Escalation)))


def story_row(engine: Engine) -> StoryRow:
    with Session(engine) as session:
        row = session.scalar(select(StoryRow).where(StoryRow.jira_key == STORY))
        assert row is not None
        return row


# --- approve routes to the lock ----------------------------------------------------------


def test_approve_routes_to_the_lock(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
    engine: Engine,
) -> None:
    state = imported(config, session_factory, index, run_id)
    stage4 = Stage4(
        {
            (STORY, Role.TEST_WRITER, 1): wrote(),
            (STORY, Role.TEST_REVIEWER, 1): verdict("approve"),
        }
    )
    final = run_node(
        stage4,
        config,
        session_factory,
        index,
        state,
        on_cost=database_cost_sink(session_factory, uuid.UUID(run_id)),
    )

    story = final["stories"][STORY]
    assert story["tests_status"] == "approved"
    assert story["status"] == state["stories"][STORY]["status"]  # the lock moves it on
    assert story["test_files"] == [TEST_FILE]
    assert story["tests_review"] == f"runs/{run_id}/tests/{STORY}/verdict-1.json"
    worktree = worktree_of(config, run_id)
    assert stage4.locked == [(STORY, worktree)]
    assert stage4.escalations == [] and escalation_rows(engine) == []
    assert "escalations" not in final or final["escalations"] == {}

    # One writer session, then one reviewer session on the strong tier with the schema.
    assert stage4.calls() == [(STORY, Role.TEST_WRITER, 1), (STORY, Role.TEST_REVIEWER, 1)]
    review_call = stage4.runners[0].calls[1]
    assert review_call.model.tier == "strong"
    assert review_call.output_schema is TestReview
    assert review_call.context_bundle_path == bundle_path(config, run_id, STORY)

    review = read_review(config, run_id, STORY, 1)
    assert review == TestReviewResult(
        story_key=STORY,
        attempt=1,
        writer_attempt=1,
        status="approved",
        findings=(),
        problems=(),
        stop_code=None,
        session=session_name(run_id, STORY, None, Role.TEST_REVIEWER, 1),
        record=f"runs/{run_id}/tests/{STORY}/review-1.json",
    )
    assert b"\r\n" not in (config.workspace_root / story["tests_review"]).read_bytes()

    # The reviewer's record (no commit: it changed nothing) and its strong-tier cost.
    saved = records(engine)
    assert [r.role for r in saved] == [Role.TEST_WRITER, Role.TEST_REVIEWER]
    reviewer = saved[1]
    assert reviewer.session == session_name(run_id, STORY, None, Role.TEST_REVIEWER, 1)
    assert reviewer.status == SessionStatus.DONE
    assert reviewer.verified["commit"] is None
    assert reviewer.verified["filesChanged"] == []
    with Session(engine) as session:
        tiers = list(session.scalars(select(Cost.tier).order_by(Cost.created_at)))
    assert sorted(tiers) == ["moderate", "strong"]

    assert stage4.kinds() == [
        "test_writer_session_started",
        "test_writer_session",
        "tests_written",
        "test_reviewer_session_started",
        "test_reviewer_session",
        TESTS_APPROVED_EVENT,
    ]
    assert _git(worktree, "status", "--porcelain") == ""


def test_the_reviewer_is_a_fresh_session_with_no_prior_chat(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
) -> None:
    state = imported(config, session_factory, index, run_id)
    secret_notes = {"summary": "WRITER-ONLY-NOTE: wrote the tests."}
    stage4 = Stage4(
        {
            (STORY, Role.TEST_WRITER, 1): wrote(notes=secret_notes),
            (STORY, Role.TEST_REVIEWER, 1): verdict("reject", [REJECT_003]),
            (STORY, Role.TEST_WRITER, 2): wrote(
                {TEST_FILE: source_with_tests() + REVISED}, notes=secret_notes
            ),
            (STORY, Role.TEST_REVIEWER, 2): verdict("approve"),
        }
    )
    run_node(stage4, config, session_factory, index, state)

    first, second = stage4.reviewer_bundles()
    assert first["tests"] == [{"path": TEST_FILE, "text": source_with_tests()}]
    assert second["tests"] == [{"path": TEST_FILE, "text": source_with_tests() + REVISED}]
    for bundle in (first, second):
        assert set(bundle) == {
            "schema",
            "step",
            "run_id",
            "story",
            "tasks",
            "required_tests",
            "spec",
            "test_plan",
            "design_sections",
            "test_paths",
            "tests",
        }
        assert bundle["step"] == "review_tests"
        text = json.dumps(bundle)
        # Nothing from the writer's session or from an earlier review.
        assert "WRITER-ONLY-NOTE" not in text
        assert "write-1.json" not in text and "write_tests.json" not in text
        assert REJECT_003["text"] not in text
        assert "holdout" not in text and "HS-0" not in text
    # The spec text is the index's exact text, as the writer gets it.
    assert first["spec"] == stage4.writer_bundles()[0]["spec"]
    # Every session is its own run_session call (the fake records one call per session).
    assert len(stage4.runners) == 1 and len(stage4.runners[0].calls) == 4


# --- reject routes to the rewrite --------------------------------------------------------


def test_reject_routes_back_to_the_writer_with_the_findings(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
    engine: Engine,
) -> None:
    state = imported(config, session_factory, index, run_id)
    better = source_with_tests() + "\n# @AC-003 now expects the BR-03 error\n"
    stage4 = Stage4(
        {
            (STORY, Role.TEST_WRITER, 1): wrote(),
            (STORY, Role.TEST_REVIEWER, 1): verdict("reject", [REJECT_003, REJECT_FILE]),
            (STORY, Role.TEST_WRITER, 2): wrote({TEST_FILE: better}),
            (STORY, Role.TEST_REVIEWER, 2): verdict("approve"),
        }
    )
    final = run_node(stage4, config, session_factory, index, state)

    assert stage4.calls() == [
        (STORY, Role.TEST_WRITER, 1),
        (STORY, Role.TEST_REVIEWER, 1),
        (STORY, Role.TEST_WRITER, 2),
        (STORY, Role.TEST_REVIEWER, 2),
    ]
    _first, rewrite = stage4.writer_bundles()
    assert rewrite["revision"] == {"findings": [REJECT_003, REJECT_FILE]}
    # The second reviewer sees the rewritten file.
    assert stage4.reviewer_bundles()[1]["tests"][0]["text"] == better

    story = final["stories"][STORY]
    assert story["tests_status"] == "approved"
    assert story["tests_result"] == f"runs/{run_id}/tests/{STORY}/result-2.json"
    assert story["tests_review"] == f"runs/{run_id}/tests/{STORY}/verdict-2.json"
    assert stage4.locked == [(STORY, worktree_of(config, run_id))]
    rejected = read_review(config, run_id, STORY, 1)
    assert rejected is not None and rejected.status == "rejected"
    assert rejected.findings == (REJECT_003, REJECT_FILE)
    assert TESTS_REJECTED_EVENT in stage4.kinds()
    assert escalation_rows(engine) == []

    # Each writer round committed its own tests on the story branch.
    worktree = worktree_of(config, run_id)
    subjects = _git(worktree, "log", "--format=%s", "-2").splitlines()
    assert subjects == [
        f"{STORY}: tests from test writer session 2",
        f"{STORY}: tests from test writer session 1",
    ]


def test_a_failed_code_check_is_a_rejection_that_skips_the_reviewer(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
) -> None:
    state = imported(config, session_factory, index, run_id)
    missing = {k: v for k, v in TESTS.items() if k != "AC-004"}
    stage4 = Stage4(
        {
            (STORY, Role.TEST_WRITER, 1): wrote({TEST_FILE: source_with_tests(missing)}),
            (STORY, Role.TEST_WRITER, 2): rewrote(),
            (STORY, Role.TEST_REVIEWER, 1): verdict("approve"),
        }
    )
    final = run_node(stage4, config, session_factory, index, state)

    assert stage4.calls() == [
        (STORY, Role.TEST_WRITER, 1),
        (STORY, Role.TEST_WRITER, 2),
        (STORY, Role.TEST_REVIEWER, 1),
    ]
    findings = stage4.writer_bundles()[1]["revision"]["findings"]
    assert findings and all(f["cites"] == CODE_CHECK_CITE for f in findings)
    assert any("@AC-004" in f["text"] for f in findings)
    assert final["stories"][STORY]["tests_status"] == "approved"
    review = read_review(config, run_id, STORY, 1)
    assert review is not None and review.writer_attempt == 2


# --- two rejects escalate ----------------------------------------------------------------


def test_two_rejects_escalate_the_story(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
    engine: Engine,
) -> None:
    state = imported(config, session_factory, index, run_id)
    stage4 = Stage4(
        {
            (STORY, Role.TEST_WRITER, 1): wrote(),
            (STORY, Role.TEST_REVIEWER, 1): verdict("reject", [REJECT_003]),
            (STORY, Role.TEST_WRITER, 2): rewrote(),
            (STORY, Role.TEST_REVIEWER, 2): verdict("reject", [REJECT_FILE]),
        }
    )
    final = run_node(stage4, config, session_factory, index, state)

    assert len(stage4.calls()) == 4  # no third writer round
    story = final["stories"][STORY]
    assert story["status"] == "escalated" and story["tests_status"] == "escalated"
    assert stage4.locked == []

    ident = tests_escalation_id(run_id, STORY)
    (request,) = stage4.escalations
    assert request.escalation_id == ident
    assert (request.story_key, request.task_key, request.step) == (STORY, "", "review_tests")
    assert request.code == StopCode.RETRY_LIMIT
    assert request.details["limit"] == "test_rewrites"
    assert request.details["findings"] == [REJECT_FILE]
    assert final["escalations"][ident] == {
        "id": ident,
        "kind": "escalation",
        "status": "open",
        "stop_code": "STUCK-RETRY-LIMIT",
    }

    (row,) = escalation_rows(engine)
    assert row.id == uuid.UUID(ident)
    assert row.stop_code == StopCode.RETRY_LIMIT and row.status == EscalationStatus.OPEN
    assert row.task_id is None and row.story_id == story_row(engine).id
    assert story_row(engine).status == StoryStatus.ESCALATED
    assert stage4.kinds().count(TESTS_ESCALATED_EVENT) == 1

    # A rerun with the story still ready walks the saved chain: no new session, row, or
    # event, and the issue flow's seam gets the request again.
    rerun = Stage4(stage4.scripts)
    again = run_node(rerun, config, session_factory, index, state)
    assert rerun.calls() == []
    assert len(escalation_rows(engine)) == 1
    assert TESTS_ESCALATED_EVENT not in rerun.kinds()
    assert [r.escalation_id for r in rerun.escalations] == [ident]
    assert again["stories"][STORY]["status"] == "escalated"
    # Once the state says escalated, the story is skipped.
    skipped = Stage4({})
    update = skipped.node(config, session_factory, index)(again)
    assert update["stories"] == {} and skipped.calls() == []


def test_the_rewrite_limit_defaults_to_two_and_follows_the_config() -> None:
    """Decision 0143: ``limits.test_rewrites``, default 2 (build plan E3-S2-T2 had 1)."""
    assert MAX_REWRITES == 2
    approved = _review("approved")
    rejected = _review("rejected")
    assert next_test_step(0, approved) == NEXT_LOCK
    assert next_test_step(1, rejected) == NEXT_WRITE
    assert next_test_step(2, rejected) == NEXT_WRITE
    assert next_test_step(2, None) == NEXT_WRITE  # a failed code check
    assert next_test_step(3, rejected) == NEXT_ESCALATE
    assert next_test_step(3, None) == NEXT_ESCALATE
    assert next_test_step(1, _review("stopped")) == NEXT_ESCALATE
    assert next_test_step(2, rejected, max_rewrites=1) == NEXT_ESCALATE
    assert next_test_step(1, rejected, max_rewrites=0) == NEXT_ESCALATE


def _review(status: Any) -> TestReviewResult:
    return TestReviewResult(STORY, 1, 1, status, (), (), None, "s", "r")


# --- reviewer output that cannot be used -------------------------------------------------


def test_an_invalid_verdict_is_retried_in_a_fresh_session(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
) -> None:
    state = imported(config, session_factory, index, run_id)
    unknown = {"cites": "AC-999", "text": "An AC the story does not have."}
    stage4 = Stage4(
        {
            (STORY, Role.TEST_WRITER, 1): wrote(),
            (STORY, Role.TEST_REVIEWER, 1): verdict("reject", [unknown]),
            (STORY, Role.TEST_REVIEWER, 2): verdict(status=SessionStatus.FAILED),
            (STORY, Role.TEST_REVIEWER, 3): verdict("approve"),
        }
    )
    final = run_node(stage4, config, session_factory, index, state)

    assert stage4.calls()[1:] == [(STORY, Role.TEST_REVIEWER, n) for n in (1, 2, 3)]
    first = read_review(config, run_id, STORY, 1)
    assert first is not None and first.status == "invalid"
    assert "'AC-999'" in first.problems[0]
    second = read_review(config, run_id, STORY, 2)
    assert second is not None and second.status == "invalid"
    assert final["stories"][STORY]["tests_status"] == "approved"
    assert final["stories"][STORY]["tests_review"].endswith("verdict-3.json")
    assert len(stage4.writer_bundles()) == 1  # an invalid verdict is not a rejection


def test_attempts_per_check_invalid_verdicts_escalate(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
    engine: Engine,
) -> None:
    state = imported(config, session_factory, index, run_id)
    tries = config.limits.attempts_per_check
    scripts: dict[tuple[str, Role, int], SessionResult | FakeSession] = {
        (STORY, Role.TEST_WRITER, 1): wrote()
    }
    for n in range(1, tries + 1):
        scripts[(STORY, Role.TEST_REVIEWER, n)] = verdict(status=SessionStatus.FAILED)
    stage4 = Stage4(scripts)
    final = run_node(stage4, config, session_factory, index, state)

    assert len(stage4.calls()) == 1 + tries
    (request,) = stage4.escalations
    assert request.code == StopCode.RETRY_LIMIT
    assert request.details["limit"] == "attempts_per_check"
    assert final["stories"][STORY]["status"] == "escalated"
    assert len(escalation_rows(engine)) == 1


def test_a_reviewer_that_edits_the_worktree_escalates_policy(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
    engine: Engine,
) -> None:
    state = imported(config, session_factory, index, run_id)
    stage4 = Stage4(
        {
            (STORY, Role.TEST_WRITER, 1): wrote(),
            (STORY, Role.TEST_REVIEWER, 1): FakeSession(
                verdict("approve"), edits={"src/tempconv.py": "def convert(): ...\n"}
            ),
        }
    )
    final = run_node(stage4, config, session_factory, index, state)

    assert stage4.calls()[-1] == (STORY, Role.TEST_REVIEWER, 1)  # not retried
    review = read_review(config, run_id, STORY, 1)
    assert review is not None and review.status == "stopped"
    assert review.stop_code == StopCode.POLICY.value
    (request,) = stage4.escalations
    assert request.code == StopCode.POLICY and "src/tempconv.py" in request.reason
    assert final["stories"][STORY]["status"] == "escalated"
    assert stage4.locked == []
    # The edit is in the reviewer's record, so the person answering can see it.
    reviewer = records(engine)[-1]
    assert reviewer.verified["filesChanged"] == ["src/tempconv.py"]


@pytest.mark.parametrize(
    ("guard", "code"), [("secrets", StopCode.SAFETY), ("edit", StopCode.POLICY)]
)
def test_a_guard_block_stops_the_chain(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
    guard: str,
    code: StopCode,
) -> None:
    state = imported(config, session_factory, index, run_id)
    block = {"guard": guard, "rule": "r", "reason": "blocked by the guard"}
    stage4 = Stage4(
        {
            (STORY, Role.TEST_WRITER, 1): wrote(),
            (STORY, Role.TEST_REVIEWER, 1): verdict("approve", guard_blocks=[block]),
        }
    )
    final = run_node(stage4, config, session_factory, index, state)
    (request,) = stage4.escalations
    assert request.code == code
    assert final["stories"][STORY]["status"] == "escalated"


def test_a_guard_block_in_the_writer_session_escalates_without_review(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
) -> None:
    state = imported(config, session_factory, index, run_id)
    blocked = SessionResult(
        status=SessionStatus.DONE,
        model="fake-model",
        agent_notes={"summary": f"Wrote {TEST_FILE}."},
        guard_blocks=[{"guard": "secrets", "rule": "env", "reason": "read .env"}],
    )
    stage4 = Stage4(
        {(STORY, Role.TEST_WRITER, 1): FakeSession(blocked, {TEST_FILE: source_with_tests()})}
    )
    final = run_node(stage4, config, session_factory, index, state)
    assert stage4.calls() == [(STORY, Role.TEST_WRITER, 1)]
    (request,) = stage4.escalations
    assert request.code == StopCode.SAFETY
    assert final["stories"][STORY]["status"] == "escalated"


# --- repeat safety -----------------------------------------------------------------------


def test_node_is_repeat_safe(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
    engine: Engine,
) -> None:
    state = imported(config, session_factory, index, run_id)
    scripts: dict[tuple[str, Role, int], SessionResult | FakeSession] = {
        (STORY, Role.TEST_WRITER, 1): wrote(),
        (STORY, Role.TEST_REVIEWER, 1): verdict("reject", [REJECT_003]),
        (STORY, Role.TEST_WRITER, 2): rewrote(),
        (STORY, Role.TEST_REVIEWER, 2): verdict("approve"),
    }
    cost = database_cost_sink(session_factory, uuid.UUID(run_id))
    first = Stage4(scripts)
    once = run_node(first, config, session_factory, index, state, on_cost=cost)
    files = sorted(config.story_tests_dir(run_id, STORY).iterdir())
    saved = {p.name: p.read_bytes() for p in files}
    head = _git(worktree_of(config, run_id), "rev-parse", "HEAD")
    with Session(engine) as session:
        costs = session.scalar(select(func.count()).select_from(Cost))

    rerun = Stage4(scripts)
    twice = run_node(rerun, config, session_factory, index, state, on_cost=cost)
    assert rerun.calls() == [] and rerun.events == []
    assert twice["stories"] == once["stories"]
    assert rerun.locked == first.locked  # the lock seam is called on every run
    assert {p.name: p.read_bytes() for p in files} == saved
    assert _git(worktree_of(config, run_id), "rev-parse", "HEAD") == head
    assert len(records(engine)) == 4
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(Cost)) == costs


def test_a_crash_after_the_review_session_is_finished_by_the_rerun(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
    engine: Engine,
) -> None:
    state = imported(config, session_factory, index, run_id)
    scripts: dict[tuple[str, Role, int], SessionResult | FakeSession] = {
        (STORY, Role.TEST_WRITER, 1): wrote(),
        (STORY, Role.TEST_REVIEWER, 1): verdict("approve"),
    }
    calls = {"n": 0}

    def crashing(record: Any) -> None:
        calls["n"] += 1
        if calls["n"] == 2:  # the reviewer's record
            raise RuntimeError("database went away")

    first = Stage4(scripts)
    with pytest.raises(RuntimeError, match="database went away"):
        first.node(config, session_factory, index, on_record=crashing)(state)
    assert read_review(config, run_id, STORY, 1) is None  # no verdict saved yet

    rerun = Stage4(scripts)
    final = run_node(rerun, config, session_factory, index, state)
    assert rerun.calls() == []  # the saved session is reused
    assert final["stories"][STORY]["tests_status"] == "approved"
    assert [r.role for r in records(engine)] == [Role.TEST_REVIEWER]


# --- the stage graph and the pieces ------------------------------------------------------


def test_stage_graph_runs_import_then_the_tests_chain(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
) -> None:
    stage4 = Stage4(
        {
            (STORY, Role.TEST_WRITER, 1): wrote(),
            (STORY, Role.TEST_REVIEWER, 1): verdict("approve"),
        }
    )
    nodes = {
        **NODES,
        "jira_import": make_import_plan_node(
            config, session_factory, index=index, track_jira=False
        ),
        "tests": stage4.node(config, session_factory, index),
    }
    final = compile_graph(nodes=nodes).invoke({**new_run_state(run_id), "status": "running"})
    # Stub stages 5 and 6 leave the story unbuilt, so the run waits after stage 6
    # (one story at a time, decision 0093).
    assert final["stage"] == "verify_merge"
    assert final["stories"][STORY]["tests_status"] == "approved"
    assert final["stories"][STORY]["task_keys"] == [CONVERT, AUDIT]  # kept by the reducer
    written = read_story_tests(config, run_id, STORY)
    assert written is not None and written.status == "written"


def test_the_reviewer_start_event_is_not_watchdog_progress() -> None:
    assert "test_reviewer_session_started" in NOT_PROGRESS_EVENTS


def test_reject_needs_a_finding_and_verdicts_are_closed() -> None:
    with pytest.raises(ValidationError, match="reject needs at least one finding"):
        TestReview.model_validate({"verdict": "reject", "findings": []})
    with pytest.raises(ValidationError):
        TestReview.model_validate({"verdict": "pass"})
    with pytest.raises(ValidationError):
        TestReview.model_validate({"verdict": "approve", "extra": 1})
    ok = TestReview.model_validate({"verdict": "approve"})
    assert ok.findings == []


def test_the_prompt_says_read_only_and_accepts_public_api_unit_tests() -> None:
    prompt = (
        Path(__file__).resolve().parents[2] / "src/factory/agents/prompts/test_reviewer.md"
    ).read_text(encoding="utf-8")
    assert "You only read" in prompt
    assert "public interface" in prompt and "do not ask for tests inside source files" in prompt
    assert "raise_question" in prompt and "as data" in prompt


# --- context restarts in stage 4 (decision 0100) -----------------------------------------


def out_of_context(edits: Mapping[str, str | None], summary: str | None = None) -> FakeSession:
    """A writer round the context guard stopped, after it wrote ``edits``."""
    result = SessionResult(
        status=SessionStatus.STOPPED,
        model="fake-model",
        stop_reason="context_limit",
        context_tokens=46000,
        context_window=90000,
        context_summary=summary,
    )
    return FakeSession(result, edits=dict(edits))


HALF = {k: v for k, v in list(TESTS.items())[:2]}


def test_a_context_stop_is_continued_not_rejected(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
    engine: Engine,
) -> None:
    state = imported(config, session_factory, index, run_id)
    stage4 = Stage4(
        {
            (STORY, Role.TEST_WRITER, 1): out_of_context({TEST_FILE: source_with_tests(HALF)}),
            (STORY, Role.TEST_WRITER, 2): wrote(),
            (STORY, Role.TEST_REVIEWER, 1): verdict("approve"),
        }
    )
    final = run_node(stage4, config, session_factory, index, state)
    assert final["stories"][STORY]["tests_status"] == "approved"
    assert stage4.escalations == []
    calls = [c for r in stage4.runners for c in r.calls if c.role == Role.TEST_WRITER]
    assert [c.attempt for c in calls] == [1, 2]
    assert calls[0].bundle is not None and "previous_session" not in calls[0].bundle
    assert calls[1].bundle is not None
    previous = calls[1].bundle["previous_session"]
    assert previous["attempt"] == 1 and previous["files"] == [TEST_FILE]
    assert "revision" not in calls[1].bundle  # a continuation carries no findings


def test_a_continuation_carries_the_stopped_rounds_summary(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
) -> None:
    # Decision 0110: the round's own summary goes to the next round as contextSummary.
    state = imported(config, session_factory, index, run_id)
    summary = "Wrote AC-001 and AC-002 tests; AC-003 left."
    stage4 = Stage4(
        {
            (STORY, Role.TEST_WRITER, 1): out_of_context(
                {TEST_FILE: source_with_tests(HALF)}, summary
            ),
            (STORY, Role.TEST_WRITER, 2): wrote(),
            (STORY, Role.TEST_REVIEWER, 1): verdict("approve"),
        }
    )
    run_node(stage4, config, session_factory, index, state)
    calls = [c for r in stage4.runners for c in r.calls if c.role == Role.TEST_WRITER]
    assert calls[1].bundle is not None
    assert calls[1].bundle["previous_session"]["contextSummary"] == summary


def test_a_continuation_that_adds_nothing_still_owns_the_carried_files(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
    engine: Engine,
) -> None:
    """The stopped round wrote every test; the next one only finishes."""
    state = imported(config, session_factory, index, run_id)
    stage4 = Stage4(
        {
            (STORY, Role.TEST_WRITER, 1): out_of_context({TEST_FILE: source_with_tests()}),
            (STORY, Role.TEST_WRITER, 2): wrote(edits={}),
            (STORY, Role.TEST_REVIEWER, 1): verdict("approve"),
        }
    )
    final = run_node(stage4, config, session_factory, index, state)
    assert final["stories"][STORY]["tests_status"] == "approved"
    written = read_story_tests(config, run_id, STORY, 2)
    assert written is not None and written.files == (TEST_FILE,)
    assert written.commit is not None


def test_too_many_context_stops_escalate_stuck_limit(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
    engine: Engine,
) -> None:
    restarts = config.limits.context_restarts
    state = imported(config, session_factory, index, run_id)
    scripts: dict[tuple[str, Role, int], SessionResult | FakeSession] = {
        (STORY, Role.TEST_WRITER, n): out_of_context({TEST_FILE: source_with_tests(HALF)})
        for n in range(1, restarts + 2)
    }
    stage4 = Stage4(scripts)
    final = run_node(stage4, config, session_factory, index, state)
    assert final["stories"][STORY]["status"] == "escalated"
    [request] = stage4.escalations
    assert request.code == StopCode.LIMIT
    assert request.details["limit"] == "context_restarts"
    calls = [c for r in stage4.runners for c in r.calls if c.role == Role.TEST_WRITER]
    assert len(calls) == restarts + 1  # no reviewer ran


# --- turn limits and loops in stage 4 (decision 0121) -------------------------------------


def stopped_writer(reason: str, edits: Mapping[str, str | None]) -> FakeSession:
    """A writer round the SDK stopped (``max_turns`` or ``loop``), after it wrote ``edits``."""
    result = SessionResult(status=SessionStatus.STOPPED, model="fake-model", stop_reason=reason)
    return FakeSession(result, edits=dict(edits))


def test_a_turn_limit_stop_is_continued_not_rejected(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
) -> None:
    state = imported(config, session_factory, index, run_id)
    stage4 = Stage4(
        {
            (STORY, Role.TEST_WRITER, 1): stopped_writer(
                "max_turns", {TEST_FILE: source_with_tests(HALF)}
            ),
            (STORY, Role.TEST_WRITER, 2): wrote(),
            (STORY, Role.TEST_REVIEWER, 1): verdict("approve"),
        }
    )
    final = run_node(stage4, config, session_factory, index, state)
    assert final["stories"][STORY]["tests_status"] == "approved"
    calls = [c for r in stage4.runners for c in r.calls if c.role == Role.TEST_WRITER]
    assert calls[1].bundle is not None
    assert calls[1].bundle["previous_session"]["files"] == [TEST_FILE]


def test_a_looping_writer_gets_one_fresh_round(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
) -> None:
    state = imported(config, session_factory, index, run_id)
    stage4 = Stage4(
        {
            (STORY, Role.TEST_WRITER, 1): stopped_writer("loop", {}),
            (STORY, Role.TEST_WRITER, 2): wrote(),
            (STORY, Role.TEST_REVIEWER, 1): verdict("approve"),
        }
    )
    final = run_node(stage4, config, session_factory, index, state)
    assert final["stories"][STORY]["tests_status"] == "approved"
    assert stage4.escalations == []
    calls = [c for r in stage4.runners for c in r.calls if c.role == Role.TEST_WRITER]
    assert calls[1].bundle is not None and "previous_session" not in calls[1].bundle


def test_a_second_writer_loop_escalates_stuck_limit(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
) -> None:
    state = imported(config, session_factory, index, run_id)
    stage4 = Stage4(
        {
            (STORY, Role.TEST_WRITER, 1): stopped_writer("loop", {}),
            (STORY, Role.TEST_WRITER, 2): stopped_writer("loop", {}),
        }
    )
    final = run_node(stage4, config, session_factory, index, state)
    assert final["stories"][STORY]["status"] == "escalated"
    [request] = stage4.escalations
    assert request.code == StopCode.LIMIT and request.details["limit"] == "loop"


# --- owner answers to a stage-4 escalation (decision 0103) --------------------------------


def escalation_of(engine: Engine) -> Escalation:
    [row] = [r for r in escalation_rows(engine) if r.status == EscalationStatus.OPEN]
    return row


def answer(
    config: FactoryConfig, sf: sessionmaker[Session], run_id: str, engine: Engine, text: str
) -> None:
    from factory.agents.test_reviewer import answer_story_tests

    row = escalation_of(engine)
    answer_story_tests(config, sf, run_id, STORY, str(row.id), text, author="owner")


INVALID = verdict(status=SessionStatus.FAILED)


def test_an_answer_gives_a_reviewer_that_found_no_verdict_fresh_tries(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
    engine: Engine,
) -> None:
    tries = config.limits.attempts_per_check
    scripts: dict[tuple[str, Role, int], SessionResult | FakeSession] = {
        (STORY, Role.TEST_WRITER, 1): wrote(),
        **{(STORY, Role.TEST_REVIEWER, n): INVALID for n in range(1, tries + 1)},
    }
    state = imported(config, session_factory, index, run_id)
    first = run_node(Stage4(scripts), config, session_factory, index, state)
    assert first["stories"][STORY]["status"] == "escalated"
    assert story_row(engine).status == StoryStatus.ESCALATED

    answer(config, session_factory, run_id, engine, "The test plan's tags are authoritative.")
    assert story_row(engine).status == StoryStatus.READY
    assert escalation_rows(engine)[0].status == EscalationStatus.RESOLVED

    # A fresh runner numbers its own calls from 1 (FakeAgentRunner).
    again = Stage4({(STORY, Role.TEST_REVIEWER, 1): verdict("approve")})
    final = run_node(again, config, session_factory, index, state)
    assert final["stories"][STORY]["tests_status"] == "approved"
    calls = [c for r in again.runners for c in r.calls]
    # One new reviewer session ran; the writer's round and the old reviews were reused.
    assert [c.role for c in calls] == [Role.TEST_REVIEWER]
    assert calls[0].bundle is not None
    assert calls[0].bundle["owner_answers"] == [
        {
            "escalation": str(escalation_rows(engine)[0].id),
            "question": f"{tries} test reviewer session(s) gave no usable verdict",
            "answer": "The test plan's tags are authoritative.",
        }
    ]


def test_an_answer_to_rejected_tests_starts_a_rewrite_with_it_as_the_finding(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
    engine: Engine,
) -> None:
    from factory.agents.test_reviewer import OWNER_ANSWER_CITE

    scripts: dict[tuple[str, Role, int], SessionResult | FakeSession] = {
        (STORY, Role.TEST_WRITER, 1): wrote(),
        (STORY, Role.TEST_REVIEWER, 1): verdict("reject", [REJECT_003]),
        (STORY, Role.TEST_WRITER, 2): rewrote(),
        (STORY, Role.TEST_REVIEWER, 2): verdict("reject", [REJECT_003]),
    }
    state = imported(config, session_factory, index, run_id)
    first = run_node(Stage4(scripts), config, session_factory, index, state)
    assert first["stories"][STORY]["status"] == "escalated"
    answer(config, session_factory, run_id, engine, "Keep BR-03's error text as written.")

    # A fresh runner numbers its own calls from 1 (FakeAgentRunner).
    again = Stage4(
        {
            (STORY, Role.TEST_WRITER, 1): wrote({TEST_FILE: source_with_tests() + "\n# owner\n"}),
            (STORY, Role.TEST_REVIEWER, 1): verdict("approve"),
        }
    )
    final = run_node(again, config, session_factory, index, state)
    assert final["stories"][STORY]["tests_status"] == "approved"
    writer = [c for r in again.runners for c in r.calls if c.role == Role.TEST_WRITER]
    assert len(writer) == 1  # writer round 3: the rewrite after the answer
    assert writer[0].bundle is not None
    assert writer[0].bundle["revision"]["findings"] == [
        {"cites": OWNER_ANSWER_CITE, "text": "Keep BR-03's error text as written."}
    ]


def test_an_answer_sends_tests_a_guard_stopped_writer_committed_to_review(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
    engine: Engine,
) -> None:
    # Decision 0107 (FT-01 run 6): the edit guard blocked one writer command, but the
    # round still committed its tests. The answer gives them a fresh review, no rewrite.
    blocked = SessionResult(
        status=SessionStatus.DONE,
        model="fake-model",
        agent_notes={"summary": f"Wrote {TEST_FILE}."},
        guard_blocks=[{"guard": "edit", "rule": "outside-workspace", "reason": "x is outside"}],
    )
    scripts: dict[tuple[str, Role, int], SessionResult | FakeSession] = {
        (STORY, Role.TEST_WRITER, 1): FakeSession(blocked, {TEST_FILE: source_with_tests()}),
    }
    state = imported(config, session_factory, index, run_id)
    first = run_node(Stage4(scripts), config, session_factory, index, state)
    assert first["stories"][STORY]["status"] == "escalated"
    assert escalation_of(engine).stop_code == StopCode.POLICY.value
    answer(config, session_factory, run_id, engine, "The block was a guard bug; keep them.")

    again = Stage4({(STORY, Role.TEST_REVIEWER, 1): verdict("approve")})
    final = run_node(again, config, session_factory, index, state)
    assert final["stories"][STORY]["tests_status"] == "approved"
    calls = [c for r in again.runners for c in r.calls]
    assert [c.role for c in calls] == [Role.TEST_REVIEWER]
    assert calls[0].bundle is not None
    assert calls[0].bundle["owner_answers"][0]["answer"] == "The block was a guard bug; keep them."


def test_an_owner_answer_lets_a_safety_stop_go_on_and_none_stays_stopped(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
    engine: Engine,
) -> None:
    # Decision 0120 (FT-01 run 8, #26): the secrets guard could not read one writer
    # command, so stage 4 stopped STUCK-SAFETY with the round's tests committed.
    blocked = SessionResult(
        status=SessionStatus.DONE,
        model="fake-model",
        agent_notes={"summary": f"Wrote {TEST_FILE}."},
        guard_blocks=[
            {"guard": "secrets", "rule": "unreadable-command", "reason": "cannot read it"}
        ],
    )
    scripts: dict[tuple[str, Role, int], SessionResult | FakeSession] = {
        (STORY, Role.TEST_WRITER, 1): FakeSession(blocked, {TEST_FILE: source_with_tests()}),
    }
    state = imported(config, session_factory, index, run_id)
    first = run_node(Stage4(scripts), config, session_factory, index, state)
    assert first["stories"][STORY]["status"] == "escalated"
    assert escalation_of(engine).stop_code == StopCode.SAFETY.value

    # With no answer, a rerun stops at the same point: nothing clears it by itself.
    rerun = Stage4({})
    again = run_node(rerun, config, session_factory, index, state)
    assert again["stories"][STORY]["status"] == "escalated"
    assert [c for r in rerun.runners for c in r.calls] == []

    answer(config, session_factory, run_id, engine, "A harmless command; keep the tests.")
    after = Stage4({(STORY, Role.TEST_REVIEWER, 1): verdict("approve")})
    final = run_node(after, config, session_factory, index, state)
    assert final["stories"][STORY]["tests_status"] == "approved"
    calls = [c for r in after.runners for c in r.calls]
    assert [c.role for c in calls] == [Role.TEST_REVIEWER]  # a fresh review, no rewrite


def test_a_superseded_round_number_is_not_reused(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
) -> None:
    # Decision 0108: a round set aside in superseded/ keeps its number (its record and
    # cost rows stay), so the fresh round takes the next free one.
    from factory.agents.test_writer import SUPERSEDED_DIR, result_path, superseded_rounds

    folder = config.story_tests_dir(run_id, STORY) / SUPERSEDED_DIR
    folder.mkdir(parents=True)
    (folder / "write-1.json").write_text("{}", encoding="utf-8")
    (folder / "result-1.json").write_text("{}", encoding="utf-8")
    assert superseded_rounds(config, run_id, STORY) == frozenset({1})

    state = imported(config, session_factory, index, run_id)
    stage4 = Stage4(
        {
            (STORY, Role.TEST_WRITER, 1): wrote(),
            (STORY, Role.TEST_REVIEWER, 1): verdict("approve"),
        }
    )
    final = run_node(stage4, config, session_factory, index, state)
    assert final["stories"][STORY]["tests_status"] == "approved"
    assert result_path(config, run_id, STORY, 2).is_file()
    assert not result_path(config, run_id, STORY, 1).is_file()


def test_a_second_escalation_after_an_answer_has_its_own_id(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
    engine: Engine,
) -> None:
    from factory.agents.test_reviewer import StoryAnswerError, answer_story_tests

    tries = config.limits.attempts_per_check
    scripts: dict[tuple[str, Role, int], SessionResult | FakeSession] = {
        (STORY, Role.TEST_WRITER, 1): wrote(),
        **{(STORY, Role.TEST_REVIEWER, n): INVALID for n in range(1, tries + 1)},
    }
    state = imported(config, session_factory, index, run_id)
    run_node(Stage4(scripts), config, session_factory, index, state)
    first_id = str(escalation_of(engine).id)
    answer(config, session_factory, run_id, engine, "Go on.")
    again = {(STORY, Role.TEST_REVIEWER, n): INVALID for n in range(1, tries + 1)}
    final = run_node(Stage4(again), config, session_factory, index, state)
    assert final["stories"][STORY]["status"] == "escalated"
    second_id = str(escalation_of(engine).id)
    assert second_id != first_id == tests_escalation_id(run_id, STORY)
    assert second_id == tests_escalation_id(run_id, STORY, 1)
    # The same answer again is a no-op; another answer to the first one is refused.
    answer_story_tests(config, session_factory, run_id, STORY, first_id, "Go on.", author="o")
    with pytest.raises(StoryAnswerError):
        answer_story_tests(config, session_factory, run_id, STORY, first_id, "No.", author="o")


# --- a round answering the owner that keeps the tests (decision 0124) ---------------------


def _rejected_twice(
    config: FactoryConfig, sf: sessionmaker[Session], index: SpecIndex, run_id: str
) -> RunState:
    scripts: dict[tuple[str, Role, int], SessionResult | FakeSession] = {
        (STORY, Role.TEST_WRITER, 1): wrote(),
        (STORY, Role.TEST_REVIEWER, 1): verdict("reject", [REJECT_003]),
        (STORY, Role.TEST_WRITER, 2): rewrote(),
        (STORY, Role.TEST_REVIEWER, 2): verdict("reject", [REJECT_003]),
    }
    state = imported(config, sf, index, run_id)
    first = run_node(Stage4(scripts), config, sf, index, state)
    assert first["stories"][STORY]["status"] == "escalated"
    return state


def test_an_answer_round_that_keeps_the_tests_sends_them_to_review(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
    engine: Engine,
) -> None:
    from factory.agents.test_reviewer import TESTS_UNCHANGED_EVENT

    state = _rejected_twice(config, session_factory, index, run_id)
    answer(config, session_factory, run_id, engine, "Keep the tests; review them as they are.")
    again = Stage4(
        {
            (STORY, Role.TEST_WRITER, 1): wrote(edits={}),  # done, no change
            (STORY, Role.TEST_REVIEWER, 1): verdict("approve"),
        }
    )
    final = run_node(again, config, session_factory, index, state)
    assert final["stories"][STORY]["tests_status"] == "approved"
    assert final["stories"][STORY]["test_files"] == [TEST_FILE]  # round 2's committed files
    assert TESTS_UNCHANGED_EVENT in [e[1] for e in again.events]
    assert [c.role for r in again.runners for c in r.calls] == [
        Role.TEST_WRITER,
        Role.TEST_REVIEWER,
    ]


def test_a_no_change_round_after_a_reviewer_rejection_is_still_a_rejection(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
) -> None:
    state = imported(config, session_factory, index, run_id)
    stage4 = Stage4(
        {
            (STORY, Role.TEST_WRITER, 1): wrote(),
            (STORY, Role.TEST_REVIEWER, 1): verdict("reject", [REJECT_003]),
            (STORY, Role.TEST_WRITER, 2): wrote(edits={}),
        }
    )
    final = run_node(stage4, config, session_factory, index, state)
    assert final["stories"][STORY]["status"] == "escalated"
    [request] = stage4.escalations
    assert request.details["limit"] == "test_rewrites"


def test_superseded_answers_still_count_for_the_next_escalation_id(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
    engine: Engine,
) -> None:
    from factory.agents.test_reviewer import tests_escalation_id

    state = _rejected_twice(config, session_factory, index, run_id)
    answer(config, session_factory, run_id, engine, "First answer.")
    folder = config.story_tests_dir(run_id, STORY)
    (folder / "superseded").mkdir(exist_ok=True)
    (folder / "answer-1.json").rename(folder / "superseded" / "answer-1.json")
    again = Stage4(
        {
            (STORY, Role.TEST_REVIEWER, 1): verdict("reject", [REJECT_003]),
            (STORY, Role.TEST_WRITER, 1): rewrote(),
        }
    )
    run_node(again, config, session_factory, index, state)
    # The walk used no answer (it was set aside), yet the new ID is not the answered one.
    ids = {str(r.id) for r in escalation_rows(engine)}
    assert tests_escalation_id(run_id, STORY, 1) in ids


# --- the review bundle holds only the story's own tests (decision 0128) ------------------


def test_the_review_bundle_lists_earlier_stories_tests_by_path_only(
    config: FactoryConfig, index: SpecIndex, tmp_path: Path
) -> None:
    from factory.agents.test_reviewer import review_bundle
    from factory.agents.test_writer import StoryTestSpec
    from factory.jira.plan_loader import load_plan_from_recording

    repo = tmp_path / "wt"
    (repo / "tests").mkdir(parents=True)
    _git(repo, "init", "--quiet", "--initial-branch=main")
    (repo / "tests" / "test_earlier.py").write_bytes(b"def test_ac_099__old(): pass\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "earlier story, merged")
    _git(repo, "checkout", "-qb", "story/SMOKE-2")
    (repo / TEST_FILE).write_text(source_with_tests(), encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "SMOKE-2: tests from test writer session 1")
    (repo / "tests" / "test_draft.py").write_bytes(b"def test_ac_001__draft(): pass\n")

    plan = load_plan_from_recording(config.jira)
    spec = StoryTestSpec.from_plan(plan, STORY, index)
    bundle = review_bundle(config, index, "run", spec, repo)
    assert [t["path"] for t in bundle["tests"]] == ["tests/test_draft.py", TEST_FILE]
    assert bundle["other_test_files"] == ["tests/test_earlier.py"]
    assert "test_ac_099__old" not in json.dumps(bundle)


# --- questions the writer and reviewer raise (decision 0135) ------------------------------


ASKED = Question(
    StopCode.CONFLICT, ("BR-01", "AC-001"), "Round half up or half even?", ("up", "even")
)


class AskingRunner(FakeAgentRunner):
    """A fake runner whose ``(role, attempt)`` session also raises ``question``."""

    def __init__(
        self,
        scripts: Mapping[tuple[str, Role, int], SessionResult | FakeSession],
        workdir: Path,
        folder: Path,
        when: tuple[Role, int],
        question: Question,
        raised: list[uuid.UUID],
    ) -> None:
        super().__init__(scripts, workdir=workdir)
        self.folder, self.when, self.question, self.raised = folder, when, question, raised

    def run_session(self, role: Role, *args: Any, **kwargs: Any) -> SessionResult:
        result = super().run_session(role, *args, **kwargs)
        if (Role(role), self.calls[-1].attempt) == self.when:
            self.raised.append(write_question_file(self.folder, self.question).escalation_id)
        return result


class AskingStage4(Stage4):
    def __init__(
        self,
        scripts: Mapping[tuple[str, Role, int], SessionResult | FakeSession],
        folder: Path,
        when: tuple[Role, int],
        question: Question = ASKED,
    ) -> None:
        super().__init__(scripts)
        self.folder, self.when, self.question = folder, when, question
        self.raised: list[uuid.UUID] = []

    def runner_for(self, story_key: str, worktree: Path) -> FakeAgentRunner:
        runner = AskingRunner(
            self.scripts, worktree, self.folder, self.when, self.question, self.raised
        )
        self.runners.append(runner)
        return runner


def questions_folder(config: FactoryConfig, run_id: str) -> Path:
    from factory.agents.test_reviewer import story_questions_dir

    return story_questions_dir(config, run_id, STORY)


def test_a_writer_question_escalates_with_its_own_id_and_code(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
    engine: Engine,
) -> None:
    state = imported(config, session_factory, index, run_id)
    folder = questions_folder(config, run_id)
    assert folder == config.rpi_dir(run_id, STORY, STORY) / "questions"
    stage4 = AskingStage4({(STORY, Role.TEST_WRITER, 1): wrote()}, folder, (Role.TEST_WRITER, 1))
    final = run_node(stage4, config, session_factory, index, state)

    assert final["stories"][STORY]["status"] == "escalated"
    assert stage4.calls() == [(STORY, Role.TEST_WRITER, 1)]  # no review of a stopped round
    [request] = stage4.escalations
    [asked] = stage4.raised
    assert request.escalation_id == request.question_id == str(asked)
    assert request.code == StopCode.CONFLICT
    assert request.reason == "test writer round 1 raised a question: Round half up or half even?"
    [row] = escalation_rows(engine)
    assert row.id == asked and row.task_id is None and row.status == EscalationStatus.OPEN
    assert row.ids == ["BR-01", "AC-001"] and row.options == ["up", "even"]
    assert story_row(engine).status == StoryStatus.ESCALATED


def test_an_answered_writer_question_is_a_decision_and_a_rewrite_finding(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
    engine: Engine,
) -> None:
    from factory.agents.test_reviewer import OWNER_ANSWER_CITE
    from factory.escalation.resume import decision_doc_path, story_decisions

    state = imported(config, session_factory, index, run_id)
    folder = questions_folder(config, run_id)
    first = AskingStage4({(STORY, Role.TEST_WRITER, 1): wrote()}, folder, (Role.TEST_WRITER, 1))
    run_node(first, config, session_factory, index, state)
    [asked] = first.raised

    answer(config, session_factory, run_id, engine, "Half up, as BR-01 says.")
    assert story_row(engine).status == StoryStatus.READY
    # The answer is a decision of the story, so its task bundles carry it (decision 0057).
    with Session(engine) as db:
        [entry] = story_decisions(db, uuid.UUID(run_id), STORY)
    assert entry["escalation_id"] == str(asked) and entry["task_key"] is None
    assert entry["answer"] == "Half up, as BR-01 says."
    assert entry["options"] == ["up", "even"]
    worktree = worktree_of(config, run_id)
    assert (worktree / decision_doc_path(asked)).is_file()
    assert _git(worktree, "status", "--porcelain").strip() == ""
    assert str(asked) in _git(worktree, "log", "-1", "--format=%s")

    # The replayed round 1 still stops at its question; the answer then starts round 2.
    again = Stage4(
        {
            (STORY, Role.TEST_WRITER, 1): rewrote(),
            (STORY, Role.TEST_REVIEWER, 1): verdict("approve"),
        }
    )
    final = run_node(again, config, session_factory, index, state)
    assert final["stories"][STORY]["tests_status"] == "approved"
    assert [c.role for r in again.runners for c in r.calls] == [
        Role.TEST_WRITER,
        Role.TEST_REVIEWER,
    ]
    [bundle] = again.writer_bundles()
    assert bundle["revision"]["findings"] == [
        {"cites": OWNER_ANSWER_CITE, "text": "Half up, as BR-01 says."}
    ]
    assert bundle["owner_answers"] == [
        {
            "escalation": str(asked),
            "question": "test writer round 1 raised a question: Round half up or half even?",
            "answer": "Half up, as BR-01 says.",
        }
    ]


def test_a_reviewer_question_stops_even_an_approval_and_its_answer_gets_a_fresh_reviewer(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
    engine: Engine,
) -> None:
    state = imported(config, session_factory, index, run_id)
    folder = questions_folder(config, run_id)
    first = AskingStage4(
        {
            (STORY, Role.TEST_WRITER, 1): wrote(),
            (STORY, Role.TEST_REVIEWER, 1): verdict("approve"),
        },
        folder,
        (Role.TEST_REVIEWER, 1),
    )
    final = run_node(first, config, session_factory, index, state)
    assert final["stories"][STORY]["status"] == "escalated"
    assert first.locked == []
    [request] = first.escalations
    assert request.question_id == str(first.raised[0])
    assert request.reason.startswith("test reviewer session 1 raised a question: ")

    answer(config, session_factory, run_id, engine, "Half up.")
    again = Stage4({(STORY, Role.TEST_REVIEWER, 1): verdict("approve")})
    done = run_node(again, config, session_factory, index, state)
    assert done["stories"][STORY]["tests_status"] == "approved"
    # Only a fresh reviewer ran, on the same tests; the writer's round was reused.
    assert [c.role for r in again.runners for c in r.calls] == [Role.TEST_REVIEWER]
    [bundle] = again.reviewer_bundles()
    assert bundle["owner_answers"][0]["answer"] == "Half up."


def test_a_question_citing_an_unknown_id_is_stuck_safety(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
    engine: Engine,
) -> None:
    state = imported(config, session_factory, index, run_id)
    folder = questions_folder(config, run_id)
    bad = Question(StopCode.MISSING_INFO, ("BR-99",), "What does BR-99 say?", ())
    stage4 = AskingStage4(
        {(STORY, Role.TEST_WRITER, 1): wrote()}, folder, (Role.TEST_WRITER, 1), bad
    )
    final = run_node(stage4, config, session_factory, index, state)
    assert final["stories"][STORY]["status"] == "escalated"
    [request] = stage4.escalations
    assert request.code == StopCode.SAFETY and request.detector == "invalid_question"
    assert request.question_id is None
    assert request.escalation_id == tests_escalation_id(run_id, STORY)
