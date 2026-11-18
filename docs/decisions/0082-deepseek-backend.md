# 0082 · The LLM proxy serves every tier with DeepSeek V4 Flash through crowllm.com

- Date: 2026-11-18
- Status: Accepted (owner); temporary, like decisions 0074 and 0077
- Task: E3-S7-T2 (real-agent smoke build)
- Brief sections: 7.16, 7.17
- Changes: the backend model of decision 0077; crowllm, the key variable, and `models.tiers` stay the same

## Context

On K2 Horizon (decision 0077), stage 4 passed, but the researcher never ended a session through `finish`, even with the reminder (decision 0079). That held in runs `6a9176e7` and `f125c38e`. The owner asked to try GLM; a finish test was then run on the free models. It gives each model a `read_file` tool and a `finish` tool with required structured output; other paths return "does not exist".

- `glm-4.7-flash`: read the bundle, then replied with empty text, no `finish`.
- `glm-5.3-flash`: one good call, then rate-limited.
- K2 Horizon: 6 turns of browsing, no `finish`.

The owner then chose DeepSeek.

## Decision (owner)

All three tier names go to `openai/deepseek-v4-flash-0731:free` at `https://crowllm.com/v1`: the plain variant, not `-thinking`. Both variants were rate-limited when the switch was made. The finish test runs through the proxy before any real build.

## Effect

- The decision 0074 effects still apply: no known price, so the budgets may not stop a run, and the context window may be unknown.
- The free tier's rate limits may fail sessions during a build.
