"""Limits: run clock, story and task timers, budget tracker (brief §6, §7.10, §7.16).

The timers run on a fake clock, so every limit is checked at exactly its value and just
under it. The budget reads ``costs`` rows on SQLite. The chain tests run the real RPI
graph with :class:`FakeAgentRunner` (the ``test_stop_codes`` harness) with the limits
wired in as ``RpiContext.stop_checks``, ``on_cost``, and ``on_task_end``.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import test_rpi_chain as chain
from fake_proxy import FakeProxyState, ScriptedExecutor, fake_proxy, make_runner
from sqlalchemy import Engine, create_engine, event, select
from sqlalchemy.orm import Session, sessionmaker
from test_rpi_chain import KEY, NOTE, STORY, done, make_task, scripts
from test_stop_codes import Escalations

from factory.agents.openhands_runner import ExecutionOutcome, stop_reason
from factory.agents.runner import (
    STOP_CONTEXT_LIMIT,
    STOP_LOOP,
    STOP_MAX_BUDGET,
    STOP_MAX_TURNS,
    STOP_REASONS,
    STOP_TIMEOUT,
    ModelSpec,
    SessionResult,
)
from factory.checks.limits import (
    TASK_OVER_TARGET_EVENT,
    BudgetTracker,
    CostEntry,
    CostError,
    Limits,
    RunClock,
    StoryTimer,
    TimerStore,
    database_cost_sink,
    record_cost,
    session_limit,
    timers_path,
    usd,
)
from factory.config import FactoryConfig, LimitsConfig
from factory.db import metadata
from factory.db.models import Cost, CostMethod, Risk, Role, SessionStatus, StopCode
from factory.db.models import Run as RunRow
from factory.db.models import Story as StoryRow
from factory.db.models import Task as TaskRow
from factory.records.schema import session_name
from factory.rpi.nodes import RpiState, new_rpi_state, validate_rpi_state
from factory.spec import SpecIndex, build_spec_index

R, P, C, IM = Role.RESEARCHER, Role.PLANNER, Role.CRITIC, Role.IMPLEMENTER
OTHER = "PROJ-4"
#: Session names (and so cost rows) need a run UUID; the chain harness's ``run-1`` is not.
RUN = "0d6c6a1e-7b1f-4c55-9d1a-3f6f2c9b7a10"
START = datetime(2026, 11, 15, 9, 0, tzinfo=UTC)
SECOND = timedelta(seconds=1)


class FakeClock:
    """A clock that moves only when the test moves it."""

    def __init__(self) -> None:
        self.t = START

    def __call__(self) -> datetime:
        return self.t

    def advance(self, delta: timedelta) -> None:
        self.t += delta


# --- fixtures ----------------------------------------------------------------------------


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
def limits(config: FactoryConfig) -> LimitsConfig:
    return config.limits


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


@pytest.fixture
def run_id(engine: Engine) -> uuid.UUID:
    """A run with story ``STORY`` holding tasks ``KEY`` and ``OTHER``."""
    with sessionmaker(engine)() as session, session.begin():
        story = StoryRow(run=RunRow(id=uuid.UUID(RUN)), jira_key=STORY, title="s")
        for key in (KEY, OTHER):
            session.add(TaskRow(story=story, jira_key=key, title="t", risk=Risk.LOW))
        session.flush()
        return story.run_id


@pytest.fixture
def factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(engine)


def _entry(n: int, cost: float, task: str | None = KEY, role: Role = R) -> CostEntry:
    return CostEntry(
        session=session_name(RUN, STORY, task, role, n),
        story_key=STORY,
        task_key=task,
        role=role,
        tier="moderate",
        model="claude-sonnet-5-5",
        cost_usd=cost,
        cost_method=CostMethod.SDK,
        input_tokens=100,
        output_tokens=20,
    )


def _spend(factory: sessionmaker[Session], run_id: uuid.UUID, *entries: CostEntry) -> None:
    sink = database_cost_sink(factory, run_id)
    for entry in entries:
        sink(entry)


def _state(task: str = KEY) -> dict[str, Any]:
    return {"story_key": STORY, "task_key": task}


# --- the timer store -----------------------------------------------------------------------


def test_stopwatch_counts_only_running_intervals() -> None:
    clock, store = FakeClock(), TimerStore()
    assert store.start("w", clock()) and not store.start("w", clock())  # already running
    clock.advance(timedelta(minutes=10))
    assert store.elapsed("w", clock()) == timedelta(minutes=10)  # running: counted up to now
    assert store.stop("w", clock()) and not store.stop("w", clock())
    clock.advance(timedelta(hours=5))
    assert store.elapsed("w", clock()) == timedelta(minutes=10)
    store.start("w", clock())
    clock.advance(timedelta(minutes=2))
    assert store.elapsed("w", clock()) == timedelta(minutes=12)
    assert store.elapsed("never", clock()) == timedelta()


def test_timers_survive_a_restart(config: FactoryConfig, limits: LimitsConfig) -> None:
    clock = FakeClock()
    first = Limits.for_run(config, RUN, now=clock)
    first.story_timer.check(_state())
    first.run_clock.check(_state())
    clock.advance(timedelta(minutes=30))
    path = timers_path(config, RUN)
    assert path == config.runs_dir(RUN) / "limits" / "timers.json"
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert set(saved["watches"]) == {"run", f"story:{STORY}", f"task:{KEY}"}

    again = Limits.for_run(config, RUN, now=clock)  # a new process after a crash
    assert again.run_clock.elapsed() == timedelta(minutes=30)
    assert again.story_timer.story_elapsed(STORY) == timedelta(minutes=30)
    assert again.story_timer.task_elapsed(KEY) == timedelta(minutes=30)


# --- run clock -------------------------------------------------------------------------------


def test_run_clock_fires_at_exactly_run_hours(limits: LimitsConfig) -> None:
    clock = FakeClock()
    run = RunClock(limits, TimerStore(), clock)
    assert run.check({}) is None
    clock.advance(timedelta(hours=limits.run_hours) - SECOND)
    assert run.check({}) is None
    clock.advance(SECOND)
    signal = run.check({})
    assert signal is not None and signal.code == StopCode.LIMIT
    assert signal.detector == "check" and signal.details["limit"] == "run_hours"
    assert signal.details["elapsed_seconds"] == limits.run_hours * 3600
    assert "no new work starts" in signal.reason


def test_run_clock_does_not_count_waiting_for_the_owner(limits: LimitsConfig) -> None:
    clock = FakeClock()
    run = RunClock(limits, TimerStore(), clock)
    run.check({})
    clock.advance(timedelta(hours=23))
    run.pause()  # the run waits for an answer
    assert not run.running
    clock.advance(timedelta(hours=48))
    assert run.elapsed() == timedelta(hours=23)
    assert run.check({}) is None  # work starts again, so the clock runs again
    assert run.running
    clock.advance(timedelta(hours=1))
    assert run.check({}) is not None


def _story(limits: LimitsConfig) -> int:
    """``story_minutes``, which these tests need on."""
    assert limits.story_minutes is not None
    return limits.story_minutes


# --- story timer -----------------------------------------------------------------------------


def test_story_timer_fires_at_exactly_story_minutes(limits: LimitsConfig) -> None:
    clock = FakeClock()
    timer = StoryTimer(limits, TimerStore(), clock)
    assert timer.check(_state()) is None
    clock.advance(timedelta(minutes=_story(limits)) - SECOND)
    assert timer.check(_state()) is None
    clock.advance(SECOND)
    signal = timer.check(_state())
    assert signal is not None and signal.code == StopCode.LIMIT
    assert signal.details == {
        "limit": "story_minutes",
        "story": STORY,
        "elapsed_seconds": _story(limits) * 60,
        "limit_seconds": _story(limits) * 60,
    }


def test_story_time_counts_across_its_tasks(limits: LimitsConfig) -> None:
    clock = FakeClock()
    timer = StoryTimer(limits, TimerStore(), clock)
    timer.check(_state(KEY))
    clock.advance(timedelta(minutes=70))
    timer.end_task(KEY)
    assert timer.check(_state(OTHER)) is None
    clock.advance(timedelta(minutes=_story(limits) - 70))
    assert timer.check(_state(OTHER)) is not None
    assert timer.task_elapsed(KEY) == timedelta(minutes=70)
    assert timer.task_elapsed(OTHER) == timedelta(minutes=_story(limits) - 70)


def test_story_and_task_time_do_not_count_waiting(limits: LimitsConfig) -> None:
    clock = FakeClock()
    timer = StoryTimer(limits, TimerStore(), clock)
    timer.check(_state())
    clock.advance(timedelta(minutes=100))
    timer.wait(STORY)
    assert timer.waiting(STORY)
    clock.advance(timedelta(days=3))
    assert timer.story_elapsed(STORY) == timedelta(minutes=100)
    assert timer.task_elapsed(KEY) == timedelta(minutes=100)
    assert timer.check(_state()) is None  # the next step resumes the story and its task
    assert not timer.waiting(STORY)
    clock.advance(timedelta(minutes=19))
    assert timer.check(_state()) is None
    clock.advance(timedelta(minutes=1))
    assert timer.check(_state()) is not None
    assert timer.task_elapsed(KEY) == timedelta(minutes=120)


def test_task_past_its_target_is_not_stopped_and_warns_exactly_once(
    config: FactoryConfig, limits: LimitsConfig
) -> None:
    clock = FakeClock()
    events: list[tuple[str, str, dict[str, Any]]] = []
    timer = StoryTimer(
        limits, TimerStore(timers_path(config, RUN)), clock, lambda *e: events.append(e)
    )
    timer.check(_state())
    clock.advance(timedelta(minutes=limits.task_target_minutes))
    assert timer.check(_state()) is None and events == []  # at the target: not yet past
    clock.advance(SECOND)
    for _ in range(3):
        assert timer.check(_state()) is None  # never a stop
        clock.advance(timedelta(minutes=5))
    (kind, message, data) = events[0]
    assert len(events) == 1 and kind == TASK_OVER_TARGET_EVENT
    assert data["task"] == KEY and data["story"] == STORY and "continues" in message
    assert data["elapsed_seconds"] == limits.task_target_minutes * 60 + 1

    reloaded = StoryTimer(
        limits, TimerStore(timers_path(config, RUN)), clock, lambda *e: events.append(e)
    )
    assert reloaded.check(_state()) is None
    assert len(events) == 1  # the flag is saved, so a restart does not warn again


# --- budget -------------------------------------------------------------------------------


def test_run_budget_stops_new_work_at_exactly_the_stop_ratio(
    factory: sessionmaker[Session], run_id: uuid.UUID, limits: LimitsConfig
) -> None:
    budget = BudgetTracker(factory, run_id, limits)
    stop_at = limits.budget_usd * limits.budget_stop_ratio
    assert stop_at == pytest.approx(135.0)
    _spend(factory, run_id, _entry(1, stop_at - 0.01, task=None, role=Role.TEST_WRITER))
    assert budget.run_check(_state()) is None and budget.may_start_story() is None
    _spend(factory, run_id, _entry(2, 0.01, task=None, role=Role.TEST_WRITER))
    for signal in (budget.run_check(_state()), budget.may_start_story()):
        assert signal is not None and signal.code == StopCode.LIMIT
        assert signal.details["limit"] == "budget_stop_ratio"
        assert signal.details["spent_usd"] == pytest.approx(135.0)
    # The session cap is the whole budget: work already running may use the last 10%.
    assert budget.run_remaining_usd() == pytest.approx(15.0)


def test_task_budget_stops_that_task_only(
    factory: sessionmaker[Session], run_id: uuid.UUID, limits: LimitsConfig
) -> None:
    budget = BudgetTracker(factory, run_id, limits)
    _spend(factory, run_id, _entry(1, 1.25), _entry(1, 0.74, role=P))
    assert budget.task_spent(KEY) == pytest.approx(1.99)
    assert budget.task_check(_state()) is None
    assert budget.task_remaining_usd(KEY) == pytest.approx(0.01)
    _spend(factory, run_id, _entry(1, 0.01, role=C))
    signal = budget.task_check(_state())
    assert signal is not None and signal.code == StopCode.LIMIT
    assert signal.details["limit"] == "task_budget_usd" and signal.details["task"] == KEY
    assert budget.task_check(_state(OTHER)) is None
    assert budget.task_remaining_usd(OTHER) == pytest.approx(limits.task_budget_usd)
    assert budget.run_check(_state()) is None


def test_a_sub_cent_task_budget_is_named_exactly_in_the_reason(
    factory: sessionmaker[Session], run_id: uuid.UUID, limits: LimitsConfig
) -> None:
    """FT-09's limit of 0.001 USD must not read as 0.00 USD in the issue."""
    budget = BudgetTracker(factory, run_id, limits.model_copy(update={"task_budget_usd": 0.001}))
    _spend(factory, run_id, _entry(1, 0.0125))
    signal = budget.task_check(_state())
    assert signal is not None
    assert signal.reason == f"task {KEY} cost 0.0125 USD reached task_budget_usd (0.001 USD)"
    assert signal.details["limit_usd"] == 0.001
    assert signal.details["spent_usd"] == pytest.approx(0.0125)


