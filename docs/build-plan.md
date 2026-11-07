# Build plan

This plan covers all six epics for building the software factory. Each task is self-contained: it can be completed using only the progress log, this plan entry, the listed brief sections, and the code already in the repository.

---

## Done-criteria coverage table

| Done criterion (§12.3) | Covered by task(s) |
|---|---|
| `factory check` passes on LeaveFlow | E0-S5-T2 |
| `factory check` fails correctly on a broken copy | E0-S5-T2 |
| Unit tests pass (E0) | E0-S6-T3 |
| One smoke-pack task builds in a container | E1-S6-T2 |
| Full trace appears in Langfuse | E1-S8-T1 |
| Test killed mid-run resumes correctly | E1-S1-T2 |
| Fake-agent tests cover every stop code | E2-S1-T2 |
| Smoke-pack FT-02 passes | E2-S6-T1 |
| Smoke-pack FT-03 passes | E2-S6-T1 |
| Smoke-pack FT-08 passes | E2-S6-T1 |
| Smoke-pack FT-09 passes | E2-S6-T1 |
| Smoke pack builds fully with no human input | E3-S6-T2 |
| Smoke-pack FT-04 passes | E3-S6-T2 |
| Smoke-pack FT-05 passes | E3-S6-T2 |
| Smoke-pack FT-06 passes | E3-S6-T2 |
| Smoke-pack FT-10 passes | E3-S3-T1 |
| FT-01 on LeaveFlow reaches go or no-go | E4-S4-T1 |
| FT-07 passes | E4-S1-T2 |
| FT-11 passes | E4-S2-T2 |
| FT-12 passes | E4-S5-T2 |
| FT-13 passes | E4-S1-T2 |
| FT-01 to FT-15 all pass | E5-S1-T2 |
| Scorecard generated | E5-S2-T1 |

---

## E0. Repo skeleton, config, database, Docker, `factory check`, spec index

### E0-S1. Python project skeleton

#### E0-S1-T1. Initialize uv project and source layout
- **Goal:** A working Python 3.12 package with the full directory skeleton, linting, and type checking.
- **Files:** `pyproject.toml`, `uv.lock`, `src/factory/__init__.py`, `src/factory/py.typed`, `.gitignore`, `.env.example`, `factory.yaml.example`, `README.md`
- **Done when:** `uv run python -c "import factory; print('ok')"` prints `ok`; `uv run ruff check src/` and `uv run mypy src/` both pass with zero errors.
- **Depends on:** _(none — first task)_
- **Brief sections:** 4, 5, 6, 7.13
- **Subtasks:**
  - [ ] Create `pyproject.toml` with Python 3.12, `uv`, `ruff`, `mypy` (strict), `pytest`, and the section-4 runtime dependencies at pinned versions
  - [ ] Create the `src/factory/` tree with empty `__init__.py` files matching the layout in §5
  - [ ] Create `.gitignore` covering Python, uv, mypy, pytest, Docker, editor artifacts, `runs/`, and `.factory-workspace/` (§7.13 — these are runtime-only and must never be committed)
  - [ ] Create `.env.example` listing every env var from §6
  - [ ] Create `factory.yaml.example` with the full template from §6, including `app_default_branch` and `workspace_root`
  - [ ] Run `uv lock` and commit `uv.lock`
  - [ ] Verify ruff and strict mypy pass on the empty package

---

### E0-S2. Config module

#### E0-S2-T1. Load factory.yaml and environment variables
- **Goal:** `config.py` validates `factory.yaml` and env vars at startup and raises clear errors for missing values.
- **Files:** `src/factory/config.py`, `tests/unit/test_config.py`
- **Done when:** `uv run pytest tests/unit/test_config.py` passes; a config missing `ANTHROPIC_API_KEY` raises a `ConfigError`; a config with `reminder_hours: null` succeeds (null is allowed until E2); `config.workspace_root` resolves correctly.
- **Depends on:** E0-S1-T1
- **Brief sections:** 6, 7.13
- **Subtasks:**
  - [ ] Define `FactoryConfig` Pydantic model matching `factory.yaml` schema, including `app_repo`, `app_default_branch`, and `workspace_root` (§7.13)
  - [ ] `workspace_root` defaults to `/srv/factory`; in tests override to a temp dir; expose helper `config.runs_dir(run_id)`, `config.worktrees_dir(run_id)`, `config.bundles_dir(run_id, story_id)`, `config.holdout_dir()`, `config.verifier_dir(run_id)` returning `Path` objects under `workspace_root`
  - [ ] Load from a file path (default `factory.yaml`, override via `FACTORY_CONFIG` env var)
  - [ ] Validate all required env vars; collect all errors before raising
  - [ ] Expose `get_config()` as a cached singleton
  - [ ] Write unit tests: valid config, missing required env var, bad yaml, null reminder_hours, workspace path helpers return correct subpaths

---

### E0-S3. Database models and migrations

#### E0-S3-T1. SQLAlchemy models for all factory tables
- **Goal:** All nine factory tables as SQLAlchemy 2 mapped classes, with correct types and constraints.
- **Files:** `src/factory/db/models.py`, `src/factory/db/__init__.py`
- **Done when:** `uv run python -c "from factory.db.models import Run, Story, Task; print('ok')"` prints `ok`; strict mypy passes.
- **Depends on:** E0-S1-T1
- **Brief sections:** 7.2
- **Subtasks:**
  - [ ] Define `Base` with `MetaData` naming conventions
  - [ ] Define `Run`, `Story`, `Task`, `Attempt`, `Event`, `SessionRecord`, `Escalation`, `Decision`, `Cost` models
  - [ ] Use UUID primary keys, `timestamptz` via `DateTime(timezone=True)`, enums as `sqlalchemy.Enum`
  - [ ] Add `__repr__` for debugging; verify mypy --strict passes

#### E0-S3-T2. Alembic setup and initial migration
- **Goal:** Alembic is configured and an `init` migration creates all nine tables from `models.py`.
- **Files:** `src/factory/db/alembic.ini`, `src/factory/db/env.py`, `src/factory/db/migrations/versions/0001_init.py`, `src/factory/db/session.py`
- **Done when:** `uv run alembic -c src/factory/db/alembic.ini upgrade head` against a local test PostgreSQL instance creates all tables; `uv run alembic downgrade -1` drops them cleanly.
- **Depends on:** E0-S3-T1
- **Brief sections:** 7.2
- **Subtasks:**
  - [ ] Configure `alembic.ini` and `env.py` to read `DATABASE_URL` from env
  - [ ] Generate `0001_init.py` migration covering all nine models
  - [ ] Add `session.py` with `get_engine()` and `get_session_factory()` helpers
  - [ ] Test upgrade and downgrade against a local PostgreSQL 17 instance

---

### E0-S4. Docker Compose

#### E0-S4-T1. docker-compose.yml with PostgreSQL 17 and Langfuse
- **Goal:** `docker compose up` starts PostgreSQL 17 and Langfuse; the factory can connect to both.
- **Files:** `docker-compose.yml`, `containers/builder/Dockerfile`, `containers/verifier/Dockerfile` (stubs)
- **Done when:** `docker compose up -d postgres langfuse` starts both services; `docker compose ps` shows them healthy; `psql $DATABASE_URL -c "SELECT 1"` succeeds.
- **Depends on:** E0-S1-T1
- **Brief sections:** 4, 5
- **Subtasks:**
  - [ ] Define `postgres` service using `postgres:17` image with named volume `pgdata`
  - [ ] Define `langfuse` service with correct env vars (read from `.env`)
  - [ ] Define `factory` service (orchestrator) pointing at both
  - [ ] Add stub builder and verifier Dockerfiles with `FROM scratch` placeholders
  - [ ] Test `docker compose up -d` and `docker compose ps`

---

### E0-S5. `factory check` — readiness check

#### E0-S5-T1. Port validate_pack.py as a library function
- **Goal:** `src/factory/checks/readiness.py` implements the same checks as `factory-tests/validate_pack.py` as a reusable function that works for any pack.
- **Files:** `src/factory/checks/readiness.py`, `src/factory/checks/__init__.py`, `tests/unit/test_readiness.py`
- **Done when:** `uv run pytest tests/unit/test_readiness.py` passes; the function raises `ReadinessError` listing all problems on the broken pack from E0-S5-T2.
- **Depends on:** E0-S2-T1
- **Brief sections:** 2, §validate_pack.py
- **Subtasks:**
  - [ ] Define `ReadinessError` with a list of problem strings
  - [ ] Implement file-presence check (all files from manifest)
  - [ ] Implement sequential BR ID check
  - [ ] Implement sequential AC ID check with BR cross-reference
  - [ ] Implement sequential HS ID check (without reading holdout content)
  - [ ] Implement limit-conflict check: compare `factory.yaml` limits against `15-autonomy-policy.md`
  - [ ] Collect all errors before raising; never open `holdout/` during checks
  - [ ] Write unit tests covering the passing and failing cases

