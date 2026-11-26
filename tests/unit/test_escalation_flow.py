"""From a stop to its issue: the ``escalate`` node's sink (E2-S4-T4; decisions 0051, 0054).

The flow's steps run for real (SQLite rows, the diagnosis on :class:`FakeAgentRunner`, the
dry-run issue file, a local webhook from ``fake_github``) unless a test replaces one to
count calls or to make it fail. The last tests run a smoke-pack task, scripted to fail
its tests three times, through the real RPI chain to its issue file.
"""

from __future__ import annotations

import json
import subprocess
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml
from fake_github import REPO, TOKEN, FakeWebhookState, fake_github, fake_webhook
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import Engine, create_engine, event, func, select
from sqlalchemy.orm import Session, sessionmaker

from factory.agents.fake_runner import FakeAgentRunner, FakeSession
from factory.agents.runner import SessionResult
from factory.config import FactoryConfig, load_config
from factory.db import metadata
from factory.db.models import Attempt, Escalation, Risk, Role, SessionStatus, StopCode
from factory.db.models import Run as RunRow
from factory.db.models import SessionRecord as SessionRecordRow
from factory.db.models import Story as StoryRow
from factory.db.models import Task as TaskRow
from factory.escalation.diagnosis import DIAGNOSIS_FAILED_EVENT, LABEL, outcome_path
from factory.escalation.flow import (
    ISSUE_EVENT,
    ISSUE_FAILED_EVENT,
    NOTIFICATION_FAILED_EVENT,
    NOTIFICATION_SKIPPED_EVENT,
    NOTIFIED_EVENT,
    EscalationFlow,
    EscalationFlowError,
    blocked_work,
    failed_checks,
    notification_path,
    revision_fingerprint,
    what_was_tried,
)
from factory.escalation.github_issues import (
    DEFAULT_QUESTION,
    GithubUnavailableError,
    IssueSpec,
    create_escalation_issue,
    escalation_issue_path,
    open_repo,
)
from factory.escalation.notify import NotificationError
from factory.escalation.questions import QuestionContext
from factory.escalation.stop_codes import (
    EscalationRequest,
    database_attempt_recorder,
    escalation_id,
    from_error,
)
from factory.graph.builder import compile_rpi_graph
from factory.graph.worktree import create_worktree, ensure_app_clone, snapshot_pack
from factory.jira.plan_loader import JiraPlan, load_plan_from_recording
from factory.records.sink import database_record_sink
from factory.rpi.nodes import RpiContext, make_rpi_nodes, new_rpi_state
from factory.rpi.test_runner import ContainerCommand, ContainerOutput
from factory.spec import build_spec_index

REPO_ROOT = Path(__file__).resolve().parents[2]
SMOKE = REPO_ROOT / "tests" / "fixtures" / "smoke-pack"
SMOKE_CONFIG = SMOKE / "smoke-factory.yaml"
RUN_ID = "5e0c1a2b-3c4d-4e5f-8a6b-7c8d9e0f1a2b"
STORY = "SMOKE-2"
CONVERT = "SMOKE-3"
AUDIT = "SMOKE-4"
ENV = {
    "LLM_PROXY_URL": "http://localhost:4000",
    "LLM_PROXY_ADMIN_KEY": "admin-key",
    "DATABASE_URL": "postgresql+psycopg://factory:factory@localhost:5432/factory",
}

EXPLANATION = "The convert tests failed three times with the same ImportError."
DIAGNOSIS_OUTPUT: dict[str, Any] = {
    "explanation": EXPLANATION,
    "evidence": ["logs/SMOKE-2/SMOKE-3.attempt-3.log"],
    "unknowns": [],
}


def done(output: dict[str, Any] | None = None) -> SessionResult:
    return SessionResult(status=SessionStatus.DONE, model="fake-model", structured_output=output)


# --- fixtures --------------------------------------------------------------------------