@pytest.mark.parametrize(
    ("value", "text"),
    [
        (2.0, "2.00 USD"),
        (135.0, "135.00 USD"),
        (1.99, "1.99 USD"),
        (0.5, "0.50 USD"),
        (0.001, "0.001 USD"),
        (0.0125, "0.0125 USD"),
        (0.0, "0.00 USD"),
    ],
)
def test_usd_keeps_digits_that_two_decimals_would_hide(value: float, text: str) -> None:
    assert usd(value) == text


def test_run_clock_reason_shows_seconds_below_a_minute(
    tmp_path: Path, limits: LimitsConfig
) -> None:
    """FT-10: 0.1 min would hide both a 3.6 s limit and a 4 s elapsed time."""
    at = [datetime(2026, 1, 1, tzinfo=UTC)]
    small = limits.model_copy(update={"run_hours": 0.001})
    clock = RunClock(small, TimerStore(tmp_path / "t.json"), lambda: at[0])
    clock.start()
    at[0] += timedelta(seconds=4)
    stop = clock.limit_reached()
    assert stop is not None
    assert stop.reason == "run working time 4.0 s reached run_hours (3.6 s); no new work starts"
    big = limits.model_copy(update={"run_hours": 1})
    clock = RunClock(big, TimerStore(tmp_path / "u.json"), lambda: at[0])
    clock.start()
    at[0] += timedelta(minutes=90)
    stop = clock.limit_reached()
    assert stop is not None and "90.0 min reached run_hours (60.0 min)" in stop.reason


