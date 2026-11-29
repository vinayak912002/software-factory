# 0131 · The holdout writer continues after running out of room

- Date: 2026-11-29
- Status: Accepted. It applies the owner's rule from decision 0121 to the holdout writer, which 0121's scope left out (Claude's call; flag if wrong).
- Task: E4-S4-T2
- Brief sections: 7.10, 7.14
- Changes:
  - `release/verifier.py`:
    - `run_holdout_writer`: a context or turn-limit stop is continued and is not a try; `restarts` is capped by `limits.context_restarts`, `null` = no cap;
    - `holdout_bundle(previous_session=)`; event `holdout_tests_continued`;
  - `agents/prompts/holdout_test_writer.md` (`previous_session`);
  - tests: `test_holdout_writer.py` (+3, 1 changed).

## Context

In FT-01 run 8 (`698bb84e-…`), staging deployed and the holdout test writer started. The writer reads the API contract (44 KB), the 12 hidden scenarios, and the AC index, then writes the tests in the same session.

- **All three tries ran out of room.** Each stopped at the context limit, at 54 783, 51 338, and about 50 000 prompt tokens against 45 000.
- **Every try started over.** Each one emptied the tests folder and counted as a failed try. After the third, the writer gave up (`failed`), and the FT-01 harness asserted and ended the process.
- **The work was there.** Session 3 had already written 7 test files and its own summary.

## Decision

- **As 0121 decided for the RPI steps and the stage-4 writer:** a holdout session that stops at the context or turn limit is continued.
  - The tests folder is kept.
  - The next bundle carries `previous_session` `{attempt, files, reason, contextSummary}`.
  - It is not one of the `attempts_per_check` tries.
- **The cap.** Continuations in a row are capped by `limits.context_restarts` (`null` = no cap); past the cap, the stop counts as a try.
- **What still counts as a try.** A failed session, a report that fails its check, and a guard block all count, as before, and still empty the folder before the next try.
- **On a rerun,** a saved session marked `continued` is not counted, and the last one's `previous` is carried on.
- **Run 8 repair:**
  - `writer/result.json` (`failed`) was moved to `writer/superseded/result-0131.json`;
  - sessions 1–3 were marked `continued` (copies kept as `superseded/session-<n>.before-0131.json`);
  - session 3 got `previous`, with its 7 files and its summary;
  - the rerun continues from them in session 4.
- **Still open:** the harness does not escalate a failed holdout writer or a failed staging deploy; it ends the process (see 0130).
