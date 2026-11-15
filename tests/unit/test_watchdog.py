"""The stall watchdog and the run supervisor (brief §7.10; decision 0047).

The watchdog runs on a fake clock, so the stall is checked at exactly ``stall_minutes``
and one second under it. The ``events`` source is read from SQLite. The supervisor runs
real threads; a "hung" run moves the fake clock forward while it waits for the
interrupt, so fake time passes only while the run hangs. The chain tests run the real
RPI graph with :class:`FakeAgentRunner` (the ``test_stop_codes`` harness), with a
research session that hangs until it is interrupted.
"""

from __future__ import annotations

import threading
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import test_rpi_chain as chain
from sqlalchemy import Engine, create_engine, event, select
from sqlalchemy.orm import Session, sessionmaker
from test_rpi_chain import KEY, RUN, STORY, scripts
from test_stop_codes import Escalations

from factory.checks.limits import Limits
from factory.checks.watchdog import (
    LIMIT_NAME,
    NOT_PROGRESS_EVENTS,
    SESSION_STARTED_EVENT,
    STALL_LIMIT_EVENT,
    STALL_RESTART_EVENT,
    WATCHDOG_EVENTS,
    RunSupervisor,
    Stall,
    StallError,
    StallWatchdog,
    WatchdogAction,
    database_latest_event,
    waiting_for_owner,
)
from factory.config import FactoryConfig
from factory.db import metadata
from factory.db.models import Event, Role, StopCode
from factory.db.models import Run as RunRow
from factory.escalation.stop_codes import LimitReachedError
from factory.observability.events import EventContext, database_event_sink
from factory.rpi.nodes import RpiState, validate_rpi_state
from factory.spec import SpecIndex, build_spec_index

START = datetime(2026, 11, 15, 9, 0, tzinfo=UTC)
SECOND = timedelta(seconds=1)
STALL_MINUTES = 30
STALL = timedelta(minutes=STALL_MINUTES)


class FakeClock:
    """A clock that moves only when the test (or a hung run) moves it. Thread-safe."""

    def __init__(self) -> None:
        self.t = START
        self._lock = threading.Lock()

    def __call__(self) -> datetime:
        with self._lock:
            return self.t

    def advance(self, delta: timedelta) -> None:
        with self._lock:
            self.t += delta


class Timeline:
    """Events with the fake time they were written at; an in-memory ``events`` table."""

    def __init__(self, clock: FakeClock) -> None:
        self.clock = clock
        self.rows: list[tuple[str, datetime, dict[str, Any]]] = []

    def write(self, kind: str, message: str = "", data: dict[str, Any] | None = None) -> None:
        self.rows.append((kind, self.clock(), dict(data or {})))

    def latest(self, ignore: frozenset[str] = frozenset()) -> Callable[[], datetime | None]:
        def source() -> datetime | None:
            times = [t for kind, t, _ in self.rows if kind not in ignore]
            return max(times) if times else None

        return source

    def kinds(self) -> list[str]:
        return [kind for kind, _, _ in self.rows]


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def timeline(clock: FakeClock) -> Timeline:
    return Timeline(clock)


def _watchdog(
    clock: FakeClock, timeline: Timeline, *, waiting: Callable[[], bool] = lambda: False
) -> StallWatchdog:
    """The watchdog as ``for_run`` builds it, over the in-memory timeline."""
    dog = StallWatchdog(
        STALL_MINUTES,
        timeline.latest(WATCHDOG_EVENTS),
        progress=timeline.latest(NOT_PROGRESS_EVENTS),
        waiting=waiting,
        on_event=timeline.write,
        now=clock,
    )
    dog.start()
    return dog


# --- the watchdog on fake time -----------------------------------------------------------


