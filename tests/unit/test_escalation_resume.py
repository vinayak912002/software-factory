"""Record the owner's answer and resume the task from its checkpoint (E2-S5-T1; decision 0057).

``record_answer`` runs on SQLite rows and a real git worktree of a local app repository.
The chain tests run a smoke-pack task through the real RPI chain on an in-memory
checkpointer: it fails its tests three times (or raises a question), escalates, and is
resumed with the owner's answer.
"""

from __future__ import annotations

import json
import subprocess
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import yaml
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import Engine, create_engine, event, func, select
from sqlalchemy.orm import Session, sessionmaker

from factory.agents.fake_runner import FakeAgentRunner, FakeSession
from factory.agents.runner import ModelSpec, SessionResult
from factory.checks.fingerprints import attempt_count, record_attempt, reset_attempts
from factory.config import FactoryConfig, load_config
from factory.db import metadata
from factory.db.models import (
    Attempt,
    Decision,
    Escalation,
    EscalationKind,
    EscalationStatus,
    Risk,
    Role,
    SessionStatus,
    StopCode,
    StoryStatus,
    TaskStatus,
)
from factory.db.models import Run as RunRow
from factory.db.models import Story as StoryRow
from factory.db.models import Task as TaskRow
from factory.escalation.questions import (
    Question,
    QuestionContext,
    import_questions,
    questions_dir,
    write_question_file,
)
from factory.escalation.resume import (
    ANSWER_RECORDED_EVENT,
    TASK_RESUMED_EVENT,
    RecordedAnswers,
    ResumeError,
    database_decision_lookup,
    decision_doc_path,
    record_answer,
    resume_step,
    resume_task,
    resume_update,
    story_decisions,
    task_thread,
)
from factory.escalation.stop_codes import (
    EscalationRequest,
    database_attempt_recorder,
    database_escalation_sink,
    escalation_id,
)
from factory.graph.builder import compile_rpi_graph
from factory.graph.worktree import commit_file, create_worktree, ensure_app_clone, snapshot_pack
from factory.jira.plan_loader import JiraPlan, Task, load_plan_from_recording
from factory.rpi.nodes import (
    INTERRUPTED_EVENT,
    RpiContext,
    RpiState,
    make_rpi_nodes,
    new_rpi_state,
)
from factory.rpi.test_runner import ContainerCommand, ContainerOutput
from factory.spec import build_spec_index
from factory.spec.bundles import BundleBuilder, BundleSpec
from factory.spec.index import SpecLookupError

REPO_ROOT = Path(__file__).resolve().parents[2]
SMOKE = REPO_ROOT / "tests" / "fixtures" / "smoke-pack"
SMOKE_CONFIG = SMOKE / "smoke-factory.yaml"
RUN_ID = "5e0c1a2b-3c4d-4e5f-8a6b-7c8d9e0f1a2b"
RUN_UUID = uuid.UUID(RUN_ID)
STORY = "SMOKE-2"
CONVERT = "SMOKE-3"
AUDIT = "SMOKE-4"
ENV = {
    "LLM_PROXY_URL": "http://localhost:4000",
    "LLM_PROXY_ADMIN_KEY": "admin-key",
    "DATABASE_URL": "postgresql+psycopg://factory:factory@localhost:5432/factory",
}
ANSWER = "Use the BR-01 formula exactly; round to one decimal place."
WHEN = datetime(2026, 11, 16, 15, 0, tzinfo=UTC)
FP = "a" * 64


def done(output: dict[str, Any] | None = None) -> SessionResult:
    return SessionResult(status=SessionStatus.DONE, model="fake-model", structured_output=output)


def git(worktree: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args], cwd=worktree, check=True, capture_output=True, text=True, encoding="utf-8"
    )
    return result.stdout.strip()


# --- fixtures --------------------------------------------------------------------------


@pytest.fixture
def config(tmp_path: Path) -> FactoryConfig:
    """The committed smoke config with a temporary workspace and a local app repo."""
    source = tmp_path / "app-source"
    source.mkdir()
    (source / "pyproject.toml").write_text('[project]\nname = "tempconv"\n', encoding="utf-8")
    for args in (
        ["init", "--quiet", "--initial-branch=main"],
        ["add", "pyproject.toml"],
        ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "init"],
    ):
        subprocess.run(["git", *args], cwd=source, check=True, capture_output=True)
    data = yaml.safe_load(SMOKE_CONFIG.read_text(encoding="utf-8"))
    data["pack_path"] = str(SMOKE)
    data["jira"]["recording_dir"] = str(SMOKE / "jira")
    data["workspace_root"] = str(tmp_path / "ws")
    # No stage 4 here, so no tagged test files: select by name only (decision 0084).
    data["test_runner"]["test_command"] = "PYTHONPATH=src python -m pytest -k {name}"
    data["app_repo"] = str(source)
    path = tmp_path / "factory.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return load_config(path, environ=ENV)


@pytest.fixture
def plan(config: FactoryConfig) -> JiraPlan:
    return load_plan_from_recording(config.jira)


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
def make(engine: Engine, plan: JiraPlan) -> sessionmaker[Session]:
    """The run, its story, and both smoke tasks as rows."""
    factory = sessionmaker(engine)
    with factory() as db, db.begin():
        story = StoryRow(run=RunRow(id=RUN_UUID), jira_key=STORY, title="Convert")
        story.tasks = [
            TaskRow(jira_key=t.key, title=t.summary, risk=Risk(t.risk or "low")) for t in plan.tasks
        ]
        db.add(story)
    return factory


@pytest.fixture
def worktree(config: FactoryConfig) -> Path:
    ensure_app_clone(config)
    snapshot_pack(config.pack_path, config)
    return create_worktree(RUN_ID, STORY, config, summary="Convert temperatures")