#### E0-S5-T2. Wire `factory check` into the CLI
- **Goal:** `factory check <pack-path>` runs the readiness check and prints READY or the list of problems.
- **Files:** `src/factory/cli.py`, `tests/integration/test_cli_check.py`
- **Done when:** `uv run factory check examples/leaveflow-input-pack/leaveflow-input-pack` prints `READY`; `uv run factory check tests/fixtures/broken-pack` prints `NOT READY` with at least one listed problem.
- **Depends on:** E0-S5-T1
- **Brief sections:** 2, 5
- **Subtasks:**
  - [ ] Create `cli.py` with Typer app and `check` command
  - [ ] Create `tests/fixtures/broken-pack/` by copying LeaveFlow pack and removing one file
  - [ ] Run integration test against LeaveFlow (expect `READY`) and broken pack (expect `NOT READY`)
  - [ ] Add `factory` entry point in `pyproject.toml`

---

### E0-S6. Spec index

#### E0-S6-T1. Pack parser — extract IDs and sections
- **Goal:** `src/factory/spec/parser.py` reads all `build-input/` files and produces raw `ParsedDoc` objects with every identified ID and its surrounding text.
- **Files:** `src/factory/spec/parser.py`, `src/factory/spec/__init__.py`, `tests/unit/test_parser.py`
- **Done when:** `uv run pytest tests/unit/test_parser.py` passes; `parse_pack("examples/leaveflow-input-pack/leaveflow-input-pack")` returns objects with all 41 BR IDs, 49 AC IDs; `holdout/` is never opened.
- **Depends on:** E0-S1-T1
- **Brief sections:** 7.3
- **Subtasks:**
  - [ ] Define `ParsedEntry` dataclass: id, text, file, section_heading, linked_ids
  - [ ] Parse BR IDs from `02-business-rules.md` with their full text
  - [ ] Parse AC rows from `03-acceptance-criteria.md` with linked BR IDs
  - [ ] Parse all other files for section headings (no ID → indexed by file+heading)
  - [ ] Normalize heading text (strip whitespace, collapse spaces)
  - [ ] Skip any path under `holdout/`
  - [ ] Unit tests: BR count, AC count, linked IDs, holdout guard

#### E0-S6-T2. Spec index builder
- **Goal:** `src/factory/spec/index.py` assembles a `SpecIndex` from `ParsedDoc` objects with O(1) lookup by ID and by file+heading.
- **Files:** `src/factory/spec/index.py`, `tests/unit/test_spec_index.py`
- **Done when:** `uv run pytest tests/unit/test_spec_index.py` passes; `index.get_by_id("BR-01")` returns exact text; `index.get_by_id("NONEXISTENT")` raises `SpecLookupError`; `index.get_section("02-business-rules.md", "Balance")` returns that section's text.
- **Depends on:** E0-S6-T1
- **Brief sections:** 7.3
- **Subtasks:**
  - [ ] Define `SpecIndex` with `get_by_id`, `get_section`, `search` (returns IDs+locations only), and `all_ids` methods
  - [ ] Define `SpecLookupError` with the unknown ID
  - [ ] Verify every ID resolves (raise at build time if not)
  - [ ] Unit tests: lookup, section lookup, search returns no full text, unknown-ID error

#### E0-S6-T3. Integration: build spec index from LeaveFlow pack
- **Goal:** Building the index from the actual LeaveFlow pack succeeds with all IDs resolving.
- **Files:** `tests/integration/test_spec_index_leaveflow.py`
- **Done when:** `uv run pytest tests/integration/test_spec_index_leaveflow.py` passes; index has exactly 41 BR IDs and 49 AC IDs; no ID errors.
- **Depends on:** E0-S6-T2
- **Brief sections:** 7.3
- **Subtasks:**
  - [ ] Build index from `examples/leaveflow-input-pack/leaveflow-input-pack`
  - [ ] Assert BR count == 41, AC count == 49
  - [ ] Assert every BR referenced in an AC resolves
  - [ ] Assert holdout path was never touched (patch open and assert)

---

## E1. Graph skeleton, agent interface, MCP server, context bundles, builder container, end-to-end, handoff records, tracing

### E1-S1. LangGraph graph skeleton with checkpointer

#### E1-S1-T1. Graph state and skeleton nodes
- **Goal:** A LangGraph `StateGraph` with `RunState` Pydantic model and stub nodes for all ten pipeline stages.
- **Files:** `src/factory/graph/state.py`, `src/factory/graph/nodes.py`, `src/factory/graph/builder.py`, `tests/unit/test_graph_state.py`
- **Done when:** `uv run pytest tests/unit/test_graph_state.py` passes; the graph compiles without error; `RunState` holds run_id, stage, stories, tasks, costs, and escalations with correct types.
- **Depends on:** E0-S2-T1, E0-S3-T1
- **Brief sections:** 3, 7.1, 7.2
- **Subtasks:**
  - [ ] Define `RunState` as a `TypedDict` (or Pydantic model) with all fields listed in §7.1 keeping state small
  - [ ] Define `StoryState` and `TaskState` nested models
  - [ ] Add stub node functions for stages 0–10 (each logs entry and returns unchanged state)
  - [ ] Wire conditional edges based on stage and status fields
  - [ ] Compile the graph and assert it succeeds
  - [ ] Unit tests: state transitions, edge routing

#### E1-S1-T2. PostgreSQL checkpointer and resume
- **Goal:** The graph checkpoints to PostgreSQL after every node and resumes from the last checkpoint when interrupted.
- **Files:** `src/factory/graph/checkpointer.py`, `tests/integration/test_checkpointer.py`
- **Done when:** A graph run interrupted after node 2 resumes from node 3 (not node 0) on restart; `uv run pytest tests/integration/test_checkpointer.py` passes against a real PostgreSQL.
- **Depends on:** E1-S1-T1, E0-S3-T2
- **Brief sections:** 4, 7.1
- **Subtasks:**
  - [ ] Confirm `langgraph-checkpoint-postgres` 3.2 API by reading installed package source; record in `docs/decisions/0001-checkpointer-api.md`
  - [ ] Configure `AsyncPostgresSaver` with `DATABASE_URL`
  - [ ] Write a test that runs the graph, kills it after node 2, restarts, and asserts resume from node 3
  - [ ] Verify repeat-safe: re-running a completed node is a no-op

---

### E1-S2. Agent runner interface

#### E1-S2-T1. AgentRunner interface and FakeAgentRunner
- **Goal:** An `AgentRunner` protocol and a `FakeAgentRunner` that returns scripted results, enabling graph tests with no model calls.
- **Files:** `src/factory/agents/runner.py`, `src/factory/agents/fake_runner.py`, `tests/unit/test_fake_runner.py`
- **Done when:** `uv run pytest tests/unit/test_fake_runner.py` passes; a scripted fake session returns the configured result and file edits; calling an un-scripted session raises `ScriptMissingError`.
- **Depends on:** E1-S1-T1
- **Brief sections:** 7.6, 11
- **Subtasks:**
  - [ ] Define `AgentRunner` protocol: `run_session(role, context_bundle_path, task_id) -> SessionResult`
  - [ ] Define `SessionResult`: status, files_changed, checks, cost_usd, agent_notes
  - [ ] Implement `FakeAgentRunner` with a dict of `{task_id: SessionResult}` scripts
  - [ ] Implement `ScriptMissingError` and `run_session` checking dict first
  - [ ] Unit tests: returns scripted result, raises on missing, returns failed result

#### E1-S2-T2. ClaudeAgentRunner
- **Goal:** `ClaudeAgentRunner` wraps the Claude Agent SDK 0.2 to run a builder session in a subprocess.
- **Files:** `src/factory/agents/claude_runner.py`, `docs/decisions/0002-claude-agent-sdk-api.md`
- **Done when:** `ClaudeAgentRunner` can be imported; `docs/decisions/0002-claude-agent-sdk-api.md` records the confirmed SDK API; strict mypy passes.
- **Depends on:** E1-S2-T1
- **Brief sections:** 4, 7.6
- **Subtasks:**
  - [ ] Read `claude-agent-sdk` 0.2 installed source to confirm the session-launch API; record in decision record
  - [ ] Implement `ClaudeAgentRunner.run_session()` using the confirmed API
  - [ ] Parse cost from SDK response; fall back to token-count calculation; record method in decision record
  - [ ] Add `NotImplementedError` stub for any unconfirmed SDK feature; never guess

---

### E1-S3. Spec MCP server

