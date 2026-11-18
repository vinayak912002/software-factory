"""Handoff records in the RPI chain: build, save, and pass them on (brief §7.8; decision 0041).

The chain runs on :class:`FakeAgentRunner` scripts and a scripted test-runner executor,
as in ``test_rpi_chain.py``, over a real git worktree so ``verified`` comes from git.
"""

from __future__ import annotations

import json
import subprocess
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import BaseModel
from sqlalchemy import Engine, create_engine, event, func, select
from sqlalchemy.orm import Session, sessionmaker
from test_rpi_chain import (
    CRITERIA,
    DESIGN,
    FAILED,
    IMPLEMENTED,
    KEY,
    NOTE,
    PASS,
    PLAN,
    POLICY,
    REVISE,
    RULES,
    STORY,
    ScriptedExecutor,
    done,
    make_config,
    make_task,
    scripts,
)

from factory.agents.fake_runner import FakeAgentRunner, FakeSession
from factory.agents.runner import ModelSpec, SessionResult
from factory.config import FactoryConfig
from factory.db import metadata
from factory.db.models import Risk, Role, SessionStatus
from factory.db.models import Run as RunRow
from factory.db.models import SessionRecord as SessionRecordRow
from factory.db.models import Story as StoryRow
from factory.db.models import Task as TaskRow
from factory.graph.builder import compile_rpi_graph
from factory.jira.plan_loader import Task
from factory.records.schema import SessionRecord, session_name
from factory.records.sink import (
    WorktreeSnapshot,
    build_record,
    database_handoff_lookup,
    database_record_sink,
    git_changes,
    snapshot_worktree,
)
from factory.records.store import get_records, save_record
from factory.rpi.nodes import (
    RpiContext,
    RpiState,
    make_rpi_nodes,
    new_rpi_state,
    validate_rpi_state,
)
from factory.spec import SpecIndex, build_spec_index

RUN_ID = "abcdef11-2222-4333-8444-555555555555"
BLOCKER = "PROJ-1"
NOTES = {"summary": "Expiry follows BR-01.", "followUps": ["Check the 7-day edge."]}
R, P, C, IM = Role.RESEARCHER, Role.PLANNER, Role.CRITIC, Role.IMPLEMENTER


def git(cwd: Path, *args: str) -> str:
    done_ = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    )
    return done_.stdout


def init_repo(path: Path, files: dict[str, str]) -> None:
    path.mkdir(parents=True, exist_ok=True)
    git(path, "init", "--quiet", "--initial-branch=main")
    for rel, text in files.items():
        target = path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8", newline="\n")
    git(path, "add", "--all")
    git(path, "commit", "--quiet", "-m", "init")


def with_notes(result: SessionResult | FakeSession, notes: dict[str, Any]) -> Any:
    if isinstance(result, FakeSession):
        return FakeSession(result.result.model_copy(update={"agent_notes": notes}), result.edits)
    return result.model_copy(update={"agent_notes": notes})


# --- fixtures ------------------------------------------------------------------------


@pytest.fixture
def pack(tmp_path: Path) -> Path:
    build = tmp_path / "pack" / "build-input"
    build.mkdir(parents=True)
    for name, text in {
        "02-business-rules.md": RULES,
        "03-acceptance-criteria.md": CRITERIA,
        "06-technical-design.md": DESIGN,
        "10-autonomy-policy.md": POLICY,
    }.items():
        (build / name).write_text(text, encoding="utf-8")
    return tmp_path / "pack"


@pytest.fixture
def config(tmp_path: Path, pack: Path) -> FactoryConfig:
    return make_config(tmp_path, pack)


@pytest.fixture
def index(pack: Path) -> SpecIndex:
    return build_spec_index(pack)


@pytest.fixture
def dirs(config: FactoryConfig) -> tuple[Path, Path]:
    """A git worktree with ``src/cache.rs`` committed, and a pack snapshot."""
    worktree = config.worktrees_dir(RUN_ID) / STORY
    init_repo(worktree, {"src/cache.rs": "// cache\n", ".gitignore": "*.log\n"})
    snapshot = config.workspace_root / "pack" / ("a" * 64)
    (snapshot / "build-input").mkdir(parents=True)
    return worktree, snapshot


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
def factory(engine: Engine) -> sessionmaker[Session]:
    """A run with story ``PROJ-2`` holding ``PROJ-1``, ``PROJ-3``, and ``PROJ-5``."""
    make = sessionmaker(engine)
    with make() as db, db.begin():
        story = StoryRow(run=RunRow(id=uuid.UUID(RUN_ID)), jira_key=STORY, title="Cache")
        story.tasks = [
            TaskRow(jira_key=key, title=key, risk=Risk.LOW) for key in (BLOCKER, KEY, "PROJ-5")
        ]
        db.add(story)
    return make


