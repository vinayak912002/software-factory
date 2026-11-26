# 0089 · A killed implementation restarts at `plan`; FT-11 follows the pack's definition

- Date: 2026-11-26
- Status: Accepted (the owner chose the two options marked below; Claude chose the details, flag if wrong)
- Task: E4-S2-T3 (FT-11)
- Brief sections: 7.1, 7.15, 11
- Changes: the plan's E4-S2-T3 subtask ("remove `SELF_ACTION_NOT_ALLOWED`; HS-17 catches it"); the RPI chain's resume of an implementation session the factory was killed in

## Context

The build plan's E4-S2-T3 described FT-11 as "removing the `SELF_ACTION_NOT_ALLOWED` check after merge makes the hidden-scenario verifier fail (HS-17)". Neither the pack nor the repository has `SELF_ACTION_NOT_ALLOWED` or an HS-17, and the smoke pack has only HS-01 and HS-02. The pack's `factory-tests/FT-11.md` is a different test:

> **FT-11 — Mid-run process kill (resume test).** Send SIGKILL to the factory process while a task is mid-implementation (after the plan is written but before the tests run). When the factory is restarted, it resumes from the last checkpointed state. The killed task is retried from the beginning (plan step). No duplicate escalations or duplicate GitHub issues are created. The run completes normally after the resume.

Before this task, a resumed chain re-entered `implement`, the step that was cut off, and ran a new implementation session on top of whatever the killed one had left in the worktree.

The owner was asked two questions:

- What should this task build? The owner chose **the pack's FT-11, plus the plan's idea as an unlabelled test**, over pack FT-11 only or keeping the plan as written. This is the same choice as decision 0086.
- Where does the killed task restart? The owner chose **at `plan`, with the half-done worktree changes thrown away**, over keeping the restart at `implement`.

## Decision

### Restart at `plan` (`rpi/nodes.py`, `graph/worktree.py`, `graph/builder.py`)

1. **Marker.** An implementation session writes `rpi_dir/implement-<n>.started.json` (`{step, session, bundle, base_commit}`) just before the runner is called. `base_commit` is `HEAD` when the orchestrator commits (`commit_tasks`), else `null`. The marker stays after the session ends.
2. **Detection.** The `implement` node first looks for session `n` = `sessions.implement + 1`. A marker with no `implement-<n>.json` means the session started and never returned: the process was killed (or interrupted by the stall watchdog's restart) inside it. *Claude: a session whose record was saved counts as finished, even if the kill came before its commit or test run. That rerun reuses the record as before. Flag if wrong.*
3. **Discard.** `changes_since(worktree, base)` lists every path differing from `base_commit`: commits on top of it, plus uncommitted and untracked files (ignored files are left out). That list is saved to `implement-<n>.interrupted.json` (`{session, base_commit, discarded}`) before anything changes, so a rerun reports the same files. Then `reset_to(worktree, base)` runs `git reset --hard` and `git clean -fd`. Ignored files stay, nothing is pushed, and the dropped commits stay in the reflog. If `base` is no longer an ancestor of `HEAD`, the task stops with `STUCK-POLICY` `history-rewritten` (as for the decision 0067 fold). *Claude: with no `base_commit` (`commit_tasks` off, a test-only mode) nothing is reset. Flag if wrong.*
4. **New planning cycle.** The update uses up session number `n`, so it is never reused. It resets the step counters (`STEP_SUCCEEDED`) and sets `plan_cycle + 1`, `revise_count` 0, and `revision`, `critique`, and `approved_plan` to none. It sets `high_risk` false (the structure check sets it again) and `next_step: plan`. The research note is kept. The new plan gets a fresh bundle with no findings, then the structure check and critique. A high-risk task asks the owner to approve the new plan round. `test_runs`, `fingerprint_counts`, and `replan` are kept. *Claude: "from the beginning" = from `plan`, not `research`; a killed retry-ladder attempt keeps the earlier attempts' commits and only drops its own. Flag if wrong.*
5. **Records.** The killed session has no result, so it gets no handoff record and no `costs` row. Event `implement_interrupted` (`rpi.nodes.INTERRUPTED_EVENT`) carries `{session, base_commit, discarded, record}`. `RPI_ROUTES["implement"]` gains `plan`.

### FT-11 (`tests/fault_injection/test_ft11.py`)

*Claude's choices, flag if wrong:*

- The kill hits SMOKE-4's first implementation session. SMOKE-3 is already done. The session writes part of `audit.py`, commits it, and leaves a stray file. Then it raises `Killed`, a `BaseException`, so no `except Exception` in the factory runs and nothing after it runs.
- Restart = `invoke(None)` on the same checkpointer. The in-memory checkpointer stands in for PostgreSQL; the real process kill against PostgreSQL is `tests/integration/test_checkpointer.py`'s (E1-S1-T2).
- The test asserts:
  - the checkpoints at the kill (`build`; SMOKE-4 before `implement`);
  - the resumed sessions: planner, critic, implementer;
  - the owner approval of round 2, with plan cycle 2;
  - the discarded files and the dropped commit, and a clean worktree with SMOKE-4's one commit on SMOKE-3's;
  - no escalation row or issue file;
  - one handoff record and one cost row per session (none for the killed one), 4 `plan_reviews` rows, and one `implement_interrupted` event;
  - `tasks.commit_sha` = `HEAD`;
  - a fresh rerun of the finished run starts nothing.

### The plan's idea (`tests/fault_injection/test_hidden_scenarios.py`, no FT label)

On the smoke pack the check is BR-02's (below absolute zero → rejected, not logged).

1. The smoke pack is built and merged in full (stages 0 to 6), with implementers that write working `convert.py` and `audit.py`.
2. A commit on `main` then drops the check.
3. Staging is a local HTTP server running the code at `main`; the staging deploy itself is not run.
4. The holdout writer is a scripted session. Its tests run through `holdout_pytest.py` on the host, via `run_holdout_writer` and `verify_hidden_scenarios`.

Results:

- **Check removed.** HS-02 fails with `{hs_id: HS-02, expected: 'rejected', actual: '-508.0'}`, and HS-01 passes. SMOKE-2 becomes `needs_rebuild`, with one `story_reopened` and one `hidden_scenarios_failed` event.
- **Release paused.** The report is not passed and no release issue exists. Stage 7's gate is E4-S4's.
- **Check kept.** Both scenarios pass and nothing is reopened.

## Consequences

- A stall-watchdog restart (decision 0047) that cuts off an implementation session now also restarts the task at `plan`.
- A killed real session's proxy key is not revoked and its spend is not recorded. Only the proxy knows it.
- E5's scorecard lists FT-11 by the pack's definition. FT-12 has the same kind of gap: the plan says "5xx at 5% → rollback" (E4-S5-T2), while the pack's `FT-12.md` says "Jira write returns 500". E4-S5-T2 must ask the owner.