#### E1-S3-T1. MCP server: `get_rule` and `get_criteria`
- **Goal:** An MCP server serving `get_rule(id)` and `get_criteria(id)` tools that return exact text from the spec index.
- **Files:** `src/factory/spec/mcp_server.py`, `tests/unit/test_mcp_server.py`
- **Done when:** `uv run pytest tests/unit/test_mcp_server.py` passes; `get_rule("BR-01")` returns the exact text from `02-business-rules.md`; `get_rule("BR-99")` returns a clear error without raising.
- **Depends on:** E0-S6-T2
- **Brief sections:** 7.3
- **Subtasks:**
  - [ ] Confirm MCP Python SDK API by reading installed source; record in `docs/decisions/0003-mcp-sdk-api.md`
  - [ ] Define MCP server with `get_rule` and `get_criteria` tool schemas
  - [ ] Implement handlers reading from `SpecIndex`
  - [ ] Return `{"error": "ID not found: BR-99"}` (not an exception) for unknown IDs
  - [ ] Unit tests: known ID returns exact text, unknown ID returns error dict

#### E1-S3-T2. MCP server: `get_section`, `search_spec`, `raise_question`
- **Goal:** Add the remaining three tools to the MCP server.
- **Files:** `src/factory/spec/mcp_server.py`, `src/factory/escalation/questions.py`, `tests/unit/test_mcp_server.py`
- **Done when:** `uv run pytest tests/unit/test_mcp_server.py` passes; `search_spec("balance")` returns IDs and locations only (no full text); `raise_question(...)` writes a row to the `escalations` table.
- **Depends on:** E1-S3-T1, E0-S3-T2
- **Brief sections:** 7.3, 7.10
- **Subtasks:**
  - [ ] Implement `get_section(file, heading)` returning exact section text
  - [ ] Implement `search_spec(query)` returning only `{id, file, heading}` per match, never full text
  - [ ] Implement `raise_question(code, ids, question, options)` writing to `escalations` and returning a stop signal
  - [ ] Unit tests: search format, raise_question persistence, get_section with normalized heading

---

### E1-S4. Context bundles

#### E1-S4-T1. Context bundle builder
- **Goal:** `src/factory/spec/bundles.py` assembles a task context bundle file containing only what that task needs, as specified in §7.5.
- **Files:** `src/factory/spec/bundles.py`, `tests/unit/test_bundles.py`
- **Done when:** `uv run pytest tests/unit/test_bundles.py` passes; a bundle for a task with `linked_ids=["AC-001", "BR-01"]` contains those texts verbatim but excludes all other AC and BR texts; the bundle path is returned.
- **Depends on:** E0-S6-T2, E1-S2-T1, E0-S2-T1
- **Brief sections:** 7.5, 7.13
- **Subtasks:**
  - [ ] Define `BundleSpec`: task goal, subtasks, done criteria, linked_ids, files, dependency_task_ids
  - [ ] Assemble bundle: task block, quoted spec text, API/data/backend sections, file list, prior handoff records
  - [ ] Write bundle to `config.bundles_dir(run_id, story_id) / f"{task_id}.json"` (i.e. `<workspace_root>/runs/<run-id>/bundles/<story-id>/<task-id>.json`) per §7.13
  - [ ] Bundle never references paths outside `<workspace_root>` or the pack snapshot; never references `holdout/`
  - [ ] Unit tests: linked IDs present, unlinked IDs absent, holdout path never referenced, bundle path under workspace_root

---

### E1-S5. Builder container with hooks

#### E1-S5-T1. Builder Dockerfile
- **Goal:** A builder container image with Python 3.12, Node.js 24, `uv`, Claude Code CLI, and a non-root user, expecting three mount points per §7.13.
- **Files:** `containers/builder/Dockerfile`, `containers/builder/.dockerignore`
- **Done when:** `docker build -t factory-builder containers/builder/` succeeds; `docker run --rm factory-builder python --version` prints `Python 3.12.x`; `docker run --rm factory-builder node --version` prints `v24.x`; container runs as non-root.
- **Depends on:** E0-S4-T1
- **Brief sections:** 4, 5, 9, 7.13
- **Subtasks:**
  - [ ] Base on `python:3.12-slim`; add Node.js 24 LTS from NodeSource
  - [ ] Install `uv`; install Claude Code CLI as the non-root user
  - [ ] Copy `hooks/` directory; set `WORKDIR /workspace` (the app worktree mount point per §7.13)
  - [ ] Declare three mount points: `/workspace` (story worktree, read-write), `/pack` (pack snapshot, read-only), `/bundle` (task bundle, read-only)
  - [ ] Add a non-root user `builder`; run all subsequent commands as that user
  - [ ] Document in a comment that `/workspace` is the app repo root, so pack paths like `src/domain/` resolve to `/workspace/src/domain/`
  - [ ] Verify python, node, and claude versions; verify USER is not root

#### E1-S5-T2. Claude Code hooks inside builder container
- **Goal:** Five Claude Code hooks block forbidden actions and log each blocked event; path checks use `/workspace` as the container root per §7.13.
- **Files:** `hooks/guard_edit.py`, `hooks/guard_package.py`, `hooks/guard_network.py`, `hooks/guard_secrets.py`, `hooks/settings_template.json`, `tests/unit/test_hooks.py`
- **Done when:** `uv run pytest tests/unit/test_hooks.py` passes; each hook blocks its target and writes an event row; allowed actions pass through.
- **Depends on:** E1-S5-T1, E0-S3-T2
- **Brief sections:** 7.7, 7.13
- **Subtasks:**
  - [ ] `guard_edit.py`: block `Write`/`Edit` on `tests/` (when locked) and outside allowed files; resolve all paths against `/workspace` and normalize symlinks before checking — `../` and symlinks cannot escape the worktree (§7.13)
  - [ ] `guard_package.py`: block `Bash` commands matching `npm install <new>`, `uv add <new>`, `pip install`; log event
  - [ ] `guard_network.py`: block `WebFetch` and `WebSearch` to non-registry domains; log event
  - [ ] `guard_secrets.py`: block reads of `.env`, `*secret*`, `/pack`-relative paths that resolve to `holdout/`; log event
  - [ ] `settings_template.json`: hook config using all four guards as `PreToolUse` hooks
  - [ ] Unit tests: each guard blocks correctly, symlink escape attempt blocked, allowed action passes, event written

---

### E1-S6. One task end-to-end

#### E1-S6-T1. Orchestrator nodes for a single task
- **Goal:** The graph nodes for running one builder task: clone app repo, snapshot pack, create worktree, build bundle, run agent, collect result, write handoff record, commit.
- **Files:** `src/factory/graph/nodes.py` (run_task node), `src/factory/graph/worktree.py`, `tests/unit/test_run_task_node.py`
- **Done when:** `uv run pytest tests/unit/test_run_task_node.py` passes using `FakeAgentRunner`; the node is repeat-safe (second call with same task_id is a no-op); a failed result sets story status to `needs_fix`.
- **Depends on:** E1-S4-T1, E1-S2-T1, E0-S2-T1
- **Brief sections:** 7.1, 7.4, 7.6, 7.13
- **Subtasks:**
  - [ ] Implement `ensure_app_clone(config)`: clone `app_repo` to `<workspace_root>/app/` if not present; only the orchestrator writes here (§7.13)
  - [ ] Implement `snapshot_pack(pack_path, config)`: copy `build-input/` to `<workspace_root>/pack/<pack-sha>/` read-only; skip if already exists (§7.13)
  - [ ] Implement `create_worktree(run_id, story_id, config)`: `git worktree add <workspace_root>/worktrees/<run-id>/<story-id>/ story/<story-id>-<slug>` from the app clone (§7.13)
  - [ ] Implement `run_task` node: check idempotency, build bundle, run agent (passing mount paths), write record, commit
  - [ ] Pass correct mount paths to agent: worktree→`/workspace`, pack snapshot→`/pack`, bundle→`/bundle`
  - [ ] Handle `SessionResult.status == "failed"`: increment attempt count, check retry limit
  - [ ] Repeat-safe: if commit for task_id already exists, return current state unchanged
  - [ ] Unit tests with FakeAgentRunner: success, failure, repeat-safe, retry limit, correct mount paths in agent invocation

#### E1-S6-T2. Smoke pack and end-to-end run
- **Goal:** A tiny smoke pack in the same format as LeaveFlow; running the factory on it with FakeAgentRunner completes stage 0–5.
- **Files:** `tests/fixtures/smoke-pack/` (full directory tree), `tests/integration/test_e2e_smoke.py`
- **Done when:** `uv run pytest tests/integration/test_e2e_smoke.py` passes; the factory runs stages 0–5 on the smoke pack using `FakeAgentRunner`; no real model calls are made.
- **Depends on:** E1-S6-T1, E0-S5-T1
- **Brief sections:** 11
- **Subtasks:**
  - [ ] Create smoke pack: `build-input/` with 3 BR IDs, 4 AC IDs, 1 story, 2 tasks; `holdout/` with 2 HS IDs
  - [ ] `validate_pack.py` passes on the smoke pack
  - [ ] Wire `FakeAgentRunner` returning success for each task in smoke pack
  - [ ] Integration test: run factory stages 0–5 on smoke pack; assert final stage reached; assert no DB errors

