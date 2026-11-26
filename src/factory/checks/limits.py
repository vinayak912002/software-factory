"""Limits: the run clock, story and task timers, and the budget tracker (brief §6, §7.10, §7.16).

Every limit is checked in code, before every RPI step, through
:attr:`factory.rpi.nodes.RpiContext.stop_checks` (decision 0044). :meth:`Limits.stop_checks`
gives the checks in this order:

==========================  =========================================  ================
Check                       Fires when                                 Effect
==========================  =========================================  ================
:meth:`BudgetTracker.       run cost >= ``budget_usd *                 ``STUCK-LIMIT``;
run_check`                  budget_stop_ratio``                        no new work
:meth:`RunClock.check`      run working time >= ``run_hours``          ``STUCK-LIMIT``;
                                                                       no new work
:meth:`StoryTimer.check`    story working time >= ``story_minutes``    ``STUCK-LIMIT``
                            (``null`` turns this off, decision 0046)
                            task time > ``task_target_minutes``        one warning
                                                                       event, no stop
:meth:`BudgetTracker.       task cost >= ``task_budget_usd``           ``STUCK-LIMIT``,
task_check`                                                            this task only
==========================  =========================================  ================

A session that runs past ``llm_proxy.session_key_ttl_minutes`` (``stop_reason`` =
``timeout``) also stops its task with ``STUCK-LIMIT`` (:func:`session_limit`). A session
that reaches its tier's ``max_turns`` ends ``stopped`` (the SDK's limit; decision 0026)
and is tried again like any stopped session.

**Waiting does not count** (decision 0013). While a task waits for the owner (an
escalation answer or a plan approval), :meth:`Limits.task_ended` pauses the run clock
and the story's timers. The next step that runs starts them again, so time spent
waiting counts toward neither ``run_hours`` nor ``story_minutes``. The factory runs one
loop (decision 0045), so a waiting task means a waiting run.

**Timers survive a crash.** Their intervals are saved in :func:`timers_path` after every
change. **Costs** are read from the ``costs`` table, one row per session
(:func:`record_cost`, keyed by the session's name, migration 0005), so a rerun never
counts a session twice.
"""

from __future__ import annotations

import json
import threading
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from factory.agents.runner import STOP_TIMEOUT, SessionResult
from factory.config import FactoryConfig, LimitsConfig
from factory.db.models import Cost, CostMethod, Role, StopCode, Story, Task
from factory.escalation.stop_codes import StopCheck, StopSignal
from factory.observability.events import EventSink

#: The clock the timers read; always timezone-aware.
Now = Callable[[], datetime]

#: The event written once when a task passes ``task_target_minutes`` (decision 0012).
TASK_OVER_TARGET_EVENT = "task_over_target"
#: The detector name on every limit's :class:`StopSignal`.
DETECTOR = "check"

RUN_WATCH = "run"
TIMERS_VERSION = 1


def utc_now() -> datetime:
    return datetime.now(UTC)


def timers_path(config: FactoryConfig, run_id: str) -> Path:
    """Where a run's timers are saved: ``runs/<run-id>/limits/timers.json``."""
    return config.runs_dir(run_id) / "limits" / "timers.json"


def _story_watch(story: str) -> str:
    return f"story:{story}"


def _task_watch(task: str) -> str:
    return f"task:{task}"


def _signal(reason: str, limit: str, **details: Any) -> StopSignal:
    return StopSignal(StopCode.LIMIT, reason, DETECTOR, {"limit": limit, **details})


# --- timers -----------------------------------------------------------------------------