def context(make: sessionmaker[Session], key: str = CONVERT) -> QuestionContext:
    with make() as db:
        task = db.scalars(select(TaskRow).where(TaskRow.jira_key == key)).one()
        return QuestionContext(RUN_UUID, task.story_id, task.id)


def task_id(make: sessionmaker[Session], key: str = CONVERT) -> uuid.UUID:
    ident = context(make, key).task_id
    assert ident is not None
    return ident


def open_escalation(
    make: sessionmaker[Session],
    number: int = 1,
    *,
    key: str = CONVERT,
    kind: EscalationKind = EscalationKind.ESCALATION,
    statuses: bool = True,
) -> uuid.UUID:
    """An open escalation row for ``key``; marks the task and story escalated."""
    ctx = context(make, key)
    ident = uuid.UUID(escalation_id(RUN_ID, key, number))
    with make() as db, db.begin():
        db.add(
            Escalation(
                id=ident,
                run_id=RUN_UUID,
                story_id=ctx.story_id,
                task_id=ctx.task_id,
                kind=kind,
                stop_code=StopCode.MISSING_INFO,
                ids=["BR-01"],
                question="Which rounding does BR-01 use?",
                options=["one decimal", "none"],
            )
        )
        if statuses:
            task = db.get(TaskRow, ctx.task_id)
            story = db.get(StoryRow, ctx.story_id)
            assert task is not None and story is not None
            task.status = TaskStatus.ESCALATED
            story.status = StoryStatus.ESCALATED
    return ident


def record(
    make: sessionmaker[Session],
    config: FactoryConfig,
    ident: uuid.UUID,
    answer: str = ANSWER,
    **kwargs: Any,
) -> Any:
    with make() as db, db.begin():
        return record_answer(ident, answer, db, config=config, now=lambda: WHEN, **kwargs)


class Events:
    def __init__(self) -> None:
        self.items: list[tuple[str, str, dict[str, Any]]] = []

    def __call__(self, kind: str, message: str, data: dict[str, Any]) -> None:
        self.items.append((kind, message, data))

    def kinds(self) -> list[str]:
        return [kind for kind, _, _ in self.items]


# --- record_answer ----------------------------------------------------------------------


def test_record_answer_writes_the_decision_row_and_resolves_the_escalation(
    config: FactoryConfig, make: sessionmaker[Session], worktree: Path
) -> None:
    ident = open_escalation(make)
    decision = record(make, config, ident)

    with make() as db:
        [row] = db.scalars(select(Decision)).all()
        escalation = db.get(Escalation, ident)
        assert escalation is not None
        assert row.escalation_id == ident and row.run_id == RUN_UUID
        assert row.answer == ANSWER
        assert row.doc_path == f"docs/decisions/{ident}.md" == decision.doc_path
        assert row.title == f"{CONVERT}: owner's answer (STUCK-MISSING-INFO)"
        assert escalation.answer == ANSWER
        assert escalation.status == EscalationStatus.RESOLVED
        assert escalation.resolved_at is not None
        assert escalation.resolved_at.replace(tzinfo=UTC) == WHEN
    assert decision.decision_id == row.id and decision.task_key == CONVERT


def test_record_answer_creates_and_commits_the_decision_file(
    config: FactoryConfig, make: sessionmaker[Session], worktree: Path
) -> None:
    ident = open_escalation(make)
    (worktree / "notes.txt").write_text("the implementer's work in progress\n", encoding="utf-8")
    decision = record(make, config, ident, author="smoke-owner")

    path = worktree / decision_doc_path(ident)
    assert path == worktree / "docs" / "decisions" / f"{ident}.md"
    text = path.read_text(encoding="utf-8")
    assert text.startswith(f"# Owner's answer to escalation {ident}\n")
    for line in (
        "- Stop code: STUCK-MISSING-INFO",
        f"- Story: {STORY}",
        f"- Task: {CONVERT}",
        "- Answered: 2026-11-16T15:00:00+00:00",
        "- Answered by: smoke-owner",
        "- Cited IDs: BR-01",
        "Which rounding does BR-01 use?",
        "- one decimal",
    ):
        assert line in text.splitlines()
    assert text.endswith(f"## Answer\n\n{ANSWER}\n")
    # Committed on the story branch, alone: the other change stays uncommitted.
    assert decision.commit_sha == git(worktree, "rev-parse", "HEAD")
    assert git(worktree, "show", "--name-only", "--format=%s", "HEAD").splitlines() == [
        f"{CONVERT}: record the owner's answer to escalation {ident}",
        "",
        decision.doc_path,
    ]
    assert git(worktree, "status", "--porcelain") == "?? notes.txt"
    assert git(worktree, "rev-parse", "--abbrev-ref", "HEAD").startswith(f"story/{STORY}-")


def test_record_answer_resets_the_tasks_attempts_and_keeps_the_rows(
    config: FactoryConfig, make: sessionmaker[Session], worktree: Path
) -> None:
    convert, audit = task_id(make), task_id(make, AUDIT)
    with make() as db, db.begin():
        for n in (1, 2, 3):
            record_attempt(convert, "test @AC-001", FP, db, source=f"attempt-{n}")
        record_attempt(audit, "test @AC-004", FP, db, source="attempt-1")
    ident = open_escalation(make)
    decision = record(make, config, ident)

    assert decision.reset_attempts == 3
    with make() as db:
        assert attempt_count(convert, "test @AC-001", FP, db) == 0
        assert attempt_count(audit, "test @AC-004", FP, db) == 1  # another task: untouched
        rows = db.scalars(select(Attempt).where(Attempt.task_id == convert)).all()
        assert len(rows) == 3 and {r.reset_by for r in rows} == {ident}
        # A new failure counts from 1 again.
        assert record_attempt(convert, "test @AC-001", FP, db, source="attempt-4") == 1


