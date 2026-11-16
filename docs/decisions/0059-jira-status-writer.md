# 0059 · Jira status writer in file mode

- Date: 2026-11-16
- Status: Accepted (Claude's design inside the brief's §7.14 mapping; every item is "flag if wrong", decision 0056)
- Task: E2-S7-T1
- Brief sections: 7.13, 7.14

## Context

§7.14: every state change of a story or task writes a Jira status change and a short comment. In `jira.mode: file` the factory appends to `runs/<run-id>/jira/changes.jsonl`, keeps the latest status of every issue in `jira/status.json`, and never writes the same change twice. The factory never reads Jira back. The build plan asks for the tracker to be called "from the code that writes `events` rows".

## Decision

1. **Hook point.** `record_event` (and `database_event_sink`) take an optional `observer`. Once the row is committed, the observer receives a `RecordedEvent` that carries the story's and task's Jira keys, looked up in the same transaction. The observer's errors are raised. `JiraProgress` is the observer. The build plan named `src/factory/graph/nodes.py` as the hook's file, but the stage nodes there are still stubs that emit nothing. Every task state change already passes through the RPI chain's events, so the hook is in `observability/events.py` instead.
2. **Storage.** `JiraTracker` protocol (`write(change) -> bool`, `statuses()`).
   - `FileJiraTracker` appends one JSON line per change, with `fsync`. It then rebuilds `status.json` from the whole log and writes it atomically (temp file, then replace).
   - A torn last line, left by a crash during a write, is cut off. A broken complete line raises `TrackerError`.
   - A duplicate write also repairs a missing or stale `status.json`.
   - One process-wide lock covers all file trackers.
   - `LiveJiraTracker` raises `NotImplementedError`. `open_tracker(config, run_id)` returns the file tracker.
3. **Repeat-safety key** is `(issue key, change id)`. The change id comes from the change itself, never from the event row: a rerun node emits its end event again, with a new row ID.

   | Event | Task status | Change id | Comment |
   |---|---|---|---|
   | (import) `JiraProgress.imported(plan)` | To Do (stories too) | `to-do` | `Not started.` |
   | `rpi_session_started` | In Progress | `<step>-<session>` | `In Progress: RPI step <step>, session <n>.` |
   | `rpi_tests` | In Progress | `tests-<label>` | `In Progress: RPI step baseline tests failed.` / `... test run attempt-<n> passed.` |
   | `rpi_task_done` | Done | `done` | `Done: the task's tests and checks passed.` |
   | `rpi_task_escalated` | Blocked | `escalated-<escalation id>` | `Blocked: <code> at the <step> step. GitHub issue: <link>.` |
   | `rpi_task_awaiting_approval` | Blocked | `plan-approval-<round>` | `Blocked: waiting for the owner to approve plan round <n>. GitHub issue: <link>.` |
   | `rpi_task_stopped` (owner's `block`) | Blocked | `stopped-<round>` | `Blocked: the owner blocked plan round <n>. GitHub issue: <link>.` |

   The RPI chain's end events now also carry `plan_round`, so the approval issue can be found.
4. **The link** is the issue file's `github.url` when the issue is live (decision 0053). Otherwise it is the dry-run file's path relative to `workspace_root`, such as `runs/<run>/github/issues/<id>.json`. With no issue file, the comment says that no GitHub issue was found.
5. **Stories** follow their tasks. Each story change's id is `<task>:<task change id>`.
   - The first task change moves a To Do story to In Progress.
   - A blocked task blocks the story; the comment links the task's issue.
   - The story returns to In Progress once none of its tasks is blocked.
   - `story_pr_opened` (`data.pull_request`) → In Review. `story_merged` → Done. Both are event names for E3 to emit.
6. **Done for a task** is the end of its chain (tests and checks passed). The table's "Merged → Done" applies to the story. The plan's done-when expects every task Done in a smoke run, which never merges.

## Flag if wrong

- Each RPI step and test run counts as its own state change, so a task has several In Progress entries, each naming its step.
- `To Do` is written for every issue at import, once per run. In live mode that would add a comment to every issue on every run.
- An owner's `block` maps to Blocked, which the §7.14 table does not list.
- A story whose task unblocks returns to In Progress, even if its pull request was open (In Review). E3 may need to revisit this when fix rounds run on an open pull request.
- A second blocked task does not add a story change, because the story is already Blocked.
- Comments are plain text. A live tracker would convert them to ADF.
- The lock is per process. Two factory processes on one run folder are not supported.

## Not done here

The real stage-3 import (E3-S1-T1) must call `JiraProgress.imported(plan)` and pass the observer to its event sinks. The smoke harness does this only with `track_jira=True`. Nothing writes `tasks`/`stories` status rows in the database yet.
