# 0048 · OpenHands context usage, the context stop, and fresh-session restarts

- Date: 2026-11-16
- Status: Accepted. The SDK facts were confirmed in the installed source and by offline probes (rule 1.4). The design choices marked **(flag if wrong)** are mine, made inside the task.
- Brief sections: 7.5, 7.8, 7.10, 7.16
- Task: E2-S2-T3
- Builds on: decisions 0026 (OpenHands SDK API), 0039 (the owner's context-limit rules), 0041 (handoff records in the chain), 0045 (limits), 0047 (stall watchdog)

## Confirmed in `openhands-sdk` 1.62.0

Every item was read in `.venv/Lib/site-packages/openhands/sdk/` and, where marked, checked by running a real `LocalConversation` offline. The probe scripts were scratchpad files; the same checks are now tests in `tests/unit/test_context_limit.py`.

| Question (plan subtask) | Answer | Where |
|---|---|---|
| Prompt size after each step | Each model call appends a `TokenUsage` to `LLM.metrics.token_usages`. It has `prompt_tokens`, `completion_tokens`, `cache_read_tokens`, `cache_write_tokens`, and `context_window`. The usage is recorded before the step's events are emitted, so a callback on the step's `ActionEvent` already sees it (probe) | `llm/utils/metrics.py` `TokenUsage`, `add_token_usage`; `llm/utils/telemetry.py` |
| Is `prompt_tokens` the whole prompt? | Yes. LiteLLM's Anthropic mapping adds `cache_creation_input_tokens` and `cache_read_input_tokens` to `prompt_tokens`, so a cached prompt still counts in full. Through the proxy the client gets that number as is | `litellm/llms/anthropic/chat/transformation.py` `calculate_usage` |
| Where the window size comes from | `TokenUsage.context_window` = `LLM.effective_max_input_tokens`, sent with every call. That is `LLM.max_input_tokens` if set (we don't set it), otherwise the model info. For a `litellm_proxy/` model the model info comes from the proxy's `GET /v1/model/info` (`model_info.max_input_tokens`), falling back to LiteLLM's local model map. **The SDK gives it, so the owner did not need to be asked.** Local map (LiteLLM 1.105.7): 1,000,000 input tokens for `claude-opus-5-5`, `claude-sonnet-5-5`, `claude-haiku-5-5`, and `anthropic/claude-haiku-5-5` (the proxy's real model, decision 0019) | `llm/llm.py` `_init_model_info_and_caps`, `effective_max_input_tokens`; `llm/utils/model_info.py`; probe |
| Stopping a running conversation from a callback | `Conversation(callbacks=[f])` calls `f(event)` on every event, in the run thread. `LocalConversation.pause()` may be called there: the state lock is a re-entrant `FIFOLock`. It sets `PAUSED` and the run loop stops before the next step. The step's tool calls finish first, and no further model call is made (probe: 3 calls, then `PauseEvent`, the third tool's `ObservationEvent`, status `paused`) | `conversation/impl/local_conversation.py` `pause`, `_run`; `conversation/fifo_lock.py`; probe |
| Pause on the call that calls `finish` | The step finishes the conversation, and the status is `finished`, not `paused` (probe) | probe |
| Pause on the step that hits `max_iteration_per_run` | The run ends `error` with `ConversationErrorEvent(code="MaxIterationsReached")` after the pause (probe) | probe |
| Condenser on by default? | No. `Agent.condenser` defaults to `None`, and nothing adds one. Without a condenser the history is sent whole, so the context is never cut silently | `agent/base.py` `condenser`; `agent/agent.py` |
| A quirk for tests | `Agent.get_all_llms()` yields only objects whose type is exactly `LLM`, so a `TestLLM` subclass is never registered in `conversation_stats`. A real `LLM` is. `ContextGuard` reads `conversation.agent.llm.metrics`, which works for both | `agent/base.py` `get_all_llms`; probe |

## Design

