"""Build, save, and look up the handoff records of RPI sessions (brief §7.8; decision 0041).

- :func:`build_record` makes a session's :class:`SessionRecord`. ``verified`` comes from
  tool output only: the changed files and the commit from the worktree (:func:`git_changes`
  between two :func:`snapshot_worktree` calls), ``tests`` and ``checks`` from the test run,
  and ``costUsd`` from the session result. ``agentNotes`` comes from the agent's ``finish``
  call (``SessionResult.agent_notes``). Notes that fail the §7.8 reference check, or that do
  not validate, are dropped, and the record is saved as ``failed``; the problems are
  returned for an event.
- :func:`database_record_sink` saves each record through
  :func:`~factory.records.store.save_record`, then trims the story's records
  (:func:`~factory.records.store.trim_story_records`), in one transaction.
- :func:`database_handoff_lookup` finds the records a task's bundles carry, by exact ID:
  the story-level records of the task's story, then the records of each task it is
  blocked by, in link order.
"""

from __future__ import annotations

import os
import subprocess
import tempfile
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from factory.agents.runner import SessionResult
from factory.db.models import SessionRecord as SessionRecordRow
from factory.db.models import SessionStatus, Story
from factory.db.models import Task as TaskRow
from factory.jira.plan_loader import Task
from factory.records.schema import (
    AgentNotes,
    SessionRecord,
    Verified,
    unverified_references,
)
from factory.records.store import (
    RecordStoreError,
    get_records,
    save_record,
    trim_story_records,
)

#: Called with each session's record, after the session, including a failed one.
RecordSink = Callable[[SessionRecord], None]
#: ``(run_id, task) -> records`` as plain JSON, for ``BundleSpec.from_task``.
HandoffLookup = Callable[[str, Task], Sequence[Mapping[str, Any]]]


class WorktreeError(RuntimeError):
    """A git command on the worktree failed."""


# --- verified from tool output --------------------------------------------------------


@dataclass(frozen=True)
class WorktreeSnapshot:
    """The worktree's content as a git tree, and its ``HEAD`` commit."""

    tree: str
    head: str


