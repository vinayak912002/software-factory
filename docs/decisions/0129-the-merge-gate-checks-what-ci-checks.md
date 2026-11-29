# 0129 · The merge gate checks what CI checks; the plan gate knows every task

- Date: 2026-11-29
- Status: Accepted. The owner chose "full suite + fmt" and the test fix on `main`. The harness fix and the details are Claude's (flag if wrong).
- Task: E4-S4-T2
- Brief sections: 7.11, 7.15
- Changes:
  - `config.py` (`TestRunnerConfig.suite_command`);
  - `rpi/test_runner.py` (`run_suite_tests`, `SUITE_ID`);
  - `graph/nodes.py` (`story_test_runs` adds the suite run);
  - `factory.yaml` (`lint` runs `cargo fmt --check` first; `suite_command: "cargo test --all-targets"`) and `factory.yaml.example`;
  - `tests/integration/test_smoke_full_build.py` (`FullBuildFactory.context_extras`: the plan gate gets every task of the run);
  - tests: `test_pack_image.py` (+3).

## Context

In FT-01 run 8 (`698bb84e-…`), two things went wrong.

### The plan gate crashed

The owner passed TLDR-29's plan (#54). Recording the answer raised `KeyError: 'TLDR-29'`, and the run's process ended.
- The harness keeps one `PlanApprovalGate` per run, but built it with the tasks of the first story that needed one (TLDR-9's TLDR-10).
- TLDR-29 is the first high-risk task in a later story. The smoke pack has one story, so no test reached this.

### CI failed `cargo test`

CI failed on TLDR-25's PR and on `main` after the merge (`b57e0b7`). TLDR-25's branch push at the same commit passed.

- **The failing test.** It was `ac_048__unit__system_cache_page_is_fresh_regardless_of_age` (`tests/cache_unit.rs`).
  - The file's tests share process-wide environment variables. `ac_034` sets `TLDR_CACHE_ENABLED=0` and leaves it set.
  - `ac_048` did not set it, and `LocalCache::system_cache()` reads `use_cache` from the environment.
  - So `ac_048` failed whenever it ran after `ac_034`. It passed alone, failed in a single-threaded full run, and was flaky in CI's parallel runs.
- **Why the merge gate passed it.** The gate runs each task's tests filtered by name (decision 0033), so `ac_048` only ever ran alone. The gate also had no `cargo fmt --check` (see 0127).
- **The gap.** The gate checked less than the app's CI, which runs `cargo fmt --check`, `cargo clippy -D warnings`, and `cargo test`.

## Decision

- **The plan gate.** It is built with every task of the run (tasks joined to stories by `run_id`).
- **A full-suite run.** `test_runner.suite_command` is run once on the story's `HEAD` at the merge gate (`run_suite_tests`, log `<story>.suite-<label>.log`).
  - It is judged by its exit code alone and reported as test ID `suite`.
  - A failed suite blocks the merge like any failed test run. The gate escalates `STUCK-POLICY` once per head, so the owner sees it before anything is pushed.
  - When `suite_command` is not set, nothing changes. The smoke config does not set it.
- **A format check.** `lint` runs `cargo fmt --check` before clippy, in every implement test run and at the merge gate. Locked tests are formatted before the lock (0127), and code before each commit (0100).
- **The test fix (owner OK'd).**
  - **On `main`.** `ac_048` now sets `TLDR_CACHE_ENABLED=1` itself. Claude checked that `cargo fmt --check`, the full `cargo test` (three default runs and one with `--test-threads=1`), and `cargo clippy -D warnings` all pass. The fix is committed as `TLDR-25: make ac_048 independent of test order` (`6f975fb`) and pushed to `origin/main`.
  - **On TLDR-28's branch.** TLDR-28 is in progress and was branched from `b57e0b7`. `main` was merged into it as `bbad7a0` (`TLDR-28: merge main with the ac_048 fix (decision 0129)`).
  - **TLDR-28's lock.** It was moved to `tests/TLDR-28/superseded/lock-0129.json`, and a new lock was written at `bbad7a0`. It holds the same 40 files; only `tests/cache_unit.rs` changed.
- **Run 8.** It is restarted with these changes. TLDR-29's plan approval is replayed from the recorded answer.
