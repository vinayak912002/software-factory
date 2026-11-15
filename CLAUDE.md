Before doing anything, read `docs/build-progress.md` and follow section 13.3 of `docs/factory-brief.md`.

# Software Factory — CLAUDE.md

This file is loaded automatically at the start of every session. Follow the instructions above before doing anything else.

## Quick reference

- **Progress log:** `docs/build-progress.md` — start here every session
- **Full brief:** `docs/factory-brief.md` — reference for rules and design
- **Build plan:** `docs/build-plan.md` — epics, stories, tasks, subtasks
- **Decisions:** `docs/decisions/` — one file per decision

## Commands

- Install / sync: `uv sync`
- Lint: `uv run ruff check src/` (format check: `uv run ruff format --check src/`)
- Type check (strict): `uv run mypy src/`
- Tests: `uv run pytest`
- Migrations: `uv run alembic -c src/factory/db/alembic.ini upgrade head` (or `downgrade -1`, `check`); reads `DATABASE_URL` from the environment, else from `./.env`
- New migration: `uv run alembic -c src/factory/db/alembic.ini revision --autogenerate --rev-id NNNN -m <slug>`, then remove the autogen comments and run `ruff format`
- PostgreSQL migration test (opt-in; creates and drops the tables, refuses if they exist): set `FACTORY_TEST_DATABASE_URL`, then `uv run pytest tests/integration`
- The checkpointer tests use the same `FACTORY_TEST_DATABASE_URL`. They create the `checkpoint*` tables if missing and delete only their own threads. Run the graph through `factory.graph.checkpointer.run_async` (a SelectorEventLoop), because psycopg's async mode fails on Windows' default event loop
- Supporting services (Langfuse + LLM proxy; PostgreSQL is the Windows service, not in Compose): `docker compose up -d langfuse llm-proxy`, then `docker compose ps` (all healthy). UI `http://localhost:3000`, proxy `http://localhost:4000/health/readiness`. Values come from `.env` (see `.env.example`).
- Builder image (decision 0031): `docker build -f containers/builder/Dockerfile -t factory-builder .` (repo-root context; `containers/builder/Dockerfile.dockerignore` is the allow-list). Rebuild after changing `src/`, `hooks/`, or `uv.lock`. Opt-in image test: `FACTORY_TEST_BUILDER_IMAGE=factory-builder uv run pytest tests/integration/test_builder_container.py`
- In Git Bash, prefix `docker run` commands that take container paths with `MSYS_NO_PATHCONV=1`, or Git Bash rewrites `/app/...` into a Windows path
- Readiness check (pack + Jira plan): `uv run --env-file .env factory check [<pack-dir>] [--config factory.yaml] [--jira <recording-dir>]`. Prints `READY` (exit 0) or `NOT READY` plus problems (exit 1); config error exits 2. Drift findings (`STUCK-MISSING-INFO`) are listed after the verdict and do not fail it. The pack defaults to `pack_path`, the config to `FACTORY_CONFIG` or `./factory.yaml`, the recording to `jira.recording_dir`
- `tools/jira_mock/` is retired; use `factory check`
- Smoke pack (decision 0035): `uv run --env-file .env factory check tests/fixtures/smoke-pack --config tests/fixtures/smoke-pack/smoke-factory.yaml --jira tests/fixtures/smoke-pack/jira` → `READY`; `uv run python -I tests/fixtures/smoke-pack/factory-tests/validate_pack.py tests/fixtures/smoke-pack` → `READY`; rebuild the recording with `uv run python -I tests/fixtures/smoke-pack/make_recording.py`. End-to-end run of stages 0–5: `uv run pytest tests/integration/test_e2e_smoke.py` (set `FACTORY_TEST_DATABASE_URL` to add the PostgreSQL-checkpointer variant)
- Real pack: the local `factory.yaml` points at `examples/tldr-py-to-rust/tldr-py-to-rust` and its recording `examples/tldr-py-to-rust-jira` (both git-ignored; generator `examples/tldr-py-to-rust-jira.gen.py`). `uv run --env-file .env factory check` must print only `READY`. Decision 0022 has the recording's SHA-256s

## Conventions

_(Filled in as E0 builds them)_

## Repository layout

