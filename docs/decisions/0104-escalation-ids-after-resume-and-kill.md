# 0104 · Known bug: a task's escalation ID changes when a resumed chain is replayed

- Date: 2026-11-27
- Status: Open finding (Claude); not fixed in this task
- Task: E4-S4-T2
- Brief sections: 7.1

In FT-01 run `b19a1ff6-…`, TLDR-7 escalated (`STUCK-CONFLICT`, answered on issue #5) and was resumed. Its research then hit the context limit three times, and the chain escalated `STUCK-LIMIT` as `2b5ef95d-…`. The process was stopped during that escalation's diagnosis, before the issue was opened. The replay in the next process opened the same stop as a new escalation, `8697e647-…`, with its issue.

The ID of a task's escalation comes from `(run, task, n)`, where `n` counts the escalations in the chain's state. The live chain, resumed once, counted the answered `STUCK-CONFLICT`. The replay, rebuilt from the session files with a fresh checkpointer, did not. So the same stop got a different `n`.

The orphan row `2b5ef95d-…` was resolved by hand as superseded.

The fix, for a later task: number a task's escalations from its `escalations` rows (or the RPI records), not from the in-memory chain state. Then a replay after a resume gives the same ID.
