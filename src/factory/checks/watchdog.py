"""The stall watchdog: no activity for ``stall_minutes`` means a restart, then ``STUCK-LIMIT``.

Brief §7.10: "No events for ``stall_minutes``: watchdog, after one restart from
checkpoint: ``STUCK-LIMIT``." The design follows decision 0047.

**Activity.** :class:`StallWatchdog` reads the time of the run's latest activity from
one or more :data:`Activity` sources. The main one is :func:`database_latest_event`, the
newest ``events`` row of the run. It leaves out the watchdog's own events, so a restart
is not counted. A source returns ``None`` when it has seen nothing yet.
Agent sessions write no events while they run, so a later task plugs the session's live
activity in as another source. Until then, a session that runs longer than
``stall_minutes`` counts as a stall (decision 0047). The chain writes
``rpi_session_started`` when a session begins, so a session gets its full
``stall_minutes`` from its start.

**Waiting is not a stall.** While the run waits for the owner (an escalation answer or a
plan approval; :func:`waiting_for_owner` reads the run clock that ``Limits.task_ended``
pauses), no time is counted. The stall clock starts again from the moment the wait ends.

**One restart, then the limit.** :meth:`StallWatchdog.poll`:

=================================================  ===========================================
Situation                                          Result
=================================================  ===========================================
waiting for the owner                              :attr:`WatchdogAction.WAITING`
idle < ``stall_minutes``                           :attr:`WatchdogAction.OK`
idle >= ``stall_minutes``, no restart since the    :attr:`WatchdogAction.RESTART`; a
last progress                                      ``stall_restart`` event
idle >= ``stall_minutes`` again, with no progress  :attr:`WatchdogAction.LIMIT`; a
since the restart                                  ``stall_limit`` event and a pending
                                                   ``STUCK-LIMIT`` signal
=================================================  ===========================================

"Idle" is measured from the latest activity, or from the latest restart (or start, or
end of a wait) when that is later, so a restart resets the timer. Progress after a
restart gives back the one restart (the owner's choice, decision 0047). Progress is
activity other than ``rpi_session_started``: a resumed step starts its session again at
once, and a session that hangs every time must still reach the limit.

**How the limit reaches the task.** The pending signal is returned once by
:meth:`StallWatchdog.check`, a :data:`~factory.escalation.stop_codes.StopCheck` for
``RpiContext.stop_checks``. After the stalled run is stopped and resumed, the
interrupted step's check returns it, so the task goes through the ``escalate`` node like
any other stop (checkpoint saved, ``on_escalation`` called).

**The restart.** :class:`RunSupervisor` runs the run, a start-or-resume callable such as
``lambda: run_async(run_graph(graph, run_id))``, in a worker thread, and polls the
watchdog. A hung node cannot be cancelled from outside its thread, so on ``RESTART`` or
``LIMIT`` the supervisor calls its :data:`Interrupt` hook, which stops the hung work (for
an agent session: kill its container and revoke its proxy key). It then waits up to
``stop_timeout_seconds`` for the worker to return, and runs the callable again, which
resumes from the last checkpoint. An error raised by the interrupted worker is expected
and is not raised again. If the worker does not stop in time, or the run stalls again
after the limit was given and nothing consumed it, :class:`StallError` (a
``LimitReachedError``, so ``STUCK-LIMIT``) is raised to the caller.

The watchdog keeps its state in memory: a process that dies starts a new watchdog on
its restart.
"""

from __future__ import annotations

import enum
import threading
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final, cast

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from factory.checks.limits import DETECTOR, RUN_WATCH, Limits, Now, utc_now
from factory.config import FactoryConfig
from factory.db.models import Event, StopCode
from factory.escalation.stop_codes import LimitReachedError, StopSignal
from factory.observability.events import EventSink

