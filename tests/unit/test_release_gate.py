"""Stage 8's go or no-go gate and the evidence summary session (E4-S4-T1, decision 0091).

The story is built, reviewed, and merged by the real stage 4-6 parts with scripted agents,
then the staging and verifier records are written in their saved formats
(``test_evidence.released``). The evidence pack is built by ``build_evidence``. The
release issues are dry-run files; an answer is written into the file as the approver
would leave it, and the issue is closed.
"""

# ruff: noqa: F811  (test parameters name the fixtures imported from the writer's tests)

from __future__ import annotations

import json
import subprocess
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from test_evidence import Summary, build, released
from test_write_tests_node import (  # noqa: F401  (pytest fixtures used by name)
    STORY,
    config,
    engine,
    index,
    pack,
    run_id,
    session_factory,
)

from factory.agents.container_executor import role_tools
from factory.agents.fake_runner import FakeAgentRunner
from factory.agents.runner import SessionResult
from factory.checks.limits import CostEntry, run_session_name
from factory.config import FactoryConfig
from factory.db.models import (
    Decision,
    Escalation,
    EscalationKind,
    EscalationStatus,
    Role,
    Run,
    RunStatus,
    SessionStatus,
    StopCode,
    StoryStatus,
)
from factory.db.models import Story as StoryRow
from factory.escalation.github_issues import RELEASE_LABEL
from factory.escalation.poll import IGNORED_EVENT
from factory.graph.builder import compile_graph
from factory.graph.nodes import NODES, StageUpdate
from factory.graph.state import RunState, Stage, StoryState, new_run_state
from factory.release.evidence import SUMMARY_LABEL, Summarizer, app_evidence_relpath
from factory.release.gate import (
    GATE_FORMAT,
    RELEASE_GO_EVENT,
    RELEASE_ISSUE_EVENT,
    RELEASE_NO_GO_EVENT,
    RELEASE_NOTIFIED_EVENT,
    STORY_REOPENED_EVENT,
    ReleaseGate,
    ReleaseGateError,
    check_release,
    create_release_gate,
    decision_path,
    make_evidence_gate_node,
    release_escalation_id,
    release_notification_path,
    story_keys_in,
)
from factory.release.summary import (
    BLOCKED_EVENT,
    MAX_SUMMARY_CHARS,
    ROLE,
    SESSION_FAILED_EVENT,
    SUMMARY_TASK,
    TEXT_CHARS,
    ReleaseSummary,
    SessionSummarizer,
    SummaryError,
    summary_bundle,
    summary_dir,
    summary_facts,
    summary_policy,
    summary_tools,
)
from factory.spec import SpecIndex

APPROVER = "smoke-approver"
OWNER = "smoke-owner"
Events = list[tuple[str, str, dict[str, Any]]]


def sink(events: Events) -> Any:
    def emit(kind: str, message: str, data: dict[str, Any]) -> None:
        events.append((kind, message, data))

    return emit


def kinds(events: Events) -> list[str]:
    return [k for k, _m, _d in events]


def git(repo: Path, *args: str) -> str:
    out = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=True)
    return out.stdout.strip()


def evidence(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
    summary: str = "Release looks complete.",
) -> Path:
    released(config, session_factory, index, run_id)
    pack = build(config, session_factory, run_id, summarize=Summary(summary))
    path: Path = pack.pack_path
    return path


class Notify:
    def __init__(self, sent: bool = True) -> None:
        self.sent = sent
        self.messages: list[str] = []

    def __call__(self, _config: FactoryConfig, message: str) -> bool:
        self.messages.append(message)
        return self.sent


def gate_for(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    run_id: str,
    path: Path,
    events: Events | None = None,
    notify: Notify | None = None,
) -> ReleaseGate:
    return create_release_gate(
        run_id,
        path,
        config,
        session_factory=session_factory,
        notify=notify or Notify(),
        on_event=sink(events if events is not None else []),
    )