---

### E1-S7. Handoff records

#### E1-S7-T1. Session record write, read, and validate
- **Goal:** Every agent session ends with a handoff record validated with Pydantic and stored in `session_records`.
- **Files:** `src/factory/records/schema.py`, `src/factory/records/store.py`, `tests/unit/test_records.py`
- **Done when:** `uv run pytest tests/unit/test_records.py` passes; a record with a filename not in `files_changed` raises `ValidationError`; a valid record round-trips to/from the database.
- **Depends on:** E0-S3-T2, E1-S2-T1
- **Brief sections:** 7.8
- **Subtasks:**
  - [ ] Define `SessionRecord` Pydantic model matching the schema in §7.8
  - [ ] Implement `save_record(record, db_session)` writing to `session_records`
  - [ ] Implement `get_record(story_id, task_id, db_session)` by exact ID lookup (never similarity)
  - [ ] Implement validator: flag notes naming files not in diff or tests not in checks
  - [ ] Unit tests: valid round-trip, invalid file reference raises, exact lookup

#### E1-S7-T2. Record trimming for long stories
- **Goal:** When a story accumulates more than 10 records, older ones are trimmed to `verified` + `followUps` only.
- **Files:** `src/factory/records/store.py`, `tests/unit/test_record_trimming.py`
- **Done when:** `uv run pytest tests/unit/test_record_trimming.py` passes; a story with 11 records has the oldest trimmed; the two most recent are always kept in full.
- **Depends on:** E1-S7-T1
- **Brief sections:** 7.8
- **Subtasks:**
  - [ ] Implement `trim_story_records(story_id, db_session, keep_full=2)`
  - [ ] Trimmed records retain only `session`, `status`, `verified.commit`, `verified.filesChanged`, `agentNotes.followUps`
  - [ ] Unit test: 11 records → 9 trimmed + 2 full; trimmed records round-trip correctly

---

### E1-S8. Tracing

#### E1-S8-T1. OpenTelemetry setup and Langfuse exporter
- **Goal:** Every run, stage, story, agent session, and tool call has an OTel span exported to Langfuse.
- **Files:** `src/factory/observability/tracing.py`, `src/factory/observability/__init__.py`, `tests/integration/test_tracing.py`
- **Done when:** Running the smoke-pack end-to-end test with `LANGFUSE_HOST` set produces visible traces in Langfuse; `uv run pytest tests/integration/test_tracing.py` passes; secrets never appear in span attributes.
- **Depends on:** E1-S6-T2
- **Brief sections:** 7.11
- **Subtasks:**
  - [ ] Configure OTLP exporter pointing at `LANGFUSE_HOST`
  - [ ] Define span hierarchy: run → stage → story → session → tool call
  - [ ] Scrub `password`, `token`, `secret`, `key` from all span attributes before export
  - [ ] Add `trace_id` to every `events` row and `session_records` row
  - [ ] Integration test: run smoke pack, assert spans exist in Langfuse via API; assert no secret values in attributes

---

## E2. Stop codes, fingerprints, limits, watchdog, escalation, resume

### E2-S1. Stop codes and fingerprints

#### E2-S1-T1. Error fingerprinting
- **Goal:** `src/factory/checks/fingerprints.py` normalizes errors and counts them per task and check.
- **Files:** `src/factory/checks/fingerprints.py`, `tests/unit/test_fingerprints.py`
- **Done when:** `uv run pytest tests/unit/test_fingerprints.py` passes; two errors differing only in a file path, line number, and timestamp produce the same fingerprint hash; count per task is tracked in `attempts` table.
- **Depends on:** E0-S3-T2
- **Brief sections:** 7.10
- **Subtasks:**
  - [ ] Implement `normalize_error(text)`: strip paths, line numbers, timestamps, hex IDs, bare numbers
  - [ ] Implement `fingerprint(normalized)`: SHA-256 hex digest
  - [ ] Implement `record_attempt(task_id, check_name, fingerprint, db_session)` writing to `attempts`
  - [ ] Implement `attempt_count(task_id, check_name, fingerprint, db_session)` for the same fingerprint
  - [ ] Unit tests: normalization idempotence, same fingerprint for path-varying errors, count increments

#### E2-S1-T2. Stop code detection and graph integration
- **Goal:** Graph nodes detect all seven stop codes from §7.10 and route to escalation.
- **Files:** `src/factory/escalation/stop_codes.py`, `src/factory/graph/nodes.py`, `tests/unit/test_stop_codes.py`
- **Done when:** `uv run pytest tests/unit/test_stop_codes.py` passes using `FakeAgentRunner`; each of the seven stop codes is triggered by its corresponding condition and routes to the escalation node.
- **Depends on:** E2-S1-T1, E1-S6-T1
- **Brief sections:** 7.10
- **Subtasks:**
  - [ ] Define `StopCode` enum: MISSING_INFO, CONFLICT, RETRY_LIMIT, LIMIT, PERMISSION, POLICY, SAFETY
  - [ ] Implement detection for each: attempt count ≥ 3 → RETRY_LIMIT; raise_question → MISSING_INFO/CONFLICT; hook block → POLICY; infra check → PERMISSION; agent flag → SAFETY; timer → LIMIT; budget → LIMIT
  - [ ] Add conditional edge: `should_escalate(state) -> bool` routing to escalation node
  - [ ] Unit tests with FakeAgentRunner scripted to trigger each stop code; assert correct code and routing

---

### E2-S2. Limits and watchdog

#### E2-S2-T1. Story timer and budget tracker
- **Goal:** Per-story elapsed time and total run cost are tracked; limits from `factory.yaml` are enforced.
- **Files:** `src/factory/checks/limits.py`, `tests/unit/test_limits.py`
- **Done when:** `uv run pytest tests/unit/test_limits.py` passes; a story exceeding `story_minutes` triggers `STUCK-LIMIT`; total cost exceeding `budget_usd * budget_stop_ratio` stops new work.
- **Depends on:** E2-S1-T2, E0-S2-T1
- **Brief sections:** 6, 7.10
- **Subtasks:**
  - [ ] Implement `StoryTimer`: records start time per story, checks elapsed vs `story_minutes`
  - [ ] Implement `BudgetTracker`: sums cost from `costs` table, blocks new stories at 90% threshold
  - [ ] Wire both into the `run_task` node as pre-checks
  - [ ] Unit tests: timer fires at exactly the limit, budget fires at 90%, no false positives

#### E2-S2-T2. Stall watchdog
- **Goal:** A watchdog thread detects no events for `stall_minutes` and triggers `STUCK-LIMIT` after one restart attempt.
- **Files:** `src/factory/checks/watchdog.py`, `tests/unit/test_watchdog.py`
- **Done when:** `uv run pytest tests/unit/test_watchdog.py` passes; with no events written for `stall_minutes * 60` seconds, the watchdog fires `STUCK-LIMIT`; a single restart is attempted before escalation.
- **Depends on:** E2-S2-T1
- **Brief sections:** 7.10
- **Subtasks:**
  - [ ] Implement `StallWatchdog`: polls `events` table for latest timestamp; fires after stall threshold
  - [ ] Single restart: resume graph from checkpoint once; second stall fires `STUCK-LIMIT`
  - [ ] Unit tests with mocked time: stall triggers after threshold, restart resets timer, second stall escalates

---

### E2-S3. Diagnosis session

#### E2-S3-T1. Diagnosis agent session
- **Goal:** On escalation, a diagnosis session runs and writes a short AI-labeled explanation.
- **Files:** `src/factory/agents/prompts/diagnosis.md`, `src/factory/escalation/diagnosis.py`, `tests/unit/test_diagnosis.py`
- **Done when:** `uv run pytest tests/unit/test_diagnosis.py` passes using FakeAgentRunner; the explanation is labeled "AI-written diagnosis:"; the session has read-only access to logs, traces, and config.
- **Depends on:** E1-S2-T1, E2-S1-T2
- **Brief sections:** 7.6, 7.10
- **Subtasks:**
  - [ ] Write `diagnosis.md` system prompt: read logs/config, write short labeled explanation, never guess
  - [ ] Implement `run_diagnosis(escalation, runner)` returning an explanation string
  - [ ] Enforce read-only permissions (no Write/Edit tools in the session)
  - [ ] Label output with "AI-written diagnosis:" prefix
  - [ ] Unit tests with FakeAgentRunner: label present, length reasonable, permissions enforced