#: Written when the watchdog restarts a stalled run.
STALL_RESTART_EVENT: Final = "stall_restart"
#: Written when a second stall gives ``STUCK-LIMIT``.
STALL_LIMIT_EVENT: Final = "stall_limit"
#: The watchdog's own events; they never count as the run's activity.
WATCHDOG_EVENTS: Final = frozenset({STALL_RESTART_EVENT, STALL_LIMIT_EVENT})
#: Written by the RPI chain when a session begins (``factory.rpi.nodes``).
SESSION_STARTED_EVENT: Final = "rpi_session_started"
#: Written by the test writer when its session begins (``factory.agents.test_writer``).
TEST_WRITER_STARTED_EVENT: Final = "test_writer_session_started"
#: Written by the test reviewer when its session begins (``factory.agents.test_reviewer``).
TEST_REVIEWER_STARTED_EVENT: Final = "test_reviewer_session_started"
#: Written by the code reviewer when its session begins (``factory.agents.code_reviewer``).
CODE_REVIEWER_STARTED_EVENT: Final = "code_reviewer_session_started"
#: Written by the fix session when it begins (``factory.agents.fixer``).
FIX_STARTED_EVENT: Final = "fix_session_started"
#: Events that are activity but not progress: a resumed step starts its session again
#: at once, which must not give back the restart (decision 0047).
NOT_PROGRESS_EVENTS: Final = WATCHDOG_EVENTS | {
    SESSION_STARTED_EVENT,
    TEST_WRITER_STARTED_EVENT,
    TEST_REVIEWER_STARTED_EVENT,
    CODE_REVIEWER_STARTED_EVENT,
    FIX_STARTED_EVENT,
}
#: The ``limit`` detail on the watchdog's :class:`StopSignal`.
LIMIT_NAME: Final = "stall_minutes"

#: The time of the run's latest activity, or ``None`` if there has been none.
Activity = Callable[[], datetime | None]


def _aware(value: datetime | None) -> datetime | None:
    """``value`` with a time zone; SQLite returns naive UTC times."""
    if value is None or value.tzinfo is not None:
        return value
    return value.replace(tzinfo=UTC)


def database_latest_event(
    session_factory: sessionmaker[Session],
    run_id: uuid.UUID,
    *,
    ignore: frozenset[str] = WATCHDOG_EVENTS,
) -> Activity:
    """The ``created_at`` of run ``run_id``'s newest ``events`` row, leaving out ``ignore``."""
    query = select(func.max(Event.created_at)).where(
        Event.run_id == run_id, Event.kind.not_in(sorted(ignore))
    )

    def latest() -> datetime | None:
        with session_factory() as session:
            return _aware(session.scalar(query))

    return latest


def waiting_for_owner(limits: Limits) -> Callable[[], bool]:
    """``True`` while the run waits for the owner: its run clock has started and is paused.

    ``Limits.task_ended`` pauses the run clock when a task ends ``escalated`` or
    ``awaiting_approval``, and the next step's check starts it again (decision 0045).
    """
    clock = limits.run_clock

    def waiting() -> bool:
        return clock.store.started(RUN_WATCH) and not clock.running

    return waiting


class WatchdogAction(enum.StrEnum):
    OK = "ok"
    WAITING = "waiting"
    RESTART = "restart"
    LIMIT = "limit"


@dataclass(frozen=True)
class Stall:
    """One stall: when activity was last seen, how long the run has been idle, and why."""

    last_activity: datetime | None
    idle: timedelta
    restarts: int
    reason: str

    def to_json(self) -> dict[str, Any]:
        return {
            "last_activity": None if self.last_activity is None else self.last_activity.isoformat(),
            "idle_seconds": self.idle.total_seconds(),
            "restarts": self.restarts,
        }


@dataclass(frozen=True)
class Poll:
    """What one :meth:`StallWatchdog.poll` found; ``stall`` is set for RESTART and LIMIT.

    ``unconsumed`` is set on a LIMIT when the previous LIMIT's signal was never returned
    by :meth:`StallWatchdog.check`: the resumed run stalled again before any step ran.
    """

    action: WatchdogAction
    stall: Stall | None = None
    unconsumed: bool = False