def test_record_answer_moves_an_escalated_task_and_story_to_in_progress(
    config: FactoryConfig, make: sessionmaker[Session], worktree: Path
) -> None:
    ident = open_escalation(make)
    record(make, config, ident)
    with make() as db:
        task = db.get(TaskRow, task_id(make))
        assert task is not None and task.status == TaskStatus.IN_PROGRESS
        story = db.get(StoryRow, task.story_id)
        assert story is not None and story.status == StoryStatus.IN_PROGRESS


def test_record_answer_leaves_other_statuses_alone(
    config: FactoryConfig, make: sessionmaker[Session], worktree: Path
) -> None:
    ident = open_escalation(make, statuses=False)
    record(make, config, ident)
    with make() as db:
        task = db.get(TaskRow, task_id(make))
        assert task is not None and task.status == TaskStatus.PENDING


def test_record_answer_twice_changes_nothing(
    config: FactoryConfig, make: sessionmaker[Session], worktree: Path
) -> None:
    ident = open_escalation(make)
    first = record(make, config, ident, author="smoke-owner")
    head = git(worktree, "rev-parse", "HEAD")
    text = (worktree / first.doc_path).read_text(encoding="utf-8")
    later = datetime(2026, 11, 17, tzinfo=UTC)
    with make() as db, db.begin():
        again = record_answer(ident, f"  {ANSWER}\n", db, config=config, now=lambda: later)

    assert again.commit_sha is None and again.reset_attempts == 0
    assert again.decision_id == first.decision_id and again.resolved_at == WHEN
    assert git(worktree, "rev-parse", "HEAD") == head
    assert (worktree / first.doc_path).read_text(encoding="utf-8") == text
    with make() as db:
        assert db.scalar(select(func.count()).select_from(Decision)) == 1


def test_a_file_left_by_a_rolled_back_record_is_reused(
    config: FactoryConfig, make: sessionmaker[Session], worktree: Path
) -> None:
    """A crash after the commit but before the transaction: the rerun adds no commit."""
    ident = open_escalation(make)
    with make() as db:
        record_answer(ident, ANSWER, db, config=config, now=lambda: WHEN)
        db.rollback()
    head = git(worktree, "rev-parse", "HEAD")
    with make() as db:
        assert db.scalar(select(func.count()).select_from(Decision)) == 0

    later = datetime(2026, 11, 17, tzinfo=UTC)
    with make() as db, db.begin():
        again = record_answer(ident, ANSWER, db, config=config, now=lambda: later)
    assert again.commit_sha is None
    assert git(worktree, "rev-parse", "HEAD") == head
    with make() as db:
        assert db.scalar(select(func.count()).select_from(Decision)) == 1


def test_a_second_different_answer_is_refused(
    config: FactoryConfig, make: sessionmaker[Session], worktree: Path
) -> None:
    ident = open_escalation(make)
    record(make, config, ident)
    with pytest.raises(ResumeError, match="different answer"):
        record(make, config, ident, answer="Something else.")


@pytest.mark.parametrize(
    ("setup", "match"),
    [
        ("empty", "answer is empty"),
        ("unknown", "no escalation"),
        ("plan_approval", "plan_approval issue"),
        ("no_story", "names no story"),
        ("no_worktree", "no story worktree"),
    ],
)
def test_record_answer_refuses_and_writes_nothing(
    config: FactoryConfig,
    make: sessionmaker[Session],
    worktree: Path,
    setup: str,
    match: str,
) -> None:
    kind = EscalationKind.PLAN_APPROVAL if setup == "plan_approval" else EscalationKind.ESCALATION
    ident = open_escalation(make, kind=kind)
    answer, target, folder = ANSWER, ident, None
    if setup == "empty":
        answer = "  \n"
    elif setup == "unknown":
        target = uuid.uuid4()
    elif setup == "no_story":
        with make() as db, db.begin():
            row = db.get(Escalation, ident)
            assert row is not None
            row.story_id = None
    elif setup == "no_worktree":
        folder = worktree.parent / "missing"
    head = git(worktree, "rev-parse", "HEAD")

    with pytest.raises(ResumeError, match=match), make() as db, db.begin():
        record_answer(target, answer, db, config=config, worktree=folder)
    with make() as db:
        assert db.scalar(select(func.count()).select_from(Decision)) == 0
        row = db.get(Escalation, ident)
        assert row is not None and row.status == EscalationStatus.OPEN and row.answer is None
    assert git(worktree, "rev-parse", "HEAD") == head
    assert not (worktree / "docs").exists()


def test_reset_attempts_twice_resets_nothing_new(make: sessionmaker[Session]) -> None:
    convert = task_id(make)
    first, second = uuid.UUID(int=1), uuid.UUID(int=2)
    with make() as db, db.begin():
        db.add_all(
            Escalation(id=e, run_id=RUN_UUID, stop_code=StopCode.LIMIT) for e in (first, second)
        )
        record_attempt(convert, "test @AC-001", FP, db, source="attempt-1")
        assert reset_attempts(convert, first, db) == 1
        assert reset_attempts(convert, second, db) == 0
        [row] = db.scalars(select(Attempt)).all()
        assert row.reset_by == first


def test_commit_file_returns_none_when_nothing_changed(worktree: Path) -> None:
    (worktree / "docs").mkdir()
    (worktree / "docs" / "x.md").write_text("x\n", encoding="utf-8")
    sha = commit_file(worktree, "docs/x.md", "add x")
    assert sha == git(worktree, "rev-parse", "HEAD")
    assert commit_file(worktree, "docs/x.md", "add x") is None


# --- the answer in the bundles ----------------------------------------------------------


