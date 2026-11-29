# 0128 · The test reviewer's bundle holds only the story's own test files

- Date: 2026-11-29
- Status: Accepted. The owner OK'd the fix, the restart, and the #49 answer. Claude chose the details (flag if wrong).
- Task: E4-S4-T2
- Brief sections: 7.6, 7.15
- Changes:
  - `agents/test_reviewer.py` (`review_bundle`: `tests` = the story's own test files, `other_test_files` = the rest by path; `story_test_files`);
  - `agents/prompts/test_reviewer.md` (`other_test_files`, read with `read_file` only when needed);
  - tests: `test_review_tests_node.py` (+1).

## Context

In FT-01 run 8 (`698bb84e-…`), TLDR-14's test reviewer stopped at the context limit three times in a row: 55 917, 49 623, and 50 218 prompt tokens, against a limit of 45 000 (0.5 of a 90 000-token window). Each stop was an invalid verdict, so stage 4 escalated `STUCK-RETRY-LIMIT` (#49).

- **What the bundle held.** `review_bundle` put the full text of every test file in the worktree into `tests`: 29 files, 64.5 KB of the bundle's 74 KB.
- **Most of it was not TLDR-14's.** Only 4 files were its own. The rest were the locked tests of the five stories merged before it.
- **It would only get worse.** The bundle grows with every merged story, so every later story's review would hit the same limit.
- **Why no continuation helped.** The reviewer has no continuation path (decision 0121's scope), so each context stop counted as a try.

## Decision

- **`tests`** holds the full text of the story's own test files. These are the test-path files that differ from the merge base with `app_default_branch`, whether committed on the branch or not, untracked files included.
- **`other_test_files`** lists the rest by path. The prompt says to read one with `read_file` only when a story test uses it (a shared helper such as `tests/common/mod.rs`) or a required tag may already be there.
- **With no merge base** (a worktree without that branch), every test file is in `tests`, as before.
- **Unchanged:** the review checks themselves. A finding may still cite any test file of the worktree.
- **Run 8:**
  - the process was stopped while it waited on #49 (between sessions, see 0127's note);
  - #49 is answered "factory fix 0128: review TLDR-14's tests again as they are";
  - that is a reviewer-side stop, so the answer gives the reviewer fresh tries (decision 0103) with the smaller bundle.