def test_no_stall_one_second_under_the_limit_and_a_restart_at_exactly_it(
    clock: FakeClock, timeline: Timeline
) -> None:
    dog = _watchdog(clock, timeline)
    clock.advance(STALL - SECOND)
    assert dog.poll().action == WatchdogAction.OK
    clock.advance(SECOND)
    poll = dog.poll()
    assert poll.action == WatchdogAction.RESTART
    assert poll.stall is not None and poll.stall.idle == STALL and poll.stall.restarts == 1
    assert timeline.kinds() == [STALL_RESTART_EVENT]
    assert dog.pending is None and dog.check({}) is None  # a restart is not a stop


def test_the_restart_resets_the_timer_and_a_second_stall_gives_stuck_limit(
    clock: FakeClock, timeline: Timeline
) -> None:
    dog = _watchdog(clock, timeline)
    clock.advance(STALL)
    assert dog.poll().action == WatchdogAction.RESTART
    clock.advance(STALL - SECOND)
    assert dog.poll().action == WatchdogAction.OK  # counted from the restart, not before
    clock.advance(SECOND)
    poll = dog.poll()
    assert poll.action == WatchdogAction.LIMIT and not poll.unconsumed
    signal = dog.check({"task_key": KEY})
    assert signal is not None
    assert signal.code == StopCode.LIMIT and signal.detector == "check"
    assert signal.details["limit"] == LIMIT_NAME
    assert signal.details["limit_seconds"] == STALL.total_seconds()
    assert signal.details["idle_seconds"] == STALL.total_seconds()
    assert "after a restart from checkpoint" in signal.reason
    assert dog.check({"task_key": KEY}) is None  # returned once
    assert timeline.kinds() == [STALL_RESTART_EVENT, STALL_LIMIT_EVENT]


def test_activity_resets_the_idle_time(clock: FakeClock, timeline: Timeline) -> None:
    dog = _watchdog(clock, timeline)
    clock.advance(timedelta(minutes=20))
    timeline.write("rpi_tests")
    clock.advance(STALL - SECOND)
    assert dog.poll().action == WatchdogAction.OK
    clock.advance(SECOND)
    assert dog.poll().action == WatchdogAction.RESTART


def test_progress_after_the_restart_gives_the_restart_back(
    clock: FakeClock, timeline: Timeline
) -> None:
    dog = _watchdog(clock, timeline)
    clock.advance(STALL)
    assert dog.poll().action == WatchdogAction.RESTART
    clock.advance(timedelta(minutes=5))
    timeline.write("rpi_session")  # the resumed run made progress
    clock.advance(STALL)
    assert dog.poll().action == WatchdogAction.RESTART  # a fresh stall: one more restart
    assert dog.pending is None
    clock.advance(STALL)
    assert dog.poll().action == WatchdogAction.LIMIT  # no progress since the second restart


def test_a_session_start_is_activity_but_not_progress(clock: FakeClock, timeline: Timeline) -> None:
    dog = _watchdog(clock, timeline)
    clock.advance(STALL)
    assert dog.poll().action == WatchdogAction.RESTART
    clock.advance(timedelta(minutes=1))
    timeline.write(SESSION_STARTED_EVENT)  # the resumed step starts its session again
    clock.advance(STALL - SECOND)
    assert dog.poll().action == WatchdogAction.OK  # the session gets its full stall_minutes
    clock.advance(SECOND)
    assert dog.poll().action == WatchdogAction.LIMIT  # and hanging again is the second stall


def test_the_watchdogs_own_events_are_not_activity(clock: FakeClock, timeline: Timeline) -> None:
    dog = _watchdog(clock, timeline)
    clock.advance(STALL)
    assert dog.poll().action == WatchdogAction.RESTART
    clock.advance(STALL)
    assert dog.poll().action == WatchdogAction.LIMIT
    assert timeline.kinds() == [STALL_RESTART_EVENT, STALL_LIMIT_EVENT]


