# 0038 · Which diagnosis, holdout, and retro sessions get handoff records

- Date: 2026-11-15
- Status: Accepted. Items 1 and 2 are the owner's. Items 3 and 4 were recommended and not objected to. Item 5 is a reading made when writing the plan; **flag it if wrong**.
- Brief sections: 7.6, 7.8, 7.9, 7.10
- Answers: the open question in decision 0037 (sessions not tied to one story)

## Decisions

1. **Diagnosis of the factory's work** (every escalation except a budget stop) saves its handoff record under the escalation's story, through `database_record_sink` (E1-S7-T3). Added to E2-S3-T1.
2. **Diagnosis of a budget stop saves no handoff record.** The owner: budget constraints are part of the factory, while the other escalations are about the factory's work, so they are different. The diagnosis text still goes into the escalation issue.
3. **The holdout test writer saves no handoff record.** It runs once per run over every hidden scenario. A story's records are passed to its later sessions, so a record there could carry scenario details to builders, which §7.9 forbids. Its outputs stay under `verifier/<run-id>/`. Added to E4-S2-T1 with a test that it writes no `session_records` row.
4. **The retro saves no handoff record.** It runs once at run close over the whole run, and no later session needs a handoff from it. `runs/<run-id>/retro.md` is its output. Added to E4-S6-T1.

## Reading (flag if wrong)

5. "Budget stop" means the cost limits: `task_budget_usd` and the run budget at 90%. The story time limit, the session timeout, and the stall watchdog are treated as work escalations, so their diagnosis saves a record when the escalation has a story. A budget stop is identified by where the escalation came from (the cost tracker), not by stop code, because `STUCK-LIMIT` covers both budgets and timers. A work escalation with no story (for example an infrastructure check before any story starts) saves no record, because a record needs a story.

`session_records.story_id` stays not null; no migration is needed for this.
