# 0029 · `raise_question` writes question files; the factory imports them

- Date: 2026-11-14
- Status: Accepted (owner decision)
- Brief sections: 7.3, 7.10, 7.13, 8
- Supersedes: decision 0028 item 6 (`--run-id` / `DATABASE_URL` wiring) and its open question
- Task: E1-S3-T2 (follow-up)

## Context

Decision 0028 wired `raise_question` to write straight to PostgreSQL. The spec server runs over stdio inside the builder container (0027), and §8 gives that container no route to the database. 0028 listed three options. The owner chose **(b)**: record questions as files in the run directory, which the factory imports after the session. The owner's reason: those questions give the research agent in the RPI cycle direction, so they belong with the task's RPI files.

## Decision

1. **Where:** `runs/<run-id>/rpi/<story-id>/<task-id>/questions/`, which is `questions_dir(config.rpi_dir(run, story, task))`. It sits next to the task's research notes, plans, and critique verdicts (§7.13).
2. **Mount:** the builder container gets a **fourth mount**, that directory at `/questions`, read-write. This amends §7.13's "mount only three things". The mount is per task, so a session can see only its own task's questions. It is added in E1-S5-T1.
3. **In the container:** `python -m factory.spec.mcp_server --pack /pack --questions-dir /questions`, which `spec_mcp_config(..., questions_dir=)` produces. `raise_question` validates the question as before (0028 items 3 and 4), then `file_recorder` writes `<escalation-id>.json` holding exactly `escalation_id`, `code`, `ids`, `question`, and `options`. The file is written to a temporary name and renamed, so a reader never sees half a file. The stop signal's `escalation_id` is the file's ID. No database URL or credential enters the container or the agent's `mcp_config`.
4. **After the session:** the factory calls `import_questions(dir, session_factory, QuestionContext(run, story, task), is_known_id)`. The agent can write to that directory, so the import:
   - takes run, story, and task from the factory's context, never from the file;
   - requires the file name to be the UUID inside the file, and the keys to be exactly the five above;
   - runs `validate_question` again, and checks every cited ID against the spec index;
   - writes each valid file as an open `escalations` row (`kind=escalation`) with the file's ID as the row ID, skipping IDs already in the table, so a second import adds nothing;
   - returns `ImportResult(imported, already_imported, invalid)`. Invalid files are never imported and are left in place.
   E2-S1-T2 runs the import after every session. Any imported row stops the task with its code. An invalid question file is treated as `STUCK-SAFETY`, because only tampering produces one.
5. **Direction for research:** E1-S4-T1's research and plan bundles include the task's earlier questions, plus the owner's answer once E2 records it, so a resumed research session starts from what was asked.
6. `database_recorder` and `record_question` remain for code that runs where the database is. The importer uses `record_question`.

## Consequences

- The `escalations` row appears after the session ends, not while it runs. That is fine: the stop signal already tells the agent to end the session, and the graph acts only between sessions.
- An agent that ignores the stop signal and keeps working is still stopped after the session by the import. Detecting that it kept working is E2's concern.
