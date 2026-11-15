# 0040 · Handoff records: save order column and trimming

- Date: 2026-11-15
- Status: Accepted. Item 1 follows the owner's decision 0037; items 2–7 were made inside the task, so **flag any that are wrong**.
- Brief sections: 7.8 (also 7.1 for repeat safety, 7.2 for `session_records`)
- Task: E1-S7-T2
- Builds on: decisions 0036, 0037

## Design

1. **`session_records.seq`** (integer, not null, unique with `story_id`, constraint `uq_session_records_story_id_seq`). `save_record` sets it to the story's highest `seq` plus 1. The count is per story across all its tasks and its story-level sessions. `get_records` orders by `seq` only.
2. **Migration 0002 backfills existing rows.** Rows saved before 0002 are numbered 1, 2, 3, ... per story in the order `get_records` read them until now (`created_at`, `attempt`, `session`), so their order does not change. The column is added as nullable, filled by a `ROW_NUMBER()` update, then made not null. The downgrade drops the constraint and the column.
3. **Two saves at once.** When two transactions save to one story at the same moment, the second fails on the unique constraint with `IntegrityError`. `save_record` does not retry, because a failed flush leaves the caller's transaction unusable. The factory runs one session per task, so this is not expected to happen.
4. **When to trim.** `trim_story_records(story_id, db_session, keep_full=2)` counts every record of the story (each task's and the story-level ones). When there are more than `TRIM_AFTER` = 10, every record except the newest `keep_full` by `seq` is trimmed. It returns the number trimmed now, and running it again trims nothing new. `save_record` does not call it. The caller that saves records (the record sink in E1-S7-T3) calls it after each save.
5. **What a trimmed row holds.** The stored `verified` holds only `commit` and `filesChanged`, and `agent_notes` holds only `followUps`. `trimmed` is set to `true`. Reading the row back fills every other field with its default. `SessionRecord.trimmed()` produces the same record in memory.
6. **Reading trimmed rows.** `trimmed_record(data)` validates with every check except the §7.8 reference check (through a Pydantic validation context). To stop a full record from skipping the check this way, it raises `ValueError` when any field a trimmed record does not keep holds anything but its default.
7. **Saving a trimmed record again.** If the saved row is trimmed, `save_record` compares the incoming record's `trimmed()` form with it. The same session saved again writes nothing, and a different record still raises `RecordConflictError`.