def test_cost_rows_are_written_once_per_session_with_role_tier_and_model(
    factory: sessionmaker[Session], run_id: uuid.UUID, limits: LimitsConfig
) -> None:
    entry = _entry(1, 0.4)
    _spend(factory, run_id, entry, entry)  # a rerun sends the same session again
    _spend(factory, run_id, CostEntry(**{**entry.__dict__, "cost_usd": 9.0}))
    with factory() as session:
        (row,) = session.scalars(select(Cost)).all()
        assert (row.session, row.role, row.tier, row.model) == (
            entry.session,
            R,
            "moderate",
            "claude-sonnet-5-5",
        )
        assert float(row.cost_usd) == pytest.approx(0.4) and row.input_tokens == 100
        assert row.run_id == run_id and row.task_id is not None and row.story_id is not None
    assert BudgetTracker(factory, run_id, limits).task_spent(KEY) == pytest.approx(0.4)


def test_cost_for_an_unknown_task_is_refused(
    factory: sessionmaker[Session], run_id: uuid.UUID
) -> None:
    with factory() as session:
        with pytest.raises(CostError, match="no task PROJ-9"):
            record_cost(_entry(1, 0.1, task="PROJ-9"), run_id, session)
        with pytest.raises(CostError, match="no story"):
            record_cost(_entry(1, 0.1), uuid.uuid4(), session)