def smoke_task(plan: JiraPlan, key: str = CONVERT) -> Task:
    return next(t for t in plan.tasks if t.key == key)


def test_append_decision_adds_each_escalation_once(plan: JiraPlan) -> None:
    spec = BundleSpec.from_task(smoke_task(plan))
    first = {"escalation_id": "e1", "answer": "a"}
    second = {"escalation_id": "e2", "answer": "b"}
    added = spec.append_decision(first).append_decision(second).append_decision(first)

    assert spec.decisions == ()
    assert added.decisions == (first, second)
    assert added.jira_key == spec.jira_key and added.linked_ids == spec.linked_ids


def test_the_base_bundle_carries_decisions_only_when_there_are_some(
    config: FactoryConfig, plan: JiraPlan
) -> None:
    builder = BundleBuilder(config, build_spec_index(config.pack_path), RUN_ID)
    spec = BundleSpec.from_task(smoke_task(plan))
    assert "decisions" not in builder.base(spec)
    entry = {"escalation_id": "e1", "question": "q?", "answer": ANSWER, "doc": "docs/x.md"}
    bundle = json.loads(builder.research(spec.append_decision(entry)).read_text(encoding="utf-8"))
    assert bundle["decisions"] == [entry]


def test_story_decisions_lists_the_storys_answers_in_order(
    config: FactoryConfig, make: sessionmaker[Session], worktree: Path, plan: JiraPlan
) -> None:
    first = open_escalation(make, 1)
    second = open_escalation(make, 1, key=AUDIT)
    with make() as db, db.begin():
        record_answer(second, "Second.", db, config=config, now=lambda: WHEN)
    with make() as db, db.begin():
        record_answer(first, ANSWER, db, config=config, now=lambda: WHEN.replace(hour=16))

    with make() as db:
        entries = story_decisions(db, RUN_UUID, STORY)
        assert story_decisions(db, RUN_UUID, "SMOKE-9") == []
        assert story_decisions(db, uuid.uuid4(), STORY) == []
    assert [(e["task_key"], e["answer"]) for e in entries] == [
        (AUDIT, "Second."),
        (CONVERT, ANSWER),
    ]
    assert entries[1] == {
        "escalation_id": str(first),
        "stop_code": "STUCK-MISSING-INFO",
        "task_key": CONVERT,
        "ids": ["BR-01"],
        "question": "Which rounding does BR-01 use?",
        "options": ["one decimal", "none"],
        "answer": ANSWER,
        "doc": decision_doc_path(first),
    }
    lookup = database_decision_lookup(make)
    assert list(lookup(RUN_ID, smoke_task(plan, AUDIT))) == entries


def test_recorded_answers_reads_the_database_on_each_access(
    config: FactoryConfig, make: sessionmaker[Session], worktree: Path
) -> None:
    ident = open_escalation(make)
    answers = RecordedAnswers(make, RUN_UUID)
    assert ident not in answers and len(answers) == 0 and answers.get(ident) is None
    record(make, config, ident)
    assert ident in answers and answers[ident] == ANSWER
    assert dict(answers) == {ident: ANSWER}
    assert len(RecordedAnswers(make, uuid.uuid4())) == 0


# --- resume_step and resume_update ---------------------------------------------------------


def stopped(step: str, detector: str, **extra: Any) -> RpiState:
    state: dict[str, Any] = dict(new_rpi_state(RUN_ID, STORY, CONVERT))
    state.update(status="escalated", stop_step=step, stop_detector=detector, **extra)
    return state  # type: ignore[return-value]


@pytest.mark.parametrize(
    ("step", "detector", "extra", "expected"),
    [
        ("test_run", "retry_limit", {}, "implement"),
        ("test_run", "limit", {}, "test_run"),
        ("critique", "critic", {}, "plan"),
        ("critique", "retry_limit", {"revise_count": 3}, "plan"),
        ("critique", "retry_limit", {"revise_count": 1}, "critique"),
        ("critique", "drift", {}, "critique"),
        ("research", "question", {}, "research"),
        ("plan", "retry_limit", {}, "plan"),
        ("plan_structure_check", "retry_limit", {"revise_count": 3}, "plan"),
        ("plan_structure_check", "drift", {}, "plan_structure_check"),
        ("implement", "guard", {}, "implement"),
        ("baseline_tests", "limit", {}, "baseline_tests"),
        ("await_plan_approval", "limit", {}, "await_plan_approval"),
    ],
)
def test_resume_step(step: str, detector: str, extra: dict[str, Any], expected: str) -> None:
    assert resume_step(stopped(step, detector, **extra), 3) == expected


@pytest.mark.parametrize("step", [None, "escalate"])
def test_resume_step_refuses_a_state_with_no_stopped_step(step: str | None) -> None:
    with pytest.raises(ResumeError, match="cannot be resumed"):
        resume_step(stopped(step, "x"), 3)  # type: ignore[arg-type]


def test_resume_update_clears_the_stop_and_resets_every_count() -> None:
    update = resume_update("implement")
    assert update["status"] == "running" and update["next_step"] == "implement"
    for key in ("step_tries", "context_restarts", "revise_count"):
        assert update[key] == 0
    assert update["fingerprint_counts"] == {} and update["stop_details"] == {}
    for key in ("stop_code", "stop_reason", "question_id", "stop_step", "stop_detector"):
        assert update[key] is None
    assert "escalation_id" not in update and "escalations" not in update


# --- the smoke task: escalate, answer, resume -----------------------------------------------