class TimerStore:
    """Named stopwatches, saved as JSON after every change.

    Each watch is a list of ``[start, end]`` intervals (ISO strings; ``end`` is ``None``
    while it runs). ``path=None`` keeps them in memory only. One lock guards every change.
    """

    def __init__(self, path: Path | None = None) -> None:
        self.path = path
        self._lock = threading.RLock()
        self._data: dict[str, Any] = {
            "version": TIMERS_VERSION,
            "watches": {},
            "warned": [],
            "waiting": {},
            "stories": {},
        }
        if path is not None and path.is_file():
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if loaded.get("version") != TIMERS_VERSION:
                raise ValueError(f"{path}: unknown timers version {loaded.get('version')!r}")
            self._data.update(loaded)

    @property
    def lock(self) -> threading.RLock:
        return self._lock

    def _save(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(self._data, indent=2, sort_keys=True), encoding="utf-8")
        tmp.replace(self.path)

    def _intervals(self, name: str) -> list[list[str | None]]:
        watches: dict[str, list[list[str | None]]] = self._data["watches"]
        return watches.setdefault(name, [])

    def running(self, name: str) -> bool:
        with self._lock:
            intervals = self._data["watches"].get(name, [])
            return bool(intervals) and intervals[-1][1] is None

    def started(self, name: str) -> bool:
        with self._lock:
            return bool(self._data["watches"].get(name))

    def start(self, name: str, now: datetime) -> bool:
        """Start (or resume) ``name``; ``False`` if it was already running."""
        with self._lock:
            if self.running(name):
                return False
            self._intervals(name).append([now.isoformat(), None])
            self._save()
            return True

    def stop(self, name: str, now: datetime) -> bool:
        """Pause ``name``; ``False`` if it was not running."""
        with self._lock:
            if not self.running(name):
                return False
            interval = self._intervals(name)[-1]
            start = datetime.fromisoformat(str(interval[0]))
            interval[1] = max(now, start).isoformat()
            self._save()
            return True

    def elapsed(self, name: str, now: datetime) -> timedelta:
        """Time ``name`` has run, counting a running interval up to ``now``."""
        with self._lock:
            total = timedelta()
            for start, end in self._data["watches"].get(name, []):
                begin = datetime.fromisoformat(str(start))
                finish = datetime.fromisoformat(end) if end is not None else now
                total += max(finish - begin, timedelta())
            return total

    # --- flags ---------------------------------------------------------------------

    def warned(self, task: str) -> bool:
        with self._lock:
            return task in self._data["warned"]

    def mark_warned(self, task: str) -> None:
        with self._lock:
            if task not in self._data["warned"]:
                self._data["warned"].append(task)
                self._save()

    def story_of(self, task: str) -> str | None:
        with self._lock:
            story: str | None = self._data["stories"].get(task)
            return story

    def set_story(self, task: str, story: str) -> None:
        with self._lock:
            if self._data["stories"].get(task) != story:
                self._data["stories"][task] = story
                self._save()

    def tasks_of(self, story: str) -> list[str]:
        with self._lock:
            return sorted(t for t, s in self._data["stories"].items() if s == story)

    def waiting(self, story: str) -> list[str] | None:
        """The tasks paused while ``story`` waits, or ``None`` if it is not waiting."""
        with self._lock:
            tasks: list[str] | None = self._data["waiting"].get(story)
            return None if tasks is None else list(tasks)

    def set_waiting(self, story: str, tasks: Sequence[str] | None) -> None:
        with self._lock:
            if tasks is None:
                self._data["waiting"].pop(story, None)
            else:
                self._data["waiting"][story] = sorted(tasks)
            self._save()


class RunClock:
    """The run's working time against ``run_hours`` (§6; decision 0013).

    It starts on the run's first check and pauses while the run waits for the owner
    (:meth:`pause`). Any check, which runs only when work is about to start, resumes it.
    """

    def __init__(self, limits: LimitsConfig, store: TimerStore, now: Now = utc_now) -> None:
        self.limit = timedelta(hours=limits.run_hours)
        self.store = store
        self.now = now

    def start(self) -> None:
        self.store.start(RUN_WATCH, self.now())

    resume = start

    def pause(self) -> None:
        """The run waits for the owner: an escalation, a plan approval, or the go/no-go."""
        self.store.stop(RUN_WATCH, self.now())

    @property
    def running(self) -> bool:
        return self.store.running(RUN_WATCH)

    def elapsed(self) -> timedelta:
        return self.store.elapsed(RUN_WATCH, self.now())

    def limit_reached(self) -> StopSignal | None:
        """``STUCK-LIMIT`` once working time reaches ``run_hours``; no new work starts."""
        elapsed = self.elapsed()
        if elapsed < self.limit:
            return None
        return _signal(
            f"run working time {_minutes(elapsed)} reached run_hours "
            f"({_minutes(self.limit)}); no new work starts",
            "run_hours",
            elapsed_seconds=elapsed.total_seconds(),
            limit_seconds=self.limit.total_seconds(),
        )

    def check(self, state: Mapping[str, Any]) -> StopSignal | None:
        """A :data:`StopCheck`: work is about to start, so the clock runs, then compare."""
        self.start()
        return self.limit_reached()


