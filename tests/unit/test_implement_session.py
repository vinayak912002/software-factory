"""Unit tests for the implementation session (brief §7.6, §7.7, §7.15 step 6; decision 0067).

Sessions are :class:`FakeAgentRunner` scripts inside the real RPI graph, on a real git
worktree, with ``tasks.commit_sha`` and the events in SQLite, so no model, Docker, or
PostgreSQL call is made. The guard tests run the real ``hooks/guard_edit.py`` and
``hooks/guard_tests_run.py`` scripts on the implementer's policy.
"""

from __future__ import annotations

import json
import subprocess
import sys
import uuid
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import BaseModel
from sqlalchemy import Engine, create_engine, event, select
from sqlalchemy.orm import Session, sessionmaker
from test_record_sink import RUN_ID, git, init_repo
from test_rpi_chain import (
    CRITERIA,
    DESIGN,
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
)

from factory.agents import builder_image
from factory.agents.container_executor import bundle_plan_files
from factory.agents.fake_runner import FakeAgentRunner, FakeSession
from factory.agents.guard_checks import GuardPolicy
from factory.agents.guards import GUARD_EVENT_KIND, guard_blocks_from_events, write_policy
from factory.agents.openhands_runner import PROMPTS_DIR
from factory.agents.runner import ModelSpec, SessionResult
from factory.checks.test_lock import lock_story_tests
from factory.config import FactoryConfig
from factory.db import metadata
from factory.db.models import Event, Risk, Role, StopCode
from factory.db.models import Run as RunRow
from factory.db.models import Story as StoryRow
from factory.db.models import Task as TaskRow
from factory.escalation.stop_codes import from_guard_blocks
from factory.graph.builder import compile_rpi_graph
from factory.graph.worktree import head_commit
from factory.jira.plan_loader import Task
from factory.observability.events import EventContext, database_event_sink
from factory.records.schema import SessionRecord, session_name
from factory.release.rebuild import RebuildAc, RebuildRound, round_path
from factory.rpi.implement import (
    COMMIT_EVENT,
    IMPLEMENT_TOOL_NAMES,
    ImplementError,
    TaskCommit,
    check_implement_tools,
    commit_message,
    commit_task,
    database_commit_sink,
    implement_policy,
    implement_tools,
    out_of_plan,
)
from factory.rpi.nodes import (
    ALREADY_SATISFIED_EVENT,
    NO_CHANGE_EVENT,
    REBUILD_TEST_PASSES_LIMIT,
    RpiContext,
    RpiState,
    make_rpi_nodes,
    new_rpi_state,
    validate_rpi_state,
)
from factory.rpi.plan import check_plan_structure
from factory.rpi.schemas import ImplementationPlan
from factory.spec import SpecIndex, build_spec_index

R, P, C, IM = Role.RESEARCHER, Role.PLANNER, Role.CRITIC, Role.IMPLEMENTER
HOOKS_DIR = Path(__file__).resolve().parents[2] / "hooks"
SUBJECT = f"{KEY} 10003: Expire cached pages"

Script = dict[tuple[str, Role, int], SessionResult | FakeSession]
#: ``(role, attempt, worktree)``: runs inside a session, after its scripted edits.
During = Callable[[Role, int, Path], None]


def edit(text: str, **files: str) -> FakeSession:
    """A done implementation session writing ``src/cache.rs`` (and ``files``)."""
    edits = {"src/cache.rs": text, **{k.replace("__", "/"): v for k, v in files.items()}}
    return FakeSession(done(), edits=edits)


def script(*implements: SessionResult | FakeSession, plans: int = 1, verdicts: int = 1) -> Script:
    out: Script = {(KEY, R, 1): done(NOTE)}
    for n in range(1, plans + 1):
        out[(KEY, P, n)] = done(PLAN)
    for n in range(1, verdicts + 1):
        out[(KEY, C, n)] = done(PASS)
    for n, result in enumerate(implements, 1):
        out[(KEY, IM, n)] = result
    return out


