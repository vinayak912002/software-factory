# 0037 · Handoff records: save order and wiring into sessions

- Date: 2026-11-15
- Status: Accepted. Items 1 and 2 are the owner's, answering the two new open questions from E1-S7-T1 (decision 0036). Item 3's details were filled in when writing the plan; **flag any that are wrong**.
- Brief sections: 3, 7.1, 7.8
- Builds on: decision 0036

## Owner's decisions

1. **Save order comes from a sequence column.** `session_records` gains `seq` (integer, not null, unique with `story_id`). `save_record` sets it to the story's highest `seq` plus 1, and the unique constraint stops two saves from taking the same number. `get_records` and trimming order by `seq`. This is done in E1-S7-T2, whose Files list now also names `db/models.py`, migration `0002_session_record_seq.py`, `records/schema.py`, and `tests/unit/test_records.py`. Rejected: timestamps set in Python (still tie, and not repeatable in tests), and a rule based on role and attempt (it cannot order records from different tasks of one story).
2. **Wiring the records.**
   - **New task E1-S7-T3:** an `on_record` seam in `RpiContext` (like `on_verdict`) and `database_record_sink`. Every researcher, planner, critic, and implementer session saves its record through it. Before each bundle is built, the records of the story and of the task's dependencies are looked up with `get_records` and passed to `BundleSpec.from_task(handoff_records=)`. The smoke run proves it end to end.
   - **The test writer, test reviewer, code reviewer, and fix sessions** (E3-S2-T1, E3-S2-T2, E3-S5-T1, E3-S5-T2) each gain a subtask to save their record through the same sink, and now depend on E1-S7-T3. E3-S4-T1 to T3 gain a test that the record is saved.
   - **Progress file in git:** E3-S7-T2 (PR creation) renders the story's records into the story's progress file and commits it on the story branch before the PR is created. The file path is decided in that task.
   - **Commit SHA** (carried-over question from E1-S6-T3): E3-S4-T4 sets `tasks.commit_sha` when the implementer commits, and puts the same SHA in the record's `verified.commit`.

## Filled in when writing the plan (flag if wrong)

3. E1-S7-T3 must define how a session returns `agentNotes`, since today's structured outputs (`ResearchNote`, `ImplementationPlan`, `CritiqueVerdict`) do not carry them. The plan proposes that a record failing the §7.8 reference check is still saved, as `failed`, with the problems in an event, so the session's handoff is never lost. E1-S7-T2 reads trimmed rows without the reference check, because their `tests` are dropped.

## Open

- **Answered by decision 0038.** The retro, holdout test writer, and diagnosis sessions are not tied to one story, but `session_records.story_id` is not null. No task saves their records yet.