class StallWatchdog:
    """Detects a run with no activity for ``stall_minutes`` (§7.10; decision 0047).

    ``activity`` is one source or several; the latest time among them resets the idle
    time. ``progress`` (default: ``activity``) is what gives back the restart once it
    reports a time after it. ``waiting`` says whether the run waits for the owner.
    ``on_event`` receives the ``stall_restart`` and ``stall_limit`` events. ``now`` is
    the clock, so tests run on fake time. One lock guards every change: :meth:`poll`
    runs on the supervisor's thread and :meth:`check` on the run's.
    """

    def __init__(
        self,
        stall_minutes: int,
        activity: Activity | Sequence[Activity],
        *,
        progress: Activity | Sequence[Activity] | None = None,
        waiting: Callable[[], bool] = lambda: False,
        on_event: EventSink | None = None,
        now: Now = utc_now,
    ) -> None:
        if stall_minutes <= 0:
            raise ValueError("stall_minutes must be > 0")
        self.limit = timedelta(minutes=stall_minutes)
        self.sources = _sources(activity)
        self.progress_sources = self.sources if progress is None else _sources(progress)
        self.waiting = waiting
        self.on_event = on_event
        self.now = now
        self._lock = threading.RLock()
        self._baseline: datetime | None = None
        self._restarted_at: datetime | None = None
        self._restarts = 0
        self._pending: StopSignal | None = None

    @classmethod
    def for_run(
        cls,
        config: FactoryConfig,
        session_factory: sessionmaker[Session],
        run_id: uuid.UUID,
        *,
        limits: Limits | None = None,
        extra_activity: Sequence[Activity] = (),
        on_event: EventSink | None = None,
        now: Now = utc_now,
    ) -> StallWatchdog:
        """The watchdog of run ``run_id``: its ``events`` rows, plus ``extra_activity``.

        Every event but the watchdog's own is activity; ``rpi_session_started`` is not
        progress. With ``limits``, waiting for the owner pauses the watchdog.
        """
        return cls(
            config.limits.stall_minutes,
            [database_latest_event(session_factory, run_id), *extra_activity],
            progress=[
                database_latest_event(session_factory, run_id, ignore=NOT_PROGRESS_EVENTS),
                *extra_activity,
            ],
            waiting=waiting_for_owner(limits) if limits is not None else lambda: False,
            on_event=on_event,
            now=now,
        )

    @property
    def restarts(self) -> int:
        """Restarts since the last progress: 0 or 1."""
        with self._lock:
            return self._restarts

    @property
    def pending(self) -> StopSignal | None:
        """The ``STUCK-LIMIT`` signal not yet returned by :meth:`check`."""
        with self._lock:
            return self._pending

    def start(self) -> None:
        """The run starts (or starts again): idle time counts from now."""
        with self._lock:
            self._baseline = self.now()

    def latest_activity(self) -> datetime | None:
        """The latest time any activity source reports."""
        return _latest(self.sources)

    def latest_progress(self) -> datetime | None:
        """The latest time any progress source reports."""
        return _latest(self.progress_sources)

    def poll(self) -> Poll:
        """Check once; restart on the first stall, give ``STUCK-LIMIT`` on the second."""
        with self._lock:
            now = self.now()
            if self.waiting():
                self._baseline = now
                return Poll(WatchdogAction.WAITING)
            latest = self.latest_activity()
            if self._restarted_at is not None:
                progress = self.latest_progress()
                if progress is not None and progress > self._restarted_at:
                    self._restarts = 0
                    self._restarted_at = None
            since = max((t for t in (latest, self._baseline) if t is not None), default=None)
            if since is None:
                self._baseline = since = now
            idle = now - since
            if idle < self.limit:
                return Poll(WatchdogAction.OK)
            self._baseline = now
            if self._restarts == 0:
                return self._restart(latest, idle, now)
            return self._give_limit(latest, idle)

    def _restart(self, latest: datetime | None, idle: timedelta, now: datetime) -> Poll:
        self._restarts = 1
        self._restarted_at = now
        stall = Stall(
            latest,
            idle,
            1,
            f"no activity for {_minutes(idle)} (stall_minutes {_minutes(self.limit)}); "
            "restarting from the last checkpoint",
        )
        self._emit(STALL_RESTART_EVENT, stall)
        return Poll(WatchdogAction.RESTART, stall)

    def _give_limit(self, latest: datetime | None, idle: timedelta) -> Poll:
        stall = Stall(
            latest,
            idle,
            self._restarts,
            f"no activity for {_minutes(idle)} after a restart from checkpoint "
            f"(stall_minutes {_minutes(self.limit)})",
        )
        unconsumed = self._pending is not None
        self._pending = StopSignal(
            StopCode.LIMIT,
            stall.reason,
            DETECTOR,
            {
                "limit": LIMIT_NAME,
                "limit_seconds": self.limit.total_seconds(),
                **stall.to_json(),
            },
        )
        self._emit(STALL_LIMIT_EVENT, stall)
        return Poll(WatchdogAction.LIMIT, stall, unconsumed)

    def _emit(self, kind: str, stall: Stall) -> None:
        if self.on_event is not None:
            self.on_event(kind, stall.reason, {**stall.to_json(), "limit": LIMIT_NAME})

    def check(self, state: Mapping[str, Any]) -> StopSignal | None:
        """A :data:`StopCheck`: the pending ``STUCK-LIMIT``, returned once."""
        with self._lock:
            signal, self._pending = self._pending, None
            return signal


