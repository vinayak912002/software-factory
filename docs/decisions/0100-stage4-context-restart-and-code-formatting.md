# 0100 · Stage 4 continues a writer that ran out of context; agent code is formatted before the commit

- Date: 2026-11-27
- Status: Accepted (the owner chose the stage-4 restart and orchestrator formatting of code; Claude chose the details, flag if wrong)
- Task: E4-S4-T2
- Brief sections: 7.6, 7.15, 7.16
- Changes: `agents/test_reviewer.py` (`context_stopped`, the walk), `agents/test_writer.py` (`carry_files`, `previous_session`), the new `checks/formatting.py`, `rpi/nodes.py` (`format_code`), `agents/fixer.py`, `config.py` (`test_runner.format_code`, `test_runner.format_globs`), `prompts/test_writer.md`. No change to the pack or the brief. Decision 0062's rule (a failed writer round is a rejection) stays for every stop except the context guard.

## Context

FT-01 run `b19a1ff6-…` merged its first story (PR #3). Two problems followed:

1. **TLDR-6's test writer ran out of context twice.** Seven ACs plus unit slices in Rust test files; every `file_editor` write puts the file back into the prompt. Both rounds stopped at the 45K guard (`limits.context_fraction` 0.5 of 90K) before finishing. The RPI chain continues such a session (decision 0048); stage 4 had no restart, so each stop was a rejection, and the story escalated `STUCK-RETRY-LIMIT`.
2. **The repo's own CI failed on `cargo fmt --check`.** TLDR-4's implementer wrote `src/platform.rs` in a layout rustfmt changes. The factory's checks (clippy, `cargo check`, `cargo build`) never format-check code, so it passed the merge gate.

The owner chose a stage-4 context restart (over raising `context_fraction`) and orchestrator formatting of code, as for tests in decision 0094 (over adding `cargo fmt --check` to the lint check).

## Decision

### Stage 4's context restart

- `context_stopped(config, run, story, n)` reads writer round `n`'s session file: `stopped` with `stop_reason` `context_limit`. Saved rounds of an earlier run count too.
- Such a round is continued by the next round. It is not a rejection, and the findings carry over unchanged. The next bundle gets `previous_session` = `{attempt, files, reason}`, the test files the stopped rounds left in the worktree.
- That round's checks and commit treat those files as its own (`carry_files`). A continuation that only finishes still commits them.
- At most `limits.context_restarts` continuations in a row. One more escalates `STUCK-LIMIT` (`limit: context_restarts`), as in the RPI chain.
- The writer prompt says to read the files, keep what is right, write only what is missing, and keep each file small enough to finish.

### `test_runner.format_code` and the shared formatter

- `checks/formatting.format_files(config, worktree, files, command, executor=)` runs one command in a `builder.image` container, with `{files}` = the targets matching `test_runner.format_globs` (default `["*"]`).
- **The formatter never changes a file outside the session's own.** `rustfmt src/lib.rs` also formats every module `lib.rs` declares (checked on the merged `main`: it rewrote `src/platform.rs`). So every file unchanged before the run, not a target, and changed during it is checked out from `HEAD` again.
- The implement node runs `format_code` on the session's changed plan files, after its checks pass and before the commit and test run. The fixer does the same on its changed PR files before its commit.
- *Claude: a formatter failure (code it cannot parse) is only a `files_formatted` event with the problem; the test run's build check fails such code anyway. Flag if wrong.*
- `format_tests` (decision 0094) now uses the same helper, with the same messages and event.
- The tldr config: `format_code` and `format_tests` = `rustfmt --edition 2021 {files}`, `format_globs: ["*.rs"]`.

## Consequences

- Code the factory commits is formatter-clean in every file the task changed. `main`'s existing `src/platform.rs` is fixed by the next task that owns it (TLDR-8, in the current story), so the repo's CI is red until that story merges.
