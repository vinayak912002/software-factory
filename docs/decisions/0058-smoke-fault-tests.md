# 0058 · Smoke-pack fault tests FT-02, FT-03, FT-08, FT-09 follow the pack's definitions

- Date: 2026-11-16
- Status: Accepted (owner chose the source; details marked "flag if wrong" are Claude's, decision 0056)
- Task: E2-S6-T1
- Brief sections: 11

## Context

The build plan's E2-S6-T1 subtasks described different faults from the pack's own `factory-tests/FT-xx.md` files:

| FT | Pack (`examples/tldr-py-to-rust/.../factory-tests/`) | Old plan subtask |
|---|---|---|
| FT-02 | `02-business-rules.md` deleted → readiness fails naming it, nothing built, no issue | one BR deleted → `STUCK-MISSING-INFO` |
| FT-03 | `03-acceptance-criteria.md` deleted → readiness fails naming it | conflicting values → `STUCK-CONFLICT` |
| FT-08 | `Blocks` cycle between two tasks → `NOT READY` naming the cycle, neither built | always-failing task → `STUCK-RETRY-LIMIT` |
| FT-09 | `task_budget_usd: 0.001` → `STUCK-LIMIT`, issue with spend and limit, others wait, resume after answer | `budget_usd: 5` → stop at $4.50 |

Brief §11.3 says "implement each `FT-xx` from the pack". The E5 scorecard also reports results by FT ID.

## Decision (owner)

The four tests implement the **pack's** definitions, applied to a copy of the smoke pack. This is recorded as a Plan change. The done-when's "unrelated-work continuation" check becomes "nothing is built" for the three check-time faults (FT-02, FT-03, FT-08). For FT-09 it becomes "the dependent task waits, then runs after the resume". The scenarios the old subtasks described are already covered by the stop-code tests (E2-S1-T2: retry limit, conflict, run budget) and by decision 0001's drift findings (FT-05, E3).

## Design (Claude; flag if wrong)

1. **Harness.** `tests/fault_injection/conftest.py` reuses the smoke run's `SmokeFactory` from `tests/integration/test_e2e_smoke.py`. It puts that folder on `sys.path`, as the unit tests import `fake_github`. `FaultFactory` adds what the smoke run leaves out, through a new `SmokeFactory.context_extras(task, context, runner)` hook:
   - `on_escalation`: the real `EscalationFlow` (row, diagnosis, dry-run issue);
   - `on_attempt`;
   - `answers`: `RecordedAnswers`;
   - `decision_lookup`.

   `SmokeFactory.run_task` is now `task_graph(...)` plus the invoke, so a test can rebuild a task's chain to resume it. `smoke_config(tmp_path, pack=, limits=)` points the config at a pack copy (and its `jira/`). The smoke run's behaviour is unchanged (its 11 tests pass).
2. **Each fault runs on a copy** of `build-input/`, `holdout/`, `factory-tests/`, and `jira/` under `tmp_path`. The committed smoke pack is never changed.
3. **FT-02, FT-03 (readiness):**
   - `check_pack` raises `ReadinessError`, and its first problem is `Missing required document: build-input/<file>`;
   - `factory check` exits 1 with `NOT READY` and the same first line;
   - the stage graph stops at `readiness` with `status: failed`. There are no task rows, sessions, test runs, worktree, `github/` folder, escalation rows, or costs.
4. **FT-08 (plan check):**
   - The fault adds link `20002` (SMOKE-4 blocks SMOKE-3) on both issues, as Jira stores a link.
   - `factory check` prints `NOT READY` with exactly `Dependency cycle: SMOKE-3 -> SMOKE-4 -> SMOKE-3`, and the run builds nothing.
   - "Until the cycle is resolved" is checked by restoring the page: the check prints `READY`, and a new run finishes both tasks.
5. **FT-09 (spend limit):**
   - Setup: policy row and config are both `0.001`, so `factory check` is `READY` (not FT-06). SMOKE-3's research session costs 0.0125 USD.
   - The stop: the task budget check before `plan` stops it with `STUCK-LIMIT` (`stop_step: plan`). One open escalation and one dry-run issue: the raw error names the spend and the limit, the details hold `spent_usd`/`limit_usd`, `blocked_work` includes SMOKE-4, and the diagnosis is labelled.
   - Waiting: a second pass of the run starts nothing.
   - The answer: an answer on the still-open issue is only `pending`. Once it is closed, `check_issue` returns it.
   - The resume: the owner sets the budget back to 2.00 in both places (`READY` again), and `resume_task` continues SMOKE-3 at `plan` (no research rerun). The next pass of the run builds SMOKE-4. The escalation is resolved, there is one `decisions` row, the decision file is in the worktree, and SMOKE-4's bundle carries the answer.
   - Scope limit: "other tasks do not start" is shown on the dependent task only. Holding *independent* tasks or stories is the scheduler's job (E3).
6. **USD amounts in stop reasons** (`factory.checks.limits.usd`): 2 decimals, or more when 2 would hide the value. A 0.001 USD limit read `0.00 USD` in the issue's raw error, which does not state the limit. Now `2.0` gives `2.00 USD` and `0.001` gives `0.001 USD`. The run-budget reason uses it too. Unit-tested in `tests/unit/test_limits.py`.
