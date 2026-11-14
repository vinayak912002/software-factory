# 0019 · For now the LLM proxy serves every tier with Haiku

- Date: 2026-11-14
- Status: Accepted (owner); temporary
- Brief sections: 7.16, 7.17
- Changes: decision 0017 (config section); does not change decision 0004 or `models.tiers`

## Decision

The owner edited `containers/llm-proxy/config.yaml` so that all three model names, `claude-opus-5-5`, `claude-sonnet-5-5` and `claude-haiku-5-5`, send requests to `anthropic/claude-haiku-5-5`. Keep it that way until the owner says otherwise.

- The factory and `models.tiers` are unchanged. Roles still ask for their tier's model name, and the proxy decides which model serves it. Going back is a config edit plus `docker compose restart llm-proxy`.
- The allow-list still holds: only the three tier names are accepted, and every backend must be a tier model. `tests/unit/test_llm_proxy_config.py` now checks for that instead of an exact one-to-one mapping.

## Effect

- Cost: every request is billed at Haiku prices.
- The strong and moderate roles (critic, test reviewer, planner and others, decision 0004) run on a cheaper model, so their output may be weaker. Keep this in mind when judging early results.
- Cost reconciliation (§7.17): the proxy records spend at Haiku prices. If the SDK prices a request by the tier name it asked for, the two numbers will differ, and §7.17 logs that as a mismatch event. The E1 task that builds reconciliation must check which model name the SDK prices by, rather than assume.
