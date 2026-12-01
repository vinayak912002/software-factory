"""Stage 4's test writer (E3-S2-T1, decision 0061).

Each test imports a copy of the smoke pack's Jira plan with the real stage-3 node, then
runs the real stage-4 write node with :class:`FakeAgentRunner`, an in-memory SQLite
database, a temporary workspace, and a local app repository.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import uuid
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

import pytest
import yaml
from sqlalchemy import Engine, create_engine, event, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from factory.agents.fake_runner import FakeAgentRunner, FakeSession
from factory.agents.runner import SessionResult
from factory.agents.test_writer import (
    TESTS_CHECK_FAILED_EVENT,
    TESTS_WRITTEN_EVENT,
    StoryTests,
    StoryTestSpec,
    TestWriterError,
    bundle_path,
    check_story_tests,
    find_test_plan,
    read_story_tests,
    required_test_ids,
    session_path,
)
from factory.checks.limits import database_cost_sink
from factory.checks.watchdog import NOT_PROGRESS_EVENTS
from factory.config import FactoryConfig, load_config
from factory.db import metadata
from factory.db.models import Cost, Role, Run, RunStatus, SessionStatus
from factory.db.models import SessionRecord as SessionRecordRow
from factory.graph.builder import compile_graph
from factory.graph.nodes import NODES, Node, make_import_plan_node, make_write_tests_node
from factory.graph.state import (
    RunState,
    StoryState,
    StoryStatusValue,
    new_run_state,
    validate_run_state,
)
from factory.jira.plan_loader import JiraPlan, Story, Task, TestId
from factory.observability.events import EventSink
from factory.records.schema import session_name
from factory.spec import SpecIndex, build_spec_index

SMOKE = Path(__file__).resolve().parents[1] / "fixtures" / "smoke-pack"
ENV = {
    "LLM_PROXY_URL": "http://localhost:4000",
    "LLM_PROXY_ADMIN_KEY": "admin-key",
    "DATABASE_URL": "postgresql+psycopg://factory:factory@localhost:5432/factory",
}
STORY, CONVERT, AUDIT = "SMOKE-2", "SMOKE-3", "SMOKE-4"


def no_tag(test_id: str) -> str:
    """The check's problem for a tag no test file carries."""
    return (
        f"{test_id}: no test file contains the exact text {test_id}; the leading @ is part of"
        " the tag (a comment such as '# AC-001' without it does not count)"
    )


TEST_FILE = "tests/test_tempconv.py"
TESTS = {
    "AC-001": "boiling_point_converts",
    "AC-002": "body_temperature_rounds",
    "AC-003": "below_absolute_zero_rejected",
    "AC-004": "audit_log_has_one_line_per_conversion",
}

Events = list[tuple[str, str, str, dict[str, Any]]]


def source_with_tests(acs: Mapping[str, str] = TESTS) -> str:
    """A pytest file with one tagged test per AC, named as the test runner selects them."""
    parts = ['"""Tests for tempconv, written from 05-test-plan.md."""\n']
    for ac, name in acs.items():
        number = ac.removeprefix("AC-")
        parts.append(
            f"\n\ndef test_ac_{number}__{name}() -> None:\n"
            f'    """@{ac}"""\n'
            "    from tempconv import convert  # noqa: F401\n"
        )
    return "".join(parts)


NOTES = {"summary": f"Wrote {TEST_FILE} with one test per AC of the story."}


def wrote(
    edits: Mapping[str, str | None] | None = None,
    status: SessionStatus = SessionStatus.DONE,
    notes: Mapping[str, Any] | None = None,
) -> FakeSession:
    result = SessionResult(status=status, model="fake-model", agent_notes=dict(notes or NOTES))
    return FakeSession(result, edits={TEST_FILE: source_with_tests()} if edits is None else edits)


# --- fixtures ----------------------------------------------------------------------------