def comment(issue: Path, author: str, body: str) -> None:
    data = json.loads(issue.read_text(encoding="utf-8"))
    data["comments"].append({"author": author, "body": body})
    issue.write_bytes(json.dumps(data, indent=2).encode("utf-8"))


def answer(issue: Path, body: str, *, author: str = APPROVER, close: bool = True) -> None:
    data = json.loads(issue.read_text(encoding="utf-8"))
    data["answer"] = {"author": author, "body": body}
    if close:
        data["state"] = "closed"
    issue.write_bytes(json.dumps(data, indent=2).encode("utf-8"))


def look(
    gate: ReleaseGate,
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    events: Events | None = None,
) -> Any:
    return check_release(
        gate,
        config,
        session_factory=session_factory,
        on_event=sink([] if events is None else events),
    )


# --- the issue ----------------------------------------------------------------------------


def test_the_release_issue_is_written_to_the_runs_github_releases_folder(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
) -> None:
    path = evidence(config, session_factory, index, run_id)
    pack = json.loads(path.read_text(encoding="utf-8"))
    events: Events = []
    notify = Notify()
    gate = gate_for(config, session_factory, run_id, path, events, notify)

    expected = config.workspace_root / "runs" / run_id / "github" / "releases" / "release-1.json"
    assert gate.issue_path == expected and expected.is_file()
    issue = json.loads(expected.read_text(encoding="utf-8"))
    assert issue["kind"] == "release" and issue["labels"] == [RELEASE_LABEL]
    assert issue["assignees"] == [APPROVER] and issue["state"] == "open"
    body = issue["body"]
    for text in (
        pack["commit"],
        pack["image_digest"],
        f"{app_evidence_relpath(run_id)}/evidence.md",
        "## Verdicts",
        "- hidden_scenarios_passed: True",
        "## Summary",
        f"{SUMMARY_LABEL} Release looks complete.",
        "deploy 2: deployed",
        "hidden scenarios: 2 of 2 passed",
        "`go` or `no-go: <reason>`",
        f"`{STORY}`",
    ):
        assert text in body, text
    assert issue["spec"]["evidence_hash"] == pack["facts_hash"]
    assert (gate.commit_sha, gate.image_digest) == (pack["commit"], pack["image_digest"])

    with session_factory() as db:
        row = db.get(Escalation, gate.escalation_id)
        assert row is not None
        assert (row.kind, row.status, row.stop_code) == (
            EscalationKind.RELEASE,
            EscalationStatus.OPEN,
            None,
        )
        assert row.issue_ref == str(expected)
    assert gate.escalation_id == release_escalation_id(run_id, "release-1")
    assert kinds(events) == [RELEASE_ISSUE_EVENT, RELEASE_NOTIFIED_EVENT]
    assert len(notify.messages) == 1 and "release-1" in notify.messages[0]
    assert release_notification_path(config, run_id, "release-1").is_file()


def test_a_rerun_reuses_the_round_and_notifies_once(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
) -> None:
    path = evidence(config, session_factory, index, run_id)
    notify = Notify()
    first = gate_for(config, session_factory, run_id, path, notify=notify)
    text = first.issue_path.read_bytes()
    events: Events = []
    again = gate_for(config, session_factory, run_id, path, events, notify)
    assert again.release_id == first.release_id == "release-1"
    assert again.issue_path.read_bytes() == text
    assert events == [] and len(notify.messages) == 1
    with session_factory() as db:
        assert len(list(db.scalars(select(Escalation).where(Escalation.kind == "release")))) == 1


def test_an_unsent_notification_is_tried_again(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
) -> None:
    path = evidence(config, session_factory, index, run_id)
    events: Events = []
    gate_for(config, session_factory, run_id, path, events, Notify(sent=False))
    assert "notification_skipped" in kinds(events)
    assert not release_notification_path(config, run_id, "release-1").exists()
    later: Events = []
    gate_for(config, session_factory, run_id, path, later, Notify())
    assert kinds(later) == [RELEASE_NOTIFIED_EVENT]