class SmokeTests:
    """Lint, typecheck, and build pass; the tests pass once ``__init__.py`` says fixed."""

    def __init__(self) -> None:
        self.commands: list[ContainerCommand] = []

    def run(self, command: ContainerCommand) -> ContainerOutput:
        self.commands.append(command)
        # ``PYTHONPATH=src python -m pytest <tagged files> -k <name>`` (decision 0084)
        if not command.script.startswith("PYTHONPATH=src python -m pytest ") or (
            " -k " not in command.script
        ):
            return ContainerOutput(0, "ok\n")
        workspace = next(m.source for m in command.mounts if m.target == "/workspace")
        init = workspace / "src" / "tempconv" / "__init__.py"
        if init.is_file() and "fixed" in init.read_text(encoding="utf-8"):
            return ContainerOutput(0, "1 passed\n")
        name = command.script.rsplit(" -k ", 1)[1]
        return ContainerOutput(1, f"FAILED tests/test_tempconv.py::test_{name} - ImportError\n")


NOTE: dict[str, Any] = {
    "ids": ["AC-001", "AC-002", "AC-003", "BR-01", "BR-02"],
    "sections": [{"file": "04-technical-design.md", "heading": "Conversion"}],
    "code_files": ["src/tempconv/convert.py"],
    "interfaces": ["to_fahrenheit(celsius: float) -> float"],
    "risks": [],
    "questions": [],
}
PLAN: dict[str, Any] = {
    "steps": [
        {
            "description": "Add to_fahrenheit applying BR-01, rejecting inputs per BR-02",
            "files": ["src/tempconv/__init__.py", "src/tempconv/convert.py"],
            "test_ids": ["@AC-001", "@AC-002", "@AC-003"],
            "cited_ids": ["AC-001", "AC-002", "AC-003", "BR-01", "BR-02"],
        }
    ],
    "files": ["src/tempconv/__init__.py", "src/tempconv/convert.py"],
    "interfaces": ["to_fahrenheit(celsius: float) -> float"],
    "test_ids": ["@AC-001", "@AC-002", "@AC-003"],
}
PASS: dict[str, Any] = {"verdict": "pass", "findings": []}


def implementer(n: int, text: str) -> FakeSession:
    return FakeSession(done(), edits={"src/tempconv/__init__.py": text})


#: Three implementations that never pass (with the ladder's re-plan), then the answer.
STUCK: dict[tuple[str, Role, int], SessionResult | FakeSession] = {
    (CONVERT, Role.RESEARCHER, 1): done(NOTE),
    (CONVERT, Role.PLANNER, 1): done(PLAN),
    (CONVERT, Role.CRITIC, 1): done(PASS),
    **{(CONVERT, Role.IMPLEMENTER, n): implementer(n, f"# try {n}\n") for n in (1, 2, 3)},
    (CONVERT, Role.PLANNER, 2): done(PLAN),
    (CONVERT, Role.CRITIC, 2): done(PASS),
}


class Chain:
    """The smoke task's RPI chain, wired to the database as the factory wires it."""

    def __init__(
        self,
        config: FactoryConfig,
        make: sessionmaker[Session],
        plan: JiraPlan,
        worktree: Path,
        scripts: dict[tuple[str, Role, int], SessionResult | FakeSession],
        *,
        attempts_in_db: bool = True,
        before_session: Callable[[Role, int], None] | None = None,
    ) -> None:
        ids = context(make)
        assert ids.task_id is not None
        self.make = make
        self.config = config
        self.worktree = worktree
        self.events = Events()
        self.runner = ScriptedRunner(scripts, worktree, before_session)
        index = build_spec_index(config.pack_path)

        def is_known(ident: str) -> bool:
            try:
                index.get_by_id(ident)
            except SpecLookupError:
                return False
            return True

        self.ctx = RpiContext(
            config=config,
            index=index,
            task=smoke_task(plan),
            runner=self.runner,
            worktree=worktree,
            pack_snapshot=snapshot_pack(config.pack_path, config),
            executor=SmokeTests(),
            answers=RecordedAnswers(make, RUN_UUID),
            decision_lookup=database_decision_lookup(make),
            on_event=self.events,
            on_attempt=database_attempt_recorder(make, ids.task_id) if attempts_in_db else None,
            on_escalation=self.escalation_sink(ids),
            question_importer=lambda folder: import_questions(folder, make, ids, is_known),
        )
        self.graph = compile_rpi_graph(make_rpi_nodes(self.ctx), checkpointer=InMemorySaver())
        self.thread: RunnableConfig = task_thread(RUN_ID, CONVERT)

    def escalation_sink(self, ids: QuestionContext) -> Callable[[EscalationRequest], None]:
        sink = database_escalation_sink(self.make, ids)

        def on_escalation(request: EscalationRequest) -> None:
            sink(request)
            with self.make() as db, db.begin():  # the scheduler's job (E3); done here
                task = db.get(TaskRow, ids.task_id)
                story = db.get(StoryRow, ids.story_id)
                assert task is not None and story is not None
                task.status = TaskStatus.ESCALATED
                story.status = StoryStatus.ESCALATED

        return on_escalation

    def start(self) -> RpiState:
        final = self.graph.invoke(new_rpi_state(RUN_ID, STORY, CONVERT), self.thread)
        return final  # type: ignore[return-value]

    def resume(self, ident: str, answer: str = ANSWER) -> RpiState:
        return resume_task(
            self.graph,
            ident,
            answer,
            session_factory=self.make,
            config=self.config,
            author="smoke-owner",
            on_event=self.events,
            now=lambda: WHEN,
        )

    def steps_since(self, checkpoint_id: str) -> list[str]:
        """The nodes run after checkpoint ``checkpoint_id``, oldest first."""
        ran: list[str] = []
        for snapshot in self.graph.get_state_history(self.thread):  # newest first
            if snapshot.config["configurable"]["checkpoint_id"] == checkpoint_id:
                return list(reversed(ran))
            if snapshot.metadata is not None and snapshot.metadata.get("source") == "loop":
                ran.append(str(snapshot.values["step"]))  # the step that just ran
        raise AssertionError(f"no checkpoint {checkpoint_id}")

    def checkpoint_id(self) -> str:
        value = self.graph.get_state(self.thread).config["configurable"]["checkpoint_id"]
        return str(value)