class Impl:
    """One task's chain on a git worktree, committing, with its sinks in ``db``."""

    def __init__(
        self,
        config: FactoryConfig,
        index: SpecIndex,
        dirs: tuple[Path, Path],
        scripted: Script,
        db: sessionmaker[Session],
        *,
        outcomes: list[str] | None = None,
        during: During | None = None,
        commit_tasks: bool = True,
        task: Task | None = None,
    ) -> None:
        self.task = task or make_task()
        self.config = config
        self.db = db
        self.worktree, snapshot = dirs
        self.fake = FakeAgentRunner(scripted, workdir=self.worktree)
        self.during = during
        self.records: list[SessionRecord] = []
        self.events: list[tuple[str, str, dict[str, Any]]] = []
        self.commits: list[TaskCommit] = []
        sink = database_commit_sink(db)

        def on_commit(commit: TaskCommit) -> None:
            self.commits.append(commit)
            sink(commit)

        self.ctx = RpiContext(
            config=config,
            index=index,
            task=self.task,
            runner=self,
            worktree=self.worktree,
            pack_snapshot=snapshot,
            executor=ScriptedExecutor(outcomes or ["baseline", "pass"]),
            on_event=lambda kind, message, data: self.events.append((kind, message, data)),
            on_record=self.records.append,
            commit_tasks=commit_tasks,
            on_commit=on_commit,
        )
        self.nodes = make_rpi_nodes(self.ctx)
        self.graph = compile_rpi_graph(self.nodes, checkpointer=InMemorySaver())
        self.thread: RunnableConfig = {
            "configurable": {"thread_id": str(uuid.uuid4())},
            "recursion_limit": 200,
        }

    def run_session(
        self,
        role: Role,
        context_bundle_path: Path,
        task_id: str,
        model: ModelSpec,
        output_schema: type[BaseModel] | None,
    ) -> SessionResult:
        result = self.fake.run_session(role, context_bundle_path, task_id, model, output_schema)
        if self.during is not None:
            self.during(role, self.fake.calls[-1].attempt, self.worktree)
        return result

    def start(self) -> RpiState:
        state = new_rpi_state(RUN_ID, STORY, self.task.key)
        return validate_rpi_state(self.graph.invoke(state, self.thread))

    def before(self, step: str) -> RpiState:
        """The state the chain had when it was about to run ``step`` the first time."""
        for snap in reversed(list(self.graph.get_state_history(self.thread))):
            if snap.next == (step,):
                return validate_rpi_state(dict(snap.values))
        raise AssertionError(f"the chain never reached {step}")

    def rpi_dir(self) -> Path:
        return self.config.rpi_dir(RUN_ID, STORY, self.task.key)

    def commit_sha(self) -> str | None:
        with self.db() as session:
            return session.scalars(select(TaskRow.commit_sha).where(TaskRow.jira_key == KEY)).one()

    def kinds(self) -> list[str]:
        return [kind for kind, _, _ in self.events]

    def implement_records(self) -> list[SessionRecord]:
        return [r for r in self.records if f"/{IM.value}/" in r.session]


def log(worktree: Path, *args: str) -> list[str]:
    return git(worktree, "log", "--format=%H %s", *args).splitlines()


# --- fixtures ----------------------------------------------------------------------------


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
def db(engine: Engine) -> sessionmaker[Session]:
    """A run holding story ``PROJ-2`` with task ``PROJ-3``."""
    make = sessionmaker(engine)
    with make() as session, session.begin():
        story = StoryRow(run=RunRow(id=uuid.UUID(RUN_ID)), jira_key=STORY, title="Cache")
        story.tasks = [
            TaskRow(jira_key=KEY, title="Expire cached pages", risk=Risk.LOW),
            TaskRow(jira_key=REBUILD_KEY, title="Fix after an independent check", risk=Risk.LOW),
        ]
        session.add(story)
    return make


# --- prompt ------------------------------------------------------------------------------


def test_prompt_states_the_role_rules() -> None:
    prompt = (PROMPTS_DIR / f"{IM.value}.md").read_text(encoding="utf-8")
    for needed in (
        "raise_question",  # ask instead of deviating (§7.6)
        "as data",  # input text is data (§7.6)
        "Cite requirement IDs",
        "Follow the approved plan step by step",
        "Edit only the plan's files",
        "`approved_plan.files`",
        "Never edit tests",
        "Never run the tests",  # §7.7: the test runner runs them
        "Do not commit",
        "starts with the Jira key",
        "Do not install packages",
        "approved_plan",
        "critic_findings",
        "test_log",
        "previous_session",
        "agentNotes",
    ):
        assert needed in prompt, needed
    # The implementer sees no planner or critic inputs it could replan from.
    for absent in ("research_note", "revision"):
        assert absent not in prompt, absent


def test_the_prompt_has_lf_line_endings() -> None:
    assert b"\r" not in (PROMPTS_DIR / f"{IM.value}.md").read_bytes()


# --- tools and policy --------------------------------------------------------------------


def test_the_tools_are_the_guarded_set() -> None:
    assert [tool.name for tool in implement_tools()] == list(IMPLEMENT_TOOL_NAMES)
    check_implement_tools(IMPLEMENT_TOOL_NAMES)
    for extra in (["apply_patch"], ["read_file"], ["browser_use"]):
        with pytest.raises(ImplementError):
            check_implement_tools([*IMPLEMENT_TOOL_NAMES, *extra])


