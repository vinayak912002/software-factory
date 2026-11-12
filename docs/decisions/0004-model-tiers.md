# 0004 · Model tiers and cost guards

- Date: 2026-11-12
- Status: Accepted (owner)
- Brief sections: 6, 7.16

## Decision

Goal set by the owner: keep cost reasonable across runs. Strong models for roles that check others' work, moderate for research and planning, cheap for implementation.

| Tier | Roles | Model | Effort | Price per MTok (in / out) |
|---|---|---|---|---|
| strong | Critic, test reviewer | `claude-opus-5-5` | high | $4.00 / $20.00 |
| moderate | Researcher, planner, test writer, holdout test writer, code reviewer, diagnosis, retro | `claude-sonnet-5-5` | medium | $2.00 / $10.00 |
| cheap | Implementation, fix | `claude-haiku-5-5` | medium | $0.10 / $0.50 (prompts ≤ 100K tokens; $0.50 / $2.50 above) |

- The re-plan attempt in the retry ladder (decision 0002) runs implementation on the **moderate** tier: one moderate attempt costs less than an escalation.
- Critic: Opus over Fable 5.1 ($10 / $50). Rough estimate (not measured): about $0.14 per critique on Opus vs $0.35 on Fable at ~20K input / 3K output tokens; thinking tokens bill as output, so real numbers may be higher.
- Critic stays a Claude model for now; a different model family can be swapped in through config later.
- Code reviewer is moderate, not strong, because it reads whole diffs; the critic, locked tests, and hidden scenarios already guard quality.
- Effort is set explicitly per tier (Opus 5.5 and Haiku 5.5 default to `medium`).

## Cost guards (all checked in code)

- `max_turns` per tier, `task_budget_usd` per task (→ `STUCK-LIMIT`), and the run budget with its 90% stop. Values for `task_budget_usd` and `max_turns` were open question Q6; decision 0013 sets them ($1.00 per task; 20, 40, and 60 turns).
- Cost reported per role, per tier, and per task in `factory status`.

## Source

Prices: Anthropic first-party API rates, cached 2026-10-06, from the bundled Claude API reference. Re-check before a real run.