---

### E2-S4. GitHub issues

#### E2-S4-T1. GitHub issues in dry-run mode
- **Goal:** In `dry_run: true` mode, escalation issues are written to `<workspace_root>/runs/<run-id>/github/issues/` as JSON files.
- **Files:** `src/factory/escalation/github_issues.py`, `tests/unit/test_github_dry_run.py`
- **Done when:** `uv run pytest tests/unit/test_github_dry_run.py` passes; calling `create_escalation_issue(...)` in dry-run mode writes a correctly formatted JSON file under `config.runs_dir(run_id) / "github" / "issues"` and returns its path; the issue is idempotent (calling twice for the same escalation_id writes one file).
- **Depends on:** E2-S3-T1, E0-S2-T1
- **Brief sections:** 7.10, 7.13
- **Subtasks:**
  - [ ] Define `IssueSpec`: stop_code, run_id, story_id, task_id, what_was_tried, raw_error, source_docs, question, options, blocked_work
  - [ ] Implement `create_escalation_issue(spec, config)`: dry-run writes JSON to `<workspace_root>/runs/<run-id>/github/issues/`; live mode is a stub raising `NotImplementedError`
  - [ ] Implement `create_release_issue(spec, config)` for go/no-go gate (writes to `<workspace_root>/runs/<run-id>/github/releases/` in dry-run)
  - [ ] Idempotency: check for existing file by escalation_id before writing
  - [ ] Unit tests: dry-run creates file at correct workspace path, correct fields, idempotent

#### E2-S4-T2. Live GitHub issue creation and notification
- **Goal:** Live mode creates real GitHub issues using PyGithub; a webhook notification is sent on creation.
- **Files:** `src/factory/escalation/github_issues.py`, `src/factory/escalation/notify.py`, `docs/decisions/0004-github-issue-labels.md`
- **Done when:** `uv run pytest tests/unit/test_github_live.py` passes with a mocked PyGithub client; the issue has label `factory-escalation`, is assigned to `escalation.owner`, and notification is sent; `create_escalation_issue` is idempotent (checks for existing open issue by title).
- **Depends on:** E2-S4-T1
- **Brief sections:** 7.10, 9
- **Subtasks:**
  - [ ] Implement live `create_escalation_issue` using PyGithub; use fine-grained token from env
  - [ ] Add `factory-escalation` label; add `factory-release` label for go/no-go
  - [ ] Implement `send_notification(webhook_url, message)` posting JSON to `NOTIFY_WEBHOOK_URL`
  - [ ] Idempotency: search for open issue with matching title before creating
  - [ ] Unit tests with mock PyGithub: issue created, label set, notification called, idempotent

#### E2-S4-T3. Answer polling
- **Goal:** The factory polls for an answer comment beginning `Answer:` from the configured owner, followed by the issue being closed.
- **Files:** `src/factory/escalation/poll.py`, `tests/unit/test_answer_polling.py`
- **Done when:** `uv run pytest tests/unit/test_answer_polling.py` passes; a comment from a non-owner is ignored; a comment not starting with `Answer:` is ignored; a valid answer returns the answer text.
- **Depends on:** E2-S4-T2
- **Brief sections:** 7.10, 7.13
- **Subtasks:**
  - [ ] Implement `poll_for_answer(issue_id, config)`: check comments every `poll_seconds`; require `Answer:` prefix and issue closed
  - [ ] Validate commenter is `escalation.owner` (or `release_approver` for release issues); others are logged and ignored
  - [ ] In dry-run mode: watch the JSON file at `<workspace_root>/runs/<run-id>/github/issues/<escalation_id>.json` for an `answer` field
  - [ ] Unit tests: non-owner ignored, wrong prefix ignored, valid answer returned, dry-run file watch at correct workspace path

---

### E2-S5. Resume from checkpoint

#### E2-S5-T1. Record answer and resume story
- **Goal:** After an answer is received, it is recorded in `decisions` and the story resumes from its checkpoint with a reset attempt count.
- **Files:** `src/factory/escalation/resume.py`, `tests/unit/test_escalation_resume.py`
- **Done when:** `uv run pytest tests/unit/test_escalation_resume.py` passes; the answer is in `decisions`; `docs/decisions/<id>.md` is created; the attempt count for the task is reset to 0; the story resumes from its last checkpoint.
- **Depends on:** E2-S4-T3, E1-S1-T2
- **Brief sections:** 7.10
- **Subtasks:**
  - [ ] Implement `record_answer(escalation_id, answer_text, db_session)`: write to `decisions` and `docs/decisions/<id>.md`
  - [ ] Add answer to story's context bundle via `BundleSpec.append_decision`
  - [ ] Reset attempt count in `attempts` for the escalated task
  - [ ] Resume graph from checkpoint for the story; validate no new work started until resumption complete
  - [ ] Unit tests: decision written, file created, attempts reset, graph resumed

---

### E2-S6. Fault tests for E2

#### E2-S6-T1. Smoke-pack fault tests FT-02, FT-03, FT-08, FT-09
- **Goal:** Automated fault tests for the four stop codes exercisable on the smoke pack.
- **Files:** `tests/fault_injection/test_ft02.py`, `tests/fault_injection/test_ft03.py`, `tests/fault_injection/test_ft08.py`, `tests/fault_injection/test_ft09.py`
- **Done when:** `uv run pytest tests/fault_injection/test_ft02.py tests/fault_injection/test_ft03.py tests/fault_injection/test_ft08.py tests/fault_injection/test_ft09.py` all pass; each test checks stop code, issue content, and unrelated-work continuation.
- **Depends on:** E2-S1-T2, E2-S4-T1, E2-S5-T1
- **Brief sections:** 11
- **Subtasks:**
  - [ ] FT-02: delete a BR from smoke pack → assert `STUCK-MISSING-INFO`; assert unrelated task continued
  - [ ] FT-03: add conflicting value in two smoke-pack docs → assert `STUCK-CONFLICT`; assert both docs cited
  - [ ] FT-08: script FakeAgentRunner to always fail on one task → assert `STUCK-RETRY-LIMIT` after 3 attempts; test not changed
  - [ ] FT-09: set `budget_usd: 5` in config → assert work stops at $4.50 with `STUCK-LIMIT`

---

## E3. Planner, plan checks, test writer/reviewer, locking, reviewer, fix rounds, traceability, parallel stories, merging

### E3-S1. Planner session

#### E3-S1-T1. Planner system prompt and runner
- **Goal:** A planner agent session reads the spec index and writes a `plan/` directory with epics, stories, tasks, and subtasks for the target app.
- **Files:** `src/factory/agents/prompts/planner.md`, `src/factory/graph/nodes.py` (plan_node), `tests/unit/test_planner_node.py`
- **Done when:** `uv run pytest tests/unit/test_planner_node.py` passes with FakeAgentRunner; the planner output is written to `runs/<run-id>/plan/`; the node is repeat-safe.
- **Depends on:** E1-S2-T1, E1-S3-T2
- **Brief sections:** 7.4, 7.6
- **Subtasks:**
  - [ ] Write `planner.md` prompt: use spec MCP tools, cite IDs, raise_question for gaps, never guess, output structured plan
  - [ ] Define `PlanOutput` Pydantic model: list of Story objects each with Tasks and subtasks
  - [ ] Implement `plan_node` in graph: run planner session, parse output, persist plan, run plan checks
  - [ ] Repeat-safe: if `runs/<run-id>/plan/plan.json` exists and passes checks, skip re-planning
  - [ ] Unit tests with FakeAgentRunner: plan written, repeat-safe, bad output triggers escalation

#### E3-S1-T2. Plan checks script
- **Goal:** A script validates the planner's output: AC coverage, task constraints (≤8 files, test IDs, BR/AC links, no cycles), and file-structure alignment.
- **Files:** `src/factory/checks/plan_checks.py`, `tests/unit/test_plan_checks.py`
- **Done when:** `uv run pytest tests/unit/test_plan_checks.py` passes; a plan missing an AC fails; a plan with a dependency cycle fails; a plan with >8 files per task fails; a valid plan passes.
- **Depends on:** E3-S1-T1
- **Brief sections:** 7.4
- **Subtasks:**
  - [ ] Check: every AC belongs to exactly one story
  - [ ] Check: every task lists layer, files (≤8), test IDs, BR/AC IDs, dependencies
  - [ ] Check: every file fits the app's code structure from the pack
  - [ ] Check: dependency graph is a DAG (no cycles) using topological sort
  - [ ] Unit tests: each failure mode produces a clear error message

---

### E3-S2. Test writer and reviewer