def _sources(given: Activity | Sequence[Activity]) -> tuple[Activity, ...]:
    return tuple(given) if isinstance(given, Sequence) else (given,)


def _latest(sources: Sequence[Activity]) -> datetime | None:
    times = [t for t in (_aware(source()) for source in sources) if t is not None]
    return max(times) if times else None


def _minutes(delta: timedelta) -> str:
    seconds = int(delta.total_seconds())
    return f"{seconds // 60}:{seconds % 60:02d}"


class StallError(LimitReachedError):
    """The stalled run could not be stopped, or stalled again after the limit was given."""


#: Stops the hung work of a stalled run, such as the agent session's container.
Interrupt = Callable[[Stall], None]


class _Worker[T]:
    """One run of the callable in a daemon thread; keeps its result or error."""

    def __init__(self, run: Callable[[], T]) -> None:
        self.done = threading.Event()
        self.result: T | None = None
        self.error: BaseException | None = None
        self.thread = threading.Thread(target=self._main, args=(run,), daemon=True)

    def _main(self, run: Callable[[], T]) -> None:
        try:
            self.result = run()
        except BaseException as error:  # handed to the supervisor
            self.error = error
        finally:
            self.done.set()


class RunSupervisor[T]:
    """Runs the run under a :class:`StallWatchdog`, restarting it from checkpoint (§7.10).

    ``run`` must start or resume the run from its last checkpoint, and be safe to call
    again (the graph's nodes are repeat-safe, brief §7.1). ``interrupt`` stops the hung
    work of a stalled run. ``poll_seconds`` is the time between polls.
    """

    def __init__(
        self,
        watchdog: StallWatchdog,
        run: Callable[[], T],
        interrupt: Interrupt,
        *,
        poll_seconds: float = 60.0,
        stop_timeout_seconds: float = 300.0,
    ) -> None:
        self.watchdog = watchdog
        self.run_once = run
        self.interrupt = interrupt
        self.poll_seconds = poll_seconds
        self.stop_timeout_seconds = stop_timeout_seconds
        #: How many times the run was started: 1, plus one per restart.
        self.starts = 0
        #: Errors raised by interrupted runs, which were expected and not raised again.
        self.interrupted_errors: list[BaseException] = []

    def run(self) -> T:
        """Run to the end, restarting on a stall; returns the last run's result."""
        self.watchdog.start()
        while True:
            worker = _Worker(self.run_once)
            self.starts += 1
            worker.thread.start()
            poll = self._watch(worker)
            if poll is None:
                if worker.error is not None:
                    raise worker.error
                return cast(T, worker.result)
            assert poll.stall is not None
            if poll.unconsumed:
                raise StallError(f"{poll.stall.reason}; no step ran to stop the task")
            self.interrupt(poll.stall)
            if not worker.done.wait(self.stop_timeout_seconds):
                raise StallError(
                    f"{poll.stall.reason}; the stalled run did not stop within "
                    f"{self.stop_timeout_seconds:.0f}s of the interrupt"
                )
            if worker.error is not None:
                self.interrupted_errors.append(worker.error)
            self.watchdog.start()

    def _watch(self, worker: _Worker[T]) -> Poll | None:
        """Poll until the worker ends (``None``) or the watchdog says restart or limit."""
        while not worker.done.wait(self.poll_seconds):
            poll = self.watchdog.poll()
            if poll.action in (WatchdogAction.RESTART, WatchdogAction.LIMIT):
                return poll
        return None


__all__ = [
    "LIMIT_NAME",
    "NOT_PROGRESS_EVENTS",
    "SESSION_STARTED_EVENT",
    "STALL_LIMIT_EVENT",
    "STALL_RESTART_EVENT",
    "WATCHDOG_EVENTS",
    "Activity",
    "Interrupt",
    "Poll",
    "RunSupervisor",
    "Stall",
    "StallError",
    "StallWatchdog",
    "WatchdogAction",
    "database_latest_event",
    "waiting_for_owner",
]