def test_a_pack_without_its_label_or_of_another_run_is_refused(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
) -> None:
    path = evidence(config, session_factory, index, run_id)
    other = str(uuid.uuid4())
    with pytest.raises(ReleaseGateError, match=r"not .*'s"):
        gate_for(config, session_factory, other, path)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["summary"]["text"] = "Looks fine."
    path.write_bytes(json.dumps(data).encode("utf-8"))
    with pytest.raises(ReleaseGateError, match="label"):
        gate_for(config, session_factory, run_id, path)


# --- answers ------------------------------------------------------------------------------


def test_only_go_or_no_go_from_the_release_approver_on_a_closed_issue_counts(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
) -> None:
    gate = gate_for(
        config, session_factory, run_id, evidence(config, session_factory, index, run_id)
    )
    comment(gate.issue_path, OWNER, "go")  # the owner is not the release approver
    comment(gate.issue_path, APPROVER, "LGTM, ship it")
    comment(gate.issue_path, APPROVER, "Go")  # keywords are exact
    comment(gate.issue_path, APPROVER, "no-go:")  # a no-go needs a reason
    comment(gate.issue_path, "someone", "no-go: wait")
    events: Events = []
    assert look(gate, config, session_factory, events) is None
    assert kinds(events) == [IGNORED_EVENT] * 5

    answer(gate.issue_path, "go", close=False)  # not an answer until the issue is closed
    assert look(gate, config, session_factory) is None
    assert not decision_path(config, run_id, "release-1").exists()

    answer(gate.issue_path, "go")
    decision = look(gate, config, session_factory)
    assert decision is not None and (decision.verdict, decision.outcome) == ("go", "go")


def test_go_records_the_decision_and_carries_the_packs_commit_and_digest(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
) -> None:
    path = evidence(config, session_factory, index, run_id)
    pack = json.loads(path.read_text(encoding="utf-8"))
    gate = gate_for(config, session_factory, run_id, path)
    app = config.app_dir()
    head = git(app, "rev-parse", "HEAD")
    answer(gate.issue_path, "go")
    events: Events = []
    decision = look(gate, config, session_factory, events)

    assert decision.commit_sha == pack["commit"] and decision.image_digest == pack["image_digest"]
    assert decision.evidence_hash == pack["facts_hash"] and decision.author == APPROVER
    assert kinds(events)[-1] == RELEASE_GO_EVENT
    saved = json.loads(decision_path(config, run_id, "release-1").read_text(encoding="utf-8"))
    assert saved["format"] == GATE_FORMAT and saved["outcome"] == "go"
    with session_factory() as db:
        row = db.get(Escalation, gate.escalation_id)
        assert row is not None and row.status == EscalationStatus.RESOLVED
        assert row.answer == "go" and row.resolved_at is not None
        [record] = db.scalars(select(Decision).where(Decision.escalation_id == gate.escalation_id))
        assert (record.title, record.answer) == ("release-1: go", "go")
        assert record.doc_path == f"docs/decisions/{gate.escalation_id}.md"
        run = db.get(Run, uuid.UUID(run_id))
        assert run is not None and run.status == RunStatus.RUNNING
    # The decision file is committed alone on main in the app clone.
    assert git(app, "rev-parse", "--abbrev-ref", "HEAD") == config.app_default_branch
    assert git(app, "rev-parse", "HEAD~1") == head
    assert git(app, "show", "--name-only", "--format=", "HEAD").split() == [record.doc_path]
    doc = (app / record.doc_path).read_text(encoding="utf-8")
    assert "# release-1: go" in doc and pack["image_digest"] in doc

    # Repeat-safe: the saved outcome is returned, with nothing written again.
    again = look(gate, config, session_factory)
    assert again == decision and git(app, "rev-parse", "HEAD~1") == head