def _git(cwd: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


@pytest.fixture
def pack(tmp_path: Path) -> Path:
    out = tmp_path / "pack"
    for part in ("build-input", "jira"):
        shutil.copytree(SMOKE / part, out / part)
    return out


@pytest.fixture
def config(tmp_path: Path, pack: Path) -> FactoryConfig:
    source = tmp_path / "app-source"
    source.mkdir()
    (source / "pyproject.toml").write_bytes(b'[project]\nname = "tempconv"\n')
    _git(source, "init", "--quiet", "--initial-branch=main")
    _git(source, "add", "pyproject.toml")
    _git(source, "commit", "-qm", "init")
    data = yaml.safe_load((SMOKE / "smoke-factory.yaml").read_text(encoding="utf-8"))
    data["pack_path"] = str(pack)
    data["jira"]["recording_dir"] = str(pack / "jira")
    data["workspace_root"] = str(tmp_path / "ws")
    data["app_repo"] = str(source)
    # The stage-4 tests were written for one rewrite (build plan E3-S2-T2); decision 0143's
    # default of 2 is tested in test_review_tests_node (``next_test_step``).
    data["limits"]["test_rewrites"] = 1
    path = tmp_path / "factory.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return load_config(path, environ=ENV)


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
def session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(engine, expire_on_commit=False)


@pytest.fixture
def index(config: FactoryConfig) -> SpecIndex:
    return build_spec_index(config.pack_path)


@pytest.fixture
def run_id(session_factory: sessionmaker[Session]) -> str:
    ident = uuid.uuid4()
    with session_factory() as session, session.begin():
        session.add(Run(id=ident, status=RunStatus.RUNNING))
    return str(ident)


def imported(
    config: FactoryConfig, session_factory: sessionmaker[Session], index: SpecIndex, run_id: str
) -> RunState:
    """The run state after the real stage-3 import."""
    state: RunState = {**new_run_state(run_id), "status": "running", "stage": "spec_index"}
    update = make_import_plan_node(config, session_factory, index=index, track_jira=False)(state)
    return validate_run_state({**state, **update})


class Writer:
    """The write node's seams: one scripted fake runner per call, and the events."""

    def __init__(self, scripts: Mapping[tuple[str, Role, int], SessionResult | FakeSession]):
        self.scripts = dict(scripts)
        self.runners: list[FakeAgentRunner] = []
        self.events: Events = []

    def runner_for(self, story_key: str, worktree: Path) -> FakeAgentRunner:
        runner = FakeAgentRunner(self.scripts, workdir=worktree)
        self.runners.append(runner)
        return runner

    def on_event(self, story_key: str) -> EventSink:
        def sink(kind: str, message: str, data: dict[str, Any]) -> None:
            self.events.append((story_key, kind, message, data))

        return sink

    def node(
        self,
        config: FactoryConfig,
        session_factory: sessionmaker[Session],
        index: SpecIndex,
        **extra: Any,
    ) -> Node:
        return make_write_tests_node(
            config,
            session_factory,
            self.runner_for,
            index=index,
            on_event=self.on_event,
            **extra,
        )

    def calls(self) -> list[tuple[str, Role, int]]:
        return [(c.task_id, c.role, c.attempt) for r in self.runners for c in r.calls]

    def kinds(self) -> list[str]:
        return [kind for _story, kind, _m, _d in self.events]


def worktree_of(config: FactoryConfig, run_id: str) -> Path:
    return config.worktrees_dir(run_id) / STORY


def records(engine: Engine) -> list[SessionRecordRow]:
    with Session(engine) as session:
        return list(session.scalars(select(SessionRecordRow).order_by(SessionRecordRow.seq)))


# --- the node ----------------------------------------------------------------------------


def test_node_writes_the_story_tests_and_returns_their_paths(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
) -> None:
    state = imported(config, session_factory, index, run_id)
    writer = Writer({(STORY, Role.TEST_WRITER, 1): wrote()})
    update = writer.node(config, session_factory, index)(state)

    assert update["stage"] == "tests"
    story = update["stories"][STORY]
    assert story["test_files"] == [TEST_FILE]
    assert story["status"] == state["stories"][STORY]["status"]  # left to the next steps
    assert story["tests_result"] == f"runs/{run_id}/tests/{STORY}/result-1.json"
    validate_run_state({**state, **update})  # the update fits the run state

    # One session, on the story, as the test writer, with no structured output.
    (runner,) = writer.runners
    (call,) = runner.calls
    assert (call.task_id, call.role, call.attempt) == (STORY, Role.TEST_WRITER, 1)
    assert call.model.tier == "moderate" and call.output_schema is None
    assert call.context_bundle_path == bundle_path(config, run_id, STORY)

    # The file is in the story worktree, committed alone on the story branch.
    worktree = worktree_of(config, run_id)
    assert (worktree / TEST_FILE).read_text(encoding="utf-8") == source_with_tests()
    assert _git(worktree, "status", "--porcelain") == ""
    assert _git(worktree, "branch", "--show-current").startswith(f"story/{STORY}-")
    assert _git(worktree, "show", "--name-only", "--format=%s", "HEAD").splitlines() == [
        f"{STORY}: tests from test writer session 1",
        "",
        TEST_FILE,
    ]

    result = read_story_tests(config, run_id, STORY)
    assert result == StoryTests(
        story_key=STORY,
        attempt=1,
        status="written",
        files=(TEST_FILE,),
        commit=_git(worktree, "rev-parse", "HEAD"),
        problems=(),
        session=session_name(run_id, STORY, None, Role.TEST_WRITER, 1),
        record=f"runs/{run_id}/tests/{STORY}/write-1.json",
    )
    assert (config.workspace_root / story["tests_result"]).is_file()
    assert b"\r\n" not in (config.workspace_root / story["tests_result"]).read_bytes()
    assert writer.kinds() == [
        "test_writer_session_started",
        "test_writer_session",
        TESTS_WRITTEN_EVENT,
    ]


def test_bundle_holds_the_story_spec_test_plan_and_required_tags(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
) -> None:
    state = imported(config, session_factory, index, run_id)
    writer = Writer({(STORY, Role.TEST_WRITER, 1): wrote()})
    writer.node(config, session_factory, index)(state)
    (call,) = writer.runners[0].calls
    bundle = call.bundle
    assert bundle is not None

    assert bundle["step"] == "write_tests" and bundle["run_id"] == run_id
    assert bundle["story"]["key"] == STORY
    assert [t["key"] for t in bundle["tasks"]] == [CONVERT, AUDIT]
    assert bundle["tasks"][1]["test_ids"] == ["@AC-004"]
    assert bundle["required_tests"] == [
        {"tag": f"@AC-00{n}", "name_contains": f"ac_00{n}__"} for n in (1, 2, 3, 4)
    ]
    assert [q["id"] for q in bundle["spec"]] == [
        "AC-001", "AC-002", "AC-003", "AC-004", "BR-01", "BR-02", "BR-03",
    ]  # fmt: skip
    assert all(q["text"] == index.get_by_id(q["id"]).text for q in bundle["spec"])
    plan = config.pack_path / "build-input" / "05-test-plan.md"
    assert bundle["test_plan"] == {
        "file": "05-test-plan.md",
        "text": plan.read_text(encoding="utf-8"),
    }
    assert bundle["design_sections"]  # the technical design names the story's files
    assert {s["file"] for s in bundle["design_sections"]} == {"04-technical-design.md"}
    assert "tests/" in bundle["test_paths"]
    assert "revision" not in bundle
    text = json.dumps(bundle)
    assert "holdout" not in text and "HS-0" not in text


def test_session_record_and_cost_are_saved_with_the_commit(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    engine: Engine,
    index: SpecIndex,
    run_id: str,
) -> None:
    state = imported(config, session_factory, index, run_id)
    writer = Writer({(STORY, Role.TEST_WRITER, 1): wrote()})
    cost = database_cost_sink(session_factory, uuid.UUID(run_id))
    writer.node(config, session_factory, index, on_cost=cost)(state)

    (row,) = records(engine)
    name = session_name(run_id, STORY, None, Role.TEST_WRITER, 1)
    assert row.session == name and row.task_id is None and row.status == SessionStatus.DONE
    head = _git(worktree_of(config, run_id), "rev-parse", "HEAD")
    assert row.verified["commit"] == head
    assert row.verified["filesChanged"] == [TEST_FILE]
    assert row.agent_notes["summary"] == NOTES["summary"]
    with Session(engine) as session:
        (saved,) = session.scalars(select(Cost))
        assert (saved.session, saved.role, saved.tier) == (name, Role.TEST_WRITER, "moderate")


def test_node_is_repeat_safe(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    engine: Engine,
    index: SpecIndex,
    run_id: str,
) -> None:
    state = imported(config, session_factory, index, run_id)
    writer = Writer({(STORY, Role.TEST_WRITER, 1): wrote()})
    cost = database_cost_sink(session_factory, uuid.UUID(run_id))
    node = writer.node(config, session_factory, index, on_cost=cost)
    first = node(state)
    worktree = worktree_of(config, run_id)
    head = _git(worktree, "rev-parse", "HEAD")
    result = config.workspace_root / first["stories"][STORY]["tests_result"]
    saved = result.read_bytes()

    again = node(validate_run_state({**state, **first}))
    assert again == first
    assert writer.calls() == [(STORY, Role.TEST_WRITER, 1)]  # no second session
    assert _git(worktree, "rev-parse", "HEAD") == head
    assert result.read_bytes() == saved
    assert len(records(engine)) == 1
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(Cost)) == 1
    assert writer.kinds().count(TESTS_WRITTEN_EVENT) == 1