def test_waiting_for_the_owner_is_not_a_stall(clock: FakeClock, timeline: Timeline) -> None:
    waiting = {"now": False}
    dog = _watchdog(clock, timeline, waiting=lambda: waiting["now"])
    clock.advance(timedelta(minutes=20))
    waiting["now"] = True
    for _ in range(3):
        clock.advance(timedelta(days=1))
        assert dog.poll().action == WatchdogAction.WAITING
    waiting["now"] = False
    clock.advance(STALL - SECOND)
    assert dog.poll().action == WatchdogAction.OK  # counted from the end of the wait
    clock.advance(SECOND)
    assert dog.poll().action == WatchdogAction.RESTART
    assert timeline.kinds() == [STALL_RESTART_EVENT]


def test_waiting_for_owner_reads_the_paused_run_clock(
    clock: FakeClock, config: FactoryConfig
) -> None:
    limits = Limits.for_run(config, "run-w", now=clock)
    waiting = waiting_for_owner(limits)
    assert not waiting()  # the run has not started
    state = {"story_key": STORY, "task_key": KEY}
    assert limits.run_clock.check(state) is None
    assert not waiting()  # working
    limits.task_ended({**state, "status": "escalated"})
    assert waiting()
    limits.task_ended({**state, "status": "awaiting_approval"})
    assert waiting()
    limits.run_clock.check(state)  # the next step starts the clock again
    assert not waiting()
    limits.task_ended({**state, "status": "done"})
    assert not waiting()  # a finished task is not a wait


def test_extra_activity_sources_count(clock: FakeClock) -> None:
    seen: dict[str, datetime | None] = {"session": None}
    dog = StallWatchdog(STALL_MINUTES, [lambda: None, lambda: seen["session"]], now=clock)
    dog.start()
    clock.advance(timedelta(minutes=25))
    seen["session"] = clock()  # a long agent session still working
    clock.advance(timedelta(minutes=25))
    assert dog.poll().action == WatchdogAction.OK
    clock.advance(timedelta(minutes=5))
    assert dog.poll().action == WatchdogAction.RESTART


def test_stall_minutes_must_be_positive(clock: FakeClock) -> None:
    with pytest.raises(ValueError, match="stall_minutes"):
        StallWatchdog(0, lambda: None, now=clock)


# --- the events table ----------------------------------------------------------------------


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
    return sessionmaker(engine)


def _run(factory: sessionmaker[Session]) -> uuid.UUID:
    with factory() as session, session.begin():
        row = RunRow()
        session.add(row)
        session.flush()
        return row.id


def _event(factory: sessionmaker[Session], run: uuid.UUID, kind: str, at: datetime) -> None:
    with factory() as session, session.begin():
        session.add(Event(run_id=run, kind=kind, message="", data={}, created_at=at))


def test_latest_event_reads_this_runs_rows_and_leaves_out_the_watchdogs(
    factory: sessionmaker[Session],
) -> None:
    run, other = _run(factory), _run(factory)
    latest = database_latest_event(factory, run)
    assert latest() is None
    _event(factory, run, "rpi_tests", START)
    _event(factory, run, STALL_RESTART_EVENT, START + timedelta(minutes=30))
    _event(factory, other, "rpi_tests", START + timedelta(hours=1))
    found = latest()
    assert found == START and found.tzinfo is not None
    _event(factory, run, SESSION_STARTED_EVENT, START + timedelta(minutes=31))
    assert latest() == START + timedelta(minutes=31)
    progress = database_latest_event(factory, run, ignore=NOT_PROGRESS_EVENTS)
    assert progress() == START


def test_for_run_reads_events_and_writes_its_own(
    factory: sessionmaker[Session], config: FactoryConfig, clock: FakeClock
) -> None:
    run = _run(factory)
    _event(factory, run, "rpi_tests", START)
    sink = database_event_sink(factory, EventContext(run))
    dog = StallWatchdog.for_run(config, factory, run, on_event=sink, now=clock)
    assert dog.limit == timedelta(minutes=config.limits.stall_minutes)
    dog.start()
    clock.advance(dog.limit)
    assert dog.poll().action == WatchdogAction.RESTART
    # The restart's own row (written with the database's time) is not activity, but the
    # rows below are: a session start is activity only, a session end is progress.
    _event(factory, run, SESSION_STARTED_EVENT, clock() + SECOND)
    clock.advance(dog.limit + SECOND)
    assert dog.poll().action == WatchdogAction.LIMIT
    with factory() as session:
        kinds = list(session.scalars(select(Event.kind).order_by(Event.created_at)))
    assert kinds.count(STALL_RESTART_EVENT) == 1 and kinds.count(STALL_LIMIT_EVENT) == 1