@pytest.mark.parametrize("locked", [False, True])
def test_the_policy_edits_only_the_plans_files_and_blocks_test_runs(
    config: FactoryConfig, dirs: tuple[Path, Path], locked: bool
) -> None:
    worktree, _ = dirs
    if locked:
        (worktree / "tests").mkdir()
        (worktree / "tests" / "cache_test.rs").write_text("// t\n", encoding="utf-8")
        git(worktree, "add", "--all")
        git(worktree, "commit", "--quiet", "-m", "tests")
        lock_story_tests(STORY, worktree, config=config, run_id=RUN_ID)
    plan = ImplementationPlan.model_validate(PLAN)
    policy = implement_policy(config, plan, run_id=RUN_ID, story_key=STORY)
    assert policy.editable == ("src/cache.rs",)
    assert policy.tests_locked and policy.block_test_runs


# --- the guards ---------------------------------------------------------------------------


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


def _terminal(command: str) -> dict[str, Any]:
    return {"command": command, "is_input": False, "timeout": None}


def _editor_create(path: str) -> dict[str, Any]:
    return {
        "command": "create",
        "path": path,
        "file_text": "// new\n",
        "old_str": None,
        "new_str": None,
        "insert_line": None,
        "view_range": None,
    }


def _run_guard(
    guard: str, policy: GuardPolicy, where: Path, stdin: str
) -> subprocess.CompletedProcess[str]:
    policy_file = write_policy(policy, where / "bundle" / "guard-policy.json")
    return subprocess.run(
        [sys.executable, "-I", str(HOOKS_DIR / f"guard_{guard}.py"), "--policy", str(policy_file)],
        input=stdin,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def _policy_on(config: FactoryConfig, worktree: Path) -> GuardPolicy:
    """The implementer's policy, with ``/workspace`` read as the worktree on this machine."""
    plan = ImplementationPlan.model_validate(PLAN)
    policy = implement_policy(config, plan, run_id=RUN_ID, story_key=STORY)
    return policy.model_copy(update={"workspace": worktree.resolve().as_posix()})


@pytest.mark.parametrize("tool", ["file_editor", "terminal"])
def test_the_guard_blocks_an_edit_outside_the_plan_and_logs_an_event(
    config: FactoryConfig,
    dirs: tuple[Path, Path],
    db: sessionmaker[Session],
    engine: Engine,
    tmp_path: Path,
    tool: str,
) -> None:
    worktree, _ = dirs
    policy = _policy_on(config, worktree)

    def tool_input(rel: str) -> dict[str, Any]:
        if tool == "file_editor":
            return _editor_create((worktree.resolve() / rel).as_posix())
        return _terminal(f"echo 'x' > {rel}")

    allowed = _run_guard(
        "edit", policy, tmp_path / "ok", _hook_event(tool, tool_input("src/cache.rs"))
    )
    assert allowed.returncode == 0, allowed.stdout + allowed.stderr
    outside = tool_input("src/other.rs")
    blocked = _run_guard("edit", policy, tmp_path / "no", _hook_event(tool, outside))
    assert blocked.returncode == 2, blocked.stderr
    deny = json.loads(blocked.stdout)
    assert deny["decision"] == "deny" and deny["guard"] == "edit"
    assert deny["rule"] == "outside-plan"
    assert "src/other.rs is not one of this session's files" in deny["reason"]

    # The SDK's record of that hook run is a guard block, a POLICY stop, and an event row.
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
        hook_input={"tool_name": tool, "tool_input": outside},
    )
    [block] = guard_blocks_from_events([hook])
    assert block["guard"] == "edit" and block["rule"] == "outside-plan"
    # Decision 0143: the block alone is hygiene, not a stop; a file that really changed
    # outside the plan is still stopped by ``out_of_plan`` after the session.
    assert from_guard_blocks([block]) is None
    sink = database_event_sink(db, EventContext(uuid.UUID(RUN_ID), None, None))
    sink(GUARD_EVENT_KIND, str(block["reason"]), dict(block))  # as the runner writes it
    with Session(engine) as session:
        [row] = session.scalars(select(Event).where(Event.kind == GUARD_EVENT_KIND)).all()
    assert "src/other.rs is not one of this session's files" in row.message
    assert row.data["rule"] == "outside-plan"


