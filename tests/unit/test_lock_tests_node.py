"""The story's test lock after the reviewer approves (E3-S3-T1, decision 0063).

The node tests run the real stage-3 import and the real stage-4 node
(:func:`make_review_tests_node`, with its default lock) with :class:`FakeAgentRunner`,
an in-memory SQLite database, and a local app repository, as the reviewer's tests do.
The hook tests run the real ``hooks/guard_edit.py`` script on the policy the lock gives.
"""

# ruff: noqa: F811  (test parameters name the fixtures imported from the writer's tests)

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session, sessionmaker
from test_review_tests_node import REJECT_003, Stage4, rewrote, run_node, verdict
from test_write_tests_node import (  # noqa: F401  (pytest fixtures used by name)
    STORY,
    TEST_FILE,
    _git,
    config,
    engine,
    imported,
    index,
    pack,
    run_id,
    session_factory,
    worktree_of,
    wrote,
)

from factory.agents import builder_image
from factory.agents.fake_runner import FakeSession
from factory.agents.guard_checks import DEFAULT_TEST_PATHS, GuardPolicy
from factory.agents.guards import GUARD_EVENT_KIND, guard_blocks_from_events, write_policy
from factory.agents.runner import SessionResult
from factory.checks.test_lock import (
    CHECK_NAME,
    LOCK_SCHEMA,
    TESTS_LOCKED_EVENT,
    TestLockError,
    lock_changes,
    lock_check,
    lock_path,
    lock_story_tests,
    read_test_lock,
    story_policy,
    uncommitted_test_files,
)
from factory.config import FactoryConfig
from factory.db.models import Event, Role, StopCode
from factory.escalation.stop_codes import from_guard_blocks
from factory.graph.nodes import Node, make_review_tests_node
from factory.graph.state import RunState
from factory.observability.events import EventContext, database_event_sink
from factory.spec import SpecIndex

HOOKS_DIR = Path(__file__).resolve().parents[2] / "hooks"
APPROVED: dict[tuple[str, Role, int], SessionResult | FakeSession] = {
    (STORY, Role.TEST_WRITER, 1): wrote(),
    (STORY, Role.TEST_REVIEWER, 1): verdict("approve"),
}


class LockingStage4(Stage4):
    """The stage-4 node with its default lock (no ``lock_tests`` seam)."""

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
            **extra,
        )


def approved_and_locked(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
) -> tuple[LockingStage4, RunState, Path]:
    state = imported(config, session_factory, index, run_id)
    stage4 = LockingStage4(APPROVED)
    final = run_node(stage4, config, session_factory, index, state)
    return stage4, final, worktree_of(config, run_id)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# --- the node locks approved tests ------------------------------------------------------


def test_approved_tests_are_locked_by_the_node(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
) -> None:
    stage4, final, worktree = approved_and_locked(config, session_factory, index, run_id)

    story = final["stories"][STORY]
    path = lock_path(config, run_id, STORY)
    assert story["tests_status"] == "locked"
    assert story["tests_lock"] == f"runs/{run_id}/tests/{STORY}/lock.json"
    assert path.is_file()
    # The lock lives with the factory's files, not in the agents' worktree.
    assert worktree.resolve() not in path.resolve().parents
    assert list(worktree.rglob("*lock*")) == []

    data = json.loads(path.read_text(encoding="utf-8"))
    head = _git(worktree, "rev-parse", "HEAD")
    assert data["schema"] == LOCK_SCHEMA
    assert data["story"] == STORY
    assert data["commit"] == head
    assert data["test_paths"] == list(DEFAULT_TEST_PATHS)
    assert data["files"] == {TEST_FILE: sha256(worktree / TEST_FILE)}
    # The locked commit is the one that holds the test writer's file.
    assert _git(worktree, "log", "-1", "--format=%H", "--", TEST_FILE) == head

    [(event_story, _kind, message, details)] = [
        e for e in stage4.events if e[1] == TESTS_LOCKED_EVENT
    ]
    assert event_story == STORY and head[:12] in message
    assert details == {"story": STORY, "commit": head, "files": [TEST_FILE]}
    assert stage4.kinds().index(TESTS_LOCKED_EVENT) > stage4.kinds().index("tests_approved")


