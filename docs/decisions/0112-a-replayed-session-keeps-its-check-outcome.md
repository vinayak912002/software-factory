# 0112 · A replayed RPI session keeps its after-session check outcome

- Date: 2026-11-28
- Status: Accepted. The owner approved the run 6 repair below. Claude chose the design; flag if wrong.
- Task: E4-S4-T2
- Brief sections: 7.8, 7.10
- Changes:
  - `rpi/nodes.py` (`session_checks`, `signal_to_json`, `signal_from_json`; `checked` reads or saves `<step>-<n>.checks.json`);
  - `tests/unit/test_rpi_chain.py` (+2).

  No change to the pack or the brief.

## Context

The RPI chain reuses a saved session file (`<step>-<n>.json`) on a rerun, so a replay of the chain costs no model call. The checks after a session (`after_session`) were run again on every replay:
- the write check, guard blocks, and timeouts come from the saved result, so they give the same answer;
- `from_questions` does not. It stops only on a question **with no answer yet**. Once the owner answers, a replayed session that raised the question passes straight through.

FT-01 run `b19a1ff6-…` hit this on resume after #14:
- The harness replays the chain from its saved sessions and resumes each answered escalation it meets.
- The replay of `implement-1` (which had raised #14's question) did not stop. The chain went on to commit that session (`bb8586b`) and run its tests.
- It then rebuilt the session's handoff record with a commit and five failing tests. The record saved at the stop had neither, so `save_record` raised `RecordConflictError` for `…/TLDR-7/implementer/1`.
- The answer to #14 was meant for a new implementation session (`implement-2`), not for the old session's code.
- The same flaw had let the replay pass `research-1` and `plan-1`. Both had raised questions answered earlier (`d49cbe8e`, and `2d023af7`, the reopen of the locked tests), so the replay's step order no longer matched the first run's.

## Decision

- The first time a session's after-session checks run, `checked` saves their outcome to `rpi_dir/<step>-<n>.checks.json`: `{step, session, signal}`, where `signal` is `null` or the stop signal (`code`, bare `reason`, `detector`, `details`, `question_id`).
- When the file exists, the saved outcome is used and the checks are not run again. That also skips the question import, which already ran.
  - A replayed session therefore stops where it first stopped, with the same escalation ID.
  - The resume then goes on to session `n+1`, as the first run's resume did.
- A session saved before this file existed is checked again, as before.
- Stage 4 and stage 6 are not changed. Their answers come from answer files, not from `from_questions` on a shared folder.

## Run 6 repair (owner OK'd)

- **TLDR-6 worktree:** `git reset --mixed ad7baaf`.
  - This drops `bb8586b`, the replay's commit of session 1's code.
  - The files are kept uncommitted, as they were after the 15:14 stop.
  - The replay's `commit_task` had soft-reset the two decision-record commits for `97eb41f7` and `2979f0aa` into that commit. Each was committed again alone (`f4baa3c`, `1c228be`).
- **Moved aside:** `rpi/TLDR-6/TLDR-7/commit-1.json` and `tests-attempt-1.json` are now in `rpi/TLDR-6/TLDR-7/superseded/`.
- **Database:** `tasks.commit_sha` for TLDR-7 was set back to `NULL`. The replay had set it to `bb8586b`. It wrote no `attempts` rows, because the record failed first.
- **Saved check files.** Each saved outcome must match the path that produced the later session files, not the path the first run should have taken.
  - `research-1` stops on its question (`d49cbe8e`). Either way the next session is `research-2`.
  - `implement-1` stops on its question (`2979f0aa`).
  - `plan-1` passes (`signal: null`).
    - Today's critique and implement sessions were made by an earlier replay that passed `plan-1`'s answered reopen question (`2d023af7`) straight to `critique-1`.
    - The first attempt at this repair saved that stop. The replay then took the reopen path back to `research` and started a new `research-7`. Claude stopped the run there (0.014 USD, plus one killed session the proxy billed).
    - `research-7.json` and its checks file were moved to `rpi/TLDR-6/TLDR-7/superseded/`. Its record and cost rows stay. If the chain later reaches research session 7 again, `save_record` refuses it loudly, rather than reusing a stale session.
- **Decision 0110 verified.** `research-7` was the first real context stop since 0110's last fixes. It stopped at 45 272 of 90 000 tokens and saved a 2 398-character `context_summary`.