def row_count(make: sessionmaker[Session]) -> int:
    with make() as db:
        return db.scalar(select(func.count()).select_from(SessionRecordRow)) or 0


class Chain:
    """One task's chain with a record sink (a list unless ``sink`` is given)."""

    def __init__(
        self,
        config: FactoryConfig,
        index: SpecIndex,
        dirs: tuple[Path, Path],
        script: Any,
        outcomes: list[str],
        *,
        task: Task | None = None,
        sink: Callable[[SessionRecord], None] | None = None,
        lookup: Any = None,
    ) -> None:
        self.config = config
        self.worktree, snapshot = dirs
        self.fake = FakeAgentRunner(script, workdir=self.worktree)
        self.records: list[SessionRecord] = []
        self.events: list[tuple[str, str, dict[str, Any]]] = []
        self.sink = sink
        self.task = task or make_task()
        self.ctx = RpiContext(
            config=config,
            index=index,
            task=self.task,
            runner=self,
            worktree=self.worktree,
            pack_snapshot=snapshot,
            executor=ScriptedExecutor(outcomes),
            on_event=lambda kind, message, data: self.events.append((kind, message, data)),
            on_record=self.on_record,
            handoff_lookup=lookup,
        )
        self.graph = compile_rpi_graph(make_rpi_nodes(self.ctx), checkpointer=InMemorySaver())
        self.thread: RunnableConfig = {
            "configurable": {"thread_id": str(uuid.uuid4())},
            "recursion_limit": 200,
        }

    def on_record(self, record: SessionRecord) -> None:
        self.records.append(record)
        if self.sink is not None:
            self.sink(record)

    def run_session(
        self,
        role: Role,
        context_bundle_path: Path,
        task_id: str,
        model: ModelSpec,
        output_schema: type[BaseModel] | None,
    ) -> SessionResult:
        return self.fake.run_session(role, context_bundle_path, task_id, model, output_schema)

    def start(self) -> RpiState:
        state = new_rpi_state(RUN_ID, STORY, self.task.key)
        return validate_rpi_state(self.graph.invoke(state, self.thread))

    def resume(self) -> RpiState:
        return validate_rpi_state(self.graph.invoke(None, self.thread))

    def names(self) -> list[tuple[Role, int, str]]:
        return [(r.name.role, r.name.attempt, r.status.value) for r in self.records]

    def bundle(self, step: str) -> dict[str, Any]:
        path = self.config.bundles_dir(RUN_ID, STORY) / f"{self.task.key}.{step}.json"
        data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        return data


# --- verified from git ---------------------------------------------------------------


