# 0124 · A writer round that answers the owner and keeps the tests goes to review

- Date: 2026-11-29
- Status: Accepted. The owner chose the code fix. Claude chose the details (flag if wrong).
- Task: E4-S4-T2
- Brief sections: 7.6, 7.10
- Changes:
  - `agents/test_writer.py` (`NO_CHANGE_PROBLEM`, `read_superseded_answers`);
  - `agents/test_reviewer.py`:
    - `run_story_tests`: a kept-tests round → fresh review of the last committed round; event `tests_unchanged`;
    - the escalation ID counts answers under `superseded/` too;
  - tests: `test_review_tests_node.py` (+3).

## Context

In FT-01 run 8 (`698bb84e-…`), TLDR-9's reviewer wanted AC-039/AC-040 tests over real TLS. The test setup has no HTTPS test server.
- **#34:** the owner accepted the gap. The answer Claude wrote also asked the writer to remove a doc-comment claim, but round 2 had already removed it.
- **Rounds 4 and 5:** each correctly kept round 2's committed tests and ended `done`. The code check refused both (`the session changed no test file`). Each counted as a rejection, which gave `STUCK-RETRY-LIMIT` (#35).
- **Nothing in stage 4 covered this.** Decision 0115 handles a no-change implementer, but stage 4 had no equivalent.

## Decision

- **A kept-tests round goes to review.** This applies to a writer round that:
  - answers an owner answer (its findings are the answer, `cites: owner-answer`);
  - ends `done`;
  - has no problem other than `the session changed no test file`;
  - and follows an earlier round of the story that committed tests.

  The newest committed round's tests then get a fresh review, as if that round were the current one. The round does not count as a rejection, and the event is `tests_unchanged`.
- **Scope (Claude's; flag if wrong):** the fix applies only after an owner answer. A no-change round after a reviewer rejection is still a rejection: re-reviewing tests the reviewer just rejected would only repeat the verdict.
- **Escalation IDs:** a story's stage-4 escalation ID now counts the owner answers set aside under `tests/<story>/superseded/` (decision 0108). A new escalation never takes the ID of one already answered. Under decision 0120, a reused ID made the walk stop with nothing open.
- **Run 8 repair:**
  - the process was stopped while it waited on #35;
  - the owner's answer was posted on #35 and recorded with `answer_story_tests` (row resolved, TLDR-9 `ready`);
  - `write-5`/`result-5` and the new `answer-3` were moved to `tests/TLDR-9/superseded/`. On the replay, round 4 now goes to review, so neither round 5 nor #35's stop is reached, and an unused answer would otherwise act on a later stop;
  - the run is then resumed with the same run ID.