class ScriptedRunner(FakeAgentRunner):
    """A :class:`FakeAgentRunner` that can act before a session and fail on demand."""

    def __init__(
        self,
        scripts: dict[tuple[str, Role, int], SessionResult | FakeSession],
        workdir: Path,
        before_session: Callable[[Role, int], None] | None,
    ) -> None:
        super().__init__(scripts, workdir=workdir)
        self.before_session = before_session
        self.fail_next: Exception | None = None

    def run_session(
        self,
        role: Role,
        context_bundle_path: Path,
        task_id: str,
        model: ModelSpec,
        output_schema: Any,
    ) -> SessionResult:
        if self.fail_next is not None:
            error, self.fail_next = self.fail_next, None
            raise error
        if self.before_session is not None:
            self.before_session(Role(role), len([c for c in self.calls if c.role == role]) + 1)
        return super().run_session(role, context_bundle_path, task_id, model, output_schema)


def roles(runner: FakeAgentRunner, start: int = 0) -> list[tuple[Role, int]]:
    return [(c.role, c.attempt) for c in runner.calls[start:]]


def test_an_answered_retry_limit_resumes_at_implement_and_finishes(
    config: FactoryConfig, make: sessionmaker[Session], plan: JiraPlan, worktree: Path
) -> None:
    scripts = {**STUCK, (CONVERT, Role.IMPLEMENTER, 4): implementer(4, "# fixed\n")}
    chain = Chain(config, make, plan, worktree, scripts)
    stuck = chain.start()
    assert stuck["status"] == "escalated" and stuck["stop_code"] == "STUCK-RETRY-LIMIT"
    ident = stuck["escalation_id"]
    assert ident is not None
    checkpoint, calls = chain.checkpoint_id(), len(chain.runner.calls)
    with make() as db:
        assert db.scalar(select(func.count()).select_from(Attempt)) == 9

    final = chain.resume(ident)

    # The story resumed from its checkpoint: only the new implementation and its test run.
    assert chain.steps_since(checkpoint) == ["implement", "test_run"]
    assert roles(chain.runner, calls) == [(Role.IMPLEMENTER, 4)]
    assert final["status"] == "done" and final["test_runs"] == 4
    assert final["escalation_id"] == ident and final["escalations"] == 1
    assert final["stop_code"] is None and final["fingerprint_counts"] == {}
    # The answer is in the new session's bundle.
    bundle = chain.runner.calls[-1].bundle
    assert bundle is not None
    [decision] = bundle["decisions"]
    assert decision["answer"] == ANSWER and decision["escalation_id"] == ident
    assert decision["doc"] == decision_doc_path(ident)
    # The decision, its file, and the reset attempts.
    with make() as db:
        [row] = db.scalars(select(Decision)).all()
        assert row.answer == ANSWER and row.escalation_id == uuid.UUID(ident)
        escalation = db.get(Escalation, uuid.UUID(ident))
        assert escalation is not None and escalation.status == EscalationStatus.RESOLVED
        rows = db.scalars(select(Attempt)).all()
        assert len(rows) == 9 and {r.reset_by for r in rows} == {uuid.UUID(ident)}
        task = db.get(TaskRow, task_id(make))
        assert task is not None and task.status == TaskStatus.IN_PROGRESS
    assert (worktree / decision_doc_path(ident)).is_file()
    kinds = chain.events.kinds()
    assert kinds.index(ANSWER_RECORDED_EVENT) < kinds.index(TASK_RESUMED_EVENT)
    resumed = next(d for k, _, d in chain.events.items if k == TASK_RESUMED_EVENT)
    assert resumed["step"] == "implement" and resumed["stopped_at"] == "test_run"


@pytest.mark.parametrize("attempts_in_db", [True, False], ids=["attempts-table", "state-counts"])
def test_the_attempt_count_starts_again_from_zero(
    config: FactoryConfig,
    make: sessionmaker[Session],
    plan: JiraPlan,
    worktree: Path,
    attempts_in_db: bool,
) -> None:
    """The same failure after the answer is attempt 1 again: implement again, no stop."""
    scripts = {
        **STUCK,
        (CONVERT, Role.IMPLEMENTER, 4): implementer(4, "# try 4\n"),
        (CONVERT, Role.IMPLEMENTER, 5): implementer(5, "# fixed\n"),
    }
    chain = Chain(config, make, plan, worktree, scripts, attempts_in_db=attempts_in_db)
    stuck = chain.start()
    assert stuck["status"] == "escalated"
    assert stuck["escalation_id"] is not None
    calls = len(chain.runner.calls)

    final = chain.resume(stuck["escalation_id"])

    assert roles(chain.runner, calls) == [(Role.IMPLEMENTER, 4), (Role.IMPLEMENTER, 5)]
    assert final["status"] == "done" and final["test_runs"] == 5
    assert final["escalations"] == 1


