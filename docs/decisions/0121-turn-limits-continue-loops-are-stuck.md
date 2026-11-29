# 0121 · A turn-limit stop is continued; only a loop is stuck

- Date: 2026-11-29
- Status: Accepted. The owner set the rule: a session that reaches a limit is continued, not failed, and only a session stuck in a loop is stuck. The owner chose: `max_turns` continues with no cap, and a loop gets one fresh retry, then escalates. Claude chose the details and the scope (flag if wrong).
- Task: E4-S4-T2
- Brief sections: 7.10, 7.15
- Changes:
  - `agents/runner.py` (`STOP_LOOP`, `CONTINUE_STOP_REASONS`, `LOOP_RETRIES` = 1, `continues`, `looped`);
  - `agents/openhands_runner.py`:
    - `map_status`: SDK `stuck` → `stopped`, no longer `failed`;
    - `ExecutionOutcome.looped`; `stop_reason` → `loop`;
    - `hit_turn_limit`: a `MaxIterationsReached` session writes its summary too;
    - `SessionResult.context_summary` is kept for both continue reasons;
    - `CONTEXT_SUMMARY_REQUEST` names both limits;
  - `rpi/nodes.py`:
    - a `max_turns` stop goes to `context_restart`, the same path as a context stop (record + summary in `previous_session`, `context_restarts` counted, `step_tries` not);
    - a `loop` stop goes to `loop_retry` (state `loop_retries`, `NotRequired` so run 8's checkpoints still validate; reset by `STEP_SUCCEEDED`; event `loop_retry`; the 2nd loop in a step → `STUCK-LIMIT` `limit: loop`);
  - `agents/test_reviewer.py` (`writer_stop_reason`; `context_stopped` covers `max_turns`; `writer_looped`; `run_story_tests` gives a looping writer one fresh round with the same findings, then `STUCK-LIMIT` `limit: loop`; counter reset by an owner answer or a reopen);
  - `docs/user-manual.md` (§8.2, stop-code table);
  - tests: `test_session_limits.py` (new, 11), `test_review_tests_node.py` (+3), `test_openhands_runner.py` (1 changed).

## Context

The owner asked how retries are counted.
- A context stop was already continued with no failure counted (decisions 0039, 0100, 0110).
- A session that used up its tier's `max_turns` ended `stopped`, which was counted as a failed try: one of `attempts_per_check` in the RPI chain, and a rejection in stage 4, where `MAX_REWRITES` = 1. The fresh session started with no summary.
- The SDK's stuck detector (on by default: the same action and observation 4 times, repeated errors, a monologue, an alternating pattern) ended a session `failed`, the same as any error.

No session in runs 6–8 hit `max_turns`; all 36 limit stops were context stops. So this changes nothing that run 8 has saved, and its replay takes the same path.

## Decision

- **Owner's rule:** a session that runs out of room is continued, and only a session stuck in a loop is stuck.
- **`max_turns` is handled like the context limit.** The session writes its own summary, and a fresh session of the same step continues from its record and the summary. It is not a failure, and `context_restarts` caps it (`null` = no cap). The task budget, story clock, and stall watchdog still bound it.
- **A loop** gets one fresh session that starts clean, with no `previous_session`. A second loop in the same step escalates `STUCK-LIMIT` with `limit: loop`.
- **Unchanged:**
  - `max_budget` is still a counted try. The session's cap is the run's remaining budget.
  - A `timeout` is still `STUCK-LIMIT`.
  - Reviewer and critic verdicts and repeated test-failure fingerprints count as before. They judge the work, not the session.
- **Scope (Claude's; flag if wrong):** the RPI steps and the stage-4 test writer, which already have the continuation path. The stage-4 test reviewer, code reviewer, fixer, holdout writer, release summarizer, and diagnosis still count a stopped session (`max_turns` or `loop`) as a failed try, up to `attempts_per_check`. Their bundles have no `previous_session` to continue from.
- **The builder and verifier images must be rebuilt** for the container side to report `loop` and to write a turn-limit summary. Until then a container session's loop arrives as `failed`, and a turn-limit stop is continued without a summary.
- **Rebuild only while no factory process is running.** `ExecutionOutcome` forbids unknown fields. A host process started before this change would refuse a new container's `looped` field, and the session would fail. The order is: stop the run, rebuild, then start the run again with `FACTORY_FT01_RUN_ID`.