class StoryTimer:
    """Each story's working time against ``story_minutes``, and each task's elapsed time.

    A task that runs past ``task_target_minutes`` is never stopped: the first check after
    it passes the target writes one ``task_over_target`` event (decision 0012). While a
    story waits for the owner (:meth:`wait`), its timer and its running task's timer are
    paused; the next check of that story resumes them (decision 0013).
    """

    def __init__(
        self,
        limits: LimitsConfig,
        store: TimerStore,
        now: Now = utc_now,
        on_event: EventSink | None = None,
    ) -> None:
        minutes = limits.story_minutes
        #: ``None`` when ``story_minutes`` is ``null``: story time is kept but never stops.
        self.story_limit = None if minutes is None else timedelta(minutes=minutes)
        self.task_target = timedelta(minutes=limits.task_target_minutes)
        self.store = store
        self.now = now
        self.on_event = on_event

    # --- story and task lifecycle ----------------------------------------------------

    def start_story(self, story: str) -> None:
        with self.store.lock:
            if self.store.waiting(story) is not None:
                self.resume(story)
            self.store.start(_story_watch(story), self.now())

    def start_task(self, story: str, task: str) -> None:
        """Start ``task`` (and its story); safe to call before every step."""
        with self.store.lock:
            self.start_story(story)
            self.store.set_story(task, story)
            self.store.start(_task_watch(task), self.now())

    def end_task(self, task: str) -> None:
        """The task finished (``done`` or ``stopped``); its time stops."""
        self.store.stop(_task_watch(task), self.now())

    def wait(self, story: str) -> None:
        """The story waits for the owner: pause it and each of its running tasks."""
        with self.store.lock:
            if self.store.waiting(story) is not None:
                return
            now = self.now()
            paused = [t for t in self.store.tasks_of(story) if self.store.running(_task_watch(t))]
            for task in paused:
                self.store.stop(_task_watch(task), now)
            self.store.stop(_story_watch(story), now)
            self.store.set_waiting(story, paused)

    def resume(self, story: str) -> None:
        """The owner answered: resume the story and the tasks :meth:`wait` paused."""
        with self.store.lock:
            paused = self.store.waiting(story)
            if paused is None:
                return
            now = self.now()
            self.store.start(_story_watch(story), now)
            for task in paused:
                self.store.start(_task_watch(task), now)
            self.store.set_waiting(story, None)

    def waiting(self, story: str) -> bool:
        return self.store.waiting(story) is not None

    def story_elapsed(self, story: str) -> timedelta:
        return self.store.elapsed(_story_watch(story), self.now())

    def task_elapsed(self, task: str) -> timedelta:
        return self.store.elapsed(_task_watch(task), self.now())

    # --- checks -----------------------------------------------------------------------

    def warn_over_target(self, task: str) -> bool:
        """Write the one ``task_over_target`` event once ``task`` is past its target."""
        elapsed = self.task_elapsed(task)
        if elapsed <= self.task_target or self.store.warned(task):
            return False
        if self.on_event is not None:
            self.on_event(
                TASK_OVER_TARGET_EVENT,
                f"{task}: running {_minutes(elapsed)}, past task_target_minutes "
                f"({_minutes(self.task_target)}); it continues",
                {
                    "task": task,
                    "story": self.store.story_of(task),
                    "elapsed_seconds": elapsed.total_seconds(),
                    "target_seconds": self.task_target.total_seconds(),
                },
            )
        self.store.mark_warned(task)
        return True

    def limit_reached(self, story: str) -> StopSignal | None:
        """``STUCK-LIMIT`` once ``story``'s working time reaches ``story_minutes``.

        Never, when ``story_minutes`` is ``null`` (decision 0046).
        """
        if self.story_limit is None:
            return None
        elapsed = self.story_elapsed(story)
        if elapsed < self.story_limit:
            return None
        return _signal(
            f"story {story} working time {_minutes(elapsed)} reached story_minutes "
            f"({_minutes(self.story_limit)})",
            "story_minutes",
            story=story,
            elapsed_seconds=elapsed.total_seconds(),
            limit_seconds=self.story_limit.total_seconds(),
        )

    def check(self, state: Mapping[str, Any]) -> StopSignal | None:
        """A :data:`StopCheck` for ``state``'s story and task: start, warn, compare."""
        story, task = str(state["story_key"]), str(state["task_key"])
        self.start_task(story, task)
        self.warn_over_target(task)
        return self.limit_reached(story)