# --- the supervisor ------------------------------------------------------------------------


class Hang:
    """A run that hangs ``times`` times: fake time passes until it is interrupted."""

    def __init__(self, clock: FakeClock, times: int = 1, *, stops: bool = True) -> None:
        self.clock = clock
        self.left = times
        self.stops = stops
        self.interrupted = threading.Event()
        self.stalls: list[Stall] = []

    def interrupt(self, stall: Stall) -> None:
        self.stalls.append(stall)
        if self.stops:
            self.interrupted.set()

    def maybe_hang(self) -> None:
        if self.left <= 0:
            return
        self.left -= 1
        self.interrupted.clear()
        while not self.interrupted.wait(0.001):
            self.clock.advance(timedelta(minutes=1))
            if not self.stops and self.clock() > START + timedelta(days=1):
                return  # let the test's thread end
        raise RuntimeError("session killed by the interrupt")


def _supervise[T](
    dog: StallWatchdog, run: Callable[[], T], hang: Hang, **kw: Any
) -> RunSupervisor[T]:
    return RunSupervisor(dog, run, hang.interrupt, poll_seconds=0.001, **kw)


def test_a_run_that_does_not_stall_runs_once(clock: FakeClock, timeline: Timeline) -> None:
    hang = Hang(clock, times=0)
    sup = _supervise(_watchdog(clock, timeline), lambda: "done", hang)
    assert sup.run() == "done"
    assert sup.starts == 1 and hang.stalls == [] and timeline.kinds() == []


def test_a_run_error_is_raised(clock: FakeClock, timeline: Timeline) -> None:
    def broken() -> str:
        raise ValueError("bug")

    sup = _supervise(_watchdog(clock, timeline), broken, Hang(clock, times=0))
    with pytest.raises(ValueError, match="bug"):
        sup.run()


def test_a_stalled_run_is_interrupted_and_resumed_once(
    clock: FakeClock, timeline: Timeline
) -> None:
    hang = Hang(clock)
    calls: list[int] = []

    def run() -> str:
        calls.append(len(calls) + 1)
        hang.maybe_hang()
        return f"finished on start {len(calls)}"

    sup = _supervise(_watchdog(clock, timeline), run, hang)
    assert sup.run() == "finished on start 2"
    assert sup.starts == 2 and len(hang.stalls) == 1
    assert hang.stalls[0].idle >= STALL
    assert [str(e) for e in sup.interrupted_errors] == ["session killed by the interrupt"]
    assert timeline.kinds() == [STALL_RESTART_EVENT]


def test_a_run_that_does_not_stop_after_the_interrupt_raises_stuck_limit(
    clock: FakeClock, timeline: Timeline
) -> None:
    hang = Hang(clock, stops=False)

    def run() -> str:
        hang.maybe_hang()
        return "late"

    sup = _supervise(_watchdog(clock, timeline), run, hang, stop_timeout_seconds=0.05)
    with pytest.raises(StallError, match="did not stop") as raised:
        sup.run()
    assert isinstance(raised.value, LimitReachedError)
    assert raised.value.stop_code == StopCode.LIMIT
    hang.interrupted.set()


