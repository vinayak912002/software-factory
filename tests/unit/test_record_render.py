"""Rendering a story's handoff records into its progress file (E3-S7-T2, decision 0075)."""

from __future__ import annotations

import subprocess
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import Engine, create_engine, event, select
from sqlalchemy.orm import Session

from factory.db import metadata
from factory.db.models import Risk, Run, Story, Task
from factory.records.render import (
    RecordGroup,
    load_story_records,
    render_story_progress,
    story_progress_path,
    write_story_progress,
)
from factory.records.schema import SessionRecord, session_name
from factory.records.store import TRIM_AFTER, save_record, trim_story_records

RUN = uuid.UUID("abcdef11-2222-4333-8444-777777777777")
SHA = "0123456789abcdef0123456789abcdef01234567"


def _record(
    attempt: int, *, task: str | None = "SMOKE-3", role: str = "implementer"
) -> SessionRecord:
    return SessionRecord.model_validate(
        {
            "session": session_name(RUN, "SMOKE-2", task, role, attempt),
            "status": "done",
            "verified": {
                "commit": SHA if task else None,
                "filesChanged": [f"src/app/part{attempt}.py"],
                "tests": [{"id": "@AC-001", "result": "pass"}],
                "checks": {"lint": "pass", "build": "pass"},
                "costUsd": 0.25,
            },
            "agentNotes": {
                "summary": f"Changed part{attempt}.py.\n# not a heading",
                "decisions": ["Keys are case-sensitive."],
                "followUps": [f"Check part{attempt}.py again."],
                "openQuestions": ["Is BR-03 final?"],
            },
        }
    )


@pytest.fixture
def engine() -> Iterator[Engine]:
    eng = create_engine("sqlite://")

    @event.listens_for(eng, "connect")
    def _fk_on(dbapi_conn, _record):  # type: ignore[no-untyped-def]
        dbapi_conn.execute("PRAGMA foreign_keys=ON")

    metadata.create_all(eng)
    yield eng
    eng.dispose()


@pytest.fixture
def db(engine: Engine) -> Iterator[Session]:
    with Session(engine) as session:
        story = Story(run=Run(id=RUN), jira_key="SMOKE-2", title="Store")
        story.tasks = [
            Task(jira_key="SMOKE-3", title="Put", risk=Risk.LOW),
            Task(jira_key="SMOKE-4", title="Get", risk=Risk.HIGH),
        ]
        session.add(story)
        session.commit()
        yield session


def _git(cwd: Path, *args: str) -> str:
    out = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    )
    return out.stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "repo"
    path.mkdir()
    _git(path, "init", "--quiet", "--initial-branch=main")
    _git(path, "commit", "--quiet", "--allow-empty", "-m", "init")
    return path


def test_progress_path_is_under_docs_progress() -> None:
    assert story_progress_path("SMOKE-2") == "docs/progress/SMOKE-2.md"


def test_render_groups_story_then_tasks_and_marks_agent_notes(db: Session) -> None:
    save_record(_record(1, task=None, role="test_writer"), db)
    save_record(_record(1), db)
    save_record(_record(2), db)
    db.commit()
    groups = load_story_records(db, str(RUN), "SMOKE-2", ["SMOKE-3", "SMOKE-4"])
    assert [g.task_key for g in groups] == [None, "SMOKE-3", "SMOKE-4"]
    assert [len(g.records) for g in groups] == [1, 2, 0]

    text = render_story_progress("SMOKE-2", "Store", groups)
    assert text.startswith("# SMOKE-2: Store\n")
    assert text.endswith("\n") and not text.endswith("\n\n") and "\r" not in text
    story_at = text.index("## Story sessions")
    convert_at = text.index("## Task SMOKE-3")
    audit_at = text.index("## Task SMOKE-4")
    assert story_at < convert_at < audit_at
    assert "### test_writer attempt 1: done" in text
    assert text.index("### implementer attempt 1") < text.index("### implementer attempt 2")
    assert f"- Commit: `{SHA}`" in text
    assert "- Tests: `@AC-001` pass" in text
    assert "- Checks: build pass, lint pass" in text
    assert "- Cost: 0.2500 USD" in text
    # A note's newline cannot start a Markdown heading of its own.
    assert "- Summary (agent): Changed part1.py. # not a heading" in text
    assert "\n# not a heading" not in text
    assert "  - Keys are case-sensitive." in text
    assert "## Task SMOKE-4\n\nNo sessions." in text


def test_render_is_the_same_for_the_same_records(db: Session) -> None:
    save_record(_record(1), db)
    db.commit()
    first = render_story_progress(
        "SMOKE-2", "Store", load_story_records(db, str(RUN), "SMOKE-2", ["SMOKE-3"])
    )
    second = render_story_progress(
        "SMOKE-2", "Store", load_story_records(db, str(RUN), "SMOKE-2", ["SMOKE-3"])
    )
    assert first == second


def test_trimmed_records_render_as_stored(db: Session) -> None:
    for attempt in range(1, TRIM_AFTER + 2):
        save_record(_record(attempt), db)
    db.commit()
    [_, group] = load_story_records(db, str(RUN), "SMOKE-2", ["SMOKE-3"])
    story_id = db.scalars(select(Story.id)).one()
    assert trim_story_records(story_id, db) > 0
    db.commit()
    [_, trimmed] = load_story_records(db, str(RUN), "SMOKE-2", ["SMOKE-3"])
    text = render_story_progress("SMOKE-2", "Store", [trimmed])
    first = text[
        text.index("### implementer attempt 1:") : text.index("### implementer attempt 2:")
    ]
    assert "Files changed: `src/app/part1.py`" in first
    assert "Follow-ups (agent)" in first
    assert "Summary (agent)" not in first and "Tests:" not in first
    last = text[text.index(f"### implementer attempt {TRIM_AFTER + 1}:") :]
    assert "Summary (agent)" in last and "Tests:" in last
    assert len(group.records) == len(trimmed.records)


def test_unknown_story_raises(db: Session) -> None:
    with pytest.raises(LookupError):
        load_story_records(db, str(RUN), "SMOKE-9", [])


def test_write_commits_only_the_progress_file_once(repo: Path) -> None:
    (repo / "scratch.txt").write_text("not mine", encoding="utf-8")
    text = render_story_progress("SMOKE-2", "Store", [RecordGroup(None, ())])
    sha = write_story_progress(repo, "SMOKE-2", text)
    assert sha is not None and sha == _git(repo, "rev-parse", "HEAD")
    assert _git(repo, "log", "-1", "--format=%s") == "SMOKE-2: handoff records"
    assert _git(repo, "show", "--name-only", "--format=", "HEAD") == "docs/progress/SMOKE-2.md"
    assert (repo / "docs/progress/SMOKE-2.md").read_bytes() == text.encode("utf-8")
    assert "scratch.txt" in _git(repo, "status", "--porcelain")

    assert write_story_progress(repo, "SMOKE-2", text) is None
    assert _git(repo, "rev-parse", "HEAD") == sha
