# 0083 · The LLM proxy serves every tier with Claude Haiku 5.5, prompts kept under 100K tokens

- Date: 2026-11-26
- Status: Accepted (owner); temporary, like decisions 0074, 0077 and 0082
- Task: E3-S7-T2 (real-agent smoke build)
- Brief sections: 7.16, 7.17
- Changes: decision 0082's backend. Decision 0074's routing of all tiers to one model, the key variable, and the `models.tiers` names stay the same.

## Context

crowllm's free tier limits DeepSeek to 6 requests a minute (run `e55a7ddb`). The owner put a real Anthropic API key in `ANTHROPIC_API_KEY`. They asked to send every request to Claude Haiku and to keep requests below Haiku's price step.

Haiku 5.5 costs 0.10/0.50 USD per MTok for prompts up to 100K input tokens, and 0.50/2.50 USD above that. LiteLLM's model map has both prices.

## Decision (owner)

- All three tier names go to `anthropic/claude-haiku-5-5` on the Anthropic API. There is no `api_base`.
- Each entry sets `model_info.max_input_tokens: 90000`, and `router_settings.enable_pre_call_checks: true` is on. LiteLLM counts each prompt before the call and refuses one above 90K tokens. No call above the step is billed.
- The 10K margin is Claude's choice (flag if wrong): LiteLLM counts with its own tokenizer, not Anthropic's, so its count can be lower than what Anthropic bills.

## Effect

- The SDK reads the context window from the proxy's model info, so the factory's context guard (`limits.context_fraction` 0.5) pauses a session at about 45K prompt tokens and restarts it (decision 0048). This is not checked yet: the next real run's `context_limit` or `context_window_unknown` events show which window the SDK saw. If the window is unknown, a prompt above 90K fails that call at the proxy instead.
- In the local `factory.yaml`, the strong and moderate tiers' `price_per_mtok` are set to Haiku's 0.10/0.50, so budgets count the real price. `factory.yaml.example` keeps the brief's tier prices.
- Critic, test reviewer, and other strong/moderate roles run on Haiku, so their output may be weaker than the brief's tiers would give.
- `tests/unit/test_llm_proxy_config.py` checks the cap stays below 100K and that the pre-call checks stay on.