def test_a_no_go_naming_a_story_reopens_it(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
) -> None:
    gate = gate_for(
        config, session_factory, run_id, evidence(config, session_factory, index, run_id)
    )
    answer(gate.issue_path, f"no-go: {STORY} rounds -40 wrong; SMOKE-3 and SMOKE-99 too")
    events: Events = []
    decision = look(gate, config, session_factory, events)
    assert (decision.verdict, decision.outcome) == ("no-go", "reopen")
    assert decision.reopened == (STORY,)
    assert decision.ignored_keys == ("SMOKE-3", "SMOKE-99")
    assert kinds(events)[-2:] == [RELEASE_NO_GO_EVENT, STORY_REOPENED_EVENT]
    with session_factory() as db:
        story = db.scalar(select(StoryRow).where(StoryRow.jira_key == STORY))
        assert story is not None and story.status == StoryStatus.NEEDS_REBUILD
        run = db.get(Run, uuid.UUID(run_id))
        assert run is not None and run.status == RunStatus.RUNNING
        [record] = db.scalars(select(Decision).where(Decision.escalation_id == gate.escalation_id))
        assert record.answer == f"no-go: {STORY} rounds -40 wrong; SMOKE-3 and SMOKE-99 too"


def test_a_no_go_naming_no_story_ends_the_run(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
) -> None:
    gate = gate_for(
        config, session_factory, run_id, evidence(config, session_factory, index, run_id)
    )
    answer(gate.issue_path, "no-go: not this quarter")
    decision = look(gate, config, session_factory)
    assert (decision.outcome, decision.reopened, decision.reason) == (
        "end",
        (),
        "not this quarter",
    )
    with session_factory() as db:
        run = db.get(Run, uuid.UUID(run_id))
        assert run is not None and run.status == RunStatus.STOPPED and run.finished_at
        row = db.get(Escalation, gate.escalation_id)
        assert row is not None and row.answer == "no-go: not this quarter"


def test_a_no_go_naming_only_an_escalated_story_ends_the_run(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
) -> None:
    gate = gate_for(
        config, session_factory, run_id, evidence(config, session_factory, index, run_id)
    )
    with session_factory() as db, db.begin():
        story = db.scalar(select(StoryRow).where(StoryRow.jira_key == STORY))
        assert story is not None
        story.status = StoryStatus.ESCALATED
    answer(gate.issue_path, f"no-go: {STORY} again")
    decision = look(gate, config, session_factory)
    assert (decision.outcome, decision.reopened, decision.skipped) == ("end", (), (STORY,))


def test_a_new_pack_opens_the_next_round_only_after_an_answer(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
) -> None:
    path = evidence(config, session_factory, index, run_id)
    gate = gate_for(config, session_factory, run_id, path)
    # The pack changes while round 1 is open (another escalation row): refused.
    with session_factory() as db, db.begin():
        db.add(
            Escalation(
                run_id=uuid.UUID(run_id),
                stop_code=StopCode.LIMIT,
                question="?",
                kind=EscalationKind.ESCALATION,
            )
        )
    newer = build(config, session_factory, run_id, summarize=Summary()).pack_path
    with pytest.raises(ReleaseGateError, match="release-1 is still waiting"):
        gate_for(config, session_factory, run_id, newer)
    answer(gate.issue_path, f"no-go: rebuild {STORY}")
    look(gate, config, session_factory)
    second = gate_for(config, session_factory, run_id, newer)
    assert (second.release_id, second.round) == ("release-2", 2)
    issue = json.loads(second.issue_path.read_text(encoding="utf-8"))
    assert "STUCK-LIMIT" in issue["body"]  # the open escalation is listed


def test_story_keys_are_matched_exactly() -> None:
    keys = ["SMOKE-2", "SMOKE-20"]
    assert story_keys_in("SMOKE-20, smoke-2, SMOKE-2x, AC-001, BR-02, SMOKE-2", keys) == (
        ["SMOKE-20", "SMOKE-2"],
        [],
    )
    assert story_keys_in("see SMOKE-3 and OTHER-1", keys) == ([], ["SMOKE-3"])


# --- the stage node -----------------------------------------------------------------------


