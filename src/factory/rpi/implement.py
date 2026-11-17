"""The implementation session of the RPI chain (brief §7.6, §7.7, §7.15 step 6).

The implement node of ``factory.rpi.nodes`` runs the session, saves it, retries it, and
commits (decision 0067). This module holds what is the implementer's own:

- **Model.** The session runs on the tier ``factory.yaml`` gives the ``implementer`` role
  (``cheap`` in the template, §7.16), and on ``models.implementer_replan_tier`` once the
  retry ladder re-planned (``RpiState.replan``), through ``ModelSpec.for_role``.
- **Tools and guards.** The session gets :data:`IMPLEMENT_TOOL_NAMES`
  (:func:`implement_tools`), each one checked by a builder guard, plus the spec MCP
  tools. Its guard policy :func:`implement_policy` makes only the approved plan's files
  editable, keeps the tests locked, and blocks test-suite runs (§7.7); a blocked action
  is a ``guard_blocked`` event and stops the task with ``STUCK-POLICY``.
- **Only the plan's files.** After the session the chain checks the files it changed
  (git's diff and the runner's ``files_changed``): a file outside the plan stops the task
  with ``STUCK-POLICY`` (:func:`out_of_plan`), and nothing is committed.
- **The commit.** The orchestrator commits, not the agent: :func:`commit_task` commits
  the plan's changed files alone on the story branch with :func:`commit_message`
  (``<jira-key> <task-id>: <summary>``, then the plan's cited IDs and test IDs). Commits
  the session made itself are folded into that one commit
  (``factory.graph.worktree.fold_commits``). The SHA goes to ``tasks.commit_sha``
  (:func:`database_commit_sink`) and into the record's ``verified.commit``.
- **Prompt.** ``factory/agents/prompts/implementer.md``.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from factory.agents.guard_checks import GUARDED_TOOLS, GuardPolicy
from factory.checks.test_lock import story_policy
from factory.config import FactoryConfig
from factory.db.models import Role, StopCode
from factory.db.models import Story as StoryRow
from factory.db.models import Task as TaskRow
from factory.escalation.stop_codes import StopSignal
from factory.graph.worktree import (
    HistoryRewrittenError,
    WorkspaceError,
    changed_between,
    commit_paths,
    dirty_paths,
    fold_commits,
    head_commit,
    head_message,
    parent_commit,
)
from factory.jira.plan_loader import Task
from factory.rpi.research import WRITE_DETECTOR
from factory.rpi.schemas import ImplementationPlan

if TYPE_CHECKING:
    from openhands.sdk import Tool

ROLE = Role.IMPLEMENTER
#: The implementer's file and shell tools. Every one is checked by a builder guard
#: (``guard_checks.GUARDED_TOOLS``); the spec tools come through the MCP config.
IMPLEMENT_TOOL_NAMES: tuple[str, ...] = ("terminal", "file_editor", "glob", "grep")
#: Event written when the orchestrator committed a task's changes.
COMMIT_EVENT = "task_committed"
_SPACE = re.compile(r"\s+")


class ImplementError(Exception):
    """The implementer session's setup would leave a tool or an edit unguarded."""


def check_implement_tools(tool_names: Sequence[str]) -> None:
    """Raise :class:`ImplementError` for a tool not in :data:`IMPLEMENT_TOOL_NAMES`, or
    one no guard checks."""
    extra = sorted(set(tool_names) - set(IMPLEMENT_TOOL_NAMES))
    if extra:
        raise ImplementError(f"implementer sessions may not have tools: {extra}")
    unguarded = sorted(set(tool_names) - GUARDED_TOOLS)
    if unguarded:
        raise ImplementError(f"implementer tools no guard checks: {unguarded}")


def implement_tools() -> list[Tool]:
    """The implementer's tool specs, for ``InProcessExecutor(tools_for_role=...)``.

    Importing each tool's class registers it with the SDK under its name.
    """
    from openhands.sdk import Tool
    from openhands.tools.file_editor import FileEditorTool
    from openhands.tools.glob import GlobTool
    from openhands.tools.grep import GrepTool
    from openhands.tools.terminal import TerminalTool

    names = [tool.name for tool in (TerminalTool, FileEditorTool, GlobTool, GrepTool)]
    check_implement_tools(names)
    return [Tool(name=name) for name in names]


def implement_policy(
    config: FactoryConfig,
    plan: ImplementationPlan,
    *,
    run_id: str,
    story_key: str,
) -> GuardPolicy:
    """The builder guards' policy for an implementation session of ``plan``.

    Only the plan's files are editable; tests stay locked and test runs are blocked.
    """
    policy = story_policy(
        config, ROLE, run_id=run_id, story_key=story_key, plan_files=tuple(plan.files)
    )
    if set(policy.editable) != set(plan.files):
        raise ImplementError(f"implementer policy edits {list(policy.editable)}, not the plan's")
    if not policy.tests_locked or not policy.block_test_runs:
        raise ImplementError("implementer policy must lock tests and block test runs")
    return policy


