# 0026 · OpenHands SDK 1.62.0 API, agent route, and proxy session keys

- Date: 2026-11-14
- Status: Accepted for the confirmed API (rule 1.4). The route choice and the design choices marked **(flag if wrong)** are mine, made on the evidence below.
- Brief sections: 4, 7.6, 7.7, 7.11, 7.13, 7.16, 7.17
- Task: E1-S2-T2
- Builds on: decisions 0003 (OpenHands), 0007 (LLM proxy), 0017 (LiteLLM proxy API), 0019 (all tiers served by Haiku), 0025 (AgentRunner interface)

## Pinned versions

`openhands-sdk==1.62.0`, `openhands-tools==1.62.0`, `openhands-workspace==1.62.0` (from `uv.lock`); `litellm` 1.105.7 installed with them. Proxy image: LiteLLM 1.108.8 (decision 0017; its `/openapi.json` reports `1.108.8`).

Every item below was read in the installed source under `.venv/Lib/site-packages/openhands/` or checked by running it offline. Nothing was taken from the docs alone.

## Confirmed SDK API

| Need | Confirmed in 1.62.0 | Where |
|---|---|---|
| Start a session | `Conversation(agent=, workspace=<str path>, max_iteration_per_run=, max_budget_per_run=, hook_config=, visualizer=None)` returns a `LocalConversation` when `workspace` is a path. Then `send_message(text)` and `run()`, and finally `close()`. The agent is set up lazily, on the first `run()` | `conversation/conversation.py`, `conversation/impl/local_conversation.py`; probe |
| Anthropic model by ID, through the proxy | `LLM(model="litellm_proxy/<model>", base_url=<proxy>, api_key=<session key>, usage_id=)`. `litellm_proxy/` is how LiteLLM addresses a model served by a LiteLLM proxy. The SDK strips the prefix to detect features, and asks the proxy's `/v1/model/info` for model info. Probe: for all three tier models, the features resolve to Anthropic (adaptive thinking, sampling params unsupported) | `llm/llm.py`, `llm/utils/model_features.py`, `llm/utils/model_info.py`; probe |
| Effort | `LLM.reasoning_effort` (default `"high"`) is sent as `reasoning_effort` when `supports_reasoning_effort`. Probe: true for all three models, and the request options are `{'max_completion_tokens': 128000, 'reasoning_effort': <tier effort>}`, with `temperature`/`top_p`/`top_k` removed. How the proxy maps `reasoning_effort` to Claude's effort parameter is on the proxy side and is **not confirmed offline**; check it on the first live session | `llm/options/chat_options.py`; probe |
| Turn limit | `max_iteration_per_run=N`. When it is hit, status becomes `ERROR` and a `ConversationErrorEvent(code="MaxIterationsReached")` is emitted. `max_budget_per_run` works the same way with `code="MaxBudgetReached"`. Other failures raise `ConversationRunError` after an error event | `local_conversation.py` `run()` and `_budget_exceeded_detail` |
| Structured output | Any tool spec accepts `params={"response_schema": <Pydantic model>}`. We use `Tool(name="FinishTool", params={"response_schema": M})` with `include_default_tools=[]`, so the default unschema'd finish tool is not added. The tool is named `finish`. `tools_map["finish"].parse_last_response(events)` returns a validated `M` or `None`. Bad arguments raise `ValidationError`, which goes back to the model as a tool error. The field names `message`, `kind`, `security_risk`, `structured_output` and `summary` are reserved, so role schemas must not use them | `tool/registry.py`, `tool/tool.py`, `tool/builtins/finish.py`, `agent/base.py`; probe (`structured: {'verdict': 'approve', ...}`; missing field → `ValidationError`) |
| Cost and tokens | `conversation.conversation_stats.get_combined_metrics()` returns a `Metrics` with `accumulated_cost`, `accumulated_token_usage.{prompt_tokens, completion_tokens, cache_read_tokens, cache_write_tokens}`, `token_usages` (one per call) and `costs` (one per priced call). Order of pricing: the proxy's `x-litellm-response-cost` header, then `usage.cost`, then LiteLLM's price map. A call that cannot be priced adds no `costs` entry | `llm/utils/telemetry.py` `_compute_cost`, `llm/utils/metrics.py` |
| Prompt caching | `LLM.caching_prompt` defaults to `True`, and `is_caching_prompt_active()` is `True` for all three tier models (probe) | `model_features.py` `PROMPT_CACHE_MODELS`; probe |
| MCP server | `Agent(mcp_config={"<name>": {"command": ..., "args": [...]}})` or `{"url": ...}`; `filter_tools_regex` narrows the tools | `agent/base.py`, `mcp/config.py` |
| Action checks | **Hooks:** `HookConfig(pre_tool_use=[HookMatcher(matcher=, hooks=[HookDefinition(command=, timeout=)])])`; a command runs with `shell=True`; **only exit code 2 blocks** (`blocked=result.returncode == 2`). **Security analyzer:** `SecurityAnalyzerBase.security_risk(ActionEvent) -> SecurityRisk` with the confirmation policies `AlwaysConfirm`, `NeverConfirm` and `ConfirmRisky`. Hooks run where the conversation runs, and on a `RemoteConversation` they are sent to the server in the creation payload | `hooks/config.py`, `hooks/executor.py`, `security/analyzer.py`, `security/confirmation_policy.py`, `conversation/impl/remote_conversation.py` |
| Docker workspace | `DockerWorkspace(server_image=, volumes=[...], network=, forward_env=[...])` runs `docker run -d --rm -p 127.0.0.1:<port>:8000 [--network N] -v ...`, then talks to the agent server over that published port. `forward_env` copies host environment variables into the container | `openhands/workspace/docker/workspace.py` |

