# 0078 · Generated files are never a session's change; the missing-tag finding names the `@`

- Date: 2026-11-18
- Status: Accepted (owner approved the two fixes; details are Claude's, "flag if wrong")
- Task: E3-S7-T2 (real-agent smoke build)
- Brief sections: 7.8, 7.13

## Context

In the real smoke build on K2 Horizon (run `9cc91563`), round 2 of the test writer failed in two ways:

1. Its tests marked each AC as `# AC-001: ...`, without the `@`. The round-1 finding, "no test file carries this tag", did not lead the model to the missing `@`.
2. The session ran Python, which left `__pycache__/*.pyc` behind. The check flagged the root-level one as outside the test paths. The ones under `tests/` were committed with the tests.

## Decision

1. `factory.records.sink.snapshot_worktree` adds files with the pathspecs `GENERATED_PATHSPECS` (`:(exclude,glob)**/__pycache__/**`, `:(exclude,glob)**/*.pyc`). Such files keep their `HEAD` state in the snapshot. Creating or changing one is never in `filesChanged`, never checked against a role's paths, and never committed by the orchestrator. This holds for every role, because every changed-file list and commit comes from these snapshots.
2. The story test check's problem now reads `<tag>: no test file contains the exact text <tag>; the leading @ is part of the tag (a comment such as '# AC-001' without it does not count)`.

## Effect

Bytecode a session leaves in the worktree stays there as untracked files. It is removed with the worktree after the merge (`cleanup_worktree` removes untracked leftovers).