def stub(stage: Stage, visits: list[str], status: str | None = None) -> Any:
    def node(state: RunState) -> StageUpdate:
        visits.append(stage)
        update: StageUpdate = {"stage": stage}
        if status is not None:
            update["status"] = status  # type: ignore[typeddict-item]
        return update

    return node


def run_graph(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    run_id: str,
    summarizer: Summarizer,
) -> tuple[Any, RunnableConfig, list[str]]:
    visits: list[str] = []
    nodes = {stage: stub(stage, visits) for stage in NODES}
    nodes["build"] = stub("build", visits, status="stopped")  # where a reopen goes
    nodes["evidence_gate"] = make_evidence_gate_node(
        config,
        session_factory,
        summarizer=lambda _run: summarizer,
        notify=Notify(),
    )
    graph = compile_graph(InMemorySaver(), nodes)
    thread: RunnableConfig = {"configurable": {"thread_id": run_id}}
    state = new_run_state(run_id)
    state["status"] = "running"
    story: StoryState = {"jira_key": STORY, "status": "done", "task_keys": []}
    state["stories"] = {STORY: story}
    graph.update_state(thread, state, as_node="staging")
    return graph, thread, visits


@pytest.mark.parametrize(
    ("body", "after", "status"),
    [
        ("go", ["production", "close"], "running"),
        (f"no-go: {STORY} breaks HS-02", ["build"], "stopped"),
        ("no-go: not now", [], "stopped"),
    ],
    ids=["go", "no-go-reopen", "no-go-end"],
)
def test_the_gate_node_waits_then_routes_by_the_answer(
    body: str,
    after: list[str],
    status: str,
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
) -> None:
    released(config, session_factory, index, run_id)
    summary = Summary("All four ACs pass.")
    graph, thread, visits = run_graph(config, session_factory, run_id, summary)

    # No answer yet: the run stops at the gate with the round as an open escalation.
    out = graph.invoke(None, thread)
    assert visits == [] and out["status"] == "stopped"  # the gate is no stub
    escalation = str(release_escalation_id(run_id, "release-1"))
    assert out["escalations"][escalation]["status"] == "open"
    pack = json.loads((config.reports_dir(run_id) / "evidence" / "pack.json").read_text("utf-8"))
    assert pack["summary"]["text"] == f"{SUMMARY_LABEL} All four ACs pass."

    # Looking again without an answer neither rebuilds the pack nor opens a round.
    graph.invoke(Command(goto="evidence_gate", update={"status": "running"}), thread)
    assert len(summary.calls) == 1
    assert sorted(p.name for p in (config.runs_dir(run_id) / "github" / "releases").iterdir()) == [
        "release-1.json"
    ]

    answer(config.runs_dir(run_id) / "github" / "releases" / "release-1.json", body)
    visits.clear()
    out = graph.invoke(Command(goto="evidence_gate", update={"status": "running"}), thread)
    assert visits == after and out["status"] == status
    assert out["escalations"][escalation]["status"] == "resolved"
    if after == ["build"]:
        assert out["reopened"] == [STORY]
        assert out["stories"][STORY]["status"] == "needs_rebuild"
    else:
        assert out["reopened"] == []
    assert len(summary.calls) == 1


def test_after_a_reopened_story_is_rebuilt_the_node_opens_the_next_round(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
) -> None:
    released(config, session_factory, index, run_id)
    node = make_evidence_gate_node(
        config, session_factory, summarizer=lambda _run: Summary(), notify=Notify()
    )
    state = new_run_state(run_id)
    state["stories"] = {STORY: {"jira_key": STORY, "status": "done", "task_keys": []}}
    assert node(state)["status"] == "stopped"
    answer(config.runs_dir(run_id) / "github" / "releases" / "release-1.json", f"no-go: {STORY}")
    reopened = node(state)
    assert reopened["reopened"] == [STORY]
    # Still needs_rebuild: the same reopen again, no new round.
    state["stories"] = {STORY: reopened["stories"][STORY]}
    assert node(state)["reopened"] == [STORY]
    assert not (config.runs_dir(run_id) / "github" / "releases" / "release-2.json").exists()
    # Rebuilt (done again; here the pack also changed by the decision row): round 2.
    state["stories"] = {STORY: {"jira_key": STORY, "status": "done", "task_keys": []}}
    update = node(state)
    assert update["status"] == "stopped"
    assert (config.runs_dir(run_id) / "github" / "releases" / "release-2.json").is_file()


