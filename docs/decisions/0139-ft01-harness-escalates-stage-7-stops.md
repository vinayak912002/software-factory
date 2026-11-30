# 0139 · The FT-01 harness escalates stage-7 stops instead of ending

- Date: 2026-11-30
- Status: Accepted. Item 3 of the order agreed with the owner on 2026-11-30 ("the harness should escalate, not crash, on staging and holdout failures"). The mechanics are Claude's (flag if wrong).
- Task: E4-S4-T2 (follow-up: "fix what the run finds")
- Brief sections: 7.10, 7.14
- Changes:
  - `release/verifier.py`: `retry_holdout_writer`, `read_writer_retries`; `run_holdout_writer` counts tries only after the newest retry;
  - `tests/fault_injection/test_ft01_input_pack.py`: `Stage7Error`, `open_stage7_escalation`, `record_stage7_answer`, `stage7_escalation_id`; `InputPackFactory.staging` loops over `stage7` and `answer_stage7`;
  - tests: `test_holdout_writer.py` (+4), new `tests/fault_injection/test_stage7_escalation.py` (2).

## Context

Stage 7 has no graph node yet. The FT-01 input-pack harness runs it test-side (decision 0092). Three of its steps ended the process, which run 8 hit twice (0130, 0131):

- `assert deployed.passed` on a failed or `unavailable` staging deploy, and a raised `StagingError` / `StagingUnavailableError` (the digest command failing, a missing `staging.env` name);
- `assert written.status == "ok"` on a holdout writer that is `failed` (`STUCK-RETRY-LIMIT`) or `stopped` (a guard's stop);
- a raised `ScenarioUnavailableError` from `verify_hidden_scenarios`.

Run 8 was repaired by hand each time. The owner's goal is a run that reaches the end with every escalation answered by a person (decision 0117), so these steps must escalate.

## Decision

- **One stop type.** Each of the three cases raises `Stage7Error(step, code, reason, details)`. Steps are `staging`, `holdout_tests`, and `hidden_scenarios`. The codes are:
  - a staging error: the error's own `stop_code` (`STUCK-PERMISSION`);
  - a failed deploy step or health check: `STUCK-PERMISSION`;
  - the holdout writer: its `StopSignal`'s code;
  - an unavailable scenario run: `STUCK-PERMISSION`.
  
  Any other exception is a bug and still ends the process.
- **A run-level escalation.** `open_stage7_escalation` writes one `escalations` row with no story and no task (kind `escalation`). Its ID is `stage7_escalation_id(run, n)`, a UUID5 under the key `STAGE-7`, where `n` is the run's first stage-7 number not yet resolved. A restarted process that stops again reuses the open row and its issue. The issue's story is `STAGE-7`, its blocked work is `release gate`, and its diagnosis is a labelled "not available" (as for stage 4). It sends no notification, as the harness's stage-4 issues send none.
- **Answer format: none new.** It is the escalation form, `Answer: <text>`, from the owner, on a closed issue. The answer means "I fixed the cause; run stage 7 again". To end the run instead, stop the process.
- **Recording.** `record_stage7_answer` resolves the row and adds one `decisions` row (`doc_path` null). No decision file is written, because there is no story worktree, and an infrastructure answer does not belong in the app's history (flag if wrong). It is repeat-safe.
- **The holdout writer starts again.** `run_holdout_writer` returns a saved `result.json` as it is, so a retry would only repeat the failure. `retry_holdout_writer(config, run, answer=, author=)` does three things:
  - it moves the result to `writer/result-<k>.superseded.json`;
  - it writes `writer/retry-<k>.json` `{retry, after_session, answer, author}`;
  - after that, `run_holdout_writer` counts tries only from the sessions after `after_session`.
  
  Session numbers go on from the old ones, so every cost row stays its own. The first new session starts with an empty tests folder. Its `revision.problems` are the last session's problems plus "The owner's answer to the escalation: <text>". The retry is repeat-safe: an interrupted retry is finished, and an `ok` result is refused.
- **Staging and the scenario run** need no reset. A failed deploy writes a new `deploy-<n>.json` and sets no `current.json`. An unavailable scenario run saves no report.
- **FT-01's strict check is unchanged.** A stage-7 escalation is a row besides the release round, so the final assertion still fails by design, as for any escalation (decision 0096). The run reaches the gate first.

## Consequences

- When stage 7 fails, the run waits for an answer on the issue instead of ending, and continues in the same process.
- The real stage-7 node (later in E4) can reuse `retry_holdout_writer` for the writer's escalation answer.
