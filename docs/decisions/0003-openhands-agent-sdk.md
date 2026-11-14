# 0003 · All agents run on the OpenHands Software Agent SDK

- Date: 2026-11-12
- Status: Accepted (owner); API confirmed for 1.62.0 in decision 0026, which also replaces the Docker-workspace route below with agents running inside our builder container
- Brief sections: 4, 7.6, 7.7, 7.11

## Decision

- Every agent role (test writer, test reviewer, researcher, planner, critic, implementation, code reviewer, fix, diagnosis, retro, holdout test writer) runs on the **OpenHands Software Agent SDK** for Python. `claude-agent-sdk` is removed from the stack.
- Models are Claude models through the SDK (decision 0004).
- The Claude Code hooks in builder containers (§7.7) are rebuilt as guards using the SDK's own action-check mechanisms (security analyzer, confirmation policy, or hooks). The guard list is unchanged, plus a new guard that stops implementation and fix sessions from running the test suite.
- Cost comes from the SDK if it reports it, otherwise from token usage × the tier's configured prices (§7.11).
- Open question Q5 (Claude Agent SDK internals) is superseded.

## Known facts (checked 2026-11-12, not yet confirmed against the pinned version)

- PyPI package `openhands-sdk`; latest release at check time 1.62.0; requires Python ≥ 3.12.
- MIT licensed; source at github.com/OpenHands/software-agent-sdk.
- Docs describe a security analyzer that rates action risk and confirmation policies (`AlwaysConfirm`, `NeverConfirm`, `ConfirmRisky`), lifecycle hooks, and local / Docker / hosted workspaces.

## Preliminary API check (2026-11-12, docs.openhands.dev and `main` branch source — not the pinned version)

| Need | Finding | Source | Confidence |
|---|---|---|---|
| Run a session | `LLM(...)` → `Agent(llm=..., tools=[Tool(name=...)])` → `Conversation(agent=..., workspace=...)`; `conversation.send_message(...)`; `conversation.run()` | guides/hello-world | Documented |
| Model ID | `LLM(model="anthropic/<model-id>", api_key=..., base_url=..., usage_id=...)` (LiteLLM-style provider prefix) | guides/hello-world, api-reference llm | Documented |
| Effort | `LLM.reasoning_effort: Literal['low','medium','high','xhigh','none'] \| None`; sent only if LiteLLM reports the model supports `reasoning_effort`. How LiteLLM maps it to Claude's `output_config.effort` for `claude-*-5-5` is **not confirmed**; fallback is `LLM.litellm_extra_body` | api-reference llm; `llm/options/chat_options.py`; `llm/utils/model_features.py` | Partly; must test |
| Sampling params | Claude 5.5 models reject non-default `temperature`/`top_p`/`top_k`; the SDK strips them only when model features say so | `chat_options.py` | Must test for a 400 |
| Turn limit | `Conversation(..., max_iteration_per_run=N)`; terminal states `FINISHED`, `ERROR`, `STUCK`; which state a hit limit produces is **not documented** | api-reference conversation | Partly; must test |
| Structured output | `Tool(name="FinishTool", params={"response_schema": MyModel})`; read with `agent.tools_map["finish"].parse_last_response(conversation.state.events)` → validated model or `None` | guides/structured-output | Documented |
| Cost and tokens | `llm.metrics.accumulated_cost`, `.accumulated_token_usage.{prompt_tokens, completion_tokens, cache_read_tokens, cache_write_tokens}`; conversation-wide `conversation.conversation_stats.get_combined_metrics()`. Custom `input_cost_per_token` / `output_cost_per_token` on `LLM` override LiteLLM pricing | guides/metrics | Documented |
| Prompt caching | Enabled for Claude models (substring match on `PROMPT_CACHE_MODELS`, which includes `claude-opus-5`, `claude-sonnet-5`, `claude-haiku-5-5`, plus a generic "claude" rule) | `model_features.py` | Source, `main` |
| MCP | `Agent(..., mcp_config={"mcpServers": {"spec": {"command": ..., "args": [...]}}}` or `{"url": ...}`; `filter_tools_regex` limits tools | guides/mcp | Documented |
| Guards | **Hooks:** `HookConfig(pre_tool_use=[HookMatcher(matcher="terminal", hooks=[HookDefinition(command=..., timeout=...)])])` passed as `Conversation(hook_config=...)`; event JSON on stdin; **only exit code 2 blocks**, other non-zero exits do not block. Also available: custom `SecurityAnalyzerBase.security_risk(ActionEvent) -> SecurityRisk` with `ConfirmRisky` and `reject_pending_actions(reason)`; `conversation.execute_tool()` bypasses both | guides/hooks, guides/security, `hooks/executor.py` | Documented |
| Hook location | Hook commands run by `subprocess.Popen(shell=True)` in the process that runs the conversation | `hooks/executor.py` | Source, `main` |
| Docker | `DockerWorkspace(server_image=..., volumes=["host:container[:ro]"], working_dir="/workspace", network=..., forward_env=[...])`; each volume string is passed verbatim to `docker run -v`; no `--user` flag (image's default user); port bound to `127.0.0.1`. With a Docker workspace the conversation becomes a `RemoteConversation` to an agent server in the container | guides/agent-server/docker-sandbox; `openhands-workspace/.../docker/workspace.py` | Source, `main` |

### What this means for the design

- **Guards (§7.7):** use `PreToolUse` hooks (exit 2 to block, deny reason on stdout). Every guard script must exit 2 on any internal error, because other non-zero exits let the action run. Never call `execute_tool()` from factory code.
- **Builder container (§7.13):** build our builder image from the OpenHands agent-server image and pass it as `server_image`; add a non-root user in the image (the SDK sets no `--user`); mount `/workspace` read-write and `/pack`, `/bundle` read-only through `volumes`; restrict egress with `network`.
- **Cost (§7.11):** set `input_cost_per_token` / `output_cost_per_token` from each tier's `price_per_mtok`, so cost is computed even if LiteLLM lacks pricing for the 5.5 models.
- **Structured output:** researcher, planner, critic, and code reviewer use `FinishTool` with `response_schema`.
- **API key inside the builder container:** with a Docker workspace the agent loop, and so the LLM call, appears to run in the agent server inside the container. Resolved by decision 0007: every request goes through an LLM proxy, and containers get only short-lived, spend-limited session keys (answers Q8).

## Still to confirm in E1-S2-T2 (rule 1.4 — never from memory)

Session API, Anthropic model configuration, effort passthrough, turn limits, structured output, cost and token reporting, prompt caching, MCP connection, which action-check mechanism enforces the guards, and whether agents run inside our builder container or through the SDK's Docker workspace while keeping the §7.13 mounts exactly. Record the pinned version and each finding in a new decision record.

## Why

Owner's choice: one agent runtime for every role, with provider flexibility.
