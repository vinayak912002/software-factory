# 0127 · A story's tests are formatted before every commit and before the lock

- Date: 2026-11-29
- Status: Accepted. The owner OK'd the fix, the restart, and the push to `main`. Claude chose the details (flag if wrong).
- Task: E4-S4-T2
- Brief sections: 7.6, 7.13
- Changes:
  - `agents/test_writer.py`:
    - `write_story_tests` formats a `done` round's test files before its commit, also when the round failed its checks;
    - `format_before_lock`, event `tests_formatted_before_lock`;
  - `graph/nodes.py` (the stage-4 node calls `format_before_lock` before `lock_story_tests` when no lock exists);
  - tests: `test_write_tests_node.py` (+1, fails without the fix), `test_pack_image.py` (+2).

## Context

The owner saw `cargo fmt --check` fail on `factory-test` `main` (`d09c2f0`) after TLDR-18 merged. Four locked test files were not formatted: `tests/ac_014_015_render_local_file.rs`, `tests/ac_023_default_styling.rs`, `tests/ac_026_031_032_styling.rs`, and `tests/common/ansi.rs`.

- **Formatting needed a passing round.** Decision 0094 formats a writer round's tests, but only when the round passed its code checks.
- **Committing did not.** A round that ended `done` is committed either way, because a later round may build on it.
- **That is how the files got through.** TLDR-18's round 2 failed its tag checks, so it was committed (`d9c9c5e`) without formatting. The later rounds (after #38) formatted only the files they changed themselves.
- **Nothing later caught it.** The test-run `lint` check is `cargo clippy`, not `cargo fmt --check`. Round 2's files were reviewed, locked, and merged as they were.

## Decision

- **Before every commit.** A `done` writer round's test files are formatted before its commit, whether or not it passed its checks.
- **Before the lock.** Just before the lock, `format_before_lock` formats every test-path file the story's branch changed since the merge base with `app_default_branch`. If that changed anything, it commits those files as `<story>: format tests before the lock`.
  - This also covers rounds a rerun replays from their saved files, which are not formatted again.
  - It runs only when the story has no lock yet.
  - A formatter failure is only an event, and the lock goes ahead.
- **Repair of `main` (owner OK'd).** Claude ran `rustfmt --edition 2021` on the four files in the app clone and confirmed that `cargo fmt --check` passes. The change was committed alone on `main` as `TLDR-18: format test files (decision 0127)` (`c90d1d6`, formatting only) and pushed to `origin/main` with `token_push`.
  - TLDR-21's branch was made from `d09c2f0` and does not touch these files, so it merges cleanly.
  - Later stories branch from `c90d1d6`.
- **Run 8.** Its process was stopped during TLDR-21's stage 4 (writer session 34 was killed and is rerun) and resumed with this fix.