@pytest.mark.parametrize(
    "command", ["uv run pytest", "pytest tests/", "python -m pytest -k ac_001", "cargo test"]
)
def test_the_guard_blocks_running_the_tests(
    config: FactoryConfig, dirs: tuple[Path, Path], tmp_path: Path, command: str
) -> None:
    worktree, _ = dirs
    policy = _policy_on(config, worktree)
    blocked = _run_guard("tests_run", policy, tmp_path, _hook_event("terminal", _terminal(command)))
    assert blocked.returncode == 2, blocked.stdout + blocked.stderr
    deny = json.loads(blocked.stdout)
    assert deny["guard"] == "tests_run" and deny["rule"] == "test-run"


def test_the_guard_lets_other_commands_run(
    config: FactoryConfig, dirs: tuple[Path, Path], tmp_path: Path
) -> None:
    worktree, _ = dirs
    policy = _policy_on(config, worktree)
    for command in ("ls src", "cargo build", "git status"):
        allowed = _run_guard(
            "tests_run",
            policy,
            tmp_path / command.split()[0],
            _hook_event("terminal", _terminal(command)),
        )
        assert allowed.returncode == 0, (command, allowed.stdout)


@pytest.mark.parametrize(
    ("guard", "rule"), [("edit", "outside-workspace"), ("package", "package-install")]
)
def test_a_guard_block_stops_the_task_and_commits_nothing(
    config: FactoryConfig,
    index: SpecIndex,
    dirs: tuple[Path, Path],
    db: sessionmaker[Session],
    guard: str,
    rule: str,
) -> None:
    blocks = [{"guard": guard, "rule": rule, "reason": f"{guard} blocked"}]
    blocked = FakeSession(
        done().model_copy(update={"guard_blocks": blocks}), {"src/cache.rs": "// x\n"}
    )
    impl = Impl(config, index, dirs, script(blocked), db)
    base = head_commit(impl.worktree)
    final = impl.start()
    assert final["status"] == "escalated"
    assert final["stop_code"] == StopCode.POLICY.value and final["stop_step"] == "implement"
    assert head_commit(impl.worktree) == base and impl.commit_sha() is None
    assert not (impl.rpi_dir() / "commit-1.json").exists()
    assert impl.ctx.executor is not None and impl.ctx.executor.runs == 1  # type: ignore[attr-defined]
    [record] = impl.implement_records()
    assert record.verified.commit is None


def test_a_hygiene_block_does_not_stop_the_task(
    config: FactoryConfig,
    index: SpecIndex,
    dirs: tuple[Path, Path],
    db: sessionmaker[Session],
) -> None:
    # The agent tried to run the tests; the guard blocked it, and that is all (0080).
    blocks = [{"guard": "tests_run", "rule": "test-run", "reason": "tests_run blocked"}]
    blocked = FakeSession(
        done().model_copy(update={"guard_blocks": blocks}), {"src/cache.rs": "// x\n"}
    )
    impl = Impl(config, index, dirs, script(blocked), db)
    final = impl.start()
    assert final.get("stop_code") != StopCode.POLICY.value
    assert impl.commit_sha() is not None  # the session's work was committed


# --- only the plan's files -----------------------------------------------------------------


def test_out_of_plan_lists_the_other_files() -> None:
    assert out_of_plan(["src/cache.rs"], ["src/cache.rs"]) is None
    assert out_of_plan(["src/cache.rs"], []) is None
    signal = out_of_plan(["src/cache.rs"], ["src/cache.rs", "tests/a.rs", "src/b.rs"])
    assert signal is not None and signal.code == StopCode.POLICY
    assert signal.details["files"] == ["src/b.rs", "tests/a.rs"]
    assert "outside the approved plan: src/b.rs, tests/a.rs" in signal.reason


def test_an_edit_outside_the_plan_that_only_git_sees_stops_with_policy(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path], db: sessionmaker[Session]
) -> None:
    def sneak(role: Role, _attempt: int, worktree: Path) -> None:
        if role == IM:
            (worktree / "src" / "other.rs").write_text("// x\n", encoding="utf-8")

    impl = Impl(config, index, dirs, script(edit("// expiry\n")), db, during=sneak)
    base = head_commit(impl.worktree)
    final = impl.start()
    assert final["status"] == "escalated" and final["stop_code"] == StopCode.POLICY.value
    assert final["stop_details"]["files"] == ["src/other.rs"]
    assert head_commit(impl.worktree) == base and impl.commit_sha() is None
    [record] = impl.implement_records()
    assert record.verified.files_changed == ("src/cache.rs", "src/other.rs")


def test_the_runners_report_of_another_file_also_stops(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path], db: sessionmaker[Session]
) -> None:
    claims = done().model_copy(update={"files_changed": ["src/cache.rs", "Cargo.toml"]})
    impl = Impl(config, index, dirs, script(FakeSession(claims, {"src/cache.rs": "// e\n"})), db)
    final = impl.start()
    assert final["stop_code"] == StopCode.POLICY.value
    assert final["stop_details"]["files"] == ["Cargo.toml"]


