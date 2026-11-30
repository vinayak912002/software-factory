"""Jira status writer in file mode (E2-S7-T1, brief §7.14, decision 0059)."""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml
from sqlalchemy import Engine, create_engine, event, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from factory.checks.watchdog import SESSION_STARTED_EVENT as WATCHDOG_SESSION_STARTED
from factory.config import FactoryConfig, load_config
from factory.db import metadata
from factory.db.models import Event, Risk
from factory.db.models import Run as RunRow
from factory.db.models import Story as StoryRow
from factory.db.models import Task as TaskRow
from factory.escalation.github_issues import escalation_issue_path, plan_approval_issue_path
from factory.jira.plan_loader import ChecklistItem, Epic, JiraPlan, Story, Task
from factory.jira.tracker import (
    SESSION_STARTED_EVENT,
    STORY_MERGED_EVENT,
    STORY_PR_OPENED_EVENT,
    FileJiraTracker,
    IssueLinks,
    JiraProgress,
    JiraStatus,
    LiveJiraTracker,
    StatusChange,
    TrackerError,
    jira_dir,
    open_tracker,
    task_change,
)
from factory.observability.events import (
    EventContext,
    RecordedEvent,
    database_event_sink,
    record_event,
)

TEMPLATE = Path(__file__).resolve().parents[2] / "factory.yaml.example"
ENV = {
    "LLM_PROXY_URL": "http://localhost:4000",
    "LLM_PROXY_ADMIN_KEY": "admin-key",
    "DATABASE_URL": "postgresql+psycopg://factory:factory@localhost:5432/factory",
}
RUN = "6f1d2c3b-0000-4000-8000-000000000001"
STORY = "PROJ-2"
TASK = "PROJ-3"
OTHER = "PROJ-4"
ESCALATION = "6f1d2c3b-0000-4000-8000-0000000000e1"
T0 = datetime(2026, 11, 16, 12, 0, tzinfo=UTC)


@pytest.fixture
def config(tmp_path: Path) -> FactoryConfig:
    data = yaml.safe_load(TEMPLATE.read_text(encoding="utf-8"))
    data["workspace_root"] = str(tmp_path / "ws")
    data["pack_path"] = str(tmp_path / "pack")
    path = tmp_path / "factory.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return load_config(path, environ=ENV)


class Clock:
    def __init__(self) -> None:
        self.ticks = 0

    def __call__(self) -> datetime:
        self.ticks += 1
        return T0 + timedelta(seconds=self.ticks)


@pytest.fixture
def tracker(config: FactoryConfig) -> FileJiraTracker:
    return FileJiraTracker.for_run(config, RUN, now=Clock())


@pytest.fixture
def progress(config: FactoryConfig, tracker: FileJiraTracker) -> JiraProgress:
    return JiraProgress.for_run(config, RUN, tracker=tracker)


def ev(kind: str, task: str | None = TASK, story: str | None = STORY, **data: Any) -> RecordedEvent:
    return RecordedEvent(
        event_id=uuid.uuid4(),
        run_id=uuid.UUID(RUN),
        story_key=story,
        task_key=task,
        kind=kind,
        message=f"{task}: {kind}",
        data=data,
    )


def started(step: str, session: int = 1, task: str = TASK) -> RecordedEvent:
    return ev(SESSION_STARTED_EVENT, task, step=step, session=session, role="x", model="m")


def escalated(ident: str = ESCALATION, task: str = TASK) -> RecordedEvent:
    return ev(
        "rpi_task_escalated",
        task,
        step="plan",
        stop_code="STUCK-LIMIT",
        reason="budget",
        escalation_id=ident,
        plan_round=0,
    )


def issue_file(path: Path, github: dict[str, Any] | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    data: dict[str, Any] = {"state": "open"}
    if github is not None:
        data["github"] = github
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def status_file(config: FactoryConfig) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((jira_dir(config, RUN) / "status.json").read_text("utf-8"))
    return data


def change_lines(config: FactoryConfig) -> list[dict[str, Any]]:
    text = (jira_dir(config, RUN) / "changes.jsonl").read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines()]


# --- the mapping (§7.14) -------------------------------------------------------------