def test_an_answered_question_resumes_research_with_the_answer(
    config: FactoryConfig, make: sessionmaker[Session], plan: JiraPlan, worktree: Path
) -> None:
    raised: list[uuid.UUID] = []

    def ask(role: Role, attempt: int) -> None:
        if role == Role.RESEARCHER and attempt == 1:
            folder = questions_dir(config.rpi_dir(RUN_ID, STORY, CONVERT))
            question = Question(
                StopCode.MISSING_INFO, ("BR-01",), "Round the result?", ("yes", "no")
            )
            raised.append(write_question_file(folder, question).escalation_id)

    asked = SessionResult(status=SessionStatus.STOPPED, model="fake-model")
    scripts: dict[tuple[str, Role, int], SessionResult | FakeSession] = {
        (CONVERT, Role.RESEARCHER, 1): asked,
        (CONVERT, Role.RESEARCHER, 2): done(NOTE),
        (CONVERT, Role.PLANNER, 1): done(PLAN),
        (CONVERT, Role.CRITIC, 1): done(PASS),
        (CONVERT, Role.IMPLEMENTER, 1): implementer(1, "# fixed\n"),
    }
    chain = Chain(config, make, plan, worktree, scripts, before_session=ask)
    stuck = chain.start()
    assert stuck["status"] == "escalated" and stuck["stop_code"] == "STUCK-MISSING-INFO"
    assert stuck["escalation_id"] == str(raised[0])
    checkpoint = chain.checkpoint_id()

    final = chain.resume(str(raised[0]), "Yes: one decimal place.")

    assert final["status"] == "done"
    assert chain.steps_since(checkpoint)[0] == "research"
    research = next(c for c in chain.runner.calls if c.role == Role.RESEARCHER and c.attempt == 2)
    assert research.bundle is not None
    [question] = research.bundle["questions"]
    assert question["escalation_id"] == str(raised[0])
    assert question["answer"] == "Yes: one decimal place."
    [decision] = research.bundle["decisions"]
    assert decision["question"] == "Round the result?" and decision["ids"] == ["BR-01"]
    # Every later step of the chain sees the decision too.
    later = [
        c for c in chain.runner.calls if c.role in (Role.PLANNER, Role.CRITIC, Role.IMPLEMENTER)
    ]
    assert all(c.bundle is not None and c.bundle["decisions"] == [decision] for c in later)


def test_no_work_starts_when_the_answer_cannot_be_recorded(
    config: FactoryConfig, make: sessionmaker[Session], plan: JiraPlan, worktree: Path
) -> None:
    scripts = {**STUCK, (CONVERT, Role.IMPLEMENTER, 4): implementer(4, "# fixed\n")}
    chain = Chain(config, make, plan, worktree, scripts)
    stuck = chain.start()
    ident = stuck["escalation_id"]
    assert ident is not None
    checkpoint, calls = chain.checkpoint_id(), len(chain.runner.calls)

    with pytest.raises(ResumeError, match="answer is empty"):
        chain.resume(ident, " ")
    assert chain.checkpoint_id() == checkpoint
    assert len(chain.runner.calls) == calls
    with make() as db:
        assert db.scalar(select(func.count()).select_from(Decision)) == 0
        assert db.scalar(select(func.count()).where(Attempt.reset_by.is_not(None))) == 0
    assert TASK_RESUMED_EVENT not in chain.events.kinds()

    # Once the answer is recorded, the same resume goes ahead.
    assert chain.resume(ident)["status"] == "done"


def test_a_resume_for_another_escalation_is_refused(
    config: FactoryConfig, make: sessionmaker[Session], plan: JiraPlan, worktree: Path
) -> None:
    chain = Chain(config, make, plan, worktree, STUCK)
    chain.start()
    other = open_escalation(make, 7)
    checkpoint = chain.checkpoint_id()
    with pytest.raises(ResumeError, match="last escalation is"):
        chain.resume(str(other))
    assert chain.checkpoint_id() == checkpoint
    with make() as db:
        assert db.scalar(select(func.count()).select_from(Decision)) == 0


def test_a_chain_with_no_checkpoint_is_refused(
    config: FactoryConfig, make: sessionmaker[Session], plan: JiraPlan, worktree: Path
) -> None:
    chain = Chain(config, make, plan, worktree, STUCK)
    ident = open_escalation(make)
    with pytest.raises(ResumeError, match="no checkpoint"):
        chain.resume(str(ident))
    assert chain.runner.calls == []


def test_an_interrupted_resume_carries_on_from_the_checkpoint(
    config: FactoryConfig, make: sessionmaker[Session], plan: JiraPlan, worktree: Path
) -> None:
    """The process dies inside the resumed implementation session: the next resume carries
    on from the checkpoint, and the killed session is planned again (decision 0089)."""
    scripts = {
        **STUCK,
        (CONVERT, Role.PLANNER, 3): done(PLAN),
        (CONVERT, Role.CRITIC, 3): done(PASS),
        (CONVERT, Role.IMPLEMENTER, 4): implementer(4, "# fixed\n"),
    }
    chain = Chain(config, make, plan, worktree, scripts)
    ident = chain.start()["escalation_id"]
    assert ident is not None
    head = git(worktree, "rev-parse", "HEAD")
    chain.runner.fail_next = RuntimeError("the process died")
    with pytest.raises(RuntimeError, match="the process died"):
        chain.resume(ident)
    middle = git(worktree, "log", "--format=%s", f"{head}..HEAD").splitlines()
    assert middle == [f"{CONVERT}: record the owner's answer to escalation {ident}"]

    final = chain.resume(ident)

    assert final["status"] == "done"
    # The killed session never reached the fake, so it has no call of its own.
    assert roles(chain.runner)[-3:] == [
        (Role.PLANNER, 3),
        (Role.CRITIC, 3),
        (Role.IMPLEMENTER, 4),
    ]
    assert [c.role for c in chain.runner.calls].count(Role.IMPLEMENTER) == 4
    assert chain.events.kinds().count(INTERRUPTED_EVENT) == 1
    assert git(worktree, "log", "--format=%s", f"{head}..HEAD").splitlines()[-1] == middle[0]
    with make() as db:
        assert db.scalar(select(func.count()).select_from(Decision)) == 1
    assert chain.events.kinds().count(TASK_RESUMED_EVENT) == 1