def test_costs_of_another_run_are_not_counted(
    factory: sessionmaker[Session], run_id: uuid.UUID, limits: LimitsConfig
) -> None:
    _spend(factory, run_id, _entry(1, 1.0))
    assert BudgetTracker(factory, uuid.uuid4(), limits).run_spent() == 0
    assert BudgetTracker(factory, run_id, limits).run_spent() == pytest.approx(1.0)


# --- sessions: turns and timeouts --------------------------------------------------------------


def test_stop_reasons_of_the_sdk_limits() -> None:
    stopped = SessionStatus.STOPPED
    turns = ExecutionOutcome(status=stopped, error_code="MaxIterationsReached")
    spend = ExecutionOutcome(status=stopped, error_code="MaxBudgetReached")
    assert stop_reason(turns) == STOP_MAX_TURNS
    assert stop_reason(spend) == STOP_MAX_BUDGET
    assert stop_reason(ExecutionOutcome(status=SessionStatus.FAILED, error_code="X")) is None
    assert stop_reason(ExecutionOutcome(status=SessionStatus.DONE)) is None
    assert stop_reason(ExecutionOutcome(status=stopped, looped=True)) == STOP_LOOP
    assert {STOP_MAX_TURNS, STOP_MAX_BUDGET, STOP_TIMEOUT, STOP_CONTEXT_LIMIT, STOP_LOOP} == STOP_REASONS