def make_config(
    tmp_path: Path, environ: dict[str, str] | None = None, **extra: Any
) -> FactoryConfig:
    """The committed smoke config with a temporary workspace and a local app repo."""
    source = tmp_path / "app-source"
    source.mkdir(parents=True, exist_ok=True)
    (source / "pyproject.toml").write_text('[project]\nname = "tempconv"\n', encoding="utf-8")
    if not (source / ".git").exists():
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
    data.update(extra)
    path = tmp_path / "factory.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return load_config(path, environ={**ENV, **(environ or {})})


@pytest.fixture
def webhook() -> Iterator[FakeWebhookState]:
    with fake_webhook() as state:
        yield state


@pytest.fixture
def config(tmp_path: Path, webhook: FakeWebhookState) -> FactoryConfig:
    return make_config(tmp_path, {"NOTIFY_WEBHOOK_URL": webhook.url})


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
        story = StoryRow(run=RunRow(id=uuid.UUID(RUN_ID)), jira_key=STORY, title="Convert")
        story.tasks = [
            TaskRow(jira_key=t.key, title=t.summary, risk=Risk(t.risk or "low")) for t in plan.tasks
        ]
        db.add(story)
    return factory


def context(make: sessionmaker[Session], key: str = CONVERT) -> QuestionContext:
    with make() as db:
        task = db.scalars(select(TaskRow).where(TaskRow.jira_key == key)).one()
        return QuestionContext(uuid.UUID(RUN_ID), task.story_id, task.id)


def request(
    number: int = 1,
    *,
    code: StopCode = StopCode.RETRY_LIMIT,
    question_id: str | None = None,
    details: dict[str, Any] | None = None,
) -> EscalationRequest:
    return EscalationRequest(
        escalation_id=question_id or escalation_id(RUN_ID, CONVERT, number),
        run_id=RUN_ID,
        story_key=STORY,
        task_key=CONVERT,
        step="test_run",
        code=code,
        reason="the same test failure was seen 3 times",
        detector="retry_limit" if question_id is None else "question",
        details=details if details is not None else {"count": 3, "limit": 3},
        question_id=question_id,
    )


class Steps:
    """Counts each step and its order; each spy calls the real step unless told to fail."""

    def __init__(self) -> None:
        self.order: list[str] = []
        self.messages: list[str] = []
        self.fail_issue: Exception | None = None
        self.fail_notify: Exception | None = None
        self.diagnose_error: Exception | None = None

    def diagnose(self, req: EscalationRequest) -> str:
        self.order.append("diagnose")
        if self.diagnose_error is not None:
            raise self.diagnose_error
        return f"{LABEL} {EXPLANATION}"

    def create_issue(self, spec: IssueSpec, config: FactoryConfig) -> Path:
        self.order.append("issue")
        if self.fail_issue is not None:
            raise self.fail_issue
        return create_escalation_issue(spec, config)

    def notify(self, config: FactoryConfig, message: str) -> bool:
        self.order.append("notify")
        if self.fail_notify is not None:
            raise self.fail_notify
        self.messages.append(message)
        return True


class Events:
    def __init__(self) -> None:
        self.items: list[tuple[str, str, dict[str, Any]]] = []

    def __call__(self, kind: str, message: str, data: dict[str, Any]) -> None:
        self.items.append((kind, message, data))

    def kinds(self) -> list[str]:
        return [kind for kind, _, _ in self.items]


def flow(
    config: FactoryConfig,
    make: sessionmaker[Session],
    plan: JiraPlan,
    steps: Steps | None = None,
    events: Events | None = None,
    runner: FakeAgentRunner | None = None,
) -> EscalationFlow:
    if steps is None:
        return EscalationFlow(
            config,
            make,
            context(make),
            plan,
            runner or FakeAgentRunner({}),
            on_event=events,
        )
    return EscalationFlow(
        config,
        make,
        context(make),
        plan,
        runner or FakeAgentRunner({}),
        on_event=events,
        diagnose=steps.diagnose,
        create_issue=steps.create_issue,
        notify=steps.notify,
    )


def escalation_rows(make: sessionmaker[Session]) -> list[Escalation]:
    with make() as db:
        return list(db.scalars(select(Escalation)).all())


