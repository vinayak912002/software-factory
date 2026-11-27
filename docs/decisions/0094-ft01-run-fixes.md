# 0094 · What the first FT-01 runs found: terminal rules, tool guesses, formatted tests

- Date: 2026-11-27
- Status: Accepted (the owner chose orchestrator formatting and kept decision 0062's rewrite rule; Claude chose the prompt fixes, flag if wrong)
- Task: E4-S4-T2
- Brief sections: 7.6, 7.7, 7.15
- Changes: three prompt rules, a new optional `test_runner.format_tests` key, and the FT-01 harness's escalation wiring. No change to the pack, the brief, or an earlier decision.

## Context

The first two real FT-01 runs on the tldr pack stopped early.

- **Run `7a4bbbad-…`** (3 sessions, 0.029 USD, 4 minutes):
  - TLDR-2's first test-writer session kept sending `cd tests`. The edit guard blocks a `cd` outside a subshell (decision 0032), the model resent it, and the SDK's stuck detector ended the session `failed`.
  - No prompt states the rule. Under decision 0062 that failed round used up the story's one rewrite.
  - The reviewer then rejected one test, correctly: AC-043's input is `tldr --platform invalid_plat` and the test added `ls`. The story escalated with `STUCK-RETRY-LIMIT`.
- **Run `76984021-…`** (10 sessions, about 0.08 USD, 11 minutes):
  - Stage 4 passed after one rewrite.
  - TLDR-3's planner raised a `STUCK-CONFLICT` question: the Jira checklist's CI runs `cargo fmt --check`, and the planner said the locked test file "appears not to be rustfmt-clean". It was clean. `rustfmt --edition 2021 --check` on that file exits 0, because rustfmt keeps that chained call split.
  - The planner cannot run tools and raised the question on a guess.
  - The harness had no question importer or escalation flow, so the report listed no escalations.

The owner was asked and chose:

1. The orchestrator formats stage-4 tests before review, commit, and lock (over the writer formatting them, or excluding tests from the check).
2. Decision 0062 stays: a failed writer round still counts as a rejection.

## Decision

- **Terminal rules** in the prompts of the three roles with a terminal (test writer, implementer, fix):
  - every command starts in `/workspace`;
  - never a bare `cd` (paths, or `(cd src && ls)`);
  - plain readable commands;
  - no network or installs;
  - a blocked command must be changed, never resent.
- **No questions about tools** in the prompts of the three read-only roles (researcher, planner, critic):
  - they cannot run the compiler, tests, linter, or formatter, so they never ask or block on a guess about whether code passes them;
  - the test run checks that;
  - locked tests are formatted and checked by the factory;
  - questions are about the spec, the Jira task, and the rules.
- **`test_runner.format_tests`** (optional; must contain `{files}`): `test_writer.format_tests` runs it once in a `builder.image` container (worktree at `/workspace`, `test_runner.network`, `{files}` = the round's test files, shell-quoted).
  - It runs after a `done` round passes its code checks, and before the commit. So the reviewer reads, and the lock records, the formatted files. Event `tests_formatted`.
  - A failure or timeout is a code-check problem (a rejection, decision 0062).
  - The tldr config uses `rustfmt --edition 2021 {files}`. It works without a `Cargo.toml`, which the first story's tests come before.
- **The FT-01 harness** wires the real escalation path into each task's chain: `import_questions` (question files become rows), `EscalationFlow` (diagnosis session, dry-run issue), the attempt recorder, recorded answers, and the decision lookup. An escalation now shows in the report.
- *Claude: the read-only prompts say locked tests are formatted. That holds when `format_tests` is set, as it is for the tldr pack; a pack without it relies on its test reviewer. Flag if wrong.*