@pytest.fixture
def proxy() -> Iterator[tuple[str, FakeProxyState]]:
    with fake_proxy() as served:
        yield served


@pytest.fixture
def prompts(tmp_path: Path) -> Path:
    folder = tmp_path / "prompts"
    folder.mkdir()
    for role in Role:
        (folder / f"{role.value}.md").write_text(f"You are the {role.value}.", encoding="utf-8")
    return folder


@pytest.mark.parametrize("role", [Role.CRITIC, Role.PLANNER, Role.IMPLEMENTER])
def test_a_session_at_its_tiers_max_turns_ends_stopped(
    proxy: tuple[str, FakeProxyState], prompts: Path, role: Role
) -> None:
    url, _ = proxy
    outcome = ExecutionOutcome(status=SessionStatus.STOPPED, error_code="MaxIterationsReached")
    executor = ScriptedExecutor(url, outcome)
    runner = make_runner(url, executor, prompts)
    spec = ModelSpec.for_role(runner.config, role)
    result = runner.run_session(role, Path("b/T1.json"), "T1", spec, None)
    assert executor.requests[0].max_turns == spec.max_turns
    assert spec.max_turns == {Role.CRITIC: 20, Role.PLANNER: 40, Role.IMPLEMENTER: 60}[role]
    assert result.status == SessionStatus.STOPPED and result.stop_reason == STOP_MAX_TURNS
    assert session_limit(result) is None  # tried again, not a stop


def test_a_timed_out_session_says_so(proxy: tuple[str, FakeProxyState], prompts: Path) -> None:
    url, _ = proxy
    executor = ScriptedExecutor(url, block=True)
    runner = make_runner(url, executor, prompts, timeout=0.3)
    spec = ModelSpec.for_role(runner.config, IM)
    try:
        result = runner.run_session(IM, Path("b/T1.json"), "T1", spec, None)
    finally:
        executor.release.set()
    assert result.status == SessionStatus.STOPPED and result.stop_reason == STOP_TIMEOUT
    signal = session_limit(result)
    assert signal is not None and signal.code == StopCode.LIMIT
    assert signal.details == {"limit": "session_timeout"}


# --- the chain ----------------------------------------------------------------------------