The SDK's `@observe` decorator erases the types of `send_message` and `run` for mypy (`P` is inferred as `Never`), so the runner calls those two through `Any`.

## Route: agents run inside our builder container, not through the SDK's Docker workspace

**Evidence (2026-11-14, this machine):** I ran a container on `builder-net` (`internal: true`) with `-p 127.0.0.1:38999:8000`. `docker port` printed nothing, and `curl http://127.0.0.1:38999/` exited with 7 (connection refused). On an internal-only network, Docker publishes no ports.

The SDK's `DockerWorkspace` reaches its agent server only through a published port. On `builder-net` alone it cannot be reached. To make it work, the builder container would need a non-internal network as well, which gives it general internet egress and breaks §7.17 ("their only other egress is the package registries").

**Choice (flag if wrong):** the builder container runs the agent loop itself. The image has `openhands-sdk` and a small entrypoint that runs `InProcessExecutor` (a `LocalConversation` with `workspace=/workspace`). The orchestrator starts it with `docker run` on `builder-net` only. The container gets exactly the §7.13 mounts (`/workspace` rw, `/pack` ro, `/bundle` ro) and no published port. The LLM `base_url` is `llm_proxy.url_for_containers`, and the session key is passed in as an environment variable. In both routes the agent loop and its key sit in the same container as the agent's terminal, so this route gives up nothing that the Docker workspace would protect. For E1-S5-T1, this means the base image is `python:3.12-slim`, not the agent-server image. `forward_env` is not used, so no host secret can leak through it.

Starting that container is `BuilderContainerExecutor`. It is a `NotImplementedError` stub until the image (E1-S5-T1) and the workspace mounts (E1-S6-T1) exist. How the result gets back to the orchestrator (stdout JSON or a file) is decided there.

## Session keys (§7.17)