def _minutes(delta: timedelta) -> str:
    """A duration for a stop reason: minutes, or seconds below one minute.

    ``0.1 min`` would hide a 3.6-second limit and a 4-second elapsed time behind the
    same text, so an issue would not state them (FT-10).
    """
    seconds = delta.total_seconds()
    if abs(seconds) < 60:
        return f"{seconds:.1f} s"
    return f"{seconds / 60:.1f} min"


def usd(value: float) -> str:
    """``value`` in USD for a stop reason: 2 decimals, more when 2 would hide it.

    ``2.0`` gives ``2.00 USD``; ``0.001`` gives ``0.001 USD``, not ``0.00 USD``, so an
    issue never shows a limit or a spend as zero when it is not (FT-09).
    """
    text = f"{value:.6f}".rstrip("0")
    whole, _, cents = text.partition(".")
    return f"{whole}.{cents.ljust(2, '0')} USD"


# --- budget ------------------------------------------------------------------------------


class CostError(Exception):
    """A cost row cannot be written: unknown story or task, or a malformed entry."""


@dataclass(frozen=True)
class CostEntry:
    """One session's cost, for one ``costs`` row (§7.11, §7.16).

    ``session`` is the session's name (:func:`factory.records.schema.session_name`).
    ``task_key`` is ``None`` for a story-level session; ``story_key`` and ``task_key`` are
    both ``None`` for a run-level one, such as the holdout test writer (decision 0087),
    whose name is :func:`run_session_name`.
    """

    session: str
    story_key: str | None
    task_key: str | None
    role: Role
    tier: str
    model: str
    cost_usd: float
    cost_method: CostMethod
    input_tokens: int = 0
    output_tokens: int = 0
    proxy_cost_usd: float | None = None

    @classmethod
    def from_result(
        cls,
        session: str,
        story_key: str | None,
        task_key: str | None,
        role: Role,
        tier: str,
        result: SessionResult,
    ) -> CostEntry:
        return cls(
            session=session,
            story_key=story_key,
            task_key=task_key,
            role=role,
            tier=tier,
            model=result.model,
            cost_usd=result.cost_usd,
            cost_method=result.cost_method,
            input_tokens=result.input_tokens,
            output_tokens=result.output_tokens,
            proxy_cost_usd=result.proxy_cost_usd,
        )


#: Receives one :class:`CostEntry` per session; called again for a session on a rerun.
CostSink = Callable[[CostEntry], None]


def _decimal(value: float) -> Decimal:
    return Decimal(str(round(value, 6)))


def run_session_name(run_id: uuid.UUID | str, role: Role | str, attempt: int) -> str:
    """The ``costs.session`` of a run-level session: ``<run-uuid>/-/-/<role>/<attempt>``.

    Run-level sessions save no handoff record (decision 0038), so this name is only a
    cost row's key; :func:`factory.records.schema.parse_session` does not accept it.
    """
    if attempt < 1:
        raise CostError(f"attempt must be 1 or more, got {attempt}")
    return f"{uuid.UUID(str(run_id))}/-/-/{Role(role).value}/{attempt}"