def test_session_start_is_in_progress_naming_the_step(config: FactoryConfig) -> None:
    change = task_change(started("critique", 2), IssueLinks(config, RUN))
    assert change == StatusChange(
        issue=TASK,
        change_id="critique-2",
        issue_type="task",
        status=JiraStatus.IN_PROGRESS,
        comment="In Progress: RPI step critique, session 2.",
        story=STORY,
        source=SESSION_STARTED_EVENT,
    )


def test_session_event_name_matches_the_watchdog() -> None:
    assert SESSION_STARTED_EVENT == WATCHDOG_SESSION_STARTED


@pytest.mark.parametrize(
    ("label", "passed", "change_id", "comment"),
    [
        ("baseline", False, "tests-baseline", "In Progress: RPI step baseline tests failed."),
        ("attempt-1", True, "tests-attempt-1", "In Progress: RPI step test run attempt-1 passed."),
        ("attempt-2", False, "tests-attempt-2", "In Progress: RPI step test run attempt-2 failed."),
    ],
)
def test_test_runs_are_in_progress(
    config: FactoryConfig, label: str, passed: bool, change_id: str, comment: str
) -> None:
    change = task_change(ev("rpi_tests", label=label, passed=passed), IssueLinks(config, RUN))
    assert change is not None
    assert (change.change_id, change.status, change.comment) == (
        change_id,
        JiraStatus.IN_PROGRESS,
        comment,
    )


def test_finished_task_is_done(config: FactoryConfig) -> None:
    change = task_change(ev("rpi_task_done", step="test_run"), IssueLinks(config, RUN))
    assert change is not None
    assert (change.change_id, change.status) == ("done", JiraStatus.DONE)


def test_escalated_task_is_blocked_with_the_dry_run_issue_path(config: FactoryConfig) -> None:
    issue_file(escalation_issue_path(config, RUN, ESCALATION))
    change = task_change(escalated(), IssueLinks(config, RUN))
    assert change is not None
    path = f"runs/{RUN}/github/issues/{ESCALATION}.json"
    assert change.status == JiraStatus.BLOCKED
    assert change.change_id == f"escalated-{ESCALATION}"
    assert change.link == path
    assert change.comment == f"Blocked: STUCK-LIMIT at the plan step. GitHub issue: {path}."


def test_escalated_task_links_the_live_issue_url(config: FactoryConfig) -> None:
    url = "https://github.com/owner/app/issues/7"
    issue_file(
        escalation_issue_path(config, RUN, ESCALATION),
        {"repo": "owner/app", "number": 7, "url": url},
    )
    change = task_change(escalated(), IssueLinks(config, RUN))
    assert change is not None and change.link == url
    assert change.comment.endswith(f"GitHub issue: {url}.")


def test_escalation_without_an_issue_file_says_so(config: FactoryConfig) -> None:
    change = task_change(escalated(), IssueLinks(config, RUN))
    assert change is not None and change.link is None
    assert change.status == JiraStatus.BLOCKED
    assert change.comment.endswith(f"No GitHub issue was found for escalation {ESCALATION}.")


def test_awaiting_plan_approval_is_blocked_with_the_approval_issue(config: FactoryConfig) -> None:
    issue_file(plan_approval_issue_path(config, RUN, f"{TASK}.plan-2"))
    change = task_change(
        ev("rpi_task_awaiting_approval", step="await_plan_approval", plan_round=2),
        IssueLinks(config, RUN),
    )
    assert change is not None
    assert change.status == JiraStatus.BLOCKED
    assert change.change_id == "plan-approval-2"
    assert change.link == f"runs/{RUN}/github/plan-approvals/{TASK}.plan-2.json"
    assert "approve plan round 2" in change.comment and change.link in change.comment


def test_owner_blocked_plan_is_blocked(config: FactoryConfig) -> None:
    change = task_change(ev("rpi_task_stopped", plan_round=1), IssueLinks(config, RUN))
    assert change is not None
    assert (change.change_id, change.status) == ("stopped-1", JiraStatus.BLOCKED)
    assert "the owner blocked plan round 1" in change.comment


@pytest.mark.parametrize(
    "event",
    [
        ev("rpi_session", step="plan", session=1),
        ev("cost_mismatch"),
        ev("stall_restart"),
        ev(SESSION_STARTED_EVENT, task=None, step="plan", session=1),
    ],
)
def test_other_events_change_nothing(config: FactoryConfig, event: RecordedEvent) -> None:
    assert task_change(event, IssueLinks(config, RUN)) is None