- `ProxyAdminClient` (standard-library HTTP, so no new dependency) calls `POST /key/generate` with `key_alias`, `models`, `max_budget`, `duration="<ttl>m"` and `metadata`, `POST /key/delete` with `{"keys": [key]}`, and `GET /key/info?key=<sha256>`. I checked these field shapes against the running proxy's `/openapi.json` (1.108.8): `GenerateKeyRequest`, `GenerateKeyResponse.key` (required), `KeyRequest.keys`, and the `key` query parameter.
- It retries connection errors and 5xx responses 3 times with doubling backoff, then raises `ProxyUnavailableError` (`stop_code = STUCK-PERMISSION`). A 4xx is never retried. There is no direct fallback to the provider.
- **(flag if wrong)** A key allows **only the session's tier model**, which is narrower than "the tier models". A session uses one model, and nothing else, such as a condenser LLM, is configured.
- The spend limit is `min(task remaining, run remaining)` from a `BudgetView` the orchestrator provides. The same number is also passed as the SDK's `max_budget_per_run`, so there are three checks. If it is ≤ 0, `BudgetExhaustedError` (`STUCK-LIMIT`) is raised before any key is issued.
- The key is revoked in a `finally` (`ProxyAdminClient.session_key`) on success, failure, executor exception and timeout. **(flag if wrong)** A failed revoke is logged as a `session_key_revoke_failed` event, not raised, so it never hides the session's own error. The key's `duration` (= `session_key_ttl_minutes`) is the backstop.
- Timeout: the session runs in a worker thread for at most `session_key_ttl_minutes`. On timeout the key is revoked, which cuts off the agent's model calls, a `session_timeout` event is logged, and the result is `stopped`.

## Cost (§7.11, §7.17)

- The cost method is **SDK** when the SDK priced every call (`len(costs) == len(token_usages)`). Otherwise it is **computed** for the whole session as `prompt_tokens × input + completion_tokens × output` at the tier's `price_per_mtok`. The computed number ignores cache discounts.
- I don't set `input_cost_per_token` / `output_cost_per_token` on the `LLM`. If they were set, the SDK would always price calls itself, and a missing price could no longer be detected. This differs from the preliminary plan in 0003.
- Reconciliation: before revoking, the runner reads the key's proxy spend. If the two numbers differ by more than max(1e-6 USD, 1 %), it logs a `cost_mismatch` event with both numbers. `SessionResult.proxy_cost_usd` (new, optional) feeds `costs.proxy_cost_usd`.
- Decision 0019 effect: the SDK prefers the proxy's `x-litellm-response-cost` header, which the proxy prices at the model that actually served the request (Haiku). So SDK cost and proxy spend should agree. A mismatch is expected only on the computed path, which prices by tier. **Not confirmed:** whether LiteLLM writes key spend to its database in batches, so that `/key/info` lags right after a session. Check this on the first live session.
- On timeout the SDK metrics are out of reach, so `cost_usd` is the proxy's spend, recorded as `computed`.

## Other runner rules

- The instruction is `prompts/<role>.md` plus the task ID and the bundle path as the agent sees it. A missing prompt raises `NotImplementedError` before a key is issued, because each role's prompt is added by that role's own task.
- Status: `finished` → `done` (or `failed` if a schema was asked for and no valid output came back). A hit turn or budget limit → `stopped`. `error`/`stuck` → `failed`. Anything else → `stopped`.
- `files_changed`, `checks` and `agent_notes` stay empty here. The orchestrator gets them from the worktree diff, the test runner (E1-S6-T1) and the records layer (E1-S7-T1).
- The runner refuses an executor whose `proxy_base_url` is not `LLM_PROXY_URL` or `llm_proxy.url_for_containers`. The factory never reads `ANTHROPIC_API_KEY`.

## Not built here (stubs or later tasks)

`BuilderContainerExecutor.execute` (E1-S5-T1 and E1-S6-T1), guard hooks (E1-S5-T2; `hook_config` is passed through), the spec MCP server (E1-S3; `mcp_config` is passed through), per-role tools (`InProcessExecutor(tools_for_role=)`), and role prompts.