def record_cost(entry: CostEntry, run_id: uuid.UUID, db_session: Session) -> uuid.UUID:
    """Write ``entry`` as a ``costs`` row of run ``run_id``, once per session; flush only.

    A session already recorded keeps its row: the same session saved again (a node rerun)
    adds nothing and returns the existing row's ID. Raises :class:`CostError` when the
    story or task is not in the run.
    """
    if not entry.session or len(entry.session) > 512:
        raise CostError(f"session name must be 1 to 512 characters: {entry.session!r}")
    existing = db_session.scalar(select(Cost.id).where(Cost.session == entry.session))
    if existing is not None:
        return existing
    story_id: uuid.UUID | None = None
    if entry.story_key is None:
        if entry.task_key is not None:
            raise CostError(f"task {entry.task_key} is named without its story")
    else:
        story_id = db_session.scalar(
            select(Story.id).where(Story.run_id == run_id, Story.jira_key == entry.story_key)
        )
        if story_id is None:
            raise CostError(f"run {run_id} has no story {entry.story_key}")
    task_id: uuid.UUID | None = None
    if entry.task_key is not None:
        task_id = db_session.scalar(
            select(Task.id).where(Task.story_id == story_id, Task.jira_key == entry.task_key)
        )
        if task_id is None:
            raise CostError(f"story {entry.story_key} has no task {entry.task_key}")
    row = Cost(
        session=entry.session,
        run_id=run_id,
        story_id=story_id,
        task_id=task_id,
        role=entry.role,
        tier=entry.tier,
        model=entry.model,
        input_tokens=entry.input_tokens,
        output_tokens=entry.output_tokens,
        cost_usd=_decimal(entry.cost_usd),
        cost_method=entry.cost_method,
        proxy_cost_usd=None if entry.proxy_cost_usd is None else _decimal(entry.proxy_cost_usd),
    )
    db_session.add(row)
    db_session.flush()
    return row.id


def database_cost_sink(session_factory: sessionmaker[Session], run_id: uuid.UUID) -> CostSink:
    """A :data:`CostSink` writing ``costs`` rows for run ``run_id``; one transaction each."""

    def sink(entry: CostEntry) -> None:
        with session_factory() as session, session.begin():
            record_cost(entry, run_id, session)

    return sink


class BudgetTracker:
    """Run and task spend from the ``costs`` table, against the limits (§7.16).

    It is also the :class:`~factory.agents.openhands_runner.BudgetView` the OpenHands
    runner sizes each session key from: a session may spend what is left of the task's
    ``task_budget_usd``, and never more than what is left of ``budget_usd`` (decision
    0045: the 90% stop keeps new work from starting; work already running may use the
    rest).
    """

    def __init__(
        self, session_factory: sessionmaker[Session], run_id: uuid.UUID, limits: LimitsConfig
    ) -> None:
        self.session_factory = session_factory
        self.run_id = run_id
        self.budget = limits.budget_usd
        self.stop_at = limits.budget_usd * limits.budget_stop_ratio
        self.task_budget = limits.task_budget_usd

    def run_spent(self) -> float:
        query = select(func.coalesce(func.sum(Cost.cost_usd), 0)).where(Cost.run_id == self.run_id)
        with self.session_factory() as session:
            return float(session.scalar(query) or 0)

    def task_spent(self, task_key: str) -> float:
        query = (
            select(func.coalesce(func.sum(Cost.cost_usd), 0))
            .join(Task, Cost.task_id == Task.id)
            .join(Story, Task.story_id == Story.id)
            .where(Story.run_id == self.run_id, Task.jira_key == task_key)
        )
        with self.session_factory() as session:
            return float(session.scalar(query) or 0)

    # --- BudgetView ----------------------------------------------------------------------

    def task_remaining_usd(self, task_id: str) -> float:
        """What is left of ``task_budget_usd`` for task ``task_id`` (its Jira key)."""
        return self.task_budget - self.task_spent(task_id)

    def run_remaining_usd(self) -> float:
        return self.budget - self.run_spent()

    # --- checks ---------------------------------------------------------------------------

    def run_limit_reached(self) -> StopSignal | None:
        """``STUCK-LIMIT`` once run spend reaches ``budget_usd * budget_stop_ratio``."""
        spent = self.run_spent()
        if spent < self.stop_at:
            return None
        return _signal(
            f"run cost {usd(spent)} reached {usd(self.stop_at)} "
            f"(budget_stop_ratio of {usd(self.budget)}); no new work starts",
            "budget_stop_ratio",
            spent_usd=spent,
            limit_usd=self.stop_at,
            budget_usd=self.budget,
        )

    def may_start_story(self) -> StopSignal | None:
        """``None`` while new stories may start; the run-budget signal once they may not."""
        return self.run_limit_reached()

    def run_check(self, state: Mapping[str, Any]) -> StopSignal | None:
        return self.run_limit_reached()

    def task_check(self, state: Mapping[str, Any]) -> StopSignal | None:
        """``STUCK-LIMIT`` for ``state``'s task once its cost reaches ``task_budget_usd``."""
        task = str(state["task_key"])
        spent = self.task_spent(task)
        if spent < self.task_budget:
            return None
        return _signal(
            f"task {task} cost {usd(spent)} reached task_budget_usd ({usd(self.task_budget)})",
            "task_budget_usd",
            task=task,
            spent_usd=spent,
            limit_usd=self.task_budget,
        )


