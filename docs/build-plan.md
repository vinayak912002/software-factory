# Build plan

This plan covers all six epics for building the software factory. Each task is self-contained: it can be completed using only the progress log, this plan entry, the listed brief sections, and the code already in the repository.

---

## Done-criteria coverage table

| Done criterion (§12.3) | Covered by task(s) |
|---|---|
| `factory check` passes on the input pack | E0-S5-T2 |
| `factory check` fails correctly on a broken copy | E0-S5-T2 |
| `factory check` passes on the input pack with its Jira recording | E0-S7-T3 |
| `factory check` fails correctly on a broken Jira plan | E0-S7-T2 |
| Unit tests pass (E0) | E0-S6-T3, E0-S7-T2 |
| One smoke-pack task runs through research, plan, critique, implement, and the test runner in a container | E1-S6-T3 |
| Full trace appears in Langfuse | E1-S8-T1 |
| Test killed mid-run resumes correctly | E1-S1-T2 |
| Fake-agent tests cover every stop code | E2-S1-T2 |
| Fake-agent tests cover every critique verdict | E1-S6-T2, E2-S1-T2 |
| Jira status file reflects every task state change in a smoke run | E2-S7-T1 |
| Smoke-pack FT-02 passes | E2-S6-T1 |
| Smoke-pack FT-03 passes | E2-S6-T1 |
| Smoke-pack FT-08 passes | E2-S6-T1 |
| Smoke-pack FT-09 passes | E2-S6-T1 |
| Smoke pack builds fully with no human input | E3-S7-T2 |
| Smoke-pack FT-04 passes | E3-S7-T2 |
| Smoke-pack FT-05 passes | E3-S7-T2 |
| Smoke-pack FT-06 passes | E3-S7-T2 |
| Smoke-pack FT-10 passes | E3-S3-T1 |
| FT-01 on the smoke pack reaches go or no-go | E4-S4-T1 |
| FT-01 on the input pack reaches go or no-go, its escalations resolved by people (decision 0117) | E4-S4-T2 |
| FT-07 passes | E4-S1-T2 |
| FT-11 passes | E4-S2-T3 |
| FT-12 passes | E4-S5-T2 |
| FT-13 passes | E4-S1-T2 |
| FT-01 to FT-15 all pass (FT-01 as the pack defines it: no escalation; decision 0117) | E5-S1-T2 |
| Scorecard generated | E5-S2-T1 |
| The factory runs a cycle with no Claude session (`factory run`) | E5-S6-T1 (plan change, decision 0111) |
| One versioned API serves every view and action a dashboard needs | E5-S6-T2, E5-S6-T3 (plan change, decision 0111) |
| The smoke pack runs Phase A (design) to an owner-approved middle layer | E6-S3-T1, E6-S5-T1 (plan change, decision 0145) |
| Phase B builds the smoke pack from the approved snapshot only (no pack access); design fault tests pass | E6-S4-T1, E6-S5-T1 (plan change, decision 0145) |

---

## E0. Repo skeleton, config, database, Docker, `factory check`, spec index

### E0-S1. Python project skeleton

#### E0-S1-T1. Initialize uv project and source layout
- **Goal:** A working Python 3.12 package with the full directory skeleton, linting, and type checking.
- **Files:** `pyproject.toml`, `uv.lock`, `src/factory/__init__.py`, `src/factory/py.typed`, `.gitignore`, `.env.example`, `factory.yaml.example`, `README.md`
- **Done when:** `uv run python -c "import factory; print('ok')"` prints `ok`; `uv run ruff check src/` and `uv run mypy src/` both pass with zero errors.
- **Depends on:** _(none — first task)_
- **Brief sections:** 4, 5, 6, 7.13, 7.16
- **Subtasks:**
  - [x] Create `pyproject.toml` with Python 3.12, `uv`, `ruff`, `mypy` (strict), `pytest`, and the section-4 runtime dependencies at pinned versions — agent workers are `openhands-sdk` 1.x (not `claude-agent-sdk`); pin the exact latest 1.x release and record it
  - [x] Create the `src/factory/` tree with empty `__init__.py` files matching the layout in §5, including `jira/` and `rpi/`
  - [x] Extend the existing `.gitignore` (which already ignores `examples/`) to cover Python, uv, mypy, pytest, Docker, editor artifacts, `runs/`, and `.factory-workspace/` (§7.13 — these are runtime-only and must never be committed)
  - [x] Create `.env.example` listing every env var from §6, with `host`-mode local defaults (`LLM_PROXY_URL=http://localhost:4000`, `DATABASE_URL` on `localhost:5432`) and a comment giving the `container`-mode values (decision 0008)
  - [x] Create `factory.yaml.example` with the full template from §6, including `app_default_branch`, `workspace_root: ./.factory-workspace`, `runtime.orchestrator: host`, `jira`, `models`, `plan_checks.allowed_root_files` (empty in the example; decision 0011), `critique`, and `limits.task_budget_usd`
  - [x] Run `uv lock` and commit `uv.lock`
  - [x] Verify ruff and strict mypy pass on the empty package

---

### E0-S2. Config module

