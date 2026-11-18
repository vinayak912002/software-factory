"""Render a story's handoff records into its progress file (brief §7.8; decision 0075).

The records live in ``session_records``; this module turns them into one Markdown file
in the app repository, committed on the story branch before its pull request opens, so a
reader of the repository sees what each session did without the factory's database.

- :func:`story_progress_path` is where the file goes: ``docs/progress/<story-key>.md``
  (app-relative).
- :func:`render_story_progress` is a pure function of the records: the same records give
  the same text, byte for byte, so rendering again changes nothing. It shows each record
  as stored; a trimmed record (§7.8) shows only what it kept.
- :func:`load_story_records` reads them by exact ``stories.id`` and ``tasks.id``
  (:func:`~factory.records.store.get_records`): the story-level sessions first, then each
  task's, in the plan's task order.
- :func:`write_story_progress` writes the file into the worktree and commits only it,
  as the orchestrator, with a subject that starts with the story key (so the traceability
  check links it). A rerun on the same records makes no commit.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from factory.db.models import Story as StoryRow
from factory.db.models import Task as TaskRow
from factory.records.schema import SessionRecord
from factory.records.store import get_records

#: The progress files' folder in the app repository.
PROGRESS_DIR = "docs/progress"


def story_progress_path(story_key: str) -> str:
    """The story's progress file, relative to the app repository's root."""
    return f"{PROGRESS_DIR}/{story_key}.md"


@dataclass(frozen=True)
class RecordGroup:
    """The records of one part of a story: ``task_key`` ``None`` = story-level sessions."""

    task_key: str | None
    records: tuple[SessionRecord, ...]


def _line(text: str) -> str:
    """One Markdown line: newlines folded, so a note cannot start a new heading."""
    return " ".join(text.split())


def _items(name: str, values: Sequence[str]) -> list[str]:
    if not values:
        return []
    return [f"- {name}:", *(f"  - {_line(v)}" for v in values)]


def _render_record(record: SessionRecord) -> list[str]:
    name = record.name
    verified = record.verified
    notes = record.agent_notes
    out = [f"### {name.role.value} attempt {name.attempt}: {record.status.value}", ""]
    out.append(f"- Session: `{record.session}`")
    out.append(f"- Commit: {f'`{verified.commit}`' if verified.commit else 'none'}")
    if verified.files_changed:
        out.append("- Files changed: " + ", ".join(f"`{p}`" for p in verified.files_changed))
    if verified.tests:
        out.append("- Tests: " + ", ".join(f"`{t.id}` {t.result}" for t in verified.tests))
    if verified.checks:
        out.append("- Checks: " + ", ".join(f"{k} {v}" for k, v in sorted(verified.checks.items())))
    if verified.cost_usd:
        out.append(f"- Cost: {verified.cost_usd:.4f} USD")
    if notes.summary:
        out.append(f"- Summary (agent): {_line(notes.summary)}")
    out += _items("Decisions (agent)", notes.decisions)
    out += _items("Interfaces (agent)", notes.interfaces)
    out += _items("Follow-ups (agent)", notes.follow_ups)
    out += _items("Open questions (agent)", notes.open_questions)
    out.append("")
    return out


def render_story_progress(story_key: str, summary: str, groups: Sequence[RecordGroup]) -> str:
    """The progress file's text for ``story_key``'s records, grouped as given.

    ``verified`` lines come from tool output; lines marked "(agent)" are the agents' own
    notes (§7.8). The text ends with one newline and uses ``\\n`` only.
    """
    out = [
        f"# {story_key}: {_line(summary)}",
        "",
        "Handoff records of the story's sessions (brief §7.8), rendered by the factory.",
        "Lines marked (agent) are the agent's own notes; the others come from tool output.",
        "",
    ]
    for group in groups:
        heading = "Story sessions" if group.task_key is None else f"Task {group.task_key}"
        out += [f"## {heading}", ""]
        if not group.records:
            out += ["No sessions.", ""]
        for record in group.records:
            out += _render_record(record)
    return "\n".join(out).rstrip("\n") + "\n"


def load_story_records(
    db_session: Session, run_id: str, story_key: str, task_keys: Sequence[str]
) -> list[RecordGroup]:
    """The story's records: story-level first, then each of ``task_keys`` in order.

    Exact lookup on the story's and each task's row IDs (§7.8). A task with no row gets
    an empty group. Raises ``LookupError`` when the run has no such story.
    """
    story_id = db_session.scalar(
        select(StoryRow.id).where(
            StoryRow.run_id == uuid.UUID(run_id), StoryRow.jira_key == story_key
        )
    )
    if story_id is None:
        raise LookupError(f"run {run_id} has no story {story_key}")
    task_ids = {
        row.jira_key: row.id
        for row in db_session.scalars(select(TaskRow).where(TaskRow.story_id == story_id))
    }
    groups = [RecordGroup(None, tuple(get_records(story_id, None, db_session)))]
    for key in task_keys:
        task_id = task_ids.get(key)
        records = get_records(story_id, task_id, db_session) if task_id is not None else []
        groups.append(RecordGroup(key, tuple(records)))
    return groups


def progress_commit_message(story_key: str) -> str:
    """The progress commit's message; its subject starts with the story key."""
    return f"{story_key}: handoff records\n\nRendered from session_records (brief §7.8)."


def write_story_progress(worktree: Path, story_key: str, text: str) -> str | None:
    """Write ``text`` as the story's progress file and commit only it.

    Returns the new commit's SHA, or ``None`` when the file was already committed with
    this text (a rerun). Other changes in the worktree are left as they were.
    """
    from factory.graph.worktree import commit_file

    rel = story_progress_path(story_key)
    path = worktree / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))
    return commit_file(worktree, rel, progress_commit_message(story_key))


__all__ = [
    "PROGRESS_DIR",
    "RecordGroup",
    "load_story_records",
    "progress_commit_message",
    "render_story_progress",
    "story_progress_path",
    "write_story_progress",
]