# --- the summary session ------------------------------------------------------------------


class ListRunner:
    """Returns the given results in order, keeping each bundle."""

    def __init__(self, results: list[SessionResult]) -> None:
        self.results = list(results)
        self.bundles: list[dict[str, Any]] = []
        self.models: list[str] = []

    def run_session(
        self, role: Role, bundle: Path, task_id: str, model: Any, schema: Any
    ) -> SessionResult:
        assert (role, task_id, schema) == (ROLE, SUMMARY_TASK, ReleaseSummary)
        self.bundles.append(json.loads(bundle.read_text(encoding="utf-8")))
        self.models.append(model.tier)
        return self.results.pop(0)


def result(
    output: Mapping[str, Any] | None,
    status: SessionStatus = SessionStatus.DONE,
    **kw: Any,
) -> SessionResult:
    return SessionResult(
        status=status,
        model="fake-model",
        structured_output=dict(output) if output is not None else None,
        cost_usd=0.002,
        **kw,
    )


FACTS: dict[str, Any] = {"run_id": "r", "verdicts": {"tests_passed": True}}


def test_the_summarizer_runs_one_cheap_read_only_session(
    config: FactoryConfig, run_id: str
) -> None:
    costs: list[CostEntry] = []
    runner = ListRunner([result({"summary": "  Built SMOKE-2; all verdicts hold.  "})])
    text = SessionSummarizer(config, run_id, runner, on_cost=costs.append)(FACTS)
    assert text == "Built SMOKE-2; all verdicts hold."
    assert runner.models == [config.models.roles["release_summarizer"]] == ["cheap"]
    [bundle] = runner.bundles
    assert bundle["facts"] == FACTS and bundle["previous_problems"] == []
    assert bundle["max_chars"] == MAX_SUMMARY_CHARS
    [cost] = costs
    assert cost.session == run_session_name(uuid.UUID(run_id), ROLE, 1)
    assert cost.story_key is None and cost.task_key is None
    assert (summary_dir(config, run_id) / "session-1.json").is_file()
    assert not summary_policy(config).editable
    assert [t.name for t in summary_tools()] == ["read_file"]
    assert [t.name for t in role_tools(ROLE)] == ["read_file"]


def test_a_failed_summary_session_is_tried_again_with_its_problems(
    config: FactoryConfig, run_id: str
) -> None:
    events: Events = []
    runner = ListRunner(
        [
            result({"summary": "AI-written summary (not evidence): fine"}),
            result(None, SessionStatus.FAILED),
            result({"summary": "Fine."}),
        ]
    )
    text = SessionSummarizer(config, run_id, runner, on_event=sink(events))(FACTS)
    assert text == "Fine."
    assert "label" in runner.bundles[1]["previous_problems"][0]
    assert "failed" in runner.bundles[2]["previous_problems"][0]
    assert kinds(events) == [SESSION_FAILED_EVENT, SESSION_FAILED_EVENT]
    assert [b["attempt"] for b in runner.bundles] == [1, 2, 3]


def test_the_summarizer_gives_up_after_attempts_per_check(
    config: FactoryConfig, run_id: str
) -> None:
    limit = config.limits.attempts_per_check
    runner = ListRunner([result(None, SessionStatus.FAILED)] * limit)
    with pytest.raises(SummaryError, match=f"failed {limit} time"):
        SessionSummarizer(config, run_id, runner)(FACTS)
    # A later call numbers its sessions after the saved ones.
    again = ListRunner([result({"summary": "ok"})])
    assert SessionSummarizer(config, run_id, again)(FACTS) == "ok"
    assert again.bundles[0]["attempt"] == limit + 1