def out_of_plan(plan_files: Sequence[str], changed: Sequence[str]) -> StopSignal | None:
    """``STUCK-POLICY`` when the session changed a file that is not one of the plan's."""
    outside = sorted(set(changed) - set(plan_files))
    if not outside:
        return None
    return StopSignal(
        StopCode.POLICY,
        f"the implementer changed {len(outside)} file(s) outside the approved plan: "
        + ", ".join(outside),
        WRITE_DETECTOR,
        {"role": ROLE.value, "files": outside, "plan_files": sorted(set(plan_files))},
    )


def history_violation(error: HistoryRewrittenError) -> StopSignal:
    """``STUCK-POLICY`` for a session that rewrote the story branch (amend, reset)."""
    return StopSignal(
        StopCode.POLICY,
        f"the implementer rewrote the story branch's history: {error}",
        WRITE_DETECTOR,
        {"role": ROLE.value, "rule": "history-rewritten"},
    )


# --- the commit ---------------------------------------------------------------------------


def _one_line(text: str) -> str:
    return _SPACE.sub(" ", text).strip()


def commit_message(task: Task, plan: ImplementationPlan, session: str) -> str:
    """The task's commit message.

    The subject is ``<jira-key> <task-id>: <summary>``: the Jira key, the Jira issue ID
    (which stays the same when an issue moves project), and the task's summary. The body
    names the story, the IDs the plan's steps cite, the plan's test IDs, and the session.
    """
    cited = list(dict.fromkeys(i for step in plan.steps for i in step.cited_ids))
    return "\n".join(
        [
            f"{task.key} {task.id}: {_one_line(task.summary)}",
            "",
            f"Implements the approved plan of {task.key} (story {task.story_key}).",
            f"Cites: {', '.join(cited)}",
            f"Tests: {', '.join(plan.test_ids)}",
            f"Session: {session}",
        ]
    )


@dataclass(frozen=True)
class CommitResult:
    """What :func:`commit_task` did. ``commit`` is ``None`` when nothing was changed."""

    commit: str | None
    files: tuple[str, ...]
    folded: bool

    def to_json(self) -> dict[str, Any]:
        return {"commit": self.commit, "files": list(self.files), "folded": self.folded}


def commit_task(
    worktree: Path, *, base: str, plan_files: Sequence[str], message: str
) -> CommitResult:
    """Commit the plan's changed files alone, on top of ``base`` (the session's start).

    Repeat-safe: when ``HEAD`` already is this commit (same message, parent ``base``) it
    is returned as it is. Commits made since ``base`` are folded in first. Files outside
    ``plan_files`` are never committed. Raises :class:`WorkspaceError` on a git failure or
    a rewritten history.
    """
    head = head_commit(worktree)
    if head != base and parent_commit(worktree) == base and head_message(worktree) == message:
        return CommitResult(head, tuple(changed_between(worktree, base, head)), False)
    folded = fold_commits(worktree, base)
    files = dirty_paths(worktree, plan_files)
    commit = commit_paths(worktree, files, message) if files else None
    return CommitResult(commit, tuple(files), folded)


@dataclass(frozen=True)
class TaskCommit:
    """One task's commit, for ``tasks.commit_sha``."""

    run_id: str
    story_key: str
    task_key: str
    session: int
    commit: str


CommitSink = Callable[[TaskCommit], None]


def database_commit_sink(session_factory: sessionmaker[Session]) -> CommitSink:
    """A :data:`CommitSink` that sets ``tasks.commit_sha`` to the task's latest commit.

    The row is found by the run's UUID, the story's key, and the task's key; setting the
    same SHA again is a no-op, so a rerun may call it again.
    """

    def sink(commit: TaskCommit) -> None:
        run_uuid = uuid.UUID(commit.run_id)
        with session_factory() as db, db.begin():
            row = db.scalars(
                select(TaskRow)
                .join(StoryRow, TaskRow.story_id == StoryRow.id)
                .where(
                    StoryRow.run_id == run_uuid,
                    StoryRow.jira_key == commit.story_key,
                    TaskRow.jira_key == commit.task_key,
                )
            ).one_or_none()
            if row is None:
                raise ImplementError(
                    f"no task row {commit.task_key} in story {commit.story_key} of run "
                    f"{commit.run_id}"
                )
            row.commit_sha = commit.commit

    return sink


def saved_commit(data: Mapping[str, Any] | None) -> str | None:
    """The SHA in a saved ``commit-<n>.json``, or ``None``."""
    if not data or data.get("commit") is None:
        return None
    return str(data["commit"])


__all__ = [
    "COMMIT_EVENT",
    "IMPLEMENT_TOOL_NAMES",
    "ROLE",
    "CommitResult",
    "CommitSink",
    "HistoryRewrittenError",
    "ImplementError",
    "TaskCommit",
    "WorkspaceError",
    "check_implement_tools",
    "commit_message",
    "commit_task",
    "database_commit_sink",
    "history_violation",
    "implement_policy",
    "implement_tools",
    "out_of_plan",
    "saved_commit",
]
