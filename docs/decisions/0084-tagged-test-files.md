# 0084 · A task's test command can run only the test files that hold its tag

- Date: 2026-11-26
- Status: Accepted (owner chose option a; Claude chose the details, flag if wrong)
- Task: E3-S7-T2 (real-agent smoke build)
- Brief sections: 7.7, 7.15
- Changes: decision 0033's `test_command` placeholders

## Context

In run `93802e76` (decision 0083), stage 4 wrote and locked `tests/test_convert.py` (AC-001..AC-003, task SMOKE-3) and `tests/test_audit.py` (AC-004, task SMOKE-4). The test command `PYTHONPATH=src python -m pytest -k {name}` collects every test module before it filters. `tests/test_audit.py` imports `tempconv.audit`, which only SMOKE-4 creates, so collection failed. SMOKE-3's own tests could not pass until a later task was built. The critic saw this and blocked with `STUCK-CONFLICT`. The story's tests are written up front for every task, so this happens in any pack where a later task adds a module.

Options put to the owner: (a) the runner gives the command only the tagged test files; (b) the test writer imports app code inside test functions; (c) `--continue-on-collection-errors`. The owner chose (a).

## Decision

- `test_command` may use a new placeholder, `{files}`. It is replaced by the worktree-relative test files whose text holds the test ID's tag, shell-quoted, sorted, and joined by spaces. A file counts when it is under the test paths (`DEFAULT_TEST_PATHS`, the same paths the lock and the test writer use) and matches the tag with the writer's rule (`tag_pattern`: `@AC-001` also matches `@AC-001:unit`).
- `{name}` or `{tag}` is still required. A file can hold tests for several ACs, so the filter still picks the test ID.
- If no test file holds the tag, the test ID fails with "no test file under the test paths holds the tag ..." and no container starts. Running the command with no files would run the whole suite.
- `tag_pattern` and `list_test_files` move from `agents/test_writer.py` to `rpi/test_runner.py`. `test_writer` imports them from there, because `test_writer` already imports `test_runner` and the other direction would be a cycle. `list_test_files` is still exported from `test_writer`.
- The smoke config becomes `PYTHONPATH=src python -m pytest {files} -k {name}`.

## Effect

- A command without `{files}` runs as before.
- Pytest still loads `conftest.py` files. A `conftest.py` that imports a later task's module would still break collection.
- The Rust pack's `cargo test --all-targets {name}` builds every test target, so a test target that calls code from a later task fails to compile in the same way. `{files}` does not map onto cargo targets. This is left until that pack runs (flag if wrong).