# --- sessions -------------------------------------------------------------------------------


def session_limit(result: SessionResult) -> StopSignal | None:
    """``STUCK-LIMIT`` for a session that timed out (§7.10: "session timeout").

    A session stopped at ``max_turns`` or its spend limit is not a stop: it is tried
    again, and the task budget check catches a task that has spent its budget.
    """
    if result.stop_reason != STOP_TIMEOUT:
        return None
    return _signal("the session ran past its time limit and was stopped", "session_timeout")


# --- wiring ---------------------------------------------------------------------------------


#: Task statuses that wait for the owner, and that end a task's time.
WAITING_STATUSES = frozenset({"escalated", "awaiting_approval"})
FINISHED_STATUSES = frozenset({"done", "stopped"})


@dataclass(frozen=True)
class Limits:
    """The run's limit checks and the hook that pauses them while the owner is asked.

    Give :meth:`stop_checks` to ``RpiContext.stop_checks`` and :meth:`task_ended` to
    ``RpiContext.on_task_end``. Without a budget tracker only the timers are checked.
    """

    run_clock: RunClock
    story_timer: StoryTimer
    budget: BudgetTracker | None = None

    @classmethod
    def for_run(
        cls,
        config: FactoryConfig,
        run_id: str,
        *,
        budget: BudgetTracker | None = None,
        on_event: EventSink | None = None,
        now: Now = utc_now,
    ) -> Limits:
        """The limits of run ``run_id``, with timers saved under its run folder."""
        store = TimerStore(timers_path(config, run_id))
        return cls(
            RunClock(config.limits, store, now),
            StoryTimer(config.limits, store, now, on_event),
            budget,
        )

    def stop_checks(self) -> tuple[StopCheck, ...]:
        checks: list[StopCheck] = []
        if self.budget is not None:
            checks.append(self.budget.run_check)
        checks += [self.run_clock.check, self.story_timer.check]
        if self.budget is not None:
            checks.append(self.budget.task_check)
        return tuple(checks)

    def task_ended(self, state: Mapping[str, Any]) -> None:
        """Pause the clocks while the task waits for the owner; stop a finished task's time."""
        status = state.get("status")
        story, task = str(state["story_key"]), str(state["task_key"])
        if status in WAITING_STATUSES:
            self.story_timer.wait(story)
            self.run_clock.pause()
        elif status in FINISHED_STATUSES:
            self.story_timer.end_task(task)


__all__ = [
    "DETECTOR",
    "FINISHED_STATUSES",
    "TASK_OVER_TARGET_EVENT",
    "WAITING_STATUSES",
    "BudgetTracker",
    "CostEntry",
    "CostError",
    "CostSink",
    "Limits",
    "Now",
    "RunClock",
    "StoryTimer",
    "TimerStore",
    "database_cost_sink",
    "record_cost",
    "run_session_name",
    "session_limit",
    "timers_path",
    "utc_now",
]