def test_a_guard_block_ends_the_summary_at_once(config: FactoryConfig, run_id: str) -> None:
    events: Events = []
    block = {"guard": "secrets", "rule": "secret-file", "tool": "read_file"}
    runner = ListRunner([result({"summary": "x"}, guard_blocks=[block])])
    with pytest.raises(SummaryError, match="guard"):
        SessionSummarizer(config, run_id, runner, on_event=sink(events))(FACTS)
    assert kinds(events) == [BLOCKED_EVENT] and events[0][2]["stop_code"] == "STUCK-SAFETY"


def test_a_failing_summarizer_leaves_the_issue_saying_not_available(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
) -> None:
    released(config, session_factory, index, run_id)
    runner = ListRunner([result(None, SessionStatus.FAILED)] * config.limits.attempts_per_check)
    pack = build(
        config, session_factory, run_id, summarize=SessionSummarizer(config, run_id, runner)
    )
    gate = gate_for(config, session_factory, run_id, pack.pack_path)
    body = json.loads(gate.issue_path.read_text(encoding="utf-8"))["body"]
    assert f"{SUMMARY_LABEL} not available" in body


def _big_facts() -> dict[str, Any]:
    """Facts shaped like run 8's: 10 stories, 64 table rows, 28 long escalations."""
    commits = [f"{n:040x}" for n in range(8)]
    long_text = "x" * 1500
    stories = [
        {
            "key": f"P-{n}",
            "summary": f"Story {n}",
            "branch": f"story/P-{n}",
            "head": commits[0],
            "merge_commit": commits[1],
            "merged_at": "2026-11-29T00:00:00+00:00",
            "review_round": 1,
            "gate_ok": True,
            "tests": {f"@AC-{n:03d}": "pass", f"@AC-{n:03d}:unit": "fail" if n == 3 else "pass"},
            "traceability": {
                "ok": n != 4,
                "passing_acs": [f"AC-{n:03d}"],
                "missing_acs": ["AC-099"] if n == 4 else [],
                "not_passing_acs": [],
                "unlinked_commits": [],
                "linked_commits": commits,
                "acs": [{"ac": f"AC-{n:03d}", "commits": commits, "test_files": ["t.rs"] * 5}] * 6,
            },
        }
        for n in range(10)
    ]
    table = [
        {
            "requirement": f"BR-{n:02d}",
            "ac": f"AC-{n:03d}",
            "stories": ["P-1"],
            "tasks": ["P-2"],
            "commits": commits,
            "test_files": ["tests/a.rs", "tests/b.rs"],
            "tests": [{"id": f"@AC-{n:03d}", "result": "pass"}],
            "result": "pass",
            "hidden_scenarios": [{"hs_id": "HS-01", "passed": n != 5}],
        }
        for n in range(63)
    ] + [
        {
            "requirement": "BR-99",
            "ac": None,
            "stories": [],
            "tasks": [],
            "commits": [],
            "test_files": [],
            "tests": [],
            "result": "no AC",
            "hidden_scenarios": [],
        }
    ]
    escalations = [
        {
            "id": f"00000000-0000-0000-0000-{n:012d}",
            "kind": "escalation",
            "stop_code": "STUCK-CONFLICT",
            "status": "resolved",
            "story": "P-1",
            "task": "P-2",
            "ids": ["AC-001"],
            "question": long_text,
            "issue_ref": "D:\\" + "a\\" * 80 + "issue.json",
            "answer": long_text,
            "created_at": "2026-11-28T00:00:00+00:00",
            "resolved_at": "2026-11-28T01:00:00+00:00",
        }
        for n in range(28)
    ]
    decisions = [
        {
            "id": f"d{n}",
            "escalation_id": e["id"],
            "title": "answer",
            "answer": long_text,
            "doc_path": "docs/decisions/x.md",
            "created_at": "2026-11-28T00:00:00+00:00",
        }
        for n, e in enumerate(escalations)
    ] + [
        {
            "id": "release",
            "escalation_id": None,
            "title": "release decision",
            "answer": "no-go",
            "doc_path": None,
            "created_at": "2026-11-28T00:00:00+00:00",
        }
    ]
    return {
        "format": "factory-evidence/1",
        "run_id": "r",
        "commit": commits[0],
        "image_digest": commits[0],
        "verdicts": {"tests_passed": True, "requirements_passing": False},
        "staging": {
            "current": {
                "deploy": 2,
                "status": "deployed",
                "commit": commits[0],
                "steps": [{"name": "build", "result": "pass", "command": "c" * 200}],
            },
            "deploys": [
                {"deploy": 1, "status": "failed", "failed_step": "build", "record": "x"},
                {"deploy": 2, "status": "deployed", "failed_step": None, "record": "y"},
            ],
        },
        "hidden_scenarios": {
            "passed": False,
            "failures": [{"hs_id": "HS-01", "expected": "0", "actual": "1"}],
            "scenarios": [
                {"hs_id": f"HS-{n:02d}", "passed": n != 1, "expected": "e" * 50, "actual": "a"}
                for n in range(1, 13)
            ],
        },
        "stories": stories,
        "test_logs": [
            {"story": "P-1", "task": "P-2", "log": "l" * 80, "found": n != 0} for n in range(20)
        ],
        "traceability": table,
        "rebuild_rounds": [{"story": "P-5", "round": 1}],
        "decisions": decisions,
        "escalations": escalations,
        "files": [
            {"path": f"files/{n}", "sha256": "f" * 64, "source": "s" * 80} for n in range(36)
        ],
    }