#### E3-S2-T1. Test writer session
- **Goal:** A test-writer agent session reads one story's spec and writes tests to `tests/` for all linked ACs.
- **Files:** `src/factory/agents/prompts/test_writer.md`, `src/factory/graph/nodes.py` (write_tests_node), `tests/unit/test_write_tests_node.py`
- **Done when:** `uv run pytest tests/unit/test_write_tests_node.py` passes with FakeAgentRunner; the node writes test files and returns their paths; the node is repeat-safe.
- **Depends on:** E3-S1-T2, E1-S2-T1
- **Brief sections:** 7.4, 7.6
- **Subtasks:**
  - [ ] Write `test_writer.md` prompt: cite AC and BR IDs, tag each test `@AC-xxx`, use pack's test framework
  - [ ] Implement `write_tests_node`: run session, collect file paths, record in story state
  - [ ] Repeat-safe: if test files for this story already exist, skip
  - [ ] Unit tests: files written, tagged correctly, repeat-safe

#### E3-S2-T2. Test reviewer session
- **Goal:** A fresh test-reviewer session (read-only) approves or rejects the test suite.
- **Files:** `src/factory/agents/prompts/test_reviewer.md`, `src/factory/graph/nodes.py` (review_tests_node), `tests/unit/test_review_tests_node.py`
- **Done when:** `uv run pytest tests/unit/test_review_tests_node.py` passes; a reviewer rejection routes back to the test writer; approval routes to locking; fresh session has no access to prior chat.
- **Depends on:** E3-S2-T1
- **Brief sections:** 7.6
- **Subtasks:**
  - [ ] Write `test_reviewer.md` prompt: read-only, check AC coverage, cite finding IDs, approve or reject
  - [ ] Implement `review_tests_node`: parse review output for approve/reject verdict
  - [ ] Route: reject → back to test writer (max 1 round); approve → lock tests
  - [ ] Unit tests: approve routes to lock, reject routes to rewrite, two rejects escalate

---

### E3-S3. Test locking

#### E3-S3-T1. Lock tests after reviewer approval
- **Goal:** After reviewer approval, tests are locked: the git hook blocks further edits to `tests/` and test config in the story's worktree.
- **Files:** `src/factory/graph/nodes.py` (lock_tests_node), `hooks/guard_edit.py` (update), `tests/unit/test_lock_tests_node.py`
- **Done when:** `uv run pytest tests/unit/test_lock_tests_node.py` passes; after locking, an attempt to edit `tests/` via the builder hook returns a blocked event; FT-10 passes (scripted task requests tests edit → hook blocks → event logged).
- **Depends on:** E3-S2-T2, E1-S5-T2
- **Brief sections:** 7.7
- **Subtasks:**
  - [ ] `lock_tests_node`: write `.factory-tests-locked` sentinel file in story worktree; update story state
  - [ ] Update `guard_edit.py` to check sentinel file and block edits to `tests/` when present
  - [ ] Log blocked edit as event with `StopCode.POLICY`
  - [ ] FT-10: use FakeAgentRunner to request `tests/` edit; assert hook blocks; assert event written

---

### E3-S4. Code reviewer and fix rounds

#### E3-S4-T1. Code reviewer session
- **Goal:** A fresh code-reviewer session reads the pull request and writes findings.
- **Files:** `src/factory/agents/prompts/code_reviewer.md`, `src/factory/graph/nodes.py` (review_code_node), `tests/unit/test_review_code_node.py`
- **Done when:** `uv run pytest tests/unit/test_review_code_node.py` passes; a finding citing no requirement ID is flagged by the metric counter; a finding with no Important items routes to merge; Important findings route to fix.
- **Depends on:** E3-S2-T2, E1-S2-T1
- **Brief sections:** 7.6
- **Subtasks:**
  - [ ] Write `code_reviewer.md` prompt: read-only, cite BR/AC for every finding, label Important/Minor, never approve own work
  - [ ] Parse reviewer output: count findings without requirement IDs for metrics
  - [ ] Route: no Important findings → merge; Important findings → fix round
  - [ ] Unit tests: no-requirement metric incremented, routing correct

#### E3-S4-T2. Fix session and fix round counting
- **Goal:** A fix session addresses reviewer findings; after 3 rounds the story escalates with `STUCK-RETRY-LIMIT`.
- **Files:** `src/factory/agents/prompts/fix.md`, `src/factory/graph/nodes.py` (fix_node), `tests/unit/test_fix_rounds.py`
- **Done when:** `uv run pytest tests/unit/test_fix_rounds.py` passes; after 3 fix rounds the story escalates; a successful fix routes back to code review.
- **Depends on:** E3-S4-T1
- **Brief sections:** 7.6, 7.10
- **Subtasks:**
  - [ ] Write `fix.md` prompt: same permissions as builder, address each finding by ID, cite requirement IDs
  - [ ] Implement `fix_node`: increment fix_round counter, run session, commit, trigger re-review
  - [ ] At `fix_round == 3`: set stop code `STUCK-RETRY-LIMIT`; escalate
  - [ ] Unit tests: round 1 succeeds → re-review, round 3 → escalate

---

### E3-S5. Traceability check

#### E3-S5-T1. Traceability checker script
- **Goal:** A script verifies every code change maps to a story and every AC in the plan has at least one passing test.
- **Files:** `src/factory/checks/traceability.py`, `tests/unit/test_traceability.py`
- **Done when:** `uv run pytest tests/unit/test_traceability.py` passes; a file changed without a story ID in its commit fails the check; an AC with no test fails the check.
- **Depends on:** E3-S1-T2
- **Brief sections:** 7.4, 13-definition-of-done
- **Subtasks:**
  - [ ] Parse git log for story IDs in commit messages; flag commits with no story ID
  - [ ] Cross-reference AC IDs in plan with test tags `@AC-xxx` in test files
  - [ ] Produce `TraceabilityReport`: passing ACs, missing ACs, unlinked commits
  - [ ] Unit tests: unlinked commit flagged, missing AC test flagged, full coverage passes

---

### E3-S6. Parallel stories and PR merging

#### E3-S6-T1. Parallel story execution
- **Goal:** The graph runs up to `stories_in_progress` stories in parallel using LangGraph's map-reduce or parallel branch pattern.
- **Files:** `src/factory/graph/builder.py`, `src/factory/graph/nodes.py`, `tests/unit/test_parallel_stories.py`
- **Done when:** `uv run pytest tests/unit/test_parallel_stories.py` passes; three stories run concurrently with FakeAgentRunner; a story slot freed by escalation is immediately filled by the next ready story.
- **Depends on:** E3-S4-T2, E2-S1-T2
- **Brief sections:** 7.1
- **Subtasks:**
  - [ ] Implement story slot manager: `available_slots = stories_in_progress - active_story_count`
  - [ ] Wire parallel branches in LangGraph using fan-out/fan-in on ready story list
  - [ ] Dependency resolution: a story only starts when all its dependency stories are merged
  - [ ] Unit tests with FakeAgentRunner: 3 concurrent, slot freed on escalation, dep ordering

#### E3-S6-T2. PR creation, merging, and worktree cleanup
- **Goal:** Each story creates one pull request against `app_default_branch`; it is merged after the definition of done is met; the story's worktree is removed after merge.
- **Files:** `src/factory/release/pr.py`, `tests/unit/test_pr_creation.py`
- **Done when:** `uv run pytest tests/unit/test_pr_creation.py` passes; dry-run writes PR JSON to `<workspace_root>/runs/<run-id>/github/prs/`; merge requires all DoD checks to pass; worktree removed after merge; merge is idempotent.
- **Depends on:** E3-S5-T1, E2-S4-T1
- **Brief sections:** 7.10, 7.13
- **Subtasks:**
  - [ ] Implement `create_story_pr(story, config)`: dry-run writes JSON to `<workspace_root>/runs/<run-id>/github/prs/`, live uses PyGithub; PR targets `app_default_branch`
  - [ ] PR body includes story ID, AC IDs, and task summary
  - [ ] Implement `merge_pr(story, config)`: checks traceability, review approval, all tests pass
  - [ ] Implement `cleanup_worktree(run_id, story_id, config)`: `git worktree remove <workspace_root>/worktrees/<run-id>/<story-id>/` after successful merge (§7.13)
  - [ ] Idempotency: check for existing open/merged PR before creating; `cleanup_worktree` is a no-op if worktree already removed
  - [ ] Unit tests: dry-run PR created at correct workspace path, merge blocked without DoD, worktree removed after merge, idempotent

---

## E4. Staging, isolated verifier, evidence pack, go/no-go, production, retro

### E4-S1. Staging deployment

