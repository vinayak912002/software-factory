# 0119 · A story starts only after the stories it waits on are merged

- Date: 2026-11-28
- Status: Accepted. The fix is Claude's (a routing bug; flag if wrong). The owner OK'd the run 8 repair.
- Task: E4-S4-T2
- Brief sections: 7.1
- Changes:
  - `graph/story_order.py` (`story_ready`: a blocking task counts only when it is `done` and its story is `done`);
  - tests: `test_graph_state.py` (+1).

## Context

In FT-01 run 8 (`698bb84e-…`), TLDR-2's merge gate escalated (#21, decision 0118).
- TLDR-2's tasks, TLDR-3 and TLDR-4, were already `done`. The story itself was `escalated`.
- `story_ready` (decision 0093) counted a blocking task as merged once the task was `done`. So TLDR-6, whose tasks wait on TLDR-3 and TLDR-4, counted as ready.
- When the process was restarted to take #21's answer, stage 4 ran on TLDR-6 first (20:46 local time). TLDR-6's worktree branched from a `main` that held only the plan commit. Its tests were written, reviewed, and locked there.
- TLDR-2 then merged (20:56, PR #20). TLDR-7's planner found no `Cargo.toml` or `src/` in the worktree and escalated `STUCK-CONFLICT` (#23, `2b345a43-…`).

## Decision

- **Fix.** A blocking task outside the story counts only when it is `done` and its own story is `done`, which means merged into the default branch. A story whose tasks are done but whose merge is waiting for the owner keeps its dependents waiting.
- **Run 8 repair (owner OK'd):**
  - `main` was merged into `story/TLDR-6-…` as `ca15efa` (`TLDR-6: merge main with story TLDR-2 (decision 0119)`, author Software Factory). There was no history rewrite. The subject starts with the story's key, so the merge gate's traceability check links it.
  - TLDR-6's test lock moved to `tests/TLDR-6/superseded/lock.json` (at `c9c4c1e`). A new lock was written by `lock_story_tests` at `ca15efa`. It holds TLDR-6's five test files with the same hashes, plus TLDR-2's three test files. The old lock would have stopped on "was added".
  - TLDR-7's research and plan sessions stay as they are. #23 is answered so that the planner plans against the worktree as it now is.
