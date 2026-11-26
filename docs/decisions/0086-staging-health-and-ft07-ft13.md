# 0086 · Staging checks get a `staging.health` key; FT-07 and FT-13 follow the pack's definitions

- Date: 2026-11-26
- Status: Accepted (the owner chose the two options marked below; Claude chose the details, flag if wrong)
- Task: E4-S1-T2 (staging health checks)
- Brief sections: 7.10, 11
- Changes: the plan's FT-07 ("missing `SMTP_PASSWORD`") and FT-13 ("staging DB down") subtasks; `factory.yaml` `staging` gains three keys

## Context

The build plan's E4-S1-T2 described FT-07 and FT-13 as staging faults. Neither the brief nor the pack defines them that way. The pack's `factory-tests/` files say:

| FT | Pack | Old plan subtask |
|---|---|---|
| FT-07 | a task's `files` lists `random/notes.txt`, outside the codebase roots → `factory check` `NOT READY` naming the file and the task; the task is not built until the plan is corrected | unset `SMTP_PASSWORD` → `STUCK-PERMISSION` |
| FT-13 | the planner returns a plan with an empty file list every time → `STUCK-RETRY-LIMIT` after 3 tries with the same fingerprint; the issue holds the retry history; other tasks in the story continue; the task is retried after the owner answers | staging database down → bounded retries, then `STUCK-PERMISSION` |

Decision 0058 settled the same conflict for FT-02, 03, 08, and 09 in favour of the pack.

The owner was asked two questions:

- What should this task build? The owner chose **the pack's FT-07 and FT-13, plus the staging checks as unit-tested factory code without FT labels**, over pack FTs only or keeping the plan as written.
- How is the database check configured? The owner chose **a new `staging.health` key with retries**, over a flagged step.

## Decision

### Staging checks (`release/staging.py`)

1. **Variables.** `deploy_to_staging` first checks that every `staging.env` name is set in `environ`. It does this before the app clone, checkout, or digest. An unset or empty name raises `StagingUnavailableError` naming the variables (never a value), with event `staging_unavailable` `{missing}`. Nothing runs and nothing is recorded. *Claude: an empty value counts as missing, flag if wrong.*
2. **Health checks.** There are three new keys:
   - `staging.health`: a list of `{name, command}`, default `[]`;
   - `staging.health_retries`: default 3, 0 to 20;
   - `staging.health_retry_seconds`: default 10, 0 to 600.

   The checks run in order after the cleaned checkout and before the first step. Each runs in a staging container like a step: same image, network, `/workspace` mount, and `--env` names.
   - A failed try (non-zero exit or timeout) is retried up to `health_retries` more times, `health_retry_seconds` apart, through an injectable `sleep`. *Claude: "3 retries" means 1 try + 3 retries = 4 tries, flag if wrong.*
   - A check that never passes stops the remaining checks. The deploy is recorded as `deploy-<n>.json` with `status: unavailable`, the tries under `health`, and every step `skipped`. `current.json` is not written. The log gets one block per try. Event `staging_unavailable` is sent (`failedCheck`). Then `StagingUnavailableError` is raised with `.result`.
   - A later deploy of the same digest runs again (it is not `reused`).
3. **Reuse first.** A digest already in `current.json` runs nothing, so no health check runs either. *Claude: flag if staging must be checked even when nothing is deployed.*
4. **The stop code.** `StagingUnavailableError` subclasses both `StagingError` and `stop_codes.InfrastructureUnavailableError`, so `from_error` gives `STUCK-PERMISSION` (§7.10). Other `StagingError`s (no section, no app clone, no digest) still carry no stop code.
5. **Record schema.** `factory-staging-deploy/1` gains `health: [{name, command, result, tries: [{exitCode, seconds, timedOut}]}]`. `read_deploy` treats a missing `health` as `[]`. The status adds `unavailable`.

### FT-07 (`tests/fault_injection/test_ft07.py`)

The fault adds `random/notes.txt` to SMOKE-4's files field (`customfield_10102`) in a copy of the recording. `check_jira_plan` and `factory check` give exactly one problem: `SMOKE-4: file random/notes.txt is outside the pack's codebase roots (src/, tests/) and matches no plan_checks.allowed_root_files glob`.

As for FT-08, the run stops at readiness and builds nothing. That includes SMOKE-3, which the pack's "does not build that task" does not require. Restoring the page gives `READY`, and a new run builds both tasks. No factory code changed: the check existed (decision 0011).

### FT-13 (`tests/fault_injection/test_ft13.py`)

*Claude's choices, flag if wrong:*

1. **The fault.** An empty file list cannot reach the factory: `ImplementationPlan.files` has `min_length=1`, so both the `finish` tool and `FakeAgentRunner` refuse it. The test uses the closest valid fault instead. SMOKE-4's planner lists only SMOKE-3's `src/tempconv/__init__.py`, three times. The plan structure check rejects it the same way each round, before the critic. The third rejection hits `attempts_per_check` = 3, and the task stops with `STUCK-RETRY-LIMIT`, `{count: 3, limit: 3}`.
2. **The task.** The fault goes on SMOKE-4, because SMOKE-3 waits for nothing. SMOKE-3 builds and commits normally ("other tasks continue").
3. **Retry history in the issue** (`escalation/flow.py`). When no test run failed, `what_was_tried` now lists one line per planning round, read from `revision-<round>-<source>.json`, before the session lines. Each line names who asked (structure check, critic, or owner), the fingerprint (first 12 hex digits), and the findings:
   ```
   plan round 1: the plan structure check asked for a revision (fingerprint 3f…): plan-structure: plan file src/tempconv/__init__.py is not one of the task's files
   ```
   The fingerprint is `revision_fingerprint(findings)`: the sorted `cites: text` lines through `error_fingerprint`, so the same failure gives the same value. The cap still counts revise verdicts, as before. It does not count only the same fingerprint, which the pack's wording might suggest.
4. **The last round's file** (`rpi/nodes.py`). `_Chain.revise` now writes the revision file at the cap too, and the stop sets `revision` to it. Before, the third round's findings were written nowhere, so the history had only two rounds.
5. **Resume** (`escalation/resume.py`). A `plan_structure_check` stop by `retry_limit` at the revise cap now resumes at `plan`, like a critique revise cap. Before, it resumed at the structure check, which rechecked the same plan and used up one of the new cycle's revisions. The unit case in `test_escalation_resume.py` changed to match. "Retried from scratch" is read as a fresh planning cycle: `revise_count` 0, the answer in the bundle, and the research note kept. The resumed chain runs planner, critic (pass), then implementer. The next pass of the run finishes both tasks, and the escalation is resolved with one `decisions` row.

## Consequences

- The plan's staging faults (unset variable, database down) are unit tests in `tests/unit/test_staging_deploy.py`, not fault-suite entries. E5's scorecard lists FT-07 and FT-13 by the pack's definitions.
- Stage 7's graph node (later in E4) must turn `StagingUnavailableError` into an escalation. The class's `stop_code` is ready for `from_error`.
- No real staging container ran. No pack has staging steps or a staging database yet.