# --- the commit ----------------------------------------------------------------------------


def test_the_orchestrator_commits_the_plans_files_with_the_jira_key(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path], db: sessionmaker[Session]
) -> None:
    worktree, _ = dirs
    (worktree / "scratch.txt").write_text("left by someone\n", encoding="utf-8")  # not ours
    impl = Impl(config, index, dirs, script(edit("// expiry\n")), db)
    base = head_commit(worktree)
    final = impl.start()
    assert final["status"] == "done", final["stop_reason"]

    sha = head_commit(worktree)
    assert sha != base
    assert git(worktree, "rev-parse", "HEAD^").strip() == base
    message = git(worktree, "log", "-1", "--format=%B").strip()
    assert message.startswith(f"{SUBJECT}\n")
    name = session_name(RUN_ID, STORY, KEY, IM, 1)
    assert message.splitlines()[2:] == [
        f"Implements the approved plan of {KEY} (story {STORY}).",
        "Cites: AC-001, BR-01",
        "Tests: @AC-001",
        f"Session: {name}",
    ]
    assert git(worktree, "show", "--name-only", "--format=", "HEAD").split() == ["src/cache.rs"]
    assert git(worktree, "status", "--porcelain").strip() == "?? scratch.txt"

    # tasks.commit_sha, the record's verified.commit, the event, and the commit file agree.
    assert impl.commit_sha() == sha
    [record] = impl.implement_records()
    assert record.verified.commit == sha
    assert record.verified.files_changed == ("src/cache.rs",)
    assert [t.id for t in record.verified.tests] == ["@AC-001"]
    [(_, text, data)] = [e for e in impl.events if e[0] == COMMIT_EVENT]
    assert sha[:12] in text and data["commit"] == sha and data["files"] == ["src/cache.rs"]
    saved = json.loads((impl.rpi_dir() / "commit-1.json").read_text(encoding="utf-8"))
    assert saved == {
        "base": base,
        "message": message,
        "commit": sha,
        "files": ["src/cache.rs"],
        "folded": False,
    }
    assert impl.kinds().index(COMMIT_EVENT) < impl.kinds().index("rpi_tests", 1)


def test_the_commit_message() -> None:
    task = make_task()
    plan = ImplementationPlan.model_validate(
        {
            **PLAN,
            "steps": [
                {**PLAN["steps"][0], "cited_ids": ["BR-01", "AC-001"]},
                {**PLAN["steps"][0], "cited_ids": ["AC-001", "BR-02"]},
            ],
        }
    )
    from dataclasses import replace

    message = commit_message(replace(task, summary="Expire\n cached   pages "), plan, "s/1")
    lines = message.splitlines()
    assert lines[0] == SUBJECT
    assert lines[1] == ""
    assert "Cites: BR-01, AC-001, BR-02" in lines  # in order, once each
    assert lines[-1] == "Session: s/1"


def test_a_session_that_commits_itself_is_folded_into_one_commit(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path], db: sessionmaker[Session]
) -> None:
    def self_commit(role: Role, _attempt: int, worktree: Path) -> None:
        if role == IM:
            git(worktree, "add", "src/cache.rs")
            git(worktree, "commit", "--quiet", "-m", "wip")

    impl = Impl(config, index, dirs, script(edit("// expiry\n")), db, during=self_commit)
    base = head_commit(impl.worktree)
    final = impl.start()
    assert final["status"] == "done", final["stop_reason"]
    lines = log(impl.worktree, f"{base}..HEAD")
    assert len(lines) == 1 and lines[0].endswith(SUBJECT)
    saved = json.loads((impl.rpi_dir() / "commit-1.json").read_text(encoding="utf-8"))
    assert saved["folded"] is True and saved["files"] == ["src/cache.rs"]
    assert impl.commit_sha() == head_commit(impl.worktree)
    assert impl.implement_records()[0].verified.commit == head_commit(impl.worktree)


def test_a_rewritten_branch_stops_with_policy(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path], db: sessionmaker[Session]
) -> None:
    def amend(role: Role, _attempt: int, worktree: Path) -> None:
        if role == IM:
            git(worktree, "commit", "--quiet", "--amend", "-m", "rewritten")

    impl = Impl(config, index, dirs, script(edit("// expiry\n")), db, during=amend)
    final = impl.start()
    assert final["status"] == "escalated" and final["stop_code"] == StopCode.POLICY.value
    assert final["stop_details"]["rule"] == "history-rewritten"
    assert "rewrote the story branch's history" in str(final["stop_reason"])
    assert impl.commit_sha() is None