def test_the_lock_is_repeat_safe(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
) -> None:
    stage4, final, _worktree = approved_and_locked(config, session_factory, index, run_id)
    path = lock_path(config, run_id, STORY)
    before = path.read_bytes()

    again = run_node(stage4, config, session_factory, index, final)

    assert path.read_bytes() == before
    assert again["stories"][STORY]["tests_status"] == "locked"
    assert stage4.kinds().count(TESTS_LOCKED_EVENT) == 1
    assert len(stage4.calls()) == 2  # no new session either


def test_a_later_change_is_not_relocked(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
) -> None:
    _stage4, _final, worktree = approved_and_locked(config, session_factory, index, run_id)
    lock = read_test_lock(config, run_id, STORY)
    (worktree / TEST_FILE).write_text("# replaced\n", encoding="utf-8", newline="\n")

    lock_story_tests(STORY, worktree, config=config, run_id=run_id)

    assert read_test_lock(config, run_id, STORY) == lock
    assert lock is not None and lock_changes(lock, worktree) == [f"{TEST_FILE} was changed"]


def test_an_escalated_story_is_not_locked(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
) -> None:
    state = imported(config, session_factory, index, run_id)
    stage4 = LockingStage4(
        {
            (STORY, Role.TEST_WRITER, 1): wrote(),
            (STORY, Role.TEST_REVIEWER, 1): verdict("reject", [REJECT_003]),
            (STORY, Role.TEST_WRITER, 2): rewrote(),
            (STORY, Role.TEST_REVIEWER, 2): verdict("reject", [REJECT_003]),
        }
    )
    final = run_node(stage4, config, session_factory, index, state)

    story = final["stories"][STORY]
    assert story["tests_status"] == "escalated"
    assert "tests_lock" not in story
    assert not lock_path(config, run_id, STORY).exists()
    assert TESTS_LOCKED_EVENT not in stage4.kinds()


