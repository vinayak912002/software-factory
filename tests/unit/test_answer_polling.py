"""Answer polling on escalation, plan-approval, and release issues (E2-S4-T3; decision 0055).

Dry-run issues are the JSON files ``create_*`` writes; live issues are served by
``fake_github`` and read through the real PyGithub client.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fake_github import BOT, FakeGithubState, fake_github
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import Engine, create_engine, event, select
from sqlalchemy.orm import Session, sessionmaker
from test_github_dry_run import NOW, RUN, STORY, TASK, approval_spec, release_spec, retry_spec
from test_github_live import make_config, repo_for
from test_rpi_chain import (  # noqa: F401  (pytest fixtures used by name)
    KEY,
    PLAN,
    Harness,
    config,
    dirs,
    index,
    make_task,
    pack,
    scripts,
)

from factory.config import FactoryConfig
from factory.db import metadata
from factory.db.models import PlanReview, Reviewer, Risk, Verdict
from factory.db.models import Run as RunRow
from factory.db.models import Story as StoryRow
from factory.db.models import Task as TaskRow
from factory.escalation.github_issues import (
    GithubUnavailableError,
    IssueKind,
    create_escalation_issue,
    create_plan_approval_issue,
    create_release_issue,
    plan_approval_issue_path,
)
from factory.escalation.poll import (
    ANSWER_EVENT,
    IGNORED_EVENT,
    PLAN_APPROVAL_ISSUE_EVENT,
    PLAN_APPROVAL_NOTIFIED_EVENT,
    REMINDER_EVENT,
    REMINDER_MARKER,
    AnswerNotReceivedError,
    PlanApprovalGate,
    check_issue,
    parse_answer,
    plan_notification_path,
    poll_for_answer,
    read_issue,
)
from factory.graph.builder import compile_rpi_graph
from factory.rpi.nodes import OwnerApproval, PlanApprovalRequest, make_rpi_nodes
from factory.rpi.schemas import CritiqueVerdict, ImplementationPlan

OWNER = "owner-gh"
APPROVER = "approver-gh"
Events = list[tuple[str, str, dict[str, Any]]]


@pytest.fixture
def cfg(tmp_path: Path) -> FactoryConfig:
    """Dry-run config: owner ``owner-gh``, approver ``approver-gh``, reminders every 30 min."""
    return make_config(tmp_path, dry_run=True)


def read(path: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def edit(path: Path, **changes: Any) -> None:
    """Change the dry-run file as the owner would by hand."""
    data = read(path)
    data.update(changes)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def answered(path: Path, author: str, body: str, *, close: bool = True) -> None:
    edit(path, answer={"author": author, "body": body}, state="closed" if close else "open")


def escalation(cfg: FactoryConfig) -> Path:
    return create_escalation_issue(retry_spec(), cfg, now=NOW)


def recorder() -> tuple[Events, Any]:
    events: Events = []
    return events, lambda kind, message, data: events.append((kind, message, data))


# --- the answer forms -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "body", "expected"),
    [
        ("escalation", "Answer: use 7 days", (None, "use 7 days")),
        ("escalation", "  Answer:   use 7 days \n", (None, "use 7 days")),
        ("escalation", "Answer:\nline one\nline two", (None, "line one\nline two")),
        ("escalation", "Answer:", None),
        ("escalation", "Answer:   ", None),
        ("escalation", "answer: use 7 days", None),
        ("escalation", "My answer: use 7 days", None),
        ("escalation", "use 7 days", None),
        ("plan_approval", "pass", ("pass", "")),
        ("plan_approval", " pass\n", ("pass", "")),
        ("plan_approval", "revise: keep the old format", ("revise", "keep the old format")),
        ("plan_approval", "block: needs a person", ("block", "needs a person")),
        ("plan_approval", "revise:", None),
        ("plan_approval", "block:  ", None),
        ("plan_approval", "pass.", None),
        ("plan_approval", "Pass", None),
        ("plan_approval", "pass with notes", None),
        ("plan_approval", "Answer: pass", None),
        ("release", "go", ("go", "")),
        ("release", "no-go: staging is red", ("no-go", "staging is red")),
        ("release", "no-go:", None),
        ("release", "go!", None),
        ("release", "Answer: go", None),
    ],
)
def test_answer_forms(kind: IssueKind, body: str, expected: tuple[str | None, str] | None) -> None:
    parsed = parse_answer(kind, body)
    assert (None if parsed is None else (parsed.verdict, parsed.text)) == expected


# --- dry-run: escalation issues ------------------------------------------------------------


def test_dry_run_watches_the_issue_file_under_runs_github_issues(cfg: FactoryConfig) -> None:
    path = escalation(cfg)
    escalation_id = retry_spec().escalation_id

    assert path == cfg.workspace_root / "runs" / RUN / "github" / "issues" / f"{escalation_id}.json"
    answered(path, OWNER, "Answer: set the TTL to 7 days")
    answer = poll_for_answer(path, cfg, now=lambda: NOW, sleep=lambda _s: None, max_polls=1)

    assert (answer.kind, answer.issue_id, answer.author) == ("escalation", escalation_id, OWNER)
    assert answer.verdict is None
    assert answer.text == "set the TTL to 7 days"
    assert answer.issue_path == path


def test_no_answer_returns_nothing(cfg: FactoryConfig) -> None:
    result = check_issue(escalation(cfg), cfg, now=NOW)
    assert (result.answer, result.pending, result.ignored, result.reminded) == (
        None,
        None,
        (),
        False,
    )


def test_valid_answer_on_an_open_issue_waits_for_the_close(cfg: FactoryConfig) -> None:
    path = escalation(cfg)
    answered(path, OWNER, "Answer: 7 days", close=False)

    result = check_issue(path, cfg, now=NOW)
    assert result.answer is None
    assert result.pending is not None and result.pending.text == "7 days"

    edit(path, state="closed")
    answer = check_issue(path, cfg, now=NOW).answer
    assert answer is not None and answer.text == "7 days"


def test_closed_issue_without_a_valid_answer_is_not_answered(cfg: FactoryConfig) -> None:
    path = escalation(cfg)
    edit(path, state="closed")
    assert check_issue(path, cfg, now=NOW).answer is None


def test_answer_from_a_non_owner_is_ignored_and_logged(cfg: FactoryConfig) -> None:
    path = escalation(cfg)
    answered(path, "someone-else", "Answer: 7 days")
    events, sink = recorder()

    result = check_issue(path, cfg, now=NOW, on_event=sink)

    assert result.answer is None and result.pending is None
    assert [(i.author, i.reason) for i in result.ignored] == [("someone-else", f"not from {OWNER}")]
    assert [e[0] for e in events] == [IGNORED_EVENT]
    assert events[0][2]["author"] == "someone-else"


def test_answer_without_the_prefix_is_ignored(cfg: FactoryConfig) -> None:
    path = escalation(cfg)
    answered(path, OWNER, "7 days, please")

    result = check_issue(path, cfg, now=NOW)

    assert result.answer is None
    assert [i.reason for i in result.ignored] == [
        "not in the form `Answer: <your answer>` or `reopen-tests: <what to fix>`"
    ]


def test_owner_login_is_compared_ignoring_case(cfg: FactoryConfig) -> None:
    path = escalation(cfg)
    answered(path, "Owner-GH", "Answer: 7 days")
    answer = check_issue(path, cfg, now=NOW).answer
    assert answer is not None and answer.author == "Owner-GH"


def test_latest_valid_owner_comment_is_the_answer(cfg: FactoryConfig) -> None:
    path = escalation(cfg)
    edit(
        path,
        comments=[
            {"id": "c1", "author": OWNER, "body": "Answer: 6 days"},
            {"id": "c2", "author": "someone-else", "body": "Answer: 8 days"},
            {"id": "c3", "author": OWNER, "body": "Answer: 7 days"},
            {"id": "c4", "author": OWNER, "body": "thanks"},
        ],
        state="closed",
    )
    result = check_issue(path, cfg, now=NOW)
    assert result.answer is not None
    assert (result.answer.comment_id, result.answer.text) == ("c3", "7 days")
    assert [i.comment_id for i in result.ignored] == ["c2", "c4"]


def test_answer_field_comes_after_the_comments(cfg: FactoryConfig) -> None:
    path = escalation(cfg)
    edit(path, comments=[{"id": "c1", "author": OWNER, "body": "Answer: 6 days"}])
    answered(path, OWNER, "Answer: 7 days")
    answer = check_issue(path, cfg, now=NOW).answer
    assert answer is not None and (answer.comment_id, answer.text) == ("answer", "7 days")


@pytest.mark.parametrize("value", ["Answer: 7 days", {"body": "Answer: 7 days"}, {"author": OWNER}])
def test_malformed_dry_run_answer_is_ignored(cfg: FactoryConfig, value: Any) -> None:
    path = escalation(cfg)
    edit(path, answer=value, state="closed")
    result = check_issue(path, cfg, now=NOW)
    assert result.answer is None
    assert [i.comment_id for i in result.ignored] == ["answer"]


def test_ignored_comment_is_logged_once_per_poller(cfg: FactoryConfig) -> None:
    path = escalation(cfg)
    answered(path, "someone-else", "Answer: 8 days")
    events, sink = recorder()
    with pytest.raises(AnswerNotReceivedError):
        poll_for_answer(
            path, cfg, on_event=sink, now=lambda: NOW, sleep=lambda _s: None, max_polls=3
        )
    assert [e[0] for e in events] == [IGNORED_EVENT]


def test_poll_sleeps_poll_seconds_between_looks_until_answered(cfg: FactoryConfig) -> None:
    path = escalation(cfg)
    sleeps: list[float] = []

    def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        if len(sleeps) == 3:
            answered(path, OWNER, "Answer: 7 days")

    events, sink = recorder()
    answer = poll_for_answer(path, cfg, on_event=sink, now=lambda: NOW, sleep=sleep)

    assert answer.text == "7 days"
    assert sleeps == [cfg.escalation.poll_seconds] * 3
    assert [e[0] for e in events] == [ANSWER_EVENT]


def test_reminder_is_never_taken_as_an_answer(cfg: FactoryConfig) -> None:
    path = escalation(cfg)
    edit(
        path,
        comments=[
            {
                "id": "r",
                "author": OWNER,  # a token of the owner's own account posts as the owner
                "body": f"{REMINDER_MARKER}\nAnswer: this is a reminder",
                "created_at": NOW.isoformat(),
            }
        ],
        state="closed",
    )
    result = check_issue(path, cfg, now=NOW)
    assert result.answer is None and result.ignored == ()


def test_unreadable_issue_file_raises(cfg: FactoryConfig, tmp_path: Path) -> None:
    bad = tmp_path / "bad.json"
    bad.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="not an issue file"):
        check_issue(bad, cfg, now=NOW)
    with pytest.raises(ValueError, match="cannot read"):
        check_issue(tmp_path / "missing.json", cfg, now=NOW)


# --- reminders (decision 0013) ----------------------------------------------------------------


def reminders(path: Path) -> list[dict[str, Any]]:
    return [c for c in read(path)["comments"] if c.get("reminder")]


def test_reminders_every_reminder_hours_until_answered(cfg: FactoryConfig) -> None:
    assert cfg.escalation.reminder_hours == 0.5
    path = escalation(cfg)  # created at NOW
    events, sink = recorder()
    times: list[datetime] = []
    for minutes in (0, 29, 30, 31, 59, 60, 75, 89, 90):
        result = check_issue(path, cfg, now=NOW + timedelta(minutes=minutes), on_event=sink)
        if result.reminded:
            times.append(NOW + timedelta(minutes=minutes))

    assert times == [NOW + timedelta(minutes=m) for m in (30, 60, 90)]
    entries = reminders(path)
    assert [e["created_at"] for e in entries] == [t.isoformat() for t in times]
    assert [e["id"] for e in entries] == ["reminder-1", "reminder-2", "reminder-3"]
    assert all(e["author"] == "factory" for e in entries)
    assert all(e["body"].startswith(REMINDER_MARKER) for e in entries)
    assert f"needs an answer from {OWNER}" in entries[0]["body"]
    assert "then close the issue" in entries[0]["body"]
    assert [e[0] for e in events] == [REMINDER_EVENT] * 3

    answered(path, OWNER, "Answer: 7 days")
    for minutes in (120, 150, 600):
        result = check_issue(path, cfg, now=NOW + timedelta(minutes=minutes))
        assert result.answer is not None and not result.reminded
    assert len(reminders(path)) == 3


def test_reminder_keeps_the_owner_answer_and_other_comments(cfg: FactoryConfig) -> None:
    path = escalation(cfg)
    edit(path, comments=[{"id": "c1", "author": "someone-else", "body": "any news?"}])
    answered(path, OWNER, "Answer: 7 days", close=False)

    assert check_issue(path, cfg, now=NOW + timedelta(hours=1)).reminded
    data = read(path)
    assert [c["id"] for c in data["comments"]] == ["c1", "reminder-1"]
    assert data["answer"] == {"author": OWNER, "body": "Answer: 7 days"}
    assert not list(path.parent.glob(".*.tmp"))


def test_poll_posts_reminders_as_they_fall_due(cfg: FactoryConfig) -> None:
    path = escalation(cfg)
    clock = [NOW]

    def sleep(seconds: float) -> None:
        clock[0] += timedelta(seconds=seconds)
        if clock[0] >= NOW + timedelta(hours=2):
            answered(path, OWNER, "Answer: 7 days")

    poll_for_answer(path, cfg, now=lambda: clock[0], sleep=sleep)

    # poll every 120 s; reminders at 30, 60, 90 minutes; answered at 120 minutes
    assert [e["created_at"] for e in reminders(path)] == [
        (NOW + timedelta(minutes=m)).isoformat() for m in (30, 60, 90)
    ]


def test_remind_false_posts_nothing(cfg: FactoryConfig) -> None:
    path = escalation(cfg)
    assert not check_issue(path, cfg, now=NOW + timedelta(days=1), remind=False).reminded
    assert reminders(path) == []


def test_plan_approval_issues_get_reminders(cfg: FactoryConfig) -> None:
    path = create_plan_approval_issue(approval_spec(), cfg, now=NOW)
    assert check_issue(path, cfg, now=NOW + timedelta(minutes=30)).reminded
    assert len(reminders(path)) == 1


def test_release_issues_get_no_reminders(cfg: FactoryConfig) -> None:
    path = create_release_issue(release_spec(), cfg, now=NOW)
    assert not check_issue(path, cfg, now=NOW + timedelta(days=2)).reminded
    assert reminders(path) == []


# --- release issues ------------------------------------------------------------------------


def test_release_is_answered_only_by_the_release_approver(cfg: FactoryConfig) -> None:
    path = create_release_issue(release_spec(), cfg, now=NOW)
    answered(path, OWNER, "go")
    result = check_issue(path, cfg, now=NOW)
    assert result.answer is None
    assert [i.reason for i in result.ignored] == [f"not from {APPROVER}"]

    answered(path, APPROVER, "no-go: staging is red")
    answer = check_issue(path, cfg, now=NOW).answer
    assert answer is not None
    assert (answer.kind, answer.verdict, answer.text) == ("release", "no-go", "staging is red")


# --- live mode -------------------------------------------------------------------------------


@pytest.fixture
def gh() -> Iterator[FakeGithubState]:
    with fake_github() as state:
        yield state


@pytest.fixture
def live(tmp_path: Path) -> FactoryConfig:
    return make_config(tmp_path)


def live_issue(live: FactoryConfig, gh: FakeGithubState) -> Path:
    path = create_escalation_issue(retry_spec(), live, now=NOW, repo=repo_for(live, gh))
    assert read(path)["github"]["number"] == 1
    return path


def test_live_answer_from_the_owner_then_close(live: FactoryConfig, gh: FakeGithubState) -> None:
    path = live_issue(live, gh)
    repo = repo_for(live, gh)
    gh.add_comment(1, "someone-else", "Answer: 8 days", "2026-11-16T12:05:00Z")
    gh.add_comment(1, OWNER, "Answer: 7 days", "2026-11-16T12:10:00Z")

    pending = check_issue(path, live, now=NOW, repo=repo)
    assert pending.answer is None and pending.pending is not None

    gh.close(1, "2026-11-16T12:11:00Z")
    result = check_issue(path, live, now=NOW, repo=repo)

    assert result.answer is not None
    assert (result.answer.author, result.answer.text) == (OWNER, "7 days")
    assert result.answer.comment_id == str(gh.comments[1][1]["id"])
    assert [i.author for i in result.ignored] == ["someone-else"]
    assert gh.calls("GET", "/issues/1/comments")


def test_live_answer_written_after_the_close_is_ignored(
    live: FactoryConfig, gh: FakeGithubState
) -> None:
    path = live_issue(live, gh)
    gh.close(1, "2026-11-16T12:10:00Z")
    gh.add_comment(1, OWNER, "Answer: 7 days", "2026-11-16T12:20:00Z")

    result = check_issue(path, live, now=NOW, repo=repo_for(live, gh))

    assert result.answer is None
    assert [i.reason for i in result.ignored] == ["written after the issue closed"]


def test_live_reminder_is_a_comment_and_sets_the_next_due_time(
    live: FactoryConfig, gh: FakeGithubState
) -> None:
    path = live_issue(live, gh)
    repo = repo_for(live, gh)
    gh.clock = "2026-11-16T12:30:00Z"

    assert check_issue(path, live, now=NOW + timedelta(minutes=30), repo=repo).reminded
    posted = gh.calls("POST", "/issues/1/comments")
    assert len(posted) == 1
    assert posted[0].body["body"].startswith(REMINDER_MARKER)
    assert f"needs an answer from {OWNER}" in posted[0].body["body"]

    # the next reminder counts from GitHub's time for the last one
    assert not check_issue(path, live, now=NOW + timedelta(minutes=59), repo=repo).reminded
    assert check_issue(path, live, now=NOW + timedelta(minutes=60), repo=repo).reminded
    assert len(gh.calls("POST", "/issues/1/comments")) == 2
    assert read(path)["comments"] == []  # live reminders are not written to the file


def test_live_reminder_posted_as_the_owner_is_not_an_answer(
    live: FactoryConfig, gh: FakeGithubState
) -> None:
    path = live_issue(live, gh)
    gh.add_comment(1, OWNER, f"{REMINDER_MARKER}\nAnswer: x", "2026-11-16T12:30:00Z")
    gh.close(1, "2026-11-16T12:31:00Z")
    view = read_issue(path, live, repo=repo_for(live, gh))
    assert view.live and view.closed
    assert check_issue(path, live, now=NOW, repo=repo_for(live, gh)).answer is None


def test_live_bot_comments_are_ignored_like_any_non_owner(
    live: FactoryConfig, gh: FakeGithubState
) -> None:
    path = live_issue(live, gh)
    gh.add_comment(1, BOT, "Answer: 7 days", "2026-11-16T12:10:00Z")
    gh.close(1, "2026-11-16T12:11:00Z")
    result = check_issue(path, live, now=NOW, repo=repo_for(live, gh))
    assert result.answer is None and [i.author for i in result.ignored] == [BOT]


def test_live_github_failure_is_stuck_permission(live: FactoryConfig, gh: FakeGithubState) -> None:
    path = live_issue(live, gh)
    gh.fail.append(("GET", "/issues/1/comments", 502))
    with pytest.raises(GithubUnavailableError, match="HTTP 502") as caught:
        check_issue(path, live, now=NOW, repo=repo_for(live, gh))
    assert "github_pat" not in str(caught.value)

    gh.fail.append(("POST", "/issues/1/comments", 403))
    with pytest.raises(GithubUnavailableError, match="HTTP 403"):
        check_issue(path, live, now=NOW + timedelta(hours=1), repo=repo_for(live, gh))


# --- plan approvals -------------------------------------------------------------------------


@pytest.fixture
def engine() -> Iterator[Engine]:
    eng = create_engine("sqlite://")

    @event.listens_for(eng, "connect")
    def _fk_on(dbapi_conn, _record):  # type: ignore[no-untyped-def]
        dbapi_conn.execute("PRAGMA foreign_keys=ON")

    metadata.create_all(eng)
    yield eng
    eng.dispose()


def task_ids(engine: Engine, key: str = TASK) -> dict[str, uuid.UUID]:
    with sessionmaker(engine)() as session, session.begin():
        task = TaskRow(
            story=StoryRow(run=RunRow(), jira_key=STORY, title="s"),
            jira_key=key,
            title="t",
            risk=Risk.HIGH,
        )
        session.add(task)
        session.flush()
        return {key: task.id}


def owner_reviews(engine: Engine) -> list[tuple[int, Verdict, list[Any], str | None]]:
    with Session(engine) as session:
        rows = session.scalars(
            select(PlanReview)
            .where(PlanReview.reviewer == Reviewer.OWNER)
            .order_by(PlanReview.round)
        ).all()
        return [(r.round, r.verdict, r.findings, r.reason) for r in rows]


def request(plan_round: int = 1) -> PlanApprovalRequest:
    plan = ImplementationPlan.model_validate(PLAN)
    verdict = CritiqueVerdict.model_validate({"verdict": "pass", "findings": []})
    return PlanApprovalRequest(RUN, STORY, TASK, plan_round, plan, verdict)


def make_gate(cfg: FactoryConfig, engine: Engine, **kw: Any) -> tuple[PlanApprovalGate, list[str]]:
    sent: list[str] = []

    def notify(_config: FactoryConfig, message: str) -> bool:
        sent.append(message)
        return True

    gate = PlanApprovalGate(
        cfg, sessionmaker(engine), RUN, task_ids(engine), now=lambda: NOW, notify=notify, **kw
    )
    return gate, sent


def test_gate_opens_the_round_issue_and_notifies_once(cfg: FactoryConfig, engine: Engine) -> None:
    events, sink = recorder()
    gate, sent = make_gate(cfg, engine, on_event=sink)

    path = gate.request(request())
    again = gate.request(request())

    assert path == again == plan_approval_issue_path(cfg, RUN, f"{TASK}.plan-1")
    assert path.parent == cfg.workspace_root / "runs" / RUN / "github" / "plan-approvals"
    assert read(path)["kind"] == "plan_approval"
    assert len(sent) == 1 and str(path) in sent[0]
    assert plan_notification_path(cfg, RUN, f"{TASK}.plan-1").is_file()
    assert [e[0] for e in events] == [PLAN_APPROVAL_ISSUE_EVENT, PLAN_APPROVAL_NOTIFIED_EVENT]


def test_gate_failed_notification_is_tried_again(cfg: FactoryConfig, engine: Engine) -> None:
    calls: list[str] = []

    def flaky(_config: FactoryConfig, message: str) -> bool:
        calls.append(message)
        if len(calls) == 1:
            raise OSError("webhook down")
        return True

    events, sink = recorder()
    gate = PlanApprovalGate(
        cfg, sessionmaker(engine), RUN, task_ids(engine), on_event=sink, notify=flaky
    )
    gate.request(request())
    gate.request(request())
    gate.request(request())

    assert len(calls) == 2
    assert "notification_failed" in [e[0] for e in events]


def test_gate_waits_without_an_answer(cfg: FactoryConfig, engine: Engine) -> None:
    gate, _ = make_gate(cfg, engine)
    assert gate(TASK, 1) is None  # no issue yet
    gate.request(request())
    assert gate(TASK, 1) is None
    assert owner_reviews(engine) == []


@pytest.mark.parametrize(
    ("body", "expected", "row"),
    [
        ("pass", OwnerApproval("pass"), (1, Verdict.PASS, [], None)),
        (
            "revise: keep the old cache format",
            OwnerApproval("revise", "keep the old cache format"),
            (
                1,
                Verdict.REVISE,
                [{"cites": "owner", "text": "keep the old cache format"}],
                None,
            ),
        ),
        (
            "block: this needs a product decision",
            OwnerApproval("block", "this needs a product decision"),
            (1, Verdict.BLOCK, [], "this needs a product decision"),
        ),
    ],
)
def test_gate_routes_the_owner_verdict_and_writes_plan_reviews(
    cfg: FactoryConfig,
    engine: Engine,
    body: str,
    expected: OwnerApproval,
    row: tuple[int, Verdict, list[Any], str | None],
) -> None:
    gate, _ = make_gate(cfg, engine)
    path = gate.request(request())
    answered(path, OWNER, body)

    assert gate(TASK, 1) == expected
    assert gate(TASK, 1) == expected  # a rerun of the node
    assert owner_reviews(engine) == [row]


def test_gate_ignores_a_non_owner_and_a_wrong_form(cfg: FactoryConfig, engine: Engine) -> None:
    gate, _ = make_gate(cfg, engine)
    path = gate.request(request())
    answered(path, "someone-else", "pass")
    assert gate(TASK, 1) is None
    answered(path, OWNER, "Answer: pass")
    assert gate(TASK, 1) is None
    answered(path, OWNER, "LGTM")
    assert gate(TASK, 1) is None
    assert owner_reviews(engine) == []


def test_gate_rounds_are_separate_issues(cfg: FactoryConfig, engine: Engine) -> None:
    gate, sent = make_gate(cfg, engine)
    first = gate.request(request(1))
    second = gate.request(request(2))
    answered(first, OWNER, "revise: smaller steps")
    answered(second, OWNER, "pass")

    assert gate(TASK, 2) == OwnerApproval("pass")
    assert gate(TASK, 1) == OwnerApproval("revise", "smaller steps")
    assert first != second and len(sent) == 2
    assert [r[:2] for r in owner_reviews(engine)] == [(1, Verdict.REVISE), (2, Verdict.PASS)]


def test_gate_live_plan_approval(live: FactoryConfig, gh: FakeGithubState, engine: Engine) -> None:
    gate, _ = make_gate(live, engine, repo=repo_for(live, gh))
    path = gate.request(request())
    assert read(path)["github"]["number"] == 1
    gh.add_comment(1, OWNER, "pass", "2026-11-16T12:10:00Z")
    gh.close(1, "2026-11-16T12:11:00Z")
    assert gate(TASK, 1) == OwnerApproval("pass")


# --- the await_plan_approval node -----------------------------------------------------------


def test_high_risk_task_opens_the_issue_waits_and_continues_on_the_owner_pass(
    config: FactoryConfig,  # noqa: F811  (the chain's fixture)
    index: Any,  # noqa: F811
    dirs: tuple[Path, Path],  # noqa: F811
    engine: Engine,
) -> None:
    owner = config.escalation.owner
    gate = PlanApprovalGate(config, sessionmaker(engine), "run-1", task_ids(engine, KEY))
    h = Harness(config, index, dirs, scripts(), ["baseline", "pass"], task=make_task("high"))
    h.ctx = replace(h.ctx, plan_approval=gate, request_plan_approval=gate.request)
    h.graph = compile_rpi_graph(make_rpi_nodes(h.ctx), checkpointer=InMemorySaver())

    waiting = h.start()

    assert waiting["status"] == "awaiting_approval"
    path = plan_approval_issue_path(config, "run-1", f"{KEY}.plan-1")
    issue = read(path)
    assert issue["spec"]["task_id"] == KEY and issue["spec"]["critic_verdict"] == "pass"
    assert issue["spec"]["plan_summary"] == ["Expire pages older than 7 days"]

    nodes = make_rpi_nodes(h.ctx)
    assert nodes["await_plan_approval"](waiting)["status"] == "awaiting_approval"
    answered(path, owner, "pass")

    update = nodes["await_plan_approval"](waiting)

    assert update["next_step"] == "implement"
    assert update["approved_plan"] == waiting["plan"]
    assert owner_reviews(engine) == [(1, Verdict.PASS, [], None)]


def test_the_gate_finds_a_task_row_added_after_it_was_made(
    config: FactoryConfig,  # noqa: F811  (the chain's fixture)
    engine: Engine,
) -> None:
    """A rebuild round's fix task gets its row after the run's gate exists (0137)."""
    run_id = uuid.uuid4()
    with sessionmaker(engine)() as session, session.begin():
        task = TaskRow(
            story=StoryRow(run=RunRow(id=run_id), jira_key=STORY, title="s"),
            jira_key=f"{STORY}-R1",
            title="fix",
            risk=Risk.HIGH,
        )
        session.add(task)
        session.flush()
        expected = task.id
    gate = PlanApprovalGate(config, sessionmaker(engine), str(run_id), {})
    assert gate.task_id(f"{STORY}-R1") == expected
    with pytest.raises(KeyError, match="no task"):
        gate.task_id(f"{STORY}-R2")