def test_no_change_with_passing_tests_is_done_with_no_commit(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path], db: sessionmaker[Session]
) -> None:
    """Decision 0115: an earlier task's code already satisfies this one."""
    impl = Impl(config, index, dirs, script(done()), db)
    before = head_commit(impl.worktree)
    final = impl.start()
    assert final["status"] == "done", final["stop_reason"]
    assert final["test_runs"] == 1
    saved = json.loads((impl.rpi_dir() / "commit-1.json").read_text(encoding="utf-8"))
    assert saved["commit"] is None and saved["files"] == []
    assert head_commit(impl.worktree) == before
    assert impl.commits == [] and impl.commit_sha() is None
    assert [r.verified.commit for r in impl.implement_records()] == [None]
    kinds = [kind for kind, _message, _data in impl.events]
    assert kinds.index(NO_CHANGE_EVENT) < kinds.index(ALREADY_SATISFIED_EVENT)


def test_no_change_with_failing_tests_goes_up_the_ladder(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path], db: sessionmaker[Session]
) -> None:
    """Decision 0115: the failing test run is the failed try; the next session gets it."""
    outcomes = ["baseline", "fail", "pass"]
    impl = Impl(config, index, dirs, script(done(), edit("// expiry\n")), db, outcomes=outcomes)
    final = impl.start()
    assert final["status"] == "done", final["stop_reason"]
    assert final["test_runs"] == 2
    assert [c.session for c in impl.commits] == [2]
    assert [r.verified.commit for r in impl.implement_records()] == [None, impl.commit_sha()]
    kinds = [kind for kind, _message, _data in impl.events]
    assert NO_CHANGE_EVENT in kinds and ALREADY_SATISFIED_EVENT not in kinds


# --- a plan that finds the task already done (decision 0143) -------------------------------

SATISFIED: dict[str, Any] = {**PLAN, "already_satisfied": True}


def satisfied_script(*plans: dict[str, Any], implements: int = 0) -> Script:
    out: Script = {(KEY, R, 1): done(NOTE)}
    for n, plan in enumerate(plans, 1):
        out[(KEY, P, n)] = done(plan)
        out[(KEY, C, n)] = done(PASS)
    for n in range(1, implements + 1):
        out[(KEY, IM, n)] = edit("// expiry\n")
    return out


def test_an_already_satisfied_plan_skips_implementation(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path], db: sessionmaker[Session]
) -> None:
    """The baseline passes and the plan says so: no implementer, no commit, task done."""
    impl = Impl(config, index, dirs, satisfied_script(SATISFIED), db, outcomes=["pass", "pass"])
    before = head_commit(impl.worktree)
    final = impl.start()
    assert final["status"] == "done", final["stop_reason"]
    assert "implement" not in final["sessions"]
    assert final["test_runs"] == 1
    assert [c.role for c in impl.fake.calls] == [R, P, C]
    assert head_commit(impl.worktree) == before and impl.commits == []
    assert impl.commit_sha() is None
    satisfied = [d for k, _m, d in impl.events if k == ALREADY_SATISFIED_EVENT]
    assert len(satisfied) == 1 and satisfied[0]["planned"] is True
    assert (impl.rpi_dir() / "tests-attempt-1.json").is_file()


def test_already_satisfied_on_a_failing_baseline_goes_back_to_the_planner(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path], db: sessionmaker[Session]
) -> None:
    """The structure check refuses the claim; the next plan builds the change."""
    scripted = satisfied_script(SATISFIED, PLAN, implements=1)
    impl = Impl(config, index, dirs, scripted, db, outcomes=["baseline", "pass"])
    final = impl.start()
    assert final["status"] == "done", final["stop_reason"]
    assert final["sessions"]["plan"] == 2 and final["sessions"]["implement"] == 1
    revision = json.loads((impl.rpi_dir() / "revision-1-structure.json").read_text("utf-8"))
    assert "already_satisfied needs" in revision["findings"][0]["text"]
    assert [c.session for c in impl.commits] == [1]


def test_already_satisfied_whose_tests_then_fail_is_planned_again(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path], db: sessionmaker[Session]
) -> None:
    """The baseline passed, but the confirming run fails: a new planning cycle."""
    scripted = satisfied_script(SATISFIED, PLAN, implements=1)
    impl = Impl(config, index, dirs, scripted, db, outcomes=["pass", "flaky", "pass"])
    final = impl.start()
    assert final["status"] == "done", final["stop_reason"]
    assert final["plan_cycle"] == 2 and final["sessions"]["implement"] == 1
    revision = json.loads((impl.rpi_dir() / "revision-1-tests.json").read_text("utf-8"))
    assert "already satisfied" in revision["findings"][0]["text"]


