# 0039 · End an agent session when its context grows large, and start a fresh one

- Date: 2026-11-15
- Status: Accepted. Items 1 to 4 are the owner's (asked this session). Item 5 was filled in when writing the plan; **flag any that are wrong**.
- Brief sections: 7.5, 7.8, 7.10, 7.16. This adds a row to the §7.10 escalation table; the brief itself is not edited.
- Task: new E2-S2-T3

## Owner's decisions

1. **A factory agent session** (researcher, planner, critic, implementer, test writer, reviewers, fix, and the rest) **whose context grows large is ended, and a fresh session takes over.** This is the same reason the factory itself is built one session per task: a small context means fewer mistakes.
2. **"Large" is a share of the model's context window:** `limits.context_fraction` in `factory.yaml`, default `0.5`. The session ends once a step's prompt reaches that share. One number covers every tier, even when the models change.
3. **A separate cap:** `limits.context_restarts`, default `2`, counted per step. Context restarts do not use up the step's `attempts_per_check`. Past the cap the task escalates with `STUCK-LIMIT`, like a session timeout.
4. **The fresh session starts with the same bundle plus the ended session's handoff record** (status `stopped`, with the files changed so far taken from the diff). Edits already made stay in the worktree, so an implementer continues rather than starting over.

## Filled in when writing the plan (flag if wrong)

5. The ended session's result is `stopped` with reason `context_limit`, and a `context_limit` event records the token counts. The bundle carries the record as `previous_session`. The SDK's condenser stays off, so context is never silently cut. Today none is configured (decision 0026). The window size must come from the SDK or the proxy. If neither gives it, E2-S2-T3 stops and asks the owner, rather than writing numbers by hand.

## Escalation table addition (§7.10)

| Situation | Detected by | Stop code |
|---|---|---|
| A step's session hits the context limit more than `context_restarts` times | Prompt-token count after each step | `STUCK-LIMIT` |

Under decision 0038, this is a work escalation, not a budget stop, so its diagnosis saves a handoff record under the story.