# --- locking needs committed tests --------------------------------------------------------


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A git repository with one committed test file and one source file."""
    root = tmp_path / "repo"
    (root / "tests").mkdir(parents=True)
    (root / "src").mkdir()
    (root / TEST_FILE).write_text("def test_a():\n    pass\n", encoding="utf-8", newline="\n")
    (root / "src" / "a.py").write_text("A = 1\n", encoding="utf-8", newline="\n")
    _git(root, "init", "--quiet", "--initial-branch=main")
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "init")
    return root


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ("modify", [TEST_FILE]),
        ("untracked", ["tests/test_new.py"]),
        ("staged", ["tests/test_new.py"]),
        ("delete", [TEST_FILE]),
        ("source-only", []),
    ],
)
def test_uncommitted_test_files_are_found(repo: Path, change: str, expected: list[str]) -> None:
    if change == "modify":
        (repo / TEST_FILE).write_text("# changed\n", encoding="utf-8")
    elif change in ("untracked", "staged"):
        (repo / "tests" / "test_new.py").write_text("x = 1\n", encoding="utf-8")
        if change == "staged":
            _git(repo, "add", "tests/test_new.py")
    elif change == "delete":
        (repo / TEST_FILE).unlink()
    else:
        (repo / "src" / "a.py").write_text("A = 2\n", encoding="utf-8")
    assert uncommitted_test_files(repo, DEFAULT_TEST_PATHS) == expected


def test_uncommitted_tests_cannot_be_locked(repo: Path, config: FactoryConfig) -> None:
    (repo / TEST_FILE).write_text("# not committed\n", encoding="utf-8")
    events: list[str] = []
    with pytest.raises(TestLockError, match=r"not committed: tests/test_tempconv\.py"):
        lock_story_tests(
            STORY, repo, config=config, run_id="r1", on_event=lambda k, _m, _d: events.append(k)
        )
    assert not lock_path(config, "r1", STORY).exists()
    assert events == []


def test_a_story_without_test_files_cannot_be_locked(repo: Path, config: FactoryConfig) -> None:
    _git(repo, "rm", "-q", TEST_FILE)
    _git(repo, "commit", "-qm", "no tests")
    with pytest.raises(TestLockError, match="no test files to lock"):
        lock_story_tests(STORY, repo, config=config, run_id="r1")


# --- the check finds every change ------------------------------------------------------


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ("none", []),
        ("modify", [f"{TEST_FILE} was changed"]),
        ("commit", [f"{TEST_FILE} was changed"]),
        ("add", ["tests/test_new.py was added"]),
        ("delete", [f"{TEST_FILE} was removed"]),
        ("conftest", ["conftest.py was added"]),
        ("source-only", []),
    ],
)
def test_lock_changes_and_the_stop_check(
    repo: Path, config: FactoryConfig, change: str, expected: list[str]
) -> None:
    lock_story_tests(STORY, repo, config=config, run_id="r1")
    lock = read_test_lock(config, "r1", STORY)
    assert lock is not None
    if change in ("modify", "commit"):
        (repo / TEST_FILE).write_text("def test_a():\n    assert True\n", encoding="utf-8")
        if change == "commit":  # a committed change is still a change
            _git(repo, "commit", "-qam", "edit tests")
    elif change == "add":
        (repo / "tests" / "test_new.py").write_text("x = 1\n", encoding="utf-8")
    elif change == "delete":
        (repo / TEST_FILE).unlink()
    elif change == "conftest":  # test configuration is locked too (decision 0032)
        (repo / "conftest.py").write_text("x = 1\n", encoding="utf-8")
    elif change == "source-only":
        (repo / "src" / "a.py").write_text("A = 2\n", encoding="utf-8")

    assert lock_changes(lock, repo) == expected
    signal = lock_check(config, "r1", STORY, repo)({})
    if not expected:
        assert signal is None
    else:
        assert signal is not None
        assert signal.code == StopCode.POLICY
        assert signal.detector == "check"
        assert signal.details["check"] == CHECK_NAME
        assert signal.details["changes"] == expected
        assert signal.details["commit"] == lock.commit
        assert expected[0] in signal.reason


def test_the_stop_check_stops_a_story_whose_tests_are_not_locked(
    repo: Path, config: FactoryConfig
) -> None:
    signal = lock_check(config, "r1", STORY, repo)({})
    assert signal is not None
    assert signal.code == StopCode.POLICY
    assert "not locked" in signal.reason
    assert signal.details == {"check": CHECK_NAME, "story": STORY, "changes": []}


def test_a_malformed_lock_file_raises(repo: Path, config: FactoryConfig) -> None:
    path = lock_path(config, "r1", STORY)
    path.parent.mkdir(parents=True)
    path.write_text('{"schema": "something-else"}', encoding="utf-8")
    with pytest.raises(TestLockError, match=r"not a factory-test-lock/1 lock"):
        read_test_lock(config, "r1", STORY)


# --- the guard policy follows the lock -------------------------------------------------


def test_the_policy_locks_tests_for_every_role_once_locked(
    repo: Path, config: FactoryConfig
) -> None:
    def locked(role: Role) -> bool:
        return story_policy(config, role, run_id="r1", story_key=STORY).tests_locked

    assert not locked(Role.TEST_WRITER)  # the test writer writes them first
    assert locked(Role.IMPLEMENTER) and locked(Role.FIX) and locked(Role.RESEARCHER)
    lock_story_tests(STORY, repo, config=config, run_id="r1")
    assert all(locked(role) for role in (Role.TEST_WRITER, Role.IMPLEMENTER, Role.FIX))


def _hook_event(tool_name: str, tool_input: dict[str, Any]) -> str:
    return json.dumps(
        {
            "event_type": "PreToolUse",
            "tool_name": tool_name,
            "tool_input": tool_input,
            "tool_response": None,
            "message": None,
            "session_id": "s1",
            "working_dir": builder_image.WORKSPACE,
            "metadata": {},
        }
    )


def _editor_create(path: str) -> dict[str, Any]:
    return {
        "command": "create",
        "path": path,
        "file_text": "def test_x():\n    pass\n",
        "old_str": None,
        "new_str": None,
        "insert_line": None,
        "view_range": None,
    }


def _run_guard_edit(
    policy: GuardPolicy, where: Path, stdin: str
) -> subprocess.CompletedProcess[str]:
    policy_file = write_policy(policy, where / "bundle" / "guard-policy.json")
    return subprocess.run(
        [sys.executable, "-I", str(HOOKS_DIR / "guard_edit.py"), "--policy", str(policy_file)],
        input=stdin,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def _on_worktree(policy: GuardPolicy, worktree: Path) -> GuardPolicy:
    """The session's policy with ``/workspace`` read as the worktree on this machine."""
    return policy.model_copy(update={"workspace": worktree.resolve().as_posix()})


