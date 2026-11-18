# 0079 · A session that stops without `finish` is reminded once, in the same conversation

- Date: 2026-11-18
- Status: Accepted (owner chose the reminder; details are Claude's, "flag if wrong")
- Task: E3-S7-T2 (real-agent smoke build)
- Brief sections: 7.6, 7.8

## Context

On K2 Horizon, 4 of 6 sessions in run `6a9176e7` ended with a plain text reply instead of calling `finish`. Since the earlier bug fix, such a session is `failed`, which is correct. But each one cost a whole session of work, and three researcher failures in a row escalated SMOKE-3 with `STUCK-RETRY-LIMIT`.

## Decision

1. In `run_agent`, after `run()` returns, the session gets one reminder (`FINISH_REMINDERS = 1`) when all of these hold:
   - the conversation ended `finished`;
   - the context guard did not fire;
   - the conversation holds no `finish` call.

   The reminder (`FINISH_REMINDER`) is sent as a user message and `run()` is called again, in the same conversation, so the model keeps its context and work. It says the session will count as failed and asks for `finish` with `output` (when the role has one) and `agentNotes`.
2. There is no reminder after an error, a turn or budget limit, or a context stop; those end the session as they always did. If the model ignores the reminder, the session is `failed`, as before.
3. `ExecutionOutcome.finish_reminders` counts reminders; it crosses the container boundary with the rest of the outcome. When it is above 0, the runner writes a `finish_reminder` event with the session, role, task, count, and final status, so the rate can be watched per model.

## Effect

- The reminder's `run()` gets the SDK's per-run limits again (`max_iteration_per_run`, `max_budget_per_run`). A reminded session can therefore use up to twice its turn and budget allowance. The task and run budgets still apply across sessions.
- A model that calls `finish` never sees the reminder.
