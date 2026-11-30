"""Jira progress tracking: one status change and comment per state change (brief §7.14).

The factory writes to Jira and never reads it back. Edits made in Jira are ignored.
Every state change of a story or task writes a Jira status and a short comment. Factory
states map to Jira statuses as follows:

==========================================  ============  ==============================
Factory state                               Jira status   Comment
==========================================  ============  ==============================
Not started (imported)                      To Do         ``Not started.``
Tests being written, or any RPI step        In Progress   names the step
Story pull request open                     In Review     links the pull request
Escalated, awaiting plan approval, or the   Blocked       links the GitHub issue
owner blocked the plan
Task finished its chain; story merged       Done
==========================================  ============  ==============================

Design (decision 0059):

- :class:`JiraTracker` stores changes. :class:`FileJiraTracker` is ``jira.mode: file``:
  it appends each change to ``<workspace_root>/runs/<run-id>/jira/changes.jsonl`` and
  rewrites ``jira/status.json`` (the latest change of every issue, rebuilt from the
  whole change log) atomically. :class:`LiveJiraTracker` is out of MVP scope.
- A change is identified by ``(issue key, change id)``. The change id comes from the
  change itself, such as ``research-1`` or ``escalated-<escalation-id>``, not from the
  event row, because a rerun node emits its end event again. A change already in the log
  is not written twice.
- :class:`JiraProgress` is the ``events`` observer
  (``database_event_sink(..., observer=)``). It turns each task event into at most one
  task change, then derives the story's change from its tasks: the first task to start
  moves the story to In Progress, a blocked task blocks it, and it returns to
  In Progress once none of its tasks is blocked. :data:`STORY_PR_OPENED_EVENT` and
  :data:`STORY_MERGED_EVENT` are the story-level events of E3's pull request and merge.
"""

from __future__ import annotations

import json
import os
import threading
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, Final, Literal, Protocol

from factory.config import FactoryConfig
from factory.jira.plan_loader import JiraPlan, parse_rebuild_task_key
from factory.observability.events import RecordedEvent

JIRA_DIR: Final = "jira"
CHANGES_FILE: Final = "changes.jsonl"
STATUS_FILE: Final = "status.json"
STATUS_FORMAT: Final = "factory-jira-status/1"

#: Task events (the RPI chain's) that change a task's Jira status.
SESSION_STARTED_EVENT: Final = "rpi_session_started"
TESTS_EVENT: Final = "rpi_tests"
TASK_DONE_EVENT: Final = "rpi_task_done"
TASK_ESCALATED_EVENT: Final = "rpi_task_escalated"
TASK_AWAITING_APPROVAL_EVENT: Final = "rpi_task_awaiting_approval"
TASK_STOPPED_EVENT: Final = "rpi_task_stopped"
#: Story events (E3): ``data["pull_request"]`` is the pull request's URL or file path.
STORY_PR_OPENED_EVENT: Final = "story_pr_opened"
STORY_MERGED_EVENT: Final = "story_merged"

TRACKED_EVENTS: Final = frozenset(
    {
        SESSION_STARTED_EVENT,
        TESTS_EVENT,
        TASK_DONE_EVENT,
        TASK_ESCALATED_EVENT,
        TASK_AWAITING_APPROVAL_EVENT,
        TASK_STOPPED_EVENT,
        STORY_PR_OPENED_EVENT,
        STORY_MERGED_EVENT,
    }
)

IssueType = Literal["story", "task"]


class JiraStatus(StrEnum):
    """The Jira statuses of §7.14."""

    TO_DO = "To Do"
    IN_PROGRESS = "In Progress"
    IN_REVIEW = "In Review"
    BLOCKED = "Blocked"
    DONE = "Done"


class TrackerError(Exception):
    """The change log cannot be read or a tracked event lacks the data it needs."""


@dataclass(frozen=True)
class StatusChange:
    """One Jira status change and its comment, for one issue."""

    issue: str
    change_id: str
    issue_type: IssueType
    status: JiraStatus
    comment: str
    story: str | None = None
    """The task's story; ``None`` for a story."""
    link: str | None = None
    """The GitHub issue or pull request the comment links: a URL or a workspace path."""
    source: str = ""
    """The event kind the change came from."""

    def to_json(self, previous: str | None, at: datetime) -> dict[str, Any]:
        return {
            "id": self.change_id,
            "issue": self.issue,
            "type": self.issue_type,
            "story": self.story,
            "from": previous,
            "status": self.status.value,
            "comment": self.comment,
            "link": self.link,
            "source": self.source,
            "at": at.astimezone(UTC).isoformat(),
        }


