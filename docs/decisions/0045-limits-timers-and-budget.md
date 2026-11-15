# 0045 · Limits: run clock, story and task timers, budget tracker, cost rows

- Date: 2026-11-15
- Status: Accepted. Items 2, 3, 4, and 5 are the owner's answers in the E2-S2-T1 session; the others were decided inside the task, so **flag any that are wrong**.
- Brief sections: 6, 7.10, 7.16, 7.17
- Task: E2-S2-T1
- Builds on: decisions 0012 (task target is a guideline), 0013 (waiting does not count; $2 task budget; turn limits), 0026 (SDK limits), 0044 (stop checks)
- Resolves: decision 0044's known limit "a session timeout is still retried"

## Design

1. **`src/factory/checks/limits.py`** holds every limit check as a `StopCheck` for `RpiContext.stop_checks` (decision 0044), run before every RPI step. `Limits.stop_checks()` returns them in this order: run budget, run clock, story timer, task budget. Each stop is `StopSignal(STUCK-LIMIT, reason, "check", {"limit": <setting>, ...})`, and `details.limit` names the `factory.yaml` setting that fired (`budget_stop_ratio`, `run_hours`, `story_minutes`, `task_budget_usd`, `session_timeout`).
2. **One loop (owner's answer).** The factory runs one loop, so "the run waits for the owner" and "this task waits for the owner" are the same moment. `Limits.task_ended` (wired as the new `RpiContext.on_task_end`, called whenever the chain ends) pauses the run clock and the story timer, along with that story's running task timers, when the task ends `escalated` or `awaiting_approval`. The next check, which runs only when a step is about to start, resumes them. Waiting time therefore counts toward neither `run_hours` nor `story_minutes` (decision 0013). A task that ends `done` or `stopped` stops its own timer.
3. **`costs.session` (owner's answer: add a key column).** Migration 0005 adds `costs.session` (`String(512)`, not null, unique; existing rows are backfilled with their own ID). It holds the session name `<run>/<story>/<task or ->/<role>/<attempt>`. `record_cost(entry, run_id, db_session)` writes a session's row once, and a second write returns the existing row. `database_cost_sink(session_factory, run_id)` is the `CostSink` for the new `RpiContext.on_cost`. The chain sends a session's cost right after it saves the session file, and again whenever a rerun reuses that file. A crash between the two writes therefore still ends with exactly one row. Each row records role, tier, model, tokens, method, and proxy spend.
4. **Session spend cap (owner's answer): `budget_usd − spent`.** `BudgetTracker` is the runner's `BudgetView`. A session may spend `min(task_budget_usd − task spent, budget_usd − run spent)`. The 90% stop (`budget_usd × budget_stop_ratio`) keeps new work from starting, and work already running may use the last 10%.
5. **Session timeout → `STUCK-LIMIT` (owner's answer).** `SessionResult.stop_reason` is new: `max_turns` (the SDK's `MaxIterationsReached`), `max_budget` (`MaxBudgetReached`), or `timeout` (past `session_key_ttl_minutes`; the runner revokes the key). `session_limit(result)` stops the task for `timeout` only, after the question and guard checks, and the session is not run again. A session stopped by `max_turns` or `max_budget` ends `stopped` and is retried as before. The task budget check catches a task that has spent its budget. E2-S2-T3's `context_limit` can use the same field.
6. **Boundaries.** A limit fires when its value is reached: `elapsed >= story_minutes`, `elapsed >= run_hours`, `spent >= budget_usd × ratio`, `spent >= task_budget_usd`. The task-target warning fires once the task is past the target (`elapsed > task_target_minutes`). It is one `task_over_target` event per task, never a stop (decision 0012). It is written by the first check after the task passes the target, so a long single session warns at the next step. The flag is saved, so a restart does not warn again. The event is written before the flag is saved, so a crash in between could write it twice.
7. **Timers survive a crash.** `TimerStore` keeps named stopwatches as lists of `[start, end]` ISO intervals in `runs/<run-id>/limits/timers.json`, written through a temporary file after every change. A crash leaves the open interval running, so recovery time counts as working time. Times come from an injectable clock (`now`), so tests check each limit at exactly its value.
8. **Task and run spend** are sums over `costs` rows: the run by `run_id`, a task by its Jira key within the run (joined through `tasks` and `stories`). `BudgetTracker.may_start_story()` is the run-budget gate for the scheduler that starts stories (E3).

## Files outside the task's Files list, and why

- `src/factory/db/models.py`, `src/factory/db/migrations/versions/0005_cost_session.py`, `tests/unit/test_db_models.py`, `tests/integration/test_migrations.py`: item 3.
- `src/factory/agents/runner.py`, `src/factory/agents/openhands_runner.py`: item 5 (`stop_reason`).
- `src/factory/rpi/nodes.py`: the "run_task node" of the plan is the RPI chain (decision 0044). It gains `on_cost`, `on_task_end`, and the timeout stop.
- `tests/integration/test_e2e_smoke.py`: the smoke run now runs with the limits, budget, and cost rows wired in. This shows a full run hits no false limits and writes one cost row per session, also after a kill and after a rerun.

## Measured cost and turns (decision 0013's check)

No measurement exists yet. Every smoke run so far used `FakeAgentRunner` (`BuilderContainerExecutor` is a stub, and `ANTHROPIC_API_KEY` is not set in the proxy). So `task_budget_usd: 2.00` and `max_turns` 20/40/60 could not be compared with real numbers in this task. The `costs` rows written from now on make the comparison a single query once a real-agent smoke run happens.

## Known limits (left to later tasks)

- Nothing resumes an escalated or waiting task yet (E2-S4, E2-S5). The clocks resume on that task's next check, whenever it comes.
- The stall watchdog (`stall_minutes`) is E2-S2-T2.
- Story-level sessions (test writer, test reviewer; E3) must start the story timer (`StoryTimer.start_story`) and send their costs through `database_cost_sink` with `task_key=None`.