def test_a_crash_after_the_session_is_finished_by_the_rerun(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    engine: Engine,
    index: SpecIndex,
    run_id: str,
) -> None:
    """The record sink fails once: the rerun reuses the session, and commits once."""
    state = imported(config, session_factory, index, run_id)
    writer = Writer({(STORY, Role.TEST_WRITER, 1): wrote()})
    failures = [RuntimeError("killed while saving the record")]

    def flaky(record: Any) -> None:
        if failures:
            raise failures.pop()
        from factory.records.sink import database_record_sink

        database_record_sink(session_factory)(record)

    node = writer.node(config, session_factory, index, on_record=flaky)
    with pytest.raises(RuntimeError, match="killed"):
        node(state)
    assert session_path(config, run_id, STORY, 1).is_file()
    assert read_story_tests(config, run_id, STORY) is None
    worktree = worktree_of(config, run_id)
    head = _git(worktree, "rev-parse", "HEAD")

    update = node(state)
    assert update["stories"][STORY]["test_files"] == [TEST_FILE]
    assert writer.calls() == [(STORY, Role.TEST_WRITER, 1)]
    assert _git(worktree, "rev-parse", "HEAD") == head  # committed once
    (row,) = records(engine)
    assert row.verified["commit"] == head
    result = read_story_tests(config, run_id, STORY)
    assert result is not None and result.commit == head and result.status == "written"


