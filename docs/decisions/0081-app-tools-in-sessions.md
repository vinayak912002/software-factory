# 0081 · Sessions see the app's test tools first on PATH

- Date: 2026-11-18
- Status: Accepted (owner chose this and the order)
- Task: E3-S7-T2 (real-agent smoke build)
- Brief sections: 7.7
- Changes: decision 0076 item 2 ("only test-run containers use it")

## Context

In real run `7ddc018e`, the test writer, which may run tests, wanted to run its own tests. Its session saw only the factory's venv, which has no pytest, so it tried `pip install pytest`. The package guard stopped that, and the story escalated `STUCK-POLICY`, as it must.

## Decision (owner)

The image's `PATH` is `/opt/app-tools/bin:/opt/factory/.venv/bin:...`. In a session, the agent's `python`, `pytest`, `ruff`, and `mypy` are the app tools: the same tools the test runs use.

The factory's runtime, guard hooks, and spec server always call `/opt/factory/.venv/bin/python` by its absolute path, so they are unaffected. Test-run containers still set their own `PATH` (`builder_image.TEST_RUN_PATH`).

## Effect

- Roles barred from running tests (implementer, fix) are still stopped by the `test-run` guard; since decision 0080 that block does not escalate.
- The tools venv is read-only, holds no secrets, and cannot import the factory runtime.
- A session can now create `__pycache__` with the tools' Python. Decision 0078 already keeps such files out of every change list and commit.
