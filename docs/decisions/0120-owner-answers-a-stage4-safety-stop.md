# 0120 · The owner's answer lets a stage-4 STUCK-SAFETY stop go on

- Date: 2026-11-28
- Status: Accepted (owner chose option 1). Replaces decision 0103's "`SAFETY` is never answered away" for answers a person gives on the issue.
- Task: E4-S4-T2
- Brief sections: 7.10
- Changes:
  - `agents/test_reviewer.py` (`run_story_tests`: an unused owner answer acts at a `STUCK-SAFETY` escalation point too);
  - tests: `test_review_tests_node.py` (+1).

## Context

In FT-01 run 8 (`698bb84e-…`), TLDR-6's tests were reopened (#25, decision 0105). Writer round 5 fixed them and they were committed (`a964ce2`).
- One of the writer's shell commands was refused by the secrets guard, because the guard could not read its quoting (`unreadable-command`). Stage 4 escalated `STUCK-SAFETY` (#26, `6f174be6-…`).
- The owner answered on the issue: a harmless command, keep the tests. The harness recorded the answer (`answer-1.json`) and resumed stage 4.
- The walk skipped answers at a SAFETY stop (decision 0103). It reached the same point, escalated again under the same ID (whose row was already resolved, so no new issue was opened), and the run stopped with TLDR-6 `escalated` and nothing open.
- At task level, `resume_task` already resumes a SAFETY escalation once the owner answers it. Stage 4 was the only place where an answered SAFETY stop could not go on.

## Decision (owner)

- At a stage-4 escalation point, an unused owner answer acts on a `STUCK-SAFETY` stop as it does on any other: a fresh review for tests a guard-stopped writer committed (decision 0107) or a reviewer-side stop, otherwise a writer round with the answer as its finding.
- The factory still never clears a SAFETY stop by itself. Only `answer_story_tests` writes an answer, and only for the owner's answer on the issue. A rerun with no answer stops at the same point, and the test checks this.
- Run 8 resumes with the answer already recorded: TLDR-6's committed round-5 tests get a fresh review, then a re-lock, and TLDR-7 starts again at research.
