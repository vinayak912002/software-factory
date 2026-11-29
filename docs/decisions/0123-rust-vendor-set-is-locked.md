# 0123 · The Rust pack image's vendored crates are locked

- Date: 2026-11-29
- Status: Accepted. Claude's fix for Claude's own mistake (flag if wrong). The owner's OK is needed to answer #30.
- Task: E4-S4-T2
- Brief sections: 7.13
- Changes:
  - `containers/builder-rust/deps/Cargo.lock` (new): the vendor set's exact versions, with `ipnet` at 2.12.2;
  - `containers/builder-rust/Dockerfile`: `cargo vendor --locked` only; the unlocked fallback is gone.

## Context

- **No lock file.** `deps/` had no `Cargo.lock`, so `cargo vendor --locked` always failed. The fallback, plain `cargo vendor`, then took the newest version of every crate on each build.
- **The rebuild changed one crate.** For decision 0122, Claude rebuilt `factory-builder-rust` in the middle of FT-01 run 8. That build vendored `ipnet` 2.12.3, where the earlier image had 2.12.2.
- **The app was locked to the old crate.** The app's `Cargo.lock` was committed by TLDR-3 (`1739f98`) against the old image, and it pins `ipnet` 2.12.2. Every check and test of TLDR-8 then failed before compiling: `failed to select a version for the requirement ipnet = "^2.9" (locked to 2.12.2)`.
- **The implementer escalated it.** It raised `STUCK-CONFLICT` (#30, `243a22db-…`).
- **Only `ipnet` differed.** Claude compared the app's lock with the new vendor directory. No other version was different.

## Decision

- **The lock file.** `deps/Cargo.lock` was made with `cargo generate-lockfile` against the vendored set, and its `ipnet` entry was set to 2.12.2. That entry carries the checksum from the app's lock.
- **Locked vendoring only.** The Dockerfile now vendors with `--locked` and nothing else. A rebuild vendors the same crates, and a lock that no longer resolves fails the build instead of changing what apps get.
- **Changing a vendored version** is now an edit to `deps/Cargo.lock`.
- **Verified:** the rebuilt image has `ipnet` 2.12.2 and `/usr/bin/kill`, and TLDR-6's worktree builds its tests offline in it (`cargo test --no-run`, network `none`).
- **Run 8:** the process was stopped again while it waited on #30. #30 is answered with its option 2, "the vendor directory carries 2.12.2 again; re-run TLDR-8's tests with no change", and then the run resumes.
