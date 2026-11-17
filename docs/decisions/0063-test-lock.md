# 0063 · The test lock is held by the factory; smoke-pack FT-10 follows the pack's definition

- Date: 2026-11-17
- Status: Accepted (the owner chose the lock store and the FT-10 source; details marked "flag if wrong" are Claude's, decision 0056)
- Task: E3-S3-T1
- Brief sections: 7.7, 11

## Context

1. **Where the lock lives.** The plan's subtasks said to write a `.factory-tests-locked` sentinel file in the story worktree, and to have `hooks/guard_edit.py` read it. But the worktree is the agents' workspace, so an agent could try to delete the file. The `edit` guard already blocks locked test paths through `GuardPolicy.tests_locked`, and the policy is the read-only `/bundle/guard-policy.json` (decision 0032).
2. **What FT-10 is.** The plan says "FT-10: a scripted task edits `tests/` → the hook blocks it → an event is logged". The pack's own `factory-tests/FT-10.md` is **Run clock limit**: `run_hours: 0.001` → `STUCK-LIMIT` with the elapsed time and the limit, no more tasks start, and the run can be resumed. For FT-02, FT-03, FT-08, and FT-09, the owner chose the pack's definitions (decision 0058).

## Decision (owner)

1. **A factory-held lock.** The lock is `runs/<run>/tests/<story>/lock.json`, outside the worktree, plus the story state. Every later builder session's policy gets `tests_locked=True` from it. After each step, an orchestrator check confirms the test paths have not changed since the lock, else `STUCK-POLICY`. There is no sentinel in the worktree, and `hooks/guard_edit.py` needs no change: it already blocks locked test paths when the policy says so.
2. **FT-10 is the pack's run-clock fault**, applied to a copy of the smoke pack (`tests/fault_injection/test_ft10.py`). The plan's locked-tests scenario is still tested, but not under the name FT-10 (`tests/unit/test_lock_tests_node.py` and the smoke run). This is a Plan change.

## Design (Claude; flag if wrong)

1. **`factory.checks.test_lock`:**
   - `lock_story_tests(story, worktree, *, config, run_id, test_paths=, on_event=, now=)` writes `lock.json` (`factory-test-lock/1`): `story`, `commit` (the worktree's `HEAD`), `test_paths`, `files` (the SHA-256 of each file's bytes under the test paths, tracked or untracked and not ignored), and `locked_at`. It then writes one `tests_locked` event.
   - It refuses with `TestLockError` when a test file is not committed (changed, staged, untracked, or deleted), or when there are no test files. The test writer's files are committed by the orchestrator (decision 0061), so this only happens when something went wrong.
   - It is repeat-safe: a lock already written is returned as it is, with no second event. A later change is never re-locked; it is for the check to find.
2. **The lock check.** `lock_check(config, run_id, story, worktree)` is a `StopCheck` (decision 0044), so it runs before every RPI step. It returns `STUCK-POLICY` (detector `check`, `details.check: test_lock`, `changes`, `commit`) when a test file was added, changed (committed or not), or removed. With **no lock at all** it also stops with `STUCK-POLICY`: stage 5 never runs on tests that were not approved. A change an implementer makes is found before its test run, so the tests never run on the changed files.
3. **Policies.** `story_policy(config, role, *, run_id, story_key, plan_files=)` = `policy_for_role(...)` with `tests_locked` from the lock. Before the lock only the test writer may edit the test paths; after it, nobody may, the test writer included. The builder executor (still a stub, decision 0026) should write this policy before each session.
4. **The stage-4 node.** `make_review_tests_node` now locks by default (`lock_story_tests` with the story's event sink). `lock_tests=` still overrides it and may return the lock file or `None`. When a lock file is returned, the story state gets `tests_lock` (relative to `workspace_root`) and `tests_status: locked` (new value). An escalated story is never locked.
5. **A blocked edit is a `STUCK-POLICY` event.** The `edit` guard's `tests-locked` block reaches `events` as `guard_blocked` (decision 0032), and the chain stops with `STUCK-POLICY` (`from_guard_blocks`). The unit test runs the real `hooks/guard_edit.py` on the lock's policy, for the file editor and for a shell redirect.
6. **The smoke run now runs the full stage 4** (writer, reviewer, lock) and adds `lock_check` to each task's stop checks. The counts change once: 12 sessions, costs, and records instead of 10. With more than `TRIM_AFTER` (10) records, the oldest 10 are trimmed. Each task's bundles carry the two story-level records. Stage 4's session spans sit under the `tests` stage span, not under a story span.
7. **FT-10 setup.** `run_hours: 0.001` is set in both `factory.yaml` and the autonomy policy, so `factory check` is `READY` (not FT-06). The limits run on a fake clock (`SmokeFactory.now`) that moves one second per agent session (`SmokeFactory.make_runner`), so the stop is always at the same step: before SMOKE-3's plan-structure check, after 4 seconds. The diagnosis session counts as working time, so the clock pauses at 5 seconds. Waiting for the owner then adds nothing. The rerun starts nothing, and a fresh task's first check stops at once. After the owner raises `run_hours` and answers, `resume_task` continues SMOKE-3 at the stopped step, and the next pass builds SMOKE-4.
8. **Durations in stop reasons** (`factory.checks.limits._minutes`): below one minute they are shown in seconds (`4.0 s`, `3.6 s`). `0.1 min` hid both the elapsed time and the limit in FT-10's issue, which is the same problem decision 0058 item 6 fixed for USD amounts.

## Not done here

- Writing `story_policy` into `/bundle/guard-policy.json` before each real builder session. That belongs with the builder executor, which is still a stub.
- Resuming a task stopped by the lock check. The resume goes back to the stopped step, but the changed test file stays in the worktree, so the check stops it again until a person restores the file.
