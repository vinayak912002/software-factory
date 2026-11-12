# 0012 · `task_target_minutes` is a guideline, not a hard limit

- Date: 2026-11-12
- Status: Accepted (owner)
- Brief sections: 6, 7.10
- Answers: open question Q4

## Context

`factory.yaml` lists `task_target_minutes: 45` under `limits`, but the brief never said what happens when a task runs past it. The stop-code table in §7.10 has rows for story time, task cost, stalls, and the run budget, but none for task time.

## Decision

- `task_target_minutes` is a **sizing guideline**. A task that runs past it is never stopped and never raises `STUCK-LIMIT`.
- The factory records each task's elapsed time. When a task passes the target, it writes one warning event for that task, so over-target tasks appear in `factory status` and the run's records for the retro.
- The key stays in `limits` under the same name, so `factory.yaml` does not change shape.

**Why:** the owner's decision. A stuck task is already caught three other ways: the story limit (`story_minutes`), the stall watchdog (`stall_minutes`), and the per-task cost limit (`task_budget_usd`). A hard task-time cut-off would also hit slow tasks that are still making progress. That is most likely on retry and re-plan attempts, so they would be escalated for no good reason. The Jira plan has no per-task time estimates, so the target cannot be checked before a run either.

## Effect

- Brief §6: the template comment says the key is a guideline. §7.10: a note under the stop-code table.
- Plan E2-S2-T1: records task elapsed time and writes the warning event; "done when" checks that an over-target task is not stopped.
- E0-S2-T1 only loads and validates the value (a positive integer); it enforces nothing.