class Limited(Escalations):
    """The stop-code harness with the run's limits and cost rows wired in."""

    def __init__(
        self,
        config: FactoryConfig,
        index: SpecIndex,
        dirs: tuple[Path, Path],
        script: Any,
        outcomes: list[str],
        *,
        factory: sessionmaker[Session],
        run_id: uuid.UUID,
        clock: FakeClock,
        **ctx: Any,
    ) -> None:
        self.clock = clock
        self.warnings: list[tuple[str, str, dict[str, Any]]] = []
        self.budget = BudgetTracker(factory, run_id, config.limits)
        self.limits = Limits.for_run(
            config, RUN, budget=self.budget, on_event=lambda *e: self.warnings.append(e), now=clock
        )
        super().__init__(
            config,
            index,
            dirs,
            script,
            outcomes,
            stop_checks=self.limits.stop_checks(),
            on_cost=database_cost_sink(factory, run_id),
            on_task_end=self.limits.task_ended,
            **ctx,
        )

    def start(self) -> RpiState:
        return validate_rpi_state(self.graph.invoke(new_rpi_state(RUN, STORY, KEY), self.thread))


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


def _limited(
    config: FactoryConfig,
    index: SpecIndex,
    dirs: tuple[Path, Path],
    factory: sessionmaker[Session],
    run_id: uuid.UUID,
    clock: FakeClock,
    script: Any = None,
    outcomes: list[str] | None = None,
    **ctx: Any,
) -> Limited:
    return Limited(
        config,
        index,
        dirs,
        script if script is not None else scripts(),
        outcomes if outcomes is not None else ["baseline", "pass"],
        factory=factory,
        run_id=run_id,
        clock=clock,
        **ctx,
    )


def test_under_every_limit_the_task_is_done_and_each_session_costs_one_row(
    config: FactoryConfig,
    index: SpecIndex,
    dirs: tuple[Path, Path],
    factory: sessionmaker[Session],
    run_id: uuid.UUID,
    clock: FakeClock,
) -> None:
    priced = scripts(research=[done(NOTE).model_copy(update={"cost_usd": 0.3})])
    h = _limited(config, index, dirs, factory, run_id, clock, priced)
    final = h.start()
    assert final["status"] == "done" and h.requests == [] and h.warnings == []
    assert h.roles() == [R, P, C, IM]
    with factory() as session:
        rows = sorted(session.scalars(select(Cost)), key=lambda r: r.session)
    assert [(r.role, r.tier) for r in rows] == [
        (C, "strong"),
        (IM, "cheap"),
        (P, "moderate"),
        (R, "moderate"),
    ]
    assert [r.session for r in rows] == sorted(
        session_name(RUN, STORY, KEY, role, 1) for role in (R, P, C, IM)
    )
    assert h.budget.task_spent(KEY) == pytest.approx(0.3)
    assert not h.limits.story_timer.store.running(f"task:{KEY}")  # a done task's time stops


def test_a_rerun_session_writes_no_second_cost_row(
    config: FactoryConfig,
    index: SpecIndex,
    dirs: tuple[Path, Path],
    factory: sessionmaker[Session],
    run_id: uuid.UUID,
    clock: FakeClock,
) -> None:
    priced = scripts(research=[done(NOTE).model_copy(update={"cost_usd": 0.5})])
    first = _limited(config, index, dirs, factory, run_id, clock, priced)
    first.start()
    again = _limited(config, index, dirs, factory, run_id, clock, priced)
    assert again.start()["status"] == "done"  # every session is reused from its file
    assert again.fake.calls == []
    with factory() as session:
        assert len(session.scalars(select(Cost)).all()) == 4
    assert again.budget.task_spent(KEY) == pytest.approx(0.5)