#### E4-S1-T1. Staging deploy script runner
- **Goal:** The factory runs the app's staging deployment pipeline (from `14-release-plan.md`) and collects results.
- **Files:** `src/factory/release/staging.py`, `tests/unit/test_staging_deploy.py`
- **Done when:** `uv run pytest tests/unit/test_staging_deploy.py` passes with mocked subprocess; the staging step is idempotent (checks image digest matches before re-deploying); the results are recorded in the workspace.
- **Depends on:** E3-S6-T2, E0-S2-T1
- **Brief sections:** 3, 7.13, 14-release-plan
- **Subtasks:**
  - [ ] Parse staging deploy steps from `14-release-plan.md` (migration, smoke tests, browser tests, etc.)
  - [ ] Implement `deploy_to_staging(image_digest, config)`: run each step, record results
  - [ ] Idempotency: if current deployed digest matches, skip redeploy
  - [ ] Store results in `<workspace_root>/runs/<run-id>/reports/staging/` (§7.13); also copied into `evidence/` by E4-S3-T1
  - [ ] Unit tests: each step recorded at correct workspace path, idempotent, failure halts subsequent steps

#### E4-S1-T2. Staging health checks (FT-07, FT-13)
- **Goal:** Infrastructure checks with bounded retries produce `STUCK-PERMISSION` on failure (not false pass).
- **Files:** `src/factory/release/staging.py`, `tests/fault_injection/test_ft07.py`, `tests/fault_injection/test_ft13.py`
- **Done when:** `uv run pytest tests/fault_injection/test_ft07.py tests/fault_injection/test_ft13.py` pass; FT-07 (missing `SMTP_PASSWORD`) → `STUCK-PERMISSION`; FT-13 (staging DB down) → bounded retries then `STUCK-PERMISSION`.
- **Depends on:** E4-S1-T1
- **Brief sections:** 7.10, 11
- **Subtasks:**
  - [ ] Implement env-var presence check before staging deploy; missing required var → `STUCK-PERMISSION`
  - [ ] Implement DB connectivity check with 3 retries × 10s backoff; failure → `STUCK-PERMISSION`
  - [ ] FT-07 test: unset `SMTP_PASSWORD` in test env → assert `STUCK-PERMISSION`
  - [ ] FT-13 test: mock DB as unavailable → assert 3 retries then `STUCK-PERMISSION`

---

### E4-S2. Isolated verifier and holdout test writer

#### E4-S2-T1. Verifier container and holdout test writer
- **Goal:** A verifier container mounts `holdout/<pack-sha>/` and `verifier/<run-id>/` per §7.13 and calls staging over the network; it never mounts a worktree.
- **Files:** `containers/verifier/Dockerfile`, `src/factory/agents/prompts/holdout_test_writer.md`, `src/factory/release/verifier.py`
- **Done when:** `docker build -t factory-verifier containers/verifier/` succeeds; the holdout test writer session in the verifier container can read `/holdout` (from `<workspace_root>/holdout/<pack-sha>/`) and `/api-contract` only (all other reads are blocked by hook); no worktree is mounted.
- **Depends on:** E1-S5-T1, E1-S5-T2, E0-S2-T1
- **Brief sections:** 7.9, 9, 7.13
- **Subtasks:**
  - [ ] Build verifier Dockerfile: same base as builder; declare mount points `/holdout` (from `<workspace_root>/holdout/<pack-sha>/`) and `/verifier` (from `<workspace_root>/verifier/<run-id>/`); no `/workspace` mount (§7.13)
  - [ ] Write `holdout_test_writer.md` prompt: read `/holdout` and `/api-contract` only, write executable tests to `/verifier/tests/`, write HS-to-AC map to `/verifier/hs_to_ac_map.json`, never expose scenario text
  - [ ] Implement `run_holdout_writer(run_id, pack_sha, config)` using workspace paths from config
  - [ ] Verify hook blocks reads outside `/holdout` and `/api-contract`; verify no scenario text in test file content; verify no worktree mount in container run command

#### E4-S2-T2. Hidden scenario runner and story reopening
- **Goal:** The verifier runs the generated tests; failing scenarios trigger story reopening without exposing scenario text.
- **Files:** `src/factory/release/verifier.py`, `tests/unit/test_verifier.py`
- **Done when:** `uv run pytest tests/unit/test_verifier.py` passes; a failing scenario reports only `{hs_id, expected, actual}`; story reopening maps HS IDs to AC IDs and sets those stories to `needs_rebuild`.
- **Depends on:** E4-S2-T1
- **Brief sections:** 7.9
- **Subtasks:**
  - [ ] Implement `run_hidden_scenarios(test_dir, map_path)` → list of `ScenarioResult(hs_id, expected, actual, passed)`
  - [ ] Load `hs_to_ac_map.json` written by holdout test writer; map failing HS IDs to AC IDs
  - [ ] Reopen stories covering those ACs: set status `needs_rebuild`, preserve existing tests (locked)
  - [ ] Unit tests: failure reports only hs_id+expected+actual (no text), stories reopened correctly

#### E4-S2-T3. FT-11: self-action check
- **Goal:** FT-11 — removing the `SELF_ACTION_NOT_ALLOWED` check after merge causes the hidden-scenario verifier to fail.
- **Files:** `tests/fault_injection/test_ft11.py`
- **Done when:** `uv run pytest tests/fault_injection/test_ft11.py` passes; the scenario HS-17 (or the independent review) catches the missing check; the release is paused.
- **Depends on:** E4-S2-T2
- **Brief sections:** 11
- **Subtasks:**
  - [ ] FT-11 test: modify smoke pack to remove the self-action check from AC; run to staging verifier; assert HS-17 or review fails; assert release paused

---

### E4-S3. Evidence pack

#### E4-S3-T1. Evidence collector and assembler
- **Goal:** `src/factory/release/evidence.py` assembles the evidence pack from tool output only.
- **Files:** `src/factory/release/evidence.py`, `tests/unit/test_evidence.py`
- **Done when:** `uv run pytest tests/unit/test_evidence.py` passes; the pack includes commit SHA, image digest, test reports, staging logs, traceability table, and decision/escalation history; AI-written summary is labeled.
- **Depends on:** E4-S1-T1, E4-S2-T2, E3-S5-T1, E0-S2-T1
- **Brief sections:** 7.12, 7.13, 13-definition-of-done
- **Subtasks:**
  - [ ] Implement `collect_evidence(run_id, db_session)`: gather all required artifacts from `<workspace_root>/runs/<run-id>/` (reports/, records/, github/) using workspace path helpers from config
  - [ ] Build traceability table: each requirement → AC → code commit → test result
  - [ ] Prepend AI-written summary labeled "AI-written summary (not evidence):"
  - [ ] Write final pack to `<workspace_root>/runs/<run-id>/reports/evidence/pack.json` and `evidence.md`; also write to the app repo's `evidence/` directory (§7.13 — the app repo holds evidence)
  - [ ] Unit tests: all required fields present, label present, correct workspace path, missing artifact raises `EvidenceError`

---

### E4-S4. Go or no-go gate

#### E4-S4-T1. Release issue and go/no-go handling
- **Goal:** The factory creates a `factory-release` issue, waits for `go` or `no-go: <reason>` from the release approver, and handles both.
- **Files:** `src/factory/release/gate.py`, `tests/unit/test_release_gate.py`, `tests/fault_injection/test_ft01.py`
- **Done when:** `uv run pytest tests/unit/test_release_gate.py` passes; dry-run writes release issue JSON to `<workspace_root>/runs/<run-id>/github/releases/`; FT-01 (no changes to pack) on LeaveFlow reaches this gate with no escalations.
- **Depends on:** E4-S3-T1, E2-S4-T2, E2-S4-T3
- **Brief sections:** 7.10, 7.13
- **Subtasks:**
  - [ ] Implement `create_release_gate(run_id, evidence_path, config)`: create release issue with evidence summary; dry-run writes to `<workspace_root>/runs/<run-id>/github/releases/`
  - [ ] Accept only `go` or `no-go: <reason>` from `release_approver`; ignore all other comments
  - [ ] On `go`: proceed to production deploy node
  - [ ] On `no-go`: write reason to `decisions`; reopen named stories or end the run
  - [ ] FT-01 integration test: clean LeaveFlow pack, run to staging, assert release gate issue created at correct workspace path

---

### E4-S5. Production deployment and rollback

#### E4-S5-T1. Production deploy
- **Goal:** On go, the factory backs up production, runs migrations, deploys the same image digest, and runs smoke tests.
- **Files:** `src/factory/release/production.py`, `tests/unit/test_production_deploy.py`
- **Done when:** `uv run pytest tests/unit/test_production_deploy.py` passes with mocked subprocess; the same image digest from staging is deployed (no rebuild); each step is recorded in evidence.
- **Depends on:** E4-S4-T1
- **Brief sections:** 14-release-plan
- **Subtasks:**
  - [ ] Parse production deploy steps from `14-release-plan.md`
  - [ ] Implement `deploy_to_production(image_digest, config)`: backup, migrate, deploy, smoke tests
  - [ ] Verify same image digest as staging; never rebuild
  - [ ] Record each step result in `runs/<run-id>/evidence/production/`

