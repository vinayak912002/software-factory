# 0074 · For now the LLM proxy serves every tier with Nemotron through crowllm.com

- Date: 2026-11-18
- Status: Accepted (owner); temporary
- Brief sections: 7.16, 7.17
- Changes: replaces decision 0019; does not change decision 0004 or `models.tiers`

## Decision

The owner chose crowllm.com, an OpenAI-compatible gateway at `https://crowllm.com/v1`, as the backend for all three tier names (`claude-opus-5-5`, `claude-sonnet-5-5`, `claude-haiku-5-5`). Each one goes to `openai/nemotron-3.5-super-vl:free` with that `api_base`.

- The factory and `models.tiers` are unchanged. Roles still ask for their tier's model name, and the proxy picks the backend. Going back is a config edit plus `docker compose restart llm-proxy`.
- The allow-list still holds. `tests/unit/test_llm_proxy_config.py` accepts a tier model on Anthropic, or a backend listed in its `EXTERNAL_BACKENDS` with that backend's only allowed base URL.
- Flag if wrong (Claude's choice): the crowllm key stays in `ANTHROPIC_API_KEY`, so `docker-compose.yml` and the rule that only `llm-proxy` holds the provider key stay as they are. A clearer name would mean a compose change.

## Effect

- Data: bundles (pack text, code, Jira plan content) go to crowllm.com instead of Anthropic.
- Cost and budgets: LiteLLM has no price for this model, so recorded spend may be $0, and then `budget_usd` and the task budget never stop a run. Watch `cost_mismatch` events.
- Context guard (decision 0048): if the SDK knows no context window for the model, sessions emit `context_window_unknown` and are not paused at the limit.
- Tool calling: every session must call `finish` with a JSON schema. A weaker model may fail at this more often, which shows up as retries and `STUCK-RETRY-LIMIT` escalations.
