# 0107 · An answer to a guard-stopped writer whose tests were committed sends them to review

- Date: 2026-11-28
- Status: Accepted. The owner approved the routing. Claude chose the details below; flag if wrong.
- Task: E4-S4-T2
- Brief sections: 7.6, 7.10
- Changes:
  - `agents/test_reviewer.py` (`run_story_tests`: `committed_guard_stop`);
  - `tests/unit/test_review_tests_node.py` (+1).

  No change to the pack or the brief.

## Context

In FT-01 run `b19a1ff6-…`, TLDR-6's reopened writer round 4 committed correct tests (`3ba26f6`). One of its commands was falsely blocked by the edit guard (decision 0106), so stage 4 escalated `STUCK-POLICY` as issue #8. The owner answered "continue with it unchanged".

Decision 0103 sends an answer to a writer-side stop to a new writer round, with the answer as its finding. That writer correctly changed nothing. The code check rejects a round with no changed test file. Two such rounds escalated `STUCK-RETRY-LIMIT` as issue #9 (`89542148-…`), for about 0.013 USD.

## Decision

- When a writer round's own guard block stopped stage 4, and that round still has status `written` with a commit, an owner answer gives the committed tests a fresh review. This is the same review-only path a reviewer-side stop already gets.
- The reviewer reads the answer in `owner_answers`. If it rejects the tests, a writer round follows with its findings, as usual.
- An answer to any other writer-side stop (failed code check, rejection limit, context limit) still starts a writer round with the answer as its finding.
- `STUCK-SAFETY` is never answered this way (unchanged).

## Run 6

The rerun replays to the #8 escalation point. The #8 answer then takes the new path: a fresh review of `3ba26f6`, the re-lock, and TLDR-7 resuming at research. The #9 answer is recorded and its row resolved. The replay never reaches #9's escalation again, so that answer stays unused.
