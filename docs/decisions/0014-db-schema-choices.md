# 0014 · Database schema choices confirmed; audit tables use RESTRICT

- Date: 2026-11-13
- Status: Accepted (owner)
- Brief sections: 7.2
- Answers: the schema choices E0-S3-T1 made inside the task (progress log entry "E0-S3-T1"), confirmed before E0-S3-T2 freezes them in `0001_init`

## Decision

### Kept as built in E0-S3-T1

- **Enums** are `VARCHAR` columns with named `CHECK` constraints (`native_enum=False`), storing values such as `"high"` and `"STUCK-CONFLICT"`. Adding a value later only changes a constraint; no `ALTER TYPE` migration.
- **`tasks` list fields** `files`, `test_ids`, `linked_ids`, `depends_on` (Jira keys), and `subtasks` stay JSON lists (JSONB on PostgreSQL). No join table for dependencies; dependency order is worked out in code.
- **One `escalations` table** for all three GitHub-issue flows, told apart by `kind` (`escalation`, `plan_approval`, `release`). `stop_code` is required only when `kind = 'escalation'`.

### Changed: audit tables use `ON DELETE RESTRICT`

- The foreign keys from the audit tables `events`, `costs`, `escalations`, and `session_records` to `runs`, `stories`, and `tasks` use `ON DELETE RESTRICT`. Deleting a run, story, or task fails while audit rows still point at it.
- All other foreign keys keep `ON DELETE CASCADE`.

**Why:** the owner's decision. These four tables are the audit history of a run; they must not disappear as a side effect of deleting a parent row.

## Effect

- Plan: E0-S3-T2 gains a first subtask to change these foreign keys in `src/factory/db/models.py` and test that the delete is blocked, before `0001_init.py` is generated, so the first migration already carries the rule.