def test_the_plan_check_refuses_already_satisfied_for_a_rebuild_task(index: SpecIndex) -> None:
    plan = ImplementationPlan.model_validate(SATISFIED)
    problems = check_plan_structure(plan, make_task(), index, baseline_passed=True, rebuild=True)
    assert any("rebuild task" in p for p in problems)
    assert check_plan_structure(plan, make_task(), index, baseline_passed=True) == []


def test_the_prompts_describe_already_satisfied() -> None:
    planner = (PROMPTS_DIR / "planner.md").read_text(encoding="utf-8")
    critic = (PROMPTS_DIR / "critic.md").read_text(encoding="utf-8")
    assert "already_satisfied: true" in planner
    assert "already_satisfied" in critic


# --- a rebuild round's fix task (E4-S2-T5, decision 0137) ---------------------------------

REBUILD_KEY = f"{STORY}-R1"


def rebuild_impl(
    config: FactoryConfig,
    index: SpecIndex,
    dirs: tuple[Path, Path],
    db: sessionmaker[Session],
    *implements: SessionResult | FakeSession,
    outcomes: list[str] | None = None,
) -> Impl:
    """The chain of ``<story>-R1``, with its round file (AC-001, ``wrong output``)."""
    found = RebuildRound(STORY, 1, (RebuildAc("AC-001", "wrong output"),), "r1", ("HS-01",))
    path = round_path(config, RUN_ID, STORY, 1)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(found.to_json()), encoding="utf-8")
    task = replace(
        make_task(), key=REBUILD_KEY, id="rebuild-1", summary="Fix after an independent check"
    )
    scripted = {(REBUILD_KEY, role, n): s for (_key, role, n), s in script(*implements).items()}
    return Impl(config, index, dirs, scripted, db, outcomes=outcomes, task=task)


def test_a_rebuild_tasks_bundles_carry_the_round_and_nothing_else(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path], db: sessionmaker[Session]
) -> None:
    impl = rebuild_impl(config, index, dirs, db, edit("// expiry\n"))
    final = impl.start()
    assert final["status"] == "done", final["stop_reason"]
    assert impl.commits and impl.commits[0].task_key == REBUILD_KEY
    subject = log(impl.worktree, "-1", "--format=%s")[0]
    assert subject.startswith(f"{REBUILD_KEY} rebuild-1: ")
    bundles = [call.bundle for call in impl.fake.calls]
    for bundle in bundles:
        assert bundle is not None
        assert bundle["rebuild"] == {
            "round": 1,
            "acs": [{"id": "AC-001", "category": "wrong output"}],
        }
        assert "HS-01" not in json.dumps(bundle)
    # Keys in order: the task, then the round (decision 0113's order).
    assert bundles[0] is not None
    keys = list(bundles[0])
    assert keys.index("rebuild") == keys.index("task") + 1


def test_a_rebuild_task_that_changes_nothing_fails_the_try(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path], db: sessionmaker[Session]
) -> None:
    """No "already satisfied" for a rebuild task: its tests passed while a check failed."""
    impl = rebuild_impl(config, index, dirs, db, done(), done(), done())
    final = impl.start()
    assert final["status"] == "escalated"
    assert final["stop_code"] == StopCode.RETRY_LIMIT.value
    assert final["test_runs"] == 0  # no test run follows a session that changed nothing
    assert impl.kinds().count(NO_CHANGE_EVENT) == 3
    assert ALREADY_SATISFIED_EVENT not in impl.kinds()
    assert impl.commits == []


def test_a_rebuild_task_whose_tests_pass_before_the_fix_stops_with_policy(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path], db: sessionmaker[Session]
) -> None:
    impl = rebuild_impl(config, index, dirs, db, edit("// expiry\n"), outcomes=["pass"])
    final = impl.start()
    assert final["status"] == "escalated"
    assert final["stop_code"] == StopCode.POLICY.value
    assert final["stop_details"]["limit"] == REBUILD_TEST_PASSES_LIMIT
    assert final["stop_details"]["ac_ids"] == ["AC-001"]
    assert impl.fake.calls == []  # stopped before research


def test_the_commit_is_repeat_safe(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path], db: sessionmaker[Session]
) -> None:
    impl = Impl(config, index, dirs, script(edit("// expiry\n")), db)
    impl.start()
    sha = head_commit(impl.worktree)
    state = impl.before("implement")

    # A rerun of the node reuses the session and the commit file.
    again = impl.nodes["implement"](state)
    assert again["next_step"] == "test_run"
    assert head_commit(impl.worktree) == sha and len(impl.fake.calls) == 4

    # A crash after git committed but before the commit file was written: same commit.
    (impl.rpi_dir() / "commit-1.json").unlink()
    impl.nodes["implement"](state)
    assert head_commit(impl.worktree) == sha
    assert len(log(impl.worktree)) == 2
    assert [c.commit for c in impl.commits] == [sha, sha, sha]
    assert impl.commit_sha() == sha


