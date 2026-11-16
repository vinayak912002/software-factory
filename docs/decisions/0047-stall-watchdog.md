# 0047 · Stall watchdog: one restart from checkpoint, then `STUCK-LIMIT`

- Date: 2026-11-15
- Status: Accepted. Items 2, 3, and 4 are the owner's answers in the E2-S2-T2 session. The others were decided inside the task, so **flag any that are wrong**.
- Brief sections: 7.10 ("No events for `stall_minutes`: watchdog, after one restart from checkpoint: `STUCK-LIMIT`")
- Task: E2-S2-T2
- Builds on: decisions 0024 (checkpointer, start-or-resume), 0044 (stop checks and the `escalate` node), 0045 (run clock paused while waiting)

## Design

1. **`src/factory/checks/watchdog.py`.** `StallWatchdog(stall_minutes, activity, *, progress=, waiting=, on_event=, now=)` and `RunSupervisor(watchdog, run, interrupt, *, poll_seconds=60, stop_timeout_seconds=300)`. `StallWatchdog.for_run(config, session_factory, run_id, limits=, extra_activity=, on_event=, now=)` wires it for a run. The clock is injectable (`now`), so tests run on fake time.
2. **Restart in-process (owner's answer).** Graph nodes are blocking calls in worker threads, and a hung one cannot be cancelled from outside. `RunSupervisor` runs the run's start-or-resume callable (for example `lambda: run_async(run_graph(graph, run_id))`) in a daemon worker thread and polls the watchdog between waits. On a stall it calls the `interrupt` hook, which stops the hung work (for an agent session: kill its builder container and revoke its proxy key; wired by the task that makes `BuilderContainerExecutor` real). It then waits up to `stop_timeout_seconds` for the worker to return and calls the callable again, which resumes from the last checkpoint. The interrupted node reruns from its start, and finished nodes do not run again (decision 0024). The error raised by the interrupted worker is expected: it is kept in `interrupted_errors` and not raised.
3. **The restart allowance comes back with progress (owner's answer).** The first stall restarts. A second stall with no progress since the restart gives `STUCK-LIMIT`. Progress after a restart gives back the restart, so only two stalls in a row escalate.
4. **Activity seam (owner's answer).** Agent sessions write no events while they run, and a session may run up to `session_key_ttl_minutes` (180), longer than `stall_minutes` (30). The watchdog takes several activity sources, and the latest time among them counts. `for_run` uses the run's newest `events` row (`database_latest_event`) plus `extra_activity`. A later task plugs in the session's live activity (for example, the container's agent steps) once `BuilderContainerExecutor` is real. **Until then, a session that runs longer than `stall_minutes` counts as a stall.** The RPI chain now writes `rpi_session_started` when a session begins, so each session gets its full `stall_minutes` from its own start.
   - Update (E2-S2-T3, decision 0048): the SDK's `Conversation(callbacks=[...])` sees every event inside a session, and the context limit already uses it (`ContextGuard`). It is the live activity source to plug in here. It runs inside the builder container, so it can reach the host watchdog only once `BuilderContainerExecutor` is real. The rule above is unchanged until then.
5. **Activity versus progress.** Activity resets the idle time. Progress gives back the restart. Both read `events`, and neither counts the watchdog's own `stall_restart` and `stall_limit` events. Progress also leaves out `rpi_session_started`: a resumed step starts its session again at once, and if that counted as progress, a session that hangs every time would be restarted forever.
6. **Boundaries.** Idle time is measured from the latest activity, or from the latest start, restart, or end of a wait, whichever is later. The stall fires when idle time reaches `stall_minutes` (`>=`), the same rule as the other limits (decision 0045). A restart resets the timer.
7. **Waiting is not a stall.** `waiting_for_owner(limits)` is true while the run clock has started and is paused. `Limits.task_ended` pauses it when a task ends `escalated` or `awaiting_approval`. While waiting, `poll()` returns `WAITING` and counts nothing. The stall clock starts again when the wait ends.
8. **How `STUCK-LIMIT` reaches the task.** The second stall sets a pending `StopSignal(STUCK-LIMIT, reason, "check", {"limit": "stall_minutes", "limit_seconds", "idle_seconds", "last_activity", "restarts"})` and writes a `stall_limit` event. The supervisor interrupts and resumes once more. `StallWatchdog.check`, a `StopCheck` for `RpiContext.stop_checks`, returns the signal once at the interrupted step's start, so the task goes through the `escalate` node like any other stop (checkpoint saved, `on_escalation` called, `rpi_task_escalated` event).
9. **When the limit cannot be delivered,** `StallError` (a `LimitReachedError`, so `STUCK-LIMIT`) is raised from `RunSupervisor.run()` to the caller. This happens in two cases: the worker does not stop within `stop_timeout_seconds` of the interrupt, or the resumed run stalls again before any step consumed the signal (for example, the run hangs somewhere with no stop checks).
10. **State in memory.** The watchdog's restart count and pending signal are not saved. If the process dies and is started again, the new watchdog's restart is unused.

## Files outside the task's Files list, and why

- `src/factory/rpi/nodes.py`: the `rpi_session_started` event (item 4). It is written only when a session really runs, not when a rerun reuses a saved session.

## Known limits (left to later tasks)

- Nothing runs the supervisor yet. The run loop (E3) must build `StallWatchdog.for_run(...)`, add `watchdog.check` to `stop_checks`, and run the graph through `RunSupervisor` with a real `interrupt` hook.
- The real interrupt (kill the session container, revoke its key) and the live session activity source wait for `BuilderContainerExecutor`.
- Stage nodes outside the RPI chain have no stop checks, so a stall there ends in `StallError` (item 9), not in the `escalate` node.
