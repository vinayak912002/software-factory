"""Stop-code detection and routing to the ``escalate`` node (brief §7.10; decision 0044).

Every chain test runs the real RPI graph from ``compile_rpi_graph`` with a
:class:`FakeAgentRunner` and scripted test containers (the harness of
``test_rpi_chain``), then checks the stop code, that the ``escalate`` node ran, and what
it handed to ``on_escalation``.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import test_rpi_chain as chain
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import Engine, create_engine, event, select
from sqlalchemy.orm import Session, sessionmaker
from test_rpi_chain import (
    BAD_PLAN,
    FAILED,
    IMPLEMENTED,
    KEY,
    PASS,
    PLAN,
    REVISE,
    RUN,
    STORY,
    Harness,
    block,
    done,
    make_task,
    scripts,
)

from factory.agents.fake_runner import FakeSession
from factory.agents.openhands_runner import BudgetExhaustedError
from factory.agents.proxy_keys import ProxyUnavailableError
from factory.agents.runner import SessionResult
from factory.checks.plan_checks import DriftFinding
from factory.config import FactoryConfig
from factory.db import metadata
from factory.db.models import Attempt, Escalation, Risk, Role, SessionStatus, StopCode
from factory.db.models import Run as RunRow
from factory.db.models import Story as StoryRow
from factory.db.models import Task as TaskRow
from factory.escalation.questions import (
    ImportResult,
    Question,
    QuestionContext,
    import_questions,
    questions_dir,
    write_question_file,
)
from factory.escalation.stop_codes import (
    ERROR_STOP_CODES,
    GUARD_STOP_CODES,
    HYGIENE_GUARD_RULES,
    STOP_CODES,
    EscalationRequest,
    EscalationSink,
    InfrastructureUnavailableError,
    LimitReachedError,
    StopSignal,
    database_attempt_recorder,
    database_escalation_sink,
    escalation_id,
    from_drift,
    from_error,
    from_guard_blocks,
    from_questions,
    from_verdict,
    retry_limit,
    should_escalate,
)
from factory.graph.builder import compile_rpi_graph, next_rpi_step
from factory.rpi.nodes import (
    RPI_NODES,
    RPI_STEPS,
    RpiContext,
    RpiState,
    make_rpi_nodes,
    new_rpi_state,
    validate_rpi_state,
)
from factory.rpi.schemas import CritiqueVerdict
from factory.rpi.test_runner import ContainerCommand, ContainerOutput
from factory.spec import SpecIndex, build_spec_index

R, P, C, IM = Role.RESEARCHER, Role.PLANNER, Role.CRITIC, Role.IMPLEMENTER
FP = "a" * 64


# --- fixtures (the same pack and worktree as test_rpi_chain) ---------------------------


@pytest.fixture
def pack(tmp_path: Path) -> Path:
    build = tmp_path / "pack" / "build-input"
    build.mkdir(parents=True)
    for name, text in {
        "02-business-rules.md": chain.RULES,
        "03-acceptance-criteria.md": chain.CRITERIA,
        "06-technical-design.md": chain.DESIGN,
        "10-autonomy-policy.md": chain.POLICY,
    }.items():
        (build / name).write_text(text, encoding="utf-8")
    return tmp_path / "pack"


@pytest.fixture
def config(tmp_path: Path, pack: Path) -> FactoryConfig:
    return chain.make_config(tmp_path, pack)


@pytest.fixture
def index(pack: Path) -> SpecIndex:
    return build_spec_index(pack)


@pytest.fixture
def dirs(config: FactoryConfig) -> tuple[Path, Path]:
    worktree = config.worktrees_dir(RUN) / STORY
    (worktree / "src").mkdir(parents=True)
    (worktree / "src" / "cache.rs").write_text("// cache\n", encoding="utf-8")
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


def _task_row(engine: Engine) -> QuestionContext:
    with sessionmaker(engine)() as session, session.begin():
        task = TaskRow(
            story=StoryRow(run=RunRow(), jira_key=STORY, title="s"),
            jira_key=KEY,
            title="t",
            risk=Risk.LOW,
        )
        session.add(task)
        session.flush()
        return QuestionContext(task.story.run_id, task.story_id, task.id)


# --- harness --------------------------------------------------------------------------


class Escalations(Harness):
    """The chain harness plus the stop-code seams; records every escalation request."""

    def __init__(self, *args: Any, sink: EscalationSink | None = None, **ctx: Any) -> None:
        super().__init__(*args)
        self.requests: list[EscalationRequest] = []

        def on_escalation(request: EscalationRequest) -> None:
            self.requests.append(request)
            if sink is not None:
                sink(request)

        self.rebuild(on_escalation=on_escalation, **ctx)

    def rebuild(self, **ctx: Any) -> None:
        self.ctx = RpiContext(**{**self.ctx.__dict__, **ctx})
        self.graph = compile_rpi_graph(make_rpi_nodes(self.ctx), checkpointer=InMemorySaver())

    def visited(self) -> list[str]:
        """Node names in run order, read from the checkpoint history."""
        history = list(self.graph.get_state_history(self.thread))[::-1]
        return [step for snap in history for step in snap.next]

    def escalated(self, code: StopCode) -> RpiState:
        final = self.start()
        assert final["status"] == "escalated"
        assert final["stop_code"] == code.value
        assert final["step"] == "escalate"
        assert self.visited()[-1] == "escalate"
        (request,) = self.requests
        assert request.code == code
        assert request.escalation_id == final["escalation_id"]
        assert request.step == final["stop_step"]
        assert final["escalations"] == 1
        escalated = [e for e in self.events if e[0] == "rpi_task_escalated"]
        assert [e[2]["stop_code"] for e in escalated] == [code.value]
        assert escalated[0][2]["step"] == final["stop_step"]
        return final


def _guarded(guard: str, rule: str = "blocked") -> SessionResult:
    block_record = {
        "guard": guard,
        "rule": rule,
        "reason": f"[guard_{guard}] {rule}",
        "paths": [],
        "tool_name": "terminal",
        "tool_input": {"command": "x"},
        "action_id": "a1",
    }
    return done().model_copy(update={"guard_blocks": [block_record]})


def _question(config: FactoryConfig, code: StopCode, ids: tuple[str, ...]) -> uuid.UUID:
    folder = questions_dir(config.rpi_dir(RUN, STORY, KEY))
    question = Question(code, ids, "Which one applies?", ("one", "other"))
    return write_question_file(folder, question).escalation_id


def _ask_before(
    config: FactoryConfig, role: Role, code: StopCode, ids: tuple[str, ...], raised: list[uuid.UUID]
) -> Any:
    def ask(session_role: Role, attempt: int) -> None:
        if session_role == role and attempt == 1:
            raised.append(_question(config, code, ids))

    return ask


# --- the enum and the pure detectors ---------------------------------------------------


def test_stop_codes_are_the_seven_of_the_brief() -> None:
    assert [c.value for c in STOP_CODES] == [
        "STUCK-MISSING-INFO",
        "STUCK-CONFLICT",
        "STUCK-RETRY-LIMIT",
        "STUCK-LIMIT",
        "STUCK-PERMISSION",
        "STUCK-POLICY",
        "STUCK-SAFETY",
    ]
    assert {c.name for c in StopCode} == {
        "MISSING_INFO",
        "CONFLICT",
        "RETRY_LIMIT",
        "LIMIT",
        "PERMISSION",
        "POLICY",
        "SAFETY",
    }


@pytest.mark.parametrize(("count", "stops"), [(0, False), (2, False), (3, True), (4, True)])
def test_retry_limit_at_attempts_per_check(count: int, stops: bool) -> None:
    signal = retry_limit(count, 3, "lint failed")
    assert (signal is not None) is stops
    if signal is not None:
        assert signal.code == StopCode.RETRY_LIMIT and signal.details == {
            "count": count,
            "limit": 3,
        }


@pytest.mark.parametrize(
    ("guard", "code"),
    [
        ("secrets", StopCode.SAFETY),
        ("network", StopCode.POLICY),
        ("package", StopCode.POLICY),
        ("edit", StopCode.POLICY),
        ("tests_run", StopCode.POLICY),
        ("unknown", StopCode.SAFETY),
    ],
)
def test_guard_block_codes(guard: str, code: StopCode) -> None:
    signal = from_guard_blocks(_guarded(guard).guard_blocks)
    assert signal is not None and signal.code == code and signal.detector == "guard"


def test_every_guard_has_a_code() -> None:
    from factory.agents.guard_checks import GUARDS
    from factory.agents.verifier_guard import GUARD as VERIFIER_GUARD

    # The builder guards, plus the verifier's own (decision 0087).
    assert set(GUARD_STOP_CODES) == set(GUARDS) | {VERIFIER_GUARD}
    assert GUARD_STOP_CODES[VERIFIER_GUARD] == StopCode.SAFETY


def test_safety_block_wins_and_no_block_is_no_stop() -> None:
    blocks = [*_guarded("package").guard_blocks, *_guarded("secrets").guard_blocks]
    signal = from_guard_blocks(blocks)
    assert signal is not None and signal.code == StopCode.SAFETY
    assert "guard_secrets" in signal.reason and len(signal.details["blocks"]) == 2
    assert from_guard_blocks([]) is None


@pytest.mark.parametrize("rule", sorted(HYGIENE_GUARD_RULES))
def test_a_hygiene_block_alone_is_no_stop(rule: str) -> None:
    assert from_guard_blocks(_guarded("edit", rule).guard_blocks) is None


def test_hygiene_blocks_are_left_out_of_a_real_stop() -> None:
    blocks = [
        *_guarded("edit", "cd-outside-subshell").guard_blocks,
        *_guarded("package", "package-install").guard_blocks,
    ]
    signal = from_guard_blocks(blocks)
    assert signal is not None and signal.code == StopCode.POLICY
    assert [b["rule"] for b in signal.details["blocks"]] == ["package-install"]
    assert signal.reason.startswith("1 tool call(s) blocked")


def test_hygiene_rules_are_what_the_guards_emit() -> None:
    from factory.agents.guard_checks import GuardPolicy, check

    policy = GuardPolicy(
        workspace="/workspace",
        editable=("src/a.py",),
        tests_locked=True,
        block_test_runs=True,
        allowed_hosts=("llm-proxy",),
    )
    term = {"command": "", "is_input": False, "timeout": None, "reset": False}
    emitted = set()
    for guard, command in (
        ("edit", "cd /workspace && ls"),
        ("tests_run", "python -m pytest"),
        ("edit", 'for f in src/a.py; do echo x > "$f"; done'),  # decision 0143
    ):
        block = check(guard, policy, "terminal", {**term, "command": command})
        assert block is not None
        emitted.add(block.rule)
    scratch = {"command": "create", "path": "/workspace/src/a.py.new", "file_text": "x"}
    block = check("edit", policy, "file_editor", scratch)  # decision 0143: #59's scratch copy
    assert block is not None
    emitted.add(block.rule)
    assert emitted == HYGIENE_GUARD_RULES


@pytest.mark.parametrize(
    "rule", ["outside-workspace", "tests-locked", "package-install", "secret-file", "git-dir"]
)
def test_out_of_scope_and_sensitive_blocks_still_stop(rule: str) -> None:
    """Decision 0143 moved only ``outside-plan`` and ``dynamic-path``."""
    assert rule not in HYGIENE_GUARD_RULES
    assert from_guard_blocks(_guarded("edit", rule).guard_blocks) is not None


class _ClaimsRetryLimitError(Exception):
    stop_code = StopCode.RETRY_LIMIT


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (ProxyUnavailableError("proxy down"), StopCode.PERMISSION),
        (InfrastructureUnavailableError("registry down"), StopCode.PERMISSION),
        (BudgetExhaustedError("no budget"), StopCode.LIMIT),
        (LimitReachedError("story over 90 minutes"), StopCode.LIMIT),
        (_ClaimsRetryLimitError("not allowed from an error"), None),
        (RuntimeError("plain"), None),
    ],
)
def test_errors_carry_only_permission_and_limit(error: Exception, code: StopCode | None) -> None:
    signal = from_error(error)
    assert (signal.code if signal else None) == code
    assert {StopCode.PERMISSION, StopCode.LIMIT} == ERROR_STOP_CODES


def test_drift_names_the_task_or_its_acs_only() -> None:
    task = make_task()
    mine = DriftFinding("STUCK-MISSING-INFO", KEY, "cites BR-09, which the pack lacks")
    my_ac = DriftFinding("STUCK-MISSING-INFO", "AC-001", "AC-001 left the pack")
    other = DriftFinding("STUCK-MISSING-INFO", "AC-002", "no task cites AC-002")
    assert from_drift([other], task) is None
    for findings in ([mine], [my_ac], [mine, other]):
        signal = from_drift(findings, task)
        assert signal is not None and signal.code == StopCode.MISSING_INFO
        assert "AC-002" not in signal.reason


@pytest.mark.parametrize(
    "code", [StopCode.MISSING_INFO, StopCode.CONFLICT, StopCode.POLICY, StopCode.SAFETY]
)
def test_verdict_block_gives_its_code(code: StopCode) -> None:
    signal = from_verdict(CritiqueVerdict.model_validate(block(code)))
    assert signal is not None and signal.code == code and signal.detector == "critic"
    for other in (PASS, REVISE):
        assert from_verdict(CritiqueVerdict.model_validate(other)) is None


def test_questions_folder(tmp_path: Path) -> None:
    folder = tmp_path / "questions"
    known = {"AC-001", "BR-01"}.__contains__
    assert from_questions(folder, {}, known) is None  # no folder

    first = write_question_file(folder, Question(StopCode.MISSING_INFO, ("AC-001",), "q?", ()))
    signal = from_questions(folder, {}, known)
    assert signal is not None and signal.code == StopCode.MISSING_INFO
    assert signal.question_id == str(first.escalation_id) and signal.detector == "question"
    assert from_questions(folder, {first.escalation_id: "Answer: 7"}, known) is None

    write_question_file(folder, Question(StopCode.CONFLICT, ("AC-001", "BR-09"), "q?", ()))
    signal = from_questions(folder, {first.escalation_id: "Answer: 7"}, known)
    assert signal is not None and signal.code == StopCode.SAFETY  # BR-09 is not in the pack
    assert "ID not found: BR-09" in signal.details["files"][0]["problem"]


def test_import_refusals_are_safety(tmp_path: Path) -> None:
    refused = ImportResult(invalid=[("x.json", "x.json: keys must be exactly ...")])
    signal = from_questions(tmp_path / "none", {}, lambda _i: True, refused)
    assert signal is not None and signal.code == StopCode.SAFETY
    assert signal.details["files"] == [{"file": "x.json", "problem": refused.invalid[0][1]}]


def test_should_escalate_only_while_escalating() -> None:
    state = new_rpi_state(RUN, STORY, KEY)
    assert not should_escalate(state)
    for status in ("running", "escalated", "done", "stopped", "awaiting_approval"):
        assert not should_escalate({**state, "status": status})
    assert should_escalate({**state, "status": "escalating"})


def test_escalation_ids_are_stable_per_run_task_and_number() -> None:
    assert escalation_id(RUN, KEY, 1) == escalation_id(RUN, KEY, 1)
    assert (
        len({escalation_id(RUN, KEY, 1), escalation_id(RUN, KEY, 2), escalation_id("r2", KEY, 1)})
        == 3
    )


# --- routing ----------------------------------------------------------------------------


@pytest.mark.parametrize("step", RPI_STEPS)
def test_any_step_routes_an_escalating_task_to_escalate(step: str) -> None:
    state = {**new_rpi_state(RUN, STORY, KEY), "status": "escalating", "next_step": "escalate"}
    assert next_rpi_step(step, state) == "escalate"  # type: ignore[arg-type]


def test_escalate_always_ends_the_chain() -> None:
    state = new_rpi_state(RUN, STORY, KEY)
    for status in ("escalated", "escalating", "running"):
        assert next_rpi_step("escalate", {**state, "status": status}) == "__end__"
    assert (*RPI_STEPS, "escalate") == RPI_NODES


# --- STUCK-RETRY-LIMIT ------------------------------------------------------------------


def test_same_failure_three_times_is_retry_limit(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path]
) -> None:
    script = scripts(plans=[done(PLAN)] * 2, verdicts=[done(PASS)] * 2, implements=3)
    h = Escalations(config, index, dirs, script, ["baseline", "A", "A", "A"])
    final = h.escalated(StopCode.RETRY_LIMIT)
    assert final["stop_step"] == "test_run" and final["stop_detector"] == "retry_limit"
    assert final["stop_reason"] == "the same test failure was seen 3 times"
    assert h.requests[0].details == {"count": 3, "limit": 3}


def test_failed_sessions_three_times_is_retry_limit(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path]
) -> None:
    h = Escalations(config, index, dirs, scripts(research=[FAILED] * 3), ["baseline"])
    final = h.escalated(StopCode.RETRY_LIMIT)
    assert final["stop_step"] == "research" and h.roles() == [R, R, R]


def test_three_revise_verdicts_is_retry_limit(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path]
) -> None:
    script = scripts(plans=[done(PLAN)] * 3, verdicts=[done(REVISE)] * 3)
    h = Escalations(config, index, dirs, script, ["baseline"])
    final = h.escalated(StopCode.RETRY_LIMIT)
    assert final["stop_step"] == "critique" and final["revise_count"] == 3
    assert h.roles() == [R, P, C, P, C, P, C]


def test_two_revises_then_pass_continues(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path]
) -> None:
    script = scripts(plans=[done(PLAN)] * 3, verdicts=[done(REVISE), done(REVISE), done(PASS)])
    h = Escalations(config, index, dirs, script, ["baseline", "pass"])
    final = h.start()
    assert final["status"] == "done" and h.requests == []
    assert "escalate" not in h.visited()


def test_three_invalid_plans_is_retry_limit(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path]
) -> None:
    h = Escalations(config, index, dirs, scripts(plans=[done(BAD_PLAN)] * 3), ["baseline"])
    final = h.escalated(StopCode.RETRY_LIMIT)
    assert final["stop_step"] == "plan_structure_check"


class TwoChecksExecutor(chain.ScriptedExecutor):
    """Like ``ScriptedExecutor``, but ``lint`` fails too, with the same output."""

    def run(self, command: ContainerCommand) -> ContainerOutput:
        output = super().run(command)
        if command.script == "lint" and self.outcomes[self.run_index] not in ("pass", "baseline"):
            return ContainerOutput(1, f"test failed: {self.outcomes[self.run_index]}\n")
        return output


def test_attempts_are_counted_per_check_in_the_attempts_table(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path], engine: Engine
) -> None:
    context = _task_row(engine)
    assert context.task_id is not None
    script = scripts(plans=[done(PLAN)] * 2, verdicts=[done(PASS)] * 2, implements=3)
    h = Escalations(
        config,
        index,
        dirs,
        script,
        ["baseline", "A", "A", "A"],
        on_attempt=database_attempt_recorder(sessionmaker(engine), context.task_id),
    )
    h.executor = TwoChecksExecutor(h.executor.outcomes)
    h.rebuild(executor=h.executor)

    final = h.escalated(StopCode.RETRY_LIMIT)

    # One key per check: the same output under two checks is counted twice, apart.
    assert sorted(final["fingerprint_counts"].values()) == [3, 3]
    assert {k.split(" ", 1)[1] for k in final["fingerprint_counts"]} == {
        "check lint",
        "test @AC-001",
    }
    with Session(engine) as session:
        rows = session.scalars(select(Attempt)).all()
    assert sorted((r.check_name, r.source) for r in rows) == sorted(
        (name, f"attempt-{n}") for name in ("check lint", "test @AC-001") for n in (1, 2, 3)
    )


def test_a_rerun_test_run_counts_nothing_twice(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path], engine: Engine
) -> None:
    context = _task_row(engine)
    assert context.task_id is not None
    recorder = database_attempt_recorder(sessionmaker(engine), context.task_id)
    script = scripts(plans=[done(PLAN)] * 2, verdicts=[done(PASS)] * 2, implements=3)
    h = Escalations(config, index, dirs, script, ["baseline", "A", "A", "A"], on_attempt=recorder)
    h.start()
    before = next(
        validate_rpi_state(s.values)
        for s in h.graph.get_state_history(h.thread)
        if s.next == ("test_run",)
    )
    nodes = make_rpi_nodes(h.ctx)
    first, second = nodes["test_run"](before), nodes["test_run"](before)
    assert first == second
    with Session(engine) as session:
        assert len(session.scalars(select(Attempt)).all()) == 3  # attempt-1..3, once each


# --- critic block: the code it names -------------------------------------------------------


@pytest.mark.parametrize(
    "code", [StopCode.MISSING_INFO, StopCode.CONFLICT, StopCode.POLICY, StopCode.SAFETY]
)
def test_critic_block_escalates_with_its_code(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path], code: StopCode
) -> None:
    h = Escalations(config, index, dirs, scripts(verdicts=[done(block(code))]), ["baseline"])
    final = h.escalated(code)
    assert final["stop_step"] == "critique" and final["stop_detector"] == "critic"
    assert final["stop_reason"] == "a person must decide"
    assert h.roles() == [R, P, C]


def test_critic_pass_reaches_implement(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path]
) -> None:
    h = Escalations(config, index, dirs, scripts(), ["baseline", "pass"])
    final = h.start()
    assert final["status"] == "done" and h.requests == [] and h.roles() == [R, P, C, IM]


# --- STUCK-MISSING-INFO and STUCK-CONFLICT ----------------------------------------------------


def test_drift_finding_escalates_before_any_work(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path]
) -> None:
    finding = DriftFinding("STUCK-MISSING-INFO", KEY, "cites BR-09, which the pack lacks")
    h = Escalations(config, index, dirs, scripts(), ["baseline"], drift_findings=[finding])
    final = h.escalated(StopCode.MISSING_INFO)
    assert final["stop_step"] == "baseline_tests" and final["stop_detector"] == "drift"
    assert h.roles() == [] and h.executor.commands == []


def test_drift_for_another_ac_does_not_stop_the_task(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path]
) -> None:
    other = DriftFinding("STUCK-MISSING-INFO", "AC-002", "no task cites AC-002")
    h = Escalations(config, index, dirs, scripts(), ["baseline", "pass"], drift_findings=[other])
    assert h.start()["status"] == "done"


@pytest.mark.parametrize(
    ("code", "ids"),
    [
        (StopCode.MISSING_INFO, ("AC-001",)),
        (StopCode.CONFLICT, ("BR-01", "AC-001")),
        (StopCode.SAFETY, ("AC-001",)),  # an agent's report that input tried to steer it
        (StopCode.POLICY, ("BR-02",)),
    ],
)
def test_raise_question_escalates_with_its_code(
    config: FactoryConfig,
    index: SpecIndex,
    dirs: tuple[Path, Path],
    engine: Engine,
    code: StopCode,
    ids: tuple[str, ...],
) -> None:
    raised: list[uuid.UUID] = []
    factory = sessionmaker(engine)
    context = _task_row(engine)
    folders: list[Path] = []

    def importer(folder: Path) -> ImportResult:
        folders.append(folder)
        return import_questions(folder, factory, context, lambda _i: True)

    h = Escalations(
        config,
        index,
        dirs,
        scripts(plans=[SessionResult(status=SessionStatus.STOPPED, model="fake-model")]),
        ["baseline"],
        question_importer=importer,
        sink=database_escalation_sink(factory, context),
    )
    h.before_session = _ask_before(config, P, code, ids, raised)

    final = h.escalated(code)

    assert final["question_id"] == str(raised[0]) == final["escalation_id"]
    assert final["stop_step"] == "plan" and final["stop_detector"] == "question"
    assert final["stop_reason"] == "plan session 1 raised a question: Which one applies?"
    # Imported after every session (research and plan), as one escalations row.
    assert folders == [questions_dir(config.rpi_dir(RUN, STORY, KEY))] * 2
    with Session(engine) as session:
        rows = session.scalars(select(Escalation)).all()
    assert [(str(r.id), r.stop_code, r.question) for r in rows] == [
        (str(raised[0]), code, "Which one applies?")
    ]


def test_answered_question_does_not_stop_the_task(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path]
) -> None:
    answered = _question(config, StopCode.MISSING_INFO, ("AC-001",))
    h = Escalations(
        config, index, dirs, scripts(), ["baseline", "pass"], answers={answered: "Answer: 7"}
    )
    assert h.start()["status"] == "done"


# --- STUCK-POLICY and STUCK-SAFETY from guards and question files ---------------------------


@pytest.mark.parametrize(
    ("guard", "code"),
    [("package", StopCode.POLICY), ("network", StopCode.POLICY), ("secrets", StopCode.SAFETY)],
)
def test_guard_block_in_a_done_session_escalates(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path], guard: str, code: StopCode
) -> None:
    script = scripts()
    script[(KEY, IM, 1)] = FakeSession(_guarded(guard), edits=IMPLEMENTED.edits)
    h = Escalations(config, index, dirs, script, ["baseline"])
    final = h.escalated(code)
    assert final["stop_step"] == "implement" and final["stop_detector"] == "guard"
    assert final["stop_details"]["blocks"][0]["guard"] == guard
    assert final["test_runs"] == 0  # no test run after a blocked session


def test_tampered_question_file_is_safety(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path]
) -> None:
    def tamper(role: Role, attempt: int) -> None:
        if role == R:
            folder = questions_dir(config.rpi_dir(RUN, STORY, KEY))
            folder.mkdir(parents=True, exist_ok=True)
            name = uuid.uuid4()
            data = {"escalation_id": str(name), "code": "STUCK-LIMIT", "ids": [], "question": "q"}
            (folder / f"{name}.json").write_text(json.dumps(data), encoding="utf-8")

    h = Escalations(config, index, dirs, scripts(), ["baseline"])
    h.before_session = tamper
    final = h.escalated(StopCode.SAFETY)
    assert final["stop_step"] == "research" and final["stop_detector"] == "invalid_question"


def test_safety_wins_over_a_question(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path]
) -> None:
    raised: list[uuid.UUID] = []
    script = scripts()
    script[(KEY, R, 1)] = _guarded("secrets").model_copy(update={"structured_output": chain.NOTE})
    h = Escalations(config, index, dirs, script, ["baseline"])
    h.before_session = _ask_before(config, R, StopCode.MISSING_INFO, ("AC-001",), raised)
    final = h.escalated(StopCode.SAFETY)
    assert final["question_id"] is None and final["stop_detector"] == "guard"


# --- STUCK-PERMISSION and STUCK-LIMIT ----------------------------------------------------------


def _raise_on(role: Role, error: Exception) -> Any:
    def hook(session_role: Role, attempt: int) -> None:
        if session_role == role:
            raise error

    return hook


@pytest.mark.parametrize(
    ("role", "error", "code"),
    [
        (P, ProxyUnavailableError("LLM proxy unavailable after 3 attempts"), StopCode.PERMISSION),
        (IM, BudgetExhaustedError("no budget left for a session on task PROJ-3"), StopCode.LIMIT),
    ],
)
def test_runner_errors_escalate_with_their_code(
    config: FactoryConfig,
    index: SpecIndex,
    dirs: tuple[Path, Path],
    role: Role,
    error: Exception,
    code: StopCode,
) -> None:
    h = Escalations(config, index, dirs, scripts(), ["baseline"])
    h.before_session = _raise_on(role, error)
    final = h.escalated(code)
    assert final["stop_reason"] == str(error) and final["stop_detector"] == "error"
    assert final["stop_step"] == ("plan" if role == P else "implement")


def test_unrelated_errors_are_not_stop_codes(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path]
) -> None:
    h = Escalations(config, index, dirs, scripts(), ["baseline"])
    h.before_session = _raise_on(P, RuntimeError("bug"))
    with pytest.raises(RuntimeError, match="bug"):
        h.start()
    assert h.requests == []


def test_infrastructure_check_escalates_with_permission(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path]
) -> None:
    def registry(state: Any) -> StopSignal | None:
        if state["sessions"].get("plan"):
            raise InfrastructureUnavailableError("package registry unreachable after 3 tries")
        return None

    h = Escalations(config, index, dirs, scripts(), ["baseline"], stop_checks=[registry])
    final = h.escalated(StopCode.PERMISSION)
    assert final["stop_step"] == "plan_structure_check"
    assert h.roles() == [R, P]


@pytest.mark.parametrize(
    ("after", "reason"),
    [
        ("research", "story PROJ-2 ran past story_minutes (90)"),
        ("critique", "run budget reached 90% of budget_usd"),
        ("implement", "task PROJ-3 reached task_budget_usd"),
    ],
)
def test_limit_checks_escalate_with_limit(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path], after: str, reason: str
) -> None:
    def limit(state: Any) -> StopSignal | None:
        if state["sessions"].get(after):
            return StopSignal(StopCode.LIMIT, reason, "check")
        return None

    h = Escalations(config, index, dirs, scripts(), ["baseline", "pass"], stop_checks=[limit])
    final = h.escalated(StopCode.LIMIT)
    assert final["stop_reason"] == reason and final["stop_detector"] == "check"
    assert final["sessions"].get(after) == 1  # the step that ran is kept


def test_limit_reached_raised_by_a_check(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path]
) -> None:
    def timer(state: Any) -> StopSignal | None:
        raise LimitReachedError("run past run_hours")

    h = Escalations(config, index, dirs, scripts(), ["baseline"], stop_checks=[timer])
    final = h.escalated(StopCode.LIMIT)
    assert final["stop_step"] == "baseline_tests" and h.roles() == []


# --- the escalate node and the database sink ----------------------------------------------------


def test_escalate_node_is_safe_to_repeat(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path]
) -> None:
    h = Escalations(
        config, index, dirs, scripts(verdicts=[done(block(StopCode.CONFLICT))]), ["baseline"]
    )
    h.escalated(StopCode.CONFLICT)
    before = next(
        validate_rpi_state(s.values)
        for s in h.graph.get_state_history(h.thread)
        if s.next == ("escalate",)
    )
    assert before["status"] == "escalating"
    nodes = make_rpi_nodes(h.ctx)
    assert nodes["escalate"](before) == nodes["escalate"](before)
    assert len({r.escalation_id for r in h.requests}) == 1
    assert h.requests[0].escalation_id == escalation_id(RUN, KEY, 1)


def test_database_sink_writes_one_row_per_code_detected_escalation(engine: Engine) -> None:
    factory = sessionmaker(engine)
    context = _task_row(engine)
    sink = database_escalation_sink(factory, context)
    request = EscalationRequest(
        escalation_id=escalation_id(RUN, KEY, 1),
        run_id=RUN,
        story_key=STORY,
        task_key=KEY,
        step="test_run",
        code=StopCode.RETRY_LIMIT,
        reason="the same test failure was seen 3 times",
        detector="retry_limit",
        details={"count": 3, "limit": 3},
        question_id=None,
    )
    sink(request)
    sink(request)  # a rerun escalate node
    sink(  # a question's row is written by import_questions, not here
        EscalationRequest(
            **{**request.__dict__, "escalation_id": str(uuid.uuid4()), "question_id": "q"}
        )
    )
    with Session(engine) as session:
        rows = session.scalars(select(Escalation)).all()
    assert [(str(r.id), r.stop_code, r.question, r.task_id) for r in rows] == [
        (request.escalation_id, StopCode.RETRY_LIMIT, request.reason, context.task_id)
    ]
    assert request.to_json()["stop_code"] == "STUCK-RETRY-LIMIT"


def test_new_state_fields_are_plain_json() -> None:
    state = new_rpi_state(RUN, STORY, KEY)
    assert validate_rpi_state(json.loads(json.dumps(state))) == state
    for status in ("escalating", "escalated"):
        assert validate_rpi_state({**state, "status": status})["status"] == status