def test_a_finished_resume_runs_nothing_again(
    config: FactoryConfig, make: sessionmaker[Session], plan: JiraPlan, worktree: Path
) -> None:
    scripts = {**STUCK, (CONVERT, Role.IMPLEMENTER, 4): implementer(4, "# fixed\n")}
    chain = Chain(config, make, plan, worktree, scripts)
    ident = chain.start()["escalation_id"]
    assert ident is not None
    final = chain.resume(ident)
    calls, checkpoint = len(chain.runner.calls), chain.checkpoint_id()

    assert chain.resume(ident) == final
    assert len(chain.runner.calls) == calls and chain.checkpoint_id() == checkpoint


# --- reopening the story's locked tests (decision 0105) ------------------------------------


def write_lock(config: FactoryConfig, text: str) -> Path:
    from factory.checks.test_lock import lock_path

    path = lock_path(config, RUN_ID, STORY)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))
    return path


REOPEN_TEXT = "tests/test_tempconv.py imports the wrong module; fix the import only."


def test_a_reopen_records_the_answer_unlocks_and_resumes_at_research_once_relocked(
    config: FactoryConfig, make: sessionmaker[Session], plan: JiraPlan, worktree: Path
) -> None:
    from factory.agents.test_reviewer import OWNER_ANSWER_CITE
    from factory.escalation.reopen import (
        REOPEN_EVENT,
        ReopenError,
        find_reopen,
        reopen_story_tests,
        resume_reopened,
    )

    scripts = {
        **STUCK,
        (CONVERT, Role.RESEARCHER, 2): done(NOTE),
        (CONVERT, Role.PLANNER, 3): done(PLAN),
        (CONVERT, Role.CRITIC, 3): done(PASS),
        (CONVERT, Role.IMPLEMENTER, 4): implementer(4, "# fixed\n"),
    }
    chain = Chain(config, make, plan, worktree, scripts)
    stuck = chain.start()
    ident = stuck["escalation_id"]
    assert ident is not None and stuck["status"] == "escalated"
    old_lock = write_lock(config, '{"old": true}\n')

    reopen = reopen_story_tests(
        config, make, ident, f"  {REOPEN_TEXT} ", author="smoke-owner", on_event=chain.events
    )

    # The answer is the escalation's decision, in its reopen-tests form.
    assert reopen.number == 1 and reopen.task_key == CONVERT and reopen.story_key == STORY
    with make() as db:
        [row] = db.scalars(select(Decision)).all()
        assert row.answer == f"reopen-tests: {REOPEN_TEXT}"
        escalation = db.get(Escalation, uuid.UUID(ident))
        assert escalation is not None and escalation.status == EscalationStatus.RESOLVED
    assert (worktree / decision_doc_path(ident)).is_file()
    # The findings: the owner's text, the question, then the end of the last failing log.
    texts = [f["text"] for f in reopen.findings]
    assert {f["cites"] for f in reopen.findings} == {OWNER_ANSWER_CITE}
    assert texts[0] == REOPEN_TEXT and texts[1].startswith(f"{CONVERT} escalated with: ")
    assert texts[-1].startswith(f"The end of {CONVERT}'s last failing test run (runs/")
    assert "ImportError" in texts[-1]
    # The old lock is kept aside; nothing is locked until stage 4 locks again.
    assert not old_lock.exists()
    assert reopen.superseded_lock.read_text(encoding="utf-8") == '{"old": true}\n'
    assert chain.events.kinds().count(REOPEN_EVENT) == 1

    # Repeat-safe; another text, or an escalation that is not a task's, is refused.
    again = reopen_story_tests(config, make, ident, REOPEN_TEXT, author="smoke-owner")
    assert again == reopen == find_reopen(config, RUN_ID, STORY, ident)
    with pytest.raises(ReopenError, match="another text"):
        reopen_story_tests(config, make, ident, "something else")
    with pytest.raises(ReopenError, match="no escalation"):
        reopen_story_tests(config, make, str(uuid.uuid4()), REOPEN_TEXT)

    # Not relocked yet: nothing resumes.
    calls = len(chain.runner.calls)
    assert (
        resume_reopened(
            chain.graph, config, make, run_id=RUN_ID, story_key=STORY, escalation_id=ident
        )
        is None
    )
    assert len(chain.runner.calls) == calls

    write_lock(config, '{"new": true}\n')  # stage 4 locked the rewritten tests
    checkpoint = chain.checkpoint_id()
    final = resume_reopened(
        chain.graph,
        config,
        make,
        run_id=RUN_ID,
        story_key=STORY,
        escalation_id=ident,
        thread=chain.thread,
        on_event=chain.events,
    )

    assert final is not None and final["status"] == "done"
    assert chain.steps_since(checkpoint)[0] == "research"
    assert roles(chain.runner, calls)[0] == (Role.RESEARCHER, 2)
    resumed = next(d for k, _, d in chain.events.items if k == TASK_RESUMED_EVENT)
    assert resumed["step"] == "research" and resumed["stopped_at"] == "test_run"
    research = chain.runner.calls[calls].bundle
    assert research is not None
    [decision] = research["decisions"]
    assert decision["answer"] == f"reopen-tests: {REOPEN_TEXT}"


def test_a_reopen_needs_locked_tests(
    config: FactoryConfig, make: sessionmaker[Session], plan: JiraPlan, worktree: Path
) -> None:
    from factory.escalation.reopen import ReopenError, reopen_story_tests

    chain = Chain(config, make, plan, worktree, dict(STUCK))
    ident = chain.start()["escalation_id"]
    assert ident is not None
    with pytest.raises(ReopenError, match="not locked"):
        reopen_story_tests(config, make, ident, REOPEN_TEXT)
    with make() as db:  # nothing recorded
        assert db.scalars(select(Decision)).all() == []