@pytest.mark.parametrize(
    ("tool", "action"),
    [
        ("file_editor", "editor"),
        ("terminal", "redirect"),
    ],
)
def test_after_the_lock_the_hook_blocks_a_tests_edit_and_logs_an_event(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
    engine: Engine,
    tmp_path: Path,
    tool: str,
    action: str,
) -> None:
    state = imported(config, session_factory, index, run_id)
    worktree = worktree_of(config, run_id)
    target = (worktree.resolve() / TEST_FILE).as_posix()
    tool_input: dict[str, Any] = (
        _editor_create(target)
        if action == "editor"
        else {"command": f"echo 'x' > {TEST_FILE}", "is_input": False, "timeout": None}
    )
    stdin = _hook_event(tool, tool_input)

    # Before the lock the test writer's policy lets it write its tests.
    before = story_policy(config, Role.TEST_WRITER, run_id=run_id, story_key=STORY)
    assert not before.tests_locked
    LockingStage4(APPROVED).node(config, session_factory, index)(state)
    assert read_test_lock(config, run_id, STORY) is not None
    allowed = _run_guard_edit(_on_worktree(before, worktree), tmp_path / "before", stdin)
    assert allowed.returncode == 0, allowed.stdout + allowed.stderr

    # After the lock the same edit is blocked, for the writer and the implementer.
    for role in (Role.TEST_WRITER, Role.IMPLEMENTER):
        policy = story_policy(config, role, run_id=run_id, story_key=STORY)
        blocked = _run_guard_edit(_on_worktree(policy, worktree), tmp_path / role.value, stdin)
        assert blocked.returncode == 2, blocked.stderr
        deny = json.loads(blocked.stdout)
        assert deny["decision"] == "deny" and deny["guard"] == "edit"
        assert deny["rule"] == "tests-locked"
        assert f"{TEST_FILE} is a locked test path" in deny["reason"]

    # The SDK's record of that hook run becomes a guard block, a POLICY stop, and an event.
    from openhands.sdk.event import HookExecutionEvent

    hook = HookExecutionEvent(
        hook_event_type="PreToolUse",
        hook_command=f"python -I {builder_image.HOOKS}/guard_edit.py --policy p || exit 2",
        tool_name=tool,
        success=False,
        blocked=True,
        exit_code=2,
        stdout=blocked.stdout,
        stderr="",
        hook_input={"tool_name": tool, "tool_input": tool_input},
    )
    [block] = guard_blocks_from_events([hook])
    assert block["guard"] == "edit" and block["rule"] == "tests-locked"
    signal = from_guard_blocks([block])
    assert signal is not None and signal.code == StopCode.POLICY

    sink = database_event_sink(session_factory, EventContext(uuid.UUID(run_id), None, None))
    sink(GUARD_EVENT_KIND, str(block["reason"]), dict(block))  # as the runner writes it
    with Session(engine) as session:
        [row] = session.scalars(select(Event).where(Event.kind == GUARD_EVENT_KIND)).all()
    assert f"{TEST_FILE} is a locked test path" in row.message
    assert row.data["rule"] == "tests-locked"