def test_a_cost_lost_in_a_crash_is_written_when_the_session_is_reused(
    config: FactoryConfig,
    index: SpecIndex,
    dirs: tuple[Path, Path],
    factory: sessionmaker[Session],
    run_id: uuid.UUID,
    clock: FakeClock,
) -> None:
    priced = scripts(research=[done(NOTE).model_copy(update={"cost_usd": 0.5})])
    crashed = _limited(config, index, dirs, factory, run_id, clock, priced)
    crashed.rebuild(on_cost=None)  # session files saved, cost rows never written
    crashed.start()
    with factory() as session:
        assert session.scalars(select(Cost)).all() == []
    again = _limited(config, index, dirs, factory, run_id, clock, priced)
    again.start()
    assert again.fake.calls == []
    with factory() as session:
        assert len(session.scalars(select(Cost)).all()) == 4
    assert again.budget.task_spent(KEY) == pytest.approx(0.5)


def test_task_budget_reached_escalates_before_the_next_step(
    config: FactoryConfig,
    index: SpecIndex,
    dirs: tuple[Path, Path],
    factory: sessionmaker[Session],
    run_id: uuid.UUID,
    clock: FakeClock,
) -> None:
    costly = scripts(research=[done(NOTE).model_copy(update={"cost_usd": 2.0})])
    h = _limited(config, index, dirs, factory, run_id, clock, costly, ["baseline"])
    final = h.escalated(StopCode.LIMIT)
    assert final["stop_step"] == "plan" and final["stop_detector"] == "check"
    assert final["stop_details"]["limit"] == "task_budget_usd"
    assert h.roles() == [R]
    assert h.budget.task_check(_state(OTHER)) is None  # the other task may still run
    assert h.budget.run_check(_state(OTHER)) is None


def test_run_budget_at_90_percent_starts_no_new_work(
    config: FactoryConfig,
    index: SpecIndex,
    dirs: tuple[Path, Path],
    factory: sessionmaker[Session],
    run_id: uuid.UUID,
    clock: FakeClock,
) -> None:
    _spend(factory, run_id, _entry(1, 135.0, task=None, role=Role.TEST_WRITER))
    h = _limited(config, index, dirs, factory, run_id, clock, scripts(), [])
    final = h.escalated(StopCode.LIMIT)
    assert final["stop_step"] == "baseline_tests"
    assert final["stop_details"]["limit"] == "budget_stop_ratio"
    assert h.fake.calls == [] and h.executor.commands == []


def _advance_during(clock: FakeClock, role: Role, delta: timedelta) -> Any:
    def advance(session_role: Role, attempt: int) -> None:
        if session_role == role:
            clock.advance(delta)

    return advance


@pytest.mark.parametrize(
    ("delta", "limit"),
    [(timedelta(minutes=120), "story_minutes"), (timedelta(hours=24), "run_hours")],
)
def test_time_limit_reached_during_a_session_escalates_at_the_next_step(
    config: FactoryConfig,
    index: SpecIndex,
    dirs: tuple[Path, Path],
    factory: sessionmaker[Session],
    run_id: uuid.UUID,
    clock: FakeClock,
    delta: timedelta,
    limit: str,
) -> None:
    h = _limited(config, index, dirs, factory, run_id, clock, scripts(), ["baseline"])
    h.before_session = _advance_during(clock, R, delta)
    final = h.escalated(StopCode.LIMIT)
    assert final["stop_step"] == "plan" and final["stop_details"]["limit"] == limit
    # An escalated task waits for the owner: both clocks are paused.
    assert not h.limits.run_clock.running and h.limits.story_timer.waiting(STORY)


def test_just_under_the_story_limit_the_task_finishes(
    config: FactoryConfig,
    index: SpecIndex,
    dirs: tuple[Path, Path],
    factory: sessionmaker[Session],
    run_id: uuid.UUID,
    clock: FakeClock,
) -> None:
    h = _limited(config, index, dirs, factory, run_id, clock)
    h.before_session = _advance_during(clock, R, timedelta(minutes=120) - SECOND)
    assert h.start()["status"] == "done" and h.requests == []
    # 119:59 is past the 45-minute target: one warning, no stop.
    assert [kind for kind, _, _ in h.warnings] == [TASK_OVER_TARGET_EVENT]


