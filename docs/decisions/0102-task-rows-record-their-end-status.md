# 0102 · A task row records how its chain ended

- Date: 2026-11-27
- Status: Accepted (Claude, flag if wrong)
- Task: E4-S4-T2
- Brief sections: 7.1
- Changes: `rpi/reviews.database_task_status_sink`; the test-side stage 5 (`SmokeFactory.task_graph`) wires it. No change to the pack, the brief, or an earlier decision.

## Context

On a rerun, stage 3 rebuilds the run state from the database rows (repeat-safe import, decision 0060). Story rows reached `done` at the merge, but no code wrote a task row's status when its RPI chain ended: tasks stayed `pending` with their `commit_sha` set. In FT-01 run `b19a1ff6-…`, after the first story merged, a rerun read its tasks as `pending`. The second story waits on them (decision 0093), so it never started, and the run paused with no session. Earlier reruns hid this, because they replayed the first story's own chains.

## Decision

- `database_task_status_sink(session_factory, task_ids)` is an `RpiContext.on_task_end` that writes the chain's end status to the task row: `done`, `escalated`, or `awaiting_approval`. `stopped` writes nothing. A `done` row is never changed back.
- The stage-5 harness composes it with `Limits.task_ended`.
- `test_finished_tasks_are_done_in_the_database` (smoke run) checks both rows are `done`.