def test_the_summary_bundle_is_a_digest_that_keeps_what_is_not_passing() -> None:
    facts = _big_facts()
    full = len(json.dumps(facts, indent=2, sort_keys=True))
    bundle = summary_bundle(facts, run_id="r", attempt=1, problems=[])
    size = len(json.dumps(bundle, indent=2, sort_keys=True))
    assert size < full / 3 and size < 40_000
    digest = bundle["facts"]
    assert digest["verdicts"] == facts["verdicts"] and digest["commit"] == facts["commit"]
    assert digest["rebuild_rounds"] == facts["rebuild_rounds"]
    assert digest["files"] == {"count": 36} and digest["test_logs"] == {"count": 20, "missing": 1}
    assert digest["staging"]["deploys"][0]["failed_step"] == "build"
    assert digest["hidden_scenarios"]["failures"] == facts["hidden_scenarios"]["failures"]
    assert {s["hs_id"]: s["passed"] for s in digest["hidden_scenarios"]["scenarios"]}[
        "HS-01"
    ] is False
    story3, story4 = digest["stories"][3], digest["stories"][4]
    assert story3["tests_not_passing"] == ["@AC-003:unit"] and story3["tests_passing"] == 1
    assert story4["traceability"]["missing_acs"] == ["AC-099"] and story4["merged"] is True
    trace = digest["traceability"]
    assert trace["rows"] == 64 and trace["by_result"] == {"pass": 63, "no AC": 1}
    assert [(r["ac"], r["result"], r["failed_hidden_scenarios"]) for r in trace["not_passing"]] == [
        ("AC-005", "pass", ["HS-01"]),
        (None, "no AC", []),
    ]
    first = digest["escalations"][0]
    assert "issue_ref" not in first and first["stop_code"] == "STUCK-CONFLICT"
    assert first["question"].endswith("[cut]") and len(first["question"]) <= TEXT_CHARS + 6
    # Only the decision with no listed escalation is kept.
    assert digest["decisions"] == [{"title": "release decision", "answer": "no-go"}]
    assert summary_facts({"run_id": "r", "new_key": [1]}) == {"run_id": "r", "new_key": [1]}


def test_the_fake_runner_scripts_the_summary_role(config: FactoryConfig, run_id: str) -> None:
    runner = FakeAgentRunner(
        {(SUMMARY_TASK, ROLE, 1): result({"summary": "Scripted."})},
    )
    assert SessionSummarizer(config, run_id, runner)(FACTS) == "Scripted."