def test_git_changes_lists_edited_added_and_deleted_files(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    init_repo(repo, {"a.txt": "a\n", "b.txt": "b\n", "same.txt": "s\n", ".gitignore": "*.log\n"})
    before = snapshot_worktree(repo)
    (repo / "a.txt").write_text("a2\n", encoding="utf-8", newline="\n")
    (repo / "b.txt").unlink()
    (repo / "new" / "c.txt").parent.mkdir()
    (repo / "new" / "c.txt").write_text("c\n", encoding="utf-8", newline="\n")
    (repo / "same.txt").write_text("s\n", encoding="utf-8", newline="\n")  # rewritten, same
    (repo / "run.log").write_text("ignored\n", encoding="utf-8")
    after = snapshot_worktree(repo)

    assert git_changes(repo, before, after) == {
        "commit": None,
        "filesChanged": ["a.txt", "b.txt", "new/c.txt"],
    }
    # The snapshots used their own index: nothing is staged in the worktree.
    assert git(repo, "diff", "--cached", "--name-only") == ""
    assert "?? new/" in git(repo, "status", "--porcelain")


def test_git_changes_leaves_out_python_bytecode(tmp_path: Path) -> None:
    # A session that runs Python leaves __pycache__/ behind (decision 0078).
    repo = tmp_path / "repo"
    init_repo(repo, {"tests/test_a.py": "x = 1\n"})
    before = snapshot_worktree(repo)
    for rel in ("__pycache__/conftest.cpython-313.pyc", "tests/__pycache__/test_a.pyc", "b.pyc"):
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_bytes(b"\x00bytecode")
    (repo / "tests" / "test_b.py").write_text("y = 2\n", encoding="utf-8", newline="\n")
    after = snapshot_worktree(repo)
    assert git_changes(repo, before, after)["filesChanged"] == ["tests/test_b.py"]


def test_git_changes_reports_a_commit_made_in_the_session(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    init_repo(repo, {"a.txt": "a\n"})
    before = snapshot_worktree(repo)
    (repo / "a.txt").write_text("a2\n", encoding="utf-8", newline="\n")
    git(repo, "commit", "--quiet", "-am", "session work")
    after = snapshot_worktree(repo)
    head = git(repo, "rev-parse", "HEAD").strip()

    assert git_changes(repo, before, after) == {"commit": head, "filesChanged": ["a.txt"]}
    assert git_changes(repo, after, after) == {"commit": None, "filesChanged": []}


# --- build_record ----------------------------------------------------------------------

TESTS = {
    "log": "runs/x/logs/a.log",
    "passed": True,
    "tests": [{"id": "@AC-001", "result": "pass"}],
    "checks": {"lint": "pass", "typecheck": "pass", "build": "pass"},
    "failures": [],
}
NAME = session_name(RUN_ID, STORY, KEY, Role.IMPLEMENTER, 1)


def test_verified_comes_from_tool_output_not_the_agent() -> None:
    claims = SessionResult(
        status=SessionStatus.DONE,
        model="m",
        cost_usd=0.25,
        files_changed=["src/claimed.rs"],
        checks={"lint": "fail"},
        agent_notes={"summary": "Changed src/cache.rs; @AC-001 passes."},
    )
    built = build_record(
        NAME,
        claims,
        worktree_changes={"commit": None, "filesChanged": ["src/cache.rs"]},
        tests=TESTS,
    )
    assert built.problems == []
    assert built.record.to_json()["verified"] == {
        "commit": None,
        "filesChanged": ["src/cache.rs"],
        "tests": [{"id": "@AC-001", "result": "pass"}],
        "checks": {"lint": "pass", "typecheck": "pass", "build": "pass"},
        "costUsd": 0.25,
    }
    assert built.record.status is SessionStatus.DONE
    assert built.record.agent_notes.summary == "Changed src/cache.rs; @AC-001 passes."


def test_without_tool_output_verified_holds_only_the_cost() -> None:
    result = SessionResult(status=SessionStatus.STOPPED, model="m", cost_usd=0.5)
    record = build_record(NAME, result).record
    assert record.status is SessionStatus.STOPPED
    assert record.to_json()["verified"] == {
        "commit": None,
        "filesChanged": [],
        "tests": [],
        "checks": {},
        "costUsd": 0.5,
    }


@pytest.mark.parametrize(
    ("notes", "problem"),
    [
        ({"summary": "Also fixed src/other.rs."}, "names file 'src/other.rs', not in filesChanged"),
        ({"followUps": ["@AC-002 passes"]}, "names test '@AC-002', not in tests"),
        ({"summary": "ok", "mood": "good"}, "agentNotes.mood: Extra inputs are not permitted"),
    ],
)
def test_notes_that_fail_the_check_are_dropped_and_the_record_fails(
    notes: dict[str, Any], problem: str
) -> None:
    result = SessionResult(status=SessionStatus.DONE, model="m", agent_notes=notes)
    built = build_record(
        NAME,
        result,
        worktree_changes={"commit": None, "filesChanged": ["src/cache.rs"]},
        tests=TESTS,
    )
    assert any(problem in p for p in built.problems), built.problems
    assert built.record.status is SessionStatus.FAILED
    assert built.record.agent_notes.texts() == [("summary", "")]
    assert built.record.verified.files_changed == ("src/cache.rs",)  # verified is kept


# --- the chain ---------------------------------------------------------------------------


def test_every_session_ends_with_one_record(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path]
) -> None:
    script = scripts(plans=[done(PLAN), done(PLAN)], verdicts=[done(REVISE), done(PASS)])
    script[(KEY, R, 1)] = with_notes(done(NOTE).model_copy(update={"cost_usd": 0.1}), NOTES)
    chain = Chain(config, index, dirs, script, ["baseline", "pass"])
    final = chain.start()

    assert final["status"] == "done"
    assert chain.names() == [
        (R, 1, "done"),
        (P, 1, "done"),
        (C, 1, "done"),
        (P, 2, "done"),
        (C, 2, "done"),
        (IM, 1, "done"),
    ]
    assert [r.session for r in chain.records] == [
        session_name(RUN_ID, STORY, KEY, role, n) for role, n, _ in chain.names()
    ]
    research, *_, implement = chain.records
    assert research.verified.cost_usd == 0.1
    assert research.agent_notes.follow_ups == ("Check the 7-day edge.",)
    assert research.verified.files_changed == ()
    # The implementer's record carries its diff and the test run that followed it.
    assert implement.to_json()["verified"] == {
        "commit": None,
        "filesChanged": ["src/cache.rs"],
        "tests": [{"id": "@AC-001", "result": "pass"}],
        "checks": {"lint": "pass", "typecheck": "pass", "build": "pass"},
        "costUsd": 0.0,
    }
    saved = json.loads(
        (config.rpi_dir(RUN_ID, STORY, KEY) / "implement-1.json").read_text(encoding="utf-8")
    )
    assert saved["worktree"] == {"commit": None, "filesChanged": ["src/cache.rs"]}


def test_failed_sessions_get_records_too(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path]
) -> None:
    script = scripts(research=[FAILED, done(NOTE)], implements=2)
    script[(KEY, IM, 1)] = FakeSession(
        SessionResult(status=SessionStatus.STOPPED, model="fake-model", cost_usd=0.3),
        edits={"src/cache.rs": "// half done\n"},
    )
    chain = Chain(config, index, dirs, script, ["baseline", "pass"])
    assert chain.start()["status"] == "done"

    assert chain.names() == [
        (R, 1, "failed"),
        (R, 2, "done"),
        (P, 1, "done"),
        (C, 1, "done"),
        (IM, 1, "stopped"),
        (IM, 2, "done"),
    ]
    stopped, retried = chain.records[4], chain.records[5]
    # No test run followed the stopped session; its own diff and cost are kept.
    assert stopped.to_json()["verified"] == {
        "commit": None,
        "filesChanged": ["src/cache.rs"],
        "tests": [],
        "checks": {},
        "costUsd": 0.3,
    }
    assert [t.id for t in retried.verified.tests] == ["@AC-001"]