def test_a_limit_no_step_consumes_raises_stuck_limit(clock: FakeClock, timeline: Timeline) -> None:
    """A run with no stop checks that keeps hanging: restart, limit, then give up."""
    hang = Hang(clock, times=3)

    def run() -> str:
        hang.maybe_hang()
        return "never"

    dog = _watchdog(clock, timeline)
    with pytest.raises(StallError, match="no step ran to stop the task"):
        _supervise(dog, run, hang).run()
    assert len(hang.stalls) == 2  # the restart and the limit; the third stall gives up
    assert timeline.kinds() == [STALL_RESTART_EVENT, STALL_LIMIT_EVENT, STALL_LIMIT_EVENT]


# --- the RPI chain under the supervisor -----------------------------------------------------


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


class Supervised:
    """One task's chain under a watchdog; research hangs ``hangs`` times."""

    def __init__(
        self,
        config: FactoryConfig,
        index: SpecIndex,
        dirs: tuple[Path, Path],
        clock: FakeClock,
        hangs: int,
    ) -> None:
        self.timeline = Timeline(clock)
        self.dog = _watchdog(clock, self.timeline)
        self.hang = Hang(clock, hangs)
        self.h = Escalations(config, index, dirs, scripts(), ["baseline", "pass"])
        self.h.rebuild(on_event=self.on_event, stop_checks=(self.dog.check,))

        def before_session(role: Role, attempt: int) -> None:
            if role == Role.RESEARCHER:
                self.hang.maybe_hang()

        self.h.before_session = before_session
        self.sup = _supervise(self.dog, self.start_or_resume, self.hang)

    def on_event(self, kind: str, message: str, data: dict[str, Any]) -> None:
        self.h.events.append((kind, message, data))
        self.timeline.write(kind, message, data)

    def start_or_resume(self) -> RpiState:
        if not self.h.graph.get_state(self.h.thread).values:
            return self.h.start()
        return self.h.resume()

    def run(self) -> RpiState:
        return validate_rpi_state(dict(self.sup.run()))


def test_a_hung_session_is_restarted_from_checkpoint_and_the_task_finishes(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path], clock: FakeClock
) -> None:
    s = Supervised(config, index, dirs, clock, hangs=1)
    final = s.run()
    assert final["status"] == "done" and s.h.requests == []
    assert s.sup.starts == 2 and len(s.hang.stalls) == 1
    # Resumed from the checkpoint: the baseline test run is not repeated, research runs
    # once to its end, and every scripted session ran.
    assert s.h.executor.runs == 2
    assert s.h.roles() == [Role.RESEARCHER, Role.PLANNER, Role.CRITIC, Role.IMPLEMENTER]
    assert s.h.fake.unused_scripts() == []
    kinds = s.timeline.kinds()
    assert kinds.count(STALL_RESTART_EVENT) == 1 and STALL_LIMIT_EVENT not in kinds
    assert kinds.count(SESSION_STARTED_EVENT) == 5  # research twice, then P, C, IM
    assert kinds.index(STALL_RESTART_EVENT) < kinds.index("rpi_session")


def test_a_session_that_hangs_again_after_the_restart_escalates_stuck_limit(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path], clock: FakeClock
) -> None:
    s = Supervised(config, index, dirs, clock, hangs=2)
    final = s.run()
    assert final["status"] == "escalated" and final["stop_code"] == StopCode.LIMIT.value
    assert final["stop_step"] == "research" and final["stop_detector"] == "check"
    assert final["stop_details"]["limit"] == LIMIT_NAME
    assert s.h.visited()[-1] == "escalate"
    (request,) = s.h.requests
    assert request.code == StopCode.LIMIT and request.details["limit"] == LIMIT_NAME
    assert s.sup.starts == 3 and len(s.hang.stalls) == 2  # start, restart, resume to stop
    assert s.h.roles() == []  # no research session ever finished
    kinds = s.timeline.kinds()
    assert kinds.count(STALL_RESTART_EVENT) == 1 and kinds.count(STALL_LIMIT_EVENT) == 1
    assert kinds[-1] == "rpi_task_escalated"
    assert s.dog.pending is None  # the limit was consumed by the step's check