def issue_files(config: FactoryConfig) -> list[Path]:
    folder = config.runs_dir(RUN_ID) / "github" / "issues"
    return sorted(folder.glob("*.json")) if folder.is_dir() else []


def read(path: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


# --- order and fields -----------------------------------------------------------------


def test_steps_run_once_in_order_and_fill_the_issue(
    config: FactoryConfig, make: sessionmaker[Session], plan: JiraPlan
) -> None:
    steps = Steps()
    rows_at_diagnosis: list[int] = []
    real = steps.diagnose

    def diagnose(req: EscalationRequest) -> str:
        rows_at_diagnosis.append(len(escalation_rows(make)))  # the row comes first
        return real(req)

    steps.diagnose = diagnose  # type: ignore[method-assign]
    outcome = flow(config, make, plan, steps).run(request())

    assert steps.order == ["diagnose", "issue", "notify"]
    assert rows_at_diagnosis == [1]
    path = escalation_issue_path(config, RUN_ID, request().escalation_id)
    assert outcome.issue_path == path and outcome.notified
    spec = read(path)["spec"]
    assert spec["stop_code"] == "STUCK-RETRY-LIMIT"
    assert spec["blocked_work"] == [AUDIT, STORY]
    assert spec["diagnosis"] == f"{LABEL} {EXPLANATION}"
    assert spec["question"] == DEFAULT_QUESTION
    [row] = escalation_rows(make)
    assert row.issue_ref == str(path)
    assert row.stop_code == StopCode.RETRY_LIMIT
    assert steps.messages == [
        f"[factory-escalation] {read(path)['title']}\n"
        f"Answer needed from smoke-owner: dry-run file {path}"
    ]
    assert notification_path(config, RUN_ID, request().escalation_id).is_file()


def test_real_steps_diagnose_write_the_issue_and_post_to_the_webhook(
    config: FactoryConfig,
    make: sessionmaker[Session],
    plan: JiraPlan,
    webhook: FakeWebhookState,
) -> None:
    runner = FakeAgentRunner({(CONVERT, Role.DIAGNOSIS, 1): done(DIAGNOSIS_OUTPUT)})
    events = Events()
    outcome = flow(config, make, plan, events=events, runner=runner).run(request())

    assert outcome.diagnosis.startswith(f"{LABEL} {EXPLANATION}")
    assert read(outcome.issue_path)["spec"]["diagnosis"] == outcome.diagnosis
    assert [c.role for c in runner.calls] == [Role.DIAGNOSIS]
    [posted] = webhook.requests
    assert posted.method == "POST"
    assert str(outcome.issue_path) in posted.body["text"]
    assert events.kinds() == ["diagnosis", ISSUE_EVENT, NOTIFIED_EVENT]


def test_rerun_adds_no_row_issue_diagnosis_or_notification(
    config: FactoryConfig,
    make: sessionmaker[Session],
    plan: JiraPlan,
    webhook: FakeWebhookState,
) -> None:
    runner = FakeAgentRunner({(CONVERT, Role.DIAGNOSIS, 1): done(DIAGNOSIS_OUTPUT)})
    sink = flow(config, make, plan, runner=runner)
    first = sink.run(request())
    before = first.issue_path.read_bytes()
    second = sink.run(request())

    assert second == first
    assert first.issue_path.read_bytes() == before
    assert len(escalation_rows(make)) == 1
    assert len(issue_files(config)) == 1
    assert len(runner.calls) == 1
    assert len(webhook.requests) == 1


def test_a_second_escalation_of_the_task_gets_its_own_row_issue_and_notification(
    config: FactoryConfig, make: sessionmaker[Session], plan: JiraPlan
) -> None:
    steps = Steps()
    sink = flow(config, make, plan, steps)
    sink(request(1))
    sink(request(2))

    assert len(escalation_rows(make)) == 2
    assert len(issue_files(config)) == 2
    assert steps.order.count("notify") == 2


def test_a_question_reuses_the_imported_row(
    config: FactoryConfig, make: sessionmaker[Session], plan: JiraPlan
) -> None:
    ctx = context(make)
    qid = str(uuid.uuid4())
    with make() as db, db.begin():
        db.add(
            Escalation(
                id=uuid.UUID(qid),
                run_id=ctx.run_id,
                story_id=ctx.story_id,
                task_id=ctx.task_id,
                stop_code=StopCode.MISSING_INFO,
                ids=["BR-01"],
                question="Which rounding does BR-01 mean?",
                options=["half up", "half even"],
            )
        )
    req = request(
        code=StopCode.MISSING_INFO,
        question_id=qid,
        details={"ids": ["BR-01"], "options": ["half up", "half even"]},
    )
    outcome = flow(config, make, plan, Steps()).run(req)

    [row] = escalation_rows(make)
    assert row.id == uuid.UUID(qid)
    assert row.issue_ref == str(outcome.issue_path)
    spec = read(outcome.issue_path)["spec"]
    assert spec["options"] == ["half up", "half even"]
    assert spec["source_docs"] == ["BR-01"]


def test_a_question_without_its_row_raises(
    config: FactoryConfig, make: sessionmaker[Session], plan: JiraPlan
) -> None:
    req = request(code=StopCode.MISSING_INFO, question_id=str(uuid.uuid4()))
    with pytest.raises(EscalationFlowError, match="no escalations row"):
        flow(config, make, plan, Steps()).run(req)


# --- failures --------------------------------------------------------------------------


def test_a_diagnosis_that_raises_still_writes_the_issue(
    config: FactoryConfig, make: sessionmaker[Session], plan: JiraPlan
) -> None:
    steps = Steps()
    steps.diagnose_error = RuntimeError("runner exploded")
    events = Events()
    outcome = flow(config, make, plan, steps, events).run(request())

    assert outcome.diagnosis.startswith(f"{LABEL} not available")
    assert "runner exploded" in read(outcome.issue_path)["spec"]["diagnosis"]
    assert events.kinds() == [DIAGNOSIS_FAILED_EVENT, ISSUE_EVENT, NOTIFIED_EVENT]
    assert steps.order == ["diagnose", "issue", "notify"]


def test_a_failed_diagnosis_session_still_writes_the_issue(
    config: FactoryConfig, make: sessionmaker[Session], plan: JiraPlan
) -> None:
    failed = SessionResult(status=SessionStatus.FAILED, model="fake-model")
    runner = FakeAgentRunner({(CONVERT, Role.DIAGNOSIS, 1): failed})
    outcome = flow(config, make, plan, runner=runner).run(request())

    assert "not available" in read(outcome.issue_path)["spec"]["diagnosis"]
    assert escalation_rows(make)[0].issue_ref == str(outcome.issue_path)


def test_a_failed_notification_keeps_the_issue_and_a_rerun_sends_it(
    config: FactoryConfig, make: sessionmaker[Session], plan: JiraPlan
) -> None:
    steps = Steps()
    steps.fail_notify = NotificationError("the notification webhook answered HTTP 500")
    events = Events()
    sink = flow(config, make, plan, steps, events)
    outcome = sink.run(request())

    assert not outcome.notified
    assert escalation_rows(make)[0].issue_ref == str(outcome.issue_path)
    assert events.kinds()[-1] == NOTIFICATION_FAILED_EVENT
    assert not notification_path(config, RUN_ID, request().escalation_id).exists()

    steps.fail_notify = None
    assert sink.run(request()).notified
    sink.run(request())
    assert steps.order.count("notify") == 2  # the failure, then one send; none after
    assert steps.order.count("issue") == 3  # each call returns the kept file


def test_the_real_webhook_failing_is_tolerated(
    config: FactoryConfig,
    make: sessionmaker[Session],
    plan: JiraPlan,
    webhook: FakeWebhookState,
) -> None:
    webhook.status = 502
    events = Events()
    sink = EscalationFlow(
        config,
        make,
        context(make),
        plan,
        FakeAgentRunner({}),
        on_event=events,
        diagnose=Steps().diagnose,
    )
    result = sink.run(request())

    assert not result.notified
    assert result.issue_path.is_file()
    [(_kind, message, _data)] = [e for e in events.items if e[0] == NOTIFICATION_FAILED_EVENT]
    assert "HTTP 502" in message and webhook.url not in message


def test_no_webhook_sends_nothing_and_says_so(
    tmp_path: Path, make: sessionmaker[Session], plan: JiraPlan
) -> None:
    config = make_config(tmp_path / "unset")
    events = Events()
    sink = EscalationFlow(
        config,
        make,
        context(make),
        plan,
        FakeAgentRunner({}),
        on_event=events,
        diagnose=Steps().diagnose,
    )
    outcome = sink.run(request())

    assert not outcome.notified
    assert outcome.issue_path.is_file()
    assert NOTIFICATION_SKIPPED_EVENT in events.kinds()
    assert not notification_path(config, RUN_ID, request().escalation_id).exists()


def test_an_issue_that_cannot_be_written_raises_and_a_rerun_writes_it(
    config: FactoryConfig, make: sessionmaker[Session], plan: JiraPlan
) -> None:
    steps = Steps()
    steps.fail_issue = GithubUnavailableError("GitHub issue call on acme/app failed: HTTP 401")
    events = Events()
    sink = flow(config, make, plan, steps, events)
    with pytest.raises(GithubUnavailableError) as raised:
        sink.run(request())

    signal = from_error(raised.value)
    assert signal is not None and signal.code == StopCode.PERMISSION
    assert events.kinds()[-1] == ISSUE_FAILED_EVENT
    [row] = escalation_rows(make)
    assert row.issue_ref is None
    assert "notify" not in steps.order

    steps.fail_issue = None
    outcome = sink.run(request())
    assert escalation_rows(make)[0].issue_ref == str(outcome.issue_path)
    assert steps.order == ["diagnose", "issue", "diagnose", "issue", "notify"]


def test_live_mode_records_the_github_issue_and_notifies_with_its_url(
    tmp_path: Path, make: sessionmaker[Session], plan: JiraPlan
) -> None:
    with fake_github() as gh, fake_webhook() as hook:
        config = make_config(
            tmp_path,
            {"GITHUB_TOKEN": TOKEN, "NOTIFY_WEBHOOK_URL": hook.url},
            app_repo=REPO,
            github={"dry_run": False},
        )
        repo = open_repo(config, base_url=gh.base_url, retry=0, throttle=False)

        def create(spec: IssueSpec, cfg: FactoryConfig) -> Path:
            return create_escalation_issue(spec, cfg, repo=repo)

        sink = EscalationFlow(
            config,
            make,
            context(make),
            plan,
            FakeAgentRunner({}),
            diagnose=Steps().diagnose,
            create_issue=create,
        )
        outcome = sink.run(request())
        sink.run(request())

        github = read(outcome.issue_path)["github"]
        assert escalation_rows(make)[0].issue_ref == str(outcome.issue_path)
        assert len(gh.issues) == 1
        [posted] = hook.requests
        assert github["url"] in posted.body["text"]


# --- what was tried and blocked work ------------------------------------------------------


def _write(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def _session_file(rpi: Path, step: str, n: int, role: str, status: str = "done") -> None:
    _write(
        rpi / f"{step}-{n}.json",
        {
            "step": step,
            "session": n,
            "role": role,
            "model": {"tier": "moderate"},
            "result": {"status": status, "stop_reason": None},
        },
    )


def test_what_was_tried_has_one_entry_per_failed_test_run(
    config: FactoryConfig, make: sessionmaker[Session]
) -> None:
    rpi = config.rpi_dir(RUN_ID, STORY, CONVERT)
    for n in (1, 2, 10):
        _write(
            rpi / f"tests-attempt-{n}.json",
            {"log": f"logs/{STORY}/{CONVERT}.attempt-{n}.log", "passed": False, "failures": []},
        )
    _write(rpi / "tests-attempt-11.json", {"log": "x", "passed": True, "failures": []})
    _write(rpi / "tests-baseline.json", {"log": "b", "passed": False, "failures": []})
    _session_file(rpi, "implement", 1, "implementer")
    record = database_attempt_recorder(make, context(make).task_id)  # type: ignore[arg-type]
    for n in (1, 2, 10):
        record("test @AC-001:unit", "f" * 64, f"attempt-{n}")
        record("check lint", "e" * 64, f"attempt-{n}")

    checks = failed_checks(make, context(make).task_id)
    entries = what_was_tried(config, request(), checks)

    assert [e.split(":")[0] for e in entries] == ["attempt-1", "attempt-2", "attempt-10"]
    assert entries[0] == (
        "attempt-1: implemented the plan; the test run failed 2 check(s): "
        f"check lint, test @AC-001:unit (log: logs/{STORY}/{CONVERT}.attempt-1.log)"
    )


def test_what_was_tried_reads_failures_from_the_test_run_without_attempts_rows(
    config: FactoryConfig,
) -> None:
    rpi = config.rpi_dir(RUN_ID, STORY, CONVERT)
    _write(
        rpi / "tests-attempt-1.json",
        {
            "log": "l1",
            "passed": False,
            "failures": [{"kind": "test", "name": "@AC-002:unit", "fingerprint": "a"}],
        },
    )
    assert what_was_tried(config, request(), {}) == [
        "attempt-1: implemented the plan; the test run failed 1 check(s): test @AC-002:unit"
        " (log: l1)"
    ]


def test_what_was_tried_lists_sessions_when_no_test_run_failed(config: FactoryConfig) -> None:
    rpi = config.rpi_dir(RUN_ID, STORY, CONVERT)
    _session_file(rpi, "critique", 1, "critic")
    _session_file(rpi, "plan", 2, "planner")
    _session_file(rpi, "plan", 1, "planner")
    _session_file(rpi, "research", 1, "researcher", status="failed")
    _write(rpi / "revision-1-critic.json", {"findings": [{"cites": "BR-01", "text": "Round up."}]})
    _write(rpi / "tests-baseline.json", {"log": "b", "passed": False, "failures": []})
    fp = revision_fingerprint([{"cites": "BR-01", "text": "Round up."}])[:12]

    assert what_was_tried(config, request(code=StopCode.CONFLICT), {}) == [
        f"plan round 1: the critic asked for a revision (fingerprint {fp}): BR-01: Round up.",
        "research session 1 (researcher, moderate tier): ended failed",
        "plan session 1 (planner, moderate tier): ended done",
        "plan session 2 (planner, moderate tier): ended done",
        "critique session 1 (critic, moderate tier): ended done",
    ]


def test_what_was_tried_is_empty_with_no_files(config: FactoryConfig) -> None:
    assert what_was_tried(config, request(), {}) == []


def test_blocked_work_follows_blockers_through_other_tasks(plan: JiraPlan) -> None:
    from dataclasses import replace

    extra = replace(plan.tasks[-1], key="SMOKE-9", id="9", depends_on=(AUDIT,))
    bigger = replace(plan, tasks=(*plan.tasks, extra))

    assert blocked_work(plan, CONVERT, STORY) == [AUDIT, STORY]
    assert blocked_work(bigger, CONVERT, STORY) == [AUDIT, "SMOKE-9", STORY]
    assert blocked_work(plan, AUDIT, STORY) == [STORY]
    assert blocked_work(plan, "SMOKE-77", "OTHER-1") == ["OTHER-1"]


def test_blocked_stories_are_listed_in_plan_order(plan: JiraPlan) -> None:
    from dataclasses import replace

    first = replace(plan.stories[0], key="SMOKE-0", id="0")
    other = replace(plan.tasks[-1], key="SMOKE-8", id="8", story_key="SMOKE-0", depends_on=(AUDIT,))
    bigger = replace(plan, stories=(first, *plan.stories), tasks=(*plan.tasks, other))

    assert blocked_work(bigger, AUDIT, STORY) == ["SMOKE-8", "SMOKE-0", STORY]


# --- the smoke pack: a stuck task to its issue -----------------------------------------------


class FailingTests:
    """Lint, typecheck, and build pass; every test command fails with the same error."""

    def __init__(self) -> None:
        self.commands: list[ContainerCommand] = []

    def run(self, command: ContainerCommand) -> ContainerOutput:
        self.commands.append(command)
        # ``PYTHONPATH=src python -m pytest <tagged files> -k <name>`` (decision 0084)
        if command.script.startswith("PYTHONPATH=src python -m pytest ") and (
            " -k " in command.script
        ):
            name = command.script.rsplit(" -k ", 1)[1]
            return ContainerOutput(1, f"FAILED tests/test_tempconv.py::test_{name} - ImportError\n")
        return ContainerOutput(0, "ok\n")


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
#: Three implement sessions whose edits never make the tests pass, then the diagnosis.
STUCK_SCRIPTS: dict[tuple[str, Role, int], SessionResult | FakeSession] = {
    (CONVERT, Role.RESEARCHER, 1): done(NOTE),
    (CONVERT, Role.PLANNER, 1): done(PLAN),
    (CONVERT, Role.CRITIC, 1): done(PASS),
    **{
        (CONVERT, Role.IMPLEMENTER, n): FakeSession(
            done(), edits={"src/tempconv/__init__.py": f"# try {n}\n"}
        )
        for n in (1, 2, 3)
    },
    (CONVERT, Role.PLANNER, 2): done(PLAN),
    (CONVERT, Role.CRITIC, 2): done(PASS),
    (CONVERT, Role.DIAGNOSIS, 1): done(DIAGNOSIS_OUTPUT),
}


def test_smoke_task_failing_three_times_ends_with_one_issue(
    config: FactoryConfig,
    make: sessionmaker[Session],
    plan: JiraPlan,
    webhook: FakeWebhookState,
) -> None:
    task = next(t for t in plan.tasks if t.key == CONVERT)
    ensure_app_clone(config)
    snapshot = snapshot_pack(config.pack_path, config)
    worktree = create_worktree(RUN_ID, STORY, config, summary="Convert temperatures")
    runner = FakeAgentRunner(STUCK_SCRIPTS, workdir=worktree)
    ctx_ids = context(make)
    assert ctx_ids.task_id is not None
    events = Events()
    sink = EscalationFlow(
        config,
        make,
        ctx_ids,
        plan,
        runner,
        record_sink=database_record_sink(make),
        on_event=events,
    )
    ctx = RpiContext(
        config=config,
        index=build_spec_index(config.pack_path),
        task=task,
        runner=runner,
        worktree=worktree,
        pack_snapshot=snapshot,
        executor=FailingTests(),
        on_event=events,
        on_attempt=database_attempt_recorder(make, ctx_ids.task_id),
        on_escalation=sink,
    )
    nodes = make_rpi_nodes(ctx)
    graph = compile_rpi_graph(nodes, checkpointer=InMemorySaver())
    thread: RunnableConfig = {
        "configurable": {"thread_id": f"{RUN_ID}:{CONVERT}"},
        "recursion_limit": 200,
    }
    final = graph.invoke(new_rpi_state(RUN_ID, STORY, CONVERT), thread)

    assert final["status"] == "escalated"
    assert final["stop_code"] == "STUCK-RETRY-LIMIT"
    assert final["test_runs"] == 3
    ident = final["escalation_id"]
    assert ident == escalation_id(RUN_ID, CONVERT, 1)

    [row] = escalation_rows(make)
    path = config.runs_dir(RUN_ID) / "github" / "issues" / f"{ident}.json"
    assert issue_files(config) == [path]
    assert row.issue_ref == str(path)
    spec = read(path)["spec"]
    assert spec["stop_code"] == "STUCK-RETRY-LIMIT"
    assert [e.split(":")[0] for e in spec["what_was_tried"]] == [
        "attempt-1",
        "attempt-2",
        "attempt-3",
    ]
    assert all("3 check(s)" in e for e in spec["what_was_tried"])
    assert AUDIT in spec["blocked_work"]
    assert spec["diagnosis"].startswith(f"{LABEL} {EXPLANATION}")
    assert [c.role for c in runner.calls].count(Role.DIAGNOSIS) == 1
    assert outcome_path(config, sink_request(final)).is_file()
    [posted] = webhook.requests
    assert str(path) in posted.body["text"]
    with make() as db:
        assert db.scalar(select(func.count()).select_from(Attempt)) == 9
        diagnosis_records = db.scalars(
            select(SessionRecordRow).where(SessionRecordRow.role == Role.DIAGNOSIS)
        ).all()
    assert len(diagnosis_records) == 1

    # Rerun the escalate node from the state it ran on: nothing new.
    before_escalate = next(s for s in graph.get_state_history(thread) if s.next == ("escalate",))
    issue_bytes = path.read_bytes()
    update = nodes["escalate"](before_escalate.values)  # type: ignore[arg-type]

    assert update["status"] == "escalated" and update["escalation_id"] == ident
    assert len(escalation_rows(make)) == 1
    assert issue_files(config) == [path] and path.read_bytes() == issue_bytes
    assert [c.role for c in runner.calls].count(Role.DIAGNOSIS) == 1
    assert len(webhook.requests) == 1
    with make() as db:
        assert (
            len(
                db.scalars(
                    select(SessionRecordRow).where(SessionRecordRow.role == Role.DIAGNOSIS)
                ).all()
            )
            == 1
        )


def sink_request(final: dict[str, Any]) -> EscalationRequest:
    """The request the ``escalate`` node handed on, rebuilt from the final state."""
    return EscalationRequest(
        escalation_id=str(final["escalation_id"]),
        run_id=RUN_ID,
        story_key=STORY,
        task_key=CONVERT,
        step=final["stop_step"] or "",
        code=StopCode(final["stop_code"]),
        reason=final["stop_reason"] or "",
        detector=final["stop_detector"] or "",
        details=final["stop_details"],
        question_id=final["question_id"],
    )


def test_what_was_tried_lists_every_planning_round_with_its_fingerprint(
    config: FactoryConfig,
) -> None:
    """A revise cap's retry history (decision 0086): rounds in order, same failure = same
    fingerprint, the varying parts of a finding normalised away."""
    rpi = config.rpi_dir(RUN_ID, STORY, CONVERT)
    same = [
        {"cites": "plan-structure", "text": "plan file src/a.py is not one of the task's files"}
    ]
    for n in (1, 2, 10):
        _write(rpi / f"revision-{n}-structure.json", {"findings": same})
    _write(rpi / "revision-3-owner.json", {"findings": [{"cites": "owner", "text": "Split it."}]})
    _write(rpi / "revision-x-critic.json", {"findings": []})  # not a revision file name

    entries = what_was_tried(config, request(code=StopCode.RETRY_LIMIT), {})

    fp = revision_fingerprint(same)[:12]
    owner = revision_fingerprint([{"cites": "owner", "text": "Split it."}])[:12]
    assert entries == [
        f"plan round 1: the plan structure check asked for a revision (fingerprint {fp}): "
        "plan-structure: plan file src/a.py is not one of the task's files",
        f"plan round 2: the plan structure check asked for a revision (fingerprint {fp}): "
        "plan-structure: plan file src/a.py is not one of the task's files",
        f"plan round 3: the owner asked for a revision (fingerprint {owner}): owner: Split it.",
        f"plan round 10: the plan structure check asked for a revision (fingerprint {fp}): "
        "plan-structure: plan file src/a.py is not one of the task's files",
    ]
    assert revision_fingerprint(same) != revision_fingerprint([])
    order = [{"cites": "B", "text": "y"}, {"cites": "A", "text": "x"}]
    assert revision_fingerprint(order) == revision_fingerprint(order[::-1])
