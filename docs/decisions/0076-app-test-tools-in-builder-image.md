# 0076 · The app's test tools live in their own venv in the builder image

- Date: 2026-11-18
- Status: Accepted (owner)
- Task: E3-S7-T2
- Brief sections: 7.7, 7.13, 7.15

## Context

Test runs (`factory.rpi.test_runner`) run the pack's commands in the builder image. The image had only the factory's own venv, without pytest, ruff, or mypy. Every check and test of the smoke app (`python -m ruff/mypy/pytest`) therefore failed with "No module named ...". The smoke app also uses a `src/` layout. Plain `python -m pytest` cannot import `tempconv`, and no smoke task may edit `pyproject.toml`.

## Decision (owner)

1. The image installs `pytest==9.2.0`, `ruff==0.17.5`, `mypy==2.4.1` into `/opt/app-tools`, a venv of its own. These are the versions the factory's `uv.lock` pins for its own dev tools. The venv is root-owned and read-only to `builder`, like `/opt/factory`.
2. Only test-run containers use it. `docker_run_args` passes `--env PATH=/opt/app-tools/bin:/usr/local/bin:/usr/bin:/bin` (`builder_image.TEST_RUN_PATH`), so a test command's `python` is the tools venv and never the factory's. Session containers keep the image's `PATH`, with no `-e` at all (decision 0073).
3. The smoke config's `test_command` is `PYTHONPATH=src python -m pytest -k {name}`.

## Effect

- These tools fit Python apps only. The input pack (a Rust port) needs its own toolchain in the image or a per-pack image (E4).
- The scripted test doubles that read the smoke config match the new prefix.
