# 0043 · Error fingerprints and attempt counts

- Date: 2026-11-15
- Status: Accepted. Every item was decided inside the task; **flag any that are wrong**.
- Brief sections: 7.10
- Task: E2-S1-T1
- Builds on: decisions 0033 (test runner `Fingerprinter` seam), 0034 (RPI retry ladder)

## Design

1. **`normalize_error(text)`** (`src/factory/checks/fingerprints.py`) replaces, in this order:
   - paths, as `<path>`:
     - quoted paths first, so a Windows path with spaces inside quotes (`File "D:\repos\my app\x.py"`) is replaced whole. A quoted string counts as a path only when it starts like one (`C:\`, `\\`, `/`, `./`, `../`, `~/`), so a quoted message such as `"a/b"` is kept;
     - then unquoted Windows paths, absolute POSIX paths, and relative paths. A relative path needs a separator **and** a file extension (`src/app/x.py`), so `and/or` and module names such as `foo.bar` are kept;
   - then timestamps, as `<time>` (ISO 8601 dates and date-times with an optional zone, and `HH:MM:SS[.fff]` clock times);
   - then UUIDs (`<uuid>`), `0x…` values, and bare hex runs of 7 or more digits that contain at least one number and one letter (`<hex>`), so git SHAs and addresses go but words such as `effaced` stay;
   - then numbers, as `<n>`. This covers line and column numbers, durations (`0.42s` → `<n>s`), and counts. A number inside a name is kept: `E501`, `E0308`, `py312`, `python3.12`, `v1.2.3`, `ac_007__unit__`. So different lint codes, test IDs, and versions stay different.

   ANSI colour codes are removed, line endings become `\n`, runs of spaces become one, lines are trimmed, and blank lines go.
2. **It repeats one pass until nothing changes.** A seeded fuzz of run-together tokens found that one pass was not idempotent: 13,669 of 50,000 cases changed on a second pass. A placeholder ending in `>` can stand where a name character stood, which exposes a new match (`y.z12:34` …). Running to a fixed point makes `normalize_error(normalize_error(t)) == normalize_error(t)` hold by construction. The loop ends because every pattern replacement removes at least one digit, `/`, `\`, `-`, or escape character and adds none. After the change the fuzz gives 0 of 50,000.
3. **`fingerprint(normalized)`** is the SHA-256 hex digest of the UTF-8 text **exactly as given**; it does not normalize. **`error_fingerprint(text)`** = `fingerprint(normalize_error(text))`.
4. **The test runner's default `Fingerprinter` is now `error_fingerprint`.** It was `stub_fingerprint`, documented as standing in until this task. `stub_fingerprint` is removed from `rpi/test_runner.py` and `RpiContext.fingerprinter` (`rpi/nodes.py`), and its unit test in `tests/unit/test_test_runner.py` is replaced by one showing that the default ignores the path and line but not the message. This extends the task's Files list.
5. **`record_attempt(task_id, check_name, fingerprint, db_session) -> int`** adds one `attempts` row and returns the new count. **`attempt_count(...)`** counts rows matching all three of `tasks.id`, `check_name`, and `fingerprint` exactly. Both raise `AttemptError` (a `LookupError`) when `task_id` is not a UUID, `check_name` is empty or longer than 64 characters (the column width), or the fingerprint is not 64 lowercase hex digits. `record_attempt` also raises it when no `tasks` row exists. Like the records store, both only flush; the caller commits. `record_attempt` flushes itself, so the count is right with autoflush off.

## Known limits (accepted)

- Because all bare numbers are removed, `assert 3 == 4` and `assert 3 == 5` share a fingerprint. §7.10 asks for this.
- A bare file name with no directory (`a.py:3`) is kept, so `a.py:3: error` and `b.py:3: error` differ. Treating `word.ext` as a path would also eat dotted module names.
- An **unquoted** Windows path with a space is replaced only up to the space.
- Day and month names in log dates (`Sun Nov 15`) are kept.

## Left for E2-S1-T2

- `record_attempt` is not idempotent: a rerun of the node that called it adds a second row. The `attempts` table has no natural key for one attempt. The caller in E2-S1-T2 must record an attempt only once per test run, for example in the same transaction as the step that marks the run done, or the table needs a key column.
- `RpiNodes.test_run` still counts fingerprints in run state, keyed by fingerprint alone and not by check. §7.10 counts per task and per check; E2-S1-T2 should move this to `attempts`, with `check_name` = the failure's `<kind> <name>` (for example `test @AC-007:unit`).
- §7.10 step 5 resets the attempt count after an answer. There is no reset function yet.