def test_missing_tags_and_names_are_reported(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
) -> None:
    """AC-004 has no test; AC-003's test is tagged but misnamed (one underscore)."""
    source = source_with_tests({k: v for k, v in TESTS.items() if k != "AC-004"})
    source = source.replace("test_ac_003__", "test_ac_003_")
    state = imported(config, session_factory, index, run_id)
    writer = Writer({(STORY, Role.TEST_WRITER, 1): wrote({TEST_FILE: source})})
    writer.node(config, session_factory, index)(state)

    result = read_story_tests(config, run_id, STORY)
    assert result is not None and result.status == "failed"
    assert list(result.problems) == [
        "@AC-003: no test name contains 'ac_003__' (decision 0033)",
        no_tag("@AC-004"),
        "@AC-004: no test name contains 'ac_004__' (decision 0033)",
    ]
    assert result.files == (TEST_FILE,) and result.commit is not None  # kept for the rewrite
    (failed,) = [d for _s, kind, _m, d in writer.events if kind == TESTS_CHECK_FAILED_EVENT]
    assert failed["problems"] == list(result.problems)
    assert TESTS_WRITTEN_EVENT not in writer.kinds()


def test_edits_outside_the_test_paths_are_reported_and_not_committed(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
) -> None:
    edits = {
        TEST_FILE: source_with_tests(),
        "src/tempconv/convert.py": "def to_fahrenheit(c): ...\n",
    }
    state = imported(config, session_factory, index, run_id)
    writer = Writer(
        {(STORY, Role.TEST_WRITER, 1): wrote(edits, notes={"summary": "Wrote the tests."})}
    )
    writer.node(config, session_factory, index)(state)

    result = read_story_tests(config, run_id, STORY)
    assert result is not None and result.status == "failed"
    assert result.problems == (
        "src/tempconv/convert.py is outside the test paths; the test writer may change only tests",
    )
    worktree = worktree_of(config, run_id)
    assert _git(worktree, "show", "--name-only", "--format=", "HEAD") == TEST_FILE
    assert _git(worktree, "status", "--porcelain") == "?? src/"


