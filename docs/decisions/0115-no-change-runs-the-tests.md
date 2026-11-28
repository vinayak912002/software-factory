# 0115 · An implementation that changes nothing runs the task's tests

- Date: 2026-11-28
- Status: Accepted (owner's choice). The event names and where the check sits are Claude's; flag if wrong.
- Task: E4-S4-T2
- Brief sections: 7.15, 7.10
- Changes:
  - `rpi/nodes.py` (`committed` no longer retries on no change; `NO_CHANGE_EVENT`, `ALREADY_SATISFIED_EVENT`; `test_run` emits the second);
  - `tests/unit/test_implement_session.py` (2 tests replaced).

  This changes decision 0067's rule "no change = failed try". No change to the pack or the brief.

## Context

In FT-01 run `c30fa030-…` (run 7), the tests of TLDR-4 ("Argument surface and no-argument help", `@AC-041`, `@AC-043`) already passed at the baseline.
- **Correction (same day):** Claude first said TLDR-3's scaffold had written that code.
- The real cause: the app repo's `main` still held run 6's merged TLDR-2 story. Decision 0116 covers that.
- The rule below still stands. An earlier task, or code already in the app, can satisfy a task.
- The approved plan said "edit only if a test fails".
- The implementer read the code and changed nothing, three times.
- Under decision 0067, a session that leaves no change to the plan's files is a failed try *before any test runs*. The task escalated `STUCK-RETRY-LIMIT` (#17, escalation `1eacc881-…`).

## Decision

- A done implementation session that changed none of the plan's files writes `commit-<n>.json` with `commit: null` as before, emits `implement_no_change`, and goes to the task's test run.
- **Tests pass:** the task is done with no commit. `test_run` emits `task_already_satisfied`. The handoff record has `verified.commit: null` and the passing tests. `tasks.commit_sha` stays empty.
- **Tests fail:** the test-run retry ladder applies as for any failing run. The next session gets the log.
- The merge gate and the traceability check need no change. Traceability checks the commits that exist and each AC's passing test; the gate checks review rounds and test runs. A story whose every task is done with no commit has not been tried.
- A session that edits files outside the plan, or rewrites history, still stops as before.

## Run 7

#17 is answered: the tests already pass, so no change is needed. The resumed chain runs `implement` once more. That session is expected to change nothing; its test run passes, and TLDR-4 is done.