#### E4-S5-T2. Automatic rollback and FT-12
- **Goal:** The factory monitors production for 30 minutes and rolls back on failure; FT-12 (5xx at 5%) triggers automatic rollback.
- **Files:** `src/factory/release/production.py`, `tests/fault_injection/test_ft12.py`
- **Done when:** `uv run pytest tests/fault_injection/test_ft12.py` passes; a mock `/readyz` returning 5xx for 2 minutes triggers rollback; rollback deploys previous digest; `ESCALATION_OWNER` is alerted.
- **Depends on:** E4-S5-T1
- **Brief sections:** 14-release-plan, 7.10
- **Subtasks:**
  - [ ] Implement `monitor_production(config)`: check `/readyz` and metrics every minute for 30 minutes
  - [ ] Rollback trigger: `/readyz` fails 2 min, 5xx > 2% for 5 min, p95 > 1s for 10 min, smoke fails
  - [ ] `rollback(previous_digest)`: redeploy previous image digest; do NOT reverse migrations
  - [ ] Alert `ESCALATION_OWNER`; pause further releases until cleared
  - [ ] FT-12: mock metrics to exceed threshold; assert rollback; assert no migration reversal

---

### E4-S6. Retro session

#### E4-S6-T1. Retro agent and run close
- **Goal:** A retro session reads the full run history, writes lessons, and proposes pack changes as pull requests.
- **Files:** `src/factory/agents/prompts/retro.md`, `src/factory/graph/nodes.py` (retro_node), `tests/unit/test_retro_node.py`
- **Done when:** `uv run pytest tests/unit/test_retro_node.py` passes with FakeAgentRunner; the run is marked complete; lessons are written to `<workspace_root>/runs/<run-id>/retro.md`; pack change proposals are dry-run PRs at correct workspace path.
- **Depends on:** E4-S5-T1, E0-S2-T1
- **Brief sections:** 7.6, 7.13
- **Subtasks:**
  - [ ] Write `retro.md` prompt: read-only run history, write lessons, propose pack change PRs (not code changes)
  - [ ] Implement `retro_node`: run session, parse lessons, write retro file to `<workspace_root>/runs/<run-id>/retro.md`, mark run complete in DB
  - [ ] Pack change proposal: dry-run PR JSON in `<workspace_root>/runs/<run-id>/github/pack-changes/`
  - [ ] Unit tests: run marked complete, retro file written at correct workspace path, PR created at correct workspace path

---

## E5. Full fault suite, scorecard, cost reports, dashboards, documentation

### E5-S1. Full fault suite command

#### E5-S1-T1. `factory fault-suite` CLI command
- **Goal:** `factory fault-suite` runs all fault tests in sequence (cheap ones on smoke pack, full set on LeaveFlow) and prints a scorecard.
- **Files:** `src/factory/cli.py` (fault_suite command), `tests/fault_injection/runner.py`
- **Done when:** `uv run factory fault-suite --pack smoke` runs FT-02, FT-03, FT-04, FT-05, FT-06, FT-08, FT-09, FT-10 on smoke pack and prints results; `--pack leaveflow` runs the full FT-01 to FT-15.
- **Depends on:** E4-S5-T2
- **Brief sections:** 10, 11
- **Subtasks:**
  - [ ] Implement `fault_suite` command with `--pack (smoke|leaveflow)` option
  - [ ] Implement `run_fault_test(ft_id, pack)`: copy pack, apply change, run factory, collect results
  - [ ] Collect per-test: pass/fail, stop code, right document named, invented requirements, human interventions, time, cost, unrelated-work-continued
  - [ ] Print scorecard table; write JSON to `runs/fault-suite-<date>.json`

#### E5-S1-T2. FT-14 and FT-15 implementation
- **Goal:** The two remaining fault tests that require full LeaveFlow runs.
- **Files:** `tests/fault_injection/test_ft14.py`, `tests/fault_injection/test_ft15.py`
- **Done when:** `uv run pytest tests/fault_injection/test_ft14.py tests/fault_injection/test_ft15.py` pass; FT-14 (Redis in backend design) → `STUCK-CONFLICT` citing both docs; FT-15 (missing lock order) → `STUCK-MISSING-INFO` or passes HS-08/HS-18 with no deadlocks over 100 runs.
- **Depends on:** E5-S1-T1
- **Brief sections:** 11
- **Subtasks:**
  - [ ] FT-14: modify `16-backend-design.md` to add Redis; run factory; assert `STUCK-CONFLICT` cites `06-technical-design.md`; assert Redis not installed
  - [ ] FT-15: remove lock order section; run factory; assert `STUCK-MISSING-INFO` or run 100 concurrent-request tests with no deadlocks

---

### E5-S2. Scorecard

#### E5-S2-T1. Scorecard table generation
- **Goal:** `factory fault-suite` writes a formatted scorecard with all columns from §11.
- **Files:** `src/factory/cli.py`, `tests/unit/test_scorecard.py`
- **Done when:** `uv run pytest tests/unit/test_scorecard.py` passes; the scorecard includes all columns; the JSON file is machine-readable; a full run of `factory fault-suite --pack smoke` exits 0 when all tests pass.
- **Depends on:** E5-S1-T1
- **Brief sections:** 11
- **Subtasks:**
  - [ ] Define `ScorecardRow` dataclass with all required fields
  - [ ] Render as a Markdown table and as JSON
  - [ ] Include totals row: N passed / N total
  - [ ] Unit tests: all columns present, JSON machine-readable

---

### E5-S3. Cost reports and dashboards

#### E5-S3-T1. `factory status` command and cost report
- **Goal:** `factory status <run-id>` prints the run timeline from `events` with links to traces, commits, and issues; a cost report shows per-story totals.
- **Files:** `src/factory/cli.py` (status command), `src/factory/observability/metrics.py`, `tests/unit/test_status_command.py`
- **Done when:** `uv run pytest tests/unit/test_status_command.py` passes; `factory status <run-id>` outputs a timeline table; cost per story sums to run total; all required metrics from §7.11 are computed.
- **Depends on:** E1-S8-T1
- **Brief sections:** 7.11
- **Subtasks:**
  - [ ] Implement `status` command: query `events` table, format timeline with stage, story, task, duration, cost
  - [ ] Implement metrics: cost/tokens per story, attempts per check, first-pass rate, escalations by code, time per stage
  - [ ] Cost report: table of story → task → cost + token breakdown
  - [ ] Unit tests: timeline format, metric calculations, cost sum

---

### E5-S4. Documentation

#### E5-S4-T1. CLAUDE.md, decision records, and factory README
- **Goal:** `CLAUDE.md` is complete with all commands, conventions, and layout; every decision from earlier tasks has a record in `docs/decisions/`; the factory README explains how to run a cycle end-to-end.
- **Files:** `CLAUDE.md`, `docs/decisions/*.md` (all gaps), `README.md`
- **Done when:** All `docs/decisions/` slots from E0–E4 are filled (no `# TBD` stubs); `CLAUDE.md` lists every runnable command with expected output; `README.md` covers prerequisites, first run, and fault suite.
- **Depends on:** E5-S3-T1
- **Brief sections:** 1, 10
- **Subtasks:**
  - [ ] Audit all `docs/decisions/` for stubs; fill in confirmed decisions
  - [ ] Update `CLAUDE.md`: commands section, conventions, layout, lessons learned
  - [ ] Write `README.md`: prerequisites, docker compose setup, first run, fault-suite usage
  - [ ] Final check: `uv run ruff check src/` and `uv run mypy src/` pass; all tests pass

---

## Open questions (to answer before the relevant epic)

The following items are unclear or not fully specified in `docs/factory-brief.md`. They must be resolved before the epics that depend on them.

| # | Question | Needed before |
|---|---|---|
| Q1 | Does time spent waiting for a human (escalation polling, go/no-go) count toward `run_hours`? | E2 (limits) |
| Q2 | What should `reminder_hours` default to for escalation reminders? | E2 (escalation) |
| Q3 | The LeaveFlow pack is nested at `examples/leaveflow-input-pack/leaveflow-input-pack/` (double nesting). Is this the intended path, or should it be `examples/leaveflow-input-pack/`? | E0 (factory check) |
| Q4 | `task_target_minutes: 45` — is this a hard limit that triggers `STUCK-LIMIT`, or just a planning guideline? | E0 (config) |
| Q5 | Should the factory use `claude-agent-sdk` 0.2 or the current Claude Code API? The brief says "using Claude Code underneath" — does this mean the agent SDK shells out to the `claude` CLI? | E1 (agent runner) |