#### E0-S2-T1. Load factory.yaml and environment variables
- **Goal:** `config.py` validates `factory.yaml` and env vars at startup and raises clear errors for missing values.
- **Files:** `src/factory/config.py`, `tests/unit/test_config.py`
- **Done when:** `uv run pytest tests/unit/test_config.py` passes; a config missing `LLM_PROXY_URL` or `LLM_PROXY_ADMIN_KEY` raises a `ConfigError`; the factory's config never requires or reads `ANTHROPIC_API_KEY` (only the proxy holds it); the §6 template loads, including `reminder_hours: 0.5` (a positive number, fractions allowed; decision 0013), `task_budget_usd: 2.00`, and each tier's `max_turns`; `config.workspace_root` resolves correctly; `config.model_for("critic")` returns the strong tier; a role mapped to an unknown tier raises `ConfigError`.
- **Depends on:** E0-S1-T1
- **Brief sections:** 6, 7.13, 7.14, 7.16
- **Subtasks:**
  - [x] Define `FactoryConfig` Pydantic model matching `factory.yaml` schema, including `app_repo`, `app_default_branch`, `workspace_root` (§7.13), `jira` (§7.14), `models` and `critique` (§7.16), `plan_checks` (§7.4, decision 0011), and `llm_proxy` (§7.17)
  - [x] `runtime.orchestrator` accepts `host` (default) or `container`; any other value raises `ConfigError` (decision 0008)
  - [x] `workspace_root` defaults to `./.factory-workspace` (resolved against the config file's folder, built with `pathlib` so it works on Windows and Linux); in tests override to a temp dir; expose helper `config.runs_dir(run_id)`, `config.worktrees_dir(run_id)`, `config.bundles_dir(run_id, story_id)`, `config.rpi_dir(run_id, story_id, task_id)`, `config.jira_dir(run_id)`, `config.holdout_dir()`, `config.verifier_dir(run_id)` returning `Path` objects under `workspace_root`
  - [x] Expose `config.model_for(role, replan=False)` returning the tier's model, effort, max_turns, and prices; `replan=True` for `implementer` returns `implementer_replan_tier`; validate every role in §7.6 maps to a defined tier
  - [x] Load from a file path (default `factory.yaml`, override via `FACTORY_CONFIG` env var)
  - [x] Validate all required env vars; collect all errors before raising
  - [x] Expose `get_config()` as a cached singleton
  - [x] Write unit tests: valid config, missing required env var, bad yaml, fractional reminder_hours, zero or negative reminder_hours rejected, workspace path helpers return correct subpaths

---

### E0-S3. Database models and migrations

#### E0-S3-T1. SQLAlchemy models for all factory tables
- **Goal:** All ten factory tables as SQLAlchemy 2 mapped classes, with correct types and constraints.
- **Files:** `src/factory/db/models.py`, `src/factory/db/__init__.py`
- **Done when:** `uv run python -c "from factory.db.models import Run, Story, Task; print('ok')"` prints `ok`; strict mypy passes.
- **Depends on:** E0-S1-T1
- **Brief sections:** 7.2
- **Subtasks:**
  - [x] Define `Base` with `MetaData` naming conventions
  - [x] Define `Run`, `Story`, `Task`, `Attempt`, `Event`, `SessionRecord`, `Escalation`, `Decision`, `Cost`, `PlanReview` models; `Story` and `Task` carry `jira_key`; `Task` carries `risk`; `PlanReview` holds task, round, reviewer (`critic` or `owner`), verdict (`pass`/`revise`/`block`), findings, and stop code
  - [x] Use UUID primary keys, `timestamptz` via `DateTime(timezone=True)`, enums as `sqlalchemy.Enum`
  - [x] Add `__repr__` for debugging; verify mypy --strict passes

#### E0-S3-T2. Alembic setup and initial migration
- **Goal:** Alembic is configured and an `init` migration creates all ten tables from `models.py`.
- **Files:** `src/factory/db/alembic.ini`, `src/factory/db/env.py`, `src/factory/db/migrations/versions/0001_init.py`, `src/factory/db/session.py`
- **Done when:** `uv run alembic -c src/factory/db/alembic.ini upgrade head` against a local test PostgreSQL instance creates all tables; `uv run alembic downgrade -1` drops them cleanly.
- **Depends on:** E0-S3-T1
- **Brief sections:** 7.2
- **Subtasks:**
  - [x] Decision 0014: change the FKs from `events`, `costs`, `escalations`, `session_records` to `runs`/`stories`/`tasks` to `ON DELETE RESTRICT` in `models.py`; unit test that deleting a parent with audit rows fails
  - [x] Configure `alembic.ini` and `env.py` to read `DATABASE_URL` from env
  - [x] Generate `0001_init.py` migration covering all ten models
  - [x] Add `session.py` with `get_engine()` and `get_session_factory()` helpers
  - [x] Test upgrade and downgrade against a local PostgreSQL 17 instance

---

### E0-S4. Docker Compose

#### E0-S4-T1. docker-compose.yml with Langfuse and the LLM proxy
- **Goal:** `docker compose up` starts Langfuse and the LLM proxy as containers on the owner's machine. PostgreSQL is not in Compose: the factory and Langfuse use the owner's Windows service `postgresql-x64-17` (decision 0015). A `host`-mode factory reaches PostgreSQL, Langfuse, and the proxy over `localhost` (decision 0008).
- **Files:** `docker-compose.yml`, `containers/builder/Dockerfile`, `containers/verifier/Dockerfile` (stubs)
- **Done when:** `docker compose up -d langfuse llm-proxy` starts both (plus any Langfuse stores they need); `docker-compose.yml` has no PostgreSQL service; `docker compose ps` shows them healthy and every published port bound to `127.0.0.1` only; Langfuse is connected to the `langfuse` database on the Windows service (its UI answers at `http://localhost:3000`); from the host, `psql $DATABASE_URL -c "SELECT 1"` succeeds against the Windows service and the proxy's health endpoint answers at `http://localhost:4000`; a container on `builder-net` cannot connect to `host.docker.internal:5432`, or the result is raised as an open question (decision 0015); only the `llm-proxy` service has `ANTHROPIC_API_KEY` in its environment; `docker compose up` without the `container` profile does not start the `factory` service.
- **Depends on:** E0-S1-T1
- **Brief sections:** 4, 5, 6, 7.17
- **Subtasks:**
  - [x] Ask the owner to create role and database `langfuse` on the Windows service; set `pg_hba.conf` (only `127.0.0.1/32`, `::1/128`, and the Docker Desktop subnet, `scram-sha-256`) and a Windows Firewall rule blocking inbound 5432 from elsewhere; find the source address Docker Desktop containers use and record it in the setup notes (decision 0015) — done; containers arrive from `127.0.0.1`, so no subnet entry; owner dropped the firewall rule (decision 0018)
  - [x] Pin a Langfuse image version; confirm from its docs which stores it needs besides PostgreSQL (v3: ClickHouse, Redis, blob store) and add those as Compose services with no published ports — Langfuse 4.70.1, same stores as v3 (decision 0016)
  - [x] Define `langfuse` service with correct env vars (read from `.env`); its `DATABASE_URL` points at `host.docker.internal:5432/langfuse`
  - [x] Pin a LiteLLM Proxy image version (approved 2026-11-12, decision 0007); confirm its config, health, admin-key, and per-key spend-limit APIs from its docs for that version; record in `docs/decisions/NNNN-litellm-proxy-api.md` (next free number) — v1.108.8-lts, decision 0017; LiteLLM's own `litellm` database on the Windows service (owner)
  - [x] Define `llm-proxy` service: pinned image, model allow-list from `models.tiers`, `ANTHROPIC_API_KEY` passed to this service only; attach it to an internal `builder-net` network for builder and verifier containers
  - [x] Publish Langfuse and `llm-proxy` ports on `127.0.0.1` only (e.g. `127.0.0.1:4000:4000`), so a `host`-mode orchestrator reaches them on `localhost` and nothing is reachable from the network
  - [x] Define `factory` service (orchestrator, `container` mode) under the Compose profile `container`, pointing at Langfuse and the proxy by service name and at PostgreSQL by `host.docker.internal:5432` (decision 0015); it gets `LLM_PROXY_URL=http://llm-proxy:4000` and `LLM_PROXY_ADMIN_KEY`, never `ANTHROPIC_API_KEY`
  - [x] Add stub builder and verifier Dockerfiles with `FROM scratch` placeholders
  - [x] Test `docker compose up -d` and `docker compose ps`; test that a `builder-net` container cannot reach `host.docker.internal:5432`

---

### E0-S5. `factory check` — readiness check

#### E0-S5-T1. Port validate_pack.py as a library function
- **Goal:** `src/factory/checks/readiness.py` implements the same checks as `factory-tests/validate_pack.py` as a reusable function that works for any pack.
- **Files:** `src/factory/checks/readiness.py`, `src/factory/checks/__init__.py`, `tests/unit/test_readiness.py`
- **Done when:** `uv run pytest tests/unit/test_readiness.py` passes; the function raises `ReadinessError` listing all problems on the broken pack from E0-S5-T2.
- **Depends on:** E0-S2-T1
- **Brief sections:** 2, §validate_pack.py
- **Subtasks:**
  - [x] Define `ReadinessError` with a list of problem strings
  - [x] Implement file-presence check (all files from manifest)
  - [x] Implement sequential BR ID check
  - [x] Implement sequential AC ID check with BR cross-reference
  - [x] Implement sequential HS ID check (without reading holdout content)
  - [x] Implement limit-conflict check: compare `factory.yaml` limits against `15-autonomy-policy.md`
  - [x] Collect all errors before raising; never open `holdout/` during checks
  - [x] Write unit tests covering the passing and failing cases

#### E0-S5-T2. Wire `factory check` into the CLI
- **Goal:** `factory check <pack-path>` runs the readiness check and prints READY or the list of problems.
- **Files:** `src/factory/cli.py`, `tests/integration/test_cli_check.py`
- **Done when:** `uv run factory check <pack-path>` prints `READY` on the input pack; `uv run factory check tests/fixtures/broken-pack` prints `NOT READY` with at least one listed problem.
- **Depends on:** E0-S5-T1
- **Brief sections:** 2, 5
- **Subtasks:**
  - [x] Create `cli.py` with Typer app and `check` command
  - [x] Create `tests/fixtures/broken-pack/` by copying the smoke pack and removing one file (the smoke pack doesn't exist yet, so this is a copy of the synthetic `tests/fixtures/ready-pack/`; owner, 2026-11-14)
  - [x] Run integration test against the input pack (expect `READY`) and broken pack (expect `NOT READY`)
  - [x] Add `factory` entry point in `pyproject.toml`

---

### E0-S6. Spec index

#### E0-S6-T1. Pack parser — extract IDs and sections
- **Goal:** `src/factory/spec/parser.py` reads all `build-input/` files and produces raw `ParsedDoc` objects with every identified ID and its surrounding text.
- **Files:** `src/factory/spec/parser.py`, `src/factory/spec/__init__.py`, `tests/unit/test_parser.py`
- **Done when:** `uv run pytest tests/unit/test_parser.py` passes; `parse_pack(<pack-path>)` returns objects with all BR IDs and AC IDs declared in the pack; `holdout/` is never opened.
- **Depends on:** E0-S1-T1
- **Brief sections:** 7.3
- **Subtasks:**
  - [x] Define `ParsedEntry` dataclass: id, text, file, section_heading, linked_ids
  - [x] Parse BR IDs from `02-business-rules.md` with their full text (any `build-input/` file that defines them; file names are not hard-coded)
  - [x] Parse AC rows from `03-acceptance-criteria.md` with linked BR IDs (same: by definition pattern, not file name)
  - [x] Parse all other files for section headings (no ID → indexed by file+heading)
  - [x] Normalize heading text (strip whitespace, collapse spaces)
  - [x] Skip any path under `holdout/`
  - [x] Unit tests: BR count, AC count, linked IDs, holdout guard

#### E0-S6-T2. Spec index builder
- **Goal:** `src/factory/spec/index.py` assembles a `SpecIndex` from `ParsedDoc` objects with O(1) lookup by ID and by file+heading.
- **Files:** `src/factory/spec/index.py`, `tests/unit/test_spec_index.py`
- **Done when:** `uv run pytest tests/unit/test_spec_index.py` passes; `index.get_by_id("BR-01")` returns exact text; `index.get_by_id("NONEXISTENT")` raises `SpecLookupError`; `index.get_section("02-business-rules.md", "Balance")` returns that section's text.
- **Depends on:** E0-S6-T1
- **Brief sections:** 7.3
- **Subtasks:**
  - [x] Define `SpecIndex` with `get_by_id`, `get_section`, `search` (returns IDs+locations only), and `all_ids` methods
  - [x] Define `SpecLookupError` with the unknown ID
  - [x] Verify every ID resolves (raise at build time if not)
  - [x] Unit tests: lookup, section lookup, search returns no full text, unknown-ID error

#### E0-S6-T3. Integration: build spec index from input pack
- **Goal:** Building the index from the actual input pack succeeds with all IDs resolving.
- **Files:** `tests/integration/test_spec_index_pack.py`
- **Done when:** `uv run pytest tests/integration/test_spec_index_pack.py` passes; index has all BR IDs and AC IDs declared in the pack; no ID errors.
- **Depends on:** E0-S6-T2
- **Brief sections:** 7.3
- **Subtasks:**
  - [x] Build index from the pack path set in `factory.yaml`
  - [x] Assert every BR referenced in an AC resolves
  - [x] Assert holdout path was never touched (patch open and assert)

---

### E0-S7. Jira plan input

#### E0-S7-T1. Jira Cloud v3 models, replay transport, and plan loader
- **Goal:** `src/factory/jira/` reads a recording of Jira Cloud REST v3 responses (§7.14, decision 0010) through a replay transport and loads it into typed Epic, Story, Task, and checklist objects, using the same parsing code a live HTTP transport will use later.
- **Files:** `src/factory/jira/__init__.py`, `src/factory/jira/api_models.py`, `src/factory/jira/transport.py`, `src/factory/jira/plan_loader.py`, `tests/unit/test_jira_plan_loader.py`, `tests/fixtures/jira/valid-recording/`
- **Done when:** `uv run pytest tests/unit/test_jira_plan_loader.py` passes; the valid recording loads across two search pages; the replay transport fails on any request with no matching recorded exchange; a recording with a task missing its AC IDs field, a sub-task whose parent is an Epic, an unsupported `hierarchyLevel`, a custom field name missing from `/field`, a `Blocks` link stored on only one issue, or a dangling link raises `JiraPlanError` listing every problem.
- **Depends on:** E0-S2-T1
- **Brief sections:** 2, 6, 7.4, 7.14
- **Subtasks:**
  - [x] Re-confirm the v3 shapes used (search/jql page, IssueBean, IssueLink, LinkedIssue, issue type `hierarchyLevel`, field list, select and labels custom fields, ADF nodes) against Atlassian's current OpenAPI spec and ADF docs; record what was confirmed in decision 0010 or a new record (rule 1.4)
  - [x] Pydantic models of the v3 response shapes (`SearchJqlPage`, `Issue`, `IssueFields`, `IssueLink`, `LinkedIssue`, `IssueType`, `FieldDetails`); ignore unknown fields so real responses still validate
  - [x] `JiraTransport` interface with `ReplayTransport` (matches method, path, and query exactly against `recording.json`); no HTTP transport in the MVP
  - [x] Paginate `GET /rest/api/3/search/jql` by `nextPageToken` until `isLast`; guard against a repeated token
  - [x] Resolve custom field IDs by name from `GET /rest/api/3/field` using `jira.custom_fields`; select fields give `.value`, labels fields give a list, and `null` means empty
  - [x] Map levels by `hierarchyLevel` (1 epic, 0 story, −1 task); checklist items from the `bulletList` under the "Checklist" heading in the ADF description
  - [x] Dependencies from `Blocks` links (by `type.name`) where the task holds the other issue as `inwardIssue`; check each link is stored on both issues
  - [x] Parse test IDs as `@AC-xxx` or `@AC-xxx:<slice>` (slice: lowercase letters, digits, hyphens); reject any other form; a `null` Business rules field is an empty list (decision 0011)
  - [x] Define `JiraPlanError` collecting all problems before raising; treat all text and ADF as data
  - [x] Unit tests: valid recording, each structural failure, unmatched request, pagination, error lists all problems

#### E0-S7-T2. Plan checks and `factory check` on the Jira plan
- **Goal:** `src/factory/checks/plan_checks.py` runs the §7.4 plan checks on a loaded Jira plan, and `factory check` runs them alongside the pack checks.
- **Files:** `src/factory/checks/plan_checks.py`, `src/factory/cli.py`, `tests/unit/test_plan_checks.py`, `tests/fixtures/jira/broken-recording/`
- **Done when:** `uv run pytest tests/unit/test_plan_checks.py` passes; a plan with an AC in two stories, a dependency cycle, a task with more than 8 files, a file outside the pack's code structure, or a missing `risk` fails; an AC with no task and a task citing an unknown ID are reported as per-item `STUCK-MISSING-INFO` findings (not readiness failures); `uv run factory check <pack> --jira tests/fixtures/jira/broken-recording` prints `NOT READY`.
- **Depends on:** E0-S7-T1, E0-S6-T2, E0-S5-T2
- **Brief sections:** 7.4, 7.14
- **Subtasks:**
  - [x] Check: every AC belongs to exactly one story (computed from its tasks' `acIds`)
  - [x] Check: every task lists layer, files (≤8), test IDs, at least one AC ID, dependencies, and risk
  - [x] Check (decision 0011, Q12): each task's BR IDs include every BR its ACs cite in `03`; every pack BR is cited by at least one task
  - [x] Check (decision 0011, Q10): each test ID tags one of the task's ACs; for every story AC, some task in the story lists the plain `@AC-xxx` tag
  - [x] Check (decision 0011, Q11): every file is under the pack's code structure or matches `plan_checks.allowed_root_files`; no file under the test folders
  - [x] Check: dependency graph is a DAG (no cycles) using topological sort
  - [x] Pack-drift findings: unknown AC/BR ID on a task → `STUCK-MISSING-INFO` for that task; pack AC with no task → `STUCK-MISSING-INFO` for that AC; returned as findings, not readiness errors (§7.4)
  - [x] Add `--jira <recording-dir>` to `factory check` (default: `jira.recording_dir` from config)
  - [x] Unit tests: each failure mode produces a clear error message; drift findings carry the right stop code

#### E0-S7-T3. Generate the Jira recording for the input pack
- **Goal:** Claude writes the Jira recording directory (path from `jira.recording_dir` in `factory.yaml`): epics, stories, tasks, and checklists as a Jira Cloud REST v3 recording (§7.14, decision 0010), from `build-input/` only, and it passes `factory check`.
- **Files:** recording directory (local input, not committed — `examples/` is ignored); a decision record noting each recording file's SHA-256, the epic/story/task counts, and the risk assigned to each task with a one-line reason.
- **Done when:** `uv run factory check <pack-path> --jira <recording-dir>` prints `READY` with zero drift findings; every AC belongs to exactly one story.
- **Depends on:** E0-S7-T2
- **Brief sections:** 2, 7.4, 7.14
- **Subtasks:**
  - [x] Read `build-input/` (never `holdout/`) through the spec index; group ACs into stories by feature and layer
  - [x] Write each task as a Jira sub-task with the custom fields (layer, risk, files ≤8 inside the pack's code structure, AC IDs, BR IDs, test IDs), `Blocks` links on both issues, and its checklist in the ADF description
  - [x] Mark `risk: high` for tasks touching auth, permissions, security rules, or database migrations; record each choice
  - [x] Set `plan_checks.allowed_root_files` in the local `factory.yaml` to match the pack's stack
  - [x] Run `factory check` until `READY`; fix the recording, never the pack
  - [x] Record the files' hashes and counts in a decision record, because the recording itself is not committed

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
  - [x] Define `RunState` as a `TypedDict` (or Pydantic model) with all fields listed in §7.1 keeping state small
  - [x] Define `StoryState` and `TaskState` nested models
  - [x] Add stub node functions for stages 0–10 (each logs entry and returns unchanged state)
  - [x] Wire conditional edges based on stage and status fields
  - [x] Compile the graph and assert it succeeds
  - [x] Unit tests: state transitions, edge routing

#### E1-S1-T2. PostgreSQL checkpointer and resume
- **Goal:** The graph checkpoints to PostgreSQL after every node and resumes from the last checkpoint when interrupted.
- **Files:** `src/factory/graph/checkpointer.py`, `tests/integration/test_checkpointer.py`
- **Done when:** A graph run interrupted after node 2 resumes from node 3 (not node 0) on restart; `uv run pytest tests/integration/test_checkpointer.py` passes against a real PostgreSQL.
- **Depends on:** E1-S1-T1, E0-S3-T2
- **Brief sections:** 4, 7.1
- **Subtasks:**
  - [x] Confirm `langgraph-checkpoint-postgres` 3.2 API by reading installed package source; record in `docs/decisions/NNNN-checkpointer-api.md` (next free number)
  - [x] Configure `AsyncPostgresSaver` with `DATABASE_URL`
  - [x] Write a test that runs the graph, kills it after node 2, restarts, and asserts resume from node 3
  - [x] Verify repeat-safe: re-running a completed node is a no-op

---

### E1-S2. Agent runner interface

#### E1-S2-T1. AgentRunner interface and FakeAgentRunner
- **Goal:** An `AgentRunner` protocol and a `FakeAgentRunner` that returns scripted results, enabling graph tests with no model calls.
- **Files:** `src/factory/agents/runner.py`, `src/factory/agents/fake_runner.py`, `tests/unit/test_fake_runner.py`
- **Done when:** `uv run pytest tests/unit/test_fake_runner.py` passes; a scripted fake session returns the configured result, structured output, and file edits; calling an un-scripted session raises `ScriptMissingError`.
- **Depends on:** E1-S1-T1
- **Brief sections:** 7.6, 7.16, 11
- **Subtasks:**
  - [x] Define `AgentRunner` protocol: `run_session(role, context_bundle_path, task_id, model: ModelSpec, output_schema: type[BaseModel] | None) -> SessionResult`
  - [x] Define `SessionResult`: status, files_changed, checks, cost_usd, cost_method, input_tokens, output_tokens, model, structured_output, agent_notes
  - [x] Implement `FakeAgentRunner` with a dict of `{(task_id, role, attempt): SessionResult}` scripts, so research, plan, critique, and implement can be scripted separately
  - [x] Implement `ScriptMissingError` and `run_session` checking dict first
  - [x] Unit tests: returns scripted result, raises on missing, returns failed result

#### E1-S2-T2. OpenHandsAgentRunner and proxy session keys
- **Goal:** `OpenHandsAgentRunner` uses the OpenHands Software Agent SDK to run one role's session on the model tier from config, with every model call going through the LLM proxy on a short-lived, spend-limited session key.
- **Files:** `src/factory/agents/openhands_runner.py`, `src/factory/agents/proxy_keys.py`, `tests/unit/test_proxy_keys.py`, `docs/decisions/NNNN-openhands-sdk-api.md` (next free number)
- **Done when:** `OpenHandsAgentRunner` can be imported; the decision record lists the confirmed SDK API for every item in the subtasks with the pinned version; `uv run pytest tests/unit/test_proxy_keys.py` passes with a mocked proxy admin API (key issued with the right spend limit and model allow-list, revoked on success, failure, and timeout); the runner's `LLM` always uses the proxy `base_url`; strict mypy passes.
- **Depends on:** E1-S2-T1, E0-S4-T1
- **Brief sections:** 4, 7.6, 7.7, 7.11, 7.16, 7.17
- **Subtasks:**
  - [x] Read the pinned `openhands-sdk` installed source and official docs to confirm: starting a conversation/session, configuring an Anthropic model by ID, passing effort, setting a turn limit, getting structured output, reported cost and token usage, prompt caching, connecting an MCP server, and the action-check mechanisms (security analyzer, confirmation policy, hooks); record each in the decision record
  - [x] Confirm whether to run agents inside our builder container or through the SDK's Docker workspace, keeping the §7.13 mounts exactly; record the choice
  - [x] Implement `issue_session_key(session, budget_usd, models)` and `revoke_session_key(key)` against the proxy admin API confirmed in E0-S4-T1; revoke in a `finally` block
  - [x] Implement `OpenHandsAgentRunner.run_session()` using the confirmed API and `ModelSpec` from config, with `base_url` = proxy and `api_key` = session key; never read `ANTHROPIC_API_KEY`
  - [x] Parse cost from the SDK; fall back to token usage × the tier's `price_per_mtok`; record the method per session; reconcile with the proxy's spend for the session key and log any mismatch as an event
  - [x] Add `NotImplementedError` stub for any unconfirmed SDK feature; never guess

---

### E1-S3. Spec MCP server

#### E1-S3-T1. MCP server: `get_rule` and `get_criteria`
- **Goal:** An MCP server serving `get_rule(id)` and `get_criteria(id)` tools that return exact text from the spec index.
- **Files:** `src/factory/spec/mcp_server.py`, `tests/unit/test_mcp_server.py`
- **Done when:** `uv run pytest tests/unit/test_mcp_server.py` passes; `get_rule("BR-01")` returns the exact text from `02-business-rules.md`; `get_rule("BR-99")` returns a clear error without raising.
- **Depends on:** E0-S6-T2
- **Brief sections:** 7.3
- **Subtasks:**
  - [x] Confirm MCP Python SDK API by reading installed source; record in `docs/decisions/NNNN-mcp-sdk-api.md` (next free number); also confirm how OpenHands agents connect to an MCP server (see the OpenHands decision record from E1-S2-T2)
  - [x] Define MCP server with `get_rule` and `get_criteria` tool schemas
  - [x] Implement handlers reading from `SpecIndex`
  - [x] Return `{"error": "ID not found: BR-99"}` (not an exception) for unknown IDs
  - [x] Unit tests: known ID returns exact text, unknown ID returns error dict

#### E1-S3-T2. MCP server: `get_section`, `search_spec`, `raise_question`
- **Goal:** Add the remaining three tools to the MCP server.
- **Files:** `src/factory/spec/mcp_server.py`, `src/factory/escalation/questions.py`, `tests/unit/test_mcp_server.py`
- **Done when:** `uv run pytest tests/unit/test_mcp_server.py` passes; `search_spec("balance")` returns IDs and locations only (no full text); `raise_question(...)` writes a row to the `escalations` table.
- **Depends on:** E1-S3-T1, E0-S3-T2
- **Brief sections:** 7.3, 7.10
- **Subtasks:**
  - [x] Implement `get_section(file, heading)` returning exact section text
  - [x] Implement `search_spec(query)` returning only `{id, file, heading}` per match, never full text
  - [x] Implement `raise_question(code, ids, question, options)` writing to `escalations` and returning a stop signal
  - [x] Unit tests: search format, raise_question persistence, get_section with normalized heading

---

### E1-S4. Context bundles

#### E1-S4-T1. Context bundle builder
- **Goal:** `src/factory/spec/bundles.py` assembles the base bundle and the four RPI step bundles (research, plan, critique, implement) for a Jira task, containing only what §7.5 allows.
- **Files:** `src/factory/spec/bundles.py`, `tests/unit/test_bundles.py`
- **Done when:** `uv run pytest tests/unit/test_bundles.py` passes; a bundle for a task with `linked_ids=["AC-001", "BR-01"]` contains those texts verbatim but excludes all other AC and BR texts; the plan bundle replaces each ID cited in a research note with its exact index text; the critique bundle contains no research-session notes; the test log is included when given; each bundle path is returned.
- **Depends on:** E0-S6-T2, E1-S2-T1, E0-S2-T1, E0-S7-T1
- **Brief sections:** 7.5, 7.13, 7.14, 7.15
- **Subtasks:**
  - [x] Define `BundleSpec`: Jira key, task goal, subtasks, done criteria, linked_ids, files, dependency_task_ids, test_log_path
  - [x] Assemble base bundle: task block, quoted spec text, API/data/backend sections, file list, prior handoff records, latest test log
  - [x] Build step bundles per the §7.5 table: research (base), plan (+ research note with cited IDs resolved to exact text), critique (+ plan + engineering rules, no research notes), implement (+ approved plan + critic findings)
  - [x] Write bundles to `config.bundles_dir(run_id, story_id) / f"{task_id}.{step}.json"` (under `<workspace_root>/runs/<run-id>/bundles/<story-id>/`) per §7.13
  - [x] Bundle never references paths outside `<workspace_root>` or the pack snapshot; never references `holdout/`
  - [x] Research and plan bundles include the task's earlier questions from its questions directory (`read_question_file`), with the owner's answer once one is recorded, so a resumed research session starts from them (decision 0029)
  - [x] Unit tests: linked IDs present, unlinked IDs absent, holdout path never referenced, bundle path under workspace_root, earlier questions included

---

### E1-S5. Builder container with hooks

#### E1-S5-T1. Builder Dockerfile
- **Goal:** A builder container image with Python 3.12, Node.js 24, `uv`, the OpenHands agent runtime chosen in E1-S2-T2's decision record, the factory's own code (spec server, agent loop), and a non-root user, expecting four mount points per §7.13 and decision 0029.
- **Files:** `containers/builder/Dockerfile`, `containers/builder/Dockerfile.dockerignore` (replaces `.dockerignore`: the build context is the repo root, decision 0031), `hooks/README.md`, `src/factory/agents/builder_image.py`, `tests/unit/test_builder_image.py`, `tests/integration/test_builder_container.py`
- **Done when:** `docker build -f containers/builder/Dockerfile -t factory-builder .` succeeds (repo-root context, decision 0031); `docker run --rm factory-builder python --version` prints `Python 3.12.x`; `docker run --rm factory-builder node --version` prints `v24.x`; container runs as non-root.
- **Depends on:** E0-S4-T1, E1-S2-T2
- **Brief sections:** 4, 5, 9, 7.13
- **Subtasks:**
  - [x] Base on `python:3.12-slim` (decision 0026 chose the in-container route over the agent-server image); add Node.js 24 LTS from NodeSource; Q8 already answered by decision 0007
  - [x] Install `uv`; install the factory and the OpenHands agent runtime from `uv.lock` as root into `/opt/factory`, read-only to the non-root user (decision 0031; the plan first said "as the non-root user")
  - [x] Copy `hooks/` directory to `/opt/factory/hooks` (root-owned); set `WORKDIR /workspace` (the app worktree mount point per §7.13)
  - [x] Declare four mount points: `/workspace` (story worktree, read-write), `/pack` (pack snapshot, read-only), `/bundle` (task bundle, read-only), `/questions` (the task's `questions_dir(config.rpi_dir(...))`, read-write; decision 0029 adds this fourth mount to §7.13). Created as directories, not `VOLUME`s (decision 0031)
  - [x] Launch the spec server with `spec_mcp_config("/pack", python=<container python>, questions_dir="/questions")` (`builder_image.spec_server_config()`); no `DATABASE_URL` in the container (decision 0029)
  - [x] Add a non-root user `builder`; run all subsequent commands as that user
  - [x] Document in a comment that `/workspace` is the app repo root, so pack paths like `src/domain/` resolve to `/workspace/src/domain/`
  - [x] Verify python, node, and OpenHands runtime versions; verify USER is not root

#### E1-S5-T2. Guards inside builder container
- **Goal:** Five guards, wired through the OpenHands action-check mechanism confirmed in E1-S2-T2, block forbidden actions and log each blocked event; path checks use `/workspace` as the container root per §7.13.
- **Files:** `hooks/guard_edit.py`, `hooks/guard_package.py`, `hooks/guard_network.py`, `hooks/guard_secrets.py`, `hooks/guard_tests_run.py`, `src/factory/agents/guards.py`, `src/factory/agents/guard_checks.py` (the checks; decision 0032), `src/factory/observability/events.py` (events rows), `tests/unit/test_hooks.py`
- **Done when:** `uv run pytest tests/unit/test_hooks.py` passes; each guard blocks its target and writes an event row; allowed actions pass through.
- **Depends on:** E1-S5-T1, E1-S2-T2, E0-S3-T2
- **Brief sections:** 7.7, 7.13
- **Subtasks:**
  - [x] `guard_edit.py`: block file edits on `tests/` (when locked) and outside the approved plan's files; resolve all paths against `/workspace` and normalize symlinks before checking — `../` and symlinks cannot escape the worktree (§7.13)
  - [x] `guard_package.py`: block shell commands matching `npm install <new>`, `uv add <new>`, `pip install`; log event
  - [x] `guard_network.py`: block network tools and commands to anything except package registries (`guards.package_registries`, owner's choice) and the LLM proxy; log event (container egress is also limited to these by the `builder-net` network)
  - [x] `guard_secrets.py`: block reads of `.env`, `*secret*`, `/pack`-relative paths that resolve to `holdout/`; log event
  - [x] `guard_tests_run.py`: block implementation and fix sessions from running the test suite (§7.7); log event
  - [x] `src/factory/agents/guards.py`: register all five guards with the OpenHands action-check mechanism, per the decision record
  - [x] Unit tests: each guard blocks correctly, symlink escape attempt blocked, allowed action passes, event written
  - [x] Blocked actions reach `events` from the SDK's `HookExecutionEvent`s via `ExecutionOutcome.guard_blocks` and the runner's `guard_blocked` event (owner's choice; decision 0032)

---

### E1-S6. One task end-to-end

#### E1-S6-T1. Workspace setup and test runner node
- **Goal:** The orchestrator prepares a story's workspace (app clone, pack snapshot, worktree) and runs a task's locked tests and checks in the builder container as code, saving the log and its fingerprint.
- **Files:** `src/factory/graph/worktree.py`, `src/factory/rpi/test_runner.py`, `tests/unit/test_worktree.py`, `tests/unit/test_test_runner.py`; also `src/factory/config.py` (`test_runner` section, `app_dir`/`pack_snapshot_dir`/`logs_dir`), `src/factory/agents/builder_image.py` (`UID`, `GID`, `HOME`, `TMP`), `tests/integration/test_builder_container.py` (decision 0033)
- **Done when:** `uv run pytest tests/unit/test_worktree.py tests/unit/test_test_runner.py` passes; the test runner runs only the task's `testIds` plus lint, typecheck, and build, writes the log under `config.runs_dir(run_id) / "logs"`, and returns pass/fail per test and check; each setup step is repeat-safe.
- **Depends on:** E1-S4-T1, E0-S2-T1, E1-S5-T1
- **Brief sections:** 7.1, 7.13, 7.15
- **Subtasks:**
  - [x] Implement `ensure_app_clone(config)`: clone `app_repo` to `<workspace_root>/app/` if not present; only the orchestrator writes here (§7.13)
  - [x] Implement `snapshot_pack(pack_path, config)`: copy `build-input/` to `<workspace_root>/pack/<pack-sha>/` read-only; skip if already exists (§7.13)
  - [x] Implement `create_worktree(run_id, story_id, config)`: `git worktree add <workspace_root>/worktrees/<run-id>/<story-id>/ story/<story-id>-<slug>` from the app clone (§7.13)
  - [x] Implement `run_task_tests(task, config) -> TestRunResult`: run the pack's test command filtered to the task's `testIds`, plus lint, typecheck, and build (commands from `factory.yaml` `test_runner`, owner's choice, decision 0033), inside the builder container with the §7.13 mounts
  - [x] Save the full log; return results and a failure summary for the next bundle; fingerprint failures with the §7.10 normalizer interface (stubbed until E2-S1-T1)
  - [x] Pass builder mounts as host paths from `pathlib` so they work from a `host`-mode orchestrator on Windows (Docker Desktop) and Linux
  - [x] Confirm from the Docker Desktop and Docker Engine docs how a `container`-mode orchestrator reaches the Docker engine and maps `workspace_root` to host paths for builder mounts; record it in `docs/decisions/NNNN-container-mode-mounts.md` (next free number), or record that `container` mode stays unsupported in the MVP (decision 0008); builder containers never get the Docker socket (§9) — owner: `container` mode stays unsupported in the MVP (decision 0033)
  - [x] Unit tests with mocked container calls: correct mounts, filtered test selection, log path, repeat-safe setup

#### E1-S6-T2. RPI chain for one task with the critique gate
- **Goal:** The graph runs one Jira task through baseline tests, research, plan, critique gate, implement, and test run, with code deciding every transition, as in §7.15.
- **Files:** `src/factory/rpi/nodes.py`, `src/factory/rpi/schemas.py`, `src/factory/graph/builder.py`, `tests/unit/test_rpi_chain.py`; also `src/factory/rpi/reviews.py` (`plan_reviews` sink), `src/factory/spec/bundles.py` (research retry problems, plan revision), `src/factory/checks/plan_checks.py` (`glob_match` made public) (decision 0034)
- **Done when:** `uv run pytest tests/unit/test_rpi_chain.py` passes using `FakeAgentRunner`; `pass` routes to implement; `revise` returns to plan with the findings, and the third `revise` sets `STUCK-RETRY-LIMIT`; `block` sets the stop code the critic named; a structurally invalid plan counts as `revise` without calling the critic; a high-risk task waits for owner approval after `pass`; the retry ladder follows §7.15 (implement again, then re-plan on `implementer_replan_tier`, then escalate); every node is repeat-safe.
- **Depends on:** E1-S6-T1, E1-S2-T1, E0-S7-T1
- **Brief sections:** 7.1, 7.4, 7.5, 7.6, 7.15, 7.16
- **Subtasks:**
  - [x] Define Pydantic schemas: `ResearchNote`, `ImplementationPlan` (steps, files, interfaces, testIds, cited IDs per step), `CritiqueVerdict` (`pass`/`revise`/`block`, findings each citing an ID or rule, stop code required for `block` and limited to MISSING-INFO, CONFLICT, POLICY, SAFETY)
  - [x] Implement nodes: `baseline_tests`, `research`, `plan`, `plan_structure_check`, `critique`, `await_plan_approval` (stub until E2-S4), `implement`, `test_run`
  - [x] Validate research notes in code: every ID resolves in the index; every path exists or is in the task's files
  - [x] Plan structure check: files ⊆ task files; testIds ⊆ task testIds; cited IDs ⊆ task's IDs or resolvable; failure → `revise`
  - [x] Risk tier: high if Jira `risk == "high"` or any plan file matches `critique.high_risk_paths`
  - [x] Retry ladder: first test failure → implement again with log; same fingerprint again → plan + critique with log, implement on `implementer_replan_tier`; third match → `STUCK-RETRY-LIMIT` (counted per failure fingerprint, highest count; owner's choice, decision 0034)
  - [x] Bad research note and failed sessions run again in a fresh session, up to `attempts_per_check` tries, then `STUCK-RETRY-LIMIT`; the revise cap is per planning cycle (owner's choices, decision 0034)
  - [x] Pick each session's model with `config.model_for(role, replan=...)`; save every note, plan, and verdict under `config.rpi_dir(...)`
  - [x] Unit tests with FakeAgentRunner: each verdict path, revise cap, structural revise, high-risk wait, retry ladder steps, replan tier used, repeat-safe nodes, correct mount paths

#### E1-S6-T3. Smoke pack and end-to-end run
- **Goal:** A tiny smoke pack in the same format as a full pack, with a small Jira Cloud v3 recording; running the factory on it with FakeAgentRunner completes stages 0–5 through the RPI chain.
- **Files:** `tests/fixtures/smoke-pack/` (full directory tree), `tests/fixtures/smoke-pack/jira/` (recording), `tests/integration/test_e2e_smoke.py`
- **Done when:** `uv run pytest tests/integration/test_e2e_smoke.py` passes; `factory check` on the smoke pack with its Jira plan prints `READY`; the factory runs stages 0–5 on the smoke pack using `FakeAgentRunner`; no real model calls are made.
- **Depends on:** E1-S6-T2, E0-S5-T1, E0-S7-T2
- **Brief sections:** 7.14, 11
- **Subtasks:**
  - [x] Create smoke pack: `build-input/` with 3 BR IDs, 4 AC IDs; `holdout/` with 2 HS IDs
  - [x] Create the `jira/` recording: 1 epic, 1 story, 2 sub-task tasks (one `risk: high`) with checklists and one `Blocks` link
  - [x] `validate_pack.py` and `factory check --jira` pass on the smoke pack
  - [x] Wire `FakeAgentRunner` scripts for each RPI step of each task, including one `revise` round and the high-risk approval
  - [x] Integration test: run factory stages 0–5 on smoke pack; assert final stage reached; assert no DB errors

---

### E1-S7. Handoff records

#### E1-S7-T1. Session record write, read, and validate
- **Goal:** Every agent session ends with a handoff record validated with Pydantic and stored in `session_records`.
- **Files:** `src/factory/records/schema.py`, `src/factory/records/store.py`, `tests/unit/test_records.py`
- **Done when:** `uv run pytest tests/unit/test_records.py` passes; a record with a filename not in `files_changed` raises `ValidationError`; a valid record round-trips to/from the database.
- **Depends on:** E0-S3-T2, E1-S2-T1
- **Brief sections:** 7.8
- **Subtasks:**
  - [x] Define `SessionRecord` Pydantic model matching the schema in §7.8
  - [x] Implement `save_record(record, db_session)` writing to `session_records`
  - [x] Implement `get_record(story_id, task_id, db_session)` by exact ID lookup (never similarity)
  - [x] Implement validator: flag notes naming files not in diff or tests not in checks
  - [x] Unit tests: valid round-trip, invalid file reference raises, exact lookup

#### E1-S7-T2. Record trimming for long stories
- **Goal:** When a story accumulates more than 10 records, older ones are trimmed to `verified` + `followUps` only.
- **Files:** `src/factory/records/store.py`, `src/factory/records/schema.py`, `src/factory/db/models.py`, `src/factory/db/migrations/versions/0002_session_record_seq.py`, `tests/unit/test_records.py`, `tests/unit/test_record_trimming.py` (Files extended by decision 0037)
- **Done when:** `uv run pytest tests/unit/test_record_trimming.py` passes; a story with 11 records has the oldest trimmed; the two most recent are always kept in full; records saved in the same second or the same transaction come back in save order; `alembic upgrade head` then `downgrade -1` work.
- **Depends on:** E1-S7-T1
- **Brief sections:** 7.8
- **Subtasks:**
  - [x] Add `session_records.seq` (integer, not null) with a unique constraint on (`story_id`, `seq`), and migration `0002`; `save_record` sets `seq` to the story's highest plus 1 (decision 0037)
  - [x] `get_records` and trimming order by `seq`, not `created_at`; unit test: three records saved in one transaction come back in save order
  - [x] Implement `trim_story_records(story_id, db_session, keep_full=2)`
  - [x] Trimmed records retain only `session`, `status`, `verified.commit`, `verified.filesChanged`, `agentNotes.followUps`
  - [x] Read trimmed rows without the §7.8 reference check, because their `tests` are dropped (a kept follow-up may name a test that ran)
  - [x] Unit test: 11 records → 9 trimmed + 2 full; trimmed records round-trip correctly

#### E1-S7-T3. Save and pass handoff records in the RPI chain
- **Goal:** Every researcher, planner, critic, and implementer session in the RPI chain ends with a saved handoff record, and each session's bundle carries the records of its story and of the tasks it depends on (added by decision 0037).
- **Files:** `src/factory/records/sink.py`, `src/factory/rpi/nodes.py`, `tests/unit/test_record_sink.py`, `tests/integration/test_e2e_smoke.py`, `src/factory/agents/openhands_runner.py`, `tests/unit/test_openhands_runner.py` (Files extended by decision 0041)
- **Done when:** `uv run pytest tests/unit/test_record_sink.py tests/integration/test_e2e_smoke.py` passes; the smoke run writes exactly one `session_records` row per session (10); `verified` comes only from tool output (git diff, the test runner, the session's cost); the SMOKE-4 bundles contain SMOKE-3's records; a rerun of a finished run writes no new rows.
- **Depends on:** E1-S7-T2, E1-S6-T3
- **Brief sections:** 7.1, 7.8
- **Subtasks:**
  - [x] Add an `on_record` seam to `RpiContext`, called after every session, including a failed one, like `on_verdict`; `database_record_sink(session_factory)` saves through `save_record`
  - [x] Build `verified` from tool output only: changed files from the worktree diff, `tests` and `checks` from the test run, `costUsd` from the session result, `commit` when the session committed
  - [x] Take `agentNotes` from the session's output; define how in a decision record. A record that fails the §7.8 reference check is saved as `failed`, with the problems listed in an event
  - [x] Before building a bundle, look up the records of the story and of the task's dependencies with `get_records` and pass them to `BundleSpec.from_task(handoff_records=)`
  - [x] Unit tests: sink called once per session, rerun reuses the saved record, bundles carry the dependency's records; wire the smoke run and assert the rows

---

### E1-S8. Tracing

#### E1-S8-T1. OpenTelemetry setup and Langfuse exporter
- **Goal:** Every run, stage, story, agent session, and tool call has an OTel span exported to Langfuse.
- **Files:** `src/factory/observability/tracing.py`, `src/factory/observability/__init__.py`, `tests/integration/test_tracing.py`; extended in the task (decision 0042): `src/factory/agents/runner.py` and `src/factory/agents/openhands_runner.py` (`SessionResult.tool_calls`), `src/factory/rpi/nodes.py` (`RpiContext.tracing`), `src/factory/db/models.py` and migration `0003_trace_ids.py` (`trace_id` columns), `tests/unit/test_openhands_runner.py`, `tests/integration/test_e2e_smoke.py`, `tests/integration/test_migrations.py`
- **Done when:** Running the smoke-pack end-to-end test with `LANGFUSE_HOST` set produces visible traces in Langfuse; `uv run pytest tests/integration/test_tracing.py` passes; secrets never appear in span attributes.
- **Depends on:** E1-S6-T3
- **Brief sections:** 7.11
- **Subtasks:**
  - [x] Configure OTLP exporter pointing at `LANGFUSE_HOST`
  - [x] Define span hierarchy: run → stage → story → session → tool call
  - [x] Scrub `password`, `token`, `secret`, `key` from all span attributes before export
  - [x] Add `trace_id` to every `events` row and `session_records` row
  - [x] Integration test: run smoke pack, assert spans exist in Langfuse via API; assert no secret values in attributes

---

## E2. Stop codes, fingerprints, limits, watchdog, escalation, resume

### E2-S1. Stop codes and fingerprints

#### E2-S1-T1. Error fingerprinting
- **Goal:** `src/factory/checks/fingerprints.py` normalizes errors and counts them per task and check.
- **Files:** `src/factory/checks/fingerprints.py`, `tests/unit/test_fingerprints.py`; also `src/factory/rpi/test_runner.py`, `src/factory/rpi/nodes.py`, `tests/unit/test_test_runner.py` (default `Fingerprinter`, decision 0043)
- **Done when:** `uv run pytest tests/unit/test_fingerprints.py` passes; two errors differing only in a file path, line number, and timestamp produce the same fingerprint hash; count per task is tracked in `attempts` table.
- **Depends on:** E0-S3-T2
- **Brief sections:** 7.10
- **Subtasks:**
  - [x] Implement `normalize_error(text)`: strip paths, line numbers, timestamps, hex IDs, bare numbers
  - [x] Implement `fingerprint(normalized)`: SHA-256 hex digest
  - [x] Implement `record_attempt(task_id, check_name, fingerprint, db_session)` writing to `attempts`
  - [x] Implement `attempt_count(task_id, check_name, fingerprint, db_session)` for the same fingerprint
  - [x] Unit tests: normalization idempotence, same fingerprint for path-varying errors, count increments

#### E2-S1-T2. Stop code detection and graph integration
- **Goal:** Graph nodes detect all seven stop codes from §7.10 and route to escalation.
- **Files:** `src/factory/escalation/stop_codes.py`, `src/factory/graph/nodes.py`, `tests/unit/test_stop_codes.py`; also `src/factory/rpi/nodes.py`, `src/factory/graph/builder.py` (the `escalate` node), `src/factory/agents/runner.py`, `src/factory/agents/openhands_runner.py`, `tests/unit/test_hooks.py` (`SessionResult.guard_blocks`), `src/factory/db/models.py`, `src/factory/db/migrations/versions/0004_attempt_source.py`, `src/factory/checks/fingerprints.py`, `tests/unit/test_fingerprints.py`, `tests/unit/test_db_models.py`, `tests/integration/test_migrations.py` (`attempts.source`), decision 0044
- **Done when:** `uv run pytest tests/unit/test_stop_codes.py` passes using `FakeAgentRunner`; each of the seven stop codes is triggered by its corresponding condition and routes to the escalation node.
- **Depends on:** E2-S1-T1, E1-S6-T1
- **Brief sections:** 7.10
- **Subtasks:**
  - [x] Define `StopCode` enum: MISSING_INFO, CONFLICT, RETRY_LIMIT, LIMIT, PERMISSION, POLICY, SAFETY
  - [x] Implement detection for each: attempt count ≥ 3 → RETRY_LIMIT; raise_question → after every session run `import_questions(questions_dir(config.rpi_dir(...)), ...)` with the index's IDs, then any imported row → its code, and any invalid question file → SAFETY (decision 0029); hook block → POLICY; infra check → PERMISSION; agent flag → SAFETY; timer → LIMIT; budget → LIMIT
  - [x] Add the §7.10 critique rows: 3 `revise` verdicts → RETRY_LIMIT; `block` → the code in the verdict; Jira drift findings (E0-S7-T2) → MISSING_INFO; task budget → LIMIT
  - [x] Add conditional edge: `should_escalate(state) -> bool` routing to escalation node
  - [x] Unit tests with FakeAgentRunner scripted to trigger each stop code and each critique verdict; assert correct code and routing

---

### E2-S2. Limits and watchdog

#### E2-S2-T1. Story timer and budget tracker
- **Goal:** Per-story elapsed time and total run cost are tracked; limits from `factory.yaml` are enforced.
- **Files:** `src/factory/checks/limits.py`, `tests/unit/test_limits.py`; also (decision 0045) `src/factory/db/models.py`, `src/factory/db/migrations/versions/0005_cost_session.py`, `src/factory/agents/runner.py`, `src/factory/agents/openhands_runner.py`, `src/factory/rpi/nodes.py`, `tests/unit/test_db_models.py`, `tests/integration/test_migrations.py`, `tests/integration/test_e2e_smoke.py`, `docs/decisions/0045-limits-timers-and-budget.md`
- **Done when:** `uv run pytest tests/unit/test_limits.py` passes; a story exceeding `story_minutes` triggers `STUCK-LIMIT`; total cost exceeding `budget_usd * budget_stop_ratio` stops new work; a task reaching `task_budget_usd` triggers `STUCK-LIMIT` for that task only; a session reaching its tier's `max_turns` ends as `stopped`; a task running past `task_target_minutes` is not stopped and gets exactly one warning event (decision 0012); run time past `run_hours` stops new work with `STUCK-LIMIT`, and time spent waiting for the owner counts toward neither `run_hours` nor `story_minutes` (decision 0013).
- **Depends on:** E2-S1-T2, E0-S2-T1
- **Brief sections:** 6, 7.10, 7.16
- **Subtasks:**
  - [ ] `task_budget_usd` ($2.00) and `max_turns` (20/40/60) are set by decision 0013. Before this task ends, compare them with the smoke runs' measured per-task cost and turns, and tell the owner if they should change — **not possible yet:** no smoke run has used real agents, so nothing was measured (decision 0045); cost rows are now written for the check
  - [x] Implement `RunClock`: counts run working time against `run_hours`, pausing while the run waits for the owner (escalation, plan approval, go/no-go); `StoryTimer` pauses the same way (decision 0013)
  - [x] Implement `StoryTimer`: records start time per story, checks elapsed vs `story_minutes`; also records each task's elapsed time and writes one warning event when it passes `task_target_minutes`, never a stop (decision 0012)
  - [x] Implement `BudgetTracker`: sums cost from `costs` table, blocks new stories at 90% threshold; tracks cost per task against `task_budget_usd`; records role, tier, and model with each cost row
  - [x] Wire both into the `run_task` node as pre-checks
  - [x] Unit tests: timer fires at exactly the limit, budget fires at 90%, waiting time is not counted, no false positives

- **Plan change (decision 0046):** `story_minutes` is optional and on by default: left out = 120, `null` = no story time limit.

#### E2-S2-T2. Stall watchdog
- **Goal:** A watchdog thread detects no events for `stall_minutes` and triggers `STUCK-LIMIT` after one restart attempt.
- **Files:** `src/factory/checks/watchdog.py`, `tests/unit/test_watchdog.py`; also (decision 0047) `src/factory/rpi/nodes.py` (`rpi_session_started` event), `docs/decisions/0047-stall-watchdog.md`
- **Done when:** `uv run pytest tests/unit/test_watchdog.py` passes; with no events written for `stall_minutes * 60` seconds, the watchdog fires `STUCK-LIMIT`; a single restart is attempted before escalation.
- **Depends on:** E2-S2-T1
- **Brief sections:** 7.10
- **Subtasks:**
  - [x] Implement `StallWatchdog`: polls `events` table for latest timestamp; fires after stall threshold
  - [x] Single restart: resume graph from checkpoint once; second stall fires `STUCK-LIMIT`
  - [x] Unit tests with mocked time: stall triggers after threshold, restart resets timer, second stall escalates


#### E2-S2-T3. Context limit: end the session and start a fresh one
- **Goal:** An agent session whose prompt reaches `limits.context_fraction` of its model's context window is ended as `stopped` and a fresh session runs the same step; past `limits.context_restarts` restarts the task escalates with `STUCK-LIMIT` (added by decision 0039).
- **Files:** `src/factory/config.py`, `factory.yaml.example`, `tests/fixtures/smoke-pack/smoke-factory.yaml`, `src/factory/agents/runner.py`, `src/factory/agents/openhands_runner.py`, `src/factory/agents/fake_runner.py`, `src/factory/rpi/nodes.py`, `src/factory/spec/bundles.py`, `tests/unit/test_context_limit.py`, `docs/decisions/0048-openhands-context-usage.md`; also (decision 0048) `tests/unit/test_limits.py` (the `STOP_REASONS` set), `tests/unit/test_openhands_runner.py` (two scripted outcomes now report a context window), `docs/decisions/0047-stall-watchdog.md` (item 4 note)
- **Done when:** `uv run pytest tests/unit/test_context_limit.py` passes with FakeAgentRunner; a session over the limit ends `stopped` with reason `context_limit` and its handoff record is saved; the fresh session's bundle carries that record and the worktree keeps the ended session's edits; a context restart does not use up the step's `attempts_per_check`; restart number `context_restarts + 1` escalates with `STUCK-LIMIT`; a rerun after a crash does not repeat a finished session.
- **Depends on:** E2-S2-T1, E1-S7-T3, E1-S2-T2
- **Brief sections:** 7.5, 7.8, 7.10, 7.16
- **Subtasks:**
  - [x] Add `limits.context_fraction` (0 < x <= 1, default 0.5) and `limits.context_restarts` (>= 0, default 2) to config, `factory.yaml.example`, and the smoke config; tell the owner to add them to the local `factory.yaml`
  - [x] Read the pinned `openhands-sdk` source to confirm: how to see the prompt size after each step (per-call token usage), how to stop a running conversation from a callback, where the model's context window size comes from, and whether a condenser is on by default (it must stay off, so context is never silently cut); record each in the decision record. If the SDK does not give the window size, stop and ask the owner where it should come from
  - [x] Runner: after each step, end the session when the prompt tokens reach `context_fraction x window`; result `stopped`, reason `context_limit`; write a `context_limit` event with the token counts
  - [x] RPI nodes: on a `context_limit` stop, save the handoff record (E1-S7-T3), keep the worktree as is, and run a fresh session of the same step with the same bundle plus a `previous_session` entry holding that record; count context restarts per step separately from tries
  - [x] Past `context_restarts` for one step: escalate with `STUCK-LIMIT` and the token counts in the event
  - [x] Unit tests: under the limit nothing happens; over it the session stops and restarts with the record in its bundle; edits survive; tries not used up; the cap escalates; repeat-safe on rerun

---

### E2-S3. Diagnosis session

#### E2-S3-T1. Diagnosis agent session
- **Goal:** On escalation, a diagnosis session runs and writes a short AI-labeled explanation.
- **Files:** `src/factory/agents/prompts/diagnosis.md`, `src/factory/escalation/diagnosis.py`, `tests/unit/test_diagnosis.py`; also `docs/decisions/0049-diagnosis-session.md`
- **Done when:** `uv run pytest tests/unit/test_diagnosis.py` passes using FakeAgentRunner; the explanation is labeled "AI-written diagnosis:"; the session has read-only access to logs, traces, and config.
- **Depends on:** E1-S2-T1, E2-S1-T2, E1-S7-T3
- **Brief sections:** 7.6, 7.10
- **Subtasks:**
  - [x] Write `diagnosis.md` system prompt: read logs/config, write short labeled explanation, never guess
  - [x] Implement `run_diagnosis(escalation, runner)` returning an explanation string
  - [x] Enforce read-only permissions (no Write/Edit tools in the session)
  - [x] Label output with "AI-written diagnosis:" prefix
  - [x] Save the handoff record (§7.8) under the escalation's story through `database_record_sink` (E1-S7-T3) when the escalation is about the factory's work; a budget stop (task budget, run budget at 90%) is the factory's own and saves none. Tell them apart by the source of the escalation (the cost tracker), not by stop code, because `STUCK-LIMIT` also covers timers and the watchdog (decision 0038)
  - [x] Unit tests with FakeAgentRunner: label present, length reasonable, permissions enforced; a work escalation saves one record under its story; a budget stop saves none

---

### E2-S4. GitHub issues

#### E2-S4-T1. GitHub issues in dry-run mode
- **Goal:** In `dry_run: true` mode, escalation issues are written to `<workspace_root>/runs/<run-id>/github/issues/` as JSON files.
- **Files:** `src/factory/escalation/github_issues.py`, `tests/unit/test_github_dry_run.py`, `docs/decisions/0050-dry-run-github-issues.md`
- **Done when:** `uv run pytest tests/unit/test_github_dry_run.py` passes; calling `create_escalation_issue(...)` in dry-run mode writes a correctly formatted JSON file under `config.runs_dir(run_id) / "github" / "issues"` and returns its path; the issue is idempotent (calling twice for the same escalation_id writes one file).
- **Depends on:** E2-S3-T1, E0-S2-T1
- **Brief sections:** 7.10, 7.13
- **Subtasks:**
  - [x] Define `IssueSpec`: stop_code, run_id, story_id, task_id, what_was_tried, raw_error, source_docs, question, options, blocked_work
  - [x] Implement `create_escalation_issue(spec, config)`: dry-run writes JSON to `<workspace_root>/runs/<run-id>/github/issues/`; live mode is a stub raising `NotImplementedError`
  - [x] Implement `create_release_issue(spec, config)` for go/no-go gate (writes to `<workspace_root>/runs/<run-id>/github/releases/` in dry-run)
  - [x] Implement `create_plan_approval_issue(spec, config)` for high-risk plans (§7.15): plan summary, files, cited IDs, critic findings; writes to `<workspace_root>/runs/<run-id>/github/plan-approvals/` in dry-run
  - [x] Idempotency: check for existing file by escalation_id before writing
  - [x] Unit tests: dry-run creates file at correct workspace path, correct fields, idempotent

#### E2-S4-T2. Live GitHub issue creation and notification
- **Goal:** Live mode creates real GitHub issues using PyGithub; a webhook notification is sent on creation.
- **Files:** `src/factory/escalation/github_issues.py`, `src/factory/escalation/notify.py`, `docs/decisions/0053-github-issue-labels.md`, `tests/unit/test_github_live.py`, `tests/unit/fake_github.py`
- **Done when:** `uv run pytest tests/unit/test_github_live.py` passes with a mocked PyGithub client; the issue has label `factory-escalation`, is assigned to `escalation.owner`, and notification is sent; `create_escalation_issue` is idempotent (checks for existing open issue by title).
- **Depends on:** E2-S4-T1
- **Brief sections:** 7.10, 9
- **Subtasks:**
  - [x] Implement live `create_escalation_issue` using PyGithub; use fine-grained token from env
  - [x] Add `factory-escalation` label; add `factory-release` label for go/no-go; add `factory-plan-approval` label for high-risk plans
  - [x] Implement `send_notification(webhook_url, message)` posting JSON to `NOTIFY_WEBHOOK_URL`
  - [x] Idempotency: search for open issue with matching title before creating
  - [x] Unit tests with mock PyGithub: issue created, label set, notification called, idempotent

#### E2-S4-T4. Connect a stop to its diagnosis, issue, and notification
- **Goal:** When a task stops, the `escalate` node's `on_escalation` sink records the escalation row, runs the diagnosis, writes the escalation issue, sends the notification, and saves the issue's location in `escalations.issue_ref` (decision 0051). Runs after E2-S4-T2 and before E2-S4-T3.
- **Files:** `src/factory/escalation/flow.py`, `tests/unit/test_escalation_flow.py`, `docs/decisions/0054-escalation-flow.md`
- **Done when:** `uv run pytest tests/unit/test_escalation_flow.py` passes; a smoke-pack task scripted with `FakeAgentRunner` to fail its check 3 times ends `escalated` with one `escalations` row, one diagnosis, and one issue file at `runs/<run-id>/github/issues/<escalation-id>.json` whose spec has `STUCK-RETRY-LIMIT`, one `what_was_tried` entry per attempt, and `SMOKE-4` in `blocked_work`; `issue_ref` is that file's path; the notification is sent once; rerunning the `escalate` node adds no row, issue, diagnosis, or notification.
- **Depends on:** E2-S4-T2, E2-S3-T1
- **Brief sections:** 7.10
- **Subtasks:**
  - [x] Implement the sink: `database_escalation_sink`, then `run_diagnosis`, then `IssueSpec.from_escalation`, then `create_escalation_issue`, then write `issue_ref`, then `send_notification`
  - [x] Fill `what_was_tried` from the task's `attempts` rows and its RPI session files
  - [x] Fill `blocked_work` from the Jira plan: tasks and stories blocked by the stopped task
  - [x] A failed diagnosis or notification never stops the issue from being written
  - [x] Repeat-safe: a rerun reuses the row, the diagnosis outcome, and the issue file, and sends no second notification
  - [x] Unit tests: each step called once and in order, fields filled, failures tolerated, rerun adds nothing; one smoke-pack run from a stuck task to the issue file

#### E2-S4-T3. Answer polling
- **Goal:** The factory polls for an answer comment beginning `Answer:` from the configured owner, followed by the issue being closed.
- **Files:** `src/factory/escalation/poll.py`, `tests/unit/test_answer_polling.py`, `docs/decisions/0055-answer-polling.md`
- **Done when:** `uv run pytest tests/unit/test_answer_polling.py` passes; a comment from a non-owner is ignored; a comment not starting with `Answer:` is ignored; a valid answer returns the answer text; an issue with no valid answer gets a reminder every `reminder_hours` (decision 0013).
- **Depends on:** E2-S4-T4
- **Brief sections:** 7.10, 7.13
- **Subtasks:**
  - [x] Implement `poll_for_answer(issue_id, config)`: check comments every `poll_seconds`; require `Answer:` prefix and issue closed
  - [x] Validate commenter is `escalation.owner` (or `release_approver` for release issues); others are logged and ignored
  - [x] Plan approval issues: accept only `pass`, `revise: <feedback>`, or `block: <reason>` from `escalation.owner`; wire into the `await_plan_approval` node from E1-S6-T2 and write a `plan_reviews` row with reviewer `owner`
  - [x] In dry-run mode: watch the JSON file at `<workspace_root>/runs/<run-id>/github/issues/<escalation_id>.json` (or `plan-approvals/`) for an `answer` field
  - [x] Reminders: while an escalation or plan-approval issue has no valid answer, post a reminder comment every `reminder_hours` (dry-run: append a reminder entry to the issue's JSON file)
  - [x] Unit tests: reminders sent at each `reminder_hours` and stop once answered, non-owner ignored, wrong prefix ignored, valid answer returned, plan approval pass/revise/block routed, dry-run file watch at correct workspace path

---

### E2-S5. Resume from checkpoint

#### E2-S5-T1. Record answer and resume story
- **Goal:** After an answer is received, it is recorded in `decisions` and the story resumes from its checkpoint with a reset attempt count.
- **Files:** `src/factory/escalation/resume.py`, `tests/unit/test_escalation_resume.py`, migration `0006`, `docs/decisions/0057-record-answer-and-resume.md`
- **Done when:** `uv run pytest tests/unit/test_escalation_resume.py` passes; the answer is in `decisions`; `docs/decisions/<id>.md` is created; the attempt count for the task is reset to 0; the story resumes from its last checkpoint.
- **Depends on:** E2-S4-T3, E1-S1-T2
- **Brief sections:** 7.10
- **Subtasks:**
  - [x] Implement `record_answer(escalation_id, answer_text, db_session)`: write to `decisions` and `docs/decisions/<id>.md` (in the story's worktree, committed on the story branch; decision 0057)
  - [x] Add answer to story's context bundle via `BundleSpec.append_decision`
  - [x] Reset attempt count in `attempts` for the escalated task (rows marked `reset_by`, not deleted; decision 0057)
  - [x] Resume graph from checkpoint for the story; validate no new work started until resumption complete
  - [x] Unit tests: decision written, file created, attempts reset, graph resumed

---

### E2-S6. Fault tests for E2

#### E2-S6-T1. Smoke-pack fault tests FT-02, FT-03, FT-08, FT-09
- **Goal:** Automated smoke-pack versions of the pack's FT-02, FT-03, FT-08, and FT-09 (`factory-tests/FT-xx.md`; Plan change 2026-11-16, decision 0058).
- **Files:** `tests/fault_injection/conftest.py`, `tests/fault_injection/test_ft02.py`, `tests/fault_injection/test_ft03.py`, `tests/fault_injection/test_ft08.py`, `tests/fault_injection/test_ft09.py`
- **Done when:** `uv run pytest tests/fault_injection/test_ft02.py tests/fault_injection/test_ft03.py tests/fault_injection/test_ft08.py tests/fault_injection/test_ft09.py` all pass; each test checks the stop (stop code or readiness problem), the issue content (or that no issue exists), and what happened to the rest of the work (nothing built for check-time faults; the dependent task waits and then runs for FT-09).
- **Depends on:** E2-S1-T2, E2-S4-T4, E2-S5-T1
- **Brief sections:** 11
- **Subtasks:**
  - [x] FT-02: delete `build-input/02-business-rules.md` from a smoke-pack copy → `factory check` fails with `ReadinessError` naming the file; nothing built; no escalation issue
  - [x] FT-03: delete `build-input/03-acceptance-criteria.md` → `factory check` fails with `ReadinessError` naming the file; nothing built
  - [x] FT-08: add a `Blocks` link back from SMOKE-4 to SMOKE-3 in the recording → `factory check --jira` is `NOT READY` naming the cycle; neither task built until the link is removed
  - [x] FT-09: `task_budget_usd: 0.001` in config and autonomy policy → first task stops `STUCK-LIMIT`; issue names spend and limit; the dependent task waits; after the owner raises the budget and closes the issue, the task resumes and the run finishes

---

### E2-S7. Jira progress tracking

#### E2-S7-T1. Jira status writer in file mode
- **Goal:** Every story and task state change writes a Jira status change and comment to `<workspace_root>/runs/<run-id>/jira/`, following the §7.14 mapping; the factory never reads Jira back.
- **Files:** `src/factory/jira/tracker.py`, `src/factory/graph/nodes.py` (event hook), `tests/unit/test_jira_tracker.py`, `tests/integration/test_jira_tracking_smoke.py`; changed in the task (decision 0059): the hook is in `src/factory/observability/events.py` (`record_event(..., observer=)`), because the stage nodes are still stubs; `src/factory/jira/__init__.py`, `src/factory/rpi/nodes.py` (`plan_round` on end events), `tests/integration/test_e2e_smoke.py` (`track_jira`), `tests/unit/test_rpi_chain.py`
- **Done when:** `uv run pytest tests/unit/test_jira_tracker.py tests/integration/test_jira_tracking_smoke.py` passes; in a smoke run, `jira/changes.jsonl` holds one entry per state change and `jira/status.json` shows every task `Done`; an escalated task shows `Blocked` with the GitHub issue path or URL; writing the same change twice records it once.
- **Depends on:** E1-S6-T3, E2-S4-T1, E0-S7-T1
- **Brief sections:** 7.13, 7.14
- **Subtasks:**
  - [x] Implement `JiraTracker` protocol with `FileJiraTracker` (live API raises `NotImplementedError`; out of MVP scope)
  - [x] Map factory states to Jira statuses per §7.14; the comment names the RPI step or links the GitHub issue
  - [x] Append to `changes.jsonl` and rewrite `status.json` atomically; repeat-safe by (issue key, event id)
  - [x] Call the tracker from the code that writes `events` rows, so every state change is tracked
  - [x] Unit tests: mapping, idempotency, Blocked link; integration test on the smoke run

---

## E3. Jira import, tests, RPI sessions and critique gate, reviewer, fix rounds, traceability, merging

### E3-S1. Jira plan import

#### E3-S1-T1. Import the Jira plan into the run
- **Goal:** The stage-3 node loads the Jira plan file, runs the plan checks, writes the run plan, creates story and task rows with their Jira keys, and escalates pack-drift findings while other work stays ready. It replaces the planner that wrote the whole plan.
- **Files:** `src/factory/jira/importer.py`, `src/factory/graph/nodes.py` (import_plan_node), `tests/unit/test_import_plan_node.py`
- **Done when:** `uv run pytest tests/unit/test_import_plan_node.py` passes; the plan is written to `<workspace_root>/runs/<run-id>/plan/plan.json` and rendered into the app repo's `plan/`; `stories` and `tasks` rows carry `jira_key` and `risk`; a drift finding creates a `STUCK-MISSING-INFO` escalation for that task or AC only; the node is repeat-safe.
- **Depends on:** E0-S7-T2, E1-S1-T1, E0-S3-T2
- **Brief sections:** 3, 7.4, 7.14
- **Subtasks:**
  - [x] Implement `import_plan(recording_dir, index, config) -> RunPlan`: load (E0-S7-T1), check (E0-S7-T2), map Jira Epic/Story/Sub-task to the factory's epic/story/task levels by `hierarchyLevel` (§7.4)
  - [x] Persist stories and tasks with Jira keys, risk, dependencies, and subtasks
  - [x] Route drift findings to the escalation node; keep unaffected tasks ready
  - [x] Repeat-safe: if `plan.json` exists for this run with the same Jira file hash, skip
  - [x] Unit tests: plan written, rows created, drift escalations scoped, repeat-safe, changed Jira file hash detected

---

### E3-S2. Test writer and reviewer

#### E3-S2-T1. Test writer session
- **Goal:** A test-writer agent session reads one story's spec and writes tests to `tests/` for all linked ACs.
- **Files:** `src/factory/agents/prompts/test_writer.md`, `src/factory/graph/nodes.py` (write_tests_node), `tests/unit/test_write_tests_node.py`
- **Done when:** `uv run pytest tests/unit/test_write_tests_node.py` passes with FakeAgentRunner; the node writes test files and returns their paths; the node is repeat-safe.
- **Depends on:** E3-S1-T1, E1-S2-T1, E1-S7-T3
- **Brief sections:** 3, 7.4, 7.6, 7.16, 12-test-plan
- **Subtasks:**
  - [x] Write `test_writer.md` prompt: write the story's tests as `12-test-plan.md` describes, before any RPI run; cite AC and BR IDs, tag each test `@AC-xxx`, and for each slice tag in the story's tasks (`@AC-xxx:<slice>`, decision 0011) write at least one test whose name carries that full tag; use pack's test framework; runs on the moderate tier
  - [x] Implement `write_tests_node`: run session, collect file paths, record in story state
  - [x] Repeat-safe: if test files for this story already exist, skip
  - [x] Save the session's handoff record (§7.8) through `database_record_sink` (E1-S7-T3, decision 0037), with its commit in `verified.commit` when the session commits
  - [x] Unit tests: files written, tagged correctly, repeat-safe

#### E3-S2-T2. Test reviewer session
- **Goal:** A fresh test-reviewer session (read-only) approves or rejects the test suite.
- **Files:** `src/factory/agents/prompts/test_reviewer.md`, `src/factory/graph/nodes.py` (review_tests_node), `tests/unit/test_review_tests_node.py`
- **Done when:** `uv run pytest tests/unit/test_review_tests_node.py` passes; a reviewer rejection routes back to the test writer; approval routes to locking; fresh session has no access to prior chat.
- **Depends on:** E3-S2-T1, E1-S7-T3
- **Brief sections:** 7.6
- **Subtasks:**
  - [x] Write `test_reviewer.md` prompt: read-only, check AC coverage against `12-test-plan.md` and that every slice tag listed by the story's tasks has at least one test (decision 0011), cite finding IDs, approve or reject; runs on the strong tier
  - [x] Implement `review_tests_node`: parse review output for approve/reject verdict
  - [x] Route: reject → back to test writer (max 1 round); approve → lock tests
  - [x] Save the session's handoff record (§7.8) through `database_record_sink` (E1-S7-T3, decision 0037), with its commit in `verified.commit` when the session commits
  - [x] Unit tests: approve routes to lock, reject routes to rewrite, two rejects escalate

---

### E3-S3. Test locking

#### E3-S3-T1. Lock tests after reviewer approval
- **Goal:** After reviewer approval, tests are locked: the factory holds the lock outside the story worktree, every later builder session's guard policy blocks edits to the test paths and test config, and a check before each RPI step stops the task if they changed. Also the smoke-pack version of the pack's FT-10 (run clock limit). Plan change 2026-11-17, decision 0063.
- **Files:** `src/factory/checks/test_lock.py`, `src/factory/graph/nodes.py` (the stage-4 node locks by default), `src/factory/graph/state.py`, `src/factory/checks/limits.py` (durations under a minute in seconds), `tests/unit/test_lock_tests_node.py`, `tests/fault_injection/test_ft10.py`, `tests/integration/test_e2e_smoke.py` (full stage 4 and the lock check in the smoke run). `hooks/guard_edit.py` is unchanged: it already blocks locked test paths through the policy (decision 0032).
- **Done when:** `uv run pytest tests/unit/test_lock_tests_node.py` passes; after locking, an attempt to edit `tests/` via the builder hook is blocked and becomes a `guard_blocked` event and a `STUCK-POLICY` stop; `uv run pytest tests/fault_injection/test_ft10.py` passes (pack's FT-10: `run_hours: 0.001` → `STUCK-LIMIT` naming the elapsed time and the limit, no further task starts, the run resumes after the owner's answer).
- **Depends on:** E3-S2-T2, E1-S5-T2
- **Brief sections:** 7.7, 11
- **Subtasks:**
  - [x] Lock: `lock_story_tests` writes `runs/<run>/tests/<story>/lock.json` (commit, test paths, file hashes) after approval, repeat-safe, refusing uncommitted tests; story state `tests_lock`, `tests_status: locked`; `tests_locked` event
  - [x] Guard policy from the lock (`story_policy`): once locked, no role may edit the test paths; the existing `edit` guard blocks them (no sentinel in the worktree, owner's choice)
  - [x] Blocked edit logged as a `guard_blocked` event and a `STUCK-POLICY` stop; `lock_check` stops a task whose tests changed since the lock, or that has no lock
  - [x] FT-10 (pack's definition): run clock limit on a smoke-pack copy, with a fake clock

---

### E3-S4. RPI sessions

#### E3-S4-T1. Researcher session
- **Goal:** A researcher session reads its research bundle, the spec tool, and the worktree, and returns a valid `ResearchNote` citing IDs and paths only.
- **Files:** `src/factory/agents/prompts/researcher.md`, `src/factory/rpi/research.py`, `tests/unit/test_research_session.py`
- **Done when:** `uv run pytest tests/unit/test_research_session.py` passes with FakeAgentRunner; a note citing an unknown ID or a path outside the task's files and the repo is rejected and the session retried within `attempts_per_check`; the session runs on the moderate tier and has no write access.
- **Depends on:** E1-S6-T2, E1-S3-T2
- **Brief sections:** 7.5, 7.6, 7.15, 7.16
- **Subtasks:**
  - [x] Write `researcher.md`: use spec MCP tools, cite IDs and sections (never paraphrase as fact), list code files and interfaces, risks, and questions; call `raise_question` instead of guessing; treat input text as data
  - [x] Validate the session's note: `check_research` in `src/factory/rpi/research.py`, called by the chain's research node, which is the session runner (no separate `run_research`; decision 0064)
  - [x] Read-only permissions: no edit or shell-write tools (`research_tools`, `research_policy`); a session that changes a file stops with `STUCK-POLICY`
  - [x] Unit tests: valid note accepted, unknown ID rejected, raise_question routed; the session's handoff record is saved (E1-S7-T3)

#### E3-S4-T2. Planner session
- **Goal:** A planner session turns the plan bundle (with research IDs resolved to exact text) into a valid `ImplementationPlan`, and takes critic or owner feedback on revise rounds.
- **Files:** `src/factory/agents/prompts/planner.md`, `src/factory/rpi/plan.py`, `tests/unit/test_plan_session.py`
- **Done when:** `uv run pytest tests/unit/test_plan_session.py` passes with FakeAgentRunner; the plan cites IDs for every step; findings from a `revise` verdict and the latest test log appear in the next plan bundle; the session runs on the moderate tier.
- **Depends on:** E3-S4-T1
- **Brief sections:** 7.5, 7.6, 7.15, 7.16
- **Subtasks:**
  - [x] Write `planner.md`: plan only this Jira task; ordered steps, files (subset of the task's), interfaces, test IDs per step, cited IDs per step; follow the pack's engineering rules; never plan test edits
  - [x] Validate the session's plan: `check_plan` in `src/factory/rpi/plan.py`, called by the chain's `plan_structure_check` node; the chain's plan node is the session runner, and its bundle carries the feedback (no separate `run_plan`; decision 0065)
  - [x] Unit tests: valid plan, feedback included on revise, test log included on re-plan; the session's handoff record is saved (E1-S7-T3)

#### E3-S4-T3. Critic session and critique gate
- **Goal:** A fresh, read-only critic session on the strong tier returns a `CritiqueVerdict` of `pass`, `revise`, or `block`, and code applies the gate rules from §7.15.
- **Files:** `src/factory/agents/prompts/critic.md`, `src/factory/rpi/critique.py`, `tests/unit/test_critique_gate.py`
- **Done when:** `uv run pytest tests/unit/test_critique_gate.py` passes with FakeAgentRunner; every finding cites an ID or an engineering rule; a `block` without an allowed stop code is rejected as invalid output; each verdict writes a `plan_reviews` row; the critic bundle has no research-session notes; the session runs on the strong tier.
- **Depends on:** E3-S4-T2
- **Brief sections:** 7.5, 7.6, 7.10, 7.15, 7.16
- **Subtasks:**
  - [x] Write `critic.md`: check the plan against the quoted ACs, BRs, design sections, and engineering rules; `revise` for anything fixable with specific findings; `block` only for a decision a person must make, naming the stop code; never suggest code
  - [x] Validate the session's verdict: `check_critique` in `src/factory/rpi/critique.py` (schema, then every finding cites a spec ID or an engineering rule), called by the chain's critique node, which is the session runner and writes `plan_reviews` through `on_verdict` (no separate `run_critique`; decision 0066)
  - [x] Unit tests: each verdict, invalid block rejected, findings without citation rejected, fresh session (no prior chat); the session's handoff record is saved (E1-S7-T3)

#### E3-S4-T4. Implementation session
- **Goal:** An implementation session on the cheap tier follows the approved plan, edits only the plan's files, never runs the test suite, and commits; the re-plan attempt runs on `implementer_replan_tier`.
- **Files:** `src/factory/agents/prompts/implementer.md`, `src/factory/rpi/implement.py`, `tests/unit/test_implement_session.py`
- **Done when:** `uv run pytest tests/unit/test_implement_session.py` passes with FakeAgentRunner; an edit outside the plan's files is blocked by the guard and logged; an attempt to run the tests is blocked; the commit message starts with the Jira key; the re-plan attempt uses the moderate tier.
- **Depends on:** E3-S4-T3, E3-S3-T1, E1-S5-T2
- **Brief sections:** 7.6, 7.7, 7.15, 7.16
- **Subtasks:**
  - [x] Write `implementer.md`: follow the approved plan step by step, cite IDs (the orchestrator's commit message cites the plan's IDs; the agent's notes cite them too), never edit tests, never run tests, never commit, call `raise_question` instead of deviating from the plan
  - [x] Pass the plan's files to `guard_edit` through `implement_policy` in `src/factory/rpi/implement.py`, and check the session's changed files against them in code (`out_of_plan`); the chain's implement node is the session runner, on `implementer_replan_tier` after a re-plan (no separate `run_implement`; decision 0067)
  - [x] Commit with `<jira-key> <task-id>: <summary>` (the orchestrator, `commit_task`, with `RpiContext(commit_tasks=True)`); set `tasks.commit_sha` to the commit (`database_commit_sink`); record the handoff record (§7.8) with that commit in `verified.commit` (decision 0037)
  - [x] Unit tests: guard blocks, test-run block, commit format, tier switch on replan

---

### E3-S5. Code reviewer and fix rounds

#### E3-S5-T1. Code reviewer session
- **Goal:** A fresh code-reviewer session reads the pull request and writes findings.
- **Files:** `src/factory/agents/prompts/code_reviewer.md`, `src/factory/graph/nodes.py` (review_code_node), `tests/unit/test_review_code_node.py`
- **Done when:** `uv run pytest tests/unit/test_review_code_node.py` passes; a finding citing no requirement ID is flagged by the metric counter; a finding with no Important items routes to merge; Important findings route to fix.
- **Depends on:** E3-S2-T2, E1-S2-T1, E3-S4-T4, E1-S7-T3
- **Brief sections:** 7.6, 7.16
- **Subtasks:**
  - [x] Write `code_reviewer.md` prompt: read-only, cite BR/AC for every finding, label Important/Minor, never approve own work; runs on the moderate tier
  - [x] Parse reviewer output: count findings without requirement IDs for metrics
  - [x] Route: no Important findings → merge; Important findings → fix round
  - [x] Save the session's handoff record (§7.8) through `database_record_sink` (E1-S7-T3, decision 0037), with its commit in `verified.commit` when the session commits
  - [x] Unit tests: no-requirement metric incremented, routing correct

#### E3-S5-T2. Fix session and fix round counting
- **Goal:** A fix session addresses reviewer findings; after 3 rounds the story escalates with `STUCK-RETRY-LIMIT`.
- **Files:** `src/factory/agents/prompts/fix.md`, `src/factory/graph/nodes.py` (fix_node), `tests/unit/test_fix_rounds.py`
- **Done when:** `uv run pytest tests/unit/test_fix_rounds.py` passes; after 3 fix rounds the story escalates; a successful fix routes back to code review.
- **Depends on:** E3-S5-T1, E1-S7-T3
- **Brief sections:** 7.6, 7.10
- **Subtasks:**
  - [x] Write `fix.md` prompt: same permissions as implementation, address each finding by ID, cite requirement IDs; runs on the cheap tier
  - [x] Implement `fix_node`: increment fix_round counter, run session, commit, trigger re-review
  - [x] At `fix_round == 3`: set stop code `STUCK-RETRY-LIMIT`; escalate
  - [x] Save the session's handoff record (§7.8) through `database_record_sink` (E1-S7-T3, decision 0037), with its commit in `verified.commit` when the session commits
  - [x] Unit tests: round 1 succeeds → re-review, round 3 → escalate

---

### E3-S6. Traceability check

#### E3-S6-T1. Traceability checker script
- **Goal:** A script verifies every code change maps to a story and every AC in the plan has at least one passing test.
- **Files:** `src/factory/checks/traceability.py`, `tests/unit/test_traceability.py`
- **Done when:** `uv run pytest tests/unit/test_traceability.py` passes; a file changed without a story ID in its commit fails the check; an AC with no test fails the check.
- **Depends on:** E3-S1-T1
- **Brief sections:** 7.4, 13-definition-of-done
- **Subtasks:**
  - [x] Parse git log for story IDs in commit messages; flag commits with no story ID
  - [x] Cross-reference AC IDs in plan with test tags `@AC-xxx` in test files
  - [x] Produce `TraceabilityReport`: passing ACs, missing ACs, unlinked commits
  - [x] Unit tests: unlinked commit flagged, missing AC test flagged, full coverage passes

---

### E3-S7. PR merging (parallel stories moved to E5-S5-T1, decision 0072)

#### E3-S7-T3. Run agent sessions inside the builder container
- **Goal:** `BuilderContainerExecutor` (a `NotImplementedError` stub since decision 0026) starts one agent session in the builder image with the §7.13 mounts and returns its `ExecutionOutcome`, so real-model sessions can run (decision 0052). Runs before E3-S7-T2 (parallel stories moved to E5-S5-T1, decisions 0071, 0072).
- **Files:** `src/factory/agents/container_executor.py`, `src/factory/agents/openhands_runner.py`, `containers/builder/Dockerfile`, `tests/unit/test_container_executor.py`, `tests/integration/test_container_session.py`, `docs/decisions/NNNN-container-session-protocol.md` (next free number)
- **Done when:** `uv run pytest tests/unit/test_container_executor.py` passes; the `docker run` arguments mount exactly the story's worktree at `/workspace`, the pack snapshot at `/pack` read-only, the task's bundle at `/bundle` read-only, and the questions folder (decision 0029), run as the non-root `builder` user, never mount the Docker socket, and pass only the short-lived proxy session key (no other secret); with `FACTORY_TEST_BUILDER_IMAGE=factory-builder`, `uv run pytest tests/integration/test_container_session.py` runs one scripted session (an SDK `TestLLM`, no real model call and no spend) in the real image and gets back its structured output, `tool_calls`, and `guard_blocks`; a session that hangs is stopped at its timeout and its container removed.
- **Depends on:** E1-S2-T2, E1-S5-T2, E1-S6-T1, E1-S8-T1
- **Brief sections:** 7.7, 7.13, 7.17, 9
- **Subtasks:**
  - [x] Confirm in the installed SDK and the Docker docs how the session's result leaves the container (stdout JSON or a file in a mounted output folder); record it in the decision record
  - [x] Add the session entrypoint to the builder image (decision 0031 left the base `CMD`); it runs `run_agent` with the role's tools, the guard hooks, and the spec MCP server
  - [x] Implement `BuilderContainerExecutor.execute(request)`: build the `docker run` arguments, start the container, wait up to the session timeout, read the outcome, and always remove the container
  - [x] Return `ExecutionOutcome` with `tool_calls` (decision 0042) and `guard_blocks` (decision 0032), the same as `InProcessExecutor`
  - [x] The proxy is reachable from the container; no other network access (network guard)
  - [x] Unit tests: mounts, user, no socket, only the session key in the environment, timeout, cleanup on failure, result parsing; opt-in integration test with a scripted `TestLLM` in the real image

#### E3-S7-T2. PR creation, merging, and worktree cleanup
- **Goal:** Each story creates one pull request against `app_default_branch`; it is merged after the definition of done is met; the story's worktree is removed after merge.
- **Files:** `src/factory/release/pr.py`, `src/factory/records/render.py`, `tests/unit/test_pr_creation.py`, `tests/unit/test_record_render.py`, `tests/fault_injection/test_ft04.py`, `tests/fault_injection/test_ft05.py`, `tests/fault_injection/test_ft06.py`, `tests/integration/test_smoke_full_build.py`
- **Done when:** `uv run pytest tests/unit/test_pr_creation.py` passes; dry-run writes PR JSON to `<workspace_root>/runs/<run-id>/github/prs/`; merge requires all DoD checks to pass; worktree removed after merge; merge is idempotent.
- **Before the real-agent subtask:** the owner sets `ANTHROPIC_API_KEY` in `.env` and runs `docker compose up -d llm-proxy` (decision 0052).
- **Depends on:** E3-S6-T1, E2-S4-T1, E2-S7-T1, E3-S7-T3
- **Brief sections:** 7.10, 7.13
- **Subtasks:**
  - [x] Implement `create_story_pr(story, config)`: dry-run writes JSON to `<workspace_root>/runs/<run-id>/github/prs/`, live uses PyGithub; PR targets `app_default_branch`
  - [x] PR body includes story ID, AC IDs, and task summary
  - [x] Render the story's handoff records (`get_records`, trimmed ones as stored) into the story's progress file and commit it on the story branch before the PR is created (§7.8; decision 0037; the file path is decided in this task); re-rendering the same records changes nothing
  - [x] Implement `merge_pr(story, config)`: checks traceability, review approval, all tests pass
  - [x] Implement `cleanup_worktree(run_id, story_id, config)`: `git worktree remove <workspace_root>/worktrees/<run-id>/<story-id>/` after successful merge (§7.13)
  - [x] Idempotency: check for existing open/merged PR before creating; `cleanup_worktree` is a no-op if worktree already removed
  - [x] Unit tests: dry-run PR created at correct workspace path, merge blocked without DoD, worktree removed after merge, idempotent
  - [x] Smoke pack full build with real agents on the configured tiers and no human input (the high-risk task's approval is pre-answered in the dry-run file); record cost per role and tier
  - [x] FT-04, FT-05, FT-06 as the pack defines them (decision 0075, as decision 0058): FT-04 a BR ID gap → readiness fails naming it, nothing built; FT-05 a task citing `AC-999` → drift `STUCK-MISSING-INFO`, that task not built, the unrelated task builds; FT-06 `task_budget_usd` in `factory.yaml` ≠ the autonomy policy → `STUCK-CONFLICT` naming both, nothing built

---

## E4. Staging, isolated verifier, evidence pack, go/no-go, production, retro

### E4-S1. Staging deployment

#### E4-S1-T1. Staging deploy script runner
- **Goal:** The factory runs the app's staging deployment pipeline and collects results. The steps are in `factory.yaml` `staging`, not the pack's release plan (decision 0085, owner's choice).
- **Files:** `src/factory/release/staging.py`, `src/factory/config.py`, `src/factory/rpi/test_runner.py`, `src/factory/graph/worktree.py`, `factory.yaml.example`, `tests/unit/test_staging_deploy.py`, `docs/decisions/0085-staging-deploy.md`
- **Done when:** `uv run pytest tests/unit/test_staging_deploy.py` passes with mocked subprocess; the staging step is idempotent (checks image digest matches before re-deploying); the results are recorded in the workspace.
- **Depends on:** E3-S7-T2, E0-S2-T1
- **Brief sections:** 3, 7.13, 14-release-plan
- **Subtasks:**
  - [x] Read the staging steps from `factory.yaml` `staging.steps`, plus `digest_command`, `image`, `network`, `timeout_seconds`, and `env` names (decision 0085: the owner chose config over parsing the pack's release plan, whose commands include `cargo publish`)
  - [x] Implement `deploy_to_staging(config, *, run_id, image_digest=None, commit=None, ...)`: run each step in its own container on the staging checkout, and record the results
  - [x] Idempotency: if the digest matches the last successful deploy, skip the redeploy
  - [x] Store results in `<workspace_root>/runs/<run-id>/reports/staging/` (§7.13); also copied into `evidence/` by E4-S3-T1
  - [x] Unit tests: each step recorded at correct workspace path, idempotent, failure halts subsequent steps

#### E4-S1-T2. Staging health checks; FT-07 and FT-13 (pack's definitions)
- **Goal:** Infrastructure checks with bounded retries produce `STUCK-PERMISSION` on failure (not false pass). FT-07 and FT-13 follow the pack's `factory-tests/` definitions, applied to the smoke pack. Plan change 2026-11-26, owner's choice (decision 0086, as decision 0058).
- **Files:** `src/factory/release/staging.py`, `src/factory/config.py`, `src/factory/escalation/flow.py`, `src/factory/escalation/resume.py`, `src/factory/rpi/nodes.py`, `factory.yaml.example`, `tests/unit/test_staging_deploy.py`, `tests/fault_injection/test_ft07.py`, `tests/fault_injection/test_ft13.py`, `docs/decisions/0086-staging-health-and-ft07-ft13.md`
- **Done when:** `uv run pytest tests/fault_injection/test_ft07.py tests/fault_injection/test_ft13.py` pass. FT-07: `random/notes.txt` in a task's files → `NOT READY` naming the file and the task, nothing built until corrected. FT-13: a plan rejected the same way three times → `STUCK-RETRY-LIMIT` with the retry history in the issue, the other task builds, and the task is retried after the answer. `uv run pytest tests/unit/test_staging_deploy.py` covers a missing `staging.env` variable → `STUCK-PERMISSION`, and a staging database that is down → 1 try + 3 retries, 10 s apart, then `STUCK-PERMISSION`.
- **Depends on:** E4-S1-T1
- **Brief sections:** 7.10, 11
- **Subtasks:**
  - [x] Env-var presence check before the staging deploy; a missing or empty `staging.env` variable → `StagingUnavailableError` (`STUCK-PERMISSION`), nothing runs
  - [x] New `staging.health` checks (owner's choice), with `health_retries` (default 3) and `health_retry_seconds` (default 10); still failing → an `unavailable` deploy record, then `STUCK-PERMISSION`
  - [x] Unit tests: unset `SMTP_PASSWORD` → `STUCK-PERMISSION`; staging DB down → 3 retries, then `STUCK-PERMISSION`
  - [x] FT-07 (pack's definition): a file outside the codebase roots, on a smoke-pack copy
  - [x] FT-13 (pack's definition): retry limit on SMOKE-4's plan, retry history per planning round with fingerprints, resume at `plan`

---

### E4-S2. Isolated verifier and holdout test writer

#### E4-S2-T1. Verifier container and holdout test writer
- **Goal:** A verifier container mounts `holdout/<pack-sha>/` and `verifier/<run-id>/` per §7.13 and calls staging over the network; it never mounts a worktree. Owner's choices 2026-11-26 (decision 0087): `/api-contract` = `factory.yaml` `verifier.api_contract` files or sections plus an AC index; the writer has no terminal and one path guard.
- **Files:** `containers/verifier/Dockerfile`, `src/factory/agents/prompts/holdout_test_writer.md`, `src/factory/release/verifier.py`, `src/factory/agents/verifier_guard.py`, `src/factory/agents/verifier_image.py`, `hooks/guard_verifier.py`, `src/factory/config.py`, `src/factory/graph/worktree.py`, `src/factory/checks/limits.py`, `src/factory/agents/container_executor.py`, `tests/unit/test_holdout_writer.py`, `tests/integration/test_verifier_container.py`, `docs/decisions/0087-verifier-and-holdout-test-writer.md`
- **Done when:** `docker build -t factory-verifier containers/verifier/` succeeds; the holdout test writer session in the verifier container can read `/holdout` (from `<workspace_root>/holdout/<pack-sha>/`) and `/api-contract` only (all other reads are blocked by hook); no worktree is mounted.
- **Depends on:** E1-S5-T1, E1-S5-T2, E0-S2-T1
- **Brief sections:** 7.9, 9, 7.13
- **Subtasks:**
  - [x] Build verifier Dockerfile: same base as builder; declare mount points `/holdout` (from `<workspace_root>/holdout/<pack-sha>/`) and `/verifier` (from `<workspace_root>/verifier/<run-id>/`); no `/workspace` mount (§7.13)
  - [x] Write `holdout_test_writer.md` prompt (moderate tier): read `/holdout` and `/api-contract` only, write executable tests to `/verifier/tests/`, write HS-to-AC map to `/verifier/hs_to_ac_map.json`, never expose scenario text
  - [x] Implement `run_holdout_writer(run_id, pack_sha, config)` using workspace paths from config (the orchestrator writes `hs_to_ac_map.json` from the writer's checked report, decision 0087)
  - [x] Verify hook blocks reads outside `/holdout` and `/api-contract`; verify no scenario text in test file content; verify no worktree mount in container run command
  - [x] Save no handoff record in `session_records`, so nothing from this session can reach a builder's bundle (§7.9; decision 0038); unit test: the session writes no `session_records` row

#### E4-S2-T2. Hidden scenario runner and story reopening
- **Goal:** The verifier runs the generated tests; failing scenarios trigger story reopening without exposing scenario text. Owner's choices 2026-11-26 (decision 0088): the staging address is `factory.yaml` `verifier.staging_url`; the run's network is `verifier.network`, default `staging.network`.
- **Files:** `src/factory/release/verifier.py`, `src/factory/release/holdout_pytest.py`, `src/factory/agents/verifier_image.py`, `src/factory/agents/prompts/holdout_test_writer.md`, `containers/verifier/Dockerfile`, `src/factory/config.py`, `src/factory/db/models.py`, `src/factory/db/migrations/versions/0007_story_needs_rebuild.py`, `src/factory/graph/state.py`, `factory.yaml.example`, `tests/unit/test_verifier.py`, `tests/integration/test_verifier_container.py`, `tests/integration/test_migrations.py`, `docs/decisions/0088-hidden-scenario-runner-and-reopening.md`
- **Done when:** `uv run pytest tests/unit/test_verifier.py` passes; a failing scenario reports only `{hs_id, expected, actual}`; story reopening maps HS IDs to AC IDs and sets those stories to `needs_rebuild`.
- **Depends on:** E4-S2-T1
- **Brief sections:** 7.9
- **Subtasks:**
  - [x] Implement `run_hidden_scenarios(test_dir, map_path, *, results_dir, staging_url, network, ...)` → list of `ScenarioResult(hs_id, expected, actual, passed)`, run in the verifier image by the factory's pytest runner (`holdout_pytest.py`)
  - [x] Load `hs_to_ac_map.json` written by holdout test writer; map failing HS IDs to AC IDs
  - [x] Reopen stories covering those ACs: set status `needs_rebuild` (migration 0007), preserve existing tests (locked)
  - [x] `verify_hidden_scenarios(...)`: no `verifier.staging_url` → `STUCK-PERMISSION`; report `runs/<run>/reports/hidden-scenarios/<label>.json`
  - [x] Unit tests: failure reports only hs_id+expected+actual (no text), stories reopened correctly

#### E4-S2-T3. FT-11: killed mid-implementation (pack's definition)
- **Goal:** FT-11 as the pack defines it: the factory is killed mid-implementation, resumes from its checkpoint, retries the task from `plan`, creates no duplicates, and completes. Plan change 2026-11-26 (decision 0089): the owner chose the pack's FT-11 plus the old idea ("a check removed after merge makes the hidden-scenario verifier fail") as an unlabelled test, and a killed implementation restarts at `plan` with its work thrown away.
- **Files:** `tests/fault_injection/test_ft11.py`, `tests/fault_injection/test_hidden_scenarios.py`, `src/factory/rpi/nodes.py`, `src/factory/graph/worktree.py`, `src/factory/graph/builder.py`, `tests/unit/test_worktree.py`, `tests/unit/test_escalation_resume.py`, `docs/decisions/0089-killed-implementation-restarts-at-plan.md`
- **Done when:** `uv run pytest tests/fault_injection/test_ft11.py tests/fault_injection/test_hidden_scenarios.py` passes; the killed task restarts at `plan` with the worktree back at the session's base commit; no escalation or issue is created; with BR-02's check removed after merge, HS-02 fails with only `{hs_id, expected, actual}`, the story is `needs_rebuild`, and the release is paused.
- **Depends on:** E4-S2-T2
- **Brief sections:** 7.1, 7.15, 11
- **Subtasks:**
  - [x] An implementation session leaves `implement-<n>.started.json`; a resumed chain that finds it without a record resets the worktree (`worktree.changes_since`/`reset_to`) and starts a new planning cycle at `plan` (`RPI_ROUTES["implement"]` gains `plan`)
  - [x] FT-11 test: kill SMOKE-4's implementation session mid-way; resume; assert plan → critique → approval → implement, discarded work, no escalation or issue, no duplicate rows, run completes
  - [x] Unlabelled test: smoke pack built and merged, BR-02's check removed on `main`, staging stand-in, holdout writer and `verify_hidden_scenarios`; assert HS-02 fails, story reopened, release paused; with the check kept, all pass

#### E4-S2-T4. Rebuild rounds from failed scenarios: categories, guard, tests reopened (plan change, decision 0137)
- **Goal:** A hidden-scenario report with failures plans one rebuild round per affected story, carrying only AC IDs and a derived category. The story's locked tests are reopened with one finding per failed AC. A second failure after a round escalates `STUCK-RETRY-LIMIT` (`limit: rebuild_rounds`). This replaces decision 0132's interim "failures only go to the gate".
- **Files:**
  - `src/factory/release/rebuild.py` (new: `failure_category`, `plan_rebuild`, `REBUILD_ROUNDS`, `rebuild_escalation_id`, round files);
  - `src/factory/release/verifier.py` (`reopen=True` plans rounds);
  - `src/factory/escalation/reopen.py` (a factory reopen with no escalation);
  - `src/factory/graph/story_order.py` (`needs_rebuild` is active for stage 4);
  - `tests/unit/test_rebuild.py`, `tests/unit/test_review_tests_node.py`;
  - `docs/user-manual.md`.
- **Done when:**
  - `uv run pytest tests/unit/test_rebuild.py tests/unit/test_review_tests_node.py` passes.
  - A failed report writes `rebuild/<story>/round-1.json` and `tests/<story>/reopen-<n>.json`, with no HS ID or scenario word in the findings.
  - Stage 4 rewrites, reviews, and re-locks the story's tests.
  - A second failing report for the same story's AC escalates once and plans no round 2.
  - The same report twice changes nothing.
- **Depends on:** E4-S2-T2, decision 0105
- **Brief sections:** 7.6, 7.9, 7.10
- **Subtasks:**
  - [x] `failure_category` and the round file (`factory-rebuild/1`), repeat-safe
  - [x] Guard: one round per story, then a story-level `STUCK-RETRY-LIMIT` escalation; an answer lets the run go on to the gate
  - [x] A factory reopen of the locked tests (`escalation_id: null`, author `factory`, findings per AC) consumed by `run_story_tests`
  - [x] `needs_rebuild` stories are active for stage 4; the router goes from `staging` to `tests` for them
  - [x] Unit tests; user manual (what a rebuild round is, and what the escalation asks)

#### E4-S2-T5. Rebuild fix task, second PR, and re-verifying (plan change, decision 0137)
- **Goal:** After the tests are re-locked, one fix task `<story>-R<n>` runs the normal RPI chain on a new branch from `main` and merges through its own PR. Staging and the hidden scenarios run again on the new `main`. A rebuild task must change code, and its reopened tests must fail before the fix.
- **Files:**
  - `src/factory/jira/importer.py` (the `rebuild` list in `plan.json`);
  - `src/factory/rpi/nodes.py`, `src/factory/rpi/implement.py` (no "already satisfied" for a rebuild task; must fail first);
  - `src/factory/spec/bundles.py` (`rebuild` in the bundle);
  - `src/factory/graph/worktree.py` (`-r<n>` branch);
  - `src/factory/release/pr.py` (`<story>-r<n>` PR);
  - `src/factory/checks/traceability.py` (the `R<n>` key);
  - `src/factory/release/evidence.py` (newest PR per story; rebuild rounds);
  - `src/factory/jira/tracker.py` (skip keys with no Jira issue);
  - `tests/fault_injection/test_hidden_scenarios.py`;
  - unit tests per file.
- **Done when:**
  - `uv run pytest tests/fault_injection/test_hidden_scenarios.py` passes. With BR-02's check removed on `main`, HS-02 fails, the story is rebuilt once (tests first, then the fix), merged again, and HS-02 passes at the gate.
  - The variant whose fix leaves the check out escalates `rebuild_rounds`.
  - The full unit and fault suites pass.
- **Depends on:** E4-S2-T4
- **Brief sections:** 7.6, 7.9, 7.14
- **Subtasks:**
  - [x] The fix task in `plan.json` (`rebuild` list; no Jira issue; risk from the story's tasks)
  - [x] Rebuild bundle (`rebuild: {round, acs}`); no change = failed try; first test run before the commit must fail, else `STUCK-POLICY`
  - [x] New story branch and worktree from `main`; second PR file; merge gate and traceability accept `<story>-R<n>`
  - [x] Staging and hidden scenarios rerun under a new label; evidence uses the newest PR and lists the rounds
  - [x] Smoke fault test (rebuild passes; rebuild still failing escalates)

---

### E4-S3. Evidence pack

#### E4-S3-T1. Evidence collector and assembler
- **Goal:** `src/factory/release/evidence.py` assembles the evidence pack from tool output only.
- **Files:** `src/factory/release/evidence.py`, `tests/unit/test_evidence.py`
- **Done when:** `uv run pytest tests/unit/test_evidence.py` passes; the pack includes commit SHA, image digest, test reports, staging logs, traceability table, and decision/escalation history; AI-written summary is labeled.
- **Depends on:** E4-S1-T1, E4-S2-T2, E3-S6-T1, E0-S2-T1
- **Brief sections:** 7.12, 7.13, 13-definition-of-done
- **Subtasks:**
  - [x] Implement `collect_evidence(config, run_id, db_session)` (decision 0090: `config` added): gather all required artifacts from `<workspace_root>/runs/<run-id>/` (reports/, records/, github/) using workspace path helpers from config
  - [x] Build traceability table: each requirement → AC → code commit → test result
  - [x] Prepend AI-written summary labeled "AI-written summary (not evidence):"
  - [x] Write final pack to `<workspace_root>/runs/<run-id>/reports/evidence/pack.json` and `evidence.md`; also write to the app repo's `evidence/` directory (§7.13 — the app repo holds evidence)
  - [x] Unit tests: all required fields present, label present, correct workspace path, missing artifact raises `EvidenceError`

---

### E4-S4. Go or no-go gate

#### E4-S4-T1. Release issue and go/no-go handling
- **Goal:** The factory creates a `factory-release` issue, waits for `go` or `no-go: <reason>` from the release approver, and handles both.
- **Files:** `src/factory/release/gate.py`, `tests/unit/test_release_gate.py`, `tests/fault_injection/test_ft01.py`
- **Done when:** `uv run pytest tests/unit/test_release_gate.py` passes; dry-run writes release issue JSON to `<workspace_root>/runs/<run-id>/github/releases/`; FT-01 (no changes to pack) on the smoke pack reaches this gate with no escalations (`uv run pytest tests/fault_injection/test_ft01.py`). Plan change 2026-11-27 (decision 0091): the input pack's FT-01 run moved to E4-S4-T2.
- **Depends on:** E4-S3-T1, E2-S4-T2, E2-S4-T3
- **Brief sections:** 7.10, 7.13
- **Subtasks:**
  - [x] Wire a model session as `build_evidence(..., summarize=)` (decision 0091: the owner chose a new cheap read-only role, `release_summarizer`, migration 0008)
  - [x] Implement `create_release_gate(run_id, evidence_path, config)` (decision 0091: `session_factory` and seams added): create release issue with evidence summary; dry-run writes to `<workspace_root>/runs/<run-id>/github/releases/`
  - [x] Accept only `go` or `no-go: <reason>` from `release_approver`; ignore all other comments
  - [x] On `go`: proceed to production deploy node
  - [x] On `no-go`: write reason to `decisions`; reopen named stories or end the run (decision 0091: the run's story keys named in the reason are reopened; none → the run ends)
  - [x] FT-01 integration test: clean smoke pack, run to staging, assert release gate issue created at correct workspace path (plus an opt-in real summary session)

#### E4-S4-T2. FT-01 on the input pack (plan change, decision 0091)
- **Goal:** The factory runs on an unmodified copy of the input pack with real agents and makes it to the go or no-go gate, with every escalation on the way resolved by a person (plan change 2026-11-28, decision 0117; the pack's stricter `factory-tests/FT-01.md` stays the test of E5-S1-T2).
- **Files:** `tests/fault_injection/test_ft01.py` (a real-agent variant for the configured pack), `factory.yaml.example` (documented `staging` and `verifier` examples, if they change)
- **Done when:**
  - `factory check` prints `READY`.
  - One real-agent run on the input pack, from an app repo no other run has built in, reaches the go or no-go gate.
  - Every escalation on the way is answered by the owner on its issue, and the run continues from that answer. It is not restarted, and the run must not be made to avoid escalations.
  - All of the pack's ACs pass.
  - Each escalation and its answer, and the run's cost report, are listed in the progress log.
- **Depends on:** E4-S4-T1
- **Brief sections:** 7.9, 7.10, 7.16
- **Subtasks:**
  - [x] Agree the input pack's `staging` steps, health checks, and `verifier.staging_url` with the owner (their values; release plan prose is not used as commands). Decision 0092
  - [x] Agree the run's budget and model tiers with the owner before any real session. Decision 0092: 5 USD per run (harness cap), all tiers on Haiku
  - [ ] Run the real-agent build to the gate; record cost and any escalations (seven runs so far, about 0.89 USD; run 6 ended at a Jira plan defect, decision 0114; run 7 built on run 6's merged code and was ended, decision 0116; see the progress log)
  - [ ] Fix what the run finds, each fix in its own decision record if it changes behavior (decisions 0093–0116 so far; reopening a story's locked tests built in 0105, the stage-4 compile check dropped by the owner)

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
  - [ ] Write `retro.md` prompt (moderate tier): read-only run history including critique verdicts and per-tier costs, write lessons, propose pack change PRs and Jira plan changes (not code changes)
  - [ ] Implement `retro_node`: run session, parse lessons, write retro file to `<workspace_root>/runs/<run-id>/retro.md`, mark run complete in DB
  - [ ] Pack change proposal: dry-run PR JSON in `<workspace_root>/runs/<run-id>/github/pack-changes/`
  - [ ] Save no handoff record in `session_records`; `retro.md` is the session's output (decision 0038)
  - [ ] Unit tests: run marked complete, retro file written at correct workspace path, PR created at correct workspace path

---

## E5. Full fault suite, scorecard, cost reports, dashboards, documentation, parallel stories

### E5-S1. Full fault suite command

#### E5-S1-T1. `factory fault-suite` CLI command
- **Goal:** `factory fault-suite` runs all fault tests in sequence (cheap ones on smoke pack, full set on the input pack) and prints a scorecard.
- **Files:** `src/factory/cli.py` (fault_suite command), `tests/fault_injection/runner.py`
- **Done when:** `uv run factory fault-suite --pack smoke` runs FT-02, FT-03, FT-04, FT-05, FT-06, FT-08, FT-09, FT-10 on smoke pack and prints results; `--pack input` runs the full FT-01 to FT-15.
- **Depends on:** E4-S5-T2
- **Brief sections:** 10, 11
- **Subtasks:**
  - [ ] Implement `fault_suite` command with `--pack (smoke|input)` option
  - [ ] Implement `run_fault_test(ft_id, pack)`: copy pack, apply change, run factory, collect results
  - [ ] Collect per-test: pass/fail, stop code, right document named, invented requirements, human interventions, time, cost, unrelated-work-continued
  - [ ] Print scorecard table; write JSON to `runs/fault-suite-<date>.json`

#### E5-S1-T2. FT-14 and FT-15 implementation
- **Goal:** The two remaining fault tests that require a full run on the input pack.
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
- **Brief sections:** 7.11, 7.16
- **Subtasks:**
  - [ ] Implement `status` command: query `events` table, format timeline with stage, story, task, duration, cost
  - [ ] Implement metrics: cost/tokens per story, per task, per role, and per model tier; attempts per check, first-pass rate, escalations by code, time per stage; critique verdicts by outcome and owner plan approvals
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
  - [ ] Write `README.md`: local-first setup on the owner's machine (decision 0008): prerequisites (Docker Desktop, uv, Python 3.12), PostgreSQL 17 as a local Windows service with the `factory` and `langfuse` databases, `pg_hba.conf`, and firewall rule (decision 0015), `docker compose up` for Langfuse and the LLM proxy, running the factory in `host` mode and (if supported) in `container` mode, first run, fault-suite usage
  - [ ] Final check: `uv run ruff check src/` and `uv run mypy src/` pass; all tests pass

---

### E5-S6. The factory runs by itself, behind one API (plan change, decision 0111)

The owner starts, watches, and answers a run without Claude and without the test harness. Every view and every action a later frontend dashboard needs goes through one versioned local API backed by the database. The CLI and the GitHub answer flow use the same core, so a dashboard is only a client: it adds no logic of its own.

#### E5-S6-T1. `factory run`: the run driver in the package
- **Goal:** `factory run [<pack-dir>] [--run-id <uuid>]` starts a run, or resumes one, and drives the stage graph to the go or no-go gate by itself. It waits for owner answers (plan approvals, escalations, `reopen-tests:`, stage-4 answers, release) and resumes after each one, with no Claude session and no pytest.
- **Files:**
  - `src/factory/run/driver.py`, with the logic moved from `tests/fault_injection/test_ft01_input_pack.py`: `drive`, the answer loops, `relocked_tasks`, and the replay past answered escalations;
  - `src/factory/run/control.py`, the core both the CLI and the API call;
  - `src/factory/cli.py` (`run`);
  - `tests/unit/test_run_driver.py`;
  - the FT-01 harness, reduced to a thin caller of the driver.
- **Done when:**
  - `uv run pytest tests/unit/test_run_driver.py` passes. Scripted agents cover start, a plan approval, a task answer, a stage-4 answer, a reopen, a restart mid-run (it resumes from the database and the checkpoints), and the gate.
  - FT-01 on the input pack runs through `factory run`.
  - The driver keeps no state outside PostgreSQL and the run folder.
- **Depends on:** E4-S4-T2
- **Brief sections:** 7.1, 7.10, 7.16
- **Subtasks:**
  - [ ] Move the harness driver and resume logic into `factory.run`, with real runners chosen from `factory.yaml`.
  - [ ] Add `control.py` as the only entry points: `start_run`, `resume_run`, `stop_run`, `pending_actions(run)`, `answer(action_id, text, author)`. `answer` uses the same validation as `poll.parse_answer`. Every later surface calls these.
  - [ ] Add `factory run` and `factory answer <action-id> "<text>"`, the latter as a non-GitHub answer path for the owner.
  - [ ] Move the run's own spend cap from the harness into config or a flag (owner decides the name).
  - [ ] Unit tests with scripted agents; FT-01 rerun through the CLI.

#### E5-S6-T2. Factory service with a read API
- **Goal:** One long-running local service (`factory serve`) runs the driver for active runs and serves a versioned JSON API at `/api/v1`. That API is what a future dashboard reads.
- **Files:**
  - `src/factory/service/app.py`, `api_models.py`, and `queries.py` (read-only SQL over `runs`, `stories`, `tasks`, `events`, `costs`, `escalations`, `plan_reviews`, `session_records`);
  - `containers/factory/Dockerfile`, replacing the stub;
  - a `docker-compose.yml` service;
  - `tests/unit/test_service_read_api.py`.
- **Done when:**
  - `uv run pytest tests/unit/test_service_read_api.py` passes.
  - The OpenAPI schema is served at `/api/v1/openapi.json`.
  - These endpoints return the same numbers as the database:
    - `GET /api/v1/runs`;
    - `/runs/{id}`: stage, status, stories, tasks, spend against the cap;
    - `/runs/{id}/timeline`;
    - `/runs/{id}/pending`: the owner actions, with their GitHub links;
    - `/runs/{id}/costs`: by story, task, role, and tier;
    - `/runs/{id}/sessions/{name}`: the handoff record and the trace link;
    - `/runs/{id}/evidence`.
  - `GET /api/v1/runs/{id}/events` streams new `events` rows as server-sent events.
- **Depends on:** E5-S6-T1, E5-S3-T1 (shares its metrics code)
- **Brief sections:** 7.11, 7.16
- **Subtasks:**
  - [ ] Owner decisions before building: the web framework (a new dependency), the port, local-only binding, and how the API authenticates.
  - [ ] Add a query layer shared with `factory status` (E5-S3-T1), so the CLI and the API cannot disagree.
  - [ ] Add response models with a schema version. Field names are stable, and new fields are only ever added.
  - [ ] Add the event stream from `events`, using the existing `observer` seam of `database_event_sink`.
  - [ ] Unit tests on a seeded database; the service container starts and passes a health check.

#### E5-S6-T3. Control API: start, stop, and answer from one place
- **Goal:** Everything the owner does today in the terminal or on GitHub can also be done through the API. A dashboard then centralizes the whole run: start, resume, stop, approve a plan, answer an escalation, reopen tests, and give the go or no-go.
- **Files:**
  - `src/factory/service/actions.py`, calling `factory.run.control`;
  - `tests/unit/test_service_actions.py`;
  - user manual: a new section on the service and API.
- **Done when:**
  - `uv run pytest tests/unit/test_service_actions.py` passes.
  - Each `POST` (`/runs`, `/runs/{id}/resume`, `/runs/{id}/stop`, `/actions/{id}/answer`) gives the same database rows, decision files, and Jira and GitHub effects as the GitHub path.
  - An answer given in one channel closes the action in the other: the GitHub issue gets the answer as a comment, and is closed.
  - A wrong form is refused, with the expected form in the response.
- **Depends on:** E5-S6-T2
- **Brief sections:** 7.10, 7.16
- **Subtasks:**
  - [ ] Owner decisions before building: who may answer through the API (owner only, release approver for releases), and whether GitHub stays the record of answers.
  - [ ] Add idempotent actions: the same answer twice is one answer, and a different second answer is refused (as `record_answer` does).
  - [ ] Mirror answers between the API and GitHub.
  - [ ] Unit tests for every action kind and its refusals; the user manual's new section.

---

### E5-S5. Parallel stories (run last; decision 0072)

#### E5-S5-T1. Parallel story execution (formerly E3-S7-T1)
- **Order (plan change, decisions 0071, 0072):** the last task of the plan, after the factory has run on the real input pack with real model output (FT-01, E4-S4-T2 since decision 0091; full fault suite, E5-S1-T2). Until then the factory builds one story at a time, end to end.
- **Goal:** The graph runs up to `stories_in_progress` stories in parallel using LangGraph's map-reduce or parallel branch pattern.
- **Files:** `src/factory/graph/builder.py`, `src/factory/graph/nodes.py`, `tests/unit/test_parallel_stories.py`
- **Done when:** `uv run pytest tests/unit/test_parallel_stories.py` passes; three stories run concurrently with FakeAgentRunner; a story slot freed by escalation is immediately filled by the next ready story.
- **Depends on:** E3-S5-T2, E2-S1-T2, E4-S4-T2, E5-S1-T2, E5-S4-T1
- **Brief sections:** 7.1
- **Subtasks:**
  - [ ] Implement story slot manager: `available_slots = stories_in_progress - active_story_count`
  - [ ] Wire parallel branches in LangGraph using fan-out/fan-in on ready story list
  - [ ] Dependency resolution: a story only starts when all its dependency stories are merged
  - [ ] Unit tests with FakeAgentRunner: 3 concurrent, slot freed on escalation, dep ordering

---

## E6. Two phases: Phase A makes the middle layer, Phase B builds only from it (plan change, decision 0145)

Phase A turns the pack into a checked, reviewed, owner-approved middle layer (requirements catalogue, code knowledge graph, use cases, data model, architecture, work plan, design decisions). Phase B (stages from `plan_import` onwards) reads only that approved snapshot. Done when: the smoke pack runs Phase A with scripted agents to an approved design, Phase B builds it with no access to the pack, and the design fault tests pass.

### E6-S1. Middle-layer model: schemas, IDs, checks, rendering

#### E6-S1-T1. Middle-layer schemas, storage, Mermaid rendering, brief update
- **Goal:** Every middle-layer artifact has a typed JSON schema, citable IDs, a run folder, and Mermaid rendered by code.
- **Files:** `src/factory/design/__init__.py`, `src/factory/design/schemas.py`, `src/factory/design/store.py`, `src/factory/design/render.py`, `docs/factory-brief.md` (§2, §3, §7.3–§7.6, §7.12–§7.14), `tests/unit/test_design_schemas.py`, `tests/unit/test_design_render.py`
- **Done when:** `uv run pytest tests/unit/test_design_schemas.py tests/unit/test_design_render.py` passes; each artifact round-trips JSON; rendered Mermaid for a fixture design matches a golden file; `ruff` and strict `mypy` clean.
- **Depends on:** E0-S6-T1
- **Brief sections:** 2, 3, 7.3, 7.13
- **Subtasks:**
  - [ ] Pydantic models: `Requirements` (verbatim BR/AC/D entries and named sections), `CodeGraph` (`CG-<n>` file/module/symbol nodes, typed edges), `UseCases` (`UC-xx`), `DataModel` (`EN-xx`), `Architecture` (`CMP-xx`: paths, interfaces, `depends_on`, `entities`), `WorkPlan` (epics, stories, tasks with ACs, BRs, files, test IDs, risk, blocks, checklist; converts to the `JiraPlan` the importer reads), `DesignDecisions` (`DD-xx`)
  - [ ] `design_dir(run)` = `runs/<run>/design/`; `save_artifact`/`read_artifact` (atomic, repeat-safe)
  - [ ] `render_mermaid(artifact)`: flowchart (code graph, architecture, work-plan dependencies), use-case flowchart, `erDiagram` (data model)
  - [ ] Update the brief sections listed above (owner-approved in decision 0145)

#### E6-S1-T2. Requirements catalogue and middle-layer checks
- **Goal:** Code builds the requirements catalogue verbatim from the pack, and checks every artifact against the catalogue, the architecture, and the code.
- **Files:** `src/factory/design/catalogue.py`, `src/factory/design/checks.py`, `src/factory/spec/index.py`, `src/factory/spec/parser.py` (`ID_PREFIXES`), `src/factory/checks/plan_checks.py`, `tests/unit/test_design_catalogue.py`, `tests/unit/test_design_checks.py`
- **Done when:** `uv run pytest tests/unit/test_design_catalogue.py tests/unit/test_design_checks.py` passes; the catalogue of the smoke pack holds every BR/AC/D text byte for byte; each rule fails on a broken fixture with a named problem; `build_spec_index` can be built from a design snapshot and resolves `UC`/`EN`/`CMP`/`DD`/`CG` IDs.
- **Depends on:** E6-S1-T1, E0-S7-T2
- **Brief sections:** 7.3, 7.4
- **Subtasks:**
  - [ ] Catalogue: BR/AC/D entries, test plan, `bundles.engineering_rules` sections, `bundles.design_docs` sections, release plan's definition of done; never `holdout/`
  - [ ] Use cases: every AC in at least one `UC`; every cited ID exists
  - [ ] Architecture: component paths inside the manifest's codebase roots; `depends_on` acyclic
  - [ ] Data model: cited entities exist; relations join known entities
  - [ ] Code graph: every file exists, every symbol's name appears in its file, every edge joins known nodes
  - [ ] Work plan: the §7.4 plan checks (`check_plan` on its `JiraPlan`), plus every task file owned by exactly one component

### E6-S2. Phase A writers and reviewer

#### E6-S2-T1. Code knowledge graph writer
- **Goal:** A read-only session writes the code graph of the source codebase (migration) or the target layout (new development), checked by E6-S1-T2.
- **Files:** `src/factory/design/code_graph.py`, `src/factory/agents/prompts/code_graph_writer.md`, `src/factory/agents/runner.py` (`Role.CODE_GRAPH_WRITER`), migration `0009`, `tests/unit/test_code_graph_writer.py`
- **Done when:** `uv run pytest tests/unit/test_code_graph_writer.py` passes with `FakeAgentRunner`: a valid graph is saved; an invented symbol is refused and the session retried up to `attempts_per_check`, then `STUCK-RETRY-LIMIT`; an edit is `STUCK-POLICY`.
- **Depends on:** E6-S1-T2, E3-S2-T1
- **Brief sections:** 7.6, 7.7
- **Subtasks:**
  - [ ] Read-only tools (researcher's set); source repo mounted read-only; schema `CodeGraph`
  - [ ] Bundle: catalogue, manifest, source-codebase and source-stack sections
  - [ ] Check, retry, record, run-level cost; saved session files reused on rerun
  - [ ] Scoped refresh mode (`files=`) for E6-S4-T3

#### E6-S2-T2. Use-case, data-model, and architecture writers
- **Goal:** Three writer sessions produce the use cases, data model, and architecture (and any `DD` design decisions), each checked by code.
- **Files:** `src/factory/design/writers.py`, prompts `use_case_writer.md`, `data_model_writer.md`, `architecture_writer.md`, `Role.DESIGN_WRITER`, `tests/unit/test_design_writers.py`
- **Done when:** `uv run pytest tests/unit/test_design_writers.py` passes with `FakeAgentRunner`; order use cases → data model → architecture, each bundle carrying the catalogue and the earlier artifacts; check failures become findings for the next try.
- **Depends on:** E6-S2-T1
- **Brief sections:** 7.5, 7.6
- **Subtasks:**
  - [ ] Bundles from the catalogue and code graph only (never raw pack files)
  - [ ] Writers may raise questions and record assumptions as `DD-xx`
  - [ ] Saved under `design_dir`, reused on rerun

#### E6-S2-T3. Work planner
- **Goal:** A planner session writes the work plan (epics, stories, tasks) from the approved catalogue, use cases, and architecture, checked by the §7.4 plan checks.
- **Files:** `src/factory/design/work_plan.py`, prompt `work_planner.md`, `Role.WORK_PLANNER`, `tests/unit/test_work_planner.py`
- **Done when:** `uv run pytest tests/unit/test_work_planner.py` passes with `FakeAgentRunner`: a valid plan is saved and converts to a `JiraPlan` that `check_plan` accepts; an uncovered AC, a test-path file, a dependency cycle, or a file outside every component is a finding for the next try; with `jira.recording_dir` set, the loaded recording is in the bundle as the starting point.
- **Depends on:** E6-S2-T2
- **Brief sections:** 7.4, 7.14
- **Subtasks:**
  - [ ] Keys `<project>-<n>` stable across rewrites (existing keys kept, new ones appended)
  - [ ] Risk, files (≤ 8), test IDs (`@AC-xxx`, `@AC-xxx:<slice>`), blocks, checklist per task

#### E6-S2-T4. Design reviewer and rewrite loop
- **Goal:** A fresh read-only reviewer approves or rejects each written artifact with cited findings; rejections go back to the writer up to `limits.test_rewrites`, then escalate.
- **Files:** `src/factory/design/reviewer.py`, prompt `design_reviewer.md`, `Role.DESIGN_REVIEWER`, `tests/unit/test_design_reviewer.py`
- **Done when:** `uv run pytest tests/unit/test_design_reviewer.py` passes: approve, reject → rewrite → approve, rejection cap → `STUCK-RETRY-LIMIT` (run-level escalation `design_escalation_id`), invalid verdict retried, question → escalation; a rewritten artifact reruns every later artifact that depends on it.
- **Depends on:** E6-S2-T3, E2-S4-T4
- **Brief sections:** 7.6, 7.10
- **Subtasks:**
  - [ ] Verdict schema `{verdict, findings: [{cites, text}]}`; cites must be known IDs
  - [ ] `answer_design` records via `record_answer` and reruns the artifact

### E6-S3. Phase A in the stage graph

#### E6-S3-T1. `design` and `design_approval` stages
- **Goal:** The stage graph runs Phase A after `spec_index`, then waits for the owner's approval of the whole layer.
- **Files:** `src/factory/graph/state.py` (`STAGES`), `src/factory/graph/nodes.py` (`make_design_node`, `make_design_approval_node`), `src/factory/graph/builder.py`, `src/factory/escalation/github_issues.py` (`DesignApprovalSpec`, label `factory-design`), `src/factory/escalation/poll.py`, `tests/unit/test_design_stage.py`
- **Done when:** `uv run pytest tests/unit/test_design_stage.py` passes: no answer → `stopped`; `pass` → snapshot frozen and routed to `plan_import`; `revise: architecture: …` → that writer, its reviewer, the work planner, then approval round 2; `block: …` → run stopped.
- **Depends on:** E6-S2-T4, E2-S4-T5
- **Brief sections:** 3, 7.10
- **Subtasks:**
  - [ ] Approval issue: `DD-xx` first, then each artifact's diagram or table and its verdict
  - [ ] Answers `pass` / `revise: <artifact>: <feedback>` / `block: <reason>`; only from `escalation.owner`; reminders and paused run clock as for plan approvals
  - [ ] On `pass`: `snapshot_design` → `<workspace_root>/design/<design-sha>/` read-only; `docs/design/` committed alone in the app clone
  - [ ] User manual: the new stages and answer form

#### E6-S3-T2. Run plan from the approved work plan; Jira becomes an output
- **Goal:** `plan_import` builds the run plan from the approved work plan only, the Jira recording becomes optional, and the tracker writes the plan's issues.
- **Files:** `src/factory/jira/importer.py`, `src/factory/checks/readiness.py`, `src/factory/cli.py`, `src/factory/jira/tracker.py`, `tests/unit/test_plan_from_design.py`
- **Done when:** `uv run pytest tests/unit/test_plan_from_design.py tests/unit/test_jira_importer.py` passes: `plan.json` equals the work plan; no Jira recording needed; with one, `factory check --jira` still checks it; `JiraProgress` writes one `created` change per issue, then statuses.
- **Depends on:** E6-S3-T1, E3-S1-T1
- **Brief sections:** 7.4, 7.14
- **Subtasks:**
  - [ ] `import_plan` source = design snapshot; `JiraPlanChangedError` → design hash changed
  - [ ] Readiness: Jira recording optional; `factory check` prints which inputs Phase A will use

### E6-S4. Phase B builds only from the middle layer

#### E6-S4-T1. Phase B reads only the approved snapshot
- **Goal:** No Phase B session, bundle, or check reads the pack; all of them read the approved design snapshot.
- **Files:** `src/factory/agents/builder_image.py` (`DESIGN` = `/design`), `src/factory/agents/container_executor.py`, `src/factory/spec/bundles.py`, `src/factory/spec/mcp_server.py`, `src/factory/agents/test_writer.py`, `src/factory/rpi/critique.py`, `src/factory/release/verifier.py` (`api_contract` from the snapshot), `tests/unit/test_phase_b_isolation.py`
- **Done when:** `uv run pytest tests/unit/test_phase_b_isolation.py tests/unit/test_container_executor.py tests/unit/test_bundles.py` passes: builder containers mount `/design` and no `/pack`; editing the pack after approval changes no Phase B bundle; image tests pass after the rebuild.
- **Depends on:** E6-S3-T2
- **Brief sections:** 7.5, 7.7, 7.9
- **Subtasks:**
  - [ ] Spec index and MCP server built from the snapshot's catalogue
  - [ ] Test plan and engineering rules read from the catalogue
  - [ ] `check_mounts`: `/pack` refused for Phase B roles

#### E6-S4-T2. Design slice in bundles and design tools
- **Goal:** Every RPI, test-writer, and reviewer bundle carries the design slice for its work, and agents can query the design.
- **Files:** `src/factory/spec/bundles.py`, `src/factory/spec/mcp_server.py`, `src/factory/rpi/critique.py`, `src/factory/agents/code_reviewer.py`, prompts, `tests/unit/test_design_bundles.py`
- **Done when:** `uv run pytest tests/unit/test_design_bundles.py tests/unit/test_mcp_server.py` passes; a task's bundle holds the use cases of its ACs, the components owning its files, their entities, and code-graph neighbours; `get_use_case`/`get_entity`/`get_component`/`query_code_graph` answer; critic and code reviewer accept design IDs as cites.
- **Depends on:** E6-S4-T1
- **Brief sections:** 7.3, 7.5
- **Subtasks:**
  - [ ] `design_slice(task, design)` with a size cap; in `BUNDLE_KEY_ORDER` after the task's own input
  - [ ] Prompts: plans follow the approved architecture; a needed change to it is a question

#### E6-S4-T3. Living design and evidence
- **Goal:** After each merge the code graph is refreshed for the changed files; the evidence pack carries the approved snapshot and every refresh.
- **Files:** `src/factory/graph/nodes.py` (`verify_merge`), `src/factory/design/code_graph.py`, `src/factory/agents/code_reviewer.py`, `src/factory/release/evidence.py`, `tests/unit/test_living_design.py`
- **Done when:** `uv run pytest tests/unit/test_living_design.py tests/unit/test_evidence.py` passes; a merge refreshes only the changed files' nodes; the code reviewer flags a diff that crosses an approved component boundary (cites `CMP-xx`); evidence facts include `design` (snapshot sha, approval round, refreshes).
- **Depends on:** E6-S4-T2, E4-S3-T1
- **Brief sections:** 7.12
- **Subtasks:**
  - [ ] Scoped refresh after `story_merged`; `docs/design/` re-committed alone
  - [ ] Evidence `design` facts and files

### E6-S5. Proof

#### E6-S5-T1. Smoke pack through both phases; design fault tests
- **Goal:** The smoke pack runs Phase A to an approved design and Phase B to merged stories with scripted agents and no pack access; the design faults are caught.
- **Files:** `tests/integration/test_smoke_full_build.py`, `tests/fault_injection/test_design_faults.py`, `tests/fixtures/smoke-pack/` (scripted design outputs), `docs/user-manual.md`, `CLAUDE.md`
- **Done when:** `uv run pytest tests/integration/test_smoke_full_build.py tests/fault_injection/test_design_faults.py` passes: uncovered AC, file outside every component, invented symbol, invalid work plan, reviewer rejection cap, `revise` round, `block`, pack edited after approval; one real-agent smoke run's Phase A cost recorded in the progress log.
- **Depends on:** E6-S4-T3
- **Brief sections:** 11
- **Subtasks:**
  - [ ] Scripted Phase A sessions in `SmokeFactory`; approval answered in dry run
  - [ ] Fault tests above, each on a copy of the smoke pack
  - [ ] Manual and `CLAUDE.md` updated

---

## Open questions (to answer before the relevant epic)

The following items are unclear or not fully specified in `docs/factory-brief.md`. They must be resolved before the epics that depend on them.

| # | Question | Needed before |
|---|---|---|
| Q1 | ~~Does time spent waiting for a human (escalation polling, go/no-go) count toward `run_hours`?~~ **Answered 2026-11-12:** no; the run clock pauses while waiting for the owner (docs/decisions/0013). | — |
| Q2 | ~~What should `reminder_hours` default to for escalation reminders?~~ **Answered 2026-11-12:** 0.5, a reminder every 30 minutes (docs/decisions/0013). | — |
| Q3 | ~~Is the nested pack path intended?~~ **Answered 2026-11-12:** yes — `pack_path` in `factory.yaml` points at the pack's nested path under `examples/` (docs/decisions/0006). | — |
| Q4 | ~~`task_target_minutes: 45` — is this a hard limit that triggers `STUCK-LIMIT`, or just a planning guideline?~~ **Answered 2026-11-12:** a guideline only; an over-target task gets a warning event and is never stopped (docs/decisions/0012). | — |
| Q5 | ~~Claude Agent SDK details?~~ **Superseded 2026-11-12:** all agents use the OpenHands Software Agent SDK (docs/decisions/0003); its API is confirmed in E1-S2-T2. | — |
| Q6 | ~~What are `task_budget_usd` and each tier's `max_turns`?~~ **Answered 2026-11-12:** $2.00 per task (raised from $1.00 the same day); strong 20, moderate 40, cheap 60 turns; checked against measured costs in E2-S2-T1 (docs/decisions/0013). | — |
| Q7 | How does the factory connect to a live Jira site (HTTP transport, credentials, real custom field names)? **Partly answered 2026-11-12:** the input is already one-to-one with Jira Cloud REST v3, and hierarchy and custom fields are set (docs/decisions/0010); only the transport and credentials remain. Out of MVP scope. | Before any live Jira work |
| Q8 | ~~Model API key inside the builder container?~~ **Answered 2026-11-12:** every model request goes through a self-hosted LLM proxy; containers get only short-lived, spend-limited session keys (docs/decisions/0007). | — |
| Q9 | ~~Which LLM proxy product?~~ **Answered 2026-11-12:** LiteLLM Proxy (docs/decisions/0007). | — |
| Q10 | ~~May a task's `testIds` use slice tags such as `@AC-017:api` (a subset of the AC's tests, named in the test title), so early tasks in a story can pass before the story's full AC tests?~~ **Answered 2026-11-12:** yes; `@AC-xxx:<slice>` tags, written into test names (docs/decisions/0011). | — |
| Q11 | ~~Should the plan check's "fits the code structure" rule allow root project files (`package.json`, `tsconfig.json`, `Dockerfile`, `docker-compose.yml`, `.github/workflows/`, `scripts/`, and similar) that the pack requires but the code structure document does not list?~~ **Answered 2026-11-12:** yes, through `plan_checks.allowed_root_files` globs in `factory.yaml` (docs/decisions/0011). | — |
| Q12 | ~~§7.14 says every task lists its BR IDs, but some ACs cite no BR. Allow an empty (`null`) Business rules field when the task's ACs cite none?~~ **Answered 2026-11-12:** yes, but a task must cite every BR its ACs cite, checked in code (docs/decisions/0011). | — |
| Q13 | ~~Should the Jira plan move into Phase A, generated by the factory from the approved middle layer, instead of being an input?~~ **Answered 2026-12-06:** yes; "the phase 2 should take the phase 1 output as its input". A work planner writes it in Phase A; a Jira recording is an optional seed (docs/decisions/0145). | — |
| Q14 | Should E6 run before E5 or after it? It is placed after E4, so FT-01 run 10 is untouched (docs/decisions/0145). | Starting E6 |