def test_a_failed_session_commits_nothing(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    engine: Engine,
    index: SpecIndex,
    run_id: str,
) -> None:
    state = imported(config, session_factory, index, run_id)
    writer = Writer({(STORY, Role.TEST_WRITER, 1): wrote(status=SessionStatus.FAILED, notes={})})
    update = writer.node(config, session_factory, index)(state)

    worktree = worktree_of(config, run_id)
    assert _git(worktree, "log", "--format=%s", "--", "tests/") == ""  # no test commit
    result = read_story_tests(config, run_id, STORY)
    assert result is not None and result.commit is None and result.status == "failed"
    assert result.problems[0] == "the test writer session ended failed, not done"
    assert update["stories"][STORY]["test_files"] == [TEST_FILE]  # written, not committed
    (row,) = records(engine)
    assert row.status == SessionStatus.FAILED and row.verified["commit"] is None


def test_escalated_and_done_stories_are_skipped(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
) -> None:
    state = imported(config, session_factory, index, run_id)
    writer = Writer({})
    statuses: tuple[StoryStatusValue, ...] = ("escalated", "done")
    for status in statuses:
        story: StoryState = {**state["stories"][STORY], "status": status}
        update = writer.node(config, session_factory, index)({**state, "stories": {STORY: story}})
        assert update == {"stage": "tests", "stories": {}}
    assert writer.calls() == []
    assert not config.worktrees_dir(run_id).exists()


def test_a_drifted_task_keeps_the_story_tests_but_not_the_missing_id(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    pack: Path,
    run_id: str,
) -> None:
    """SMOKE-4 also cites BR-09, which the pack lacks: the story still needs @AC-004."""
    page = pack / "jira" / "search-jql-page-1.json"
    data = json.loads(page.read_bytes())
    (issue,) = [i for i in data["issues"] if i["key"] == AUDIT]
    issue["fields"]["customfield_10104"] = ["BR-03", "BR-09"]
    page.write_bytes(json.dumps(data, indent=2).encode("utf-8"))
    index = build_spec_index(config.pack_path)

    state = imported(config, session_factory, index, run_id)
    assert state["tasks"][AUDIT]["status"] == "escalated"
    writer = Writer({(STORY, Role.TEST_WRITER, 1): wrote()})
    writer.node(config, session_factory, index)(state)
    bundle = writer.runners[0].calls[0].bundle
    assert bundle is not None
    assert "BR-09" not in [q["id"] for q in bundle["spec"]]
    assert "@AC-004" in [t["tag"] for t in bundle["required_tests"]]
    result = read_story_tests(config, run_id, STORY)
    assert result is not None and result.status == "written"


def test_node_needs_the_run_plan(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
) -> None:
    node = Writer({}).node(config, session_factory, index)
    with pytest.raises(RuntimeError, match=r"no plan\.json"):
        node({**new_run_state(run_id), "status": "running"})