def test_agent_claims_of_changed_files_are_not_trusted(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path]
) -> None:
    script = scripts()
    # The implementer "edits" cache.rs to its current text and claims another file.
    script[(KEY, IM, 1)] = FakeSession(
        done().model_copy(update={"files_changed": ["src/claimed.rs"]}),
        edits={"src/cache.rs": "// cache\n"},
    )
    chain = Chain(config, index, dirs, script, ["baseline", "pass"])
    chain.start()
    assert chain.records[-1].verified.files_changed == ()


def test_notes_naming_unverified_files_are_dropped_with_an_event(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path]
) -> None:
    script = scripts()
    script[(KEY, P, 1)] = with_notes(done(PLAN), {"summary": "Edit src/cache.rs for BR-01."})
    script[(KEY, IM, 1)] = with_notes(IMPLEMENTED, {"summary": "Edited src/cache.rs; @AC-001."})
    chain = Chain(config, index, dirs, script, ["baseline", "pass"])
    assert chain.start()["status"] == "done"  # routing follows the session, not the record

    assert chain.names()[1] == (P, 1, "failed")
    assert chain.records[1].agent_notes.summary == ""
    # The implementer changed the file and ran the test, so its notes are kept.
    assert chain.names()[3] == (IM, 1, "done")
    assert chain.records[3].agent_notes.summary == "Edited src/cache.rs; @AC-001."
    dropped = [e for e in chain.events if e[0] == "record_notes_dropped"]
    assert len(dropped) == 1
    assert dropped[0][2]["session"] == session_name(RUN_ID, STORY, KEY, P, 1)
    assert dropped[0][2]["problems"] == [
        "agentNotes.summary names file 'src/cache.rs', not in filesChanged"
    ]


def test_without_a_sink_no_snapshot_is_taken(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path]
) -> None:
    calls: list[Path] = []

    def snapshot(worktree: Path) -> WorktreeSnapshot:
        calls.append(worktree)
        raise AssertionError("snapshot taken without a record sink")

    chain = Chain(config, index, dirs, scripts(), ["baseline", "pass"])
    ctx = RpiContext(**{**chain.ctx.__dict__, "on_record": None, "snapshot": snapshot})
    graph = compile_rpi_graph(make_rpi_nodes(ctx), checkpointer=InMemorySaver())
    final = graph.invoke(new_rpi_state(RUN_ID, STORY, KEY), chain.thread)
    assert final["status"] == "done"
    assert calls == []
    saved = json.loads(
        (config.rpi_dir(RUN_ID, STORY, KEY) / "research-1.json").read_text(encoding="utf-8")
    )
    assert saved["worktree"] is None


# --- the database ------------------------------------------------------------------------


