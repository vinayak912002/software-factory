# 0036 · Session handoff records: schema, reference check, and store

- Date: 2026-11-15
- Status: Accepted. Every item was made inside the task; **flag any that are wrong**.
- Brief sections: 7.8 (also 7.1 for repeat safety, 7.2 for `session_records`)
- Task: E1-S7-T1
- Builds on: decisions 0011 (test tags), 0014 (audit foreign keys), 0033 (test runner `tests`/`checks` values)

## Design (inside the task, flag if wrong)

1. **Session name.** `<run>/<story>/<task>/<role>/<attempt>`, where `<run>` is the `runs.id` UUID in lower case, `<story>` and `<task>` are Jira keys, `<task>` is `-` for a story-level session (test writer, test reviewer), `<role>` is a `Role` value, and `<attempt>` is 1, 2, 3, and so on with no leading zero. `factory.records.schema.parse_session` / `session_name` read and write it. (The proxy key's name in `openhands_runner` is a different string, `factory/<run>/<task>/<role>/<attempt>`, and is unchanged.)
2. **Wire names are the brief's camelCase** (`filesChanged`, `costUsd`, `agentNotes`, `followUps`, `openQuestions`). Python attributes are snake_case, and both spellings validate. Every model forbids extra keys and is frozen.
3. **`verified` fields.** `commit` is a 40-character lower-case SHA, or `null` when the session made no commit (research, plan, critique, a failed session). `filesChanged` holds relative POSIX paths: backslashes and a leading `./` are normalized, and absolute paths, drive letters, `..`, and duplicates are rejected. `tests` holds `{id, result}`, with `id` a `@AC-xxx[:slice]` tag listed once and `result` `pass` or `fail`, the same values as the test runner. `checks` maps a lower-case name to `pass` or `fail`. `costUsd` is a finite number ≥ 0. An empty `verified` is valid.
4. **The reference check (§7.8 "a script flags…") runs inside `SessionRecord` validation,** so a bad record raises `ValidationError` and is never saved. `unverified_references(notes, verified)` returns the same findings without raising, for a later script or report. It scans every note field:
   - **Files:** a token ending in an extension from `FILE_EXTENSIONS` (source, config, and docs extensions). Tokens inside URLs or e-mail addresses, and tokens such as "e.g." or "v1.2", are not files. A reference matches a changed file when the paths are equal, or when the reference is a trailing part of the changed path at a `/` (`store.py` matches `src/app/store.py`, but not `src/mystore.py`). Files with no extension (such as `Dockerfile`) are not detected.
   - **Tests:** a `@AC-xxx` or `@AC-xxx:<slice>` tag. It matches a test that ran when the tags are equal, or when a bare `@AC-xxx` covers a `@AC-xxx:<slice>` that ran. A bare `AC-xxx` or `BR-xx` is a requirement ID, not a test, and is not checked. Check names (lint, typecheck) mentioned in notes are not checked.
5. **Store.** `save_record(record, db_session)` finds the run by UUID, the story by run and Jira key, and the task by story and Jira key. It raises `RecordStoreError` when one is missing. It only flushes, and the caller commits. Saving the same record again returns the existing row and writes nothing (§7.1). A different record for a session that is already saved raises `RecordConflictError`. `session` is already unique in the table.
6. **Lookup is `get_records(story_id, task_id, db_session)`, not the plan's `get_record`,** because a task has many records (one per role and attempt). It matches exactly on `stories.id` and `tasks.id`. `task_id=None` returns only the story-level sessions. It never uses similarity. Records come back oldest first by `created_at`, then attempt, then session name. No "latest record" helper is given, because `created_at` ties (see Open below) would make "latest" wrong.

## Not done here

- Writing a record at the end of each session (runner, RPI nodes) and passing records to `BundleSpec.from_task(handoff_records=)` are wiring for a later task. The record is ready for that: `SessionRecord.to_json()` is the plain-JSON form that bundles take.
- Rendering records into the story's progress file in git (§7.8) has no task in the plan yet.
- Trimming is E1-S7-T2. The `trimmed` column is left `false`.

## Open

- **Answered by decision 0037** (a `seq` column in E1-S7-T2). **Order within one `created_at`.** SQLite's `CURRENT_TIMESTAMP` has one-second resolution, and PostgreSQL's `now()` is the transaction start, so records saved together tie. E1-S7-T2's "oldest" trimming may need a sequence column (a migration) or a rule based on role and attempt.