class JiraTracker(Protocol):
    """Where Jira status changes go."""

    def write(self, change: StatusChange) -> bool:
        """Record ``change``; ``False`` when ``(issue, change_id)`` was already recorded."""
        ...

    def statuses(self) -> dict[str, dict[str, Any]]:
        """The latest change of every tracked issue, by issue key."""
        ...


def jira_dir(config: FactoryConfig, run_id: str) -> Path:
    """``<workspace_root>/runs/<run-id>/jira/`` (brief §7.13)."""
    return config.runs_dir(run_id) / JIRA_DIR


#: One lock for every file tracker in the process: parallel stories share a run folder.
_LOCK = threading.Lock()


def _now() -> datetime:
    return datetime.now(UTC)


class FileJiraTracker:
    """``jira.mode: file``: ``changes.jsonl`` plus ``status.json`` in ``folder``."""

    def __init__(self, folder: Path, *, now: Callable[[], datetime] = _now) -> None:
        self.folder = folder
        self.now = now

    @classmethod
    def for_run(
        cls, config: FactoryConfig, run_id: str, *, now: Callable[[], datetime] = _now
    ) -> FileJiraTracker:
        return cls(jira_dir(config, run_id), now=now)

    @property
    def changes_path(self) -> Path:
        return self.folder / CHANGES_FILE

    @property
    def status_path(self) -> Path:
        return self.folder / STATUS_FILE

    def write(self, change: StatusChange) -> bool:
        with _LOCK:
            changes = self._load()
            if any(c["issue"] == change.issue and c["id"] == change.change_id for c in changes):
                self._write_status(changes)  # repairs a status file a crash left behind
                return False
            current = fold_statuses(changes).get(change.issue)
            entry = change.to_json(current["status"] if current else None, self.now())
            line = json.dumps(entry, ensure_ascii=False, allow_nan=False) + "\n"
            self.folder.mkdir(parents=True, exist_ok=True)
            with self.changes_path.open("a", encoding="utf-8", newline="\n") as file:
                file.write(line)
                file.flush()
                os.fsync(file.fileno())
            self._write_status([*changes, entry])
            return True

    def changes(self) -> list[dict[str, Any]]:
        """Every recorded change, oldest first."""
        with _LOCK:
            return self._load()

    def statuses(self) -> dict[str, dict[str, Any]]:
        with _LOCK:
            return fold_statuses(self._load())

    def _load(self) -> list[dict[str, Any]]:
        """The change log; a torn last line (a write cut off by a crash) is cut off."""
        path = self.changes_path
        if not path.is_file():
            return []
        raw = path.read_bytes()
        if raw and not raw.endswith(b"\n"):
            keep = raw.rfind(b"\n") + 1
            with path.open("r+b") as file:
                file.truncate(keep)
            raw = raw[:keep]
        out: list[dict[str, Any]] = []
        for number, line in enumerate(raw.decode("utf-8").splitlines(), start=1):
            try:
                entry = json.loads(line)
            except json.JSONDecodeError as error:
                raise TrackerError(f"{path}: line {number} is not JSON: {error}") from error
            if not isinstance(entry, dict) or not {"id", "issue", "status"} <= entry.keys():
                raise TrackerError(f"{path}: line {number} is not a status change")
            out.append(entry)
        return out

    def _write_status(self, changes: list[dict[str, Any]]) -> None:
        data = {"format": STATUS_FORMAT, "issues": fold_statuses(changes)}
        text = json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
        path = self.status_path
        if path.is_file() and path.read_text(encoding="utf-8") == text:
            return
        self.folder.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(f".{path.name}.tmp")
        temp.write_text(text, encoding="utf-8", newline="\n")
        temp.replace(path)


class LiveJiraTracker:
    """Writes to a Jira Cloud site: out of MVP scope (open question Q7)."""

    def write(self, change: StatusChange) -> bool:
        raise NotImplementedError("live Jira tracking is out of MVP scope; use jira.mode: file")

    def statuses(self) -> dict[str, dict[str, Any]]:
        raise NotImplementedError("live Jira tracking is out of MVP scope; use jira.mode: file")


def open_tracker(config: FactoryConfig, run_id: str) -> JiraTracker:
    """The tracker for ``jira.mode`` (only ``file`` exists in the MVP)."""
    if config.jira.mode == "file":
        return FileJiraTracker.for_run(config, run_id)
    raise NotImplementedError(f"jira.mode {config.jira.mode!r} is out of MVP scope")