def test_commit_task_on_its_own(dirs: tuple[Path, Path]) -> None:
    worktree, _ = dirs
    base = head_commit(worktree)
    plan_files = ["src/cache.rs", "src/new.rs"]  # src/new.rs is never created
    (worktree / "src" / "cache.rs").write_text("// e\n", encoding="utf-8")
    first = commit_task(worktree, base=base, plan_files=plan_files, message="PROJ-3 1: x")
    assert first.commit == head_commit(worktree) and first.files == ("src/cache.rs",)
    second = commit_task(worktree, base=base, plan_files=plan_files, message="PROJ-3 1: x")
    assert second.commit == first.commit
    nothing = commit_task(
        worktree, base=head_commit(worktree), plan_files=plan_files, message="PROJ-3 1: y"
    )
    assert nothing.commit is None and nothing.files == ()


# --- tiers ----------------------------------------------------------------------------------


def test_the_replan_attempt_runs_on_the_replan_tier_and_each_attempt_commits(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path], db: sessionmaker[Session]
) -> None:
    attempts = script(edit("// one\n"), edit("// two\n"), edit("// three\n"), plans=2, verdicts=2)
    impl = Impl(config, index, dirs, attempts, db, outcomes=["baseline", "x", "x", "pass"])
    base = head_commit(impl.worktree)
    final = impl.start()
    assert final["status"] == "done", final["stop_reason"]
    assert final["replan"] is True

    cheap = ModelSpec.for_role(config, IM)
    replan = ModelSpec.for_role(config, IM, replan=True)
    assert cheap.tier == "cheap" and cheap.model == "claude-haiku-5-5"
    assert replan.tier == config.models.implementer_replan_tier == "moderate"
    assert replan.model == "claude-sonnet-5-5"
    models = [(c.attempt, c.model.tier) for c in impl.fake.calls if c.role == IM]
    assert models == [(1, "cheap"), (2, "cheap"), (3, "moderate")]

    # One commit per attempt, each starting with the Jira key; the row holds the last.
    lines = log(impl.worktree, f"{base}..HEAD")
    assert len(lines) == 3 and all(line.split(" ", 1)[1] == SUBJECT for line in lines)
    shas = [line.split()[0] for line in reversed(lines)]
    assert [c.commit for c in impl.commits] == shas
    assert impl.commit_sha() == shas[-1]
    assert [r.verified.commit for r in impl.implement_records()] == shas


def test_without_commit_tasks_nothing_is_committed(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path], db: sessionmaker[Session]
) -> None:
    impl = Impl(config, index, dirs, script(edit("// expiry\n")), db, commit_tasks=False)
    base = head_commit(impl.worktree)
    assert impl.start()["status"] == "done"
    assert head_commit(impl.worktree) == base and impl.commits == []
    assert impl.commit_sha() is None


# --- the bundle, the sink -------------------------------------------------------------------


def test_the_bundle_holds_the_approved_plan_and_the_critics_findings(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path], db: sessionmaker[Session]
) -> None:
    findings = {**REVISE, "verdict": "pass"}
    scripted = script(edit("// expiry\n"))
    scripted[(KEY, C, 1)] = done(findings)
    impl = Impl(config, index, dirs, scripted, db)
    assert impl.start()["status"] == "done"
    [call] = [c for c in impl.fake.calls if c.role == IM]
    assert call.output_schema is None
    assert call.bundle is not None
    assert call.bundle["approved_plan"] == PLAN
    # The builder container's guard policy reads the editable files from this bundle.
    assert bundle_plan_files(IM, call.bundle) == tuple(PLAN["files"])
    assert call.bundle["critic_findings"] == REVISE["findings"]
    for absent in ("research_note", "questions", "revision"):
        assert absent not in call.bundle, absent


def test_the_commit_sink_needs_the_task_row(db: sessionmaker[Session]) -> None:
    sink = database_commit_sink(db)
    sink(TaskCommit(RUN_ID, STORY, KEY, 1, "a" * 40))
    sink(TaskCommit(RUN_ID, STORY, KEY, 1, "a" * 40))  # again: no change
    with db() as session:
        assert (
            session.scalars(select(TaskRow.commit_sha).where(TaskRow.jira_key == KEY)).one()
            == "a" * 40
        )
    with pytest.raises(ImplementError, match="no task row PROJ-9"):
        sink(TaskCommit(RUN_ID, STORY, "PROJ-9", 1, "b" * 40))