def test_tracked_event_without_its_data_raises(config: FactoryConfig) -> None:
    with pytest.raises(TrackerError, match="escalation_id"):
        task_change(ev("rpi_task_escalated", step="plan"), IssueLinks(config, RUN))


# --- the file tracker ----------------------------------------------------------------


def test_write_appends_the_change_and_rewrites_the_status(
    config: FactoryConfig, tracker: FileJiraTracker
) -> None:
    change = StatusChange(TASK, "research-1", "task", JiraStatus.IN_PROGRESS, "c", story=STORY)
    assert tracker.write(change) is True
    [line] = change_lines(config)
    assert line == {
        "id": "research-1",
        "issue": TASK,
        "type": "task",
        "story": STORY,
        "from": None,
        "status": "In Progress",
        "comment": "c",
        "link": None,
        "source": "",
        "at": (T0 + timedelta(seconds=1)).isoformat(),
    }
    assert status_file(config) == {
        "format": "factory-jira-status/1",
        "issues": {
            TASK: {
                "type": "task",
                "story": STORY,
                "status": "In Progress",
                "comment": "c",
                "link": None,
                "change": "research-1",
                "at": line["at"],
            }
        },
    }
    assert not list(jira_dir(config, RUN).glob(".*.tmp"))


def test_writing_the_same_change_twice_records_it_once(
    config: FactoryConfig, tracker: FileJiraTracker
) -> None:
    change = StatusChange(TASK, "done", "task", JiraStatus.DONE, "done")
    assert tracker.write(change) is True
    before = (jira_dir(config, RUN) / "changes.jsonl").read_bytes()
    assert tracker.write(change) is False
    # A new tracker (a rerun) also sees it.
    assert FileJiraTracker.for_run(config, RUN).write(change) is False
    assert (jira_dir(config, RUN) / "changes.jsonl").read_bytes() == before
    # The same change ID on another issue is another change.
    assert tracker.write(StatusChange(OTHER, "done", "task", JiraStatus.DONE, "done")) is True
    assert [(c["issue"], c["id"]) for c in change_lines(config)] == [
        (TASK, "done"),
        (OTHER, "done"),
    ]


def test_from_is_the_previous_status(config: FactoryConfig, tracker: FileJiraTracker) -> None:
    tracker.write(StatusChange(TASK, "to-do", "task", JiraStatus.TO_DO, "n"))
    tracker.write(StatusChange(TASK, "research-1", "task", JiraStatus.IN_PROGRESS, "r"))
    tracker.write(StatusChange(TASK, "done", "task", JiraStatus.DONE, "d"))
    assert [(c["from"], c["status"]) for c in change_lines(config)] == [
        (None, "To Do"),
        ("To Do", "In Progress"),
        ("In Progress", "Done"),
    ]
    assert tracker.statuses()[TASK]["status"] == "Done"


def test_a_lost_status_file_is_rebuilt_on_the_next_write(
    config: FactoryConfig, tracker: FileJiraTracker
) -> None:
    change = StatusChange(TASK, "done", "task", JiraStatus.DONE, "d")
    tracker.write(change)
    expected = status_file(config)
    (jira_dir(config, RUN) / "status.json").unlink()  # as if the crash came before it
    assert tracker.write(change) is False
    assert status_file(config) == expected


def test_a_torn_last_line_is_cut_off(config: FactoryConfig, tracker: FileJiraTracker) -> None:
    tracker.write(StatusChange(TASK, "research-1", "task", JiraStatus.IN_PROGRESS, "r"))
    path = jira_dir(config, RUN) / "changes.jsonl"
    with path.open("ab") as file:
        file.write(b'{"id": "plan-1", "iss')
    assert tracker.write(StatusChange(TASK, "plan-1", "task", JiraStatus.IN_PROGRESS, "p")) is True
    assert [c["id"] for c in change_lines(config)] == ["research-1", "plan-1"]


def test_a_broken_complete_line_raises(config: FactoryConfig, tracker: FileJiraTracker) -> None:
    folder = jira_dir(config, RUN)
    folder.mkdir(parents=True)
    (folder / "changes.jsonl").write_text("not json\n", encoding="utf-8")
    with pytest.raises(TrackerError, match="line 1"):
        tracker.statuses()


