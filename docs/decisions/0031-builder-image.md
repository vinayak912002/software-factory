# 0031 · Builder image: repo-root build, root-owned runtime, pinned bases

- Date: 2026-11-14
- Status: Accepted (owner decision on items 1 and 2; items 3 to 7 are choices made inside the task, flag if wrong)
- Brief sections: 4, 5, 7.13, 7.17, 9
- Task: E1-S5-T1
- Builds on: decisions 0026 (agents run inside the builder container), 0029 (`/questions` mount)

## Context

Decision 0026 runs the agent loop inside the builder container, so the image has to hold the factory's own code: the spec MCP server (`python -m factory.spec.mcp_server`) and the `InProcessExecutor` entrypoint. The plan's done-when built with the context `containers/builder/`, which cannot see `src/`, `hooks/`, or `uv.lock`. The plan also said to install the OpenHands runtime as the non-root user, but an agent can change whatever its user owns, including its own guard scripts.

## Decision

1. **Repo-root build context (owner).** `docker build -f containers/builder/Dockerfile -t factory-builder .`. The per-Dockerfile ignore file `containers/builder/Dockerfile.dockerignore` is an allow-list: `pyproject.toml`, `uv.lock`, `README.md`, `src/`, `hooks/`. So `.env`, `factory.yaml`, `examples/`, the workspace, tests, and docs never reach the build. BuildKit uses it in place of a root `.dockerignore`, so other images are not affected. It replaces the plan's `containers/builder/.dockerignore`, which a repo-root build would ignore.
2. **Root-owned, read-only runtime (owner).** `uv sync --frozen --no-dev --no-editable` installs the factory and its exact `uv.lock` dependencies (OpenHands SDK 1.62.0 among them) as root into `/opt/factory/.venv`. `hooks/` is copied to `/opt/factory/hooks`. Everything under `/opt/factory` is `a+rX,go-w`. Sessions run as `builder` (uid 10001), which owns only its home, `/workspace`, and `/questions`.
3. **Pinned bases.** `python:3.12.12-slim-trixie` and `ghcr.io/astral-sh/uv:0.9.7` (the host's uv), each pinned by digest. Node.js comes from the NodeSource `node_24.x` apt repository with a signed-by keyring. It is not a piped setup script. The version is pinned to the major only, and the build of 2026-11-14 installed `v24.22.3` (npm 11.19.1).
4. **System tools:** `git` (worktrees) and `tmux`, which the OpenHands terminal tool prefers. It falls back to a subprocess terminal without tmux (`openhands/tools/terminal/terminal/factory.py`). `gnupg` is removed after the key is imported. No other toolchain is installed here. The app's toolchain comes from the pack (§4) in a later task.
5. **Mount points are directories, not `VOLUME`s.** The image creates `/workspace`, `/pack`, `/bundle`, and `/questions`. A `VOLUME` would turn a forgotten mount into an empty anonymous volume, so a session could run against nothing without any error.
6. **Container paths in code.** `factory.agents.builder_image` holds `WORKSPACE`, `PACK`, `BUNDLE`, `QUESTIONS`, `PYTHON` (`/opt/factory/.venv/bin/python`), `HOOKS`, `USER`, and `IMAGE`, as plain strings (never `Path`, which prints `\pack` on Windows). `spec_server_config()` returns `spec_mcp_config("/pack", python=PYTHON, questions_dir="/questions")`.
7. **No entrypoint yet.** The image keeps the base `CMD`. The session entrypoint, and how its result gets back to the orchestrator, belong to `BuilderContainerExecutor` (E1-S6-T1, decision 0026). No secret is set in the image's environment.

## Consequences

- E1-S5-T2 writes the guards into `hooks/`. Hook commands must use `/opt/factory/.venv/bin/python /opt/factory/hooks/<guard>.py`.
- E1-S6-T1 must run the container with `--read-only` (§9) and the four mounts. OpenHands and tmux need writable `HOME` and `/tmp`, so give them `--tmpfs`, and check this on the first session.
- On `builder-net` the image reached `http://llm-proxy:4000` (200) but not `https://pypi.org` (no route). §7.17 also allows "the package registries". That route does not exist yet and is still open for the task that installs the app toolchain or runs package installs (E1-S5-T2 `guard_package` / E1-S6-T1).
- Rebuild the image after any change to `src/`, `hooks/`, or `uv.lock`. The integration test (`FACTORY_TEST_BUILDER_IMAGE`) runs against the tag it is given, so a stale image tests stale code.
