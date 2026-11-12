# 0013 · Run clock excludes waiting, 30-minute reminders, $2 task budget, turn limits

- Date: 2026-11-12
- Status: Accepted (owner)
- Brief sections: 6, 7.10, 7.16, 7.17
- Answers: open questions Q1, Q2, Q6
- Amends: decision 0004 (values for `task_budget_usd` and `max_turns`)

## Decision

### Q1: waiting for the owner does not count toward `run_hours`

- The run clock pauses while the run waits for the owner: an escalation answer, a plan approval, or the go/no-go. It restarts when the answer arrives.
- `run_hours: 24` therefore limits the factory's own working time. Passing it stops new work with `STUCK-LIMIT`, the same way the 90% budget stop does.
- Story and task timers follow the same rule: time a story spends waiting for the owner is not counted against `story_minutes`.

**Why:** the owner's decision. An unanswered question overnight should not use up the run while no work is happening.

### Q2: `reminder_hours: 0.5`

- While an escalation or plan-approval issue has no valid answer, the factory posts a reminder every 30 minutes: a comment on the GitHub issue, or a reminder entry in the dry-run file.
- `reminder_hours` is a positive number and may be fractional.

### Q6: `task_budget_usd: 2.00`, and `max_turns` per tier

| Tier | Model | `max_turns` |
|---|---|---|
| strong | `claude-opus-5-5` | 20 |
| moderate | `claude-sonnet-5-5` | 40 |
| cheap | `claude-haiku-5-5` | 60 |

- `task_budget_usd: 2.00`. The owner first chose $1.00, then raised it to $2.00 on the same day. A task's total cost across all its sessions reaches $2, and the task stops with `STUCK-LIMIT`. The proxy session keys get the same spend limit (section 7.17).
- The turn limits are Claude's recommendation, accepted by the owner. Review work (critic, test reviewer) needs the fewest turns, and implementation needs the most.

**Risk the owner accepted:** the earlier cost estimate was about $0.75 per task on the first pass and $2–3 in the worst case, none of it measured. With $2, a first pass and a retry or two fit, but a worst-case task (several retries plus a re-plan) may still stop with `STUCK-LIMIT`. If all 48 LeaveFlow tasks spent the full $2, that is $96, plus about $20 of story overhead, which stays under the $135 point where new work stops. E2-S2-T1 compares these values with the smoke runs' measured cost and turns, and tells the owner if they should change.

## Effect

- Brief §6: values set in the template; the paragraph asking for them now points here.
- Plan: E0-S2-T1 (fractional `reminder_hours`), E2-S2-T1 (run clock without waiting time; check values against measurements), E2-S4-T3 (reminders), open questions Q1, Q2, Q6 answered.