def test_live_tracker_is_out_of_scope() -> None:
    live = LiveJiraTracker()
    with pytest.raises(NotImplementedError, match="out of MVP scope"):
        live.write(StatusChange(TASK, "done", "task", JiraStatus.DONE, "d"))
    with pytest.raises(NotImplementedError):
        live.statuses()


def test_file_mode_opens_the_file_tracker(config: FactoryConfig) -> None:
    opened = open_tracker(config, RUN)
    assert isinstance(opened, FileJiraTracker)
    assert opened.folder == config.workspace_root / "runs" / RUN / "jira"


# --- the progress observer: tasks and their story ------------------------------------


def plan() -> JiraPlan:
    def task(key: str) -> Task:
        return Task(
            key=key,
            id=key,
            summary=key,
            story_key=STORY,
            layer="domain",
            risk="low",
            files=(),
            ac_ids=("AC-001",),
            br_ids=(),
            test_ids=(),
            depends_on=(),
            checklist=(ChecklistItem("x"),),
        )

    return JiraPlan(
        epics=(Epic("PROJ-1", "1", "epic"),),
        stories=(Story(STORY, "2", "story", "PROJ-1"),),
        tasks=(task(TASK), task(OTHER)),
    )


def statuses(progress: JiraProgress) -> dict[str, str]:
    return {k: v["status"] for k, v in progress.tracker.statuses().items()}


def test_import_marks_every_story_and_task_to_do_once(
    config: FactoryConfig, progress: JiraProgress
) -> None:
    written = progress.imported(plan())
    assert [(c.issue, c.status) for c in written] == [
        (STORY, JiraStatus.TO_DO),
        (TASK, JiraStatus.TO_DO),
        (OTHER, JiraStatus.TO_DO),
    ]
    assert progress.imported(plan()) == []
    assert statuses(progress) == {STORY: "To Do", TASK: "To Do", OTHER: "To Do"}
    assert status_file(config)["issues"][TASK]["story"] == STORY


def test_first_task_start_moves_the_story_to_in_progress(progress: JiraProgress) -> None:
    progress.imported(plan())
    written = progress(started("research"))
    assert [(c.issue, c.status, c.change_id) for c in written] == [
        (TASK, JiraStatus.IN_PROGRESS, "research-1"),
        (STORY, JiraStatus.IN_PROGRESS, f"{TASK}:research-1"),
    ]
    assert written[1].comment == f"In Progress: task {TASK} started."
    # The story is already in progress: the next step changes only the task.
    assert [c.issue for c in progress(started("plan"))] == [TASK]
    assert [c.issue for c in progress(started("research", task=OTHER))] == [OTHER]


def test_blocked_task_blocks_its_story_until_none_is_blocked(
    config: FactoryConfig, progress: JiraProgress
) -> None:
    progress.imported(plan())
    progress(started("research"))
    issue_file(escalation_issue_path(config, RUN, ESCALATION))
    second = "6f1d2c3b-0000-4000-8000-0000000000e2"

    written = progress(escalated())
    assert [(c.issue, c.status) for c in written] == [
        (TASK, JiraStatus.BLOCKED),
        (STORY, JiraStatus.BLOCKED),
    ]
    link = f"runs/{RUN}/github/issues/{ESCALATION}.json"
    assert written[1].link == link
    assert written[1].comment == f"Blocked: task {TASK} is blocked. GitHub issue: {link}."

    # A second blocked task: the story is already blocked.
    assert [c.issue for c in progress(escalated(second, task=OTHER))] == [OTHER]
    # One resumes; the other still blocks the story.
    assert [c.issue for c in progress(started("plan"))] == [TASK]
    assert statuses(progress)[STORY] == "Blocked"
    # The last one resumes: the story is back in progress.
    written = progress(started("plan", task=OTHER))
    assert [(c.issue, c.status) for c in written] == [
        (OTHER, JiraStatus.IN_PROGRESS),
        (STORY, JiraStatus.IN_PROGRESS),
    ]
    assert written[1].comment == f"In Progress: task {OTHER} is no longer blocked."