def _git(worktree: Path, *args: str, env: Mapping[str, str] | None = None) -> str:
    try:
        done = subprocess.run(
            ["git", *args],
            cwd=worktree,
            env=None if env is None else {**os.environ, **env},
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
    except (OSError, subprocess.CalledProcessError) as error:
        detail = getattr(error, "stderr", "") or str(error)
        raise WorktreeError(f"git {' '.join(args)} in {worktree}: {detail.strip()}") from error
    return done.stdout


#: Files a tool generates as a side effect (Python bytecode). They are never a session's
#: change: left out of ``filesChanged`` and so of every orchestrator commit (decision 0078).
GENERATED_PATHSPECS: tuple[str, ...] = (
    ":(exclude,glob)**/__pycache__/**",
    ":(exclude,glob)**/*.pyc",
)


def snapshot_worktree(worktree: Path) -> WorktreeSnapshot:
    """The worktree's tracked and untracked (not ignored) files as a tree, plus ``HEAD``.

    Uses a temporary index, so the worktree's own index and files are not touched.
    Generated files (:data:`GENERATED_PATHSPECS`) keep their ``HEAD`` state, so creating
    or changing them is not a change.
    """
    head = _git(worktree, "rev-parse", "HEAD").strip()
    with tempfile.TemporaryDirectory(prefix="factory-index-") as folder:
        env = {"GIT_INDEX_FILE": str(Path(folder) / "index")}
        _git(worktree, "read-tree", head, env=env)
        _git(worktree, "add", "--all", "--", ".", *GENERATED_PATHSPECS, env=env)
        tree = _git(worktree, "write-tree", env=env).strip()
    return WorktreeSnapshot(tree=tree, head=head)


def git_changes(
    worktree: Path, before: WorktreeSnapshot, after: WorktreeSnapshot
) -> dict[str, Any]:
    """``{"commit", "filesChanged"}`` for what changed between two snapshots.

    ``commit`` is the new ``HEAD`` when the session committed, else ``None``.
    ``filesChanged`` lists every path whose content changed, was added, or was removed.
    """
    out = _git(worktree, "diff", "--name-only", "--no-renames", "-z", before.tree, after.tree)
    files = sorted(path for path in out.split("\0") if path)
    commit = after.head if after.head != before.head else None
    return {"commit": commit, "filesChanged": files}


# --- the record ------------------------------------------------------------------------


@dataclass(frozen=True)
class BuiltRecord:
    """A record to save, and why its notes were dropped (empty when they were kept)."""

    record: SessionRecord
    problems: list[str]


def build_record(
    session: str,
    result: SessionResult,
    *,
    worktree_changes: Mapping[str, Any] | None = None,
    tests: Mapping[str, Any] | None = None,
) -> BuiltRecord:
    """The §7.8 record of one session.

    ``worktree_changes`` is :func:`git_changes` output (``None`` when not taken), and
    ``tests`` is a test run's ``TestRunResult.to_json()`` (``None`` when the session had
    no test run). ``result.files_changed`` and ``result.checks`` are the agent's own claims
    and are never used.
    """
    changes = worktree_changes or {}
    verified = Verified.model_validate(
        {
            "commit": changes.get("commit"),
            "filesChanged": list(changes.get("filesChanged", ())),
            "tests": list(tests["tests"]) if tests else [],
            "checks": dict(tests["checks"]) if tests else {},
            "costUsd": result.cost_usd,
        }
    )
    problems: list[str]
    try:
        notes = AgentNotes.model_validate(result.agent_notes)
    except ValidationError as error:
        problems = [
            f"agentNotes.{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in error.errors()
        ]
    else:
        problems = [str(p) for p in unverified_references(notes, verified)]
    if problems:
        notes = AgentNotes()
    status = SessionStatus.FAILED if problems else result.status
    record = SessionRecord.model_validate(
        {"session": session, "status": status, "verified": verified, "agentNotes": notes}
    )
    return BuiltRecord(record=record, problems=problems)


# --- the database ------------------------------------------------------------------------


def database_record_sink(session_factory: sessionmaker[Session]) -> RecordSink:
    """Save each record and trim its story's records, in one transaction (decision 0040).

    Saving a record again writes nothing, so a rerun of a node is safe (§7.1).
    """

    def sink(record: SessionRecord) -> None:
        with session_factory() as db, db.begin():
            row_id = save_record(record, db)
            story_id = db.scalar(
                select(SessionRecordRow.story_id).where(SessionRecordRow.id == row_id)
            )
            assert story_id is not None  # save_record just found or wrote the row
            trim_story_records(story_id, db)

    return sink


def _story_id(db: Session, run_id: uuid.UUID, story_key: str) -> uuid.UUID:
    story_id = db.scalar(
        select(Story.id).where(Story.run_id == run_id, Story.jira_key == story_key)
    )
    if story_id is None:
        raise RecordStoreError(f"run {run_id} has no story {story_key}")
    return story_id


def _task_ids(db: Session, run_id: uuid.UUID, task_key: str) -> tuple[uuid.UUID, uuid.UUID]:
    found = db.execute(
        select(TaskRow.story_id, TaskRow.id)
        .join(Story, TaskRow.story_id == Story.id)
        .where(Story.run_id == run_id, TaskRow.jira_key == task_key)
    ).one_or_none()
    if found is None:
        raise RecordStoreError(f"run {run_id} has no task {task_key}")
    return found[0], found[1]


def database_handoff_lookup(session_factory: sessionmaker[Session]) -> HandoffLookup:
    """The records a task's bundles carry, by exact ``stories.id`` and ``tasks.id``.

    First the story-level records of the task's story (test writer, test reviewer), then
    each blocking task's records in ``depends_on`` order, each in save order. The task's
    own earlier sessions are not included: their outputs reach the bundle directly.
    """

    def lookup(run_id: str, task: Task) -> list[dict[str, Any]]:
        run = uuid.UUID(run_id)
        with session_factory() as db:
            records = list(get_records(_story_id(db, run, task.story_key), None, db))
            for key in task.depends_on:
                story_id, task_id = _task_ids(db, run, key)
                records.extend(get_records(story_id, task_id, db))
        return [record.to_json() for record in records]

    return lookup


__all__ = [
    "BuiltRecord",
    "HandoffLookup",
    "RecordSink",
    "WorktreeError",
    "WorktreeSnapshot",
    "build_record",
    "database_handoff_lookup",
    "database_record_sink",
    "git_changes",
    "snapshot_worktree",
]
