# 0142 · Stage 6 reads its sessions' questions and takes the owner's answers

- Date: 2026-12-01
- Status: Accepted. The owner chose to stop run 9 and give stage 6 an answer path ("stop, fix stage 6, resume"). The mechanics below are Claude's (flag if wrong).
- Task: E4-S4-T2 (follow-up: "fix what the run finds")
- Brief sections: 7.6, 7.10
- Changes:
  - `src/factory/agents/code_reviewer.py`:
    - `stop_json`, and `escalation_for` uses a question's own ID;
    - `important` and `route_findings` leave out dismissed findings;
    - `DISMISS_PREFIX`, `dismissed_findings`;
    - `code_answer_path`, `read_code_answers`, `code_owner_answers`;
    - `code_question_stop`, `code_escalation_ids`, `answer_code_review`, `CodeAnswerError`;
    - the reviewer's bundle carries `owner_answers`;
  - `src/factory/agents/fixer.py`: the question check after each fix session, `owner_answers` in the bundle, the question's ID on escalation, `fix_round_numbers`;
  - `src/factory/agents/test_reviewer.py`: `question_stop(..., check_path=, answered=)`, `story_answered`, `question_wins`;
  - prompts `code_reviewer.md` and `fix.md`: `owner_answers`;
  - `tests/fault_injection/test_ft01_input_pack.py`: a stage-6 escalation goes to `answer_code_review`;
  - tests: new `tests/unit/test_code_answers.py` (10).

## Context

Run 9 (#81, TLDR-11): the code reviewer's only important finding, R1-F1, said `--platform` is not checked against `VALID_PLATFORMS`. That is false: clap's `PossibleValuesParser` already restricts it.

- Each of the three fix sessions declined to make a needless change and raised a question saying so.
- Stage 6 never read those questions (the stage-4 gap that decision 0135 closed), so the round escalated `STUCK-RETRY-LIMIT` with "3 fix session(s) gave no usable fix".
- Stage 6 also had no answer path:
  - a saved escalated fix round is returned as it is, so it escalates again;
  - the harness recorded every story-level answer as a stage-4 one.

## Decision

- **Questions.** After each code-review and fix session, the story's questions folder (stage 4's, `rpi/<story>/<story>/questions/`) is checked once.
  - The check is saved as `review/<story>/<session-file>.questions.json`, so a replay stops at the same point.
  - The oldest unanswered question stops the round with its own code and ID, as at stage 4. It beats every other stop but `STUCK-SAFETY`, and beats a valid review too.
  - Nothing is committed, and a question is not retried.
  - Answers from both stages count.
- **Answers** (`answer_code_review(config, sf, run, story, escalation_id, text, author=, worktree=)`). The answer is recorded the way stage 4 does it:
  - `docs/decisions/<id>.md` is committed alone in the story worktree;
  - one `decisions` row is written, and the escalation is resolved;
  - the story row goes back to `ready`;
  - `review/<story>/answer-<n>.json` is written, with the question.

  The decision commit moves `HEAD`, so the next code review is a new round.
  - **`Answer: dismiss: R1-F1 <reason>`:** the orchestrator writes that new round itself.
    - The round is for the new `HEAD`, with the same findings and the named ones marked `dismissed: <escalation-id>`. With no important finding left it is `clean`, and the story goes to the merge gate.
    - Every named ID must be an open important finding of the latest round, and the decision file must be the only change since the reviewed `HEAD`. Otherwise the answer is refused before anything is recorded.
  - **Any other answer:** the new round is a fresh review session.
- **Bundles.** The reviewer's and the fixer's bundles add the stage-6 answers to `owner_answers`, after stage 4's.
  - The reviewer's prompt says: do not raise a finding again that the owner dismissed or answered.
  - The fixer's prompt says: follow them.
- **Harness.** An open story-level escalation that one of the story's saved review or fix rounds gave (`code_escalation_ids`) is answered through `answer_code_review` (the worktree from `rebuild.story_worktree`), then the run goes on as for stage 4.
- **Answer format (owner's area):** `dismiss:` is a new form inside `Answer: …`. It is documented in the user manual, §9.

## Repair of run 9

- #81 is answered `dismiss: R1-F1 …`, with the owner's OK.
- TLDR-11's three fix-session questions stay in the questions folder. The saved escalated fix round 1 is never rerun, and no stage-6 session of TLDR-11 starts after the clean round, so they are not read again.