def test_awaiting_plan_approval_pauses_the_clocks(
    config: FactoryConfig,
    index: SpecIndex,
    dirs: tuple[Path, Path],
    factory: sessionmaker[Session],
    run_id: uuid.UUID,
    clock: FakeClock,
) -> None:
    h = _limited(config, index, dirs, factory, run_id, clock, scripts(implements=0), ["baseline"])
    h.rebuild(task=make_task("high"))
    h.before_session = _advance_during(clock, C, timedelta(minutes=100))
    assert h.start()["status"] == "awaiting_approval"
    assert not h.limits.run_clock.running and h.limits.story_timer.waiting(STORY)
    clock.advance(timedelta(days=2))  # the owner answers two days later
    assert all(check(_state()) is None for check in h.limits.stop_checks())  # resume
    assert h.limits.run_clock.elapsed() == timedelta(minutes=100)
    assert h.limits.story_timer.story_elapsed(STORY) == timedelta(minutes=100)
    clock.advance(timedelta(minutes=20))
    signals = [check(_state()) for check in h.limits.stop_checks()]
    assert [s.details["limit"] for s in signals if s is not None] == ["story_minutes"]


def test_session_timeout_escalates_with_stuck_limit_without_a_retry(
    config: FactoryConfig,
    index: SpecIndex,
    dirs: tuple[Path, Path],
    factory: sessionmaker[Session],
    run_id: uuid.UUID,
    clock: FakeClock,
) -> None:
    timed_out = SessionResult(
        status=SessionStatus.STOPPED, model="fake-model", stop_reason=STOP_TIMEOUT
    )
    script = scripts(plans=[timed_out])
    h = _limited(config, index, dirs, factory, run_id, clock, script, ["baseline"])
    final = h.escalated(StopCode.LIMIT)
    assert final["stop_step"] == "plan" and final["stop_details"] == {"limit": "session_timeout"}
    assert "plan session 1" in str(final["stop_reason"])
    assert h.roles() == [R, P]  # not tried again


def test_a_session_stopped_at_max_turns_is_tried_again(
    config: FactoryConfig,
    index: SpecIndex,
    dirs: tuple[Path, Path],
    factory: sessionmaker[Session],
    run_id: uuid.UUID,
    clock: FakeClock,
) -> None:
    turns = SessionResult(
        status=SessionStatus.STOPPED, model="fake-model", stop_reason=STOP_MAX_TURNS
    )
    script = scripts(plans=[turns, done(chain.PLAN)])
    h = _limited(config, index, dirs, factory, run_id, clock, script)
    assert h.start()["status"] == "done" and h.requests == []
    assert h.roles() == [R, P, P, C, IM]


# --- story_minutes off (decision 0046) ------------------------------------------------------


def test_story_minutes_off_never_stops_but_task_time_and_warning_stay(
    limits: LimitsConfig,
) -> None:
    clock = FakeClock()
    events: list[tuple[str, str, dict[str, Any]]] = []
    off = limits.model_copy(update={"story_minutes": None})
    timer = StoryTimer(off, TimerStore(), clock, lambda *e: events.append(e))
    assert timer.check(_state()) is None
    clock.advance(timedelta(days=2))
    assert timer.check(_state()) is None and timer.limit_reached(STORY) is None
    assert timer.story_elapsed(STORY) == timedelta(days=2)
    assert [kind for kind, _, _ in events] == [TASK_OVER_TARGET_EVENT]


def test_story_minutes_off_lets_a_long_story_finish_in_the_chain(
    tmp_path: Path,
    pack: Path,
    index: SpecIndex,
    dirs: tuple[Path, Path],
    factory: sessionmaker[Session],
    run_id: uuid.UUID,
    clock: FakeClock,
) -> None:
    base = chain.make_config(tmp_path, pack)
    off = chain.make_config(
        tmp_path, pack, limits={**base.limits.model_dump(), "story_minutes": None}
    )
    assert off.limits.story_minutes is None
    h = _limited(off, index, dirs, factory, run_id, clock)
    h.before_session = _advance_during(clock, R, timedelta(hours=6))
    assert h.start()["status"] == "done" and h.requests == []