def test_stage_graph_runs_import_then_the_test_writer(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
) -> None:
    writer = Writer({(STORY, Role.TEST_WRITER, 1): wrote()})
    nodes = {
        **NODES,
        "jira_import": make_import_plan_node(
            config, session_factory, index=index, track_jira=False
        ),
        "tests": writer.node(config, session_factory, index),
    }
    final = compile_graph(nodes=nodes).invoke({**new_run_state(run_id), "status": "running"})
    # Stub stages 5 and 6 leave the story unbuilt, so the run waits after stage 6
    # (one story at a time, decision 0093).
    assert final["stage"] == "verify_merge"
    assert final["stories"][STORY]["test_files"] == [TEST_FILE]
    assert final["stories"][STORY]["task_keys"] == [CONVERT, AUDIT]  # kept by the reducer


def test_the_session_start_event_is_not_watchdog_progress() -> None:
    assert "test_writer_session_started" in NOT_PROGRESS_EVENTS


# --- the pieces --------------------------------------------------------------------------


def _task(key: str, acs: tuple[str, ...], tests: tuple[TestId, ...]) -> Task:
    return Task(
        key=key,
        id=key,
        summary=f"Task {key}",
        story_key="P-1",
        layer="backend",
        risk="low",
        files=("src/a.rs",),
        ac_ids=acs,
        br_ids=(),
        test_ids=tests,
        depends_on=(),
        checklist=(),
    )


SLICED = (
    _task("P-2", ("AC-017", "AC-018"), (TestId("AC-017"), TestId("AC-017", "unit"))),
    _task("P-3", ("AC-017",), (TestId("AC-017", "api"), TestId("AC-018"))),
)