- `src/factory/` — the package; subpackages follow brief §5 (`graph`, `agents`, `jira`, `rpi`, `spec`, `checks`, `escalation`, `records`, `db`, `observability`, `release`)
- `factory.yaml.example`, `.env.example` — config templates; real `factory.yaml` and `.env` are git-ignored
- `docker-compose.yml`, `containers/` — supporting services; `containers/llm-proxy/config.yaml` is the proxy's model allow-list (must match `models.tiers`); `containers/builder/Dockerfile` is the builder image (decision 0031); `containers/{verifier,factory}/Dockerfile` are stubs
- `src/factory/jira/` — v3 response models (`api_models`), `ReplayTransport` (`transport`), `load_plan` (`plan_loader`); test recordings in `tests/fixtures/jira/` (`valid-recording` for the loader; `ready-recording` and `broken-recording` match `tests/fixtures/ready-pack`)
- `src/factory/checks/` — `readiness` (pack checks) and `plan_checks` (§7.4 rules on a loaded Jira plan; codebase roots from the manifest's "codebase root" sections)
- `src/factory/graph/` — `state` (`RunState` TypedDict of plain JSON values, `validate_run_state`, `new_run_state`), `nodes` (one stub per stage, `NODES`), `builder` (`build_graph`, `compile_graph`, `next_stage` routing), `checkpointer` (`open_checkpointer`, `run_graph` start-or-resume, `run_async`); decisions 0023, 0024
- `src/factory/agents/` — `runner` (`AgentRunner` protocol, `ModelSpec.for_role`, `SessionResult` of plain JSON values), `fake_runner` (`FakeAgentRunner` scripted by `(task_id, role, attempt)`, `FakeSession` for file edits, `ScriptMissingError`); decision 0025. `openhands_runner` (`OpenHandsAgentRunner`: one proxy session key per session, `SessionExecutor` seam with `InProcessExecutor` for inside the builder container and a `BuilderContainerExecutor` stub, cost from SDK metrics or computed, `cost_mismatch` events), `proxy_keys` (`ProxyAdminClient`: issue, revoke, spend; `ProxyUnavailableError` = STUCK-PERMISSION); decision 0026. Test doubles in `tests/unit/fake_proxy.py` (local HTTP stand-in for the proxy key API). The SDK is imported lazily; set `OPENHANDS_SUPPRESS_BANNER=1` to hide its banner
- `src/factory/agents/builder_image.py` — the builder container's fixed paths as plain strings (`WORKSPACE`, `PACK`, `BUNDLE`, `QUESTIONS`, `GUARD_POLICY`=`/bundle/guard-policy.json`, `PYTHON`=`/opt/factory/.venv/bin/python`, `HOOKS`=`/opt/factory/hooks`, `USER`=`builder`, `IMAGE`) and `spec_server_config()`; decision 0031. The image's runtime and hooks are root-owned and read-only to `builder`
- `src/factory/spec/` — `parser` (`parse_pack`), `index` (`SpecIndex`, `build_spec_index`), `mcp_server` (`create_spec_server(index, recorder=None)` → MCP 2.x `MCPServer` with `get_rule`/`get_criteria`/`get_section`/`search_spec`/`raise_question`; `python -m factory.spec.mcp_server --pack <dir> [--questions-dir D]` serves stdio, and `raise_question` writes one JSON file per question to `D`; `spec_mcp_config(pack, python=, questions_dir=)` for `OpenHandsAgentRunner(mcp_config=)`); decisions 0027, 0028, 0029. MCP 2.x has no `FastMCP`; agents see only the tool's text block
- `src/factory/spec/bundles.py` — `BundleSpec` (`from_task(task, test_log_path=, handoff_records=)`), `BundleBuilder(config, index, run_id, answers=)` with `research`/`plan(note)`/`critique(plan)`/`implement(plan, findings)` each returning the written path `bundles_dir(run, story)/<task>.<step>.json`; `base(spec)`; `BundleError.problems`. Design sections and engineering rules come from `factory.yaml` `bundles` (decision 0030); a research note cites with `ids` and `sections`
- `src/factory/escalation/` — `questions`: `validate_question`, `QUESTION_STOP_CODES`; in the container `file_recorder(dir)` writes `<escalation-id>.json`; after the session the factory runs `import_questions(questions_dir(config.rpi_dir(...)), session_factory, QuestionContext, is_known_id)`, which re-checks each file and writes open `escalations` rows (idempotent); `record_question`/`database_recorder` write directly; decisions 0028, 0029
- `hooks/` — the five guard shims (`guard_edit`, `guard_package`, `guard_network`, `guard_secrets`, `guard_tests_run`), copied into the builder image at `/opt/factory/hooks`; only exit code 2 blocks
- `src/factory/agents/guard_checks.py` — `GuardPolicy` and the five pure checks (`check(guard, policy, tool_name, tool_input)`, shell reading in `shell_steps`); `src/factory/agents/guards.py` — `guard_hook_config()` (PreToolUse hooks, one `/regex/` matcher per guard), `run_hook`, `policy_for_role`/`write_policy` (policy at `builder_image.GUARD_POLICY` = `/bundle/guard-policy.json`), `guard_blocks_from_events` → `ExecutionOutcome.guard_blocks` → runner `guard_blocked` events; decision 0032
- `src/factory/graph/worktree.py` — `ensure_app_clone(config)` (`app_repo` = `owner/repo`, git URL, or absolute path; an empty source gets a local empty commit), `snapshot_pack(pack_path, config)` → `<ws>/pack/<pack-sha>/` holding `build-input/` read-only (`pack_sha`), `create_worktree(run, story, config, summary=)` on `story/<id>-<slug>`; all repeat-safe, `WorkspaceError`; decision 0033
- `src/factory/rpi/test_runner.py` — `run_task_tests(task, config, run_id=, worktree=, pack_snapshot=, label=, executor=, fingerprinter=)` → `TestRunResult` (per test ID and check, log at `logs_dir(run)/<story>/<task>.<label>.log`, `to_json()`); commands from `factory.yaml` `test_runner`; one `docker run --read-only` per command (`DockerExecutor`, `docker_run_args`); test names contain `filter_name(test_id)` = `ac_007__unit__`; host mode only; decision 0033
- `src/factory/rpi/` — `schemas` (`ResearchNote`, `ImplementationPlan`, `CritiqueVerdict`, `CRITIC_BLOCK_CODES`); `nodes` (`RpiState`/`new_rpi_state`/`validate_rpi_state`, `RpiContext` seams, `make_rpi_nodes(ctx)`, `check_research_note`, `check_plan_structure`, `is_high_risk`, `OwnerApproval` stub for E2-S4); `reviews` (`database_verdict_sink` → `plan_reviews`). The graph is `factory.graph.builder.compile_rpi_graph(make_rpi_nodes(ctx), checkpointer=)`; each node sets `next_step`, checked against `RPI_ROUTES`. Session records are `rpi_dir/<step>-<n>.json` and are reused on rerun; decision 0034
- `tests/fixtures/smoke-pack/` — the smoke pack (§11): `build-input/` (3 BRs, 4 ACs), `holdout/` (2 HS), `factory-tests/validate_pack.py`, `jira/` (project `SMOKE`: story `SMOKE-2`, tasks `SMOKE-3` and high-risk `SMOKE-4` blocked by it), `smoke-factory.yaml`, `make_recording.py`. `tests/integration/test_e2e_smoke.py` wires stages 0–5 from the real parts (`SmokeFactory`), compiles the stage graph with `interrupt_after=["build"]`, and runs each task's chain on thread `<run-id>:<task-key>`; decision 0035
- `src/factory/records/` — `schema` (`SessionRecord` with `verified` (`Verified`) and `agentNotes` (`AgentNotes`), camelCase on the wire, `to_json()`; session name `<run-uuid>/<story>/<task or ->/<role>/<attempt>` via `session_name`/`parse_session`; validation raises when a note names a file not in `filesChanged` or a `@AC` tag not in `tests`, `unverified_references` lists them), `store` (`save_record(record, db_session)` resolves run/story/task, flushes only, idempotent, `RecordConflictError`/`RecordStoreError`; `get_records(story_id, task_id, db_session)` exact match on UUIDs, `task_id=None` = story-level only, in save order by `session_records.seq`; `trim_story_records(story_id, db_session, keep_full=2)` trims all but the newest 2 once a story has more than `TRIM_AFTER`=10; trimmed rows are read with `schema.trimmed_record`, which skips only the reference check); decisions 0036, 0040
- `src/factory/observability/events.py` — `record_event`, `database_event_sink(session_factory, EventContext)` (an `on_event` sink writing `events` rows)
- `tools/jira_mock/` — retired interim Jira recording checker (reference only)
- `scripts/session_start.py` — session-start hook

## Lessons learned

_(Added the first time each mistake recurs)_
