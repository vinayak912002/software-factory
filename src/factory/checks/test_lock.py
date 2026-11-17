"""The story's test lock (brief §7.7; E3-S3-T1, decision 0063).

Once the test reviewer approves a story's tests (decision 0062), the factory locks them.
The lock is held by the factory, outside the story worktree (owner's choice): the
worktree is the agents' workspace, so a file there could be deleted by an agent.

- :func:`lock_story_tests` writes ``config.story_tests_dir(run, story)/lock.json``: the
  story-branch commit holding the tests, the test paths, and the SHA-256 of every file
  under them. It refuses when a test file is not committed, and is repeat-safe: a lock
  already written is kept as it is, with no second ``tests_locked`` event.
- :func:`story_policy` builds a builder session's guard policy from the lock: once the
  tests are locked, every role (the test writer too) gets ``tests_locked=True``, and the
  ``edit`` guard (``hooks/guard_edit.py``, decision 0032) blocks edits to the test paths.
- :func:`lock_check` is a :data:`~factory.escalation.stop_codes.StopCheck` for the
  RPI chain: before each step, the story's test files must match the lock, so a change a
  guard missed stops the task with ``STUCK-POLICY`` before its tests run. No lock at all
  stops it too: stage 5 never runs on tests that were not approved.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from factory.agents.guard_checks import DEFAULT_TEST_PATHS, GuardPolicy, matches_entries
from factory.agents.guards import policy_for_role
from factory.checks.limits import Now, utc_now
from factory.config import FactoryConfig
from factory.db.models import Role, StopCode
from factory.escalation.stop_codes import StopCheck, StopSignal
from factory.observability.events import EventSink

LOCK_SCHEMA = "factory-test-lock/1"
LOCK_FILE = "lock.json"
#: ``events.kind`` written once, when a story's lock is first written.
TESTS_LOCKED_EVENT = "tests_locked"
#: ``StopSignal.details["check"]`` of a stop from :func:`lock_check`.
CHECK_NAME = "test_lock"


class TestLockError(Exception):
    """The tests cannot be locked (not committed), or a lock file cannot be read."""

    __test__ = False  # not a pytest test class


@dataclass(frozen=True)
class TestLock:
    """One story's locked tests: ``files`` maps each app-relative test file to its SHA-256."""

    __test__ = False  # not a pytest test class

    story_key: str
    commit: str
    test_paths: tuple[str, ...]
    files: Mapping[str, str] = field(default_factory=dict)
    locked_at: str = ""

    def to_json(self) -> dict[str, Any]:
        return {
            "schema": LOCK_SCHEMA,
            "story": self.story_key,
            "commit": self.commit,
            "test_paths": list(self.test_paths),
            "files": dict(sorted(self.files.items())),
            "locked_at": self.locked_at,
        }

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> TestLock:
        if data.get("schema") != LOCK_SCHEMA:
            raise TestLockError(f"not a {LOCK_SCHEMA} lock: schema {data.get('schema')!r}")
        try:
            return cls(
                story_key=str(data["story"]),
                commit=str(data["commit"]),
                test_paths=tuple(str(p) for p in data["test_paths"]),
                files={str(k): str(v) for k, v in dict(data["files"]).items()},
                locked_at=str(data["locked_at"]),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise TestLockError(f"lock file is malformed: {exc}") from exc


def lock_path(config: FactoryConfig, run_id: str, story_key: str) -> Path:
    """``runs/<run>/tests/<story>/lock.json``, next to the stage-4 files."""
    return config.story_tests_dir(run_id, story_key) / LOCK_FILE


def read_test_lock(config: FactoryConfig, run_id: str, story_key: str) -> TestLock | None:
    """The story's lock, or ``None`` when its tests are not locked."""
    path = lock_path(config, run_id, story_key)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise TestLockError(f"cannot read {path}: {exc}") from exc
    return TestLock.from_json(data)


# --- the worktree's test files -----------------------------------------------------------


def _git(worktree: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", *args],
        cwd=worktree,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    if done.returncode != 0:
        raise TestLockError(f"git {' '.join(args)} failed in {worktree}: {done.stderr.strip()}")
    return done.stdout


def hash_test_files(worktree: Path, test_paths: Sequence[str]) -> dict[str, str]:
    """SHA-256 of every file under ``test_paths`` (tracked, or untracked and not ignored).

    The bytes on disk are hashed, so a change is seen whether it is committed or not.
    """
    listed = _git(worktree, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    out: dict[str, str] = {}
    for rel in sorted({r for r in listed.split("\0") if r}):
        path = worktree / rel
        if matches_entries(rel, test_paths) and path.is_file():
            out[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out


def uncommitted_test_files(worktree: Path, test_paths: Sequence[str]) -> list[str]:
    """Test files that differ from ``HEAD`` (changed, staged, untracked, or deleted)."""
    status = _git(worktree, "status", "--porcelain=v1", "-z", "--untracked-files=all")
    found: list[str] = []
    entries = iter(status.split("\0"))
    for entry in entries:
        if len(entry) < 4:
            continue
        code, rel = entry[:2], entry[3:]
        if "R" in code or "C" in code:
            source = next(entries, "")  # a rename names the old path next
            if matches_entries(source, test_paths):
                found.append(source)
        if matches_entries(rel, test_paths):
            found.append(rel)
    return sorted(set(found))


def lock_changes(lock: TestLock, worktree: Path) -> list[str]:
    """How the worktree's test files differ from ``lock``; empty when they match."""
    now = hash_test_files(worktree, lock.test_paths)
    changes = [f"{rel} was added" for rel in sorted(now.keys() - lock.files.keys())]
    changes += [f"{rel} was removed" for rel in sorted(lock.files.keys() - now.keys())]
    changes += [
        f"{rel} was changed"
        for rel in sorted(now.keys() & lock.files.keys())
        if now[rel] != lock.files[rel]
    ]
    return changes


# --- locking -------------------------------------------------------------------------------


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.tmp")
    text = json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    temp.write_text(text, encoding="utf-8", newline="\n")
    temp.replace(path)


def lock_story_tests(
    story_key: str,
    worktree: Path,
    *,
    config: FactoryConfig,
    run_id: str,
    test_paths: Sequence[str] = DEFAULT_TEST_PATHS,
    on_event: EventSink | None = None,
    now: Now = utc_now,
) -> Path:
    """Lock the story's approved tests and return the lock file (repeat-safe).

    A lock already written is returned as it is: the tests were locked on an earlier run,
    and later changes are for :func:`lock_check` to find, not to re-lock. Otherwise
    every test file must be committed (the test writer's files are committed by the
    orchestrator, decision 0061), or :class:`TestLockError` is raised and nothing is
    written. The lock records ``HEAD`` and the SHA-256 of each test file, then a
    ``tests_locked`` event is written.
    """
    path = lock_path(config, run_id, story_key)
    if read_test_lock(config, run_id, story_key) is not None:
        return path
    paths = tuple(test_paths)
    dirty = uncommitted_test_files(worktree, paths)
    if dirty:
        raise TestLockError(
            f"{story_key}: cannot lock tests that are not committed: {', '.join(dirty)}"
        )
    files = hash_test_files(worktree, paths)
    if not files:
        raise TestLockError(f"{story_key}: no test files to lock under {', '.join(paths)}")
    commit = _git(worktree, "rev-parse", "HEAD").strip()
    stamp: datetime = now()
    lock = TestLock(story_key, commit, paths, files, stamp.isoformat())
    _write_json(path, lock.to_json())
    if on_event is not None:
        on_event(
            TESTS_LOCKED_EVENT,
            f"{story_key}: {len(files)} test file(s) locked at {commit[:12]}",
            {"story": story_key, "commit": commit, "files": sorted(files)},
        )
    return path


def story_policy(
    config: FactoryConfig,
    role: Role,
    *,
    run_id: str,
    story_key: str,
    plan_files: Sequence[str] = (),
    test_paths: Sequence[str] = DEFAULT_TEST_PATHS,
) -> GuardPolicy:
    """The guard policy of one builder session on the story, with the lock applied.

    Before the lock only the test writer may edit the test paths; after it nobody may.
    """
    locked = read_test_lock(config, run_id, story_key) is not None
    return policy_for_role(
        config,
        role,
        plan_files=plan_files,
        tests_locked=locked or role != Role.TEST_WRITER,
        test_paths=test_paths,
    )


def lock_check(config: FactoryConfig, run_id: str, story_key: str, worktree: Path) -> StopCheck:
    """A stop check: ``STUCK-POLICY`` unless the story's tests are locked and unchanged."""

    def check(state: Mapping[str, Any]) -> StopSignal | None:
        lock = read_test_lock(config, run_id, story_key)
        if lock is None:
            return StopSignal(
                StopCode.POLICY,
                f"the tests of story {story_key} are not locked; stage 5 runs only on "
                "approved, locked tests",
                "check",
                {"check": CHECK_NAME, "story": story_key, "changes": []},
            )
        changes = lock_changes(lock, worktree)
        if not changes:
            return None
        return StopSignal(
            StopCode.POLICY,
            f"the locked tests of story {story_key} changed: {'; '.join(changes)}",
            "check",
            {"check": CHECK_NAME, "story": story_key, "commit": lock.commit, "changes": changes},
        )

    return check


#: The node's lock seam: ``(story_key, worktree)`` → the lock file, or ``None``.
LockTests = Callable[[str, Path], Path | None]

__all__ = [
    "CHECK_NAME",
    "LOCK_FILE",
    "LOCK_SCHEMA",
    "TESTS_LOCKED_EVENT",
    "LockTests",
    "TestLock",
    "TestLockError",
    "hash_test_files",
    "lock_changes",
    "lock_check",
    "lock_path",
    "lock_story_tests",
    "read_test_lock",
    "story_policy",
    "uncommitted_test_files",
]