def fold_statuses(changes: Iterable[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    """The latest change of every issue, by issue key in key order."""
    latest: dict[str, dict[str, Any]] = {}
    for change in changes:
        latest[str(change["issue"])] = {
            "type": change.get("type"),
            "story": change.get("story"),
            "status": change["status"],
            "comment": change.get("comment"),
            "link": change.get("link"),
            "change": change["id"],
            "at": change.get("at"),
        }
    return dict(sorted(latest.items()))


# --- links to GitHub issues ----------------------------------------------------------


class IssueLinks:
    """The GitHub issue a ``Blocked`` comment links: its URL, else its workspace path.

    A live issue's file holds ``github.url`` (decision 0053); a dry-run issue is the file
    itself. ``None`` when no issue file exists.
    """

    def __init__(self, config: FactoryConfig, run_id: str) -> None:
        self.config = config
        self.run_id = run_id

    def escalation(self, escalation_id: str) -> str | None:
        from factory.escalation.github_issues import escalation_issue_path

        return self._link(escalation_issue_path(self.config, self.run_id, escalation_id))

    def plan_approval(self, task_key: str, plan_round: int) -> str | None:
        from factory.escalation.github_issues import plan_approval_issue_path

        approval_id = f"{task_key}.plan-{plan_round}"
        return self._link(plan_approval_issue_path(self.config, self.run_id, approval_id))

    def _link(self, path: Path) -> str | None:
        if not path.is_file():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            data = None
        github = data.get("github") if isinstance(data, dict) else None
        if isinstance(github, dict) and isinstance(github.get("url"), str):
            return str(github["url"])
        root = self.config.workspace_root.resolve()
        return path.resolve().relative_to(root).as_posix()


# --- events to changes ---------------------------------------------------------------


def _need(event: RecordedEvent, key: str) -> Any:
    value = event.data.get(key)
    if value is None:
        raise TrackerError(f"{event.kind} event {event.event_id} has no {key!r}")
    return value


def _github(link: str | None, missing: str) -> str:
    return f"GitHub issue: {link}." if link else missing


def task_change(event: RecordedEvent, links: IssueLinks) -> StatusChange | None:
    """The task's change for ``event``, or ``None`` when the event changes no status."""
    task, story = event.task_key, event.story_key
    if task is None or story is None or event.kind not in TRACKED_EVENTS:
        return None

    def change(
        change_id: str, status: JiraStatus, comment: str, link: str | None = None
    ) -> StatusChange:
        return StatusChange(
            issue=task,
            change_id=change_id,
            issue_type="task",
            status=status,
            comment=comment,
            story=story,
            link=link,
            source=event.kind,
        )

    if event.kind == SESSION_STARTED_EVENT:
        step, session = _need(event, "step"), _need(event, "session")
        return change(
            f"{step}-{session}",
            JiraStatus.IN_PROGRESS,
            f"In Progress: RPI step {step}, session {session}.",
        )
    if event.kind == TESTS_EVENT:
        label = str(_need(event, "label"))
        result = "passed" if event.data.get("passed") else "failed"
        what = "baseline tests" if label == "baseline" else f"test run {label}"
        return change(
            f"tests-{label}", JiraStatus.IN_PROGRESS, f"In Progress: RPI step {what} {result}."
        )
    if event.kind == TASK_DONE_EVENT:
        return change("done", JiraStatus.DONE, "Done: the task's tests and checks passed.")
    if event.kind == TASK_ESCALATED_EVENT:
        ident = str(_need(event, "escalation_id"))
        code = event.data.get("stop_code") or "stopped"
        step = event.data.get("step") or "unknown"
        link = links.escalation(ident)
        missing = f"No GitHub issue was found for escalation {ident}."
        return change(
            f"escalated-{ident}",
            JiraStatus.BLOCKED,
            f"Blocked: {code} at the {step} step. {_github(link, missing)}",
            link,
        )
    if event.kind in (TASK_AWAITING_APPROVAL_EVENT, TASK_STOPPED_EVENT):
        plan_round = int(_need(event, "plan_round"))
        link = links.plan_approval(task, plan_round)
        missing = f"No GitHub issue was found for plan round {plan_round}."
        if event.kind == TASK_AWAITING_APPROVAL_EVENT:
            return change(
                f"plan-approval-{plan_round}",
                JiraStatus.BLOCKED,
                f"Blocked: waiting for the owner to approve plan round {plan_round}. "
                + _github(link, missing),
                link,
            )
        return change(
            f"stopped-{plan_round}",
            JiraStatus.BLOCKED,
            f"Blocked: the owner blocked plan round {plan_round}. " + _github(link, missing),
            link,
        )
    return None


def story_event_change(event: RecordedEvent) -> StatusChange | None:
    """A story-level event's change (pull request opened, merged), or ``None``."""
    story = event.story_key
    if story is None or event.task_key is not None:
        return None
    if event.kind == STORY_PR_OPENED_EVENT:
        pull = str(_need(event, "pull_request"))
        return StatusChange(
            issue=story,
            change_id=f"pull-request-{pull}",
            issue_type="story",
            status=JiraStatus.IN_REVIEW,
            comment=f"In Review: pull request {pull}.",
            link=pull,
            source=event.kind,
        )
    if event.kind == STORY_MERGED_EVENT:
        return StatusChange(
            issue=story,
            change_id="merged",
            issue_type="story",
            status=JiraStatus.DONE,
            comment="Done: the story's pull request was merged.",
            link=event.data.get("pull_request"),
            source=event.kind,
        )
    return None


def story_change(
    task: StatusChange, statuses: Mapping[str, Mapping[str, Any]]
) -> StatusChange | None:
    """The story's change after its task's ``task`` change, given the statuses after it."""
    story = task.story
    if story is None:
        return None
    current = statuses.get(story, {}).get("status", JiraStatus.TO_DO.value)
    blocked = sorted(
        key
        for key, entry in statuses.items()
        if entry.get("type") == "task"
        and entry.get("story") == story
        and entry.get("status") == JiraStatus.BLOCKED.value
    )

    def change(status: JiraStatus, comment: str, link: str | None = None) -> StatusChange:
        return StatusChange(
            issue=story,
            change_id=f"{task.issue}:{task.change_id}",
            issue_type="story",
            status=status,
            comment=comment,
            link=link,
            source=task.source,
        )

    if task.status == JiraStatus.BLOCKED:
        if current == JiraStatus.BLOCKED.value:
            return None
        where = f"GitHub issue: {task.link}." if task.link else "No GitHub issue was found."
        return change(
            JiraStatus.BLOCKED, f"Blocked: task {task.issue} is blocked. {where}", task.link
        )
    if blocked:
        return None
    if current == JiraStatus.TO_DO.value and task.status in (
        JiraStatus.IN_PROGRESS,
        JiraStatus.DONE,
    ):
        return change(JiraStatus.IN_PROGRESS, f"In Progress: task {task.issue} started.")
    if current == JiraStatus.BLOCKED.value:
        return change(
            JiraStatus.IN_PROGRESS, f"In Progress: task {task.issue} is no longer blocked."
        )
    return None


class JiraProgress:
    """The ``events`` observer that tracks one run's stories and tasks in Jira."""

    def __init__(self, tracker: JiraTracker, links: IssueLinks, run_id: str) -> None:
        self.tracker = tracker
        self.links = links
        self.run_id = run_id

    @classmethod
    def for_run(
        cls, config: FactoryConfig, run_id: str, tracker: JiraTracker | None = None
    ) -> JiraProgress:
        return cls(tracker or open_tracker(config, run_id), IssueLinks(config, run_id), run_id)

    def imported(self, plan: JiraPlan) -> list[StatusChange]:
        """Every story and task of ``plan`` is To Do (not started); the written changes."""
        changes = [
            StatusChange(story.key, "to-do", "story", JiraStatus.TO_DO, "Not started.")
            for story in plan.stories
        ] + [
            StatusChange(
                task.key, "to-do", "task", JiraStatus.TO_DO, "Not started.", story=task.story_key
            )
            for task in plan.tasks
        ]
        return [c for c in changes if self.tracker.write(c)]

    def __call__(self, event: RecordedEvent) -> list[StatusChange]:
        """Track ``event``; the changes it wrote (none for a repeat or another kind)."""
        if str(event.run_id) != self.run_id:
            raise TrackerError(f"event of run {event.run_id} sent to the tracker of {self.run_id}")
        own = story_event_change(event)
        if own is not None:
            return [own] if self.tracker.write(own) else []
        if event.task_key is not None and parse_rebuild_task_key(event.task_key) is not None:
            return []  # a rebuild round's fix task has no Jira issue (decision 0137)
        change = task_change(event, self.links)
        if change is None:
            return []
        written = [change] if self.tracker.write(change) else []
        follow = story_change(change, self.tracker.statuses())
        if follow is not None and self.tracker.write(follow):
            written.append(follow)
        return written


__all__ = [
    "CHANGES_FILE",
    "JIRA_DIR",
    "STATUS_FILE",
    "STATUS_FORMAT",
    "STORY_MERGED_EVENT",
    "STORY_PR_OPENED_EVENT",
    "TRACKED_EVENTS",
    "FileJiraTracker",
    "IssueLinks",
    "JiraProgress",
    "JiraStatus",
    "JiraTracker",
    "LiveJiraTracker",
    "StatusChange",
    "TrackerError",
    "fold_statuses",
    "jira_dir",
    "open_tracker",
    "story_change",
    "story_event_change",
    "task_change",
]