1. **`ContextGuard`** (`openhands_runner.py`) is a conversation callback. When a new call's usage appears, it checks `prompt_tokens >= ceil(context_fraction × context_window)`, the same "fires at its value" rule as the other limits (decision 0045). If the check passes, it calls `pause()` once. It keeps the last call's tokens and window, frozen at the call that fired. `run_agent` adds it to every conversation. `ExecutionRequest.context_fraction` carries `limits.context_fraction`.
2. **Outcome.** A paused session is `stopped` with `context_limited`, and `stop_reason` is `context_limit`. A session that finished on the same step is `done`, because its output is complete. **(flag if wrong)** When the pause and the turn limit fall on the same step, the context stop wins: it fired first, and a fresh session is what a large prompt needs. `ExecutionOutcome` and `SessionResult` gain `context_tokens` and `context_window`.
3. **Events.** The runner writes `context_limit` with `session`, `role`, `task`, `prompt_tokens`, `context_window`, `context_fraction`, and `limit_tokens`. **(flag if wrong)** A session that made model calls while the window was unknown (`0` from the SDK, or not reported by the executor) is not stopped. The runner writes `context_window_unknown` instead, and the turn and budget limits still apply. Stopping such a session would fail every session whenever the proxy's model info is missing.
4. **No condenser.** `run_agent` refuses an agent that has one, so a later change cannot turn silent cutting back on.
5. **Chain** (`rpi/nodes.py`). In `checked()`, after the question, guard, and timeout checks, a `context_limit` stop goes to `context_restart` instead of `retry`:
   - The session's handoff record is sent as usual. Research, plan, and critique records are sent right after the session. An implementer's record is sent because no test run follows it. The record is `stopped`, with `filesChanged` from the git diff.
   - The worktree is not touched.
   - `previous_session` in the state names the session file. The next bundle of the same step gets that session's record (rebuilt from the file, as `record()` does) as `previous_session`. That is the only key added: the same bundle plus `previous_session`.
   - `context_restarts` counts up. `step_tries` is not changed.
   - Restart number `context_restarts + 1` (here, the third context stop of one step) escalates with `STUCK-LIMIT`, detector `check`. The details are `limit: context_restarts`, the cap, and the token counts. A `context_restart` event with the same counts is written for each restart.
6. **Counting.** **(flag if wrong)** "Per step" means per run of a step. `context_restarts` and `previous_session` are reset when the step succeeds, together with `step_tries` (`STEP_SUCCEEDED`). So an implement step run again by the retry ladder starts from 0. A failed try does not reset the count, but it does clear `previous_session`. The session after a failure gets no record, as with any retry, because the failed session is the latest one. The ended session's edits are still in the worktree.
7. **Rerun safety** comes from the existing session files. A rerun of the node that saw the stop reuses `<step>-<n>.json` and returns the same update. The next session is `n + 1`, so no finished session is run again.
8. **Fake runner.** `FakeCall.bundle` keeps a copy of the bundle as it was when the session started, because the next session of the step writes over the bundle file. Scripts set `stop_reason="context_limit"` and the token counts on a `SessionResult`.
9. **Config.** `limits.context_fraction` (0 < x ≤ 1, default 0.5) and `limits.context_restarts` (≥ 0, default 2) are factory settings. The readiness check does not compare them with the pack's autonomy policy, which does not name them.

## Notes

- With a 1,000,000-token window and the default 0.5, a session ends at 500,000 prompt tokens. That is far above what a one-task bundle needs, so in practice the limit stays a backstop. If the owner wants "small context" to mean something tighter, lower `context_fraction`.
- Decision 0047, item 4 (live session activity for the watchdog): the same `callbacks` hook sees every event inside the session, so it is the natural live activity source. It runs where the conversation runs, which is inside the builder container. Carrying it to the host watchdog waits for `BuilderContainerExecutor` (still a stub). Until then the 0047 rule stands: a session longer than `stall_minutes` counts as a stall.
- Not confirmed offline: the exact `max_input_tokens` the running proxy (1.108.8) reports for `anthropic/claude-haiku-5-5`. Check `GET /v1/model/info` on the first live session. A `context_window_unknown` event would show if it is missing.