def test_repeated_events_write_nothing_new(config: FactoryConfig, progress: JiraProgress) -> None:
    progress.imported(plan())
    for each in (started("research"), escalated()):
        progress(each)
    before = change_lines(config)
    # A rerun node emits its end event again, with a new event row.
    assert progress(escalated()) == []
    assert progress(started("research")) == []
    assert change_lines(config) == before


def test_pull_request_and_merge_move_the_story(progress: JiraProgress) -> None:
    progress.imported(plan())
    pull = "https://github.com/owner/app/pull/3"
    [review] = progress(ev(STORY_PR_OPENED_EVENT, task=None, pull_request=pull))
    assert (review.issue, review.status, review.link) == (STORY, JiraStatus.IN_REVIEW, pull)
    [merged] = progress(ev(STORY_MERGED_EVENT, task=None, pull_request=pull))
    assert (merged.issue, merged.status) == (STORY, JiraStatus.DONE)
    assert progress(ev(STORY_MERGED_EVENT, task=None, pull_request=pull)) == []


def test_an_event_of_another_run_is_refused(progress: JiraProgress) -> None:
    other = RecordedEvent(uuid.uuid4(), uuid.uuid4(), STORY, TASK, "rpi_task_done", "", {})
    with pytest.raises(TrackerError, match="sent to the tracker"):
        progress(other)


# --- the hook: the code that writes ``events`` rows ----------------------------------


@pytest.fixture
def engine() -> Iterator[Engine]:
    eng = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )

    @event.listens_for(eng, "connect")
    def _fk_on(dbapi_conn, _record):  # type: ignore[no-untyped-def]
        dbapi_conn.execute("PRAGMA foreign_keys=ON")

    metadata.create_all(eng)
    yield eng
    eng.dispose()


@pytest.fixture
def rows(engine: Engine) -> EventContext:
    with Session(engine) as db, db.begin():
        story = StoryRow(run=RunRow(id=uuid.UUID(RUN)), jira_key=STORY, title="s")
        story.tasks = [TaskRow(jira_key=TASK, title="t", risk=Risk.LOW)]
        db.add(story)
        db.flush()
        return EventContext(uuid.UUID(RUN), story.id, story.tasks[0].id)


def test_record_event_sends_the_committed_event_with_jira_keys(
    engine: Engine, rows: EventContext
) -> None:
    seen: list[RecordedEvent] = []
    factory = sessionmaker(engine)
    ident = record_event(
        factory, rows, "rpi_task_done", "PROJ-3: done", {"step": "x"}, observer=seen.append
    )
    [got] = seen
    assert got == RecordedEvent(
        ident, uuid.UUID(RUN), STORY, TASK, "rpi_task_done", "PROJ-3: done", {"step": "x"}
    )
    with Session(engine) as db:
        assert db.scalars(select(Event.kind)).all() == ["rpi_task_done"]


def test_event_sink_with_the_progress_observer_tracks_the_task(
    config: FactoryConfig, engine: Engine, rows: EventContext, progress: JiraProgress
) -> None:
    sink = database_event_sink(sessionmaker(engine), rows, observer=progress)
    sink(SESSION_STARTED_EVENT, "started", {"step": "research", "session": 1})
    sink("rpi_session", "ended", {"step": "research", "session": 1})
    sink("rpi_task_done", "done", {"step": "test_run"})
    assert [(c["issue"], c["status"]) for c in change_lines(config)] == [
        (TASK, "In Progress"),
        (STORY, "In Progress"),
        (TASK, "Done"),
    ]


def test_run_level_events_reach_the_observer_without_keys(
    engine: Engine, rows: EventContext
) -> None:
    seen: list[RecordedEvent] = []
    record_event(
        sessionmaker(engine), EventContext(rows.run_id), "run_started", "", {}, observer=seen.append
    )
    assert (seen[0].story_key, seen[0].task_key) == (None, None)


def test_a_rebuild_tasks_events_change_nothing_in_jira(
    config: FactoryConfig, progress: JiraProgress
) -> None:
    """A rebuild round's fix task ``<story>-R<n>`` has no Jira issue (decision 0137)."""
    fix = f"{STORY}-R1"
    assert progress(started("research", task=fix)) == []
    assert progress(ev("rpi_task_done", task=fix, step="test_run")) == []
    assert not (jira_dir(config, RUN) / "changes.jsonl").exists()