def test_rerun_after_a_kill_reuses_the_saved_record(
    config: FactoryConfig,
    index: SpecIndex,
    dirs: tuple[Path, Path],
    factory: sessionmaker[Session],
) -> None:
    save = database_record_sink(factory)
    kills = {"left": 1}

    def sink(record: SessionRecord) -> None:
        save(record)
        if record.name.role is C and kills["left"]:
            kills["left"] -= 1
            raise RuntimeError("orchestrator killed after saving the record")

    chain = Chain(config, index, dirs, scripts(), ["baseline", "pass"], sink=sink)
    with pytest.raises(RuntimeError):
        chain.start()
    assert row_count(factory) == 3

    assert chain.resume()["status"] == "done"
    assert [c.role for c in chain.fake.calls] == [R, P, C, IM]  # no session ran twice
    assert chain.names().count((C, 1, "done")) == 2  # sent again on the rerun ...
    assert chain.records[2] == chain.records[3]  # ... as the same record
    assert row_count(factory) == 4  # ... and saved once

    # Sending every record again writes nothing new.
    for record in chain.records:
        save(record)
    assert row_count(factory) == 4


def test_database_sink_trims_the_story_after_each_save(factory: sessionmaker[Session]) -> None:
    save = database_record_sink(factory)
    for n in range(1, 12):
        save(
            SessionRecord.model_validate(
                {
                    "session": session_name(RUN_ID, STORY, KEY, Role.PLANNER, n),
                    "status": "done",
                    "agentNotes": {"summary": f"plan {n}", "followUps": [f"follow {n}"]},
                }
            )
        )
    with factory() as db:
        rows = db.scalars(select(SessionRecordRow).order_by(SessionRecordRow.seq)).all()
        assert [r.trimmed for r in rows] == [True] * 9 + [False] * 2
        assert rows[0].agent_notes == {"followUps": ["follow 1"]}
        assert rows[-1].agent_notes["summary"] == "plan 11"


def _save(factory: sessionmaker[Session], task: str | None, role: Role, n: int, text: str) -> None:
    record = SessionRecord.model_validate(
        {
            "session": session_name(RUN_ID, STORY, task, role, n),
            "status": "done",
            "agentNotes": {"summary": text},
        }
    )
    with factory() as db, db.begin():
        save_record(record, db)


def test_lookup_returns_story_records_then_each_blocker_in_link_order(
    factory: sessionmaker[Session],
) -> None:
    _save(factory, BLOCKER, R, 1, "blocker research")
    _save(factory, None, Role.TEST_WRITER, 1, "story tests")
    _save(factory, "PROJ-5", R, 1, "second blocker")
    _save(factory, BLOCKER, IM, 1, "blocker built")
    _save(factory, KEY, R, 1, "own research")
    _save(factory, "PROJ-5", IM, 1, "not a blocker")  # lookup is for PROJ-5's own blockers
    task = Task(**{**make_task().__dict__, "depends_on": ("PROJ-5", BLOCKER)})

    found = database_handoff_lookup(factory)(RUN_ID, task)
    assert [r["agentNotes"]["summary"] for r in found] == [
        "story tests",
        "second blocker",
        "not a blocker",
        "blocker research",
        "blocker built",
    ]
    # Exact lookup: the same keys in another run are never found.
    with pytest.raises(LookupError, match="has no story"):
        database_handoff_lookup(factory)(str(uuid.uuid4()), task)
    with factory() as db:
        assert len(get_records(db.scalars(select(StoryRow.id)).one(), None, db)) == 1


def test_bundles_carry_the_blockers_records(
    config: FactoryConfig,
    index: SpecIndex,
    dirs: tuple[Path, Path],
    factory: sessionmaker[Session],
) -> None:
    _save(factory, BLOCKER, R, 1, "blocker research")
    _save(factory, BLOCKER, IM, 1, "blocker built")
    task = Task(**{**make_task().__dict__, "depends_on": (BLOCKER,)})
    chain = Chain(
        config,
        index,
        dirs,
        scripts(),
        ["baseline", "pass"],
        task=task,
        sink=database_record_sink(factory),
        lookup=database_handoff_lookup(factory),
    )
    assert chain.start()["status"] == "done"
    for step in ("research", "plan", "critique", "implement"):
        records = chain.bundle(step)["handoff_records"]
        assert [r["agentNotes"]["summary"] for r in records] == [
            "blocker research",
            "blocker built",
        ], step
        assert records[0]["session"] == session_name(RUN_ID, STORY, BLOCKER, R, 1)
    # The task's own records are saved but never reach its own bundles.
    assert row_count(factory) == 6