def test_required_ids_are_one_plain_tag_per_ac_then_every_slice() -> None:
    assert required_test_ids(SLICED, lambda _id: True) == (
        TestId("AC-017"),
        TestId("AC-018"),
        TestId("AC-017", "unit"),
        TestId("AC-017", "api"),
    )
    assert required_test_ids(SLICED, lambda ident: ident != "AC-018") == (
        TestId("AC-017"),
        TestId("AC-017", "unit"),
        TestId("AC-017", "api"),
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "repo"
    path.mkdir()
    _git(path, "init", "--quiet", "--initial-branch=main")
    return path


def _spec(tasks: tuple[Task, ...]) -> StoryTestSpec:
    story = Story(key="P-1", id="P-1", summary="Story", epic_key="P-0")
    return StoryTestSpec(story, tasks, ("AC-017", "AC-018"), (), required_test_ids(tasks, bool))


DONE = SessionResult(status=SessionStatus.DONE, model="fake-model")


def test_slice_tags_need_the_full_tag_and_the_slice_name(repo: Path) -> None:
    rel = "tests/cli.rs"
    (repo / "tests").mkdir()
    good = (
        "// @AC-017 @AC-018\nfn ac_017__plain() {}\nfn ac_018__plain() {}\n"
        "// @AC-017:unit\nfn ac_017__unit__flag() {}\n"
        "// @AC-017:api\nfn ac_017__api__call() {}\n"
    )
    (repo / rel).write_text(good, encoding="utf-8")
    assert check_story_tests(repo, _spec(SLICED), DONE, [rel]) == []

    # ``@AC-017:unit_io`` is not ``@AC-017:unit``, and ``ac_017__api_`` is not ``ac_017__api__``.
    bad = good.replace("@AC-017:unit\n", "@AC-017:unit_io\n").replace("api__call", "api_call")
    (repo / rel).write_text(bad, encoding="utf-8")
    assert check_story_tests(repo, _spec(SLICED), DONE, [rel]) == [
        no_tag("@AC-017:unit"),
        "@AC-017:api: no test name contains 'ac_017__api__' (decision 0033)",
    ]


def test_tags_count_in_every_test_file_but_not_outside_the_test_paths(repo: Path) -> None:
    (repo / "tests").mkdir()
    (repo / "src").mkdir()
    (repo / "tests" / "one.rs").write_text("// @AC-017\nfn ac_017__a() {}\n", encoding="utf-8")
    (repo / "tests" / "two.rs").write_text("// @AC-018\nfn ac_018__b() {}\n", encoding="utf-8")
    (repo / "src" / "lib.rs").write_text("// @AC-017:unit ac_017__unit__\n", encoding="utf-8")
    tasks = (_task("P-2", ("AC-017", "AC-018"), ()),)
    assert check_story_tests(repo, _spec(tasks), DONE, ["tests/two.rs"]) == []
    sliced = (_task("P-2", ("AC-017", "AC-018"), (TestId("AC-017", "unit"),)),)
    assert check_story_tests(repo, _spec(sliced), DONE, ["tests/two.rs"]) == [
        no_tag("@AC-017:unit"),
        "@AC-017:unit: no test name contains 'ac_017__unit__' (decision 0033)",
    ]
    assert check_story_tests(repo, _spec(tasks), DONE, []) == ["the session changed no test file"]


def test_the_pack_must_hold_exactly_one_test_plan(tmp_path: Path) -> None:
    pack = tmp_path / "pack"
    (pack / "build-input").mkdir(parents=True)
    with pytest.raises(TestWriterError, match="found none"):
        find_test_plan(pack)
    (pack / "build-input" / "05-test-plan.md").write_text("# Plan\n", encoding="utf-8")
    assert find_test_plan(pack).name == "05-test-plan.md"
    (pack / "build-input" / "12-test-plan.md").write_text("# Plan\n", encoding="utf-8")
    with pytest.raises(TestWriterError, match=r"05-test-plan\.md, 12-test-plan\.md"):
        find_test_plan(pack)


def test_story_spec_from_the_plan(index: SpecIndex, config: FactoryConfig) -> None:
    from factory.jira.plan_loader import load_plan_from_recording

    plan: JiraPlan = load_plan_from_recording(config.jira)
    spec = StoryTestSpec.from_plan(plan, STORY, index)
    assert spec.ac_ids == ("AC-001", "AC-002", "AC-003", "AC-004")
    assert spec.br_ids == ("BR-01", "BR-02", "BR-03")
    assert [str(t) for t in spec.required] == ["@AC-001", "@AC-002", "@AC-003", "@AC-004"]
    with pytest.raises(TestWriterError, match="no story SMOKE-9"):
        StoryTestSpec.from_plan(plan, "SMOKE-9", index)


def test_a_round_that_fails_its_checks_is_formatted_before_its_commit(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FT-01 run 8: TLDR-18's round 2 failed its tag checks, was committed unformatted, and
    a later round kept its files, so they were locked and merged unformatted (0127)."""
    from factory.agents.test_writer import TESTS_FORMATTED_EVENT
    from factory.rpi.test_runner import ContainerCommand, ContainerOutput

    scripts: list[str] = []

    class Fake:
        def __init__(self, **_kw: Any) -> None:
            pass

        def run(self, command: ContainerCommand) -> ContainerOutput:
            scripts.append(command.script)
            return ContainerOutput(0, "")

    monkeypatch.setattr("factory.checks.formatting.DockerExecutor", Fake)
    assert config.test_runner is not None
    runner = config.test_runner.model_copy(update={"format_tests": "fmt {files}"})
    config = config.model_copy(update={"test_runner": runner})
    source = source_with_tests({k: v for k, v in TESTS.items() if k != "AC-004"})
    state = imported(config, session_factory, index, run_id)
    writer = Writer({(STORY, Role.TEST_WRITER, 1): wrote({TEST_FILE: source})})
    writer.node(config, session_factory, index)(state)

    result = read_story_tests(config, run_id, STORY)
    assert result is not None and result.status == "failed" and result.commit is not None
    assert scripts == [f"fmt {TEST_FILE}"]
    assert TESTS_FORMATTED_EVENT in writer.kinds()
