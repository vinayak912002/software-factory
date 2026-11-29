# 0122 · The Rust pack image has a `kill` executable

- Date: 2026-11-29
- Status: Accepted (owner chose option 1 of #29: install `procps`).
- Task: E4-S4-T2
- Brief sections: 7.13
- Changes: `containers/builder-rust/Dockerfile` (`procps` added to the apt install).

## Context

In FT-01 run 8 (`698bb84e-…`), TLDR-8's implementer escalated `STUCK-CONFLICT` (#29, `a9f96562-…`).
- TLDR-6's locked test `test_ac_044` (`tests/page_lookup.rs:147`) sends SIGINT with `std::process::Command::new("kill")`.
- `factory-builder-rust` (Debian trixie) has no `/bin/kill` or `/usr/bin/kill`; `kill` is only a shell builtin there. Claude checked this in the image.
- The test failed with `send SIGINT: Os { code: 2, kind: NotFound }` before tldr got any signal, so no change in `src/` could make it pass.
- The other options were:
  - reopen the locked test to use `libc`/`nix`, which adds a dev-dependency outside TLDR-8's files;
  - accept the failure, which the merge gate refuses.

## Decision

- **`procps` is installed in `factory-builder-rust`**, so `/usr/bin/kill` exists for test runs and agent sessions. The test and the code are unchanged.
- **Run 8:**
  - its process was stopped while it waited on #29;
  - `factory-builder`, `factory-verifier`, and `factory-builder-rust` were rebuilt, which also brings decision 0121's container side;
  - #29 is answered "re-run TLDR-8's tests with no change", and the run is resumed with the same run ID.
