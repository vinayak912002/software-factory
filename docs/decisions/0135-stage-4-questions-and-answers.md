# 0135 · Stage 4 reads its sessions' questions, and its answers reach the story's tasks

- Date: 2026-11-30
- Status: Accepted. The owner said to fix both gaps before run 9 ("go ahead" on Claude's recommendation). Claude chose the details (flag if wrong).
- Task: E4-S4-T2 follow-up (run 8's known gaps: #27, #34, #38, #52; #40)
- Brief sections: 7.6, 7.10

## The gaps

1. **Questions were never read.** The stage-4 test writer and test reviewer can call `raise_question`. Their file lands in `rpi/<story>/<story>/questions/`, because both sessions run with the story key as their task ID. Only the RPI chain imported question files, so stage 4 went on as if nothing had been asked. In run 8 the reviewer's question counted as a plain rejection, and the rewrite limit then escalated with a generic question (#27, #34, #38, #52).
2. **Stage-4 answers did not reach the tasks.** `answer_story_tests` resolved the row and wrote `answer-<n>.json`, but wrote no `decisions` row. The RPI bundles read the story's decisions from that table, so a task later asked the same question again (#40 repeated #38).

## The fix

- **Same check as RPI.** After each writer round and each reviewer session, `test_reviewer.question_stop` runs `from_questions` on the story's questions folder (`story_questions_dir`). The answered set is the story's owner answers, set-aside ones included. The oldest unanswered question stops the chain with its own stop code. An invalid file, such as one citing an unknown ID, is `STUCK-SAFETY`.
- **Saved once.** The outcome is saved as `tests/<story>/write-<n>.questions.json` or `review-<n>.questions.json`. A replayed session therefore stops where it did, even after the question was answered (as decision 0112 does for RPI). The answer is then used at that point, in order (decision 0103).
- **Which stop wins.** A question beats the session's other outcomes, including a reviewer's approval, unless the other stop is `STUCK-SAFETY`.
- **What the answer does.** This is the existing 0103 path:
  - a writer's question gets a new writer round, with the answer as its finding (`cites: owner-answer`);
  - a reviewer's question gets fresh reviewer tries on the same tests.
  - Both bundles' `owner_answers` entries now also carry the `question`.
- **The escalation.** The escalation ID is the question file's ID (`EscalationRequest.question_id` is set). The issue therefore asks the agent's question with its options and cited IDs (`IssueSpec.from_escalation`). The reason reads `test writer round <n> raised a question: …` or `test reviewer session <n> raised a question: …`. `_record_story_escalation` keeps the question's `ids` and `options` on the row. Stage 4 does not import the file as a row first, because the row would then exist before the story was marked `escalated`.
- **Answers are decisions.** `answer_story_tests(..., worktree=)` now records through `resume.record_answer`:
  - `docs/decisions/<escalation-id>.md` is committed alone in the story worktree. Traceability accepts this keyless commit (decision 0118).
  - One `decisions` row is written, and the escalation is resolved.
  - The story row still goes back to `ready`, not `in_progress`.
  - `story_decisions` already reads story-level rows, so the story's task bundles get the answer.
  - This applies to every stage-4 answer, not only to answers to questions.

## Not changed

- Answers given in run 8 have no `decisions` row. Run 9 is fresh.
- The FT-01 harness re-creates the issue of a stage-4 escalation from an earlier process with `question_id=None`, so such an issue asks the default question. Today this only happens when a process stops between the escalation and its issue.

## Checks

Four new tests in `tests/unit/test_review_tests_node.py`:
- a writer's question escalates with its ID, code, IDs, and options;
- the answer becomes a story decision, committed in the worktree, and a rewrite finding, with the replay still stopping at the question;
- a reviewer's question stops even an approval, and its answer gets a fresh reviewer;
- an unknown cited ID is `STUCK-SAFETY`.

One assertion was updated: the bundle's `owner_answers` now carry `question`.
