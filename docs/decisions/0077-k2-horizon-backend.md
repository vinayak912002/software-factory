# 0077 · The LLM proxy serves every tier with K2 Horizon through crowllm.com

- Date: 2026-11-18
- Status: Accepted (owner); temporary, like decision 0074
- Task: E3-S7-T2 (the real-agent smoke build)
- Brief sections: 7.16, 7.17
- Changes: the backend model of decision 0074; crowllm, the key variable, and `models.tiers` stay the same

## Context

The first real smoke build on `nemotron-3.5-super-vl:free` failed. Both test-writer sessions read their bundle four times, and then the SDK's stuck detector ended them. A tool round trip through the proxy showed the cause: crowllm never passed tool results to that model.

- When the bundle came back as a `tool` message, the second-turn prompt grew by only 8 tokens, not the bundle's ~1,500.
- When the same content was sent as a `user` message, the prompt grew to 2,038 tokens and the model answered correctly at once.

Every agent session works through tool results, so no session could succeed on that backend.

## Decision (owner)

All three tier names go to `openai/k2-horizon-375b-a23b:free` at `https://crowllm.com/v1`. In the round trip it was the only free candidate that completed:

- the tool result reached it (prompt 213 → 1,751 tokens);
- it answered correctly.

The other candidates were rate-limited or failing at the time of the test: deepseek-v4-flash-0731, glm-5.3-flash, qwen-3.8-max, gemini-3.1-pro, gpt-5.6-sol. Through the proxy after the switch, tool results arrive (321 → 1,756 → 4,816 prompt tokens over three turns).

## Effect

- The free tier is often rate-limited. A rate-limit error in the middle of a session fails that session, which shows up as retries.
- The decision 0074 effects still apply: no known price, so the budgets may not stop a run, and the context window may be unknown.
