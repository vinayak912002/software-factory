# 0109 · ripgrep in the builder image

- Date: 2026-11-28
- Status: Accepted. The owner chose to install ripgrep, over a guard that limits the read-only tools' paths.
- Task: E4-S4-T2
- Brief sections: 7.10, 7.16
- Changes:
  - `containers/builder/Dockerfile` (`ripgrep` from Debian trixie, beside git and tmux);
  - `tests/integration/test_builder_container.py` (+1, opt-in).

  No change to the pack or the brief. New system package: `ripgrep`. No Python dependency changed.

## Context

In FT-01 run `b19a1ff6-…`, TLDR-7's critic sessions 1, 4 and 8 each ran at about 100% CPU until the harness's 900-second session timeout. That gave `STUCK-LIMIT` escalations #6-style, then #12.

The owner ran `py-spy dump` on session 8, and its stack showed the cause:
- the agent was in the SDK's `GlobExecutor._execute_with_glob`;
- that is Python's `glob.glob(..., recursive=True)`, nine or more `_rlistdir` levels deep.

The SDK uses this path only when `rg` is missing. Every session log said "ripgrep (rg) not available". Python's recursive glob follows folder links. From a pattern rooted at or near `/`, it walks `/proc/<pid>/root` back to `/` with no end. The 1.2 GB `target/` folder in the worktree makes even a bounded walk slow.

## Decision

- The builder image installs `ripgrep`. The verifier and Rust images build `FROM factory-builder`, so they get it too.
- With `rg` on `PATH`, the SDK's `glob` and `grep` tools run `rg` in a subprocess with a 30-second timeout. `rg` does not follow links and honours git ignore files. A broad pattern now returns, or times out after 30 s, instead of stopping the session.
- The opt-in image test checks two things:
  - the SDK sees `rg`;
  - a `**/*.json` glob from `/` ends.

## Not changed

- The read-only tools may still search outside `/workspace`, `/pack` and `/bundle`. A path guard was the owner's other option and was not chosen.
- Spec tool results over 50 000 characters are still cut by the SDK, and they fill the critic's context. Sessions 3, 6 and 7 stopped at `context_limit`. This is noted for the progress log.
